"""Tests of the Kiro_Feature_Table in the root README (wiring spec, Requirements 13, 14.12)."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
README = REPO / "README.md"

HEADER = ["Kiro feature", "Its one job here", "The file that proves it"]
FEATURES = [
    "specs",
    "steering",
    "custom agents",
    "hooks",
    "mcp server",
    "powers",
    "property tests",
]


def _text() -> str:
    with open(README, encoding="utf-8") as handle:
        return handle.read()


def _section(text: str, heading: str) -> str:
    match = re.search(r"^## " + re.escape(heading) + r"[ \t]*$", text, re.M)
    assert match, f"README has no section '## {heading}'"
    rest = text[match.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table_rows() -> list[list[str]]:
    section = _section(_text(), "How each Kiro feature is used")
    lines = section.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if _cells(ln)[:1] == [HEADER[0]] and ln.lstrip().startswith("|")),
        None,
    )
    assert start is not None, "Kiro_Feature_Table header not found"
    assert _cells(lines[start]) == HEADER
    rows = []
    for ln in lines[start + 2:]:
        if not ln.lstrip().startswith("|"):
            break
        rows.append(_cells(ln))
    return rows


def test_table_has_three_columns_and_seven_features():
    rows = _table_rows()
    assert all(len(r) == 3 for r in rows)
    assert [r[0].lower() for r in rows] == FEATURES


def test_job_cells_are_distinct_and_non_empty():
    jobs = [r[1] for r in _table_rows()]
    assert all(jobs)
    assert len(set(jobs)) == len(jobs)


def test_every_backticked_path_exists():
    for row in _table_rows():
        paths = re.findall(r"`([^`]+)`", row[2])
        assert paths, f"row {row[0]} names no path"
        for p in paths:
            assert (REPO / p).exists(), f"{row[0]}: {p} does not exist"


def test_status_no_longer_says_slice_drill_is_not_packaged():
    status = _section(_text(), "Status").lower()
    assert "not packaged" not in status
    assert "not yet packaged" not in status
    assert "apps/line/power/" in status
    assert "apps/guarddrill/power/" in status
