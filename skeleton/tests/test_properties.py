"""Property tests for the redrabbit engine."""

from __future__ import annotations

import json
import re
import string
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from _gitutil import git, install_containment, make_repo, remove_tree, write_rabbit
from redrabbit.parser import parse_requirements
from redrabbit.gate import SeededPytestGate
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.worktree import WorktreeManager
from test_gates_properties import guard_rabbits
from redrabbit.records import (
    DrillRecord,
    GateAnswer,
    Rabbit,
    ReviewerSettings,
    SeedWarning,
    drill_record_from_dict,
    drill_record_to_dict,
    rabbit_from_dict,
    rabbit_to_dict,
)

# Surrogates cannot be encoded as UTF-8 and never occur in real records.
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=40)
# A claim is one line; a patch id is lowercase hex; a commit is a 40-hex SHA.
_claims = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"), max_size=40
)
_hex = "0123456789abcdef"
_patch_ids = st.text(alphabet=_hex, min_size=1, max_size=40)
_shas = st.text(alphabet=_hex, min_size=40, max_size=40)
_rabbit_ids = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", fullmatch=True)
_remote_snapshots = st.dictionaries(_text, st.dictionaries(_text, _text, max_size=3), max_size=3)

_rabbits = st.builds(
    Rabbit,
    rabbit_id=_rabbit_ids,
    promise_id=_text,
    patch=_text,
    patch_id=_patch_ids,
    claim=_claims,
    situation=_text,
    status=st.sampled_from(["planted", "witnessed", "failed"]),
)

_seed_warnings = st.builds(
    SeedWarning,
    test_id=_text,
    reason=st.sampled_from(["explicit seed", "derandomize", "settings profile"]),
)

_arms = st.sampled_from(["examples", "full"])
_gate_names = st.sampled_from(["examples", "full", "reviewer", "hook-replay", "permission-rule", "git-hook"])
_seeds = st.integers(min_value=0, max_value=2**31)
_json_detail = st.dictionaries(
    st.sampled_from(["layer", "reason_code", "retained_live_entry", "gathered"]),
    st.one_of(
        st.none(),
        _text,
        st.fixed_dictionaries({"id": _text, "path": _text}),
    ),
    max_size=3,
)


@st.composite
def _answers_fn(draw, gates=_arms) -> GateAnswer:
    arm = draw(gates)
    if arm in ("examples", "full"):
        detail = {
            "seed": draw(_seeds),
            "arm": arm,
            "tests_selected": draw(st.integers(min_value=0, max_value=1000)),
            "tests_executed": draw(st.integers(min_value=0, max_value=1000)),
            "failing_test_ids": draw(st.lists(_text, max_size=3)),
            "warnings": [
                {"test_id": w.test_id, "reason": w.reason}
                for w in draw(st.lists(_seed_warnings, max_size=2))
            ],
        }
    else:
        detail = draw(_json_detail)
    return GateAnswer(
        verdict=draw(st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])),
        gate=arm,
        commands=draw(st.lists(st.lists(_text, min_size=1, max_size=4), max_size=3)),
        exit_code=draw(st.one_of(st.none(), st.integers(min_value=0, max_value=5))),
        duration_seconds=draw(st.floats(min_value=0, max_value=1e6, allow_nan=False)),
        durations=draw(st.lists(st.floats(min_value=0, max_value=1e6, allow_nan=False), max_size=2)),
        stdout_excerpt=draw(_text),
        stderr_excerpt=draw(_text),
        reason=draw(_text),
        detail=detail,
    )


_answers = _answers_fn()
_any_answers = _answers_fn(_gate_names)

_reviewer_settings = st.one_of(
    st.none(),
    st.builds(
        ReviewerSettings,
        agent_name=_text,
        agent_config=st.dictionaries(_text, _text, max_size=2),
        trust_tools=st.lists(_text, max_size=2),
        launch_args=st.lists(_text, max_size=3),
        timeout_seconds=st.floats(min_value=0, max_value=1e6, allow_nan=False),
        model=st.one_of(st.none(), _text),
    ),
)


