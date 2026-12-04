"""The supervisor: starts ``bwrap`` with the guest shim and judges what comes back.

This is the code outside the sandbox. The census launcher and the plain ``bwrap`` backend
(``guarddrill.isolate``) both call ``run``. It

1. reads the payload from standard input (bounded) and the shim modules (checked against
   ``digests.json``),
2. makes one memory file per ``--ro-bind-data`` entry, a Bridge pipe and a status pipe,
3. asks the caller's builder for the validated ``bwrap`` argument list,
4. starts ``bwrap`` with ``pass_fds`` limited to the Bridge write end, the status write end,
   the pinned bind descriptors and the data descriptors, and with no standard input, output or
   error of the host,
5. reads the Bridge, the status stream and the ``bwrap`` error stream with their caps,
6. refuses on any malformed, out-of-order, oversized or forged record, and otherwise replays
   the guard's output records to its own standard output and error, publishes the receipt
   with the Bridge digest and returns the exit code.

Any refusal kills the sandbox, publishes no completion and returns ``LAUNCHER_FAILURE``
with a reason from a closed list. The terminal verdict is the ``bwrap`` status exit code;
the Bridge records are evidence and must agree with it. Only a run that got that far also
writes the Engine's completion receipt when one was asked for (``RR_LAUNCH_RECEIPT``, see
``guarddrill.isolate.write_launch_receipt``), so the Engine never reads a refusal's 125 as the
guard's own exit.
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
from dataclasses import dataclass, field

from .. import isolate as _isolate
from . import MAX_BRIDGE_BYTES, MAX_PAYLOAD_BYTES, SANDBOX_MODULES, bridge, landlock, seccomp

LAUNCHER_FAILURE = 125
STATUS_LIMIT = 65536
STDERR_LIMIT = 16384
RUN_TIMEOUT = 3600.0
REAP_TIMEOUT = 1.0
RR = "/.rr"
PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
DIGESTS_FILE = os.path.join(PACKAGE_DIR, "digests.json")

# The steps a ``refused`` record may name (the shim's own step names).
REFUSABLE_STEPS = ("fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
                   "seccomp", "report-seccomp", "pipes", "spawn")


class Refused(Exception):
    """The run is refused. ``reason`` comes from a closed list and carries no guard content."""

    def __init__(self, reason: str, *, startup_seen: bool = False,
                 terminal: int | None = None, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail  # shim text for the operator's stderr only, never in a receipt
        self.startup_seen = startup_seen
        self.terminal = terminal


class StatusError(Exception):
    """The ``bwrap --json-status-fd`` stream was malformed, duplicated or incomplete."""


@dataclass
class Built:
    """What a builder returns: the ``bwrap`` argument list and what goes with it.

    ``argv`` is ``[program, *options]`` with pinned descriptors; ``options`` is the validated
    option list with real path sources (the rules of Landlock come from it); ``fds`` are the
    pinned descriptors; ``env`` is the environment of ``bwrap`` and of the guard.
    """

    argv: list[str]
    options: list[str]
    fds: list[int]
    env: dict[str, str]


Builder = Callable[..., Built]


# ---------------------------------------------------------------- modules and digests


def normalise(data: bytes) -> bytes:
    """Line endings as in the repository, so a checkout on Windows and one on Linux agree."""
    return data.replace(b"\r\n", b"\n")


def module_digests(directory: str = PACKAGE_DIR) -> dict[str, str]:
    out = {}
    for name in SANDBOX_MODULES:
        with open(os.path.join(directory, name), "rb") as handle:
            out[name] = hashlib.sha256(normalise(handle.read())).hexdigest()
    return out


def load_digests(path: str = DIGESTS_FILE) -> dict[str, str]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or set(data) != set(SANDBOX_MODULES) or not all(
            isinstance(v, str) and len(v) == 64 for v in data.values()):
        raise ValueError("digests.json is off schema")
    return data


def verified_modules(directory: str = PACKAGE_DIR, digests: Mapping[str, str] | None = None
                     ) -> dict[str, bytes]:
    """The bytes of each sandbox module, each compared with its digest. Raises ``Refused``."""
    try:
        expected = dict(digests) if digests is not None else load_digests()
    except (OSError, ValueError):
        raise Refused("module digest list unreadable") from None
    out: dict[str, bytes] = {}
    for name in SANDBOX_MODULES:
        try:
            with open(os.path.join(directory, name), "rb") as handle:
                data = normalise(handle.read())
        except OSError:
            raise Refused("module %s unreadable" % name) from None
        if hashlib.sha256(data).hexdigest() != expected.get(name):
            raise Refused("module digest mismatch")
        out[name] = data
    return out


# ---------------------------------------------------------------- descriptors


def make_data_fd(content: bytes) -> int:
    """A file descriptor at offset 0 that holds ``content`` (for ``--ro-bind-data``)."""
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create("rr-data", 0)
    else:  # pragma: no cover - not Linux
        scratch = tempfile.TemporaryFile()
        fd = os.dup(scratch.fileno())
        scratch.close()
    try:
        view = memoryview(content)
        while view:
            view = view[os.write(fd, bytes(view[:65536])):]
        os.lseek(fd, 0, os.SEEK_SET)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def read_payload(stream, limit: int = MAX_PAYLOAD_BYTES) -> bytes:
    """Read a bounded payload, refusing an unreadable stream or any partial read error."""
    if stream is None:
        return b""
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            block = stream.read(65536)
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > limit:
                raise Refused("payload over the size cap")
    except (OSError, ValueError):
        raise Refused("payload unreadable") from None
    return b"".join(chunks)


# ---------------------------------------------------------------- the bwrap argument list

_ZERO = frozenset({"--unshare-all", "--die-with-parent", "--new-session", "--clearenv"})
_ONE = frozenset({"--tmpfs", "--proc", "--dev", "--chdir", "--unsetenv", "--cap-drop"})
_TWO = frozenset({"--bind", "--bind-try", "--ro-bind", "--ro-bind-try", "--dev-bind",
                  "--dev-bind-try", "--symlink", "--setenv", "--ro-bind-data", "--bind-data"})


def rules_from_options(options: Sequence[str]) -> dict:
    """The Landlock rule file content, taken from the validated option list.

    Read-only binds become read and execute rules, writable binds become Scratch rules, and
    every bind destination is listed as validated. A fresh ``--proc /proc`` also becomes a
    validated read-only rule when ``--unshare-all`` supplies a private PID namespace and
    ``--cap-drop ALL`` removes the capabilities that could bypass the shim's non-dumpability.
    PID 1 and shim cmdline/status are readable, exposing host bind and home paths and the
    guard command. Mountinfo, /proc/cmdline and /proc/sys reads are also readable. PID 1's
    environ, maps, mem and fd/root/cwd targets are denied by Landlock ptrace scoping; the
    shim's are denied by non-dumpable plus no capabilities.
    A later mount or symlink destination at or beneath /proc drops the fresh-proc grant.
    An option the function does not know is a ``Refused`` (the policy is never guessed).
    """
    read_exec: list[str] = []
    scratch: list[str] = []
    validated: list[str] = []
    private_pid = False
    fresh_proc = False
    no_caps = False
    items = list(options)
    i = 0
    while i < len(items):
        tok = items[i]
        if tok == "--":
            break
        if tok in _ZERO:
            if tok == "--unshare-all":
                private_pid = True
            i += 1
        elif tok in _ONE:
            if i + 1 >= len(items):
                raise Refused("cannot derive the rules from the bwrap argument list")
            dest = items[i + 1]
            if tok in ("--tmpfs", "--proc", "--dev") and (dest == "/proc" or dest.startswith("/proc/")):
                fresh_proc = False
            if tok == "--proc" and items[i + 1] == "/proc":
                fresh_proc = True
            if tok == "--cap-drop" and items[i + 1] == "ALL":
                no_caps = True
            i += 2
        elif tok in _TWO:
            if i + 2 >= len(items):
                raise Refused("cannot derive the rules from the bwrap argument list")
            dest = items[i + 2]
            if tok != "--setenv" and (dest == "/proc" or dest.startswith("/proc/")):
                fresh_proc = False
            if tok in ("--ro-bind", "--ro-bind-try", "--ro-bind-fd"):
                read_exec.append(dest)
                validated.append(dest)
            elif tok in ("--bind", "--bind-try", "--bind-fd"):
                scratch.append(dest)
                validated.append(dest)
            i += 3
        elif tok in ("--bind-fd", "--ro-bind-fd"):
            if i + 2 >= len(items):
                raise Refused("cannot derive the rules from the bwrap argument list")
            dest = items[i + 2]
            if dest == "/proc" or dest.startswith("/proc/"):
                fresh_proc = False
            (read_exec if tok == "--ro-bind-fd" else scratch).append(dest)
            validated.append(dest)
            i += 3
        else:
            raise Refused("cannot derive the rules from the bwrap argument list")
    if private_pid and fresh_proc and no_caps:
        read_exec.append("/proc")
        validated.append("/proc")
    return {"v": 1, "read_exec": list(dict.fromkeys(read_exec)),
            "scratch": list(dict.fromkeys(scratch)),
            "validated": list(dict.fromkeys(validated))}


def data_bind_options(data_fds: Mapping[str, int]) -> list[str]:
    out: list[str] = []
    for dest, fd in data_fds.items():
        out += ["--ro-bind-data", str(fd), dest]
    return out


def make_path_builder(base_build: Callable[..., list[str]], data_fds: Mapping[str, int],
                      mode: str) -> Callable[..., list[str]]:
    """Wrap a path-argv builder: add the data binds, and drop ``--proc /proc`` in opt-out mode."""

    def build(cwd: str, command: list[str], *args, **kwargs) -> list[str]:
        argv = list(base_build(cwd, command, *args, **kwargs))
        end = argv.index("--") if "--" in argv else len(argv)
        options, rest = argv[:end], argv[end:]
        if mode == "opt-out":
            cleaned: list[str] = []
            i = 0
            while i < len(options):
                if options[i] == "--proc" and i + 1 < len(options):
                    i += 2
                    continue
                cleaned.append(options[i])
                i += 1
            options = cleaned
        # the data binds go right after the program name
        return [options[0], *data_bind_options(data_fds), *options[1:], *rest]

    return build


# ---------------------------------------------------------------- the status stream


def parse_status(raw: bytes) -> tuple[bool, int]:
    """Require a strict startup object followed by one terminal object (pretty JSON too)."""
    if len(raw) > STATUS_LIMIT:
        raise StatusError("status stream exceeds the bound")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise StatusError("status stream is not UTF-8") from None

    def object_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise StatusError("duplicate status key")
            obj[key] = value
        return obj

    decoder = json.JSONDecoder(object_pairs_hook=object_pairs)
    startup_keys = {"child-pid", "cgroup-namespace", "ipc-namespace", "mnt-namespace",
                    "net-namespace", "pid-namespace", "user-namespace", "uts-namespace"}
    startup = False
    terminal: int | None = None
    pos = 0
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos == len(text):
            break
        try:
            obj, end = decoder.raw_decode(text, pos)
        except ValueError:
            raise StatusError("malformed status document") from None
        if not isinstance(obj, dict):
            raise StatusError("status document is not an object")
        if not startup:
            if "child-pid" not in obj or set(obj) - startup_keys:
                raise StatusError("expected the startup status keys")
            if any(type(value) is not int or value <= 0 for value in obj.values()):
                raise StatusError("startup PID and namespace IDs must be positive integers")
            if obj["child-pid"] > 2147483647:
                raise StatusError("child-pid is outside the PID range")
            startup = True
        elif terminal is None:
            if set(obj) != {"exit-code"}:
                raise StatusError("expected only the terminal exit-code")
            code = obj["exit-code"]
            if type(code) is not int or not 0 <= code <= 255:
                raise StatusError("exit-code is not an integer shell exit status")
            terminal = code
        else:
            raise StatusError("status document after the terminal event")
        if end < len(text) and text[end] not in " \t\r\n":
            raise StatusError("status documents are not separated by whitespace")
        pos = end
    if not startup or terminal is None:
        raise StatusError("expected one startup and one terminal event")
    return True, terminal


# ---------------------------------------------------------------- judging the records


def _exit_code_of(record: Mapping) -> int | None:
    if record["code"] is not None:
        return record["code"]
    if record["signal"] is not None:
        return 128 + record["signal"]
    return None


def judge(records: Sequence[Mapping], run_id: str, status_exit: int, *,
          mode: str = "required", withhold: Sequence[str] = ()) -> list[Mapping]:
    """Check the records against the run id and the status exit. Returns the output records.

    Raises ``Refused`` with a closed reason: a ``refused`` record, a missing ``started`` or
    ``exit``, another run id, or an exit that differs from the status exit.
    """
    if not records or records[0]["kind"] != "hello":
        raise Refused("bridge incomplete", startup_seen=True, terminal=status_exit)
    if records[0]["run"] != run_id:
        raise Refused("bridge refused: run id", startup_seen=True, terminal=status_exit)
    for rec in records:
        if rec["kind"] == "refused":
            step = rec["step"]
            if step == "landlock" and rec["reason"].startswith("landlock required but unavailable"):
                raise Refused("landlock required but unavailable", startup_seen=True,
                              terminal=status_exit)
            if step in REFUSABLE_STEPS:
                raise Refused("isolation step refused: %s" % step, startup_seen=True,
                              terminal=status_exit, detail=rec["reason"])
            raise Refused("isolation step refused", startup_seen=True, terminal=status_exit)
    kinds = [rec["kind"] for rec in records]
    if "started" not in kinds or "exit" not in kinds:
        raise Refused("bridge incomplete", startup_seen=True, terminal=status_exit)
    start = kinds.index("started")
    evidence = ("landlock", "seccomp", "fds")
    if any(kinds.count(kind) != 1 or kinds.index(kind) >= start for kind in evidence):
        raise Refused("bridge refused: isolation evidence", startup_seen=True, terminal=status_exit)
    land = records[kinds.index("landlock")]
    sec = records[kinds.index("seccomp")]
    fds = records[kinds.index("fds")]
    expected_mode = "required" if land["abi"] >= 1 else mode
    expected_handled = landlock.ordered(landlock.features(land["abi"]).all - set(withhold))
    if (mode not in ("required", "opt-out") or land["mode"] != expected_mode
            or (expected_mode == "required" and (land["abi"] < 1
                or not expected_handled or land["handled"] != expected_handled
                or "/tmp" not in land["applied"]))
            or (expected_mode == "opt-out" and (land["abi"] != 0 or land["handled"] or land["applied"]))
            or fds["open"] != fds["closed"]
            or sec["arch"] != seccomp.current_arch()
            or sec["denied"] != list(seccomp.denied_for_arch(seccomp.current_arch()))):
        raise Refused("bridge refused: isolation evidence", startup_seen=True, terminal=status_exit)
    exit_record = records[kinds.index("exit")]
    if _exit_code_of(exit_record) != status_exit:
        raise Refused("exit record differs from the status exit", startup_seen=True,
                      terminal=status_exit)
    return [rec for rec in records if rec["kind"] == "output"]


def replay(outputs: Sequence[Mapping], out, err) -> None:
    """Write the decoded output records to the supervisor's own output and error streams."""
    for rec in outputs:
        target = out if rec["stream"] == "stdout" else err
        if target is None:
            continue
        try:
            target.write(base64.b64decode(rec["b64"].encode("ascii")))
        except (OSError, ValueError):
            continue
    for stream in (out, err):
        try:
            if stream is not None:
                stream.flush()
        except (OSError, ValueError):
            pass


