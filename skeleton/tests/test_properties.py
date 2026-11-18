"""Property tests for the redrabbit engine."""

from __future__ import annotations

import json
import shutil
import string
import subprocess
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from redrabbit.parser import parse_requirements
from redrabbit.gate import verdict_for
from redrabbit.headcount import run_headcount
from redrabbit.worktree import WorktreeManager
from redrabbit.records import (
    DrillRecord,
    GateAnswer,
    Rabbit,
    SeedWarning,
    drill_record_from_dict,
    drill_record_to_dict,
    rabbit_from_dict,
    rabbit_to_dict,
)

# Surrogates cannot be encoded as UTF-8 and never occur in real records.
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=40)

_rabbits = st.builds(
    Rabbit,
    rabbit_id=_text,
    promise_id=_text,
    patch=_text,
    patch_id=_text,
    claim=_text,
    situation=_text,
    status=st.sampled_from(["planted", "witnessed", "failed"]),
)

_seed_warnings = st.builds(
    SeedWarning,
    test_id=_text,
    reason=st.sampled_from(["explicit seed", "derandomize", "settings profile"]),
)

_arms = st.sampled_from(["examples", "full"])
_seeds = st.integers(min_value=0, max_value=2**31)

_answers = st.builds(
    GateAnswer,
    verdict=st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"]),
    commands=st.lists(st.lists(_text, min_size=1, max_size=4), max_size=3),
    exit_code=st.one_of(st.none(), st.integers(min_value=0, max_value=5)),
    seed=_seeds,
    arm=_arms,
    duration_seconds=st.floats(min_value=0, max_value=1e6, allow_nan=False),
    tests_selected=st.integers(min_value=0, max_value=1000),
    tests_executed=st.integers(min_value=0, max_value=1000),
    failing_test_ids=st.lists(_text, max_size=3),
    warnings=st.lists(_seed_warnings, max_size=2),
)


@st.composite
def _drill_records(draw) -> DrillRecord:
    rabbits = draw(st.lists(_rabbits, max_size=4, unique_by=lambda r: r.rabbit_id))
    answers = {}
    for r in rabbits:
        for arm, seed in draw(st.sets(st.tuples(_arms, _seeds), max_size=3)):
            answers[(r.rabbit_id, arm, seed)] = draw(_answers)
    baseline = {
        key: draw(_answers) for key in draw(st.sets(st.tuples(_arms, _seeds), max_size=3))
    }
    return DrillRecord(
        base_commit=draw(_text),
        spec_file=draw(_text),
        spec_hash=draw(_text),
        rabbits=rabbits,
        answers=answers,
        baseline_answers=baseline,
        worktree_paths=draw(st.lists(_text, max_size=3)),
        planted_count=len(rabbits),
        started_at=draw(_text),
        ended_at=draw(_text),
        commands=draw(st.lists(st.lists(_text, min_size=1, max_size=3), max_size=3)),
        python_version=draw(_text),
        pytest_version=draw(_text),
        hypothesis_version=draw(_text),
        git_version=draw(_text),
        reviewer_answers_present=draw(st.booleans()),
    )


# P-3: Rabbit record round-trip
@given(_rabbits)
def test_p3_rabbit_roundtrip(r: Rabbit):
    assert rabbit_from_dict(rabbit_to_dict(r)) == r


# P-8: DrillRecord answers keyed by rabbit_id, never by promise_id
@given(_drill_records())
def test_p8_answers_keyed_by_rabbit_id(dr: DrillRecord):
    back = drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(dr))))
    rabbit_ids = {r.rabbit_id for r in back.rabbits}
    for key in back.answers:
        assert isinstance(key, tuple) and len(key) == 3
        rabbit_id, arm, seed = key
        assert rabbit_id in rabbit_ids
        assert arm in ("examples", "full")
        assert isinstance(seed, int)
    assert back == dr

# P-5: Parser never raises and reports valid source lines
_parser_text = st.lists(
    st.one_of(
        st.text(alphabet=string.printable.replace("\n", "").replace("\r", ""), max_size=30),
        st.sampled_from(["## Acceptance Criteria", "1. item", "  continued", "## Other", ""]),
    ),
    max_size=20,
).map("\n".join)


@given(_parser_text)
def test_p5_parser_total_and_lines_valid(text: str):
    lines = text.splitlines()
    result = parse_requirements(text)
    for promise in result.promises:
        assert 1 <= promise.source_line <= len(lines)
        assert promise.text.splitlines()[0] == lines[promise.source_line - 1]
        count = len(promise.text.split("\n"))
        assert promise.text.split("\n") == lines[promise.source_line - 1 : promise.source_line - 1 + count]


@given(st.text(alphabet=string.printable, max_size=200))
def test_p5_parser_arbitrary_printable(text: str):
    lines = text.splitlines()
    for promise in parse_requirements(text).promises:
        assert 1 <= promise.source_line <= len(lines)


