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
