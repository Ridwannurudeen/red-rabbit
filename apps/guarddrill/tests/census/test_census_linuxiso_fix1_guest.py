"""Fix round 1 of the Linux isolation rewrite, the guest shim (Requirement 18, 18.6 to 18.9).

Additions only: no existing test file was changed. Tests that start a process or use
``memfd`` run on Linux only.
"""

from __future__ import annotations

import errno
import os
import select
import subprocess
import sys
from pathlib import Path

import pytest

from guarddrill.linuxiso import guest

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="real Linux processes and pipes")


def is_closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError as error:
        return error.errno == errno.EBADF
    return False


def track_pipes(monkeypatch, fail_at: int | None = None) -> list[int]:
    """Wrap ``os.pipe``: remember every descriptor it makes, fail on call number ``fail_at``."""
    made: list[int] = []
    calls = [0]
    real = os.pipe

    def pipe():
        calls[0] += 1
        if calls[0] == fail_at:
            raise OSError(errno.EMFILE, "injected: too many open files")
        pair = real()
        made.extend(pair)
        return pair

    monkeypatch.setattr(os, "pipe", pipe)
    return made



# ------------------------------------------------------------------ guest (18.6 to 18.9)


def output_context(tmp_path, code):
    ctx = guest.Context(["--bridge-fd", "9", "--cwd", str(tmp_path), "--",
                         sys.executable, "-B", "-c", code])
    ctx.env = dict(os.environ)
    ctx.send = lambda kind, **fields: None
    guest.step_pipes(ctx)
    guest.step_spawn(ctx)
    return ctx


@LINUX
def test_poll_construction_failure_closes_all_three_pipes(tmp_path, monkeypatch):
    """18.6: the poll object is built inside the pump's own cleanup."""
    ctx = output_context(tmp_path, "import time; time.sleep(30)")
    owned = list(ctx.pipes.values())
    assert len(owned) == 3

    def no_poll():
        raise OSError(errno.EMFILE, "no poll")

    monkeypatch.setattr(select, "poll", no_poll)
    try:
        with pytest.raises(OSError, match="no poll"):
            guest.step_output(ctx)
        assert [fd for fd in owned if not is_closed(fd)] == []
    finally:
        ctx.proc.kill()
        ctx.proc.wait(timeout=3)
        for fd in owned:
            if not is_closed(fd):
                os.close(fd)


