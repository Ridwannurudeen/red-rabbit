"""The supervisor: the trusted process outside the sandbox that starts ``bwrap`` and judges it.

Both the census launcher and the plain ``bwrap`` backend of ``guarddrill.isolate`` call
``run``. A call passes through these stages, in this order:

1. read the payload from standard input (bounded) and check the shim modules against
   ``digests.json``;
2. place the modules, the payload, a new run id, the rule file and the guard environment in
   memory files, and open three pipes (Bridge, status, error output);
3. ask the caller's builder for the validated ``bwrap`` argument list;
4. start ``bwrap`` with the smallest descriptor set, and with no host standard streams;
5. pump the three pipes under one deadline, each pipe with its own cap;
6. judge the result (status stream, Bridge records, exit codes) and only then replay the
   guard's output, publish the receipt and return the guard's exit code.

A refusal kills the sandbox, publishes no completion and returns ``LAUNCHER_FAILURE`` with a
reason from a closed list. The ``bwrap`` status exit is the verdict; the Bridge records are
evidence that has to agree with it.

Every descriptor that this process opens is entered in a ledger the moment it exists, and once
``bwrap`` runs, every way out of the run kills and reaps it.

When the Engine asked for a completion receipt (``RR_LAUNCH_RECEIPT``, see
``guarddrill.isolate.write_launch_receipt``), only a run that was judged and accepted writes it,
with the guard's own exit code. A refusal, or a completion the caller's receipt does not accept,
writes none, so the Engine never reads the launcher's ``LAUNCHER_FAILURE`` as the guard's exit.
"""

from __future__ import annotations

import os
import sys
import json
import math
import time
import base64
import contextlib
import hashlib
import secrets
import tempfile
import re
import selectors
import subprocess
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from .. import isolate as _isolate
from . import MAX_BRIDGE_BYTES, MAX_PAYLOAD_BYTES, SANDBOX_MODULES, bridge, landlock, seccomp

# ------------------------------------------------------------------ constants

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
DIGESTS_FILE = os.path.join(PACKAGE_DIR, "digests.json")
RR = "/.rr"

LAUNCHER_FAILURE = 125
RUN_TIMEOUT = 3600.0
REAP_TIMEOUT = 1.0
STATUS_LIMIT = 65536
STDERR_LIMIT = 16384

# The shim steps whose name may appear in the reason text of a ``refused`` record.
REFUSABLE_STEPS = ("fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
                   "seccomp", "report-seccomp", "pipes", "spawn")

# The self-test names a file here and receives the isolation evidence of the run. Only this
# process reads the variable; the guard environment is an allowlist that never holds it.
ISOLATION_EVIDENCE_ENV = "RR_ISOLATION_EVIDENCE"

_BLOCK = 65536
_RULES_FAIL = "cannot derive the rules from the bwrap argument list"


class Refused(Exception):
    """A refused run. ``reason`` is one of a closed list of texts and never holds guard output."""

    def __init__(self, reason: str, *, detail: str = "", startup_seen: bool = False,
                 terminal: int | None = None) -> None:
        super().__init__(reason)
        self.reason, self.detail = reason, detail  # detail: operator's stderr only, no receipt
        self.startup_seen, self.terminal = startup_seen, terminal


class StatusError(Exception):
    """The ``bwrap --json-status-fd`` stream was malformed, doubled or incomplete."""


@dataclass
class Built:
    """What a builder returns.

    ``argv`` is ``[program, *options]`` with the pinned descriptors in place and ``options``
    the validated option list with real path sources (the Landlock rules come from it).
    ``fds`` are the pinned descriptors; ``env`` is the environment of ``bwrap`` and the guard.
    """

    argv: list[str]
    options: list[str]
    # descriptors the builder opened, which the parent must close after the start
    fds: list[int]
    # the environment for ``bwrap`` and, through it, for the guard
    env: dict[str, str]


# ``builder(policy, guest_command, cwd, data_fds, mode)`` returns a ``Built``.
Builder = Callable[..., Built]


def _close(fd: int) -> None:
    """Close ``fd``; a descriptor that is already gone is not an error."""
    try:
        os.close(fd)
    except OSError:
        return


