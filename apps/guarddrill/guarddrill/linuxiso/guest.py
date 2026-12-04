"""The guest shim: the first process inside the ``bwrap`` sandbox.

``bwrap`` starts it as::

    python -I -B /.rr/guest.py --bridge-fd N --mode required|opt-out --cwd DIR
        [--rule-file F] [--env-file F] [--payload-file F] [--run-file F] [--withhold A,B]
        -- COMMAND...

It walks the thirteen names in ``STEPS`` in order. The first failure ends the run: the shim
sends one ``refused`` record and ``end``, starts nothing (or kills what it started) and exits
with 125. A bad command line or a broken Bridge ends it with 125 and no record at all.

Only the standard library and the sibling modules ``bridge``, ``landlock`` and ``seccomp`` are
imported, never anything from ``guarddrill`` or ``redrabbit``. Every import happens at the top
of this file, before the Landlock step, so no later step needs a file the policy denies.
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
else:  # started from a --ro-bind-data copy: the sibling modules sit beside this file
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import bridge  # type: ignore[no-redef]
    import landlock  # type: ignore[no-redef]
    import seccomp  # type: ignore[no-redef]

REFUSED = 125
MAX_CHUNK = bridge.MAX_CHUNK
GUARD_OUTPUT_CAP = bridge.GUARD_OUTPUT_CAP
MAX_OUTPUT_RECORDS = bridge.MAX_OUTPUT_RECORDS
REASON_LIMIT = bridge.REASON_LIMIT
OUTPUT_FLUSH_INTERVAL = 0.02
POST_EXIT_DRAIN = 0.1
POST_EXIT_BUDGET = 2.0
MAX_PAYLOAD_BYTES = 1_048_576
RR_DIR = "/.rr"

_CONFIG_LIMIT = 262144
_BLOCK = 65536
_NO_POLL_TICK_MS = 20

STEPS: tuple[str, ...] = (
    "hello", "fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
    "seccomp", "report-seccomp", "pipes", "spawn", "output", "wait",
)


class Refuse(Exception):
    """A step failed. The supervisor sees the step name and a short, cleaned reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class NoRecord(Exception):
    """The Bridge or the command line is unusable, so the shim exits 125 without a record."""


def clean_reason(text: object) -> str:
    """Return the text on one line (control characters become spaces), cut at the limit."""
    flat = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in str(text))
    return flat[:REASON_LIMIT]


# ------------------------------------------------------------------ the shared state

_VALUE_OPTIONS = ("--bridge-fd", "--mode", "--cwd", "--rule-file", "--env-file",
                  "--payload-file", "--run-file", "--withhold")


class Context:
    """The command line of the shim and everything its steps hand to each other."""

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
        self._parse(list(argv))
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

    def _parse(self, args: list[str]) -> None:
        given: set[str] = set()
        pos = 0
        while pos < len(args):
            option = args[pos]
            if option == "--":
                self.command = args[pos + 1:]
                break
            if option not in _VALUE_OPTIONS or option in given or pos + 1 >= len(args):
                raise NoRecord()
            given.add(option)
            self._set(option, args[pos + 1])
            pos += 2
        if self.bridge_fd < 3 or not self.command:
            raise NoRecord()

    def _set(self, option: str, value: str) -> None:
        if option == "--bridge-fd":
            if not value.isdigit():
                raise NoRecord()
            self.bridge_fd = int(value)
        elif option == "--mode":
            if value not in ("required", "opt-out"):
                raise NoRecord()
            self.mode = value
        elif option == "--withhold":
            self.withhold = frozenset(name for name in value.split(",") if name)
        else:
            attribute = {"--cwd": "cwd", "--rule-file": "rule_file", "--env-file": "env_file",
                         "--payload-file": "payload_file", "--run-file": "run_file"}[option]
            setattr(self, attribute, value)

    def send(self, kind: str, **fields) -> None:
        """Encode one record, write it to the Bridge and count it."""
        frame = bridge.encode(self.seq, kind, **fields)
        try:
            bridge.write_all(self.bridge_fd, frame, os.write)
        except OSError:
            raise NoRecord() from None
        self.seq += 1


