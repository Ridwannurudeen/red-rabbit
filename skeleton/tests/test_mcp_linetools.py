"""Example tests for the Line tools (task 2.17).

Real temporary git repositories under ``tempfile.mkdtemp()``; git is never mocked. The
real drill tests run the real ``python -m redrabbit drill`` child (never ``kiro-cli``).
Tests that only look at argument checks, ``require_clean``, ``repo_head`` and
``repo_dirty`` hand the Job_Table a stand-in child object, so no drill runs there.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _gitutil import git, install_containment, make_repo, remove_tree  # noqa: E402

from redrabbit.maptext import render_text  # noqa: E402
from redrabbit.mcpserver.framework import ToolContext  # noqa: E402
from redrabbit.mcpserver.jobs import JobTable, ToolFault  # noqa: E402
from redrabbit.mcpserver.linetools import (  # noqa: E402
    _drill_handler,
    _map_handler,
    _promises_handler,
    _status_handler,
)
from redrabbit.mcpserver.summary import drill_summary  # noqa: E402
from redrabbit.rendercmd import load_record  # noqa: E402

SPEC = "specs/s"
REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. WHEN the value is read THEN the system SHALL give 1\n"
)
TASKS = (
    "# Plan\n\n"
    "- [ ] 1.1 Read the value\n"
    "  - _Requirements: 1, 9.9_\n"
    "- [ ] 1.2 No requirements here\n"
)
FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
    f"{SPEC}/requirements.md": REQUIREMENTS,
    f"{SPEC}/tasks.md": TASKS,
}

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


class _Child:
    """A stand-in child for tests that must not run a drill."""

    pid = 1

    def __init__(self) -> None:
        self._done = threading.Event()
        self.code = 0

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("stand-in", timeout)
        return self.code

    def terminate_tree(self):
        self.code = -9
        self._done.set()

    def join_readers(self, timeout=None):
        pass

    def stderr_tail(self):
        return ""

    def stdout_tail(self):
        return ""


def _make_rabbits(repo: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = repo / "mod.py"
    original = target.read_bytes()
    target.write_bytes(b"VALUE = 2\n")
    diff = git(repo, "diff", "--", "mod.py").stdout
    target.write_bytes(original)
    git(repo, "checkout", "--", "mod.py")
    with open(folder / "rabbit-1.diff", "w", encoding="utf-8", newline="") as fh:
        fh.write(diff)
    manifest = {
        "rabbits": [{"diff": "rabbit-1.diff", "criterion": "1", "description": "value becomes 2"}]
    }
    with open(folder / "rabbits.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)


def _snapshot(repo: Path) -> dict:
    """Branches, refs, working tree state and the hash of every tracked file."""
    tracked = git(repo, "ls-files").stdout.splitlines()
    digest = hashlib.sha256()
    for name in sorted(tracked):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update((repo / name).read_bytes())
    return {
        "head": git(repo, "rev-parse", "HEAD").stdout,
        "branches": git(repo, "branch", "-a", "-v").stdout,
        "refs": git(repo, "for-each-ref").stdout,
        "status": git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout,
        "index": git(repo, "ls-files", "-s").stdout,
        "tracked_hash": digest.hexdigest(),
        "worktrees": git(repo, "worktree", "list", "--porcelain").stdout.count("worktree "),
    }


def _direct_drill(repo: Path, rabbits: Path, out: Path, *gates: str):
    argv = [
        sys.executable, "-m", "redrabbit", "drill",
        "--repo", str(repo), "--spec", SPEC, "--rabbits", str(rabbits), "--out", str(out),
    ]
    if gates:
        argv += ["--gates", *gates]
    return subprocess.run(
        argv, capture_output=True, encoding="utf-8", errors="replace", check=False, timeout=600
    )


def _call(handler, table: JobTable, args: dict):
    return handler(ToolContext(jobs=table, ticket=table.issue_ticket()), args)


def _ctx_free_call(handler, args: dict):
    table = JobTable()
    return handler(ToolContext(jobs=table), args)


class _World:
    """A repo with one spec and a Rabbit_Folder, with containment installed unless ``install`` is False."""

    def __init__(self, install: bool = True) -> None:
        self.repo, self.sha = make_repo(FILES)
        self.side = Path(tempfile.mkdtemp(prefix="rr-linetools-side-"))
        assert "OneDrive" not in str(self.repo) and "OneDrive" not in str(self.side)
        self.rabbits = self.side / "rabbits"
        _make_rabbits(self.repo, self.rabbits)
        if install:
            install_containment(self.repo)
        self.kids: list[_Child] = []
        self.runs = 0

        def runner(argv):
            kid = _Child()
            self.kids.append(kid)
            return kid

        self.stub_table = JobTable(runner=runner)

    def args(self, **kw) -> dict:
        self.runs += 1
        base = {
            "repo": str(self.repo),
            "spec": SPEC,
            "rabbits": str(self.rabbits),
            "out": str(self.side / f"out{self.runs}"),
            "gates": ["examples"],
            "wait_seconds": 0,
        }
        base.update(kw)
        return base

    def stub_drill(self, **kw):
        return _call(_drill_handler, self.stub_table, self.args(**kw))

    def close(self) -> None:
        for kid in self.kids:
            kid.terminate_tree()
        remove_tree(self.repo)
        shutil.rmtree(self.side, ignore_errors=True)


@pytest.fixture()
def world():
    # These tests start no real child (the stub runner stands in), so they need no installed
    # containment, whose interpreter probe is Linux and Windows only. real_run installs it.
    w = _World(install=False)
    try:
        yield w
    finally:
        w.close()


# ---------------------------------------------------------------- the real drill


@pytest.fixture(scope="module")
def real_run():
    """One real drill through the tool, one direct run of the same command, snapshots."""
    w = _World()
    table = JobTable()
    try:
        before = _snapshot(w.repo)
        first = _call(_drill_handler, table, w.args(gates=["examples", "full"], wait_seconds=1))
        first_fields = json.loads(first.text)
        status = _call(_status_handler, table, {"job_id": first.job_id, "wait_seconds": 120})
        assert json.loads(status.text)["state"] == "done", status.text
        again = _call(_status_handler, table, {"job_id": first.job_id})
        direct_out = w.side / "direct"
        direct = _direct_drill(w.repo, w.rabbits, direct_out, "examples", "full")
        after = _snapshot(w.repo)
        yield {
            "world": w, "first": first, "first_fields": first_fields, "status": status,
            "again": again, "direct": direct, "direct_out": direct_out,
            "before": before, "after": after,
        }
    finally:
        table.stop_all()
        w.close()


def test_drill_job_starts(real_run):
    first = real_run["first"]
    assert first.job_id
    assert real_run["first_fields"]["job_id"] == first.job_id
    assert real_run["first_fields"]["state"] in ("running", "done")


def test_drill_status_returns_done_with_files(real_run):
    status = real_run["status"]
    fields = json.loads(status.text)
    assert not status.is_error, status.text
    assert fields["state"] == "done", status.text
    assert fields["record_written"] is True
    assert set(fields["files"]) == {"record", "map_text", "map_html"}
    assert real_run["again"].text == status.text  # a finished Job answers the same every time


def test_drill_summary_equals_the_record_of_the_command(real_run):
    direct = real_run["direct"]
    assert direct.returncode == 0, direct.stderr
    fields = json.loads(real_run["status"].text)
    record = load_record(real_run["direct_out"] / "drill-record.json")
    expected = drill_summary(record)
    got = fields["summary"]
    for key in ("commit", "spec", "columns", "criteria", "gates"):
        assert got[key] == expected[key], key
    assert [c["criterion"] for c in got["criteria"]] == ["1"]
    assert got["columns"] == ["examples", "full"]
    assert got["gates"] == expected["gates"]


def test_drill_leaves_the_repository_unchanged(real_run):
    assert real_run["before"] == real_run["after"]
    assert real_run["after"]["worktrees"] == 1


def test_map_with_a_valid_record(real_run):
    fields = json.loads(real_run["status"].text)
    result = _ctx_free_call(_map_handler, {"record": fields["files"]["record"]})
    assert not result.is_error
    assert result.text == render_text(load_record(Path(fields["files"]["record"])))
    assert "examples" in result.text


# ---------------------------------------------------------------- task_promises and map


def test_task_promises_splits_matched_and_unmatched(world):
    result = _ctx_free_call(
        _promises_handler, {"repo": str(world.repo), "spec": SPEC, "task": "1.1"}
    )
    fields = json.loads(result.text)
    assert fields == {
        "task": "1.1",
        "matched": ["1"],
        "unmatched": ["9.9"],
        "requirements_source": "working tree",
    }


def test_task_promises_reads_the_working_tree(world):
    path = world.repo / SPEC / "tasks.md"
    path.write_bytes(path.read_bytes().replace(b"1, 9.9", b"1"))
    fields = json.loads(_ctx_free_call(
        _promises_handler, {"repo": str(world.repo), "spec": SPEC, "task": "1.1"}).text)
    assert fields["unmatched"] == []


def test_map_of_a_missing_record_is_a_tool_error(world):
    with pytest.raises(ToolFault, match="not an existing file"):
        _ctx_free_call(_map_handler, {"record": str(world.side / "nope.json")})


# ---------------------------------------------------------------- invalid arguments


def test_drill_rejects_invalid_arguments(world):
    base = world.args()
    missing = {k: v for k, v in base.items() if k != "repo"}
    cases = [
        (missing, "missing required argument: repo"),
        ({**base, "bogus": 1}, "undeclared argument: bogus"),
        ({**base, "repo": "relative/path"}, "absolute"),
        ({**base, "wait_seconds": 121}, "wait_seconds"),
        ({**base, "gates": ["nope"]}, "gates"),
        ({**base, "rabbits": str(world.side / "missing")}, "rabbits"),
        ({**base, "out": str(world.repo / "inside")}, "outside"),
    ]
    for args, text in cases:
        with pytest.raises(ToolFault, match=text):
            _call(_drill_handler, world.stub_table, args)
    assert world.kids == []  # no child was started
    assert not (world.repo / "inside").exists()


def test_drill_status_rejects_invalid_arguments(world):
    for args, text in (
        ({}, "missing required argument: job_id"),
        ({"job_id": 5}, "job_id"),
        ({"job_id": "x", "wait_seconds": -1}, "wait_seconds"),
        ({"job_id": "x", "extra": 1}, "undeclared argument"),
        ({"job_id": "not-a-job"}, "not-a-job|never started|process"),
    ):
        with pytest.raises(ToolFault, match=text):
            _call(_status_handler, world.stub_table, args)


def test_task_promises_rejects_invalid_arguments(world):
    good = {"repo": str(world.repo), "spec": SPEC, "task": "1.1"}
    cases = [
        ({k: v for k, v in good.items() if k != "task"}, "missing required argument: task"),
        ({**good, "repo": "relative"}, "absolute"),
        ({**good, "task": "has space"}, "white space"),
        ({**good, "spec": "specs/missing"}, "spec"),
        ({**good, "task": "7.7"}, "not in tasks.md"),
        ({**good, "task": "1.2"}, "no _Requirements: line"),
        ({**good, "extra": "x"}, "undeclared argument"),
    ]
    for args, text in cases:
        with pytest.raises(ToolFault, match=text):
            _ctx_free_call(_promises_handler, args)


def test_map_rejects_invalid_arguments(world, tmp_path):
    bad = world.side / "bad.json"
    bad.write_bytes(b"{ not json")
    cases = [
        ({}, "missing required argument: record"),
        ({"record": 3}, "record"),
        ({"record": "relative.json"}, "absolute"),
        ({"record": str(world.side / "none.json")}, "not an existing file"),
        ({"record": str(bad)}, "record"),
        ({"record": str(bad), "extra": 1}, "undeclared argument"),
    ]
    for args, text in cases:
        with pytest.raises(ToolFault, match=text):
            _ctx_free_call(_map_handler, args)


# ---------------------------------------------------------------- require_clean, head, dirty


def test_require_clean_refuses_a_dirty_tree_and_names_the_paths(world):
    (world.repo / "stray.txt").write_text("x\n", encoding="utf-8")
    with open(world.repo / "mod.py", "a", encoding="utf-8", newline="") as fh:
        fh.write("# edit\n")
    with pytest.raises(ToolFault) as info:
        world.stub_drill(require_clean=True)
    message = info.value.message
    assert message.startswith("NOT STARTED:")
    assert "stray.txt" in message and "mod.py" in message
    assert world.kids == []
    assert not (world.side / "out1").exists()


def test_require_clean_accepts_a_clean_tree(world):
    result = world.stub_drill(require_clean=True)
    fields = json.loads(result.text)
    assert fields["state"] == "running"
    assert fields["repo_dirty"] is False
    assert fields["metadata_only_allowance"] is None
    assert len(world.kids) == 1


def test_repo_head_and_repo_dirty_on_a_clean_tree(world):
    fields = json.loads(world.stub_drill().text)
    assert fields["repo_head"] == world.sha[:12]
    assert fields["repo_dirty"] is False


def test_repo_dirty_is_true_when_require_clean_is_false(world):
    (world.repo / "stray.txt").write_text("x\n", encoding="utf-8")
    fields = json.loads(world.stub_drill(require_clean=False).text)
    assert fields["repo_head"] == world.sha[:12]
    assert fields["repo_dirty"] is True


# ---------------------------------------------------------------- Containment failure


def test_containment_failure_of_the_child_is_relayed_unchanged():
    w = _World(install=False)
    try:
        table = JobTable()
        result = _call(_drill_handler, table, w.args(wait_seconds=120))
        fields = json.loads(result.text)
        direct = _direct_drill(w.repo, w.rabbits, w.side / "direct", "examples")
        assert direct.returncode != 0
        assert result.is_error is True
        assert fields["state"] == "failed"
        assert fields["exit_code"] == direct.returncode
        assert "containment install" in fields["stderr"]
        assert fields["stderr"].strip() == direct.stderr.strip()
        assert fields["record_written"] is False or "summary" not in fields
        assert "summary" not in fields
    finally:
        w.close()
