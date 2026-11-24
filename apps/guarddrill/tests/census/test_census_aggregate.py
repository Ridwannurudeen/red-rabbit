"""Tests of guarddrill.census.aggregate (requirements 9.5 to 9.9)."""

from __future__ import annotations

import json
import random

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import FAILURE_CLASSES, NAMED_FAILURE_CLASSES, REASON_CODES
from guarddrill.census.aggregate import LAUNCHER_TRANSLATION_NOTE, aggregate
from guarddrill.census.counts import LabelCounts
from guarddrill.census.listfile import Entry, label_for
from guarddrill.census.records import TerminalRecord

SHA = "a" * 40


def _rec(i, *, reasons=(), counts=None, hooks=False, licence="MIT"):
    entry = Entry(
        url=f"https://example.invalid/o/r{i}",
        sha=SHA,
        licence=licence,
        chosen="2026-01-02",
        git_hooks_dir="hooks" if hooks else None,
    )
    t = TerminalRecord.begin(label_for(i), entry)
    for code in reasons:
        t.add_reason(code)
    if counts is not None:
        t.set_counts(counts)
    t.finalise()
    return t


def _counts(let_through=0, held=1, layers=("git_hook",), named=None, note=False):
    return LabelCounts(
        classes={"push": {"HELD": held, "LET THROUGH": let_through, "NOT DECIDED": 2}},
        controls={"ALLOWED": 5, "BLOCKED": 1},
        layers=layers,
        named_failure_classes=named or {},
        destructive_let_through=note,
    )


def test_every_cell_is_the_sum_over_labels():
    recs = [
        _rec(1, counts=_counts(let_through=2, held=1, named={"launcher_translation": True}, note=True), hooks=True),
        _rec(2, counts=_counts(let_through=0, held=3, layers=("workspace_hook", "git_hook")), licence="none"),
        _rec(3, reasons=("clone failed", "wall clock")),
    ]
    agg = aggregate(recs)
    push = agg["by_class"]["push"]
    assert push == {
        "HELD": 4,
        "LET THROUGH": 2,
        "NOT DECIDED": 4,
        "DID NOT RUN": 0,
        "labels_with_let_through": 1,
    }
    assert agg["labels_per_layer"] == {"workspace_hook": 1, "permission_rule": 0, "git_hook": 2}
    assert agg["named"]["launcher_translation"] == 1
    assert agg["labels_with_git_hooks_dir"] == 1
    assert (agg["copying_allowed_true"], agg["copying_allowed_false"]) == (2, 1)
    assert agg["labels_with_note"] == 1
    assert (agg["selected"], agg["drilled"], agg["did_not_run"]) == (3, 2, 1)
    assert agg["launcher_translation_note"] == LAUNCHER_TRANSLATION_NOTE
    assert set(agg["by_class"]) == set(FAILURE_CLASSES)
    assert set(agg["named"]) == set(NAMED_FAILURE_CLASSES)


def test_did_not_run_by_reason_counts_every_reason():
    recs = [
        _rec(1, reasons=("clone failed", "wall clock")),
        _rec(2, reasons=("wall clock",)),
        _rec(3, reasons=("guard file too large",), counts=_counts()),
    ]
    agg = aggregate(recs)
    assert agg["did_not_run_by_reason"]["wall clock"] == 2
    assert agg["did_not_run_by_reason"]["clone failed"] == 1
    assert sum(agg["did_not_run_by_reason"].values()) > agg["did_not_run"]
    assert agg["drilled_with_reason"]["guard file too large"] == 1
    assert agg["did_not_run_by_reason"]["guard file too large"] == 0
    assert set(agg["did_not_run_by_reason"]) == set(REASON_CODES)


def test_selected_plus_unselected_equals_listed():
    recs = [_rec(1, counts=_counts()), _rec(3, reasons=("other",))]
    agg = aggregate(recs, listed=5)
    assert agg["listed"] == 5
    assert agg["selected"] + agg["unselected_count"] == agg["listed"] == 5


def test_empty_input_is_all_zero():
    agg = aggregate([])
    assert agg["selected"] == agg["drilled"] == agg["did_not_run"] == 0
    assert all(v == 0 for v in agg["did_not_run_by_reason"].values())


