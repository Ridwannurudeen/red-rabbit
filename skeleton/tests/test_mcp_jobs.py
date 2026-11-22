"""Example tests for jobs.py and childcmd.py (no real child except one real ChildRun)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading

import pytest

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


def test_argv_builders():
    d = childcmd.drill_argv("r", "s", "rb", "o", ["example"], [0, 1], "agent.json")
    assert d[:4] == [sys.executable, "-m", "redrabbit", "drill"]
    assert "--kiro-cli" not in d and "--task" not in d
    assert d[d.index("--seeds") + 1:d.index("--seeds") + 3] == ["0", "1"]
    g = childcmd.guard_argv("p", "o", 30, ["R1", "R2"])
    assert g[:4] == [sys.executable, "-m", "guarddrill", "drill"] and g.count("--rule") == 2
    p = childcmd.plant_argv("r", "s", "o", 2, ["1.1"], 1)
    assert p[:4] == [sys.executable, "-m", "redrabbit", "plant"] and "--kiro-cli" not in p
