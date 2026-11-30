"""Example tests for jobs.py and childcmd.py (no real child except one real ChildRun)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: E402,F401

from redrabbit.mcpserver import childcmd
from redrabbit.mcpserver.jobs import (
    ChildRun,
    JobInfo,
    JobResult,
    JobTable,
    ToolFault,
    job_fields,
    render_fields,
)


class FakeChild:
    pid = 1

    def __init__(self) -> None:
        self._done = threading.Event()
        self.code = 0
        self.terminated = False

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.code

    def terminate_tree(self):
        self.terminated = True
        self.code = -9
        self._done.set()

    def join_readers(self, timeout=None):
        pass

    def stderr_tail(self):
        return ""

    def stdout_tail(self):
        return ""


def info(n: str = "a", kind: str = "guard_drill") -> JobInfo:
    return JobInfo(n * 32, kind, "/out", "/out/record.json", allowance=None)


def finish(i, code, interrupted, err):
    f = job_fields(i, "done")
    f["exit_code"] = code
    return JobResult("done", render_fields(f), False)


def make():
    kids: list[FakeChild] = []

    def runner(argv):
        kid = FakeChild()
        kids.append(kid)
        return kid

    return JobTable(runner=runner), kids


def start(table, i):
    t = table.issue_ticket()
    job = table.register(i)
    table.launch(job, ["x"], finish, t)
    return job


def test_second_start_names_running_job():
    table, kids = make()
    start(table, info("a"))
    with pytest.raises(ToolFault) as exc:
        table.register(info("b"))
    assert "a" * 32 in exc.value.message
    kids[0]._done.set()
    table.wait("a" * 32, 5)
    table.register(info("b"))  # allowed once the first ended


def test_finished_result_is_stable_and_unknown_id_fails():
    table, kids = make()
    start(table, info("a"))
    kids[0].code = 3
    kids[0]._done.set()
    table.wait("a" * 32, 5)
    first = table.snapshot("a" * 32)[2]
    assert json.loads(first.text)["exit_code"] == 3
    assert table.snapshot("a" * 32)[2] == first
    with pytest.raises(ToolFault, match="never started"):
        table.snapshot("f" * 32)


def test_stop_all_ends_child_and_marks_interrupted():
    table, kids = make()
    start(table, info("a"))
    ended = table.stop_all(grace=5)
    assert ended == ["a" * 32]
    assert kids[0].terminated
    _, state, result = table.snapshot("a" * 32)
    assert state == "failed" and result.reason == "interrupted"
    with pytest.raises(ToolFault, match="server stopping"):
        table.issue_ticket()
    assert table.stop_all() == ended  # second call is a no-op


def test_registered_job_without_child_is_interrupted_on_launch():
    table, _ = make()
    t = table.issue_ticket()
    job = table.register(info("a"))
    threading.Thread(target=table.stop_all, args=(5,), daemon=True).start()
    while not table.shutting_down:
        pass
    with pytest.raises(ToolFault, match="server stopping"):
        table.launch(job, ["x"], finish, t)
    assert table.snapshot("a" * 32)[2].reason == "interrupted"


def test_launch_oserror_fails_job():
    def bad(argv):
        raise FileNotFoundError("nope")

    table = JobTable(runner=bad)
    t = table.issue_ticket()
    job = table.register(info("a"))
    with pytest.raises(ToolFault):
        table.launch(job, ["x"], finish, t)
    assert table.snapshot("a" * 32)[1] == "failed"
    table.register(info("b"))


def test_job_fields_drill_extra_keys():
    f = job_fields(JobInfo("a" * 32, "drill", "/o", "/o/r.json", "abc", True, ("p", "1.1")), "running")
    assert f["repo_head"] == "abc" and f["repo_dirty"] is True
    assert f["metadata_only_allowance"] == {"path": "p", "task": "1.1"}
    assert f["record_written"] is False
    assert "repo_head" not in job_fields(info(), "running")


def test_child_run_captures_both_streams():
    code = "import sys; print('o'); print('e', file=sys.stderr)"
    child = ChildRun([sys.executable, "-c", code])
    assert child.wait(30) == 0
    child.join_readers(5)
    assert child.stdout_tail().strip() == "o"
    assert child.stderr_tail().strip() == "e"


def test_wait_zero_returns_running_at_once_with_job_fields():
    table, kids = make()
    start(table, info("a"))
    job = table.wait("a" * 32, 0)
    i, state, result = table.snapshot("a" * 32)
    assert job.state == "running" and state == "running" and result is None
    fields = job_fields(i, state)
    assert fields["state"] == "running"
    for key in ("out", "record", "record_written", "metadata_only_allowance"):
        assert key in fields
    assert fields["record_written"] is False
    kids[0]._done.set()
    table.wait("a" * 32, 5)


def test_unknown_job_id_differs_from_known_finished_job():
    table, kids = make()
    start(table, info("a"))
    kids[0]._done.set()
    table.wait("a" * 32, 5)
    _, state, result = table.snapshot("a" * 32)
    assert state == "done" and result.is_error is False
    with pytest.raises(ToolFault) as exc:
        table.snapshot("e" * 32)
    assert "never started" in exc.value.message
    assert exc.value.message != result.text


def test_four_racing_workers_register_and_launch_exactly_one():
    launched: list[FakeChild] = []
    lock = threading.Lock()

    def runner(argv):
        kid = FakeChild()
        with lock:
            launched.append(kid)
        return kid

    table = JobTable(runner=runner)
    barrier = threading.Barrier(4)
    outcomes: list[object] = []

    def worker(n: int) -> None:
        ticket = table.issue_ticket()
        barrier.wait(10)
        try:
            job = table.register(info(str(n)))
        except ToolFault as exc:
            ticket.release()
            outcomes.append(exc.message)
            return
        table.launch(job, ["x"], finish, ticket)
        outcomes.append(job)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert len(outcomes) == 4
    refused = [o for o in outcomes if isinstance(o, str)]
    assert len(refused) == 3 and len(launched) == 1
    running_id = table.running_job_id()
    assert running_id is not None
    assert all(running_id in message for message in refused)
    launched[0]._done.set()
    table.wait(running_id, 5)


def test_status_reader_sees_running_without_result_or_complete_result():
    table, kids = make()
    start(table, info("a"))
    seen: list[tuple[str, object]] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            _, state, result = table.snapshot("a" * 32)
            seen.append((state, result))
            if state != "running":
                return

    t = threading.Thread(target=reader)
    t.start()
    kids[0]._done.set()
    t.join(15)
    stop.set()
    assert seen
    for state, result in seen:
        if state == "running":
            assert result is None
        else:
            assert result is not None and result.state == state
            assert json.loads(result.text)["state"] == "done"


def test_twenty_one_finished_jobs_keep_their_text():
    table, _ = make()
    first_ids = []
    stored = {}
    for n in range(21):
        i = JobInfo(f"{n:032x}", "guard_drill", "/out", "/out/record.json")
        job = start(table, i)
        kids = job.child
        kids._done.set()
        table.wait(i.job_id, 5)
        first_ids.append(i.job_id)
        stored[i.job_id] = table.snapshot(i.job_id)[2].text
    for job_id in first_ids:
        _, state, result = table.snapshot(job_id)
        assert state == "done" and result.text == stored[job_id]
        assert table.snapshot(job_id)[2].text == result.text


def test_ping_is_answered_while_a_job_runs(tmp_no_onedrive):
    standin = Path(__file__).resolve().parent / "_mcp_standin_server.py"
    client = McpClient([sys.executable, str(standin)])
    try:
        client.handshake()
        rid = client.request(
            "tools/call",
            {"name": "slowjob", "arguments": {"heartbeat": str(tmp_no_onedrive / "hb.txt")}},
        )
        started = client.read_json()
        assert started["id"] == rid and "error" not in started
        ping = client.request("ping")
        answer = client.read_json()
        assert answer["id"] == ping and answer["result"] == {}
    finally:
        client.close()


def test_argv_builders():
    d = childcmd.drill_argv("r", "s", "rb", "o", ["example"], [0, 1], "agent.json")
    assert d[:4] == [sys.executable, "-m", "redrabbit", "drill"]
    assert "--kiro-cli" not in d and "--task" not in d
    assert d[d.index("--seeds") + 1:d.index("--seeds") + 3] == ["0", "1"]
    g = childcmd.guard_argv("p", "o", 30, ["R1", "R2"])
    assert g[:4] == [sys.executable, "-m", "guarddrill", "drill"] and g.count("--rule") == 2
    p = childcmd.plant_argv("r", "s", "o", 2, ["1.1"], True, True)
    assert p[:4] == [sys.executable, "-m", "redrabbit", "plant"] and "--kiro-cli" not in p


def test_drill_argv_confirm_credits():
    """wiring Requirement 14.27: the drill child carries the flag only when told to."""
    plain = childcmd.drill_argv("r", "s", "rb", "o", ["reviewer"], [0], None)
    assert "--confirm-credits" not in plain and "--kiro-cli" not in plain
    off = childcmd.drill_argv("r", "s", "rb", "o", ["reviewer"], [0], None, confirm_credits=False)
    assert off == plain
    on = childcmd.drill_argv("r", "s", "rb", "o", ["reviewer"], [0], None, confirm_credits=True)
    assert on[-1] == "--confirm-credits" and on.count("--confirm-credits") == 1
    assert on[:-1] == plain and "--kiro-cli" not in on
    bare = childcmd.drill_argv("r", "s", "rb", "o", confirm_credits=True)
    assert bare == [sys.executable, "-m", "redrabbit", "drill", "--repo", "r", "--spec", "s",
                    "--rabbits", "rb", "--out", "o", "--confirm-credits"]