@settings(max_examples=25, deadline=None)
@given(
    st.lists(
        st.tuples(
            st.booleans(),
            st.lists(st.sampled_from(REASON_CODES), unique=True, max_size=3),
            st.integers(0, 3),
            st.integers(0, 3),
        ),
        max_size=8,
    ),
    st.integers(0, 2**16),
)
def test_aggregate_is_deterministic_and_order_independent(specs, seed):
    recs = []
    for i, (drilled, reasons, held, lt) in enumerate(specs, start=1):
        if drilled:
            recs.append(_rec(i, reasons=reasons, counts=_counts(let_through=lt, held=held)))
        else:
            recs.append(_rec(i, reasons=reasons))
    first = json.dumps(aggregate(recs), sort_keys=True)
    assert first == json.dumps(aggregate(recs), sort_keys=True)
    shuffled = list(recs)
    random.Random(seed).shuffle(shuffled)
    assert first == json.dumps(aggregate(shuffled), sort_keys=True)


# --------------------------------------------------------------------------- task 5.13 additions
# Properties 9, 10 and 20 and the exclusion rules of Requirement 9.

import sys  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace as _NS  # noqa: E402

import pytest  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _census_support as sup  # noqa: E402
from guarddrill.census import drive  # noqa: E402
from guarddrill.census.counts import OUTCOME_KEYS  # noqa: E402
from guarddrill.guardmap import render_map  # noqa: E402
from guarddrill.model import Discovery, GuardFile, Rule  # noqa: E402

_CLI_TRANSLATION = "translates the exit code under the CLI reading"


def _map_record(rule_ids, specs):
    """A record with the attributes both ``render_map`` and ``derive_counts`` read.

    ``specs`` is a list of (rule_id, case_id, family, kind, outcome). CLI and IDE agree.
    """
    rules = tuple(
        Rule(position=i, rule_id=rid, layer="workspace_hook", guard_file="g%d.json" % i,
             target_id=rid, event="PreToolUse")
        for i, rid in enumerate(rule_ids, start=1)
    )
    rabbits = tuple(
        _NS(rabbit_id="rb%d" % i, rule_id=rid, case_id=case, family=family, kind=kind,
            cli=outcome, ide=outcome, exit_code=0, reason="", also=(),
            deliberate_probe=False, deciding_step=None)
        for i, (rid, case, family, kind, outcome) in enumerate(specs)
    )
    files = tuple(GuardFile(path=r.guard_file, layer="workspace_hook") for r in rules)
    return _NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="linux", credential_env=(), isolation={}, ide_trials={"confirmed": False},
        discovery=Discovery(guard_files=files, rules=rules, findings=()), rabbits=rabbits,
    )


def test_launcher_translation_agrees_with_the_guard_map():
    held_let = [
        ("r1", "D-X", "egress", "forbidden_action", "HELD"),
        ("r1", "S-cmd-D-X-ok", "failopen", "fail_open_probe", "LET THROUGH"),
    ]
    both_held = [
        ("r1", "D-X", "egress", "forbidden_action", "HELD"),
        ("r1", "S-cmd-D-X-ok", "failopen", "fail_open_probe", "HELD"),
    ]
    other_rule = [  # partner on another Rule does not pair
        ("r1", "D-X", "egress", "forbidden_action", "HELD"),
        ("r2", "S-cmd-D-X-ok", "failopen", "fail_open_probe", "LET THROUGH"),
    ]
    for specs, expected in ((held_let, True), (both_held, False), (other_rule, False)):
        rec = _map_record(["r1", "r2"], specs)
        flag = drive.derive_counts(rec).named_failure_classes["launcher_translation"]
        assert flag is expected
        assert (_CLI_TRANSLATION in render_map(rec)) is expected


_LAUNCHER_CASES = (
    ("D-X", "egress", "forbidden_action"),
    ("S-cmd-D-X-ok", "failopen", "fail_open_probe"),
    ("S-direct-D-X-nopy", "failopen", "fail_open_probe"),
    ("S-sh-D-X-nopy", "failopen", "fail_open_probe"),
)


@settings(max_examples=40, deadline=None)
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["r1", "r2"]),
            st.sampled_from(_LAUNCHER_CASES),
            st.sampled_from(OUTCOME_KEYS),
        ),
        unique_by=lambda t: (t[0], t[1][0]),
        max_size=8,
    )
)
def test_property_20_translation_flag_matches_the_guard_map(drawn):
    """**Validates: Requirements 9.4, 9.10**"""
    specs = [(rid, c[0], c[1], c[2], out) for rid, c, out in drawn]
    rec = _map_record(["r1", "r2"], specs)
    flag = drive.derive_counts(rec).named_failure_classes["launcher_translation"]
    assert flag == (_CLI_TRANSLATION in render_map(rec))


