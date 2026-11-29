"""Tests for replay() and the CLI, using real temporary git repositories."""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from _gitutil import git, install_containment, make_repo, patch_id_of, remove_tree, write_rabbit
replay_module = importlib.import_module("redrabbit.replay")
from redrabbit.headcount import HeadcountError
from redrabbit.drill import DrillLedger
from redrabbit.records import drill_record_from_dict
from redrabbit.replay import main, replay
from redrabbit.worktree import WorktreeManager

SKELETON_DIR = Path(__file__).resolve().parents[1]

GREEN_FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
}
RED_FILES = {**GREEN_FILES, "test_red.py": "def test_red():\n    assert False\n"}


def patch_for(value: str) -> str:
    return (
        "diff --git a/mod.py b/mod.py\n"
        f"--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = {value}\n"
    )


PATCH_CAUGHT = patch_for("2")
PATCH_ESCAPED = patch_for("1  # same")


@pytest.fixture
def workdir():
    path = Path(tempfile.mkdtemp(prefix="rr-replay-test-"))
    yield path
    remove_tree(path)


@pytest.fixture
def make():
    repos: list[Path] = []

    def build(files):
        repo, sha = make_repo(files)
        repos.append(repo)
        install_containment(repo)
        return repo, sha

    yield build
    for repo in repos:
        remove_tree(repo)


def diffs(workdir: Path, **named: str) -> Path:
    folder = workdir / "diffs"
    folder.mkdir(exist_ok=True)
    for name, diff in named.items():
        write_rabbit(folder, name, diff)
    return folder


def _replay_once(files, writes):
    """Build a repository, write the diffs in the given order and replay them once.

    A repository and a replay cost many git calls that each run the installed hooks. The tests
    below that only read the result of the same replay share one run through a module fixture.
    """
    workdir = Path(tempfile.mkdtemp(prefix="rr-replay-test-"))
    repo, sha = make_repo(files)
    try:
        install_containment(repo)
        folder = workdir / "diffs"
        folder.mkdir()
        for name, diff in writes:
            write_rabbit(folder, name, diff)
        out = workdir / "out.json"
        record, report = replay(repo, sha, folder, [0], out)
        yield SimpleNamespace(
            repo=repo, sha=sha, workdir=workdir, folder=folder, out=out, record=record, report=report
        )
    finally:
        remove_tree(repo)
        remove_tree(workdir)


@pytest.fixture(scope="module")
def replayed_a_then_b():
    yield from _replay_once(GREEN_FILES, [("a", PATCH_CAUGHT), ("b", PATCH_ESCAPED)])


@pytest.fixture(scope="module")
def replayed_b_then_a():
    yield from _replay_once(GREEN_FILES, [("b", PATCH_ESCAPED), ("a", PATCH_CAUGHT)])


@pytest.fixture(scope="module")
def replayed_a_only():
    yield from _replay_once(GREEN_FILES, [("a", PATCH_CAUGHT)])


def test_two_diffs_give_two_rabbits(replayed_a_then_b):
    assert len(replayed_a_then_b.record.rabbits) == 2


def test_two_arms_times_two_seeds_per_rabbit(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT, b=PATCH_ESCAPED)
    record, _ = replay(repo, sha, folder, [0, 1], workdir / "out.json")
    assert len(record.answers) == 8
    for rabbit_id in ("a", "b"):
        keys = {k for k in record.answers if k[0] == rabbit_id}
        assert keys == {(rabbit_id, arm, seed) for arm in ("examples", "full") for seed in (0, 1)}
    assert record.answers[("a", "examples", 0)].verdict == "CAUGHT"
    assert record.answers[("b", "examples", 0)].verdict == "ESCAPED"
    # Distinct rabbits, not 2 rabbits x 2 arms x 2 seeds of mutant worktrees.
    assert record.planted_count == 2
    assert record.plant_errors == {}
    assert record.skipped_rabbit_ids == []


