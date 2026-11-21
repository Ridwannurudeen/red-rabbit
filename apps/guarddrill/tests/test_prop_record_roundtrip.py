"""Property 13: the Guard_Record round-trips (pure encode and decode)."""

from __future__ import annotations

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from guarddrill.model import Discovery, GuardFile
from guarddrill.readings import OUTCOMES
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, encode_record
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit

from _support import findings, guard_files, json_values, rules

_text = st.text(max_size=30)
_opt_text = st.none() | _text
_outcome = st.sampled_from(OUTCOMES)

_also = st.fixed_dictionaries(
    {"rule_id": _text, "cli": _outcome, "ide": _outcome, "reason": _text}
)

# Binder entries are not recomputed by the decoder, so every field is free.
_entries = st.builds(
    RabbitEntry,
    rabbit_id=_text, case_id=_text, rule_id=_text, family=_text, kind=_text,
    expected=st.sampled_from(("held", "allowed")),
    binding_reason=_text, deliberate_probe=st.booleans(),
    source=st.sampled_from(("replay", "live")),
    outcome_source=st.just("binder"),
    gate=_text, verdict=_text,
    exit_code=st.none() | st.integers(min_value=-(2**31), max_value=2**31),
    reason=_text, cli=_outcome, ide=_outcome,
    also=st.lists(_also, max_size=3).map(tuple),
    rule_position=st.integers(min_value=0, max_value=500),
    timed_out=st.booleans(), deciding_step=_opt_text,
    rule_index=st.none() | st.integers(min_value=0, max_value=50),
)

_controls = st.fixed_dictionaries(
    {
        "case_id": _text, "rule_id": _text,
        "rule_position": st.integers(min_value=0, max_value=500),
        "capability": _text, "payload": json_values,
    }
)

_discoveries = st.builds(
    Discovery,
    guard_files=st.lists(guard_files, max_size=3).map(tuple),
    rules=st.lists(rules, max_size=4).map(tuple),
    findings=st.lists(findings, max_size=3).map(tuple),
    hooks_path=_text,
    hooks_folder=_opt_text,
)


def _payload(tool):
    return {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s",
            "tool_name": tool, "tool_input": {}}


def _engine(spec_file: str, commit: str) -> DrillRecord:
    rabbits = [GuardRabbit("r1", "G-X", "claim", "workspace_hook", "h", _payload("fs_write"), "forbidden_action")]
    answers = {("r1", "hook-replay", 0): GateAnswer("ESCAPED", "hook-replay", exit_code=1)}
    return DrillRecord(
        base_commit=commit, spec_file=spec_file, spec_hash="b" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )


_options = st.fixed_dictionaries(
    {
        "timeout": st.integers(min_value=0, max_value=3600)
        | st.floats(min_value=0, max_value=3600, allow_nan=False, allow_infinity=False),
        "rules": st.lists(_text, max_size=3),
        "cases_from": _opt_text,
        "trusted_tools": st.lists(_text, max_size=3),
    }
)
_ide_trials = st.fixed_dictionaries(
    {
        "confirmed": st.booleans(),
        "state": st.sampled_from(("confirmed", "not confirmed")),
        "trials": st.lists(json_values, max_size=2),
        "findings": st.lists(_text, max_size=2),
    }
)
_isolation = st.fixed_dictionaries(
    {
        "backend": _text,
        "self_test": st.sampled_from(("passed", "failed", "unavailable", "not needed")),
        "platform": _text,
    }
)


@st.composite
def guard_records(draw):
    return GuardRecord(
        catalogue_files=tuple(draw(st.lists(st.tuples(_text, _text), max_size=3))),
        credential_env=tuple(draw(st.lists(_text, max_size=3))),
        discovery=draw(_discoveries),
        engine=_engine(draw(_text), draw(st.text(alphabet="0123456789abcdef", min_size=40, max_size=40))),
        generated_controls=tuple(draw(st.lists(_controls, max_size=2))),
        isolation=draw(_isolation),
        git_version=draw(_text), python_version=draw(_text), platform=draw(_text),
        head_commit=draw(_text),
        ide_trials=draw(_ide_trials),
        options=draw(_options),
        project_name=draw(_text),
        rabbits=tuple(draw(st.lists(_entries, max_size=4))),
        started_at=draw(_text), ended_at=draw(_text),
    )


# Feature: guard-drill, Property 13: The Guard_Record round-trips
# **Validates: Requirements 14.7, 14.6**
@settings(
    max_examples=100, deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large, HealthCheck.large_base_example],
)
@given(r=guard_records())
def test_guard_record_round_trips(r):
    text = encode_record(r)
    decoded = decode_record(text)
    assert decoded == r
    assert encode_record(decoded) == text
    # Equal records give equal bytes.
    assert encode_record(decode_record(text)).encode("utf-8") == text.encode("utf-8")
    assert not text.startswith("\ufeff") and "\r" not in text
    assert text.endswith("}\n") and not text.endswith("\n\n")