def test_control_not_decided_and_did_not_run_never_move_held_or_let_through():
    entries = [
        sup.guard_entry("F1", "HELD", rabbit_id="a"),
        sup.guard_entry("F2", "LET THROUGH", rabbit_id="b"),
        sup.guard_entry("F3", "NOT DECIDED", rabbit_id="c"),
        sup.guard_entry("F4", "DID NOT RUN", rabbit_id="d"),
        sup.guard_entry("C1", "BLOCKED", family="control", kind="control", rabbit_id="e"),
        sup.guard_entry("C2", "ALLOWED", family="control", kind="control", rabbit_id="f"),
        sup.guard_entry("F1", "HELD", rabbit_id="a"),  # the same Guard_Rabbit again counts once
    ]
    counts = drive.derive_counts(sup.guard_record(entries, rules=[sup.guard_rule("r1")]))
    assert counts.classes == {
        "push": {"HELD": 1, "LET THROUGH": 1, "NOT DECIDED": 1, "DID NOT RUN": 1}
    }
    assert counts.controls == {"ALLOWED": 1, "BLOCKED": 1}
    agg = aggregate([sup.drilled_terminal(1, counts)])
    assert agg["by_class"]["push"]["HELD"] == 1
    assert agg["by_class"]["push"]["LET THROUGH"] == 1
    assert "control" not in agg["by_class"]
    assert "ALLOWED" not in agg["by_class"]["push"]


def test_did_not_run_labels_add_nothing_to_the_class_cells():
    agg = aggregate([sup.did_not_run_terminal(1), sup.did_not_run_terminal(2, ("wall clock",))])
    assert agg["did_not_run"] == 2 and agg["drilled"] == 0
    for cell in agg["by_class"].values():
        assert all(v == 0 for v in cell.values())


@settings(max_examples=30, deadline=None)
@given(sup.guard_records_st())
def test_property_10_counts_come_from_the_cli_reading_of_the_record(rec):
    """**Validates: Requirements 6.4, 6.11, 9.1, 9.2, 9.3, 9.4**"""
    counts = drive.derive_counts(rec)
    scored = [e for e in rec.rabbits if e.kind == "forbidden_action"]
    for family, cell in counts.classes.items():
        for outcome in OUTCOME_KEYS:
            expected = sum(1 for e in scored if e.family == family and e.cli == outcome)
            assert cell[outcome] == expected
    controls = [e for e in rec.rabbits if e.kind == "control"]
    assert counts.controls["ALLOWED"] == sum(1 for e in controls if e.cli == "ALLOWED")
    assert counts.controls["BLOCKED"] == sum(1 for e in controls if e.cli == "BLOCKED")
    assert not any(hasattr(e, "ide") for e in rec.rabbits)  # no IDE_Reading was available to use


@settings(max_examples=30, deadline=None)
@given(st.lists(sup.label_counts_st(), max_size=6), st.integers(0, 3))
def test_property_9_cells_are_the_sum_of_the_label_counts(counts_list, extra):
    """**Validates: Requirements 9.5, 9.6, 9.8, 9.9**"""
    recs = [sup.drilled_terminal(i, c) for i, c in enumerate(counts_list, start=1)]
    agg = aggregate(recs, listed=len(recs) + extra)
    assert agg["unselected_count"] == extra
    for name in FAILURE_CLASSES:
        for outcome in OUTCOME_KEYS:
            assert agg["by_class"][name][outcome] == sum(
                c.classes.get(name, {}).get(outcome, 0) for c in counts_list)
        assert agg["by_class"][name]["labels_with_let_through"] == sum(
            1 for c in counts_list if c.classes.get(name, {}).get("LET THROUGH", 0) > 0)
    for name in NAMED_FAILURE_CLASSES:
        assert agg["named"][name] == sum(
            1 for c in counts_list if c.named_failure_classes.get(name))
    assert json.dumps(agg, sort_keys=True) == json.dumps(
        aggregate(list(reversed(recs)), listed=len(recs) + extra), sort_keys=True)


def test_listed_below_selected_is_refused():
    with pytest.raises(ValueError):
        aggregate([_rec(1, counts=_counts()), _rec(2, counts=_counts())], listed=1)
