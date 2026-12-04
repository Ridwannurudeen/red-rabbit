"""The other words of a cell are sorted from the order the cell first recorded them (Requirement 10.14)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from guarddrill.readings import HELD
from guarddrill.report.guardview import build_guard_view
from test_report_guard import PERM_ID, fixture_record


def _record_with_words(words):
    """The fixture record with one push case per word under the permission Rule (row 2)."""
    base = fixture_record()
    entry = base.rabbits[1]
    entries = tuple(
        replace(entry, rabbit_id=f"order-{i}", rule_id=PERM_ID, rule_position=2,
                family="push", kind="forbidden_action", cli=word, ide=word)
        for i, word in enumerate(words)
    )
    return replace(base, rabbits=entries)


def _push_cell(view):
    row = next(row for row in view.rows if row.label == "R02")
    return row.cells[[family for family in view.columns].index("push")]


def test_other_words_follow_the_letter_table_in_sorted_order():
    view = build_guard_view(_record_with_words(("zeta", HELD, "alpha", "zeta")), "order")
    assert _push_cell(view).words == ((HELD, 1), ("alpha", 1), ("zeta", 2))


@pytest.mark.parametrize("words,first,second", [
    ((1, None), "NoneType", "int"),
    ((None, 1), "int", "NoneType"),
])
def test_words_of_mixed_types_fail_with_the_types_in_recorded_order(words, first, second):
    with pytest.raises(TypeError) as caught:
        build_guard_view(_record_with_words(words), "order")
    assert str(caught.value) == f"'<' not supported between instances of '{first}' and '{second}'"