def _say(message: str) -> None:
    """Write one line to this process's standard error, ignoring a stream that cannot take it."""
    try:
        print(message, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        return


class _Owned:
    """Ledger of the descriptors this process owns; each is closed once, on whichever path."""

    def __init__(self) -> None:
        self._held: list[int] = []

    def add(self, fd: int) -> int:
        self._held.append(fd)
        return fd

    def add_pair(self, pair: tuple[int, int]) -> tuple[int, int]:
        self._held.extend(pair)
        return pair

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
    return b"\n".join(data.split(b"\r\n"))


def _digest(content: bytes) -> str:
    return hashlib.sha256(normalise(content)).hexdigest()


def _slurp(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def module_digests(directory: str = PACKAGE_DIR) -> dict[str, str]:
    return {name: _digest(_slurp(os.path.join(directory, name))) for name in SANDBOX_MODULES}


def load_digests(path: str = DIGESTS_FILE) -> dict[str, str]:
    with open(path, encoding="utf-8") as handle:
        loaded = json.load(handle)
    if not isinstance(loaded, dict) or set(loaded) != set(SANDBOX_MODULES):
        raise ValueError("digests.json is off schema")
    if not all(isinstance(value, str) and len(value) == 64 for value in loaded.values()):
        raise ValueError("digests.json is off schema")
    return loaded


def verified_modules(directory: str = PACKAGE_DIR,
                     digests: Mapping[str, str] | None = None) -> dict[str, bytes]:
    """The bytes of every sandbox module whose digest matches; otherwise raise ``Refused``."""
    try:
        expected = load_digests() if digests is None else dict(digests)
    except (OSError, ValueError):
        raise Refused("module digest list unreadable") from None
    return {name: _checked_module(directory, name, expected.get(name))
            for name in SANDBOX_MODULES}


def _checked_module(directory: str, name: str, wanted: str | None) -> bytes:
    try:
        raw = _slurp(os.path.join(directory, name))
    except OSError:
        raise Refused("module %s unreadable" % name) from None
    if wanted != _digest(raw):
        raise Refused("module digest mismatch")
    return normalise(raw)


def read_payload(stream, limit: int = MAX_PAYLOAD_BYTES) -> bytes:
    """At most ``limit`` bytes from ``stream``. More, or a read that fails, is a refusal."""
    if stream is None:
        return b""
    gathered = bytearray()
    try:
        block = stream.read(_BLOCK)
        while block:
            gathered += block
            if len(gathered) > limit:
                raise Refused("payload over the size cap")
            block = stream.read(_BLOCK)
    except (OSError, ValueError):
        raise Refused("payload unreadable") from None
    return bytes(gathered)


def _write_all(fd: int, content: bytes) -> None:
    view = memoryview(content)
    while len(view):
        view = view[os.write(fd, bytes(view[:_BLOCK])):]


def _new_memory_file() -> int:
    if hasattr(os, "memfd_create"):
        return os.memfd_create("rr-data", 0)
    with tempfile.TemporaryFile() as scratch:  # pragma: no cover - not Linux
        return os.dup(scratch.fileno())


def make_data_fd(content: bytes) -> int:
    """A descriptor that holds ``content``, positioned at 0 (for ``--ro-bind-data``)."""
    fd = _new_memory_file()
    try:
        _write_all(fd, content)
        os.lseek(fd, 0, os.SEEK_SET)
    except BaseException:
        _close(fd)
        raise
    return fd


def _refill(fd: int, content: bytes) -> None:
    """Replace the content of a data descriptor and rewind it."""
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
    bind destination counts as validated. A fresh ``--proc /proc`` adds a read-only rule for
    ``/proc`` only when the same list also holds ``--unshare-all`` (a private PID namespace)
    and ``--cap-drop ALL`` (no capability can lift the shim's non-dumpability), and nothing
    later is mounted at or below ``/proc``. With that rule, PID 1 and shim ``cmdline`` and
    ``status``, ``mountinfo``, ``/proc/cmdline`` and ``/proc/sys`` are readable; PID 1's
    ``environ``, ``maps``, ``mem`` and the ``fd``, ``root`` and ``cwd`` links are denied by
    Landlock ptrace scoping, and the shim's by non-dumpable plus no capabilities. An option
    that this function does not know is a refusal: policy is never guessed.
    """
    read_exec: list[str] = []
    scratch: list[str] = []
    validated: list[str] = []
    private_pids = fresh_proc = no_caps = False
    queue = deque(options)
    while queue:
        option = queue.popleft()
        if option == "--":
            break
        if option in _NO_VALUE:
            private_pids = private_pids or option == "--unshare-all"
            continue
        if option in _ONE_VALUE:
            arity = 1
        elif option in _TWO_VALUES or option in _FD_BINDS:
            arity = 2
        else:
            raise Refused(_RULES_FAIL)
        if len(queue) < arity:
            raise Refused(_RULES_FAIL)
        operands = [queue.popleft() for _ in range(arity)]
        if arity == 1:
            value = operands[0]
            if option in ("--tmpfs", "--proc", "--dev") and _under_proc(value):
                fresh_proc = False
            if option == "--proc" and value == "/proc":
                fresh_proc = True
            if option == "--cap-drop" and value == "ALL":
                no_caps = True
        else:
            dest = operands[1]
            if option != "--setenv" and _under_proc(dest):
                fresh_proc = False
            if option in _READ_BINDS or _FD_BINDS.get(option) == "read":
                read_exec.append(dest)
                validated.append(dest)
            elif option in _WRITE_BINDS or _FD_BINDS.get(option) == "write":
                scratch.append(dest)
                validated.append(dest)
    if private_pids and fresh_proc and no_caps:
        read_exec.append("/proc")
        validated.append("/proc")
    rules = {"read_exec": read_exec, "scratch": scratch, "validated": validated}
    return {"v": 1, **{key: list(dict.fromkeys(paths)) for key, paths in rules.items()}}


def data_bind_options(data_fds: Mapping[str, int]) -> list[str]:
    return [token for dest, fd in data_fds.items() for token in ("--ro-bind-data", str(fd), dest)]


def _without_proc_mounts(head: list[str]) -> list[str]:
    """``head`` minus every ``--proc <dest>`` pair."""
    kept: list[str] = []
    swallow = False
    for index, token in enumerate(head):
        if swallow:
            swallow = False
        elif token == "--proc" and index + 1 < len(head):
            swallow = True
        else:
            kept.append(token)
    return kept


def make_path_builder(base_build: Callable[..., list[str]], data_fds: Mapping[str, int],
                      mode: str) -> Callable[..., list[str]]:
    """Wrap a path-argv builder. Add the data binds; in opt-out mode drop ``--proc <dest>``."""

    def build(cwd: str, command: list[str], *args, **kwargs) -> list[str]:
        argv = list(base_build(cwd, command, *args, **kwargs))
        try:
            split = argv.index("--")
        except ValueError:
            split = len(argv)
        tail = argv[split:]
        head = _without_proc_mounts(argv[:split]) if mode == "opt-out" else argv[:split]
        return [head[0], *data_bind_options(data_fds), *head[1:], *tail]

    return build


# ------------------------------------------------------------------ the status stream

_STARTUP_KEYS = frozenset({"child-pid", "cgroup-namespace", "ipc-namespace", "mnt-namespace",
                           "net-namespace", "pid-namespace", "user-namespace", "uts-namespace"})
_MAX_PID = 2147483647


def _object_without_duplicates(pairs):
    listed = list(pairs)
    merged = dict(listed)
    if len(merged) < len(listed):
        raise StatusError("duplicate status key")
    return merged


def _check_startup(document: dict) -> None:
    unknown = set(document) - _STARTUP_KEYS
    if unknown or "child-pid" not in document:
        raise StatusError("expected the startup status keys")
    if not all(type(number) is int and number > 0 for number in document.values()):
        raise StatusError("startup PID and namespace IDs must be positive integers")
    if _MAX_PID < document["child-pid"]:
        raise StatusError("child-pid is outside the PID range")


def _terminal_code(document: dict) -> int:
    if list(document) != ["exit-code"]:
        raise StatusError("expected only the terminal exit-code")
    code = document["exit-code"]
    if type(code) is not int or code < 0 or code > 255:
        raise StatusError("exit-code is not an integer shell exit status")
    return code


def _status_text(raw: bytes) -> str:
    if len(raw) > STATUS_LIMIT:
        raise StatusError("status stream exceeds the bound")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise StatusError("status stream is not UTF-8") from None


_GAP = re.compile("[ \t\r\n]*")


def _documents(text: str):
    """Yield each JSON object of ``text`` in order. The caller judges a document before the
    whitespace that must follow it is checked."""
    decoder = json.JSONDecoder(object_pairs_hook=_object_without_duplicates)
    pos = _GAP.match(text, 0).end()
    while pos < len(text):
        try:
            document, end = decoder.raw_decode(text, pos)
        except (ValueError, RecursionError):
            raise StatusError("malformed status document") from None
        if not isinstance(document, dict):
            raise StatusError("status document is not an object")
        yield document
        pos = _GAP.match(text, end).end()
        if pos == end < len(text):
            raise StatusError("status documents are not separated by whitespace")


def parse_status(raw: bytes) -> tuple[bool, int]:
    """Parse a startup document then one terminal document (compact or pretty JSON).

    Returns ``(True, exit_code)``; anything else raises ``StatusError``. A document that nests
    deeper than the decoder can follow is malformed, not a crash.
    """
    code: int | None = None
    for index, document in enumerate(_documents(_status_text(raw))):
        if index == 0:
            _check_startup(document)
        elif index == 1:
            code = _terminal_code(document)
        else:
            raise StatusError("status document after the terminal event")
    if code is None:
        raise StatusError("expected one startup and one terminal event")
    return True, code


# ------------------------------------------------------------------ judging the records


def _exit_code_of(record: Mapping) -> int | None:
    code, signal_number = record["code"], record["signal"]
    if code is not None:
        return code
    return None if signal_number is None else 128 + signal_number


def _first_refusal(records: Sequence[Mapping], status_exit: int) -> None:
    """Raise the ``Refused`` that matches the first ``refused`` record, if there is one."""
    refusal = next((r for r in records if r["kind"] == "refused"), None)
    if refusal is None:
        return
    step, reason = refusal["step"], refusal["reason"]
    seen = {"startup_seen": True, "terminal": status_exit}
    if step == "landlock" and reason.startswith("landlock required but unavailable"):
        raise Refused("landlock required but unavailable", **seen)
    if step not in REFUSABLE_STEPS:
        raise Refused("isolation step refused", **seen)
    raise Refused("isolation step refused: %s" % step, detail=reason, **seen)


def _landlock_evidence_holds(land: Mapping, mode: str, withhold: Sequence[str]) -> bool:
    abi = land["abi"]
    effective = "required" if abi >= 1 else mode
    if land["mode"] != effective:
        return False
    if effective == "opt-out":
        return abi == 0 and not land["handled"] and not land["applied"]
    wanted = landlock.ordered(landlock.features(abi).all - set(withhold))
    return bool(wanted) and land["handled"] == wanted and "/tmp" in land["applied"]


def _seccomp_evidence_holds(sec: Mapping) -> bool:
    try:
        arch = seccomp.current_arch()
        denied = list(seccomp.denied_for_arch(arch))
    except seccomp.SeccompError:  # a host with no table cannot have produced this record
        return False
    return sec["arch"] == arch and sec["denied"] == denied


def _evidence_holds(land: Mapping, sec: Mapping, fds: Mapping, mode: str,
                    withhold: Sequence[str]) -> bool:
    """True when the shim's own evidence matches this policy. The architecture is asked last."""
    return (mode in ("required", "opt-out")
            and _landlock_evidence_holds(land, mode, withhold)
            and fds["open"] == fds["closed"]
            and _seccomp_evidence_holds(sec))


def judge(records: Sequence[Mapping], run_id: str, status_exit: int, *,
          mode: str = "required", withhold: Sequence[str] = ()) -> list[Mapping]:
    """Check the Bridge records against the run id, the isolation evidence and the status exit.

    Returns the ``output`` records, or raises ``Refused`` with a closed reason.
    """
    def refusal(reason: str) -> Refused:
        return Refused(reason, startup_seen=True, terminal=status_exit)

    if not records or records[0]["kind"] != "hello":
        raise refusal("bridge incomplete")
    if records[0]["run"] != run_id:
        raise refusal("bridge refused: run id")
    _first_refusal(records, status_exit)
    kinds = [record["kind"] for record in records]
    if "started" not in kinds or "exit" not in kinds:
        raise refusal("bridge incomplete")
    started_at = kinds.index("started")
    if any(kinds.count(kind) != 1 or kinds.index(kind) >= started_at
           for kind in ("landlock", "seccomp", "fds")):
        raise refusal("bridge refused: isolation evidence")
    land, sec, fds = (records[kinds.index(kind)] for kind in ("landlock", "seccomp", "fds"))
    if not _evidence_holds(land, sec, fds, mode, withhold):
        raise refusal("bridge refused: isolation evidence")
    if _exit_code_of(records[kinds.index("exit")]) != status_exit:
        raise refusal("exit record differs from the status exit")
    return [record for record in records if record["kind"] == "output"]


def _tolerating_io(action: Callable[[], object]) -> None:
    """Run ``action``; an ``OSError`` or ``ValueError`` from it is dropped."""
    try:
        action()
    except (OSError, ValueError):
        return


def replay(outputs: Sequence[Mapping], out, err) -> None:
    """Write the decoded output records to the given binary streams, then flush both."""
    for record in outputs:
        sink = err if record["stream"] != "stdout" else out
        if sink is not None:
            _tolerating_io(lambda: sink.write(base64.b64decode(record["b64"].encode("ascii"))))
    for sink in (out, err):
        if sink is not None:
            _tolerating_io(sink.flush)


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
    for kind, keys in (("landlock", ("mode", "abi", "handled", "not_supported", "covered_by")),
                       ("seccomp", ("arch", "denied"))):
        if kind in by_kind:
            evidence[kind] = {k: by_kind[kind][k] for k in keys if k in by_kind[kind]}
    with contextlib.suppress(OSError), open(target, "w", encoding="utf-8") as handle:
        json.dump(evidence, handle, sort_keys=True)


# ------------------------------------------------------------------ running bwrap


def _clean(text: bytes, limit: int = 1500) -> str:
    decoded = text.decode("utf-8", errors="replace")
    printable = "".join(ch if ch == "\n" or (32 <= ord(ch) and ord(ch) != 127) else " "
                        for ch in decoded)
    return printable[:limit].strip()


def _checked_budget(timeout: float | None) -> float:
    """The run's time budget. The range test comes first, so a huge integer cannot overflow."""
    budget = RUN_TIMEOUT if timeout is None else timeout
    if isinstance(budget, bool) or not isinstance(budget, (int, float)):
        raise Refused("isolation supervisor timeout is invalid")
    if not 0 < budget <= 3600 or not math.isfinite(budget):
        raise Refused("isolation supervisor timeout is invalid")
    return budget


class _Collected:
    """What the pump gathered from the three pipes."""

    def __init__(self) -> None:
        self.reader = bridge.Reader(MAX_BRIDGE_BYTES)
        self.status = bytearray()
        self.errors = bytearray()

    def take(self, label: str, block: bytes) -> Refused | None:
        """Add a block read from the pipe called ``label``; say whether it breaks a rule."""
        if label == "bridge":
            try:
                self.reader.feed(block)
            except bridge.BridgeError as error:
                if error.code == "total":
                    return Refused("bridge over the size cap")
                return Refused("bridge refused: %s" % error.code)
        elif label == "status":
            self.status += block
            if len(self.status) > STATUS_LIMIT:
                return Refused("status stream over the size cap")
        else:
            room = STDERR_LIMIT - len(self.errors)
            if room > 0:
                self.errors += block[:room]
        return None


def _read_block(fd: int, label: str) -> tuple[bytes | None, Refused | None]:
    """One read. ``None`` asks for a retry. Failing to read evidence is a refusal; failing to
    read stderr only ends that stream."""
    try:
        return os.read(fd, _BLOCK), None
    except (BlockingIOError, InterruptedError):
        return None, None
    except OSError:
        if label == "stderr":
            return b"", None
        return b"", Refused("bridge incomplete")


def _watch_all(selector, channels: Mapping[str, int]) -> None:
    for label in channels:
        selector.register(channels[label], selectors.EVENT_READ, label)


def _pump(owned: _Owned, channels: Mapping[str, int],
          deadline: float) -> tuple[_Collected, Refused | None]:
    """Read the three pipes until each ends or one breaks a rule. Closes them all on the way out."""
    collected = _Collected()
    selector = selectors.DefaultSelector()
    problem: Refused | None = None
    try:
        _watch_all(selector, channels)
        while problem is None and selector.get_map():
            left = deadline - time.monotonic()
            if left > 0:
                ready = selector.select(left)
            else:
                problem = Refused("isolation supervisor deadline exceeded")
                break
            for key, _events in ready:
                block, problem = _read_block(key.fd, key.data)
                if problem is not None:
                    break
                if block is None:
                    continue
                if block:
                    problem = collected.take(key.data, block)
                    if problem is not None:
                        break
                else:
                    selector.unregister(key.fd)
                    owned.release(key.fd)
    finally:
        selector.close()
        owned.release_all()
    return collected, problem


def _stop(proc) -> None:
    """Kill ``proc`` and wait for it for at most ``REAP_TIMEOUT``; nothing here may raise."""
    for action in (proc.kill, lambda: proc.wait(timeout=REAP_TIMEOUT)):
        try:
            action()
        except (OSError, subprocess.TimeoutExpired):
            pass


def _reap(proc, deadline: float,
          problem: Refused | None) -> tuple[int | None, Refused | None]:
    """Wait for ``bwrap``. Both waits are bounded; ``(None, problem)`` means it never died."""
    if problem is None:
        patience = max(REAP_TIMEOUT, deadline - time.monotonic())
    else:
        _stop_kill(proc)
        patience = REAP_TIMEOUT
    try:
        return proc.wait(timeout=patience), problem
    except subprocess.TimeoutExpired:
        _stop_kill(proc)
        problem = problem or Refused("isolation supervisor deadline exceeded")
    try:
        return proc.wait(timeout=REAP_TIMEOUT), problem
    except subprocess.TimeoutExpired:
        return None, problem


def _stop_kill(proc) -> None:
    with contextlib.suppress(OSError):
        proc.kill()


def _open_data_fds(owned: _Owned, modules: Mapping[str, bytes], payload: bytes,
                   run_id: str) -> dict[str, int]:
    """One memory file per module, then the payload, the run id, empty rules and environment."""
    files = [*modules.items(), ("payload", payload), ("run", run_id.encode("ascii")),
             ("rules", b""), ("env", b"")]
    return {RR + "/" + name: owned.add(make_data_fd(content)) for name, content in files}


def _open_channels(owned: _Owned) -> dict[str, tuple[int, int]]:
    """The Bridge, status and stderr pipes as ``name -> (read end, write end)``, each pair on
    the ledger as soon as it exists."""
    return {name: owned.add_pair(os.pipe()) for name in ("bridge", "status", "stderr")}


def _report_refusal(refusal: Refused, receipt) -> int:
    suffix = " (%s)" % refusal.detail if refusal.detail else ""
    _say("census-launcher: %s%s" % (refusal.reason, suffix))
    if receipt is None:
        return LAUNCHER_FAILURE
    receipt.failed(refusal.startup_seen, refusal.terminal, refusal.reason)
    return LAUNCHER_FAILURE


def run(policy,
        command: list[str],
        cwd: str,
        receipt,
        *,
        builder: Builder,
        spawn=subprocess.Popen,
        stdin=None,
        stdout=None,
        stderr=None,
        python: str | None = None,
        directory: str = PACKAGE_DIR,
        digests: Mapping[str, str] | None = None,
        bwrap: str | None = None,
        withhold: Sequence[str] = (),
        on_records: Callable[[list], None] | None = None,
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
    # The Engine's completion receipt request, taken out of this process's environment first.
    request = _isolate.take_launch_receipt()
    try:
        code = _supervise(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr,
                          python, directory, digests, bwrap, mode, owned, withhold, on_records,
                          timeout)
    except Refused as refusal:
        owned.release_all()
        return _report_refusal(refusal, receipt)
    except BaseException:
        owned.release_all()
        raise
    if code is None:  # the run was not accepted: no receipt, whatever the exit codes were
        return LAUNCHER_FAILURE
    _isolate.write_launch_receipt(request, code)
    return code


def _launch(spawn, argv: list[str], env, inherited: tuple, err_fd: int):
    """Start the sandbox with no host standard streams. A failed start is a refusal."""
    try:
        return spawn(argv, env=env, pass_fds=inherited, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err_fd)
    except OSError as error:
        raise Refused("cannot start bwrap: %s" % error.strerror) from None


def _supervise(policy, command, cwd, receipt, builder, spawn, stdin, stdout, stderr, python,
               directory, digests, bwrap, mode, owned, withhold, on_records,
               timeout) -> int | None:
    deadline = time.monotonic() + _checked_budget(timeout)
    payload = read_payload(stdin if stdin is not None else getattr(sys.stdin, "buffer", None))
    modules = verified_modules(directory, digests)
    run_id = secrets.token_hex(16)
    data_fds = _open_data_fds(owned, modules, payload, run_id)
    channels = _open_channels(owned)
    bridge_w, status_w, err_w = (channels[name][1] for name in ("bridge", "status", "stderr"))

    shim = [python or sys.executable, "-I", "-B", RR + "/guest.py", "--bridge-fd", str(bridge_w),
            "--mode", mode, "--cwd", os.path.realpath(cwd)]
    if withhold:
        shim += ["--withhold", ",".join(withhold)]
    built = builder(policy, [*shim, "--", *command], cwd, data_fds, mode)
    for fd in built.fds:
        owned.add(fd)
    rules = rules_from_options(built.options)
    _refill(data_fds[RR + "/rules"], json.dumps(rules, sort_keys=True).encode("utf-8"))
    _refill(data_fds[RR + "/env"], json.dumps(built.env, sort_keys=True).encode("utf-8"))

    argv = [bwrap or built.argv[0], "--json-status-fd", str(status_w), *built.argv[1:]]
    inherited = (bridge_w, status_w, *built.fds, *data_fds.values())
    child_side = (bridge_w, status_w, err_w, *built.fds, *data_fds.values())
    proc = None
    try:
        try:
            proc = _launch(spawn, argv, built.env, inherited, err_w)
        finally:
            for fd in child_side:
                owned.release(fd)
        collected, problem = _pump(owned, {name: channels[name][0] for name in channels},
                                   deadline)
        code, problem = _reap(proc, deadline, problem)
    except BaseException:
        if proc is not None:
            _stop(proc)
        raise
    if problem is not None:
        raise problem
    return _conclude(collected, code, mode, run_id, withhold, on_records, receipt, stdout,
                     stderr)


def _status_exit(collected: _Collected, code: int) -> int:
    """The terminal exit of the status stream, which must be the one ``bwrap`` returned."""
    try:
        _started, terminal = parse_status(bytes(collected.status))
    except StatusError as error:
        said = _clean(bytes(collected.errors))
        if said:
            _say("census-launcher: bwrap said: " + said)
        _say("census-launcher: status stream rejected: %s" % error)
        raise Refused("status stream rejected" if collected.status
                      else "bridge incomplete") from None
    if code != terminal:
        _say("census-launcher: terminal exit %d != return code %d" % (terminal, code))
        raise Refused("status exit differs from the return code", startup_seen=True,
                      terminal=terminal)
    return terminal


def _conclude(collected: _Collected, code: int, mode: str, run_id: str, withhold, on_records,
              receipt, stdout, stderr) -> int | None:
    """Judge the finished run; when every check holds, deliver its output and its receipt.

    Returns the terminal exit, or None when the caller's receipt did not accept the completion.
    """
    terminal = _status_exit(collected, code)
    try:
        records = collected.reader.finish()
    except bridge.BridgeError as error:
        reason = "bridge incomplete" if error.code == "eof" else "bridge refused: %s" % error.code
        raise Refused(reason, startup_seen=True, terminal=terminal) from None
    digest = bridge.stream_digest(records)
    outputs = judge(records, run_id, terminal, mode=mode, withhold=withhold)
    if on_records:
        on_records(list(records))
    _emit_evidence(records, digest)
    land = next((r for r in records if r["kind"] == "landlock"), None)
    if land is not None and mode == "opt-out" and land["abi"] >= 1:
        _say("isolate: --allow-no-landlock ignored, landlock is available (ABI %d)"
             % land["abi"])
    replay(outputs, stdout if stdout is not None else getattr(sys.stdout, "buffer", None),
           stderr if stderr is not None else getattr(sys.stderr, "buffer", None))
    accepted = receipt is None or receipt.completed(terminal, digest)
    return terminal if accepted else None


def _digest_command(args: list[str]) -> int:
    if args != ["--digests"]:
        print("usage: python -m guarddrill.linuxiso.supervisor --digests", file=sys.stderr)
        return 2
    print(json.dumps(module_digests(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(_digest_command(sys.argv[1:]))