@st.composite
def _drill_records(draw) -> DrillRecord:
    rabbits = draw(
        st.lists(st.one_of(_rabbits, guard_rabbits()), max_size=4,
                 unique_by=lambda r: r.rabbit_id)
    )
    answers = {}
    for r in rabbits:
        for arm, seed in draw(st.sets(st.tuples(_gate_names, _seeds), max_size=3)):
            a = draw(_answers_fn(st.just(arm)))
            answers[(r.rabbit_id, arm, seed)] = a
    baseline = {
        key: draw(_answers) for key in draw(st.sets(st.tuples(_arms, _seeds), max_size=3))
    }
    return DrillRecord(
        base_commit=draw(_shas),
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
        reviewer_answers_present=any(g == "reviewer" for (_, g, _) in answers),
        plant_errors=draw(st.dictionaries(_text, _text, max_size=2)),
        skipped_rabbit_ids=draw(st.lists(_text, max_size=2)),
        remote_snapshot=draw(_remote_snapshots),
        reviewer_settings=draw(_reviewer_settings),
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
        rabbit_id, gate, seed = key
        assert rabbit_id in rabbit_ids
        assert back.answers[key].gate == gate
        assert isinstance(seed, int)
    assert back == dr

# P-5: Parser never raises and reports valid source lines
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_parser_lines = st.lists(
    st.one_of(
        st.text(alphabet=string.printable.replace("\n", "").replace("\r", ""), max_size=30),
        st.sampled_from(
            ["## Acceptance Criteria", "1. item", "  continued", "## Other", "### Sub", "---", ""]
        ),
    ),
    max_size=20,
)
# Lines are joined with CRLF, CR or LF so the oracle is not tied to one convention.
_parser_text = st.tuples(_parser_lines, st.sampled_from(["\n", "\r\n", "\r"])).map(
    lambda pair: pair[1].join(pair[0])
)


@given(_parser_text)
def test_p5_parser_total_and_lines_valid(text: str):
    # The oracle splits on CRLF, CR and LF only. str.splitlines would also break on
    # \x0b, \x0c and Unicode separators, which the parser does not treat as line ends.
    lines = _LINE_BREAK.split(text)
    result = parse_requirements(text)
    for promise in result.promises:
        assert 1 <= promise.source_line <= len(lines)
        pieces = _LINE_BREAK.split(promise.text)
        start = promise.source_line - 1
        assert pieces[0] == lines[start]
        assert pieces == lines[start : start + len(pieces)]


@given(st.text(alphabet=string.printable, max_size=200))
def test_p5_parser_arbitrary_printable(text: str):
    lines = _LINE_BREAK.split(text)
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
        path = mgr.create(repo, sha)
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
        remove_tree(repo)


# P-7: Gate verdict is consistent with exit code, driven by real gate runs
_SUITE_FILES = {
    "pass": "def test_pass():\n    assert True\n",
    "fail": "def test_fail():\n    assert False\n",
    "skip": "import pytest\n\n\n@pytest.mark.skip(reason='x')\ndef test_skip():\n    assert False\n",
    "hyp_pass": "import pytest\n\n\n@pytest.mark.hypothesis\ndef test_hyp_pass():\n    pass\n",
    "hyp_fail": "import pytest\n\n\n@pytest.mark.hypothesis\ndef test_hyp_fail():\n    assert False\n",
    "broken": "def test_broken(:\n    pass\n",
}


def _expected_outcome(kinds: list[str], arm: str) -> tuple[str, int | None]:
    """What pytest must do for this suite, worked out from how the suite was built."""
    if "broken" in kinds:
        return "DID_NOT_RUN", 2  # collection error
    runs = [k for k in kinds if k in ("pass", "fail") or (k.startswith("hyp_") and arm == "full")]
    if not runs:
        return "DID_NOT_RUN", None  # exit code 0 (all skipped) or 5 (nothing selected)
    failing = any(k in ("fail", "hyp_fail") for k in runs)
    return ("CAUGHT", 1) if failing else ("ESCAPED", 0)


@settings(max_examples=10, deadline=None)
@given(
    kinds=st.lists(st.sampled_from(sorted(_SUITE_FILES)), unique=True, max_size=3),
    arm=_arms,
    seed=st.integers(min_value=0, max_value=3),
)
def test_p7_verdict_consistent_with_exit_code(kinds: list[str], arm: str, seed: int):
    suite = Path(tempfile.mkdtemp(prefix="rr-p7-"))
    try:
        for kind in kinds:
            (suite / f"test_{kind}.py").write_text(_SUITE_FILES[kind], encoding="utf-8")
        answer = SeededPytestGate().run(suite, arm, seed, timeout=120)
    finally:
        remove_tree(suite)

    # The invariants, checked on what the gate really returned.
    if answer.exit_code == 0 and answer.tests_executed > 0:
        assert answer.verdict == "ESCAPED"
    if answer.exit_code == 1 and answer.tests_executed > 0:
        assert answer.verdict == "CAUGHT"
    if answer.verdict == "DID_NOT_RUN":
        assert (
            answer.tests_executed == 0
            or answer.exit_code in {2, 3, 4, 5}
            or answer.exit_code is None
        )
    # And the outcome the suite's construction predicts.
    verdict, exit_code = _expected_outcome(kinds, arm)
    assert answer.verdict == verdict
    if exit_code is not None:
        assert answer.exit_code == exit_code


# P-1 / P-2: headcount accounts for every planted rabbit and finds no leaked ref
_words = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=8)