def test_abbreviated_sha_is_resolved_to_full_sha(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    record, _ = replay(repo, sha[:8], folder, [0], workdir / "out.json")
    assert record.base_commit == sha
    assert len(record.base_commit) == 40


def test_reviewer_answers_present_is_false(replayed_a_only):
    record = replayed_a_only.record
    assert record.reviewer_answers_present is False
    with open(replayed_a_only.out, encoding="utf-8") as fh:
        assert json.load(fh)["reviewer_answers_present"] is False


def test_missing_diff_folder_raises(make, workdir):
    repo, sha = make(GREEN_FILES)
    with pytest.raises(ValueError):
        replay(repo, sha, workdir / "nope", [0], workdir / "out.json")


def test_diff_without_json_raises(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    (folder / "orphan.diff").write_bytes(PATCH_CAUGHT.encode("utf-8"))
    with pytest.raises(ValueError, match="orphan"):
        replay(repo, sha, folder, [0], workdir / "out.json")
    assert not (workdir / "out.json").exists()


def test_guard_rabbit_file_raises_and_creates_no_worktree(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    with open(folder / "a.json", encoding="utf-8") as fh:
        data = json.load(fh)
    data["kind"] = "guard"
    with open(folder / "a.json", "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    before = git(repo, "worktree", "list", "--porcelain").stdout
    with pytest.raises(ValueError, match=r"a\.json"):
        replay(repo, sha, folder, [0], workdir / "out.json")
    assert git(repo, "worktree", "list", "--porcelain").stdout == before
    assert not (workdir / "out.json").exists()


def test_diffs_processed_in_lexicographic_order(replayed_b_then_a):
    assert [r.rabbit_id for r in replayed_b_then_a.record.rabbits] == ["a", "b"]


def test_same_promise_different_rabbits_stay_separate(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = workdir / "diffs"
    folder.mkdir()
    write_rabbit(folder, "r1", PATCH_CAUGHT, promise_id="AC-1")
    write_rabbit(folder, "r2", PATCH_ESCAPED, promise_id="AC-1")
    record, _ = replay(repo, sha, folder, [0], workdir / "out.json")
    assert ("r1", "examples", 0) in record.answers
    assert ("r2", "examples", 0) in record.answers
    assert record.answers[("r1", "examples", 0)].verdict == "CAUGHT"
    assert record.answers[("r2", "examples", 0)].verdict == "ESCAPED"
    assert all(k[0] in ("r1", "r2") for k in record.answers)


def test_cli_out_argument_writes_record(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    out = workdir / "nested" / "record.json"
    code = main(["replay", str(repo), sha, str(folder), "--seeds", "0", "--out", str(out)])
    assert code == 0
    with open(out, encoding="utf-8") as fh:
        record = drill_record_from_dict(json.load(fh))
    assert [r.rabbit_id for r in record.rabbits] == ["a"]


def test_cli_via_python_dash_m(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    out = workdir / "cli.json"
    proc = subprocess.run(
        [
            sys.executable, "-m", "redrabbit", "replay",
            str(repo), sha, str(folder), "--seeds", "0", "--out", str(out),
        ],
        cwd=str(SKELETON_DIR),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    assert out.is_file()
    with open(out, encoding="utf-8") as fh:
        assert json.load(fh)["base_commit"] == sha


def test_cli_exits_nonzero_on_bad_input(make, workdir):
    repo, sha = make(GREEN_FILES)
    code = main(
        ["replay", str(repo), sha, str(workdir / "missing"), "--out", str(workdir / "o.json")]
    )
    assert code != 0


def test_red_baseline_creates_no_mutant_worktree(make, workdir, monkeypatch):
    repo, sha = make(RED_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT, b=PATCH_ESCAPED)
    patches: list[str] = []
    creates: list[str] = []
    real_create = WorktreeManager.create
    real_apply = WorktreeManager.apply

    def spy_create(self, repo_arg, commit, path=None, entry=None):
        creates.append(commit)
        return real_create(self, repo_arg, commit, path, entry)

    def spy_apply(worktree, patch):
        patches.append(patch)
        return real_apply(worktree, patch)

    monkeypatch.setattr(WorktreeManager, "create", spy_create)
    monkeypatch.setattr(WorktreeManager, "apply", staticmethod(spy_apply))
    record, report = replay(repo, sha, folder, [0], workdir / "out.json")
    assert creates  # the baseline worktree
    assert patches == []  # no patch was ever applied
    assert len(record.answers) == 4
    assert all(a.verdict == "DID_NOT_RUN" for a in record.answers.values())
    assert report.leftover_worktrees == []
    # Nothing was planted, and the record says why the headcount expects none.
    assert record.planted_count == 0
    assert record.skipped_rabbit_ids == ["a", "b"]
    assert (report.planted_count, report.counted_back_count) == (0, 0)


def test_replay_returns_real_headcount_report(replayed_a_then_b):
    record, report = replayed_a_then_b.record, replayed_a_then_b.report
    assert report.planted_count == report.counted_back_count == len(record.rabbits) == 2
    assert report.leftover_worktrees == []
    assert report.rabbit_refs == []
    assert record.worktree_paths
    assert not any(Path(p).exists() for p in record.worktree_paths)
    assert replayed_a_then_b.out.is_file()


def test_headcount_error_propagates(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    # A branch whose tree is the patched state accepts the reverse patch.
    git(repo, "checkout", "-q", "-b", "leaky")
    (repo / "mod.py").write_text("VALUE = 2\n", encoding="utf-8", newline="")
    git(repo, "commit", "-q", "-am", "leak")
    git(repo, "checkout", "-q", "-")
    with pytest.raises(HeadcountError, match="leaky"):
        replay(repo, sha, folder, [0], workdir / "out.json")
    assert main(
        ["replay", str(repo), sha, str(folder), "--out", str(workdir / "o2.json")]
    ) == 1


def test_crlf_diff_is_applied_without_translation(make, workdir):
    repo, sha = make({**GREEN_FILES, "mod.py": b"VALUE = 1\r\n"})
    crlf_patch = (
        b"diff --git a/mod.py b/mod.py\r\n--- a/mod.py\r\n+++ b/mod.py\r\n@@ -1 +1 @@\r\n-VALUE = 1\r\n+VALUE = 2\r\n"
    )
    folder = workdir / "diffs"
    folder.mkdir()
    write_rabbit(folder, "crlf", crlf_patch)
    record, _ = replay(repo, sha, folder, [0], workdir / "out.json")
    assert "\r\n" in record.rabbits[0].patch
    assert record.rabbits[0].patch == crlf_patch.decode("utf-8")
    assert record.answers[("crlf", "examples", 0)].verdict == "CAUGHT"


def test_replay_module_exposes_main():
    assert callable(replay_module.main)


def test_replay_computes_patch_id_from_each_diff(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = workdir / "diffs"
    folder.mkdir()
    write_rabbit(folder, "a", PATCH_CAUGHT, patch_id="")  # blank: replay fills it in
    write_rabbit(folder, "b", PATCH_ESCAPED)
    record, _ = replay(repo, sha, folder, [0], workdir / "out.json")
    assert record.rabbits[0].patch_id == patch_id_of(PATCH_CAUGHT)
    assert record.rabbits[1].patch_id == patch_id_of(PATCH_ESCAPED)
    assert record.rabbits[0].patch_id != record.rabbits[1].patch_id


def test_replay_rejects_json_patch_id_that_disagrees_with_the_diff(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = workdir / "diffs"
    folder.mkdir()
    write_rabbit(folder, "a", PATCH_CAUGHT, patch_id="abc123")
    with pytest.raises(ValueError, match="patch_id"):
        replay(repo, sha, folder, [0], workdir / "out.json")
    assert not (workdir / "out.json").exists()


def test_replay_rejects_a_diff_git_cannot_read_as_a_patch(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = workdir / "diffs"
    folder.mkdir()
    # git patch-id gives no id for a plain unified diff without a "diff --git" header.
    plain = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
    write_rabbit(folder, "a", plain, patch_id="abc")
    with pytest.raises(ValueError, match="diff --git"):
        replay(repo, sha, folder, [0], workdir / "out.json")


def test_replay_rejects_multiline_claim(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    with open(folder / "a.json", encoding="utf-8") as fh:
        data = json.load(fh)
    data["claim"] = "two\nlines"
    with open(folder / "a.json", "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    with pytest.raises(ValueError, match="claim"):
        replay(repo, sha, folder, [0], workdir / "out.json")


def test_patch_that_does_not_apply_is_recorded_and_fails_the_headcount(make, workdir):
    repo, sha = make(GREEN_FILES)
    broken = "diff --git a/missing.py b/missing.py\n--- a/missing.py\n+++ b/missing.py\n@@ -1 +1 @@\n-x\n+y\n"
    folder = diffs(workdir, a=PATCH_CAUGHT, b=broken)
    out = workdir / "out.json"
    with pytest.raises(HeadcountError) as exc:
        replay(repo, sha, folder, [0], out)
    message = str(exc.value)
    assert "planted_count=1" in message
    assert "counted back=2" in message
    assert "rabbit b was not planted" in message
    assert "git apply failed" in message
    # The record is written before the headcount, and it holds the error.
    with open(out, encoding="utf-8") as fh:
        stored = drill_record_from_dict(json.load(fh))
    assert stored.planted_count == 1
    assert len(stored.rabbits) == 2
    assert set(stored.plant_errors) == {"b"}
    assert "git apply failed" in stored.plant_errors["b"]
    assert stored.skipped_rabbit_ids == []
    assert stored.answers[("a", "examples", 0)].verdict == "CAUGHT"
    assert stored.answers[("b", "examples", 0)].verdict == "DID_NOT_RUN"


def registered_worktrees(repo: Path) -> int:
    return git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ")


def test_cleanup_prunes_a_worktree_deleted_on_disk(make):
    repo, sha = make(GREEN_FILES)
    mgr = WorktreeManager()
    path = mgr.create(repo, sha)
    remove_tree(path)  # gone from disk but still registered with git
    assert registered_worktrees(repo) == 2
    ledger = DrillLedger()
    ledger.worktree_paths.append(str(path))
    replay_module._cleanup(ledger, repo)
    assert registered_worktrees(repo) == 1


def test_cleanup_removes_a_live_worktree(make):
    repo, sha = make(GREEN_FILES)
    mgr = WorktreeManager()
    path = mgr.create(repo, sha)
    mgr.apply(path, PATCH_CAUGHT)
    ledger = DrillLedger()
    ledger.worktree_paths.append(str(path))
    replay_module._cleanup(ledger, repo)
    assert not path.exists()
    assert registered_worktrees(repo) == 1


def test_no_worktree_stays_registered_after_replay(replayed_a_only):
    assert registered_worktrees(replayed_a_only.repo) == 1


def test_replay_cleans_up_registered_worktrees_when_a_run_fails(make, workdir, monkeypatch):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    leaked: list[Path] = []

    def leaky(repo_arg, base_commit, arm, seed, rabbits, ledger, timeout=None):
        path = WorktreeManager().create(repo_arg, base_commit)
        leaked.append(path)
        ledger.worktree_paths.append(str(path))
        remove_tree(path)  # deleted behind git's back: still registered
        raise RuntimeError("run exploded")

    monkeypatch.setattr(replay_module, "run_gate_with_baseline", leaky)
    with pytest.raises(RuntimeError, match="run exploded"):
        replay(repo, sha, folder, [0], workdir / "out.json")
    assert leaked
    assert registered_worktrees(repo) == 1


def test_spec_file_is_diff_folder_and_spec_hash_covers_sorted_diffs(replayed_b_then_a):
    record = replayed_b_then_a.record
    assert record.spec_file == str(replayed_b_then_a.folder)
    expected = hashlib.sha256("\n".join([PATCH_CAUGHT, PATCH_ESCAPED]).encode("utf-8"))
    assert record.spec_hash == expected.hexdigest()
