"""Example tests for the Metadata_Only_Allowance of ``require_clean`` (task 2.16).

Every test uses a real temporary git repository under ``tempfile.mkdtemp()``. Git is
never mocked. The drill child is a stand-in object handed to the Job_Table, so no drill
runs; the allowance is decided before any child starts.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _gitutil import git, make_repo, remove_tree  # noqa: E402

from redrabbit.mcpserver.framework import ToolContext  # noqa: E402
from redrabbit.mcpserver.jobs import JobTable, ToolFault  # noqa: E402
from redrabbit.mcpserver.linetools import _drill_handler  # noqa: E402

SPEC = ".kiro/specs/s"
TASKS = f"{SPEC}/tasks.md"
TASKS_TEXT = (
    "# Plan\n"
    "\n"
    "- [ ] 1.1 First task\n"
    "  - detail line\n"
    "- [-] 1.2 Second task\n"
    "- [ ] 1.3 Third task\n"
)


class _Child:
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


class World:
    def __init__(self) -> None:
        self.repo, _ = make_repo(
            {
                "src/app.py": "print('x')\n",
                "README.md": "hello\n",
                TASKS: TASKS_TEXT,
                f"{SPEC}/requirements.md": "# R\n",
            }
        )
        self.side = Path(tempfile.mkdtemp(prefix="rr-allow-side-"))
        self.rabbits = self.side / "rabbits"
        self.rabbits.mkdir()
        self.kids: list[_Child] = []
        self.runs = 0

        def runner(argv):
            kid = _Child()
            self.kids.append(kid)
            return kid

        self.table = JobTable(runner=runner)

    def edit_tasks(self, old: str, new: str) -> None:
        path = self.repo / TASKS
        data = path.read_bytes().decode("utf-8")
        assert old in data
        path.write_bytes(data.replace(old, new, 1).encode("utf-8"))

    def drill(self, **kw):
        self.runs += 1
        args = {
            "repo": str(self.repo),
            "spec": SPEC,
            "rabbits": str(self.rabbits),
            "out": str(self.side / f"out{self.runs}"),
            "gates": ["examples"],
            "wait_seconds": 0,
        }
        args.update(kw)
        ctx = ToolContext(jobs=self.table, ticket=self.table.issue_ticket())
        return _drill_handler(ctx, args)

    def close(self) -> None:
        for kid in self.kids:
            kid.terminate_tree()
        remove_tree(self.repo)
        shutil.rmtree(self.side, ignore_errors=True)


@pytest.fixture()
def world():
    w = World()
    assert "OneDrive" not in str(w.repo)
    try:
        yield w
    finally:
        w.close()


def _refused(w: World, **kw) -> str:
    with pytest.raises(ToolFault) as info:
        w.drill(**kw)
    msg = info.value.message
    assert msg.startswith("NOT STARTED:")
    assert w.kids == []  # no child was started
    return msg


# ---------------------------------------------------------------- allowed


@pytest.mark.parametrize("old,new,task", [
    ("- [ ] 1.1 First task", "- [x] 1.1 First task", "1.1"),
    ("- [-] 1.2 Second task", "- [x] 1.2 Second task", "1.2"),
])
def test_checkbox_to_done_is_allowed(world, old, new, task):
    world.edit_tasks(old, new)
    result = world.drill(require_clean=True, task=task)
    assert result.is_error is False
    fields = json.loads(result.text)
    assert fields["metadata_only_allowance"] == {"path": TASKS, "task": task}
    assert fields["repo_dirty"] is True
    assert len(world.kids) == 1


# ---------------------------------------------------------------- refused


def test_implementation_change_next_to_checkbox_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    (world.repo / "src" / "app.py").write_bytes(b"print('changed')\n")
    msg = _refused(world, require_clean=True, task="1.1")
    assert "src/app.py" in msg and TASKS in msg


def test_other_changed_line_of_tasks_md_is_refused(world):
    world.edit_tasks("  - detail line", "  - detail line edited")
    msg = _refused(world, require_clean=True, task="1.1")
    assert TASKS in msg


def test_checkbox_flip_plus_edited_title_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task renamed")
    assert TASKS in _refused(world, require_clean=True, task="1.1")


def test_second_changed_line_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    world.edit_tasks("  - detail line", "  - detail line edited")
    assert TASKS in _refused(world, require_clean=True, task="1.1")


def test_another_tasks_checkbox_is_refused(world):
    world.edit_tasks("- [ ] 1.3 Third task", "- [x] 1.3 Third task")
    assert TASKS in _refused(world, require_clean=True, task="1.1")


def test_wrong_task_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    assert TASKS in _refused(world, require_clean=True, task="1.2")


def test_untracked_file_is_refused(world):
    (world.repo / "notes.txt").write_bytes(b"new\n")
    assert "notes.txt" in _refused(world, require_clean=True, task="1.1")


def test_deleted_tasks_md_is_refused(world):
    (world.repo / TASKS).unlink()
    assert TASKS in _refused(world, require_clean=True, task="1.1")


def test_staged_change_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    git(world.repo, "add", TASKS)
    assert TASKS in _refused(world, require_clean=True, task="1.1")


def test_missing_task_is_refused(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    assert TASKS in _refused(world, require_clean=True)


# ---------------------------------------------------------------- require_clean false


def test_require_clean_false_gives_null_allowance(world):
    world.edit_tasks("- [ ] 1.1 First task", "- [x] 1.1 First task")
    result = world.drill(require_clean=False, task="1.1")
    fields = json.loads(result.text)
    assert fields["metadata_only_allowance"] is None
    assert fields["repo_dirty"] is True
