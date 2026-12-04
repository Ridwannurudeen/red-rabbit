"""Fix round 2 of the Linux isolation rewrite, the guest shim (Requirement 19.2).

The output pump must hold a descriptor before it lets the pipe table go of it, so that a failure
to allocate a stream does not leak the descriptor. Linux only: it starts a process and uses pipes.
"""

from __future__ import annotations

import errno
import os
import sys

import pytest

from guarddrill.linuxiso import guest

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="real Linux processes and pipes")


def is_closed(fd: int) -> bool:
    try:
        os.fstat(fd)
    except OSError as error:
        return error.errno == errno.EBADF
    return False


def pipe_context(tmp_path):
    ctx = guest.Context(["--bridge-fd", "9", "--cwd", str(tmp_path), "--",
                         sys.executable, "-B", "-c", "import time; time.sleep(30)"])
    ctx.env = dict(os.environ)
    ctx.send = lambda kind, **fields: None
    guest.step_pipes(ctx)
    guest.step_spawn(ctx)
    return ctx


@LINUX
@pytest.mark.parametrize("failing_call, still_in_table", [(1, "out_r"), (2, "err_r")])
def test_stream_allocation_failure_leaves_the_descriptor_in_the_pipe_table(
        tmp_path, monkeypatch, failing_call, still_in_table):
    """19.2: the descriptor is closed by exactly one of the two cleanups, never by none."""
    ctx = pipe_context(tmp_path)
    owned = list(ctx.pipes.values())
    assert len(owned) == 3
    real_stream = guest._Stream
    calls = [0]

    def stream(fd, name):
        calls[0] += 1
        if calls[0] == failing_call:
            raise MemoryError("injected: no memory for the stream")
        return real_stream(fd, name)

    monkeypatch.setattr(guest, "_Stream", stream)
    try:
        with pytest.raises(MemoryError, match="injected"):
            guest.step_output(ctx)
        assert still_in_table in ctx.pipes
        guest._drop_pipes(ctx)
        assert ctx.pipes == {}
        assert [fd for fd in owned if not is_closed(fd)] == []
    finally:
        ctx.proc.kill()
        ctx.proc.wait(timeout=3)
        for fd in owned:
            if not is_closed(fd):
                os.close(fd)
