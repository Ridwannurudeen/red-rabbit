"""The guest shim: the first process inside the ``bwrap`` sandbox.

``bwrap`` starts it as ``python -I -B /.rr/guest.py --bridge-fd N --mode required|opt-out
--cwd DIR [--rule-file F] [--env-file F] [--payload-file F] [--run-file F] [--withhold A,B]
-- COMMAND...``. It runs the thirteen steps of ``STEPS`` in order and refuses at the first
failure: it sends one ``refused`` record and ``end``, starts nothing and exits with 125.

Standard library plus its three sibling modules (``bridge``, ``landlock``, ``seccomp``); it
imports nothing from ``guarddrill`` or ``redrabbit``. It imports everything it needs before
step 5, so that after Landlock (step 6) it needs no file that the policy denies.
"""

from __future__ import annotations

import base64
import ctypes
import errno
import json
import os
import select
import signal
import subprocess
import sys
import time

if __package__:
    from . import bridge, landlock, seccomp
else:  # started as a script from --ro-bind-data: the siblings sit next to this file
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import bridge  # type: ignore[no-redef]
    import landlock  # type: ignore[no-redef]
    import seccomp  # type: ignore[no-redef]

REFUSED = 125
MAX_CHUNK = bridge.MAX_CHUNK
GUARD_OUTPUT_CAP = bridge.GUARD_OUTPUT_CAP
MAX_OUTPUT_RECORDS = bridge.MAX_OUTPUT_RECORDS
OUTPUT_FLUSH_INTERVAL = 0.02
POST_EXIT_DRAIN = 0.1
POST_EXIT_BUDGET = 2.0
MAX_PAYLOAD_BYTES = 1_048_576
REASON_LIMIT = bridge.REASON_LIMIT
RR_DIR = "/.rr"

STEPS: tuple[str, ...] = (
    "hello", "fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
    "seccomp", "report-seccomp", "pipes", "spawn", "output", "wait",
)