@contextmanager
def _planted_repo(words: list[str]):
    """Plant one rabbit per word in throwaway worktrees, remove them, yield the drill."""
    from test_headcount import make_drill, make_rabbit

    repo, sha = make_repo({"f.txt": "base\n"})
    try:
        rabbits = []
        paths = []
        for i, word in enumerate(words):
            patch = f"--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-base\n+{word}{i}\n"
            rabbits.append(make_rabbit(f"r{i}", patch))
            mgr = WorktreeManager()
            path = mgr.create(repo, sha)
            mgr.apply(path, patch)
            try:
                paths.append(str(path))
                assert (path / "f.txt").read_text(encoding="utf-8") == f"{word}{i}\n"
            finally:
                mgr.remove(path)
        # Containment goes in after the worktrees are gone. The headcount tests start from a repository
        # that has hooks, but no live entry exists while the worktrees are made, so the hooks would only
        # have approved each ref update at 0.2 s per call.
        install_containment(repo)
        yield repo, make_drill(rabbits, paths=paths)
    finally:
        remove_tree(repo)


@settings(max_examples=10, deadline=None)
@given(st.lists(_words, max_size=3))
def test_p1_headcount_accounts_for_every_rabbit(words: list[str]):
    with _planted_repo(words) as (repo, drill):
        report = run_headcount(repo, drill)
    assert report.planted_count == report.counted_back_count == len(words)
    assert report.leftover_worktrees == []
    assert report.rabbit_refs == []


@settings(max_examples=10, deadline=None)
@given(st.lists(_words, min_size=1, max_size=3))
def test_p2_no_ref_reaches_rabbit_after_cleanup(words: list[str]):
    with _planted_repo(words) as (repo, drill):
        assert run_headcount(repo, drill).rabbit_refs == []

        # Now commit rabbit r0 on a branch: the headcount must see it.
        git(repo, "checkout", "-q", "-b", "leaky")
        (repo / "f.txt").write_text(f"{words[0]}0\n", encoding="utf-8", newline="")
        git(repo, "commit", "-q", "-am", "leak")
        git(repo, "checkout", "-q", "-")
        with pytest.raises(HeadcountError) as exc:
            run_headcount(repo, drill)
        assert "leaky" in str(exc.value)
        assert "rabbit r0" in str(exc.value)


# P-4: replay reproduces the answers stored in a drill record
def _comparable(answer: GateAnswer):
    return (
        answer.verdict,
        answer.exit_code,
        answer.tests_selected,
        answer.tests_executed,
        sorted(answer.failing_test_ids),
    )


# One example test plus one Hypothesis test, so the "full" arm really depends on the seed.
_P4_FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": (
        "import mod\n"
        "from hypothesis import given, settings, strategies as st\n\n\n"
        "def test_value():\n    assert mod.VALUE == 1\n\n\n"
        "@settings(max_examples=5, deadline=None)\n"
        "@given(st.integers(min_value=1, max_value=9))\n"
        "def test_scaled(n):\n    assert mod.VALUE * n == n\n"
    ),
}


@settings(max_examples=10, deadline=None)
@given(value=st.sampled_from(["2", "1  # same"]))  # one CAUGHT and one ESCAPED rabbit
def test_p4_replay_matches_stored_record(value: str):
    from redrabbit.replay import replay

    seeds = [0, 1]
    repo, sha = make_repo(_P4_FILES)
    install_containment(repo)
    work = Path(tempfile.mkdtemp(prefix="rr-p4-"))
    try:
        folder = work / "diffs"
        folder.mkdir()
        patch = (
            "diff --git a/mod.py b/mod.py\n"
            f"--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = {value}\n"
        )
        write_rabbit(folder, "r0", patch)
        replay(repo, sha, folder, seeds, work / "first.json")
        with open(work / "first.json", encoding="utf-8") as fh:
            stored = drill_record_from_dict(json.load(fh))
        assert {k[2] for k in stored.answers} == set(seeds)
        again, _ = replay(
            repo, stored.base_commit, folder,
            sorted({k[2] for k in stored.answers}), work / "second.json",
        )
        assert set(again.answers) == set(stored.answers)
        for key, old in stored.answers.items():
            assert _comparable(again.answers[key]) == _comparable(old)
    finally:
        remove_tree(work)
        remove_tree(repo)