def _read_file(path: str, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        parts: list[bytes] = []
        size = 0
        while True:
            block = os.read(fd, _BLOCK)
            if not block:
                return b"".join(parts)
            size += len(block)
            if size > limit:
                raise Refuse("%s is larger than %d bytes" % (path, limit))
            parts.append(block)
    finally:
        os.close(fd)


# ------------------------------------------------------------------ steps 1 to 4


def step_hello(ctx: Context) -> None:
    try:
        ctx.run_id = _read_file(ctx.run_file, 64).decode("ascii").strip()
        ctx.send("hello", run=ctx.run_id, pid=os.getpid())
    except (OSError, Refuse, UnicodeDecodeError, bridge.BridgeError):
        raise NoRecord() from None


def _open_fds(bridge_fd: int) -> list[int]:
    """The open descriptors from 3 up, except the Bridge (all of them, however high)."""
    try:
        candidates = sorted(int(name) for name in os.listdir("/proc/self/fd")
                            if name.isdigit() and int(name) > 2)
    except OSError:
        try:
            ceiling = os.sysconf("SC_OPEN_MAX")
        except (ValueError, OSError):
            raise Refuse("cannot determine the descriptor limit") from None
        if ceiling < 3:
            raise Refuse("cannot determine the descriptor limit")
        candidates = range(3, ceiling)
    found = []
    for fd in candidates:
        if fd == bridge_fd:
            continue
        try:
            os.fstat(fd)
        except OSError:
            continue
        found.append(fd)
    return found


def step_fds(ctx: Context) -> None:
    null = os.open("/dev/null", os.O_RDWR | os.O_CLOEXEC)
    try:
        for target in (0, 1, 2):
            if null != target:
                os.dup2(null, target, inheritable=True)
    finally:
        if null > 2:
            os.close(null)
    ctx.found_fds = _open_fds(ctx.bridge_fd)
    ctx.closed_fds = []
    for fd in ctx.found_fds:
        try:
            os.close(fd)
        except OSError as error:
            raise Refuse("cannot close descriptor %d: %s" % (fd, error)) from None
        ctx.closed_fds.append(fd)
    for fd in ctx.closed_fds:
        try:
            os.fstat(fd)
        except OSError as error:
            if error.errno != errno.EBADF:
                raise Refuse("cannot verify descriptor closure: %s" % error) from None
        else:
            raise Refuse("descriptor remains open: %d" % fd)


def step_report_fds(ctx: Context) -> None:
    ctx.send("fds", open=ctx.found_fds, closed=ctx.closed_fds)


def _bounded_strings(value, what: str) -> None:
    ok = (isinstance(value, list) and len(value) <= 512
          and all(isinstance(item, str) and 0 < len(item) <= 4096 for item in value))
    if not ok:
        raise Refuse("%s is not a bounded list of strings" % what)


def _env_is_sound(env) -> bool:
    if not isinstance(env, dict) or len(env) > 512:
        return False
    for name, value in env.items():
        if not (isinstance(name, str) and isinstance(value, str)):
            return False
        if not name or "=" in name or "\x00" in name or "\x00" in value or len(value) > 8192:
            return False
    return True


def step_read(ctx: Context) -> None:
    ctx.payload = _read_file(ctx.payload_file, MAX_PAYLOAD_BYTES)
    try:
        rules = json.loads(_read_file(ctx.rule_file, _CONFIG_LIMIT).decode("utf-8"))
        env = json.loads(_read_file(ctx.env_file, _CONFIG_LIMIT).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refuse("the rule or environment file is not valid JSON") from None
    if (not isinstance(rules, dict) or set(rules) != {"v", "read_exec", "scratch", "validated"}
            or rules["v"] != 1):
        raise Refuse("the rule file is off schema")
    for key in ("read_exec", "scratch", "validated"):
        _bounded_strings(rules[key], "rules." + key)
    if not _env_is_sound(env):
        raise Refuse("the environment file is off schema")
    ctx.rules, ctx.env = rules, env


# ------------------------------------------------------------------ steps 5 to 9


def step_prctl(ctx: Context) -> None:
    # Everything the later steps need from libc and the seccomp tables is built now, before
    # Landlock narrows what this process may open.
    ctx.syscall = landlock._libc_syscall()
    ctx.prctl = seccomp._libc_prctl()
    ctx.arch = seccomp.current_arch()
    ctx.program = seccomp.build_program(ctx.arch)
    libc = ctypes.CDLL(None, use_errno=True)
    zero = ctypes.c_ulong(0)
    if libc.prctl(ctypes.c_int(seccomp.PR_SET_DUMPABLE), zero, zero, zero, zero) != 0:
        raise Refuse("PR_SET_DUMPABLE failed with errno %d" % ctypes.get_errno())
    if ctx.prctl(seccomp.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0:
        raise Refuse("PR_SET_NO_NEW_PRIVS failed")


def _present_devices() -> dict[str, frozenset[str]]:
    return {path: rights for path, rights in landlock.DEVICE_FILES.items()
            if os.path.exists(path)}


def _opt_out_evidence() -> dict:
    every = landlock.ordered(landlock.features(landlock.MAX_ABI).all)
    return {"mode": "opt-out", "abi": 0, "handled": [], "applied": [], "not_supported": every,
            "covered_by": {name: landlock.COVERED_BY[name] for name in every
                           if name in landlock.COVERED_BY}}


def step_landlock(ctx: Context) -> None:
    try:
        abi = landlock.detect_abi(ctx.syscall)
    except landlock.LandlockError as error:
        raise Refuse(str(error)) from None
    action = landlock.decide(abi, ctx.mode)
    if action == "refuse":
        raise Refuse("landlock required but unavailable")
    if action == "opt-out":
        ctx.landlock_record = _opt_out_evidence()
        return
    read_exec = [path for path in ctx.rules["read_exec"] if os.path.lexists(path)]
    scratch = [path for path in ctx.rules["scratch"] if os.path.lexists(path)]
    try:
        rules = landlock.build_rules(read_exec, scratch, _present_devices(), abi,
                                     validated=ctx.rules["validated"])
        done = landlock.apply(rules, abi, ctx.syscall, withhold=ctx.withhold)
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
    ctx.send("seccomp", arch=ctx.arch, denied=list(seccomp.denied_for_arch(ctx.arch)),
             clone3="ENOSYS")


# ------------------------------------------------------------------ steps 10 and 11


def step_pipes(ctx: Context) -> None:
    for prefix in ("in", "out", "err"):
        ctx.pipes[prefix + "_r"], ctx.pipes[prefix + "_w"] = os.pipe()


def step_spawn(ctx: Context) -> None:
    pipes = ctx.pipes
    try:
        ctx.proc = subprocess.Popen(
            ctx.command, stdin=pipes["in_r"], stdout=pipes["out_w"], stderr=pipes["err_w"],
            close_fds=True, start_new_session=False, process_group=0, cwd=ctx.cwd, env=ctx.env)
    except (OSError, ValueError) as error:
        raise Refuse("cannot start the command: %s" % error) from None
    finally:
        for name in ("in_r", "out_w", "err_w"):
            try:
                os.close(pipes.pop(name))
            except (KeyError, OSError):
                pass
    ctx.started = True
    ctx.send("started", argv0=clean_reason(ctx.command[0]))


# ------------------------------------------------------------------ step 12: the output pump


class _Stream:
    """One guard output pipe: its descriptor, what waits to be sent and what was already sent."""

    def __init__(self, fd: int, name: str) -> None:
        self.fd = fd
        self.name = name
        self.sent = 0           # bytes of guard output let through so far
        self.records = 0        # output records written so far
        self.pending = bytearray()
        self.due: float | None = None   # when the pending bytes must go out
        self.cut = False        # some bytes were discarded
        self.told = False       # the Bridge already says so


class _OutputPump:
    """Move the payload in and the guard's output out, and see the guard through to its exit.

    One ``poll`` set holds the output pipes, the stdin pipe while payload remains, and the
    guard's pidfd. Output is coalesced into records. After the guard exits, a pipe with no
    writer left is drained to the end, a pipe that a descendant still holds gets
    ``POST_EXIT_DRAIN`` and every pipe is cut ``POST_EXIT_BUDGET`` after the exit.
    """

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.stdin_fd = ctx.pipes.pop("in_w")
        self.open: dict[int, _Stream] = {}
        self.everything: list[_Stream] = []
        for key, name in (("out_r", "stdout"), ("err_r", "stderr")):
            stream = _Stream(ctx.pipes.pop(key), name)
            self.open[stream.fd] = stream
            self.everything.append(stream)
        self.payload = memoryview(ctx.payload)
        self.offset = 0
        self.feeding = True
        self.pidfd: int | None = None
        self.poller = select.poll()
        self.hung_up: set[int] = set()
        self.quiet_at: float | None = None   # a live writer is cut at this time
        self.final_at: float | None = None   # every stream is cut at this time

    # -- records

    def _flush(self, stream: _Stream) -> None:
        if not stream.pending and (not stream.cut or stream.told):
            return
        self.ctx.send("output", stream=stream.name,
                      b64=base64.b64encode(stream.pending).decode("ascii"),
                      truncated=stream.cut)
        stream.records += 1
        stream.told = stream.cut
        stream.pending.clear()
        stream.due = None

    def _close_stream(self, stream: _Stream) -> None:
        self.poller.unregister(stream.fd)
        os.close(stream.fd)
        self.open.pop(stream.fd, None)
        self._flush(stream)

    # -- setup and teardown

    def _arm(self) -> None:
        proc = self.ctx.proc
        if proc.returncode is None:
            try:
                self.pidfd = os.pidfd_open(proc.pid)
            except OSError as error:
                if error.errno != errno.ENOSYS:
                    raise
            if self.pidfd is not None:
                self.poller.register(self.pidfd, select.POLLIN)
        for fd in self.open:
            self.poller.register(fd, select.POLLIN)
        if len(self.payload):
            os.set_blocking(self.stdin_fd, False)
            self.poller.register(self.stdin_fd, select.POLLOUT)
        else:
            self._stop_feeding(registered=False)

    def _stop_feeding(self, registered: bool = True) -> None:
        if not self.feeding:
            return
        if registered:
            self.poller.unregister(self.stdin_fd)
        os.close(self.stdin_fd)
        self.feeding = False

    def _release(self) -> None:
        if self.pidfd is not None:
            os.close(self.pidfd)
        for fd in list(self.open):
            os.close(fd)
        if self.feeding:
            try:
                os.close(self.stdin_fd)
            except OSError:
                pass

    # -- one turn of the loop

    def _note_exit(self, now: float) -> None:
        if self.quiet_at is None and self.ctx.proc.poll() is not None:
            self.quiet_at = now + POST_EXIT_DRAIN
            self.final_at = now + POST_EXIT_BUDGET
            self._stop_feeding()

    def _timeout_ms(self, now: float) -> int | None:
        moments = [s.due for s in self.everything if s.due is not None]
        if self.quiet_at is not None and self._with_writers():
            moments.append(self.quiet_at)
        if self.final_at is not None and self.open:
            moments.append(self.final_at)
        wait = max(1, int((min(moments) - now) * 1000) + 1) if moments else None
        if self.pidfd is None and self.ctx.proc.returncode is None:
            wait = _NO_POLL_TICK_MS if wait is None else min(wait, _NO_POLL_TICK_MS)
        return wait

    def _with_writers(self) -> list[int]:
        return [fd for fd in self.open if fd not in self.hung_up]

    def _cut_late(self, everyone: bool) -> None:
        for fd in (list(self.open) if everyone else self._with_writers()):
            stream = self.open[fd]
            stream.cut = True
            self._close_stream(stream)

    def _feed(self) -> None:
        end = len(self.payload)
        try:
            self.offset += os.write(self.stdin_fd,
                                    bytes(self.payload[self.offset:self.offset + _BLOCK]))
        except BlockingIOError:
            return
        except OSError:
            self.offset = end
        if self.offset >= end:
            self._stop_feeding()

    def _take(self, stream: _Stream, event: int) -> None:
        got = b""
        if event & (select.POLLIN | select.POLLHUP | select.POLLERR):
            got = os.read(stream.fd, MAX_CHUNK - len(stream.pending))
        if not got:
            self._close_stream(stream)
            return
        room = GUARD_OUTPUT_CAP - stream.sent
        if stream.records >= MAX_OUTPUT_RECORDS // 2 - 1:
            room = 0  # the last record of each stream is kept for the truncation notice
        kept = got[:room]
        stream.sent += len(kept)
        if kept and not stream.pending:
            stream.due = time.monotonic() + OUTPUT_FLUSH_INTERVAL
        stream.pending.extend(kept)
        if len(got) > room:
            stream.cut = True
        if len(stream.pending) == MAX_CHUNK or (stream.cut and not stream.told):
            self._flush(stream)

    def run(self) -> None:
        proc = self.ctx.proc
        try:
            self._arm()
            while self.open or proc.returncode is None:
                now = time.monotonic()
                self._note_exit(now)
                for stream in self.everything:
                    if stream.due is not None and now >= stream.due:
                        self._flush(stream)
                if self.quiet_at is not None and not self.open:
                    break
                live_due = (self.quiet_at is not None and now >= self.quiet_at
                            and bool(self._with_writers()))
                all_due = self.final_at is not None and now >= self.final_at
                events = self.poller.poll(0 if live_due or all_due else self._timeout_ms(now))
                self.hung_up.update(fd for fd, event in events
                                    if fd in self.open and event & select.POLLHUP)
                if live_due or all_due:
                    self._cut_late(everyone=all_due)
                for fd, event in events:
                    if fd == self.pidfd:
                        self.poller.unregister(fd)
                    elif fd == self.stdin_fd and self.feeding:
                        self._feed()
                    elif fd in self.open:
                        self._take(self.open[fd], event)
            for stream in self.everything:
                self._flush(stream)
        finally:
            self._release()


def step_output(ctx: Context) -> None:
    """Feed the payload to the guard, send its output as records, wait for it to exit."""
    _OutputPump(ctx).run()


def step_wait(ctx: Context) -> None:
    status = ctx.proc.wait()
    if status >= 0:
        ctx.send("exit", code=status, signal=None)
        ctx.exit_code = status
    else:
        ctx.send("exit", code=None, signal=-status)
        ctx.exit_code = 128 - status
    ctx.send("end", records=ctx.seq)


STEP_FUNCS = {
    "hello": step_hello, "fds": step_fds, "report-fds": step_report_fds, "read": step_read,
    "prctl": step_prctl, "landlock": step_landlock, "report-landlock": step_report_landlock,
    "seccomp": step_seccomp, "report-seccomp": step_report_seccomp, "pipes": step_pipes,
    "spawn": step_spawn, "output": step_output, "wait": step_wait,
}


# ------------------------------------------------------------------ refusal and main


def _kill_guard(ctx: Context) -> None:
    proc = ctx.proc
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _refuse(ctx: Context, step: str, reason: str) -> int:
    """Stop the guard if it runs, say why on the Bridge, and return the failure code."""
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
        except Exception as error:  # noqa: BLE001 - any fault is a refusal, never a start
            return _refuse(ctx, name, "%s: %s" % (type(error).__name__, error))
    return ctx.exit_code


if __name__ == "__main__":
    os._exit(main(sys.argv[1:]))
