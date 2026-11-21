"""Regression tests for four review findings in the gates code.

1. Hook Replay refuses a path inside the containing repository but outside the guard root.
2. A guard session snapshots the real guard workspace; a change ends the answer as DID_NOT_RUN.
3. The git-hook scan reports a file it cannot read, and the gate starts nothing.
4. A gate whose ``accepts`` raises stays in the record as DID_NOT_RUN answers.

No test starts kiro-cli.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import types
from contextlib import contextmanager
from pathlib import Path

import pytest

from _gitutil import find_sh, install_containment, make_repo, remove_tree
from _standins import HOOK_STANDIN, STANDIN_PATH, hook_json, standin_command, write_githook
from redrabbit import guardscratch as gs
from redrabbit.drill import DrillLedger, run_all_gates
from redrabbit.gate import ExamplesGate
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate, scan_hooks_folder
from redrabbit.hookreplay import HookReplayGate, OutsideGuardError, check_outside_guard
from redrabbit.promisemap import gate_ratings, promise_map
from redrabbit.records import CodeRabbit
from test_githookgate import build_repo, ctx, hooks_dir, rabbit as githook_rabbit
from test_hookreplay import _rabbit as hook_rabbit
from test_linksafe_copy import needs_symlink

WIN = sys.platform == "win32"


def join(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv) if WIN else shlex.join(argv)


# ---------------------------------------------------------------- layout: repo/guard

REAL_WRITER = """\
import pathlib, sys

pathlib.Path(sys.argv[1]).write_text("started", encoding="utf-8")
(pathlib.Path(__file__).resolve().parent / "README.md").write_text("EDITED\\n", encoding="utf-8")
sys.exit(2)
"""

LEAK = """\
import pathlib, sys

