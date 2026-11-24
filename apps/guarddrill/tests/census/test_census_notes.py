"""Tests for guarddrill.census.notes (Requirement 13)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from guarddrill.census import notes

FACT = {
    "guard_file": ".kiro/hooks/g.json",
    "rule_id": "R1",
    "case_id": "push-1",
    "family": "push",
    "exit_code": 0,
}


def test_note_holds_identifiers_but_no_clone_content():
    text = notes.note_text("C01", "https://example.invalid/o/r", "a" * 40, [FACT])
    assert text.startswith("DRAFT - NOT SENT - needs approval from Ridwan\n")
    assert text.endswith("\n") and not text.endswith("\n\n")
    for needle in ("C01", "https://example.invalid/o/r", "a" * 40, ".kiro/hooks/g.json", "R1", "push-1", "push"):
        assert needle in text
    low = text.lower()
    assert "deadline" in low and "no request" in low
    assert "anonymous" in low and "rerun" in low


def test_notes_live_only_in_the_private_folder(tmp_path: Path):
    private = tmp_path / "private"
    n = notes.write_notes(private, {"C01": "x\n", "C02": "y\n"})
    assert n == 2
    assert (private / "notes" / "C01.txt").read_bytes() == b"x\n"
    assert not (private / "published").exists()
    with pytest.raises(ValueError):
        notes.write_notes(tmp_path / "published", {"C01": "x"})
    with pytest.raises(ValueError):
        notes.write_notes(private, {"../C01": "x"})
    assert notes.write_notes(tmp_path / "none", {}) == 0
    assert not (tmp_path / "none").exists()


def test_notes_module_cannot_send():
    tree = ast.parse(Path(notes.__file__).read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            mods.add((node.module or "").split(".")[0])
    assert mods <= {"__future__", "pathlib"}
    assert not mods & {"socket", "smtplib", "urllib", "http", "subprocess"}
