"""The guest shim: the first process that runs inside the ``bwrap`` sandbox.

``bwrap`` starts it with this command line::

    python -I -B /.rr/guest.py --bridge-fd N --mode required|opt-out --cwd DIR
        [--rule-file F] [--env-file F] [--payload-file F] [--run-file F] [--withhold A,B]
        -- COMMAND...

The shim works through the thirteen names in ``STEPS`` in order and stops at the first
failure. A failed step ends in one ``refused`` record and an ``end`` record, nothing started
(or what started killed) and exit code 125. A bad command line or a Bridge that cannot be
written ends in 125 with no record at all.

It imports the standard library and its siblings ``bridge``, ``landlock`` and ``seccomp``
only. Nothing from ``guarddrill`` or ``redrabbit`` is imported, and every import is made
before the Landlock step, so no later step needs to open a file that the policy denies.
"""

from __future__ import annotations

import os
import sys
import errno
import json
import time
import ctypes
import select
import signal
import base64
import subprocess

if __package__:
    from . import bridge, landlock, seccomp
else:  # started from a --ro-bind-data copy, so the sibling modules sit next to this file
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, _here)
    import bridge  # type: ignore[no-redef]
    import landlock  # type: ignore[no-redef]
    import seccomp  # type: ignore[no-redef]

# Limits taken from the Bridge module, so the two sides cannot drift apart.
MAX_CHUNK = bridge.MAX_CHUNK
GUARD_OUTPUT_CAP = bridge.GUARD_OUTPUT_CAP
MAX_OUTPUT_RECORDS = bridge.MAX_OUTPUT_RECORDS
REASON_LIMIT = bridge.REASON_LIMIT

REFUSED = 125
RR_DIR = "/.rr"
MAX_PAYLOAD_BYTES = 1_048_576
OUTPUT_FLUSH_INTERVAL = 0.02
POST_EXIT_DRAIN = 0.1
POST_EXIT_BUDGET = 2.0

_CONFIG_LIMIT = 262144
_BLOCK = 65536
_NO_POLL_TICK_MS = 20
_MAX_FD = 2 ** 31 - 1

STEPS: tuple[str, ...] = tuple(
    "hello fds report-fds read prctl landlock report-landlock seccomp report-seccomp "
    "pipes spawn output wait".split())