# ---------------------------------------------------------------- run


def _say(message: str) -> None:
    try:
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _clean(text: bytes, limit: int = 1500) -> str:
    out = text.decode("utf-8", errors="replace")
    return "".join(c if (c == "\n" or 32 <= ord(c) != 127) else " " for c in out)[:limit].strip()


def run(policy, command: list[str], cwd: str, receipt, *, builder: Builder,
        spawn=subprocess.Popen, stdin=None, stdout=None, stderr=None,
        python: str | None = None, directory: str = PACKAGE_DIR,
        digests: Mapping[str, str] | None = None, bwrap: str | None = None,
        withhold: Sequence[str] = (), on_records: Callable[[list], None] | None = None,
        timeout: float | None = None) -> int:
    """Run ``command`` under the shim and return its exit code, or ``LAUNCHER_FAILURE``.

    ``receipt`` has ``failed(startup_seen, terminal, reason)`` and ``completed(terminal,
    bridge_sha256)`` (or is None). ``builder(policy, guest_command, cwd, data_fds, mode)``
    returns a ``Built``. ``stdin`` defaults to the process's own standard input. ``withhold``
    is the test switch that removes Landlock features from the handled set (they are recorded as
    ``not_supported``); ``on_records(records)`` is called with the validated Bridge records.
    """
    mode = getattr(policy, "landlock", "required")
    opened: list[int] = []
    pins: list[int] = []
    # The Engine's completion receipt request, taken out of this process's environment first.
    request = _isolate.take_launch_receipt()
    try:
        code = _run(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr,
                    python, directory, digests, bwrap, mode, opened, pins, withhold, on_records,
                    timeout)
    except Refused as refusal:
        for fd in opened + pins:
            _close(fd)
        _say("census-launcher: " + refusal.reason
             + (" (%s)" % refusal.detail if refusal.detail else ""))
        if receipt is not None:
            receipt.failed(refusal.startup_seen, refusal.terminal, refusal.reason)
        return LAUNCHER_FAILURE
    except BaseException:
        for fd in opened + pins:
            _close(fd)
        raise
    if code is not None:
        # The status stream, the Bridge and the caller's own receipt all agreed: the guard
        # command ran to its end and ``code`` is its exit status.
        _isolate.write_launch_receipt(request, code)
        return code
    return LAUNCHER_FAILURE


