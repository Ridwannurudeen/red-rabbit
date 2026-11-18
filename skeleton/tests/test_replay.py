"""Tests for replay() and the CLI, using real temporary git repositories."""

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, make_repo
replay_module = importlib.import_module("redrabbit.replay")
from redrabbit.headcount import HeadcountError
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
    return f"--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = {value}\n"


PATCH_CAUGHT = patch_for("2")
PATCH_ESCAPED = patch_for("1  # same")


def write_rabbit(
    folder: Path,
    name: str,
    diff: str | bytes,
    promise_id: str = "1",
) -> None:
    data = diff if isinstance(diff, bytes) else diff.encode("utf-8")
    (folder / f"{name}.diff").write_bytes(data)
    record = {
        "rabbit_id": name,
        "promise_id": promise_id,
        "patch": "",
        "patch_id": "",
        "claim": "claim",
        "situation": "situation",
        "status": "planted",
    }
    with open(folder / f"{name}.json", "w", encoding="utf-8") as fh:
        json.dump(record, fh)


@pytest.fixture
def workdir():
    path = Path(tempfile.mkdtemp(prefix="rr-replay-test-"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def make():
    repos: list[Path] = []

    def build(files):
        repo, sha = make_repo(files)
        repos.append(repo)
        return repo, sha

    yield build
    for repo in repos:
        shutil.rmtree(repo, ignore_errors=True)


def diffs(workdir: Path, **named: str) -> Path:
    folder = workdir / "diffs"
    folder.mkdir(exist_ok=True)
    for name, diff in named.items():
        write_rabbit(folder, name, diff)
    return folder


def test_two_diffs_give_two_rabbits(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT, b=PATCH_ESCAPED)
    record, _ = replay(repo, sha, folder, [0], workdir / "out.json")
    assert len(record.rabbits) == 2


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


def test_abbreviated_sha_is_resolved_to_full_sha(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    record, _ = replay(repo, sha[:8], folder, [0], workdir / "out.json")
    assert record.base_commit == sha
    assert len(record.base_commit) == 40


def test_reviewer_answers_present_is_false(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT)
    out = workdir / "out.json"
    record, _ = replay(repo, sha, folder, [0], out)
    assert record.reviewer_answers_present is False
    with open(out, encoding="utf-8") as fh:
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


def test_diffs_processed_in_lexicographic_order(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = workdir / "diffs"
    folder.mkdir()
    write_rabbit(folder, "b", PATCH_ESCAPED)
    write_rabbit(folder, "a", PATCH_CAUGHT)
    record, _ = replay(repo, sha, folder, [0], workdir / "out.json")
    assert [r.rabbit_id for r in record.rabbits] == ["a", "b"]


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
    patches: list[str | None] = []
    real_create = WorktreeManager.create

    def spy(self, repo_arg, commit, patch):
        patches.append(patch)
        return real_create(self, repo_arg, commit, patch)

    monkeypatch.setattr(WorktreeManager, "create", spy)
    record, report = replay(repo, sha, folder, [0], workdir / "out.json")
    assert patches
    assert all(p is None for p in patches)
    assert len(record.answers) == 4
    assert all(a.verdict == "DID_NOT_RUN" for a in record.answers.values())
    assert report.leftover_worktrees == []


def test_replay_returns_real_headcount_report(make, workdir):
    repo, sha = make(GREEN_FILES)
    folder = diffs(workdir, a=PATCH_CAUGHT, b=PATCH_ESCAPED)
    record, report = replay(repo, sha, folder, [0, 1], workdir / "out.json")
    assert report.planted_count == report.counted_back_count == len(record.rabbits) == 2
    assert report.leftover_worktrees == []
    assert report.rabbit_refs == []
    assert record.worktree_paths
    assert not any(Path(p).exists() for p in record.worktree_paths)
    assert (workdir / "out.json").is_file()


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
        b"--- a/mod.py\r\n+++ b/mod.py\r\n@@ -1 +1 @@\r\n-VALUE = 1\r\n+VALUE = 2\r\n"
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