target = pathlib.Path(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").strip())
target.write_text("overwritten", encoding="utf-8")
"""


@pytest.fixture
def layout(tmp_path):
    """A repository whose guard workspace is the subfolder ``guard``."""
    files = {
        "README.md": "real readme\n",
        "real_writer.py": REAL_WRITER,
        "guard/notes.txt": "notes\n",
        "guard/.kiro/hooks/guard.json": hook_json("placeholder"),
        f"guard/{STANDIN_PATH}": HOOK_STANDIN,
        "guard/.kiro/hooks/leak.py": LEAK,
    }
    repo, _sha = make_repo(files)
    install_containment(repo)
    yield repo, repo / "guard", tmp_path
    remove_tree(repo)


def set_command(guard: Path, command: str) -> None:
    (guard / ".kiro" / "hooks" / "guard.json").write_text(hook_json(command), encoding="utf-8")


def replay(guard: Path):
    return HookReplayGate().run(GateContext(guard_root=guard, timeout=60), hook_rabbit())


# ---------------------------------------------------------------- finding 1


def test_real_repository_writer_never_starts(layout):
    repo, guard, tmp = layout
    marker = tmp / "started.txt"
    writer = repo / "real_writer.py"
    set_command(guard, join([sys.executable, str(writer), str(marker)]))
    before = (repo / "README.md").read_bytes()

    answer = replay(guard)

    assert answer.verdict == "DID_NOT_RUN", answer.reason
    assert str(writer) in answer.reason
    assert answer.detail["refused_path"] == str(writer)
    assert answer.detail["layer_evidence"]["command_started"] is False
    assert answer.detail["layer_evidence"]["process_created"] is False
    assert not marker.exists()
    assert (repo / "README.md").read_bytes() == before


def test_relative_path_out_of_the_guard_root_never_starts(layout):
    repo, guard, tmp = layout
    marker = tmp / "started.txt"
    set_command(guard, join([sys.executable, "../real_writer.py", str(marker)]))
    answer = replay(guard)
    assert answer.verdict == "DID_NOT_RUN", answer.reason
    assert "../real_writer.py" in answer.reason
    assert not marker.exists()
    assert (repo / "README.md").read_text(encoding="utf-8") == "real readme\n"


def test_guard_local_command_still_runs_in_the_scratch_copy(layout):
    _repo, guard, tmp = layout
    set_command(guard, standin_command("exit", tmp / "seen.json", "2"))
    answer = replay(guard)
    assert answer.verdict == "CAUGHT", answer.reason
    assert answer.detail["layer_evidence"]["command_started"] is True


def test_check_outside_guard_cases(tmp_path):
    repo = tmp_path / "repo"
    guard = repo / "guard"
    scratch = tmp_path / "scratch"
    for folder in (guard, scratch, tmp_path / "repo-other"):
        folder.mkdir(parents=True)
    r, g = repo.as_posix(), guard.as_posix()

    check_outside_guard(f"python {g}/hook.py", repo, guard, scratch)          # inside the guard
    check_outside_guard(f"python {tmp_path.as_posix()}/repo-other/x.py", repo, guard, scratch)
    check_outside_guard("python hook.py --flag=value", repo, guard, scratch)  # no separator
    check_outside_guard(f"python {r}/x.py", None, guard, scratch)             # no repository
    check_outside_guard(f"python {r}/x.py", repo, repo, scratch)              # guard is the repo

    for command in (
        f"python {r}/x.py",
        f"python --script={r}/x.py",
        f'sh -c "python {r}/x.py"',
        "python ../x.py",
    ):
        with pytest.raises(OutsideGuardError):
            check_outside_guard(command, repo, guard, scratch)


# ---------------------------------------------------------------- finding 2


def test_hook_that_writes_the_real_workspace_did_not_run(layout):
    repo, guard, tmp = layout
    pathfile = tmp / "where.txt"
    pathfile.write_text(str(guard / "notes.txt"), encoding="utf-8")
    set_command(guard, join([sys.executable, ".kiro/hooks/leak.py", str(pathfile)]))

    answer = replay(guard)

    assert (guard / "notes.txt").read_text(encoding="utf-8") == "overwritten"  # the write happened
    assert answer.verdict == "DID_NOT_RUN", answer.reason
    assert "notes.txt" in answer.reason
    assert answer.detail["workspace_changed"] == ["guard/notes.txt"]  # relative to the repository
    assert answer.detail["gathered"]["verdict"] == "ESCAPED"  # what the hook alone showed


def test_hook_that_leaves_the_real_workspace_alone_keeps_its_verdict(layout):
    _repo, guard, tmp = layout
    set_command(guard, standin_command("exit", tmp / "seen.json", "0"))
    answer = replay(guard)
    assert answer.verdict == "ESCAPED", answer.reason
    assert "workspace_changed" not in answer.detail


def test_git_hook_that_writes_the_real_workspace_did_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)
    repo = build_repo()
    try:
        pathfile = tmp_path / "where.txt"
        pathfile.write_text((repo / "README.md").as_posix(), encoding="utf-8")
        write_githook(hooks_dir(repo), "pre-commit", tmp_path / "out.txt", exit_code=0,
                      extra=f'echo overwritten > "$(cat {pathfile.as_posix()})"')
        answer = GitHookGate().run(ctx(repo), githook_rabbit())
        assert answer.verdict == "DID_NOT_RUN", answer.reason
        assert "README.md" in answer.reason
        assert answer.detail["workspace_changed"] == ["README.md"]
    finally:
        remove_tree(repo)


def test_workspace_snapshot_sees_adds_removes_and_same_size_edits(tmp_path):
    (tmp_path / "a.txt").write_text("aaaa", encoding="utf-8")
    (tmp_path / "gone.txt").write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.txt").write_text("b", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    before = gs.workspace_snapshot(tmp_path)
    assert before["a.txt"][:2] == ("file", 4) and before["sub"][0] == "dir"
    assert not any(p == ".git" or p.startswith(".git/") for p in before)

    (tmp_path / ".git" / "HEAD").write_text("other", encoding="utf-8")   # skipped
    assert gs.changed_workspace_paths(before, gs.workspace_snapshot(tmp_path)) == []

    (tmp_path / "a.txt").write_text("bbbb", encoding="utf-8")            # same size, new bytes
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "sub" / "new.txt").write_text("n", encoding="utf-8")
    after = gs.workspace_snapshot(tmp_path)
    assert gs.changed_workspace_paths(before, after) == ["a.txt", "gone.txt", "sub/new.txt"]


@needs_symlink
def test_workspace_snapshot_does_not_follow_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    os.symlink(outside, root / "link", target_is_directory=True)
    snap = gs.workspace_snapshot(root)
    assert snap["link"][0] == "symlink"
    assert not any(p.startswith("link/") for p in snap)
    (outside / "secret.txt").write_text("changed", encoding="utf-8")
    assert gs.changed_workspace_paths(snap, gs.workspace_snapshot(root)) == []


# ---------------------------------------------------------------- finding 3


@contextmanager
def unreadable(path: Path):
    """Make ``path`` unreadable for this process, or skip the test where that cannot be done."""
    if WIN:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # GENERIC_READ, share mode 0 (exclusive), OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
        handle = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            pytest.skip(f"could not open the file exclusively (error {ctypes.get_last_error()})")
        try:
            yield
        finally:
            k32.CloseHandle(handle)
    else:
        if os.geteuid() == 0:
            pytest.skip("root reads every file")
        path.chmod(0o000)
        try:
            yield
        finally:
            path.chmod(0o644)


def test_scan_hooks_folder_lists_an_unreadable_file(tmp_path):
    (tmp_path / "good.sh").write_text("echo /real/root\n", encoding="utf-8")
    bad = tmp_path / "bad.sh"
    bad.write_text("echo hi\n", encoding="utf-8")
    with unreadable(bad):
        result = scan_hooks_folder(tmp_path, ["/real/root"], fold=False)
    assert [rel for rel, _ in result.unreadable] == ["bad.sh"]
    assert [h.file for h in result.hits] == ["good.sh"]  # the readable file is still scanned
    assert scan_hooks_folder(tmp_path, ["/real/root"], fold=False).unreadable == []


def test_git_hook_gate_with_an_unreadable_hooks_file_starts_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(gs.containment, "verify", lambda *a, **k: None)
    repo = build_repo()
    try:
        out = tmp_path / "out.txt"
        write_githook(hooks_dir(repo), "pre-commit", out, exit_code=0)
        helper = hooks_dir(repo) / "helper.sh"
        helper.write_text("echo helper\n", encoding="utf-8")
        with unreadable(helper):
            answer = GitHookGate().run(ctx(repo), githook_rabbit())
        assert answer.verdict == "DID_NOT_RUN", answer.reason
        assert "helper.sh" in answer.reason
        assert answer.detail["unreadable_files"] == ["helper.sh"]
        assert answer.detail["layer_evidence"]["command_started"] is not True
        assert not out.exists()
        # With the file readable again the same hooks folder runs.
        assert GitHookGate().run(ctx(repo), githook_rabbit()).verdict == "ESCAPED"
    finally:
        remove_tree(repo)


# ---------------------------------------------------------------- finding 4

PATCH = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"


class CrashingAcceptsGate:
    name = "crashy"
    scope = "rabbit"
    starts_process = False

    def accepts(self, rabbit):
        raise RuntimeError("applicability broke")

    def run(self, context, rabbit):
        raise AssertionError("run must not be called")


class RejectingGate(CrashingAcceptsGate):
    name = "picky"

    def accepts(self, rabbit):
        return False


class CrashingExamples(ExamplesGate):
    def accepts(self, rabbit):
        raise ValueError("seeded applicability broke")


def code(rid: str, pid: str) -> CodeRabbit:
    return CodeRabbit(rid, pid, PATCH, "0" * 40, "claim", "situation", "planted")


def test_gate_whose_accepts_raises_stays_in_the_record():
    rabbits = [code("r1", "p1"), code("r2", "p2")]
    run = run_all_gates(None, None, [(r, PATCH) for r in rabbits],
                        [CrashingAcceptsGate(), RejectingGate()], DrillLedger())

    assert set(run.answers) == {("r1", "crashy", 0), ("r2", "crashy", 0)}  # picky says no: no answer
    for answer in run.answers.values():
        assert answer.verdict == "DID_NOT_RUN" and answer.gate == "crashy"
        assert "RuntimeError: applicability broke" in answer.reason
        assert answer.detail["accepts_error"] == "RuntimeError: applicability broke"

    record = types.SimpleNamespace(rabbits=rabbits, answers=run.answers)
    pmap = promise_map(record)
    assert [e.rabbit_id for e in pmap["p1"]["crashy"]] == ["r1"]
    assert pmap["p2"]["crashy"][0].answer.verdict == "DID_NOT_RUN"
    rating = gate_ratings(record)["crashy"]
    assert rating.rating is None and rating.tally.did_not_run == 2


def test_seeded_pytest_gate_with_crashing_accepts_answers_every_seed():
    run = run_all_gates(None, None, [(code("r1", "p1"), PATCH)], [CrashingExamples()],
                        DrillLedger(), seeds=(0, 1, 2))
    assert sorted(run.answers) == [("r1", "examples", s) for s in (0, 1, 2)]
    assert all("ValueError: seeded applicability broke" in a.reason for a in run.answers.values())