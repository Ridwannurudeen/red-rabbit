"""Property test: every criterion appears exactly once in both maps."""

from __future__ import annotations

import html
import re

from hypothesis import given, settings

from redrabbit.maphtml import render_html
from redrabbit.mapview import NOT_IN_SPEC, build_map_view
from redrabbit.maptext import render_text
from redrabbit.records import DrillRecord

from _slice_strategies import st_drill_record

_RULE = re.compile(r"^(-+)  -+")
_ROW_TH = re.compile(r'<th scope="row">(.*?)</th>', re.DOTALL)


def _text_ids(text: str) -> list[str]:
    """Read the id column of the table: every non-blank id cell below the rule line."""
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        m = _RULE.match(line)
        if m:
            width = len(m.group(1))
            start = i + 1
            break
    assert start is not None, "no table rule line in the text map"
    ids: list[str] = []
    for line in lines[start:]:
        if line == "":
            break
        cell = line[:width].strip()
        if cell:
            ids.append(cell)
    return ids


def _html_ids(doc: str) -> list[str]:
    return [html.unescape(m) for m in _ROW_TH.findall(doc)]


# Feature: slice, Property 2: Every criterion appears exactly once in both maps
# **Validates: Requirements 11.2, 11.5, 12.7, 13.12**
@settings(max_examples=100, deadline=None)
@given(record=st_drill_record())
def test_every_criterion_appears_exactly_once(record: DrillRecord) -> None:
    ids = [c.id for c in record.criteria]
    assert len(set(ids)) == len(ids) and all(len(i) <= 20 for i in ids)
    known = set(ids)
    extra = any(r.promise_id not in known for r in record.rabbits)
    expected = ids + ([NOT_IN_SPEC] if extra else [])

    view_ids = [row.criterion_id for row in build_map_view(record).rows]
    assert view_ids == expected

    text_ids = _text_ids(render_text(record))
    html_ids = _html_ids(render_html(record))
    for rid in expected:
        assert text_ids.count(rid) == 1, (rid, text_ids)
        assert html_ids.count(rid) == 1, (rid, html_ids)
    assert text_ids == expected
    assert html_ids == expected


def _expected_label(caught: int, escaped: int, did_not_run: int) -> str:
    total = caught + escaped + did_not_run
    if total == 0:
        return "no rabbit"
    if total == 1:
        return "caught" if caught else "escaped" if escaped else "did not run"
    parts = []
    if caught:
        parts.append(f"caught {caught}")
    if escaped:
        parts.append(f"escaped {escaped}")
    if did_not_run:
        parts.append(f"did not run {did_not_run}")
    return ", ".join(parts)


# Feature: slice, Property 7: Cell counts agree with the gate ratings
# **Validates: Requirements 11.4, 11.6, 11.7, 11.8, 12.3, 12.4, 12.5**
@settings(max_examples=100, deadline=None)
@given(record=st_drill_record())
def test_cell_counts_agree_with_gate_ratings(record: DrillRecord) -> None:
    from redrabbit.promisemap import gate_ratings

    view = build_map_view(record)
    ratings = gate_ratings(record)
    assert set(view.columns) == set(ratings)
    assert [g.gate for g in view.gate_lines] == list(view.columns)

    for ci, gate in enumerate(view.columns):
        tally = ratings[gate].tally
        cells = [row.cells[ci] for row in view.rows]
        assert sum(c.caught for c in cells) == tally.caught
        assert sum(c.escaped for c in cells) == tally.escaped
        answered = {rid for (rid, g, _s) in record.answers if g == gate}
        missing = sum(1 for r in record.rabbits if r.rabbit_id not in answered)
        assert sum(c.did_not_run for c in cells) == tally.did_not_run + missing

        for cell in cells:
            assert cell.label == _expected_label(cell.caught, cell.escaped, cell.did_not_run)
            if not cell.rabbits:
                assert cell.label == "no rabbit"
            for rv in cell.rabbits:
                if rv.rabbit_id not in answered:
                    assert len(rv.answers) == 1
                    assert rv.answers[0].verdict == "DID_NOT_RUN"
                    assert rv.answers[0].reason == "no answer recorded"

    for line in view.gate_lines:
        gr = ratings[line.gate]
        assert line.rating == (gr.rating if gr.rating is not None else "NOT RATED")
        assert (line.caught, line.escaped, line.did_not_run) == (
            gr.tally.caught,
            gr.tally.escaped,
            gr.tally.did_not_run,
        )


# Feature: slice, Property 8: Columns follow a fixed order
# **Validates: Requirements 11.3**
@settings(max_examples=100, deadline=None)
@given(record=st_drill_record())
def test_columns_follow_a_fixed_order(record: DrillRecord) -> None:
    present = {gate for (_rid, gate, _seed) in record.answers}
    fixed = [g for g in ("examples", "full", "reviewer") if g in present]
    rest = sorted(present - set(fixed))
    assert list(build_map_view(record).columns) == fixed + rest
