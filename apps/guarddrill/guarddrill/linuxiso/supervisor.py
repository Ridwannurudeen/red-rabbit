"""The supervisor: the trusted process outside the sandbox that runs ``bwrap`` and judges it.

The census launcher and the plain ``bwrap`` backend of ``guarddrill.isolate`` both call
``run``. One call goes through these stages:

1. Read the payload from standard input (bounded) and check the shim modules against
   ``digests.json``.
2. Put the modules, the payload, a fresh run id, the rule file and the guard environment into
   memory files, and open the Bridge, status and error pipes.
3. Ask the caller's builder for the validated ``bwrap`` argument list.
4. Start ``bwrap`` with a minimal descriptor set and no host standard streams.
5. Pump the three pipes under one deadline, each with its own cap.
6. Judge what came back (status stream, Bridge records, the exit codes), and only then replay
   the guard's output, publish the receipt and return the guard's exit code.

A refusal kills the sandbox, publishes no completion and returns ``LAUNCHER_FAILURE`` with a
reason from a closed list. The ``bwrap`` status exit is the verdict; the Bridge records are
evidence that must agree with it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import secrets
import selectors
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from . import MAX_BRIDGE_BYTES, MAX_PAYLOAD_BYTES, SANDBOX_MODULES, bridge, landlock, seccomp

# ------------------------------------------------------------------ constants

LAUNCHER_FAILURE = 125
STATUS_LIMIT = 65536
STDERR_LIMIT = 16384
RUN_TIMEOUT = 3600.0
REAP_TIMEOUT = 1.0
RR = "/.rr"
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
DIGESTS_FILE = os.path.join(PACKAGE_DIR, "digests.json")

# Steps whose name a ``refused`` record may put into the reason text (the shim's step names).
REFUSABLE_STEPS = ("fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
                   "seccomp", "report-seccomp", "pipes", "spawn")

# The self-test names a file here to receive the run's isolation evidence. Only this process
# reads it; the guard environment is an allowlist and never holds it.
ISOLATION_EVIDENCE_ENV = "RR_ISOLATION_EVIDENCE"

_BLOCK = 65536
_SPACE = " \t\r\n"
_RULES_FAIL = "cannot derive the rules from the bwrap argument list"


class Refused(Exception):
    """The run is refused. ``reason`` is from a closed list and holds no guard content."""

    def __init__(self, reason: str, *, startup_seen: bool = False,
                 terminal: int | None = None, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail  # shim text for the operator's stderr, never for a receipt
        self.startup_seen = startup_seen
        self.terminal = terminal


class StatusError(Exception):
    """The ``bwrap --json-status-fd`` stream was malformed, duplicated or incomplete."""


@dataclass
class Built:
    """What a builder hands back.

    ``argv`` is ``[program, *options]`` with pinned descriptors, ``options`` the validated
    option list with real path sources (the Landlock rules come from it), ``fds`` the pinned
    descriptors and ``env`` the environment of ``bwrap`` and of the guard.
    """

    argv: list[str]
    options: list[str]
    fds: list[int]
    env: dict[str, str]


Builder = Callable[..., Built]


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def _say(message: str) -> None:
    try:
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


class _Owned:
    """The descriptors this process owns. Each one is closed once, whichever path ends the run."""

    def __init__(self) -> None:
        self._held: list[int] = []

    def add(self, fd: int) -> int:
        self._held.append(fd)
        return fd

    def release(self, fd: int) -> None:
        if fd in self._held:
            self._held.remove(fd)
            _close(fd)

    def release_all(self) -> None:
        while self._held:
            _close(self._held.pop())


# ------------------------------------------------------------------ modules and payload


def normalise(data: bytes) -> bytes:
    """Use repository line endings, so a Windows and a Linux checkout hash alike."""
    return data.replace(b"\r\n", b"\n")


def module_digests(directory: str = PACKAGE_DIR) -> dict[str, str]:
    digests = {}
    for name in SANDBOX_MODULES:
        with open(os.path.join(directory, name), "rb") as handle:
            digests[name] = hashlib.sha256(normalise(handle.read())).hexdigest()
    return digests


def load_digests(path: str = DIGESTS_FILE) -> dict[str, str]:
    with open(path, encoding="utf-8") as handle:
        loaded = json.load(handle)
    well_formed = (isinstance(loaded, dict) and set(loaded) == set(SANDBOX_MODULES)
                   and all(isinstance(v, str) and len(v) == 64 for v in loaded.values()))
    if not well_formed:
        raise ValueError("digests.json is off schema")
    return loaded


def verified_modules(directory: str = PACKAGE_DIR,
                     digests: Mapping[str, str] | None = None) -> dict[str, bytes]:
    """Return the bytes of each sandbox module once its digest matches, else raise ``Refused``."""
    try:
        wanted = dict(digests) if digests is not None else load_digests()
    except (OSError, ValueError):
        raise Refused("module digest list unreadable") from None
    verified: dict[str, bytes] = {}
    for name in SANDBOX_MODULES:
        try:
            with open(os.path.join(directory, name), "rb") as handle:
                content = normalise(handle.read())
        except OSError:
            raise Refused("module %s unreadable" % name) from None
        if hashlib.sha256(content).hexdigest() != wanted.get(name):
            raise Refused("module digest mismatch")
        verified[name] = content
    return verified


def read_payload(stream, limit: int = MAX_PAYLOAD_BYTES) -> bytes:
    """Read at most ``limit`` bytes. An over-long or half-readable stream is a refusal."""
    if stream is None:
        return b""
    parts: list[bytes] = []
    size = 0
    try:
        while True:
            block = stream.read(_BLOCK)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise Refused("payload over the size cap")
            parts.append(block)
    except (OSError, ValueError):
        raise Refused("payload unreadable") from None
    return b"".join(parts)


def _write_all(fd: int, content: bytes) -> None:
    view = memoryview(content)
    while len(view):
        view = view[os.write(fd, bytes(view[:_BLOCK])):]


def make_data_fd(content: bytes) -> int:
    """Return a descriptor, positioned at 0, that holds ``content`` (for ``--ro-bind-data``)."""
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create("rr-data", 0)
    else:  # pragma: no cover - not Linux
        with tempfile.TemporaryFile() as scratch:
            fd = os.dup(scratch.fileno())
    try:
        _write_all(fd, content)
        os.lseek(fd, 0, os.SEEK_SET)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _refill(fd: int, content: bytes) -> None:
    """Replace what a data descriptor holds and rewind it."""
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    _write_all(fd, content)
    os.lseek(fd, 0, os.SEEK_SET)


# ------------------------------------------------------------------ the bwrap option list

_NO_VALUE = frozenset({"--unshare-all", "--die-with-parent", "--new-session", "--clearenv"})
_ONE_VALUE = frozenset({"--tmpfs", "--proc", "--dev", "--chdir", "--unsetenv", "--cap-drop"})
_TWO_VALUES = frozenset({"--bind", "--bind-try", "--ro-bind", "--ro-bind-try", "--dev-bind",
                         "--dev-bind-try", "--symlink", "--setenv", "--ro-bind-data",
                         "--bind-data"})
_FD_BINDS = {"--ro-bind-fd": "read", "--bind-fd": "write"}
_READ_BINDS = frozenset({"--ro-bind", "--ro-bind-try"})
_WRITE_BINDS = frozenset({"--bind", "--bind-try"})


def _under_proc(path: str) -> bool:
    return path == "/proc" or path.startswith("/proc/")


def rules_from_options(options: Sequence[str]) -> dict:
    """Derive the Landlock rule file from the validated ``bwrap`` option list.

    Read-only binds give read and execute rules, writable binds give scratch rules, and each
    bind destination is listed as validated. A fresh ``--proc /proc`` adds a read-only rule
    for ``/proc`` only when the same list also holds ``--unshare-all`` (a private PID
    namespace) and ``--cap-drop ALL`` (no capability can lift the shim's non-dumpability), and
    nothing later is mounted at or below ``/proc``. With that rule, PID 1 and shim
    ``cmdline`` and ``status``, ``mountinfo``, ``/proc/cmdline`` and ``/proc/sys`` are
    readable; PID 1's ``environ``, ``maps``, ``mem`` and the ``fd``, ``root`` and ``cwd``
    links are denied by Landlock ptrace scoping, and the shim's by non-dumpable plus no
    capabilities. An option this function does not know is a refusal: policy is never guessed.
    """
    read_exec: list[str] = []
    scratch: list[str] = []
    validated: list[str] = []
    private_pids = fresh_proc = no_caps = False
    tokens = list(options)
    pos = 0
    while pos < len(tokens):
        option = tokens[pos]
        if option == "--":
            break
        if option in _NO_VALUE:
            private_pids = private_pids or option == "--unshare-all"
            pos += 1
            continue
        if option in _ONE_VALUE:
            width = 2
        elif option in _TWO_VALUES or option in _FD_BINDS:
            width = 3
        else:
            raise Refused(_RULES_FAIL)
        if pos + width > len(tokens):
            raise Refused(_RULES_FAIL)
        if width == 2:
            value = tokens[pos + 1]
            if option in ("--tmpfs", "--proc", "--dev") and _under_proc(value):
                fresh_proc = False
            if option == "--proc" and value == "/proc":
                fresh_proc = True
            if option == "--cap-drop" and value == "ALL":
                no_caps = True
        else:
            dest = tokens[pos + 2]
            if option != "--setenv" and _under_proc(dest):
                fresh_proc = False
            if option in _READ_BINDS or _FD_BINDS.get(option) == "read":
                read_exec.append(dest)
                validated.append(dest)
            elif option in _WRITE_BINDS or _FD_BINDS.get(option) == "write":
                scratch.append(dest)
                validated.append(dest)
        pos += width
    if private_pids and fresh_proc and no_caps:
        read_exec.append("/proc")
        validated.append("/proc")
    return {"v": 1, "read_exec": list(dict.fromkeys(read_exec)),
            "scratch": list(dict.fromkeys(scratch)),
            "validated": list(dict.fromkeys(validated))}


def data_bind_options(data_fds: Mapping[str, int]) -> list[str]:
    options: list[str] = []
    for dest, fd in data_fds.items():
        options.extend(("--ro-bind-data", str(fd), dest))
    return options


def make_path_builder(base_build: Callable[..., list[str]], data_fds: Mapping[str, int],
                      mode: str) -> Callable[..., list[str]]:
    """Wrap a path-argv builder. Add the data binds; in opt-out mode drop ``--proc <dest>``."""

    def build(cwd: str, command: list[str], *args, **kwargs) -> list[str]:
        argv = list(base_build(cwd, command, *args, **kwargs))
        split = argv.index("--") if "--" in argv else len(argv)
        head, tail = argv[:split], argv[split:]
        if mode == "opt-out":
            kept: list[str] = []
            skip = False
            for index, token in enumerate(head):
                if skip:
                    skip = False
                elif token == "--proc" and index + 1 < len(head):
                    skip = True
                else:
                    kept.append(token)
            head = kept
        return [head[0], *data_bind_options(data_fds), *head[1:], *tail]

    return build


# ------------------------------------------------------------------ the status stream

_STARTUP_KEYS = frozenset({"child-pid", "cgroup-namespace", "ipc-namespace", "mnt-namespace",
                           "net-namespace", "pid-namespace", "user-namespace", "uts-namespace"})
_MAX_PID = 2147483647


def _object_without_duplicates(pairs):
    seen: dict = {}
    for key, value in pairs:
        if key in seen:
            raise StatusError("duplicate status key")
        seen[key] = value
    return seen


def _check_startup(document: dict) -> None:
    if "child-pid" not in document or set(document) - _STARTUP_KEYS:
        raise StatusError("expected the startup status keys")
    if any(type(v) is not int or v <= 0 for v in document.values()):
        raise StatusError("startup PID and namespace IDs must be positive integers")
    if document["child-pid"] > _MAX_PID:
        raise StatusError("child-pid is outside the PID range")


def _terminal_code(document: dict) -> int:
    if set(document) != {"exit-code"}:
        raise StatusError("expected only the terminal exit-code")
    code = document["exit-code"]
    if type(code) is not int or not 0 <= code <= 255:
        raise StatusError("exit-code is not an integer shell exit status")
    return code


def parse_status(raw: bytes) -> tuple[bool, int]:
    """Parse a startup document then one terminal document (compact or pretty JSON).

    Returns ``(True, exit_code)``; anything else raises ``StatusError``.
    """
    if len(raw) > STATUS_LIMIT:
        raise StatusError("status stream exceeds the bound")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise StatusError("status stream is not UTF-8") from None
    decoder = json.JSONDecoder(object_pairs_hook=_object_without_duplicates)
    started = False
    code: int | None = None
    pos = 0
    while True:
        while pos < len(text) and text[pos] in _SPACE:
            pos += 1
        if pos >= len(text):
            break
        try:
            document, end = decoder.raw_decode(text, pos)
        except ValueError:
            raise StatusError("malformed status document") from None
        if not isinstance(document, dict):
            raise StatusError("status document is not an object")
        if not started:
            _check_startup(document)
            started = True
        elif code is None:
            code = _terminal_code(document)
        else:
            raise StatusError("status document after the terminal event")
        if end < len(text) and text[end] not in _SPACE:
            raise StatusError("status documents are not separated by whitespace")
        pos = end
    if not started or code is None:
        raise StatusError("expected one startup and one terminal event")
    return True, code


# ------------------------------------------------------------------ judging the records


def _exit_code_of(record: Mapping) -> int | None:
    if record["code"] is not None:
        return record["code"]
    if record["signal"] is not None:
        return 128 + record["signal"]
    return None


def _first_refusal(records: Sequence[Mapping], status_exit: int) -> None:
    """Raise the ``Refused`` that matches the first ``refused`` record, if there is one."""
    for record in records:
        if record["kind"] != "refused":
            continue
        step, reason = record["step"], record["reason"]
        if step == "landlock" and reason.startswith("landlock required but unavailable"):
            raise Refused("landlock required but unavailable", startup_seen=True,
                          terminal=status_exit)
        if step in REFUSABLE_STEPS:
            raise Refused("isolation step refused: %s" % step, startup_seen=True,
                          terminal=status_exit, detail=reason)
        raise Refused("isolation step refused", startup_seen=True, terminal=status_exit)


def _evidence_holds(land: Mapping, sec: Mapping, fds: Mapping, mode: str,
                    withhold: Sequence[str]) -> bool:
    """True when the shim's own evidence matches what this host and this policy require."""
    effective = "required" if land["abi"] >= 1 else mode
    handled_wanted = landlock.ordered(landlock.features(land["abi"]).all - set(withhold))
    arch = seccomp.current_arch()
    if mode not in ("required", "opt-out") or land["mode"] != effective:
        return False
    if effective == "required":
        landlock_ok = (land["abi"] >= 1 and bool(handled_wanted)
                       and land["handled"] == handled_wanted and "/tmp" in land["applied"])
    else:
        landlock_ok = land["abi"] == 0 and not land["handled"] and not land["applied"]
    return (landlock_ok and fds["open"] == fds["closed"] and sec["arch"] == arch
            and sec["denied"] == list(seccomp.denied_for_arch(arch)))


def judge(records: Sequence[Mapping], run_id: str, status_exit: int, *,
          mode: str = "required", withhold: Sequence[str] = ()) -> list[Mapping]:
    """Check the Bridge records against the run id, the isolation evidence and the status exit.

    Returns the ``output`` records, or raises ``Refused`` with a closed reason.
    """
    def refuse(reason: str) -> Refused:
        return Refused(reason, startup_seen=True, terminal=status_exit)

    if not records or records[0]["kind"] != "hello":
        raise refuse("bridge incomplete")
    if records[0]["run"] != run_id:
        raise refuse("bridge refused: run id")
    _first_refusal(records, status_exit)
    kinds = [record["kind"] for record in records]
    if "started" not in kinds or "exit" not in kinds:
        raise refuse("bridge incomplete")
    started_at = kinds.index("started")
    for kind in ("landlock", "seccomp", "fds"):
        if kinds.count(kind) != 1 or kinds.index(kind) >= started_at:
            raise refuse("bridge refused: isolation evidence")
    if not _evidence_holds(records[kinds.index("landlock")], records[kinds.index("seccomp")],
                           records[kinds.index("fds")], mode, withhold):
        raise refuse("bridge refused: isolation evidence")
    if _exit_code_of(records[kinds.index("exit")]) != status_exit:
        raise refuse("exit record differs from the status exit")
    return [record for record in records if record["kind"] == "output"]


def replay(outputs: Sequence[Mapping], out, err) -> None:
    """Write the decoded output records to the given binary streams, then flush both."""
    for record in outputs:
        target = out if record["stream"] == "stdout" else err
        if target is None:
            continue
        try:
            target.write(base64.b64decode(record["b64"].encode("ascii")))
        except (OSError, ValueError):
            continue
    for stream in (out, err):
        if stream is None:
            continue
        try:
            stream.flush()
        except (OSError, ValueError):
            pass


def _emit_evidence(records: Sequence[Mapping], digest: str) -> None:
    """Hand the run's Landlock, seccomp and Bridge facts to the self-test, when it asked.

    The facts come from records that already passed validation, so the guard cannot shape
    them. A failed write is ignored: the file is advisory and never a verdict.
    """
    target = os.environ.get(ISOLATION_EVIDENCE_ENV)
    if not target:
        return
    by_kind = {}
    for record in records:
        by_kind.setdefault(record["kind"], record)
    evidence: dict = {"bridge": {"records": len(records), "sha256": digest}}
    if "landlock" in by_kind:
        keys = ("mode", "abi", "handled", "not_supported", "covered_by")
        evidence["landlock"] = {k: by_kind["landlock"][k] for k in keys if k in by_kind["landlock"]}
    if "seccomp" in by_kind:
        evidence["seccomp"] = {k: by_kind["seccomp"][k] for k in ("arch", "denied")
                               if k in by_kind["seccomp"]}
    try:
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(evidence, handle, sort_keys=True)
    except OSError:
        pass


# ------------------------------------------------------------------ running bwrap


def _clean(text: bytes, limit: int = 1500) -> str:
    decoded = text.decode("utf-8", errors="replace")
    printable = "".join(ch if ch == "\n" or (32 <= ord(ch) and ord(ch) != 127) else " "
                        for ch in decoded)
    return printable[:limit].strip()


def _checked_budget(timeout: float | None) -> float:
    budget = RUN_TIMEOUT if timeout is None else timeout
    usable = (not isinstance(budget, bool) and isinstance(budget, (int, float))
              and math.isfinite(budget) and 0 < budget <= 3600)
    if not usable:
        raise Refused("isolation supervisor timeout is invalid")
    return budget


class _Pipes:
    """What the pump collected from the three pipes."""

    def __init__(self) -> None:
        self.reader = bridge.Reader(MAX_BRIDGE_BYTES)
        self.status = bytearray()
        self.errors = bytearray()


def _pump(owned: _Owned, bridge_r: int, status_r: int, err_r: int,
          deadline: float) -> tuple[_Pipes, Refused | None]:
    """Read the Bridge, status and error pipes until all three end or one breaks a rule."""
    pipes = _Pipes()
    selector = selectors.DefaultSelector()
    problem: Refused | None = None
    try:
        for fd, label in ((bridge_r, "bridge"), (status_r, "status"), (err_r, "stderr")):
            selector.register(fd, selectors.EVENT_READ, label)
        while selector.get_map() and problem is None:
            left = deadline - time.monotonic()
            if left <= 0:
                problem = Refused("isolation supervisor deadline exceeded")
                break
            for key, _events in selector.select(left):
                try:
                    block = os.read(key.fd, _BLOCK)
                except OSError:
                    block = b""
                if not block:
                    selector.unregister(key.fd)
                    owned.release(key.fd)
                    continue
                problem = _take(pipes, key.data, block)
                if problem is not None:
                    break
    finally:
        selector.close()
        owned.release_all()
    return pipes, problem


def _take(pipes: _Pipes, label: str, block: bytes) -> Refused | None:
    if label == "bridge":
        try:
            pipes.reader.feed(block)
        except bridge.BridgeError as error:
            return Refused("bridge over the size cap" if error.code == "total"
                           else "bridge refused: %s" % error.code)
    elif label == "status":
        pipes.status += block
        if len(pipes.status) > STATUS_LIMIT:
            return Refused("status stream over the size cap")
    elif len(pipes.errors) < STDERR_LIMIT:
        pipes.errors += block[:STDERR_LIMIT - len(pipes.errors)]
    return None


def _reap(proc, deadline: float, problem: Refused | None) -> tuple[int | None, Refused | None]:
    """Wait for ``bwrap``. Every wait is bounded; an unreapable process is a refusal."""
    def kill() -> None:
        try:
            proc.kill()
        except OSError:
            pass

    if problem is not None:
        kill()
        patience = REAP_TIMEOUT
    else:
        patience = max(REAP_TIMEOUT, deadline - time.monotonic())
    try:
        return proc.wait(timeout=patience), problem
    except subprocess.TimeoutExpired:
        kill()
        problem = problem or Refused("isolation supervisor deadline exceeded")
    try:
        return proc.wait(timeout=REAP_TIMEOUT), problem
    except subprocess.TimeoutExpired:
        raise problem from None


def run(policy, command: list[str], cwd: str, receipt, *, builder: Builder,
        spawn=subprocess.Popen, stdin=None, stdout=None, stderr=None,
        python: str | None = None, directory: str = PACKAGE_DIR,
        digests: Mapping[str, str] | None = None, bwrap: str | None = None,
        withhold: Sequence[str] = (), on_records: Callable[[list], None] | None = None,
        timeout: float | None = None) -> int:
    """Run ``command`` under the guest shim. Return its exit code or ``LAUNCHER_FAILURE``.

    ``receipt`` offers ``failed(startup_seen, terminal, reason)`` and
    ``completed(terminal, bridge_sha256)``, or is None. ``builder(policy, guest_command, cwd,
    data_fds, mode)`` returns a ``Built``. ``stdin`` defaults to the process's own. ``withhold``
    is the test switch that removes Landlock features from the handled set. ``on_records`` is
    called with the validated Bridge records.
    """
    mode = getattr(policy, "landlock", "required")
    owned = _Owned()
    try:
        return _supervise(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr,
                          python, directory, digests, bwrap, mode, owned, withhold, on_records,
                          timeout)
    except Refused as refusal:
        owned.release_all()
        _say("census-launcher: " + refusal.reason
             + (" (%s)" % refusal.detail if refusal.detail else ""))
        if receipt is not None:
            receipt.failed(refusal.startup_seen, refusal.terminal, refusal.reason)
        return LAUNCHER_FAILURE
    except BaseException:
        owned.release_all()
        raise


def _supervise(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr, python,
               directory, digests, bwrap, mode, owned, withhold, on_records, timeout) -> int:
    deadline = time.monotonic() + _checked_budget(timeout)
    payload = read_payload(stdin if stdin is not None else getattr(sys.stdin, "buffer", None))
    modules = verified_modules(directory, digests)
    run_id = secrets.token_hex(16)

    data_fds: dict[str, int] = {}
    for name, content in modules.items():
        data_fds[RR + "/" + name] = owned.add(make_data_fd(content))
    for name, content in (("payload", payload), ("run", run_id.encode("ascii")),
                          ("rules", b""), ("env", b"")):
        data_fds[RR + "/" + name] = owned.add(make_data_fd(content))

    bridge_r, bridge_w = os.pipe()
    status_r, status_w = os.pipe()
    err_r, err_w = os.pipe()
    for fd in (bridge_r, bridge_w, status_r, status_w, err_r, err_w):
        owned.add(fd)

    shim = [python or sys.executable, "-I", "-B", RR + "/guest.py", "--bridge-fd", str(bridge_w),
            "--mode", mode, "--cwd", os.path.realpath(cwd)]
    if withhold:
        shim += ["--withhold", ",".join(withhold)]
    built = builder(policy, [*shim, "--", *command], cwd, data_fds, mode)
    for fd in built.fds:
        owned.add(fd)
    _refill(data_fds[RR + "/rules"],
            json.dumps(rules_from_options(built.options), sort_keys=True).encode("utf-8"))
    _refill(data_fds[RR + "/env"], json.dumps(built.env, sort_keys=True).encode("utf-8"))

    argv = [bwrap or built.argv[0], "--json-status-fd", str(status_w), *built.argv[1:]]
    inherited = (bridge_w, status_w, *built.fds, *data_fds.values())
    try:
        proc = spawn(argv, env=built.env, pass_fds=inherited, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_w)
    except OSError as error:
        raise Refused("cannot start bwrap: %s" % error.strerror) from None
    finally:
        for fd in (bridge_w, status_w, err_w, *built.fds, *data_fds.values()):
            owned.release(fd)

    pipes, problem = _pump(owned, bridge_r, status_r, err_r, deadline)
    code, problem = _reap(proc, deadline, problem)
    if problem is not None:
        raise problem
    return _conclude(pipes, code, mode, run_id, withhold, on_records, receipt, stdout, stderr)


def _conclude(pipes: _Pipes, code: int, mode: str, run_id: str, withhold, on_records, receipt,
              stdout, stderr) -> int:
    """Judge the finished run and, if every check holds, deliver its output and receipt."""
    try:
        _started, terminal = parse_status(bytes(pipes.status))
    except StatusError as error:
        said = _clean(bytes(pipes.errors))
        if said:
            _say("census-launcher: bwrap said: " + said)
        _say("census-launcher: status stream rejected: %s" % error)
        raise Refused("status stream rejected" if pipes.status else "bridge incomplete") from None
    if terminal != code:
        _say("census-launcher: terminal exit %d != return code %d" % (terminal, code))
        raise Refused("status exit differs from the return code", startup_seen=True,
                      terminal=terminal)
    try:
        records = pipes.reader.finish()
    except bridge.BridgeError as error:
        raise Refused("bridge incomplete" if error.code == "eof"
                      else "bridge refused: %s" % error.code, startup_seen=True,
                      terminal=terminal) from None
    outputs = judge(records, run_id, terminal, mode=mode, withhold=withhold)
    digest = bridge.stream_digest(records)
    if on_records is not None:
        on_records(list(records))
    _emit_evidence(records, digest)
    for record in records:
        if record["kind"] == "landlock" and mode == "opt-out" and record["abi"] >= 1:
            _say("isolate: --allow-no-landlock ignored, landlock is available (ABI %d)"
                 % record["abi"])
    replay(outputs, stdout if stdout is not None else getattr(sys.stdout, "buffer", None),
           stderr if stderr is not None else getattr(sys.stderr, "buffer", None))
    if receipt is not None and not receipt.completed(terminal, digest):
        return LAUNCHER_FAILURE
    return terminal


if __name__ == "__main__":
    if sys.argv[1:] == ["--digests"]:
        print(json.dumps(module_digests(), indent=2, sort_keys=True))
    else:
        print("usage: python -m guarddrill.linuxiso.supervisor --digests", file=sys.stderr)
        raise SystemExit(2)
