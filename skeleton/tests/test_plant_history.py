"""Tests for planter.history.HistoryIndex on real temporary git repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from redrabbit import headcount
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.planter.history import HistoryIndex
from redrabbit.records import CodeRabbit, DrillRecord

# Moves f.txt from "one" to "rabbit".
FORWARD = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-one\n+rabbit\n"
# The edit-history-revert shape: undoes an older committed change (rabbit -> one).
REVERT = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-rabbit\n+one\n"
UNRELATED = "--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-one\n+never committed\n"


@pytest.fixture
def repo():
    path, _sha = make_repo({"f.txt": "one\n"})
    install_containment(path)
    yield path
    remove_tree(path)


def branch_of(repo: Path) -> str:
    return git(repo, "branch", "--show-current").stdout.strip()


def commit_content(repo: Path, content: str) -> str:
    (repo / "f.txt").write_text(content, encoding="utf-8", newline="")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def make_drill(patch: str) -> DrillRecord:
    rabbit = CodeRabbit("r1", "1", patch, "0" * 40, "c", "s", "planted")
    return DrillRecord(
        base_commit="0" * 40, spec_file="", spec_hash="", rabbits=[rabbit], answers={},
        baseline_answers={}, worktree_paths=[], planted_count=1, started_at="", ended_at="",
        commands=[], python_version="", pytest_version="", hypothesis_version="",
        git_version="", reviewer_answers_present=False,
    )


def test_revert_of_older_committed_change_is_found_and_ref_named(repo):
    # The diff rabbit -> one reverts the newest commit; its result is the older commit's tree.
    older = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "branch", "keeper")
    commit_content(repo, "rabbit\n")
    hits = HistoryIndex(repo).find({"c1": REVERT})
    assert set(hits) == {"c1"}
    assert ("refs/heads/keeper", older) in hits["c1"]
    assert ("refs/heads/" + branch_of(repo), older) in hits["c1"]


def test_diff_in_auto_merge_tree_is_found(repo):
    (repo / "f.txt").write_text("rabbit\n", encoding="utf-8", newline="")
    git(repo, "add", "f.txt")
    tree = git(repo, "write-tree").stdout.strip()
    git(repo, "reset", "-q")
    (repo / "f.txt").write_text("one\n", encoding="utf-8", newline="")
    git_dir = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
    with open(git_dir / "AUTO_MERGE", "w", encoding="utf-8", newline="") as fh:
        fh.write(tree + "\n")
    hits = HistoryIndex(repo).find({"c1": FORWARD})
    assert ("AUTO_MERGE", tree) in hits["c1"]


def test_unrelated_diff_is_not_found(repo):
    commit_content(repo, "rabbit\n")
    hits = HistoryIndex(repo).find({"c1": UNRELATED, "c2": ""})
    assert hits == {}


def test_batch_reports_only_the_held_diff(repo):
    commit_content(repo, "rabbit\n")
    hits = HistoryIndex(repo).find({"held": REVERT, "free": UNRELATED})
    assert set(hits) == {"held"}


def test_second_call_uses_the_cache(repo, monkeypatch):
    commit_content(repo, "rabbit\n")
    calls = {"match": 0, "starts": 0}
    real_match = headcount._matching_rabbits
    real_starts = headcount._start_points

    def counting_match(*args, **kwargs):
        calls["match"] += 1
        return real_match(*args, **kwargs)

    def counting_starts(*args, **kwargs):
        calls["starts"] += 1
        return real_starts(*args, **kwargs)

    monkeypatch.setattr(headcount, "_matching_rabbits", counting_match)
    monkeypatch.setattr(headcount, "_start_points", counting_starts)
    index = HistoryIndex(repo)
    first = index.find({"c1": REVERT})
    made = dict(calls)
    assert made["match"] > 0 and made["starts"] == 1
    assert index.find({"c1": REVERT}) == first
    assert calls == made


def test_parity_with_headcount_when_patch_matches_older_commit(repo):
    base = branch_of(repo)
    git(repo, "checkout", "-q", "-b", "leaky")
    commit_content(repo, "rabbit\n")
    git(repo, "checkout", "-q", base)
    hits = HistoryIndex(repo).find({"r1": FORWARD})
    headcount_refs = headcount._leaked_refs(repo, make_drill(FORWARD))
    with pytest.raises(HeadcountError) as exc:
        run_headcount(repo, make_drill(FORWARD))
    assert {name for name, _ in hits["r1"]} == {name for name, _ in headcount_refs}
    assert "refs/heads/leaky" in {name for name, _ in hits["r1"]}
    assert "refs/heads/leaky (rabbit r1)" in str(exc.value)


def test_parity_with_headcount_when_nothing_matches(repo):
    commit_content(repo, "rabbit\n")
    assert HistoryIndex(repo).find({"r1": UNRELATED}) == {}
    assert run_headcount(repo, make_drill(UNRELATED)).rabbit_refs == []
