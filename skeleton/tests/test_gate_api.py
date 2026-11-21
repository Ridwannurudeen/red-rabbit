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


# ---------------------------------------------------------------- gateapi

import ast  # noqa: E402
import dataclasses  # noqa: E402
from pathlib import Path  # noqa: E402

from redrabbit import gateapi  # noqa: E402
from redrabbit.gateapi import (  # noqa: E402
    Gate,
    GateContext,
    safe_run,
    safe_run_group,
    validate_gate_names,
)
from redrabbit.records import CodeRabbit, GuardRabbit  # noqa: E402


def _code(rid: str = "r1") -> CodeRabbit:
    return CodeRabbit(rid, "p1", "diff", "ab12", "claim", "sit", "planted")


def _guard() -> GuardRabbit:
    return GuardRabbit(
        rabbit_id="g1", promise_id="p1", claim="c", target_layer="git_hook",
        target_id="pre-commit", payload={"args": [], "stdin": ""},
        probe_kind="empty_input",
    )


class ToyGate:
    def __init__(self, name="toy", behaviour=None):
        self.name = name
        self.behaviour = behaviour

    def accepts(self, rabbit):
        return isinstance(rabbit, CodeRabbit)

    def run(self, context, rabbit):
        if self.behaviour is None:
            return GateAnswer(verdict="CAUGHT", gate=self.name)
        return self.behaviour(self, context, rabbit)


def test_toy_gate_is_a_gate_and_accepts_per_kind():
    g = ToyGate()
    assert isinstance(g, Gate)
    assert g.accepts(_code()) is True
    assert g.accepts(_guard()) is False


def test_safe_run_ok_and_skip():
    ctx = GateContext()
    assert safe_run(ToyGate(), ctx, _code()).verdict == "CAUGHT"
    assert safe_run(ToyGate(), ctx, _guard()) is None


def test_safe_run_crash_names_exception():
    def boom(self, c, r):
        raise RuntimeError("kaput")

    a = safe_run(ToyGate(behaviour=boom), GateContext(), _code())
    assert a.verdict == "DID_NOT_RUN" and a.gate == "toy"
    assert "RuntimeError" in a.reason and "kaput" in a.reason


def test_safe_run_and_group_pass_containment_error_on():
    from redrabbit.containment import ContainmentError

    def boom(self, c, r):
        raise ContainmentError("containment is missing or invalid")

    with pytest.raises(ContainmentError):
        safe_run(ToyGate(behaviour=boom), GateContext(), _code())

    def group_boom(rs):
        raise ContainmentError("containment is missing or invalid")

    with pytest.raises(ContainmentError):
        safe_run_group(GroupGate(group_boom), GateContext(), [_code("r1")])


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_safe_run_does_not_catch_interrupts(exc):
    def boom(self, c, r):
        raise exc()

    with pytest.raises(exc):
        safe_run(ToyGate(behaviour=boom), GateContext(), _code())


@pytest.mark.parametrize(
    "bad",
    [
        "nope",
        GateAnswer(verdict="MAYBE", gate="toy"),
        GateAnswer(verdict="CAUGHT", gate="other"),
    ],
)
def test_safe_run_bad_return_becomes_did_not_run(bad):
    a = safe_run(ToyGate(behaviour=lambda s, c, r: bad), GateContext(), _code())
    assert a.verdict == "DID_NOT_RUN" and a.gate == "toy" and a.reason


def test_safe_run_empty_reason_filled():
    bad = GateAnswer(verdict="DID_NOT_RUN", gate="toy", reason="")
    a = safe_run(ToyGate(behaviour=lambda s, c, r: bad), GateContext(), _code())
    assert a.verdict == "DID_NOT_RUN" and a.reason


class GroupGate(ToyGate):
    scope = "promise"

    def __init__(self, fn):
        super().__init__("grp")
        self.fn = fn
        self.calls = 0

    def run_group(self, context, rabbits):
        self.calls += 1
        return self.fn(rabbits)


def test_safe_run_group_crash_gives_one_per_rabbit():
    def boom(rs):
        raise ValueError("bad group")

    g = GroupGate(boom)
    rs = [_code("r1"), _code("r2")]
    out = safe_run_group(g, GateContext(), rs)
    assert g.calls == 1
    assert set(out) == {"r1", "r2"}
    assert all(
        a.verdict == "DID_NOT_RUN" and "ValueError" in a.reason and "bad group" in a.reason
        for a in out.values()
    )


def test_safe_run_group_missing_invalid_and_outsider():
    def fn(rs):
        return {
            "r1": GateAnswer(verdict="CAUGHT", gate="grp"),
            "r2": GateAnswer(verdict="CAUGHT", gate="wrong"),
            "zzz": GateAnswer(verdict="CAUGHT", gate="grp"),
        }

    rs = [_code("r1"), _code("r2"), _code("r3")]
    out = safe_run_group(GroupGate(fn), GateContext(), rs)
    assert set(out) == {"r1", "r2", "r3"}
    assert out["r1"].verdict == "CAUGHT"
    assert out["r2"].verdict == "DID_NOT_RUN"
    assert out["r3"].verdict == "DID_NOT_RUN" and "r3" in out["r3"].reason


@pytest.mark.parametrize("name", ["examples", "hook-replay", "a", "a" * 32])
def test_validate_gate_names_accepts(name):
    validate_gate_names([ToyGate(name)])


@pytest.mark.parametrize(
    "name",
    ["", "Examples", "1gate", "-x", "hook_replay", "has space", "a" * 33, 5, None],
)
def test_validate_gate_names_rejects(name):
    with pytest.raises(ValueError) as ei:
        validate_gate_names([ToyGate(name)])
    assert repr(name) in str(ei.value)


def test_validate_gate_names_duplicate_names_the_value():
    with pytest.raises(ValueError, match="dup"):
        validate_gate_names([ToyGate("dup"), ToyGate("other"), ToyGate("dup")])


def test_gate_context_has_no_witness_field():
    names = [f.name for f in dataclasses.fields(GateContext)]
    assert not any("witness" in n for n in names)
    for n in ("guard_root", "hook_python", "posix_shell", "trusted_tools", "reviewer_model"):
        assert n in names


_NEW_MODULES = [
    "gateapi", "guardscratch", "hookreplay", "permissionrule",
    "githookgate", "reviewer", "promisemap",
]


def test_ast_scan_of_new_modules():
    root = Path(gateapi.__file__).parent
    scanned = 0
    for mod in _NEW_MODULES:
        path = root / f"{mod}.py"
        if not path.exists():
            continue
        scanned += 1
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                assert not (
                    isinstance(node.value, ast.Constant) and node.value.value is True
                ), f"{mod}: shell=True"
            if isinstance(node, ast.Attribute) and node.attr == "copytree":
                raise AssertionError(f"{mod}: copytree used")
            if isinstance(node, ast.Call):
                f = node.func
                is_open = (isinstance(f, ast.Name) and f.id == "open") or (
                    isinstance(f, ast.Attribute) and f.attr == "open"
                )
                if is_open:
                    assert any(k.arg == "encoding" for k in node.keywords), (
                        f"{mod}: open() without encoding at line {node.lineno}"
                    )
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] != "apps", f"{mod}: imports apps"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] != "apps", f"{mod}: imports apps"
    assert scanned >= 1
