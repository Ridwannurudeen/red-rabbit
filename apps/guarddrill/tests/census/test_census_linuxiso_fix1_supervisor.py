"""Fix round 1 of the Linux isolation rewrite, the supervisor (Requirement 18, 18.1 to 18.5).

Additions only: no existing test file was changed. Tests that start a process or use
``memfd`` run on Linux only.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys

import pytest

from guarddrill.linuxiso import seccomp, supervisor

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



# ------------------------------------------------------------------ supervisor (18.1 to 18.5)


def _harness(tmp_path, **kwargs):
    from test_census_launcher import _Harness

    return _Harness(tmp_path, **kwargs)


class _Tracked:
    """A stand-in for the ``bwrap`` process that records how it is stopped."""

    returncode = None

    def __init__(self, code=0, kill_error=None, wait_error=None):
        self.code, self.kill_error, self.wait_error = code, kill_error, wait_error
        self.kills, self.waits = 0, []

    def poll(self):
        return self.returncode

    def kill(self):
        self.kills += 1
        if self.kill_error is not None:
            raise self.kill_error

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.wait_error is not None:
            raise self.wait_error
        self.returncode = self.code
        return self.code


def _tracked_harness(tmp_path, **tracked):
    harness = _harness(tmp_path)
    proc = _Tracked(**tracked)
    spawn = harness.spawn

    def tracking(*args, **kwargs):
        spawn(*args, **kwargs)
        return proc

    harness.spawn = tracking
    return harness, proc


@LINUX
@pytest.mark.parametrize("fail_at", [2, 3])
def test_pipes_are_owned_as_soon_as_they_open(tmp_path, monkeypatch, fail_at):
    """18.1: the failure of the second or third pipe releases the pairs opened before."""
    harness = _harness(tmp_path)
    made = track_pipes(monkeypatch, fail_at=fail_at)
    with pytest.raises(OSError, match="injected"):
        harness.run()
    assert len(made) == 2 * (fail_at - 1)
    assert [fd for fd in made if not is_closed(fd)] == []
    assert not harness.spawned


class _BoomSelector:
    def __init__(self, fail_on):
        self.fail_on, self.registered = fail_on, 0

    def register(self, fd, events, data=None):
        self.registered += 1
        if self.fail_on == "register" and self.registered == 2:
            raise RuntimeError("selector boom")

    def unregister(self, fd):
        pass

    def get_map(self):
        return {1: 1}

    def select(self, timeout=None):
        raise RuntimeError("selector boom")

    def close(self):
        pass


@LINUX
@pytest.mark.parametrize("fail_on", ["register", "select"])
@pytest.mark.parametrize("trouble", ["plain", "kill-fails", "wait-times-out"])
def test_a_selector_fault_kills_and_reaps_bwrap(tmp_path, monkeypatch, fail_on, trouble):
    """18.2: kill, then a bounded wait, then the first exception goes on."""
    extra = {"plain": {}, "kill-fails": {"kill_error": OSError(errno.ESRCH, "gone")},
             "wait-times-out": {"wait_error": subprocess.TimeoutExpired("bwrap", 1)}}[trouble]
    harness, proc = _tracked_harness(tmp_path, **extra)
    made = track_pipes(monkeypatch)
    monkeypatch.setattr(supervisor.selectors, "DefaultSelector", lambda: _BoomSelector(fail_on))
    with pytest.raises(RuntimeError, match="selector boom"):
        harness.run()
    assert proc.kills >= 1
    assert proc.waits and all(w is not None and 0 <= w <= supervisor.REAP_TIMEOUT
                              for w in proc.waits)
    assert [fd for fd in made if not is_closed(fd)] == []
    assert harness.completed() is None


@LINUX
@pytest.mark.parametrize("which", ["bridge", "status"])
def test_a_read_error_on_an_evidence_stream_is_a_refusal(tmp_path, monkeypatch, which):
    """18.3: the error does not stand for the end of the stream."""
    harness, proc = _tracked_harness(tmp_path)
    made = track_pipes(monkeypatch)
    target = {"bridge": 0, "status": 2}[which]  # read ends: bridge, status, stderr
    seen: dict[int, int] = {}
    real_read = os.read

    def read(fd, size):
        if made and fd == made[target]:
            seen[fd] = seen.get(fd, 0) + 1
            if seen[fd] > 1:
                raise OSError(errno.EIO, "read failed")
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", read)
    assert harness.run() == supervisor.LAUNCHER_FAILURE
    assert harness.completed() is None
    assert harness.failure() == "bridge incomplete"
    assert proc.kills >= 1
    assert [fd for fd in made if not is_closed(fd)] == []


@LINUX
def test_a_read_error_on_stderr_only_ends_that_stream(tmp_path, monkeypatch):
    """18.3: stderr is a diagnosis, never evidence."""
    harness, _proc = _tracked_harness(tmp_path)
    made = track_pipes(monkeypatch)
    real_read = os.read

    def read(fd, size):
        if made and fd == made[4]:
            raise OSError(errno.EIO, "read failed")
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", read)
    assert harness.run() == 0
    assert harness.completed() is not None


def _records():
    from test_census_supervision_fix import evidence_records

    return evidence_records()


def _no_table(monkeypatch):
    def unsupported():
        raise seccomp.UnsupportedArch("no seccomp table for this host")

    monkeypatch.setattr(seccomp, "current_arch", unsupported)


@pytest.mark.parametrize("damage", ["fds", "mode", "abi", "handled", "applied"])
def test_invalid_evidence_is_a_refusal_even_without_a_seccomp_table(monkeypatch, damage):
    """18.4: the architecture is asked after every other check."""
    records = _records()
    land = next(r for r in records if r["kind"] == "landlock")
    fds = next(r for r in records if r["kind"] == "fds")
    if damage == "fds":
        fds["open"] = [5]
    elif damage == "mode":
        land["mode"] = "opt-out"
    elif damage == "abi":
        land["abi"] = 0
    elif damage == "handled":
        land["handled"] = ["EXECUTE"]
    else:
        land["applied"] = ["/usr"]
    _no_table(monkeypatch)
    with pytest.raises(supervisor.Refused) as caught:
        supervisor.judge(records, "a" * 32, 0)
    assert caught.value.reason == "bridge refused: isolation evidence"
    assert caught.value.startup_seen is True and caught.value.terminal == 0


def test_valid_evidence_on_a_host_without_a_table_is_a_refusal(monkeypatch):
    records = _records()
    _no_table(monkeypatch)
    with pytest.raises(supervisor.Refused) as caught:
        supervisor.judge(records, "a" * 32, 0)
    assert caught.value.reason == "bridge refused: isolation evidence"


@pytest.mark.parametrize("size", [4000, 30000, 60000])
@pytest.mark.parametrize("opener", [b"[", b'{"a":'])
def test_deeply_nested_status_is_a_status_error_not_a_recursion_error(opener, size):
    """18.5: the decoder's RecursionError is a StatusError."""
    with pytest.raises(supervisor.StatusError):
        supervisor.parse_status(opener * (size // len(opener)))


@LINUX
@pytest.mark.parametrize("timeout", [10 ** 400, -(10 ** 400), 3601, 0, True, float("nan"),
                                     float("inf"), "5"])
def test_timeout_outside_the_range_is_the_closed_refusal(tmp_path, timeout):
    """18.5: the range test comes before ``isfinite``, so a huge integer cannot raise."""
    harness = _harness(tmp_path)
    assert harness.run(timeout=timeout) == supervisor.LAUNCHER_FAILURE
    assert not harness.spawned
    assert harness.failure() == "isolation supervisor timeout is invalid"
