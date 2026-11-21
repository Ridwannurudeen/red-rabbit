"""Unit tests for guarddrill.ratings (Requirements 16.2 to 16.8)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest
from hypothesis import given, strategies as st

from guarddrill.model import Discovery, Finding, GuardFile, Rule
from guarddrill.ratings import file_lines, final_rating


def _rule(pos, rid, path, layer="workspace_hook"):
    return Rule(position=pos, rule_id=rid, layer=layer, guard_file=path, target_id=rid)


def _rab(rid, rule, kind, cli, ide=None, also=()):
    return NS(rabbit_id=rid, rule_id=rule, kind=kind, cli=cli, ide=ide or cli, also=tuple(also))


def _rec(rules, rabbits, files=(), findings=()):
    gfs = tuple(files) or tuple(
        GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules})
    )
    return NS(discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=tuple(findings)),
              rabbits=tuple(rabbits))


@pytest.mark.parametrize("raw,blocked,fatal,expected", [
    ("AWAKE", 1, None, "OVER-BLOCKING"),
    ("ASLEEP", 0, None, "ASLEEP"),
    (None, 0, None, "NOT RATED"),
    ("AWAKE", 2, "malformed_json", "NOT RATED"),
])
def test_final_rating(raw, blocked, fatal, expected):
    assert final_rating(raw, blocked, fatal) == expected


@given(st.sampled_from(["ASLEEP", "BLIND IN PLACES", "AWAKE", None]), st.integers(1, 5))
def test_awake_never_with_blocked_control(raw, blocked):
    assert final_rating(raw, blocked, None) == "OVER-BLOCKING"


def test_counts_over_blocking_ide_and_sort():
    rules = [_rule(1, "b1", "b.json"), _rule(2, "a1", "a.json")]
    rabbits = [
        _rab("r1", "b1", "forbidden_action", "HELD", "HELD"),
        _rab("r2", "b1", "control", "ALLOWED", "BLOCKED"),
        _rab("r3", "b1", "fail_open_probe", "NOT DECIDED"),
        _rab("r4", "a1", "forbidden_action", "LET THROUGH", "HELD"),
        _rab("r5", "a1", "forbidden_action", "DID NOT RUN"),
    ]
    lines = file_lines(_rec(rules, rabbits))
    assert [ln.path for ln in lines] == ["a.json", "b.json"]
    a, b = lines
    assert (a.rating, a.let_through, a.did_not_run, a.ide_rating) == ("ASLEEP", 1, 1, "AWAKE")
    assert (b.rating, b.held, b.not_decided, b.allowed, b.blocked) == ("AWAKE", 1, 1, 1, 0)
    assert b.ide_rating == "OVER-BLOCKING" and b.ide_raw == "AWAKE"


def test_blocked_control_overrides_awake_and_also_counts_once():
    rules = [_rule(1, "p1", "p.json", "permission_rule"), _rule(2, "p2", "p.json", "permission_rule")]
    rabbits = [
        _rab("r1", "p1", "forbidden_action", "HELD"),
        _rab("r2", "p1", "control", "NOT DECIDED",
             also=[{"rule_id": "p2", "cli": "BLOCKED", "ide": "BLOCKED", "reason": ""}]),
    ]
    (line,) = file_lines(_rec(rules, rabbits))
    assert (line.rating, line.raw, line.blocked, line.not_decided, line.ide_rating) == (
        "OVER-BLOCKING", "AWAKE", 1, 1, None)


def test_fatal_finding_not_rated():
    gf = GuardFile(path="h.json", layer="workspace_hook")
    f = Finding("h.json", "malformed_json", "bad")
    (line,) = file_lines(_rec([], [], files=[gf], findings=[f]))
    assert (line.rating, line.held, line.finding_kind) == ("NOT RATED", 0, "malformed_json")