class Refuse(Exception):
    """A step failed. The supervisor sees the step name and this short, cleaned reason."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class NoRecord(Exception):
    """The command line or the Bridge is unusable: exit 125 and write nothing."""


_BLANKED = {code: " " for code in (*range(32), 127)}


def clean_reason(text: object) -> str:
    """One line of at most ``REASON_LIMIT`` characters: control characters turn into blanks."""
    return str(text).translate(_BLANKED)[:REASON_LIMIT]


# ------------------------------------------------------------------ the shared state


def _bridge_fd_value(text: str) -> int:
    if not (text.isascii() and text.isdigit()):
        raise NoRecord()
    try:
        number = int(text)
    except ValueError:  # more digits than int() will read
        raise NoRecord() from None
    if number > _MAX_FD:
        raise NoRecord()
    return number


def _mode_value(text: str) -> str:
    if text not in ("required", "opt-out"):
        raise NoRecord()
    return text


def _withhold_value(text: str) -> frozenset[str]:
    return frozenset(part for part in text.split(",") if part)


# option -> (attribute it sets, converter of the text)
_OPTIONS = {
    "--bridge-fd": ("bridge_fd", _bridge_fd_value),
    "--mode": ("mode", _mode_value),
    "--cwd": ("cwd", str),
    "--rule-file": ("rule_file", str),
    "--env-file": ("env_file", str),
    "--payload-file": ("payload_file", str),
    "--run-file": ("run_file", str),
    "--withhold": ("withhold", _withhold_value),
}

# attribute -> factory of its starting value (a factory, so each Context gets its own object)
_STATE = {
    "bridge_fd": lambda: -1, "mode": lambda: "required", "cwd": lambda: "/",
    "rule_file": lambda: RR_DIR + "/rules", "env_file": lambda: RR_DIR + "/env",
    "payload_file": lambda: RR_DIR + "/payload", "run_file": lambda: RR_DIR + "/run",
    "withhold": frozenset, "command": list,
    "seq": int, "step": str, "run_id": str, "arch": str, "payload": bytes, "program": bytes,
    "rules": dict, "env": dict, "pipes": dict,
    "found_fds": list, "closed_fds": list,
    "syscall": lambda: None, "prctl": lambda: None, "landlock_record": lambda: None,
    "proc": lambda: None, "started": lambda: False, "exit_code": lambda: REFUSED,
}


class Context:
    """The parsed command line, plus whatever the steps pass on to each other."""

    def __init__(self, argv: list[str]) -> None:
        for attribute, make in _STATE.items():
            setattr(self, attribute, make())
        self._parse(argv)

    def _parse(self, argv: list[str]) -> None:
        tokens = iter(argv)
        seen: set[str] = set()
        for token in tokens:
            if token == "--":
                self.command = list(tokens)
                break
            entry = _OPTIONS.get(token)
            value = next(tokens, None)
            if entry is None or token in seen or value is None:
                raise NoRecord()
            seen.add(token)
            attribute, convert = entry
            setattr(self, attribute, convert(value))
        if self.bridge_fd < 3 or not self.command:
            raise NoRecord()

    def send(self, kind: str, **fields) -> None:
        """Encode a record, write it to the Bridge and count it."""
        frame = bridge.encode(self.seq, kind, **fields)
        _put_frame(self.bridge_fd, frame)
        self.seq += 1


def _put_frame(fd: int, frame: bytes) -> None:
    """Write one whole frame to the Bridge descriptor; a failed write leaves no way to report."""
    try:
        bridge.write_all(fd, frame, os.write)
    except OSError:
        raise NoRecord() from None


def _close_quietly(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


def _read_file(path: str, limit: int) -> bytes:
    """The whole file, or ``Refuse`` when it holds more than ``limit`` bytes."""
    handle = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        got = bytearray()
        while len(got) <= limit:
            piece = os.read(handle, min(_BLOCK, limit + 1 - len(got)))
            if not piece:
                return bytes(got)
            got += piece
        raise Refuse("%s is larger than %d bytes" % (path, limit))
    finally:
        os.close(handle)


# ------------------------------------------------------------------ steps 1 to 4


def step_hello(ctx: Context) -> None:
    try:
        raw = _read_file(ctx.run_file, 64)
        ctx.run_id = raw.decode("ascii").strip()
        ctx.send("hello", pid=os.getpid(), run=ctx.run_id)
    except (OSError, Refuse, UnicodeDecodeError, bridge.BridgeError):
        raise NoRecord() from None


def _fd_candidates() -> list[int] | range:
    """The numbers to test: the entries of ``/proc/self/fd`` or, without it, 3 to the limit."""
    try:
        listing = os.listdir("/proc/self/fd")
    except OSError:
        pass
    else:
        return sorted(int(entry) for entry in listing if entry.isdigit() and int(entry) > 2)
    try:
        limit = os.sysconf("SC_OPEN_MAX")
    except (ValueError, OSError):
        limit = 0
    if limit < 3:
        raise Refuse("cannot determine the descriptor limit")
    return range(3, limit)


def _is_open(fd: int) -> bool:
    """Whether ``fd`` is open. Only ``EBADF`` says it is not; any other answer is a refusal."""
    try:
        os.fstat(fd)
    except OSError as error:
        # An error with no number did not come from the kernel; read it as "not open".
        if error.errno is None or error.errno == errno.EBADF:
            return False
        raise Refuse("cannot verify descriptor closure: %s" % error) from None
    return True


def _open_fds(bridge_fd: int) -> list[int]:
    """The descriptors from 3 up that are open, apart from the Bridge."""
    return [fd for fd in _fd_candidates() if fd != bridge_fd and _is_open(fd)]


def _stdio_to_null() -> None:
    null_fd = os.open("/dev/null", os.O_RDWR | os.O_CLOEXEC)
    try:
        for target in sorted({0, 1, 2} - {null_fd}):
            os.dup2(null_fd, target, inheritable=True)
    finally:
        if null_fd > 2:
            os.close(null_fd)


def step_fds(ctx: Context) -> None:
    _stdio_to_null()
    ctx.closed_fds = []
    ctx.found_fds = _open_fds(ctx.bridge_fd)
    for fd in ctx.found_fds:
        try:
            os.close(fd)
        except OSError as failure:
            raise Refuse("cannot close descriptor %d: %s" % (fd, failure)) from None
        ctx.closed_fds.append(fd)
    for fd in ctx.closed_fds:
        try:
            os.fstat(fd)
        except OSError as failure:
            if failure.errno != errno.EBADF:
                raise Refuse("cannot verify descriptor closure: %s" % failure) from None
            continue
        raise Refuse("descriptor remains open: %d" % fd)


def step_report_fds(ctx: Context) -> None:
    ctx.send("fds", closed=ctx.closed_fds, open=ctx.found_fds)


def _json_file(path: str):
    try:
        return json.loads(_read_file(path, _CONFIG_LIMIT).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refuse("the rule or environment file is not valid JSON") from None


def _check_rules(rules) -> None:
    keys = ("read_exec", "scratch", "validated")
    if not isinstance(rules, dict) or set(rules) != {"v", *keys} or rules["v"] != 1:
        raise Refuse("the rule file is off schema")
    for key in keys:
        entries = rules[key]
        if not (isinstance(entries, list) and len(entries) <= 512
                and all(isinstance(e, str) and 0 < len(e) <= 4096 for e in entries)):
            raise Refuse("rules.%s is not a bounded list of strings" % key)


def _env_pair_is_sound(name, value) -> bool:
    if not (isinstance(name, str) and isinstance(value, str)):
        return False
    return (bool(name) and "=" not in name and "\x00" not in name + value
            and len(value) <= 8192)


def _env_is_sound(env) -> bool:
    return (isinstance(env, dict) and len(env) <= 512
            and all(_env_pair_is_sound(name, value) for name, value in env.items()))


def step_read(ctx: Context) -> None:
    payload = _read_file(ctx.payload_file, MAX_PAYLOAD_BYTES)
    rules = _json_file(ctx.rule_file)
    env = _json_file(ctx.env_file)
    _check_rules(rules)
    if not _env_is_sound(env):
        raise Refuse("the environment file is off schema")
    ctx.payload, ctx.rules, ctx.env = payload, rules, env


# ------------------------------------------------------------------ steps 5 to 9


def step_prctl(ctx: Context) -> None:
    # Load everything that later steps need from libc and the seccomp tables now, while
    # opening files is still allowed.
    ctx.arch = seccomp.current_arch()
    ctx.program = seccomp.build_program(ctx.arch)
    ctx.syscall = landlock._libc_syscall()
    ctx.prctl = seccomp._libc_prctl()
    libc = ctypes.CDLL(None, use_errno=True)
    unused = [ctypes.c_ulong(0) for _ in range(4)]
    dumpable = libc.prctl(ctypes.c_int(seccomp.PR_SET_DUMPABLE), *unused)
    if dumpable != 0:
        raise Refuse("PR_SET_DUMPABLE failed with errno %d" % ctypes.get_errno())
    privileges = ctx.prctl(seccomp.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
    if privileges < 0:
        raise Refuse("PR_SET_NO_NEW_PRIVS failed")


def _device_rules() -> dict[str, frozenset[str]]:
    return {path: landlock.DEVICE_FILES[path] for path in landlock.DEVICE_FILES
            if os.path.exists(path)}


def _opt_out_evidence() -> dict:
    names = landlock.ordered(landlock.features(landlock.MAX_ABI).all)
    return {"mode": "opt-out", "abi": 0, "handled": [], "applied": [], "not_supported": names,
            "covered_by": {n: landlock.COVERED_BY[n] for n in names if n in landlock.COVERED_BY}}


def _restrict(ctx: Context, abi: int) -> dict:
    """Apply the rules to this thread and describe what was applied."""
    present = [p for p in ctx.rules["read_exec"] if os.path.lexists(p)]
    writable = [p for p in ctx.rules["scratch"] if os.path.lexists(p)]
    rules = landlock.build_rules(present, writable, _device_rules(), abi,
                                 validated=ctx.rules["validated"])
    done = landlock.apply(rules, abi, ctx.syscall, withhold=ctx.withhold)
    return {"mode": "required", "abi": done.abi, "handled": list(done.handled),
            "applied": list(done.applied), "not_supported": list(done.not_supported),
            "covered_by": dict(done.covered_by)}


def step_landlock(ctx: Context) -> None:
    verdict = "refuse"
    try:
        abi = landlock.detect_abi(ctx.syscall)
        verdict = landlock.decide(abi, ctx.mode)
        if verdict == "opt-out":
            ctx.landlock_record = _opt_out_evidence()
        elif verdict == "apply":
            ctx.landlock_record = _restrict(ctx, abi)
    except landlock.LandlockError as error:
        raise Refuse(str(error)) from None
    if verdict == "refuse":
        raise Refuse("landlock required but unavailable")


def step_report_landlock(ctx: Context) -> None:
    fields = dict(ctx.landlock_record)
    ctx.send("landlock", **fields)


def step_seccomp(ctx: Context) -> None:
    """Install the filter; the text of a ``SeccompError`` becomes the reason."""
    problem = None
    try:
        seccomp.install(ctx.program, ctx.prctl)
    except seccomp.SeccompError as failure:
        problem = str(failure)
    if problem is not None:
        raise Refuse(problem)


def step_report_seccomp(ctx: Context) -> None:
    denied = list(seccomp.denied_for_arch(ctx.arch))
    ctx.send("seccomp", arch=ctx.arch, clone3="ENOSYS", denied=denied)


# ------------------------------------------------------------------ steps 10 and 11


def step_pipes(ctx: Context) -> None:
    for name in ("in", "out", "err"):
        read_end, write_end = os.pipe()
        ctx.pipes[name + "_r"] = read_end  # each end is on the books as soon as it exists
        ctx.pipes[name + "_w"] = write_end


def step_spawn(ctx: Context) -> None:
    guard_ends = [ctx.pipes.pop(key) for key in ("in_r", "out_w", "err_w")]
    try:
        ctx.proc = subprocess.Popen(
            ctx.command, stdin=guard_ends[0], stdout=guard_ends[1], stderr=guard_ends[2],
            close_fds=True, start_new_session=False, process_group=0, cwd=ctx.cwd, env=ctx.env)
    except (OSError, ValueError) as error:
        raise Refuse("cannot start the command: %s" % error) from None
    finally:
        for fd in guard_ends:
            _close_quietly(fd)
    ctx.started = True
    program = clean_reason(ctx.command[0])
    ctx.send("started", argv0=program)


# ------------------------------------------------------------------ step 12: the output pump


class _Stream:
    """One guard output pipe: its descriptor, what waits to go out and what has gone out."""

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
    """Feed the payload in, send the output out and see the guard through to its exit.

    One ``poll`` set holds the output pipes, the stdin pipe while payload remains and the
    guard's pidfd. Output is joined into records. After the guard exits, a pipe with no writer
    left is read to its end, a pipe that a descendant still holds gets ``POST_EXIT_DRAIN``, and
    every pipe is cut ``POST_EXIT_BUDGET`` after the exit.

    The pump takes the three pipe ends from ``ctx.pipes`` inside ``run``'s own ``try``, so
    whatever fails after that point closes what the pump holds.
    """

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.stdin_fd: int | None = None
        self.open: dict[int, _Stream] = {}
        self.everything: list[_Stream] = []
        self.payload = memoryview(ctx.payload)
        self.offset = 0
        self.feeding = False
        self.pidfd: int | None = None
        self.poller = None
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

    def _adopt(self) -> None:
        pipes = self.ctx.pipes
        # A descriptor leaves ``ctx.pipes`` only after the pump holds it, so a failure while
        # taking it over leaves it in the table that ``_drop_pipes`` closes.
        self.stdin_fd = pipes["in_w"]
        self.feeding = True
        del pipes["in_w"]
        for key, name in (("out_r", "stdout"), ("err_r", "stderr")):
            stream = _Stream(pipes[key], name)
            self.everything.append(stream)
            self.open[stream.fd] = stream
            del pipes[key]

    def _arm(self) -> None:
        self.poller = select.poll()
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
            _close_quietly(self.pidfd)
        for fd in list(self.open):
            _close_quietly(fd)
        if self.feeding:
            _close_quietly(self.stdin_fd)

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
        try:
            self._adopt()
            self._arm()
            self._loop()
        finally:
            self._release()

    def _loop(self) -> None:
        proc = self.ctx.proc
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


def step_output(ctx: Context) -> None:
    """Feed the payload to the guard, send its output as records, wait for it to exit."""
    _OutputPump(ctx).run()


def step_wait(ctx: Context) -> None:
    status = ctx.proc.wait()
    if status < 0:
        ctx.send("exit", code=None, signal=-status)
        ctx.exit_code = 128 - status
    else:
        ctx.send("exit", code=status, signal=None)
        ctx.exit_code = status
    ctx.send("end", records=ctx.seq)


# One function per step, found by name: "report-fds" is ``step_report_fds``.
STEP_FUNCS = {name: globals()["step_" + name.replace("-", "_")] for name in STEPS}


# ------------------------------------------------------------------ refusal and main


def _attempt_quietly(errors: tuple, call, *args, **kwargs) -> None:
    """Call ``call``; an exception of the types in ``errors`` is dropped, any other passes."""
    try:
        call(*args, **kwargs)
    except errors:
        return


def _kill_guard(ctx: Context) -> None:
    proc = ctx.proc
    if proc is None:
        return
    _attempt_quietly((OSError,), os.killpg, proc.pid, signal.SIGKILL)
    _attempt_quietly((OSError, subprocess.TimeoutExpired), proc.wait, timeout=1)


def _drop_pipes(ctx: Context) -> None:
    """Close the guard pipe ends that no step has taken over."""
    while ctx.pipes:
        _close_quietly(ctx.pipes.popitem()[1])


def _tell_bridge(ctx: Context, step: str, reason: str) -> None:
    if ctx.started:
        kind, fields = "exit", {"code": None, "signal": None}
    else:
        kind, fields = "refused", {"step": step, "reason": clean_reason(reason)}
    ctx.send(kind, **fields)
    ctx.send("end", records=ctx.seq)


def _abort(ctx: Context, step: str, reason: str) -> int:
    """Stop the guard if there is one, tell the Bridge why, and give the failure code."""
    _kill_guard(ctx)
    # Nothing more can be said on a Bridge that cannot be written.
    _attempt_quietly((NoRecord, bridge.BridgeError), _tell_bridge, ctx, step, reason)
    return REFUSED


def _attempt(ctx: Context, name: str) -> int | None:
    """Run one step. ``None`` means it passed; anything else is the shim's exit code."""
    try:
        STEP_FUNCS[name](ctx)
    except Refuse as error:
        return _abort(ctx, name, error.reason)
    except NoRecord:
        _kill_guard(ctx)
        return REFUSED
    except Exception as error:  # noqa: BLE001 - any fault is a refusal, never a start
        return _abort(ctx, name, "%s: %s" % (type(error).__name__, error))
    return None


def _context_for(argv: list[str]) -> Context | None:
    try:
        return Context(list(argv))
    except NoRecord:
        return None


def main(argv: list[str]) -> int:
    ctx = _context_for(argv)
    if ctx is None:
        return REFUSED
    try:
        for name in STEPS:
            ctx.step = name
            failure = _attempt(ctx, name)
            if failure is not None:
                return failure
        return ctx.exit_code
    finally:
        _drop_pipes(ctx)


if __name__ == "__main__":
    shim_status = main(sys.argv[1:])
    os._exit(shim_status)