class Refuse(Exception):
    """A step failed. ``reason`` is shown to the supervisor only through the step name."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class NoRecord(Exception):
    """The Bridge itself is not usable: exit 125 without a record."""


def clean_reason(text: object) -> str:
    """One line of at most 300 characters; control characters become spaces."""
    out = "".join(" " if (ord(c) < 32 or ord(c) == 127) else c for c in str(text))
    return out[:REASON_LIMIT]


class Context:
    """Everything the steps share."""

    def __init__(self, argv: list[str]) -> None:
        self.bridge_fd = -1
        self.mode = "required"
        self.cwd = "/"
        self.rule_file = RR_DIR + "/rules"
        self.env_file = RR_DIR + "/env"
        self.payload_file = RR_DIR + "/payload"
        self.run_file = RR_DIR + "/run"
        self.withhold: frozenset[str] = frozenset()
        self.command: list[str] = []
        self._parse(argv)
        self.seq = 0
        self.run_id = ""
        self.payload = b""
        self.rules: dict = {}
        self.env: dict[str, str] = {}
        self.syscall = None
        self.prctl = None
        self.program = b""
        self.arch = ""
        self.landlock_record: dict | None = None
        self.pipes: dict[str, int] = {}
        self.proc: subprocess.Popen | None = None
        self.started = False
        self.exit_code = REFUSED
        self.step = ""
        self.found_fds: list[int] = []
        self.closed_fds: list[int] = []

    def _parse(self, argv: list[str]) -> None:
        items = list(argv)
        i = 0
        names = {"--bridge-fd", "--mode", "--cwd", "--rule-file", "--env-file",
                 "--payload-file", "--run-file", "--withhold"}
        seen: set[str] = set()
        while i < len(items):
            tok = items[i]
            if tok == "--":
                self.command = items[i + 1:]
                break
            if tok not in names or tok in seen or i + 1 >= len(items):
                raise NoRecord()
            seen.add(tok)
            value = items[i + 1]
            if tok == "--bridge-fd":
                if not value.isdigit():
                    raise NoRecord()
                self.bridge_fd = int(value)
            elif tok == "--mode":
                if value not in ("required", "opt-out"):
                    raise NoRecord()
                self.mode = value
            elif tok == "--cwd":
                self.cwd = value
            elif tok == "--rule-file":
                self.rule_file = value
            elif tok == "--env-file":
                self.env_file = value
            elif tok == "--payload-file":
                self.payload_file = value
            elif tok == "--run-file":
                self.run_file = value
            else:
                self.withhold = frozenset(v for v in value.split(",") if v)
            i += 2
        if self.bridge_fd < 3 or not self.command:
            raise NoRecord()

    def send(self, kind: str, **fields) -> None:
        data = bridge.encode(self.seq, kind, **fields)
        try:
            bridge.write_all(self.bridge_fd, data, os.write)
        except OSError:
            raise NoRecord() from None
        self.seq += 1


def _read_file(path: str, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > limit:
                raise Refuse("%s is larger than %d bytes" % (path, limit))
        return b"".join(chunks)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- the steps


def step_hello(ctx: Context) -> None:
    try:
        text = _read_file(ctx.run_file, 64).decode("ascii").strip()
    except (OSError, Refuse, UnicodeDecodeError):
        raise NoRecord() from None
    ctx.run_id = text
    try:
        ctx.send("hello", run=text, pid=os.getpid())
    except bridge.BridgeError:
        raise NoRecord() from None


def _open_fds(bridge_fd: int) -> list[int]:
    """The descriptors from 3 up that are open, except the Bridge."""
    try:
        names = os.listdir("/proc/self/fd")
    except OSError:
        names = None
    if names is not None:
        found = sorted(int(n) for n in names if n.isdigit() and int(n) > 2)
    else:
        try:
            limit = os.sysconf("SC_OPEN_MAX")
        except (ValueError, OSError):
            raise Refuse("cannot determine the descriptor limit") from None
        if limit < 3:
            raise Refuse("cannot determine the descriptor limit")
        found = range(3, limit)
    out = []
    for fd in found:
        if fd == bridge_fd:
            continue
        try:
            os.fstat(fd)
        except OSError:
            continue
        out.append(fd)
    return out


def step_fds(ctx: Context) -> None:
    null = os.open("/dev/null", os.O_RDWR | os.O_CLOEXEC)
    try:
        for target in (0, 1, 2):
            if null != target:
                os.dup2(null, target, inheritable=True)
    finally:
        if null > 2:
            os.close(null)
    found = _open_fds(ctx.bridge_fd)
    closed = []
    ctx.found_fds, ctx.closed_fds = found, closed
    for fd in found:
        try:
            os.close(fd)
        except OSError as error:
            raise Refuse("cannot close descriptor %d: %s" % (fd, error)) from None
        closed.append(fd)
    for fd in closed:
        try:
            os.fstat(fd)
        except OSError as error:
            if error.errno == errno.EBADF:
                continue
            raise Refuse("cannot verify descriptor closure: %s" % error) from None
        raise Refuse("descriptor remains open: %d" % fd)


def step_report_fds(ctx: Context) -> None:
    ctx.send("fds", open=ctx.found_fds, closed=ctx.closed_fds)


def _string_list(value, what: str, limit: int = 512) -> list[str]:
    if not isinstance(value, list) or len(value) > limit or not all(
            isinstance(v, str) and 0 < len(v) <= 4096 for v in value):
        raise Refuse("%s is not a bounded list of strings" % what)
    return value


def step_read(ctx: Context) -> None:
    ctx.payload = _read_file(ctx.payload_file, MAX_PAYLOAD_BYTES)
    try:
        rules = json.loads(_read_file(ctx.rule_file, 262144).decode("utf-8"))
        env = json.loads(_read_file(ctx.env_file, 262144).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refuse("the rule or environment file is not valid JSON") from None
    if not isinstance(rules, dict) or set(rules) != {"v", "read_exec", "scratch", "validated"} \
            or rules["v"] != 1:
        raise Refuse("the rule file is off schema")
    for key in ("read_exec", "scratch", "validated"):
        _string_list(rules[key], "rules." + key)
    if not isinstance(env, dict) or len(env) > 512 or not all(
            isinstance(k, str) and isinstance(v, str) and k and "=" not in k and "\x00" not in k
            and "\x00" not in v and len(v) <= 8192 for k, v in env.items()):
        raise Refuse("the environment file is off schema")
    ctx.rules, ctx.env = rules, env


def step_prctl(ctx: Context) -> None:
    # Everything the later steps need from libc and from the seccomp tables is made here,
    # before Landlock narrows what the process can open.
    ctx.syscall = landlock._libc_syscall()
    ctx.prctl = seccomp._libc_prctl()
    ctx.arch = seccomp.current_arch()
    ctx.program = seccomp.build_program(ctx.arch)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(ctypes.c_int(seccomp.PR_SET_DUMPABLE), ctypes.c_ulong(0), ctypes.c_ulong(0),
                  ctypes.c_ulong(0), ctypes.c_ulong(0)) != 0:
        raise Refuse("PR_SET_DUMPABLE failed with errno %d" % ctypes.get_errno())
    if ctx.prctl(seccomp.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0:
        raise Refuse("PR_SET_NO_NEW_PRIVS failed")


def _device_rules() -> dict[str, frozenset[str]]:
    return {path: rights for path, rights in landlock.DEVICE_FILES.items() if os.path.exists(path)}


def step_landlock(ctx: Context) -> None:
    try:
        abi = landlock.detect_abi(ctx.syscall)
    except landlock.LandlockError as error:
        raise Refuse(str(error)) from None
    action = landlock.decide(abi, ctx.mode)
    if action == "refuse":
        raise Refuse("landlock required but unavailable")
    everything = landlock.ordered(landlock.features(landlock.MAX_ABI).all)
    if action == "opt-out":
        ctx.landlock_record = {
            "mode": "opt-out", "abi": 0, "handled": [], "applied": [],
            "not_supported": everything,
            "covered_by": {n: landlock.COVERED_BY[n] for n in everything if n in landlock.COVERED_BY},
        }
        return
    rules = ctx.rules
    read_exec = [p for p in rules["read_exec"] if os.path.lexists(p)]
    scratch = [p for p in rules["scratch"] if os.path.lexists(p)]
    try:
        built = landlock.build_rules(read_exec, scratch, _device_rules(), abi,
                                     validated=rules["validated"])
        done = landlock.apply(built, abi, ctx.syscall, withhold=ctx.withhold)
    except landlock.LandlockError as error:
        raise Refuse(str(error)) from None
    ctx.landlock_record = {
        "mode": "required", "abi": done.abi, "handled": list(done.handled),
        "applied": list(done.applied), "not_supported": list(done.not_supported),
        "covered_by": dict(done.covered_by),
    }


def step_report_landlock(ctx: Context) -> None:
    ctx.send("landlock", **ctx.landlock_record)


def step_seccomp(ctx: Context) -> None:
    try:
        seccomp.install(ctx.program, ctx.prctl)
    except seccomp.SeccompError as error:
        raise Refuse(str(error)) from None


def step_report_seccomp(ctx: Context) -> None:
    ctx.send("seccomp", arch=ctx.arch, denied=list(seccomp.denied_for_arch(ctx.arch)), clone3="ENOSYS")


def step_pipes(ctx: Context) -> None:
    ctx.pipes["in_r"], ctx.pipes["in_w"] = os.pipe()
    ctx.pipes["out_r"], ctx.pipes["out_w"] = os.pipe()
    ctx.pipes["err_r"], ctx.pipes["err_w"] = os.pipe()


def step_spawn(ctx: Context) -> None:
    try:
        ctx.proc = subprocess.Popen(
            ctx.command, stdin=ctx.pipes["in_r"], stdout=ctx.pipes["out_w"],
            stderr=ctx.pipes["err_w"], close_fds=True, start_new_session=False, process_group=0,
            cwd=ctx.cwd, env=ctx.env)
    except (OSError, ValueError) as error:
        raise Refuse("cannot start the command: %s" % error) from None
    finally:
        for name in ("in_r", "out_w", "err_w"):
            try:
                os.close(ctx.pipes.pop(name))
            except (KeyError, OSError):
                pass
    ctx.started = True
    ctx.send("started", argv0=clean_reason(ctx.command[0]))


def step_output(ctx: Context) -> None:
    """Coalesce output and wait for the guard independently of inherited pipe writers."""
    in_w, streams = ctx.pipes.pop("in_w"), {
        ctx.pipes.pop("out_r"): "stdout", ctx.pipes.pop("err_r"): "stderr"}
    sent = {"stdout": 0, "stderr": 0}
    cut = {"stdout": False, "stderr": False}
    notified = {"stdout": False, "stderr": False}
    counts = {"stdout": 0, "stderr": 0}
    pending = {"stdout": bytearray(), "stderr": bytearray()}
    flush_at = {"stdout": None, "stderr": None}
    payload, offset = memoryview(ctx.payload), 0
    writing = True
    pidfd = None
    open_streams = set(streams)
    hung_up: set[int] = set()
    drain_until = drain_end = None

    def flush(name: str) -> None:
        if not pending[name] and (not cut[name] or notified[name]):
            return
        ctx.send("output", stream=name,
                 b64=base64.b64encode(pending[name]).decode("ascii"), truncated=cut[name])
        counts[name] += 1
        notified[name] = cut[name]
        pending[name].clear()
        flush_at[name] = None

    try:
        poller = select.poll()
        if ctx.proc.returncode is None:
            try:
                pidfd = os.pidfd_open(ctx.proc.pid)
            except OSError as error:
                if error.errno != errno.ENOSYS:
                    raise
            if pidfd is not None:
                poller.register(pidfd, select.POLLIN)
        for fd in streams:
            poller.register(fd, select.POLLIN)
        if payload:
            os.set_blocking(in_w, False)
            poller.register(in_w, select.POLLOUT)
        else:
            os.close(in_w)
            writing = False
        while open_streams or ctx.proc.returncode is None:
            now = time.monotonic()
            if ctx.proc.poll() is not None and drain_until is None:
                drain_until = now + POST_EXIT_DRAIN
                drain_end = now + POST_EXIT_BUDGET
                if writing:
                    poller.unregister(in_w)
                    os.close(in_w)
                    writing = False
            for name in pending:
                if flush_at[name] is not None and now >= flush_at[name]:
                    flush(name)
            if drain_until is not None and not open_streams:
                break
            deadlines = [value for value in flush_at.values() if value is not None]
            if drain_until is not None and open_streams - hung_up:
                deadlines.append(drain_until)
            if drain_end is not None and open_streams:
                deadlines.append(drain_end)
            timeout = max(1, int((min(deadlines) - now) * 1000) + 1) if deadlines else None
            if pidfd is None and ctx.proc.returncode is None:
                timeout = min(timeout, 20) if timeout is not None else 20
            # A live writer gets POST_EXIT_DRAIN; every stream, even one that hung up and later
            # got a reopened writer, gets at most POST_EXIT_BUDGET after the guard exits.
            live_due = drain_until is not None and now >= drain_until and bool(open_streams - hung_up)
            all_due = drain_end is not None and now >= drain_end
            events = poller.poll(0 if live_due or all_due else timeout)
            hung_up.update(fd for fd, event in events
                           if fd in open_streams and event & select.POLLHUP)
            if live_due or all_due:
                for fd in (set(open_streams) if all_due else open_streams - hung_up):
                    name = streams[fd]
                    cut[name] = True
                    poller.unregister(fd)
                    os.close(fd)
                    open_streams.remove(fd)
                    flush(name)
            for fd, event in events:
                if fd == pidfd:
                    poller.unregister(pidfd)
                    continue
                if fd == in_w and writing:
                    try:
                        offset += os.write(in_w, bytes(payload[offset:offset + 65536]))
                    except BlockingIOError:
                        continue
                    except OSError:
                        offset = len(payload)
                    if offset >= len(payload):
                        poller.unregister(in_w)
                        os.close(in_w)
                        writing = False
                    continue
                if fd not in open_streams:
                    continue
                name = streams[fd]
                data = os.read(fd, MAX_CHUNK - len(pending[name])) if event & (
                    select.POLLIN | select.POLLHUP | select.POLLERR) else b""
                if not data:
                    poller.unregister(fd)
                    os.close(fd)
                    open_streams.discard(fd)
                    flush(name)
                    continue
                room = GUARD_OUTPUT_CAP - sent[name]
                # Reserve a final record per stream to report bytes discarded by either cap.
                if counts[name] >= MAX_OUTPUT_RECORDS // 2 - 1:
                    room = 0
                chunk = data[:room]
                sent[name] += len(chunk)
                if chunk and not pending[name]:
                    flush_at[name] = time.monotonic() + OUTPUT_FLUSH_INTERVAL
                pending[name].extend(chunk)
                if len(data) > room:
                    cut[name] = True
                if len(pending[name]) == MAX_CHUNK or (cut[name] and not notified[name]):
                    flush(name)
        for name in pending:
            flush(name)
    finally:
        if pidfd is not None:
            os.close(pidfd)
        for fd in open_streams:
            os.close(fd)
        if writing:
            try:
                os.close(in_w)
            except OSError:
                pass


def step_wait(ctx: Context) -> None:
    code = ctx.proc.wait()
    if code >= 0:
        ctx.send("exit", code=code, signal=None)
        ctx.exit_code = code
    else:
        ctx.send("exit", code=None, signal=-code)
        ctx.exit_code = 128 + (-code)
    ctx.send("end", records=ctx.seq)


STEP_FUNCS = {
    "hello": step_hello, "fds": step_fds, "report-fds": step_report_fds, "read": step_read,
    "prctl": step_prctl, "landlock": step_landlock, "report-landlock": step_report_landlock,
    "seccomp": step_seccomp, "report-seccomp": step_report_seccomp, "pipes": step_pipes,
    "spawn": step_spawn, "output": step_output, "wait": step_wait,
}


def _kill_guard(ctx: Context) -> None:
    if ctx.proc is not None:
        try:
            os.killpg(ctx.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            ctx.proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _refuse(ctx: Context, step: str, reason: str) -> int:
    """Send ``refused`` and ``end``; the guard was never started (or is killed)."""
    _kill_guard(ctx)
    try:
        if ctx.started:
            ctx.send("exit", code=None, signal=None)
        else:
            ctx.send("refused", step=step, reason=clean_reason(reason))
        ctx.send("end", records=ctx.seq)
    except (NoRecord, bridge.BridgeError):
        pass
    return REFUSED


def main(argv: list[str]) -> int:
    try:
        ctx = Context(argv)
    except NoRecord:
        return REFUSED
    for name in STEPS:
        ctx.step = name
        try:
            STEP_FUNCS[name](ctx)
        except NoRecord:
            _kill_guard(ctx)
            return REFUSED
        except Refuse as error:
            return _refuse(ctx, name, error.reason)
        except Exception as error:  # noqa: BLE001 - an unexpected fault is a refusal, never a start
            return _refuse(ctx, name, "%s: %s" % (type(error).__name__, error))
    return ctx.exit_code


if __name__ == "__main__":
    os._exit(main(sys.argv[1:]))