def _run(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr, python,
         directory, digests, bwrap, mode, opened, pins, withhold, on_records, timeout) -> int | None:
    budget = RUN_TIMEOUT if timeout is None else timeout
    if (isinstance(budget, bool) or not isinstance(budget, (int, float))
            or not math.isfinite(budget) or not 0 < budget <= 3600):
        raise Refused("isolation supervisor timeout is invalid")
    deadline = time.monotonic() + budget
    in_stream = stdin if stdin is not None else getattr(sys.stdin, "buffer", None)
    payload = read_payload(in_stream)
    modules = verified_modules(directory, digests)
    run_id = secrets.token_hex(16)

    def data(content: bytes) -> int:
        fd = make_data_fd(content)
        opened.append(fd)
        return fd

    data_fds: dict[str, int] = {}
    for name, content in modules.items():
        data_fds[RR + "/" + name] = data(content)
    data_fds[RR + "/payload"] = data(payload)
    data_fds[RR + "/run"] = data(run_id.encode("ascii"))
    data_fds[RR + "/rules"] = data(b"")
    data_fds[RR + "/env"] = data(b"")

    bridge_r, bridge_w = os.pipe()
    status_r, status_w = os.pipe()
    err_r, err_w = os.pipe()
    pipe_fds = [bridge_r, bridge_w, status_r, status_w, err_r, err_w]
    opened.extend(pipe_fds)

    guest = [python or sys.executable, "-I", "-B", RR + "/guest.py", "--bridge-fd", str(bridge_w),
             "--mode", mode, "--cwd", os.path.realpath(cwd),
             *(["--withhold", ",".join(withhold)] if withhold else []), "--", *command]
    built = builder(policy, guest, cwd, data_fds, mode)
    pins.extend(built.fds)
    rules = rules_from_options(built.options)
    _rewrite(data_fds[RR + "/rules"], json.dumps(rules, sort_keys=True).encode("utf-8"))
    _rewrite(data_fds[RR + "/env"], json.dumps(built.env, sort_keys=True).encode("utf-8"))

    program = bwrap or built.argv[0]
    argv = [program, "--json-status-fd", str(status_w), *built.argv[1:]]
    passed = (bridge_w, status_w, *built.fds, *data_fds.values())
    try:
        proc = spawn(argv, env=built.env, pass_fds=passed, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_w)
    except OSError as error:
        raise Refused("cannot start bwrap: %s" % error.strerror) from None
    finally:
        for fd in (bridge_w, status_w, err_w, *built.fds, *data_fds.values()):
            _close(fd)
            if fd in opened:
                opened.remove(fd)
        pins.clear()

    reader = bridge.Reader(MAX_BRIDGE_BYTES)
    status = bytearray()
    errors = bytearray()
    failure: Refused | None = None

    def kill() -> None:
        try:
            proc.kill()
        except OSError:
            pass

    selector = selectors.DefaultSelector()
    try:
        for fd, tag in ((bridge_r, "bridge"), (status_r, "status"), (err_r, "stderr")):
            selector.register(fd, selectors.EVENT_READ, tag)
        while selector.get_map() and failure is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failure = Refused("isolation supervisor deadline exceeded")
                break
            for key, _ in selector.select(remaining):
                try:
                    block = os.read(key.fd, 65536)
                except OSError:
                    block = b""
                if not block:
                    selector.unregister(key.fd)
                    _close(key.fd)
                    opened.remove(key.fd)
                    continue
                if key.data == "bridge" and failure is None:
                    try:
                        reader.feed(block)
                    except bridge.BridgeError as error:
                        failure = Refused("bridge over the size cap" if error.code == "total"
                                          else "bridge refused: %s" % error.code)
                        break
                elif key.data == "status" and failure is None:
                    status += block
                    if len(status) > STATUS_LIMIT:
                        failure = Refused("status stream over the size cap")
                        break
                elif key.data == "stderr" and len(errors) < STDERR_LIMIT:
                    errors += block[:STDERR_LIMIT - len(errors)]
    finally:
        selector.close()
        for fd in list(opened):
            _close(fd)
            opened.remove(fd)
        if failure is not None:
            kill()
    try:
        code = proc.wait(timeout=REAP_TIMEOUT if failure is not None
                         else max(REAP_TIMEOUT, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        kill()
        if failure is None:
            failure = Refused("isolation supervisor deadline exceeded")
        try:
            proc.wait(timeout=REAP_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise failure from None
    if failure is not None:
        raise failure
    try:
        startup_seen, terminal = parse_status(bytes(status))
    except StatusError as error:
        text = _clean(bytes(errors))
        if text:
            _say("census-launcher: bwrap said: " + text)
        _say("census-launcher: status stream rejected: %s" % error)
        raise Refused("bridge incomplete" if not status else "status stream rejected") from None
    if terminal != code:
        _say("census-launcher: terminal exit %d != return code %d" % (terminal, code))
        raise Refused("status exit differs from the return code", startup_seen=True,
                      terminal=terminal)
    try:
        records = reader.finish()
    except bridge.BridgeError as error:
        raise Refused("bridge incomplete" if error.code == "eof"
                      else "bridge refused: %s" % error.code, startup_seen=True,
                      terminal=terminal) from None
    outputs = judge(records, run_id, terminal, mode=mode, withhold=withhold)
    digest = bridge.stream_digest(records)
    if on_records is not None:
        on_records(list(records))
    _emit_evidence(records, digest)
    for rec in records:
        if rec["kind"] == "landlock" and mode == "opt-out" and rec["abi"] >= 1:
            _say("isolate: --allow-no-landlock ignored, landlock is available (ABI %d)"
                 % rec["abi"])
    out = stdout if stdout is not None else getattr(sys.stdout, "buffer", None)
    err = stderr if stderr is not None else getattr(sys.stderr, "buffer", None)
    replay(outputs, out, err)
    if receipt is not None and not receipt.completed(terminal, digest):
        return None
    return terminal


def _rewrite(fd: int, content: bytes) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    view = memoryview(content)
    while view:
        view = view[os.write(fd, bytes(view[:65536])):]
    os.lseek(fd, 0, os.SEEK_SET)


# The environment name through which the self-test receives the run's isolation evidence.
# It is read only here, in the supervisor process, and is absent for every launch but the
# self-test. The guard never sees it: the guard environment is a strict allowlist.
ISOLATION_EVIDENCE_ENV = "RR_ISOLATION_EVIDENCE"


def _emit_evidence(records: Sequence[Mapping], digest: str) -> None:
    """Write the run's landlock, seccomp and bridge objects to the self-test, when asked.

    Active only when ``RR_ISOLATION_EVIDENCE`` names a path (the self-test sets it). The
    objects are taken from the already validated Bridge records, so a hostile guard cannot
    shape them. Any write failure is swallowed: the evidence is advisory, never a verdict.
    """
    path = os.environ.get(ISOLATION_EVIDENCE_ENV)
    if not path:
        return
    land = next((r for r in records if r["kind"] == "landlock"), None)
    sec = next((r for r in records if r["kind"] == "seccomp"), None)
    obj: dict = {"bridge": {"records": len(records), "sha256": digest}}
    if land is not None:
        obj["landlock"] = {k: land[k] for k in
                           ("mode", "abi", "handled", "not_supported", "covered_by") if k in land}
    if sec is not None:
        obj["seccomp"] = {k: sec[k] for k in ("arch", "denied") if k in sec}
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, sort_keys=True)
    except OSError:
        pass


if __name__ == "__main__":
    if sys.argv[1:] == ["--digests"]:
        print(json.dumps(module_digests(), indent=2, sort_keys=True))
    else:
        print("usage: python -m guarddrill.linuxiso.supervisor --digests", file=sys.stderr)
        raise SystemExit(2)
