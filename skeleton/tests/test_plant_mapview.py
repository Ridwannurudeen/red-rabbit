"""Planter: the ``not_tested`` field of the Drill_Record (record half)."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings

from _slice_strategies import st_drill_record
from redrabbit.records import DrillRecord, drill_record_from_dict, drill_record_to_dict


def _minimal(**kw) -> DrillRecord:
    return DrillRecord(
        base_commit="a" * 40, spec_file="", spec_hash="", rabbits=[], answers={},
        baseline_answers={}, worktree_paths=[], planted_count=0, started_at="", ended_at="",
        commands=[], python_version="", pytest_version="", hypothesis_version="",
        git_version="", reviewer_answers_present=False, **kw,
    )


def test_record_without_not_tested_omits_the_key():
    d = drill_record_to_dict(_minimal())
    assert "not_tested" not in d
    assert json.dumps(d, sort_keys=True) == json.dumps(
        drill_record_to_dict(_minimal(not_tested={})), sort_keys=True
    )


def test_dict_without_the_key_loads_empty():
    d = drill_record_to_dict(_minimal())
    assert drill_record_from_dict(d).not_tested == {}


def test_non_empty_not_tested_is_written_and_loaded():
    rec = _minimal(not_tested={"1.1": "no witness"})
    d = drill_record_to_dict(rec)
    assert d["not_tested"] == {"1.1": "no witness"}
    assert drill_record_from_dict(d) == rec


@pytest.mark.parametrize("bad", [[], "x", None, {"a": 1}, {"a": None}, {"a": ["b"]}])
def test_bad_not_tested_raises(bad):
    d = drill_record_to_dict(_minimal())
    d["not_tested"] = bad
    with pytest.raises(ValueError, match="not_tested"):
        drill_record_from_dict(d)


# Feature: planter, Property 14: The Drill_Record round-trips with not_tested
@settings(max_examples=100, deadline=None)
@given(st_drill_record())
def test_round_trip_with_not_tested(record):
    """**Validates: Requirements 15.4, 15.5, 16.7, 16.8**"""
    d = json.loads(json.dumps(drill_record_to_dict(record)))
    assert drill_record_from_dict(d) == record
    if not record.not_tested:
        assert "not_tested" not in d
    d.pop("not_tested", None)
    assert drill_record_from_dict(d).not_tested == {}


# ------------------------------------------------------------- map half

import dataclasses  # noqa: E402

from hypothesis import strategies as st  # noqa: E402

from redrabbit.maphtml import esc, render_html  # noqa: E402
from redrabbit.mapview import CellView, build_map_view  # noqa: E402
from redrabbit.maptext import WIDTH, render_text  # noqa: E402
from redrabbit.records import GateAnswer, Promise  # noqa: E402


def _map_record(not_tested: dict[str, str], with_rabbit: bool = False) -> DrillRecord:
    from redrabbit.records import CodeRabbit

    rabbits = []
    answers = {}
    if with_rabbit:
        rabbits = [CodeRabbit("r1", "1", "patch", "pid", "claim", "sit", "planted")]
        answers[("r1", "examples", 0)] = GateAnswer("CAUGHT", "why", "", "", {})
    else:
        answers = {}
    rec = _minimal(not_tested=not_tested)
    rec = dataclasses.replace(
        rec,
        criteria=[Promise("1", "first promise", 1), Promise("2", "second promise", 2)],
        rabbits=rabbits,
        answers=answers,
    )
    return rec


def test_not_tested_row_has_cells_note_and_reason_line():
    rec = _map_record({"2": "no witness: no file"}, with_rabbit=True)
    view = build_map_view(rec)
    row1, row2 = view.rows
    assert row1.not_tested == ""
    assert row2.not_tested == "no witness: no file"
    assert row2.cells == tuple(
        CellView("NOT TESTED", 0, 0, 0, (), note="no witness: no file") for _ in view.columns
    )
    text = render_text(rec)
    assert any(ln.strip() == "not tested: no witness: no file" for ln in text.splitlines())
    page = render_html(rec)
    assert "<details><summary>NOT TESTED</summary><p>reason: no witness: no file</p></details>" in page


def test_promise_with_rabbit_ignores_its_not_tested_entry():
    with_entry = _map_record({"1": "no witness: x"}, with_rabbit=True)
    without = _map_record({}, with_rabbit=True)
    assert render_text(with_entry) == render_text(without)
    assert render_html(with_entry) == render_html(without)


def test_reason_line_is_cleaned_and_cut_to_100():
    rec = _map_record({"2": "bad\x00\x07 " + "x" * 400}, with_rabbit=True)
    lines = render_text(rec).splitlines()
    nt = [ln for ln in lines if ln.strip().startswith("not tested: ")]
    assert len(nt) == 1 and len(nt[0]) <= 100 and nt[0].endswith("...")
    assert all(c.isprintable() for c in nt[0])


def test_stacked_layout_also_gets_the_reason_line():
    rec = _map_record({"2": "r"}, with_rabbit=True)
    rec = dataclasses.replace(
        rec,
        answers={**rec.answers,
                 **{("r1", g, 0): GateAnswer("CAUGHT", "w", "", "", {}) for g in "abcdefg"}},
    )
    lines = render_text(rec).splitlines()
    assert any(ln.strip() == "not tested: r" for ln in lines)


_REASONS = st.text(max_size=300)


@st.composite
def _map_case(draw):
    base = draw(st_drill_record())
    base = dataclasses.replace(base, not_tested={})
    keys = [c.id for c in base.criteria] + ["unknown", "NOT-IN-SPEC"]
    mapping = draw(st.dictionaries(st.sampled_from(keys), _REASONS, max_size=5))
    return base, mapping


# Feature: planter, Property 15: NOT TESTED is additive in the promise map
@settings(max_examples=100, deadline=None)
@given(_map_case())
def test_not_tested_is_additive_in_the_promise_map(case):
    """**Validates: Requirements 15.1, 15.2, 15.3, 15.4, 15.6**"""
    base, mapping = case
    rec = dataclasses.replace(base, not_tested=mapping)
    has_rabbit = {r.promise_id for r in base.rabbits}
    applicable = {
        c.id: mapping[c.id] for c in base.criteria
        if c.id in mapping and c.id not in has_rabbit and mapping[c.id] != ""
    }
    base_view = build_map_view(base)
    view = build_map_view(rec)
    rows_by_id = {r.criterion_id: r for r in view.rows}
    base_rows = {r.criterion_id: r for r in base_view.rows}
    expected_lines = 0
    for c in base.criteria:
        row, old = rows_by_id[c.id], base_rows[c.id]
        if c.id in applicable:
            assert row.not_tested == applicable[c.id]
            assert row.cells == tuple(
                CellView("NOT TESTED", 0, 0, 0, (), note=applicable[c.id]) for _ in view.columns
            )
            expected_lines += 1
        else:
            assert row == old
    text = render_text(rec)
    base_text = render_text(base)
    assert all(len(ln) <= WIDTH for ln in text.splitlines())

    def count(t: str) -> int:
        return sum(1 for ln in t.splitlines() if ln.strip().startswith("not tested:"))

    assert count(text) - count(base_text) == expected_lines
    if applicable and view.columns:
        page = render_html(rec)
        for reason in applicable.values():
            assert esc(reason) in page
    if not applicable:
        assert text == base_text
        assert render_html(rec) == render_html(base)