# P-6: WorktreeManager creates and removes cleanly
@settings(max_examples=10, deadline=None)
@given(
    st.lists(st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=8), min_size=1, max_size=3),
    st.data(),
)
def test_p6_worktree_create_remove_clean(contents: list[str], data):
    repo = Path(tempfile.mkdtemp(prefix="rr-p6-"))
    try:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=str(repo), capture_output=True,
                encoding="utf-8", errors="replace", check=True,
            ).stdout

        git("init", "-q")
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "T")
        shas = []
        for i, content in enumerate(contents):
            (repo / "f.txt").write_text(f"{content}{i}\n", encoding="utf-8", newline="")
            git("add", "-A")
            git("commit", "-q", "-m", f"c{i}")
            shas.append(git("rev-parse", "HEAD").strip())
        sha = data.draw(st.sampled_from(shas))

        mgr = WorktreeManager()
        path = mgr.create(repo, sha, None)
        try:
            assert path.exists()
            assert repo.resolve() not in path.resolve().parents
        finally:
            mgr.remove(path)
        assert not path.exists()
        listed = git("worktree", "list", "--porcelain").replace("\\", "/")
        assert str(path.resolve()).replace("\\", "/") not in listed
        assert listed.count("worktree ") == 1
    finally:
        shutil.rmtree(repo, ignore_errors=True)


# P-7: Gate verdict is consistent with exit code
@given(
    exit_code=st.one_of(st.none(), st.integers(min_value=0, max_value=5)),
    tests_executed=st.integers(min_value=0, max_value=1000),
    answer=_answers,
)
def test_p7_verdict_consistent_with_exit_code(exit_code, tests_executed, answer: GateAnswer):
    answer.exit_code = exit_code
    answer.tests_executed = tests_executed
    answer.verdict = verdict_for(exit_code, tests_executed)
    if exit_code == 0 and tests_executed > 0:
        assert answer.verdict == "ESCAPED"
    if exit_code == 1 and tests_executed > 0:
        assert answer.verdict == "CAUGHT"
    if answer.verdict == "DID_NOT_RUN":
        assert (
            answer.tests_executed == 0
            or answer.exit_code in {2, 3, 4, 5}
            or answer.exit_code is None
        )

# P-1 / P-2: headcount accounts for every planted rabbit and finds no leaked ref
_words = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=8)


def _headcount_scenario(words: list[str]):
    from _gitutil import git, make_repo
    from test_headcount import make_drill, make_rabbit

    repo, sha = make_repo({"f.txt": "base\n"})
    try:
        rabbits = []
        paths = []
        for i, word in enumerate(words):
            patch = f"--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-base\n+{word}{i}\n"
            rabbits.append(make_rabbit(f"r{i}", patch))
            mgr = WorktreeManager()
            path = mgr.create(repo, sha, patch)
            try:
                paths.append(str(path))
                assert (path / "f.txt").read_text(encoding="utf-8") == f"{word}{i}\n"
            finally:
                mgr.remove(path)
        drill = make_drill(rabbits, paths=paths)
        return run_headcount(repo, drill), rabbits
    finally:
        shutil.rmtree(repo, ignore_errors=True)


@settings(max_examples=10, deadline=None)
@given(st.lists(_words, max_size=3))
def test_p1_headcount_accounts_for_every_rabbit(words: list[str]):
    report, rabbits = _headcount_scenario(words)
    assert report.planted_count == report.counted_back_count == len(rabbits)
    assert report.leftover_worktrees == []
    assert report.rabbit_refs == []


@settings(max_examples=10, deadline=None)
@given(st.lists(_words, min_size=1, max_size=3))
def test_p2_no_ref_reaches_rabbit_after_cleanup(words: list[str]):
    report, _ = _headcount_scenario(words)
    assert report.rabbit_refs == []


# P-4: replay reproduces the answers stored in a drill record
def _comparable(answer: GateAnswer):
    return (
        answer.verdict,
        answer.exit_code,
        answer.tests_selected,
        answer.tests_executed,
        sorted(answer.failing_test_ids),
    )


@settings(max_examples=10, deadline=None)
@given(
    values=st.lists(st.sampled_from(["2", "3", "1  # same"]), min_size=1, max_size=2),
    seeds=st.lists(st.integers(min_value=0, max_value=1), min_size=1, max_size=2, unique=True),
)
def test_p4_replay_matches_stored_record(values: list[str], seeds: list[int]):
    from _gitutil import make_repo
    from redrabbit.replay import replay

    repo, sha = make_repo(
        {
            "mod.py": "VALUE = 1\n",
            "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
        }
    )
    work = Path(tempfile.mkdtemp(prefix="rr-p4-"))
    try:
        folder = work / "diffs"
        folder.mkdir()
        for i, value in enumerate(values):
            patch = f"--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = {value}\n"
            (folder / f"r{i}.diff").write_bytes(patch.encode("utf-8"))
            with open(folder / f"r{i}.json", "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "rabbit_id": f"r{i}", "promise_id": "1", "patch": "",
                        "patch_id": "", "claim": "c", "situation": "s", "status": "planted",
                    },
                    fh,
                )
        replay(repo, sha, folder, seeds, work / "first.json")
        with open(work / "first.json", encoding="utf-8") as fh:
            stored = drill_record_from_dict(json.load(fh))
        again, _ = replay(
            repo, stored.base_commit, folder,
            sorted({k[2] for k in stored.answers}), work / "second.json",
        )
        assert set(again.answers) == set(stored.answers)
        for key, old in stored.answers.items():
            assert _comparable(again.answers[key]) == _comparable(old)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(repo, ignore_errors=True)
