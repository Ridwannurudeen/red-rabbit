"""Tests for the generalised GateAnswer and the excerpt helper."""

from __future__ import annotations

import json

import pytest

from redrabbit.records import (
    EXCERPT_LIMIT,
    GateAnswer,
    SeedWarning,
    _answer_from_dict,
    _answer_to_dict,
    excerpt,
)


def _roundtrip(a: GateAnswer) -> GateAnswer:
    return _answer_from_dict(json.loads(json.dumps(_answer_to_dict(a))))


def test_excerpt_none_and_short():
    assert excerpt(None) == ""
    assert excerpt("") == ""
    assert excerpt("x" * EXCERPT_LIMIT) == "x" * EXCERPT_LIMIT


def test_excerpt_2001_chars_keeps_tail_with_note():
    text = "a" + "b" * 2000
    out = excerpt(text)
    assert out == "[... 1 chars cut ...]\n" + "b" * 2000


def test_legacy_answer_loads_with_gate_and_properties():
    legacy = {
        "verdict": "CAUGHT",
        "commands": [["python", "-m", "pytest"]],
        "exit_code": 1,
        "seed": 7,
        "arm": "examples",
        "duration_seconds": 1.5,
        "tests_selected": 3,
        "tests_executed": 2,
        "failing_test_ids": ["t.py::a"],
        "warnings": [{"test_id": "t.py::b", "reason": "explicit seed"}],
    }
    a = _answer_from_dict(legacy)
    assert a.gate == "examples" and a.arm == "examples" and a.seed == 7
    assert a.tests_selected == 3 and a.tests_executed == 2
    assert a.failing_test_ids == ["t.py::a"]
    assert a.warnings == [SeedWarning("t.py::b", "explicit seed")]
    assert a.durations == [1.5] and a.reason == ""
    assert _roundtrip(a) == a


def test_new_answer_roundtrip():
    a = GateAnswer(
        verdict="ESCAPED", gate="hook-replay", commands=[["x", "y"]], exit_code=0,
        duration_seconds=0.5, durations=[0.5], stdout_excerpt="out", stderr_excerpt="err",
        reason="r", detail={"layer": "workspace_hook", "n": None},
    )
    assert _roundtrip(a) == a


@pytest.mark.parametrize(
    "commands",
    [[["python .kiro/hooks/guard.py"]], [["python", ".kiro/hooks/guard.py"]]],
)
def test_windows_command_forms_roundtrip(commands):
    a = GateAnswer(verdict="CAUGHT", gate="hook-replay", commands=commands, exit_code=2)
    assert _roundtrip(a).commands == commands


def test_dict_without_gate_or_arm_raises():
    with pytest.raises(ValueError):
        _answer_from_dict(
            {"verdict": "CAUGHT", "commands": [], "exit_code": None, "duration_seconds": 0.0}
        )
