"""Example tests for the promise parser."""

from __future__ import annotations

from pathlib import Path

from redrabbit.parser import parse_requirements

FIXTURES = Path(__file__).parent / "fixtures" / "requirements"


def _read(name: str) -> str:
    with open(FIXTURES / name, encoding="utf-8", newline="") as handle:
        return handle.read()


def test_sample_a_six_promises() -> None:
    result = parse_requirements(_read("sample-a.md"))
    assert [p.id for p in result.promises] == ["1", "2", "3", "4", "5", "6"]
    assert result.warnings == []
    assert "cap" in result.promises[2].text


def test_sample_b_five_promises() -> None:
    result = parse_requirements(_read("sample-b.md"))
    assert [p.id for p in result.promises] == ["AC-1", "AC-2", "AC-3", "AC-4", "AC-5"]
    assert result.warnings == []
    assert "Exhausted" in result.promises[2].text


def test_multiline_criterion_verbatim() -> None:
    text = "## Acceptance Criteria\n\n1. first\n   second\n\tthird\n2. next\n"
    result = parse_requirements(text)
    assert result.promises[0].text == "1. first\n   second\n\tthird"
    assert result.promises[1].text == "2. next"


def test_source_line_is_one_based() -> None:
    text = "\n" * 7 + "## Acceptance Criteria\n\n1. here\n"
    assert text.splitlines()[9].startswith("1.")
    result = parse_requirements(text)
    assert result.promises[0].source_line == 10


def test_missing_section_one_warning() -> None:
    result = parse_requirements("# Title\n\nSome text\n")
    assert result.promises == []
    assert len(result.warnings) == 1
    assert "Acceptance Criteria" in result.warnings[0].message


def test_blank_only_section_no_warnings() -> None:
    result = parse_requirements("## Acceptance Criteria\n\n   \n\n")
    assert result.promises == []
    assert result.warnings == []


def test_unindented_line_warns_but_indented_does_not() -> None:
    bad = parse_requirements("## Acceptance Criteria\n1. one\nstray text\n")
    assert len(bad.warnings) == 1
    assert [p.id for p in bad.promises] == ["1"]
    good = parse_requirements("## Acceptance Criteria\n1. one\n  stray text\n")
    assert good.warnings == []
    assert good.promises[0].text == "1. one\n  stray text"


def test_warning_lists_offending_line_number() -> None:
    result = parse_requirements("## Acceptance Criteria\n\n- bullet\n1. ok\n")
    assert len(result.warnings) == 1
    assert 3 in result.warnings[0].lines
    assert [p.id for p in result.promises] == ["1"]


def test_connectives_do_not_split_promise() -> None:
    text = "## Acceptance Criteria\n1. WHEN a, SHALL b; AND WHEN c, SHALL d\n"
    result = parse_requirements(text)
    assert len(result.promises) == 1
    assert "; AND WHEN" in result.promises[0].text


def test_sample_a_criterion_one_verbatim() -> None:
    source = _read("sample-a.md").splitlines()
    index = next(i for i, line in enumerate(source) if line.startswith("1. "))
    expected = "\n".join(source[index : index + 2])
    result = parse_requirements(_read("sample-a.md"))
    assert result.promises[0].text == expected
    assert result.promises[0].source_line == index + 1