class _Main:
    """``guest.main`` over a real Bridge pipe with the host-changing steps replaced."""

    def __init__(self, tmp_path: Path, monkeypatch, command: list[str] | None = None) -> None:
        self.tmp = tmp_path
        self.run_file = tmp_path / "run"
        self.run_file.write_text("c" * 32, encoding="utf-8")
        self.bridge_r, self.bridge_w = os.pipe()
        self.command = command or [sys.executable, "-B", "-c", "import time; time.sleep(30)"]
        self.procs: list = []
        real_popen = subprocess.Popen

        def popen(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            self.procs.append(proc)
            return proc

        monkeypatch.setattr(subprocess, "Popen", popen)

        def fds(ctx):
            ctx.found_fds, ctx.closed_fds = [], []

        def read(ctx):
            ctx.payload, ctx.rules, ctx.env = b"", {}, dict(os.environ)

        def prctl(ctx):
            ctx.arch = "x86_64"

        def land(ctx):
            ctx.landlock_record = {"mode": "required", "abi": 3, "handled": [], "applied": [],
                                   "not_supported": [], "covered_by": {}}

        for name, func in (("fds", fds), ("read", read), ("prctl", prctl), ("landlock", land),
                           ("seccomp", lambda ctx: None)):
            monkeypatch.setitem(guest.STEP_FUNCS, name, func)

    def main(self) -> int:
        return guest.main(["--bridge-fd", str(self.bridge_w), "--run-file", str(self.run_file),
                           "--cwd", str(self.tmp), "--", *self.command])

    def cleanup(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
        for fd in (self.bridge_r, self.bridge_w):
            if not is_closed(fd):
                os.close(fd)


@LINUX
@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_main_closes_pipes_after_a_pipe_failure(tmp_path, monkeypatch, fail_at):
    """18.7: a refusal at step ``pipes`` leaves no guard pipe open in the process."""
    run = _Main(tmp_path, monkeypatch)
    try:
        made = track_pipes(monkeypatch, fail_at=fail_at)
        assert run.main() == guest.REFUSED
        assert len(made) == 2 * (fail_at - 1)
        assert [fd for fd in made if not is_closed(fd)] == []
    finally:
        run.cleanup()


@LINUX
def test_main_closes_pipes_after_a_spawn_failure(tmp_path, monkeypatch):
    """18.7: a refusal at step ``spawn`` closes the ends the shim kept."""
    run = _Main(tmp_path, monkeypatch)
    try:
        made = track_pipes(monkeypatch)

        def refuse_start(*args, **kwargs):
            raise OSError(errno.ENOENT, "no such file")

        monkeypatch.setattr(subprocess, "Popen", refuse_start)
        assert run.main() == guest.REFUSED
        assert len(made) == 6
        assert [fd for fd in made if not is_closed(fd)] == []
    finally:
        run.cleanup()


@LINUX
def test_main_closes_pipes_and_kills_the_guard_after_a_bridge_failure(tmp_path, monkeypatch):
    """18.7: the ``started`` record cannot be written, the guard is dead, no pipe stays open."""
    run = _Main(tmp_path, monkeypatch)
    try:
        made = track_pipes(monkeypatch)
        real_write = guest.bridge.write_all
        calls = [0]

        def write_all(fd, frame, writer):
            calls[0] += 1
            if calls[0] == 5:  # hello, fds, landlock, seccomp, then started
                raise OSError(errno.EPIPE, "broken pipe")
            return real_write(fd, frame, writer)

        monkeypatch.setattr(guest.bridge, "write_all", write_all)
        assert run.main() == guest.REFUSED
        assert len(run.procs) == 1 and run.procs[0].poll() is not None
        assert len(made) >= 6  # Popen makes a pipe of its own after the six of the shim
        assert [fd for fd in made if not is_closed(fd)] == []
    finally:
        run.cleanup()


@pytest.mark.parametrize("code", [errno.EIO, errno.EACCES, errno.EINTR])
def test_open_fds_refuses_when_fstat_fails_for_another_reason(monkeypatch, code):
    """18.8: only EBADF means "not open"; any other answer cannot be verified."""
    def fstat(fd):
        raise OSError(code, "fstat refused")

    with monkeypatch.context() as patch:
        patch.setattr(guest.os, "listdir", lambda path: ["7"])
        patch.setattr(guest.os, "fstat", fstat)
        with pytest.raises(guest.Refuse, match="cannot verify descriptor closure"):
            guest._open_fds(9)


def test_open_fds_ignores_ebadf_and_lists_the_rest(monkeypatch):
    def fstat(fd):
        if fd == 7:
            raise OSError(errno.EBADF, "closed")
        return object()

    with monkeypatch.context() as patch:
        patch.setattr(guest.os, "listdir", lambda path: ["7", "8", "9", "1"])
        patch.setattr(guest.os, "fstat", fstat)
        found = guest._open_fds(9)
    assert found == [8]


@pytest.mark.parametrize("value", ["\u00b2", "\u0663", "\u0661\u0660", "+5", "-5", " 5", "5 ",
                                   "5\n"])
def test_bridge_fd_that_is_not_ascii_digits_is_no_record(value):
    """18.9: a digit that ``int`` cannot read, or that is not ASCII, ends the shim at 125."""
    with pytest.raises(guest.NoRecord):
        guest.Context(["--bridge-fd", value, "--", "true"])
    assert guest.main(["--bridge-fd", value, "--", "true"]) == guest.REFUSED


def test_context_defaults_are_the_documented_ones():
    ctx = guest.Context(["--bridge-fd", "5", "--", "true"])
    assert (ctx.mode, ctx.cwd) == ("required", "/")
    assert (ctx.rule_file, ctx.env_file) == ("/.rr/rules", "/.rr/env")
    assert (ctx.payload_file, ctx.run_file) == ("/.rr/payload", "/.rr/run")
