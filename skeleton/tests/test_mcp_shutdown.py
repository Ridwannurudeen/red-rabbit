"""Shutdown tests for the MCP framework (task 2.15).

Every session performs the handshake first through ``McpClient.handshake``.
Requirements 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.9, 7.11, 7.12, 7.13, 7.14, 14.10, 14.24.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: E402,F401
from redrabbit.mcpserver.jobs import (  # noqa: E402
    FAILED, INTERRUPTED, SERVER_STOPPING, JobInfo, JobResult, JobTable, new_job_id,
)

STANDIN = str(Path(__file__).resolve().parent / "_mcp_standin_server.py")


@pytest.fixture
def make_client(tmp_no_onedrive):
    clients: list[McpClient] = []

    def make(creationflags: int = 0) -> McpClient:
        env = dict(os.environ)
        env["RR_STANDIN_RECORD"] = str(tmp_no_onedrive / "record.txt")
        real_popen = subprocess.Popen
        if creationflags:
            def popen(*a, **kw):
                kw["creationflags"] = creationflags
                return real_popen(*a, **kw)
            subprocess.Popen = popen  # type: ignore[assignment]
        try:
            c = McpClient([sys.executable, STANDIN], env=env)
        finally:
            subprocess.Popen = real_popen  # type: ignore[assignment]
        clients.append(c)
        c.handshake()
        return c

    yield make
    for c in clients:
        c.close()


def _start_slowjob(c: McpClient, args: dict) -> int:
    return c.request("tools/call", {"name": "slowjob", "arguments": args})


def _text(msg: dict) -> str:
    return msg["result"]["content"][0]["text"]


def _wait_for(path: Path, seconds: float = 30.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.exists():
            return True
        time.sleep(0.05)
    return False


def _read(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _heartbeat_stops(path: Path, seconds: float = 20.0) -> bool:
    """True when the file stops changing for several heartbeat intervals."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        before = _read(path)
        time.sleep(1.0)
        if _read(path) == before:
            return True
    return False


def _running_job(c: McpClient, work: Path) -> tuple[str, Path]:
    heartbeat = work / "heartbeat.txt"
    _start_slowjob(c, {"heartbeat": str(heartbeat), "seconds": 120})
    answer = c.read_json()
    fields = json.loads(_text(answer))
    assert fields["state"] == "running"
    assert _wait_for(heartbeat), "the heartbeat grandchild never started"
    return fields["job_id"], heartbeat


# ---- end of file ---------------------------------------------------------------

def test_eof_ends_child_and_grandchild_and_exits_zero(make_client, tmp_no_onedrive):
    c = make_client()
    job_id, heartbeat = _running_job(c, tmp_no_onedrive / "eof")
    assert c.close() == 0
    assert _heartbeat_stops(heartbeat), "the heartbeat grandchild is still running"
    assert any(job_id in line and "ended by shutdown" in line for line in c.stderr_lines)


def test_eof_while_worker_blocked_in_validation_starts_no_child(make_client, tmp_no_onedrive):
    c = make_client()
    work = tmp_no_onedrive / "reg"
    release = tmp_no_onedrive / "release-reg"
    heartbeat = work / "heartbeat.txt"
    _start_slowjob(c, {"heartbeat": str(heartbeat), "block_at": "register",
                       "release": str(release)})
    time.sleep(1.0)  # the worker is now inside validation
    c.proc.stdin.close()  # end of file
    time.sleep(1.5)  # the reader thread reaches stop_all and sets the Shutdown_State
    release.write_text("go", encoding="utf-8")
    answer = c.read_json()
    assert answer["result"]["isError"] is True
    assert SERVER_STOPPING in _text(answer)
    assert c.close() == 0
    assert not heartbeat.exists()
    assert _heartbeat_stops(heartbeat, 3.0)


def test_eof_while_worker_blocked_in_launch_leaves_no_orphan(make_client, tmp_no_onedrive):
    c = make_client()
    work = tmp_no_onedrive / "launch"
    release = tmp_no_onedrive / "release-launch"
    heartbeat = work / "heartbeat.txt"
    _start_slowjob(c, {"heartbeat": str(heartbeat), "block_at": "launch",
                       "release": str(release)})
    time.sleep(1.0)  # registered, blocked before launch
    c.proc.stdin.close()
    time.sleep(1.5)
    release.write_text("go", encoding="utf-8")
    answer = c.read_json()
    assert answer["result"]["isError"] is True
    assert SERVER_STOPPING in _text(answer)
    assert c.close() == 0
    time.sleep(1.0)
    assert not heartbeat.exists() or _heartbeat_stops(heartbeat)


# ---- termination signal ----------------------------------------------------------

def test_termination_signal_during_running_job_ends_job_interrupted(make_client, tmp_no_onedrive):
    if sys.platform == "win32":
        c = make_client(creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        c = make_client()
    job_id, heartbeat = _running_job(c, tmp_no_onedrive / "sig")
    if sys.platform == "win32":
        os.kill(c.proc.pid, signal.CTRL_BREAK_EVENT)
    else:
        os.kill(c.proc.pid, signal.SIGTERM)
    assert c.close() == 0
    assert _heartbeat_stops(heartbeat), "the heartbeat grandchild is still running"
    assert any(job_id in line and "ended by shutdown" in line for line in c.stderr_lines)


# ---- order: terminate before the watcher join ------------------------------------

class _FakeChild:
    pid = 0

    def __init__(self) -> None:
        self.events: list[str] = []
        self._terminated = threading.Event()

    def wait(self, timeout=None) -> int:
        if timeout is None:
            # a real child ends only after terminate: a join before terminate hangs here
            self._terminated.wait(60)
            self.events.append("wait-returned-after-terminate"
                               if self._terminated.is_set() else "wait-timed-out")
            return 0
        if self._terminated.is_set():
            return 0
        raise subprocess.TimeoutExpired("fake", timeout)

    def terminate_tree(self) -> None:
        self.events.append("terminate")
        self._terminated.set()

    def join_readers(self, timeout=None) -> None:
        pass

    def stderr_tail(self) -> str:
        return ""

    def stdout_tail(self) -> str:
        return ""


def test_stop_all_terminates_before_joining_the_watcher():
    child = _FakeChild()
    table = JobTable(runner=lambda argv: child)

    def finish(info, code, interrupted, tail):
        return JobResult("done", "{}", False)

    ticket = table.issue_ticket()
    info = JobInfo(new_job_id(), "stand-in", "out", None)
    job = table.register(info)
    table.launch(job, ["x"], finish, ticket)

    done = threading.Event()
    started = time.monotonic()

    def stop() -> None:
        table.stop_all(grace=10)
        done.set()

    t = threading.Thread(target=stop, daemon=True)
    t.start()
    assert done.wait(8), "stop_all hung: the watcher was joined before the child was terminated"
    assert time.monotonic() - started < 8
    assert child.events == ["terminate", "wait-returned-after-terminate"]
    _info, state, result = table.snapshot(info.job_id)
    assert state == FAILED
    assert result is not None and result.reason == INTERRUPTED
    assert table.live_children() == 0
