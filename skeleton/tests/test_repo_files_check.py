"""Repository file check around every worktree run, and the headcount's recomputation.

Every test uses a real temporary git repository with containment installed. No gate
here starts a process.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from redrabbit import guardscratch
from redrabbit.drill import DrillLedger, run_all_gates
from redrabbit.gateapi import GateContext
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    drill_record_from_dict,
    drill_record_to_dict,
)
from redrabbit.replay import _output_exclusion

FILES = {"mod.py": "VALUE = 1\n", "keep.txt": "keep\n"}
PATCH = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"


class EditingGate:
    """Writes into the drill repository (not the worktree) while it runs, when told to."""

    name = "editing"
    scope = "rabbit"
    starts_process = False

    def __init__(self, relative: str | None) -> None:
        self.relative = relative

    def accepts(self, rabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def run(self, context, rabbit):
        if self.relative is not None:
            target = Path(context.repo) / self.relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("edited during the run\n", encoding="utf-8")
        return GateAnswer(verdict="CAUGHT", gate=self.name)


@pytest.fixture
def repo():
    folder, sha = make_repo(FILES)
    install_containment(folder)
    try:
        yield folder, sha
    finally:
        remove_tree(folder)


def _rabbit() -> CodeRabbit:
    return CodeRabbit("r1", "p1", PATCH, "0" * 40, "claim", "situation", "planted")


def _run(folder: Path, sha: str, gate, exclude=()):
    ledger = DrillLedger(watch_exclude=list(exclude))
    run = run_all_gates(
        folder, sha, [(_rabbit(), PATCH)], [gate], ledger, context=GateContext(timeout=60))
    return run.answers[("r1", gate.name, 0)]


def test_a_quiet_repository_leaves_the_gate_answer_alone(repo):
    folder, sha = repo
    assert _run(folder, sha, EditingGate(None)).verdict == "CAUGHT"


def test_a_file_written_into_the_repository_during_the_run_is_did_not_run_with_its_path(repo):
    folder, sha = repo
    answer = _run(folder, sha, EditingGate("intruder.txt"))
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.detail["repo_changed"] == ["intruder.txt"]
    assert "intruder.txt" in answer.reason


def test_a_changed_tracked_file_is_named(repo):
    folder, sha = repo
    answer = _run(folder, sha, EditingGate("keep.txt"))
    assert answer.verdict == "DID_NOT_RUN" and answer.detail["repo_changed"] == ["keep.txt"]


def test_the_drills_output_folder_is_left_out(repo):
    folder, sha = repo
    answer = _run(folder, sha, EditingGate("out/record.json"), exclude=["out"])
    assert answer.verdict == "CAUGHT"


# ------------------------------------------------------------------ the headcount


def _drill(folder: Path, sha: str, digest: str, excluded=()) -> DrillRecord:
    return DrillRecord(
        base_commit=sha, spec_file="", spec_hash="", rabbits=[], answers={},
        baseline_answers={}, worktree_paths=[], planted_count=0, started_at="", ended_at="",
        commands=[], python_version="", pytest_version="", hypothesis_version="",
        git_version="", reviewer_answers_present=False, repo_files_sha256=digest,
        repo_files_excluded=list(excluded),
    )


def _digest(folder: Path, excluded=()) -> str:
    return guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(folder, excluded))


def test_headcount_passes_when_the_files_are_as_recorded(repo):
    folder, sha = repo
    run_headcount(folder, _drill(folder, sha, _digest(folder)))


def test_headcount_fails_when_a_file_changed_after_the_drill_started(repo):
    folder, sha = repo
    digest = _digest(folder)
    (folder / "keep.txt").write_text("changed\n", encoding="utf-8")
    with pytest.raises(HeadcountError, match="files changed since the drill started"):
        run_headcount(folder, _drill(folder, sha, digest))


def test_headcount_skips_a_record_without_a_digest(repo):
    folder, sha = repo
    (folder / "keep.txt").write_text("changed\n", encoding="utf-8")
    run_headcount(folder, _drill(folder, sha, ""))


def test_headcount_leaves_out_the_recorded_output_folder(repo):
    folder, sha = repo
    digest = _digest(folder, ["out"])
    (folder / "out").mkdir()
    (folder / "out" / "record.json").write_text("{}", encoding="utf-8")
    run_headcount(folder, _drill(folder, sha, digest, ["out"]))


def test_record_roundtrip_keeps_the_digest_and_the_exclusion(repo):
    folder, sha = repo
    record = _drill(folder, sha, _digest(folder), ["out"])
    assert drill_record_from_dict(drill_record_to_dict(record)) == record


def test_record_without_the_keys_loads_with_no_digest(repo):
    folder, sha = repo
    data = drill_record_to_dict(_drill(folder, sha, "x"))
    del data["repo_files_sha256"], data["repo_files_excluded"]
    loaded = drill_record_from_dict(data)
    assert loaded.repo_files_sha256 == "" and loaded.repo_files_excluded == []


def test_output_exclusion_is_the_folder_or_the_file_in_the_root(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    assert _output_exclusion(repo_dir, repo_dir / "reports" / "r.json") == ["reports"]
    assert _output_exclusion(repo_dir, repo_dir / "r.json") == ["r.json"]
    assert _output_exclusion(repo_dir, tmp_path / "elsewhere" / "r.json") == []