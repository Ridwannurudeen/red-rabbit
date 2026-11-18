"""Tests for headcount.run_headcount using real temporary git repositories."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from _gitutil import git, make_repo
from redrabbit.headcount import HeadcountError, HeadcountReport, run_headcount
from redrabbit.records import DrillRecord, Rabbit
from redrabbit.worktree import WorktreeManager

PATCH = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-one\n+rabbit\n"
NEW_FILE_PATCH = "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+rabbit\n"


@pytest.fixture
def repo():
    path, _sha = make_repo({"f.txt": "one\n"})
    yield path
    shutil.rmtree(path, ignore_errors=True)


def make_rabbit(rabbit_id: str = "r1", patch: str = PATCH) -> Rabbit:
    return Rabbit(
        rabbit_id=rabbit_id,
        promise_id="1",
        patch=patch,
        patch_id="x",
        claim="c",
        situation="s",
        status="planted",
    )


def make_drill(
    rabbits: list[Rabbit],
    planted: int | None = None,
    paths: list[str] | None = None,
) -> DrillRecord:
    return DrillRecord(
        base_commit="0" * 40,
        spec_file="",
        spec_hash="",
        rabbits=rabbits,
        answers={},
        baseline_answers={},
        worktree_paths=paths or [],
        planted_count=len(rabbits) if planted is None else planted,
        started_at="",
        ended_at="",
        commands=[],
        python_version="",
        pytest_version="",
        hypothesis_version="",
        git_version="",
        reviewer_answers_present=False,
    )


def default_branch(repo: Path) -> str:
    return git(repo, "branch", "--show-current").stdout.strip()


def commit_rabbit(repo: Path, content: str = "rabbit\n", name: str = "f.txt") -> str:
    (repo / name).write_text(content, encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "rabbit")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def test_clean_drill_returns_report(repo):
    mgr = WorktreeManager()
    path = mgr.create(repo, "HEAD", PATCH)
    mgr.remove(path)
    drill = make_drill([make_rabbit()], paths=[str(path)])
    report = run_headcount(repo, drill)
    assert isinstance(report, HeadcountReport)
    assert report.planted_count == report.counted_back_count == 1
    assert report.leftover_worktrees == []
    assert report.rabbit_refs == []


def test_stale_worktree_raises_with_path(repo):
    mgr = WorktreeManager()
    path = mgr.create(repo, "HEAD", PATCH)
    try:
        drill = make_drill([make_rabbit()], paths=[str(path)])
        with pytest.raises(HeadcountError) as exc:
            run_headcount(repo, drill)
        assert str(path) in str(exc.value)
    finally:
        mgr.remove(path)


def test_branch_reaching_rabbit_raises(repo):
    base = default_branch(repo)
    git(repo, "checkout", "-q", "-b", "leaky")
    commit_rabbit(repo)
    git(repo, "checkout", "-q", base)
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit("rabbit-7")]))
    assert "leaky" in str(exc.value)
    assert "rabbit-7" in str(exc.value)


def test_count_mismatch_raises_with_both_numbers(repo):
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit()], planted=5))
    assert "5" in str(exc.value) and "1" in str(exc.value)


def test_zero_rabbits(repo):
    report = run_headcount(repo, make_drill([], planted=0))
    assert report.planted_count == 0
    assert report.counted_back_count == 0


def test_path_neither_registered_nor_on_disk_passes(repo):
    gone = Path(repo).parent / "rr-never-existed-worktree"
    report = run_headcount(repo, make_drill([make_rabbit()], paths=[str(gone)]))
    assert report.leftover_worktrees == []


def test_registered_but_missing_on_disk_raises(repo):
    mgr = WorktreeManager()
    path = mgr.create(repo, "HEAD", None)
    try:
        shutil.rmtree(path)
        drill = make_drill([], paths=[str(path)])
        with pytest.raises(HeadcountError) as exc:
            run_headcount(repo, drill)
        assert str(path) in str(exc.value)
    finally:
        mgr.remove(path, repo)


def test_on_disk_but_not_registered_raises(repo, tmp_path):
    plain = tmp_path / "plain-dir"
    plain.mkdir()
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([], paths=[str(plain)]))
    assert str(plain) in str(exc.value)


def test_mixed_slash_paths_match_via_resolve(repo):
    mgr = WorktreeManager()
    path = mgr.create(repo, "HEAD", None)
    try:
        mixed = str(path).replace("\\", "/")
        with pytest.raises(HeadcountError):
            run_headcount(repo, make_drill([], paths=[mixed]))
        mixed2 = str(path / "..").replace("\\", "/") + "/" + path.name
        with pytest.raises(HeadcountError):
            run_headcount(repo, make_drill([], paths=[mixed2]))
    finally:
        mgr.remove(path)


def test_detached_head_with_rabbit_raises(repo):
    base = default_branch(repo)
    git(repo, "checkout", "-q", "-b", "tmp")
    commit_rabbit(repo)
    git(repo, "checkout", "-q", "--detach")
    git(repo, "branch", "-q", "-D", "tmp")
    git(repo, "checkout", "-q", "--detach", "HEAD")
    assert default_branch(repo) == ""
    assert base not in git(repo, "for-each-ref", "refs/tags").stdout
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit("r-det")]))
    assert "HEAD" in str(exc.value)
    assert "r-det" in str(exc.value)


def test_tag_reaching_rabbit_raises(repo):
    base = default_branch(repo)
    git(repo, "checkout", "-q", "-b", "tmp")
    commit_rabbit(repo)
    git(repo, "tag", "leaky-tag")
    git(repo, "checkout", "-q", base)
    git(repo, "branch", "-q", "-D", "tmp")
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit("r-tag")]))
    assert "leaky-tag" in str(exc.value)
    assert "r-tag" in str(exc.value)


def test_stash_and_older_branch_with_clean_checkout_raises(repo):
    base = default_branch(repo)
    git(repo, "checkout", "-q", "-b", "older")
    commit_rabbit(repo)
    git(repo, "checkout", "-q", base)
    (repo / "f.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    git(repo, "stash", "push", "-q")
    assert git(repo, "stash", "list").stdout.strip() != ""
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit("r-st")]))
    assert "older" in str(exc.value)
    assert "stash@{0}" in str(exc.value)


def test_stash_only_rabbit_raises(repo):
    (repo / "f.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    git(repo, "stash", "push", "-q")
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit("r-only")]))
    assert "stash@{0}" in str(exc.value)


def test_rabbit_in_stash_untracked_parent_raises(repo):
    (repo / "new.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    git(repo, "stash", "push", "-q", "--include-untracked")
    assert not (repo / "new.txt").exists()
    drill = make_drill([make_rabbit("r-untracked", NEW_FILE_PATCH)])
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, drill)
    assert "r-untracked" in str(exc.value)
    assert "untracked" in str(exc.value)


def test_error_and_report_carry_both_counts(repo):
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill([make_rabbit(), make_rabbit("r2")], planted=3))
    assert "planted_count=3" in str(exc.value)
    assert "counted back=2" in str(exc.value)
    report = run_headcount(repo, make_drill([make_rabbit(), make_rabbit("r2")]))
    assert (report.planted_count, report.counted_back_count) == (2, 2)
