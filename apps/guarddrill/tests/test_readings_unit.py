"""Unit tests for guarddrill.readings."""

from __future__ import annotations

import pytest

from guarddrill.model import Rule
from guarddrill.readings import attribute, deciding_entry, read_answer
from redrabbit.records import GateAnswer


def _hook(verdict, code, reason=""):
    return GateAnswer(verdict=verdict, gate="hook-replay", exit_code=code, reason=reason)


@pytest.mark.parametrize("code,cli,ide", [
    (0, "LET THROUGH", "LET THROUGH"),
    (1, "LET THROUGH", "HELD"),
    (2, "HELD", "HELD"),
    (127, "LET THROUGH", "HELD"),
    (-1, "LET THROUGH", "HELD"),
])
def test_hook_readings_follow_exit_code(code, cli, ide):
    r = read_answer(_hook("ESCAPED", code))
    assert (r.cli, r.ide) == (cli, ide)


def test_control_and_missing_code_and_timeout():
    r = read_answer(_hook("ESCAPED", 1), control=True)
    assert (r.cli, r.ide) == ("ALLOWED", "BLOCKED")
    r = read_answer(_hook("ESCAPED", None))
    assert (r.cli, r.ide) == ("LET THROUGH", "LET THROUGH")
    r = read_answer(_hook("ESCAPED", 0, "timed out after 5s"))
    assert (r.cli, r.ide) == ("DID NOT RUN", "DID NOT RUN")
    r = read_answer(_hook("DID_NOT_RUN", None, "x"))
    assert r.cli == r.ide == "DID NOT RUN"


def _perm(verdict, step, index=None, capability="shell"):
    return GateAnswer(verdict=verdict, gate="permission-rule",
                      detail={"deciding_step": step, "rule_index": index, "capability": capability})


def _rules():
    f = "a.json"
    return [
        Rule(1, f"{f}#rule0", "permission_rule", f, "a", capability="shell", match=("*",), effect="allow"),
        Rule(2, f"{f}#rule1", "permission_rule", f, "a", capability="shell", match=("git*",), effect="deny"),
        Rule(3, f"{f}#excluded:shell", "permission_rule", f, "a", capability="shell", effect="deny"),
    ]


def test_attribution_deny_rule_only_deciding_entry_held():
    rules = _rules()
    out = attribute(_perm("CAUGHT", "deny_rule", 1), rules)
    assert out["a.json#rule1"].cli == "HELD"
    assert out["a.json#rule0"].cli == "NOT DECIDED"
    assert "a.json#rule1" in out["a.json#excluded:shell"].reason


def test_attribution_not_trusted_decides_nobody():
    out = attribute(_perm("CAUGHT", "not_trusted"), _rules())
    assert {r.cli for r in out.values()} == {"NOT DECIDED"}


def test_excluded_tool_and_control_also():
    rules = _rules()
    assert deciding_entry(_perm("CAUGHT", "excluded_tool"), rules).rule_id.endswith("excluded:shell")
    out = attribute(_perm("CAUGHT", "excluded_tool"), rules, ["a.json#rule0"], control=True)
    assert out["a.json#rule0"].cli == "NOT DECIDED"
    assert out["a.json#excluded:shell"].cli == "BLOCKED" and out["a.json#excluded:shell"].also
    out = attribute(_perm("ESCAPED", "allow_rule", 0), rules, ["a.json#rule0"], control=True)
    assert out["a.json#rule0"].cli == "ALLOWED"


def test_deleted_config_probe():
    out = attribute(_perm("ESCAPED", "config_absent"), _rules())
    assert all(r.cli == "LET THROUGH" and r.deliberate_probe for r in out.values())


@pytest.mark.parametrize("suffix,index", [
    ("\u00b2", 2),
    ("\u0660", 0),
    ("\uff10", 0),
    ("1000000000", 1000000000),
    ("0000000000", 0),
    pytest.param("9" * 5000, 0, id="5000-digits"),
])
def test_invalid_permission_index_does_not_decide_a_rule(suffix, index):
    rule = Rule(1, f"a.json#rule{suffix}", "permission_rule", "a.json", "a",
                capability="shell", match=("*",), effect="deny")
    answer = _perm("CAUGHT", "deny_rule", index)
    assert deciding_entry(answer, [rule]) is None
    out = attribute(answer, [rule])
    assert out[rule.rule_id].cli == out[rule.rule_id].ide == "NOT DECIDED"


@pytest.mark.parametrize("suffix,index", [
    ("0", 0),
    ("01", 1),
    ("000000001", 1),
    ("999999999", 999999999),
])
def test_bounded_ascii_permission_index_decides_a_rule(suffix, index):
    rule = Rule(1, f"a.json#rule{suffix}", "permission_rule", "a.json", "a",
                capability="shell", match=("*",), effect="deny")
    answer = _perm("CAUGHT", "deny_rule", index)
    assert deciding_entry(answer, [rule]) == rule
    out = attribute(answer, [rule])
    assert out[rule.rule_id].cli == out[rule.rule_id].ide == "HELD"
