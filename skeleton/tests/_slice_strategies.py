"""Hypothesis strategies shared by the slice tests."""

from __future__ import annotations

from hypothesis import strategies as st

from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    Promise,
    ReviewerSettings,
)

# Hostile but JSON-safe text: markup, quotes, control characters, non-ASCII.
_HOSTILE = st.one_of(
    st.text(max_size=30),
    st.sampled_from(
        [
            "<script>alert(1)</script>",
            "a & b < c > d \" e ' f",
            "tab\there",
            "esc\x1b[31mred",
            "line1\nline2",
            "cr\r\nlf",
            "\u00e5\u00f8\u00e6 \u4e2d\u6587 \U0001f407",
            "",
        ]
    ),
)
_SINGLE_LINE = _HOSTILE.map(lambda s: s.replace("\r", " ").replace("\n", " "))
_HEX = st.text(alphabet="0123456789abcdef", min_size=1, max_size=40)
_SHA40 = st.text(alphabet="0123456789abcdef", min_size=40, max_size=40)
_SHA64 = st.text(alphabet="0123456789abcdef", min_size=64, max_size=64)
_GATES = ("examples", "full", "reviewer", "extra")
_FLOAT = st.floats(min_value=0, max_value=1e6, allow_nan=False, allow_infinity=False)
_JSON_LEAF = st.one_of(st.integers(-1000, 1000), _HOSTILE, st.booleans(), st.none())
_DETAIL = st.dictionaries(st.text(max_size=8), _JSON_LEAF, max_size=4)


@st.composite
def st_reviewer_settings(draw) -> ReviewerSettings:
    user = draw(st.booleans())
    return ReviewerSettings(
        agent_name=draw(_SINGLE_LINE),
        agent_config=draw(_DETAIL),
        trust_tools=draw(st.lists(_SINGLE_LINE, max_size=3)),
        launch_args=draw(st.lists(_HOSTILE, max_size=4)),
        timeout_seconds=draw(_FLOAT),
        model=draw(st.one_of(st.none(), _SINGLE_LINE)),
        kind="user" if user else "built-in",
        config_path=draw(st.text(min_size=1, max_size=30)) if user else None,
        config_sha256=draw(_SHA64) if user else None,
    )


@st.composite
def st_answer(draw, gate: str) -> GateAnswer:
    return GateAnswer(
        verdict=draw(st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])),
        gate=gate,
        commands=draw(st.lists(st.lists(_HOSTILE, max_size=3), max_size=2)),
        exit_code=draw(st.one_of(st.none(), st.integers(-5, 300))),
        duration_seconds=draw(_FLOAT),
        durations=draw(st.lists(_FLOAT, max_size=3)),
        stdout_excerpt=draw(_HOSTILE),
        stderr_excerpt=draw(_HOSTILE),
        reason=draw(_HOSTILE),
        detail=draw(_DETAIL),
    )


@st.composite
def st_drill_record(draw) -> DrillRecord:
    n_criteria = draw(st.integers(0, 4))
    ids = draw(
        st.lists(
            st.text(alphabet="ABCXYZ-0123456789.", min_size=1, max_size=8),
            min_size=n_criteria,
            max_size=n_criteria,
            unique=True,
        )
    )
    criteria = [
        Promise(id=i, text=draw(_SINGLE_LINE), source_line=draw(st.integers(0, 10_000)))
        for i in ids
    ]
    n_rabbits = draw(st.integers(0, 4))
    rabbit_ids = [f"r{k}" for k in range(n_rabbits)]
    promise_choices = ids + ["NOT-IN-SPEC"]
    rabbits = [
        CodeRabbit(
            rabbit_id=rid,
            promise_id=draw(st.sampled_from(promise_choices)),
            patch=draw(_HOSTILE),
            patch_id=draw(_HEX),
            claim=draw(_SINGLE_LINE),
            situation=draw(_HOSTILE),
            status=draw(st.sampled_from(["planted", "witnessed", "failed"])),
        )
        for rid in rabbit_ids
    ]
    seeds = draw(st.lists(st.integers(0, 5), max_size=3, unique=True))
    answers = {}
    baseline = {}
    for gate in _GATES:
        for seed in seeds:
            for rid in rabbit_ids:
                if draw(st.booleans()):
                    answers[(rid, gate, seed)] = draw(st_answer(gate))
            if draw(st.booleans()):
                baseline[(gate, seed)] = draw(st_answer(gate))
    return DrillRecord(
        base_commit=draw(_SHA40),
        spec_file=draw(_SINGLE_LINE),
        spec_hash=draw(_SHA64),
        rabbits=rabbits,
        answers=answers,
        baseline_answers=baseline,
        worktree_paths=draw(st.lists(_SINGLE_LINE, max_size=3)),
        planted_count=draw(st.integers(0, 10)),
        started_at=draw(_SINGLE_LINE),
        ended_at=draw(_SINGLE_LINE),
        commands=draw(st.lists(st.lists(_HOSTILE, max_size=3), max_size=3)),
        python_version=draw(_SINGLE_LINE),
        pytest_version=draw(_SINGLE_LINE),
        hypothesis_version=draw(_SINGLE_LINE),
        git_version=draw(_SINGLE_LINE),
        reviewer_answers_present=draw(st.booleans()),
        plant_errors=draw(st.dictionaries(st.sampled_from(rabbit_ids or ["x"]), _HOSTILE, max_size=2)),
        skipped_rabbit_ids=draw(st.lists(st.sampled_from(rabbit_ids or ["x"]), max_size=2)),
        remote_snapshot=draw(
            st.dictionaries(_SINGLE_LINE, st.dictionaries(_SINGLE_LINE, _SHA40, max_size=2), max_size=2)
        ),
        reviewer_settings=draw(st.one_of(st.none(), st_reviewer_settings())),
        repo_files_sha256=draw(st.one_of(st.just(""), _SHA64)),
        repo_files_excluded=draw(st.lists(_SINGLE_LINE, max_size=2)),
        criteria=criteria,
        not_tested=draw(st.dictionaries(_SINGLE_LINE, _SINGLE_LINE, max_size=3)),
    )
