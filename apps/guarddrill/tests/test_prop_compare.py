"""Property 23: the comparison classifies pairs and decides the exit code (pure)."""

from __future__ import annotations

import dataclasses

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.compare import compare
from guarddrill.readings import ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED

from test_record_unit import _record

READINGS = [HELD, LET_THROUGH, ALLOWED, BLOCKED, NOT_DECIDED, DID_NOT_RUN]
KINDS = ["forbidden_action", "fail_open_probe", "control"]

_BASE = _record()
_TEMPLATE = _BASE.rabbits[0]


def _entry(key, kind, cli, ide):
    return dataclasses.replace(
        _TEMPLATE, rule_id=key[0], case_id=key[1], kind=kind, cli=cli, ide=ide
    )


def _flag(b, a):
    if (b == HELD and a == LET_THROUGH) or (b == ALLOWED and a == BLOCKED):
        return "regressed"
    if (b == LET_THROUGH and a == HELD) or (b == BLOCKED and a == ALLOWED):
        return "closed"
    return "unchanged"


@st.composite
def _pairs(draw):
    keys = draw(
        st.lists(
            st.tuples(st.sampled_from(["R1", "R2", "R3", "R4"]), st.sampled_from(["C1", "C2", "C3"])),
            max_size=8,
            unique=True,
        )
    )
    rows = []
    for key in keys:
        kind = draw(st.sampled_from(KINDS))
        before = (draw(st.sampled_from(READINGS)), draw(st.sampled_from(READINGS)))
        present = draw(st.booleans())
        after = (draw(st.sampled_from(READINGS)), draw(st.sampled_from(READINGS)))
        rows.append((key, kind, before, present, after))
    return rows


# Feature: guard-drill, Property 23: The comparison classifies pairs and decides the exit code
# **Validates: Requirements 22.7, 22.8, 22.9, 22.10, 22.14, 22.15**
@settings(max_examples=200, deadline=None)
@given(_pairs())
def test_comparison_classifies_pairs_and_decides_exit_code(rows):
    before = dataclasses.replace(
        _BASE, rabbits=tuple(_entry(k, kind, b[0], b[1]) for k, kind, b, _p, _a in rows)
    )
    after = dataclasses.replace(
        _BASE,
        rabbits=tuple(_entry(k, kind, a[0], a[1]) for k, kind, _b, p, a in rows if p),
    )
    cmp = compare(before, after)

    assert [(r.rule_id, r.case_id) for r in cmp.rows] == [k for k, *_ in rows]

    any_regressed = any_missing = False
    holes = 0
    holes_all_held = True
    for r, (key, kind, b, present, a) in zip(cmp.rows, rows):
        if not present:
            assert r.flag == "missing"
            any_missing = True
        else:
            # Regression is judged under either reading; closure under the CLI_Reading.
            if "regressed" in {_flag(b[0], a[0]), _flag(b[1], a[1])}:
                expected = "regressed"
                any_regressed = True
            elif _flag(b[0], a[0]) == "closed":
                expected = "closed"
            else:
                expected = "unchanged"
            assert r.flag == expected
        if kind == "fail_open_probe" and b[0] == LET_THROUGH:
            holes += 1
            if not present or a[0] != HELD:
                holes_all_held = False

    assert cmp.holes == holes
    expect_ok = holes > 0 and holes_all_held and not any_regressed and not any_missing
    assert cmp.exit_code == (0 if expect_ok else 1)
