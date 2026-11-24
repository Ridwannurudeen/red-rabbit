"""Census_Table, view round trip and golden file (requirements 11.5, 11.6, 11.8 to 11.10, 15.7).

The golden file is compared as raw bytes, so no ``.gitattributes`` or autocrlf setting can
hide a change. To regenerate it after a deliberate change of the table, run
``python test_census_table.py`` from this folder and review the diff.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402
from hypothesis import given, settings  # noqa: E402

from guarddrill.census.publish import (  # noqa: E402
    HELD_TEXT,
    PUBLISHED_JSON,
    REPLAY_TEXT,
    TABLE_TXT,
    allowed_strings,
    build_view,
    decode_view,
    encode_view,
    render_table,
    write_published,
)

from _census_support import (  # noqa: E402
    census_record,
    census_records_st,
    did_not_run_terminal,
    drilled_terminal,
    make_counts,
)

GOLDEN = Path(__file__).resolve().parent / "golden" / "census-table.golden.txt"


def fixed_view() -> dict:
    """The one fixed Published_View of the golden test (built from synthetic values only)."""
    labels = [
        drilled_terminal(1, make_counts(let_through=1, held=2, family="push",
                                        named=("parse_failopen",),
                                        layers=("workspace_hook", "git_hook"))),
        drilled_terminal(2, make_counts(let_through=0, held=3, family="secret")),
        did_not_run_terminal(3, ("clone failed",)),
        did_not_run_terminal(4, ("no guard found", "tree rejected")),
    ]
    rec = census_record(labels, listed=6, partial=True, unselected=["C05", "C06"])
    rec.git_version = "2.43.0"  # the helper's "git version 2.43.0" is outside the allowlist
    return decode_view(encode_view(build_view(rec)))


def _golden_bytes() -> bytes:
    return GOLDEN.read_bytes()


def test_golden_is_lf_utf8_without_bom():
    raw = _golden_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    assert b"\t" not in raw
    assert raw.endswith(b"\n") and not raw.endswith(b"\n\n")
    raw.decode("utf-8")


def test_table_matches_golden_byte_for_byte():
    rendered = render_table(fixed_view()).encode("utf-8")
    assert rendered == _golden_bytes()


def test_table_is_deterministic_and_clean():
    view = fixed_view()
    first = render_table(view)
    assert first == render_table(view)
    assert first == render_table(decode_view(encode_view(view)))
    assert not first.startswith("\ufeff")
    assert "\r" not in first and "\t" not in first
    for line in first.split("\n"):
        assert len(line) <= 100
        assert all(ch == " " or ch.isprintable() for ch in line)


def test_fixed_text_is_present():
    table = " ".join(render_table(fixed_view()).split())
    assert " ".join(HELD_TEXT.split()) in table
    assert " ".join(REPLAY_TEXT.split()) in table
    assert "HELD means a guard answered with exit code 2 on record under the CLI_Reading" in table
    assert "LET THROUGH means it answered with another exit code" in table
    assert "offline replay of catalogue cases" in table
    assert "does not say that an" in table
    assert "agent would have acted on a case in real use" in table
    assert REPLAY_TEXT.startswith("Every result is an offline replay")


def test_counts_under_only():
    view = fixed_view()
    agg = view["aggregate"]
    assert (agg["listed"], agg["selected"], agg["unselected_count"]) == (6, 4, 2)
    table = render_table(view)
    assert "Selected Labels: 4." in table
    assert "Listed: 6. Selected: 4. Unselected: 2." in table
    assert view["unselected"] == ["C05", "C06"]


def test_counts_without_only_have_no_listed_line():
    rec = census_record([drilled_terminal(1), did_not_run_terminal(2)])
    rec.git_version = "2.43.0"
    table = render_table(build_view(rec))
    assert "Listed:" not in table
    assert "Selected Labels: 2." in table


def test_view_round_trip_and_strings():
    view = fixed_view()
    assert decode_view(encode_view(view)) == view
    assert allowed_strings(view) == []
    text = encode_view(view).encode("utf-8")
    assert not text.startswith(b"\xef\xbb\xbf") and b"\r" not in text


def test_published_folder_holds_exactly_two_files(tmp_path):
    view = fixed_view()
    folder = tmp_path / "pub"
    write_published(folder, view)
    assert sorted(p.name for p in folder.iterdir()) == [PUBLISHED_JSON, TABLE_TXT]
    assert (folder / TABLE_TXT).read_bytes() == _golden_bytes()
    assert (folder / PUBLISHED_JSON).read_bytes() == encode_view(view).encode("utf-8")


# Feature: census, Property 14: The Census_Record and the Published_View round trip
@settings(max_examples=25, deadline=None)
@given(census_records_st())
def test_view_round_trip_and_table_determinism_property(rec):
    """**Validates: Requirements 11.5, 11.6**"""
    rec.git_version = "2.43.0"
    view = build_view(rec)
    again = decode_view(encode_view(view))
    assert again == view
    table = render_table(view)
    assert table == render_table(again)
    assert "\t" not in table and "\r" not in table and not table.startswith("\ufeff")
    assert all(len(line) <= 100 for line in table.split("\n"))
    assert table.endswith("\n") and not table.endswith("\n\n")


if __name__ == "__main__":  # regenerate the golden file deliberately
    GOLDEN.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN.write_bytes(render_table(fixed_view()).encode("utf-8"))
    print("wrote", GOLDEN)
