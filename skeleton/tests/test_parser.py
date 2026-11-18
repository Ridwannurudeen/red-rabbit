"""Example tests for the promise parser."""

from __future__ import annotations

import re
from pathlib import Path

from redrabbit.parser import parse_requirements

FIXTURES = Path(__file__).parent / "fixtures" / "requirements"
SPEC_REQUIREMENTS = (
    Path(__file__).resolve().parents[2] / ".kiro" / "specs" / "skeleton-core" / "requirements.md"
)
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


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
    assert _LINE_BREAK.split(text)[9].startswith("1.")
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
    source = _LINE_BREAK.split(_read("sample-a.md"))
    index = next(i for i, line in enumerate(source) if line.startswith("1. "))
    expected = "\n".join(source[index : index + 2])
    result = parse_requirements(_read("sample-a.md"))
    assert result.promises[0].text == expected
    assert result.promises[0].source_line == index + 1


def test_crlf_source_lines_and_text_keep_original_endings() -> None:
    text = "# T\r\n\r\n## Acceptance Criteria\r\n\r\n1. first\r\n   second\r\n\r\n   third\r\n2. next\r\n"
    result = parse_requirements(text)
    assert result.warnings == []
    assert [p.source_line for p in result.promises] == [5, 9]
    assert result.promises[0].text == "1. first\r\n   second\r\n\r\n   third"
    assert result.promises[1].text == "2. next"


def test_lone_cr_counts_as_a_line_break() -> None:
    result = parse_requirements("## Acceptance Criteria\r1. a\r  more\r2. b")
    assert [(p.id, p.source_line) for p in result.promises] == [("1", 2), ("2", 4)]
    assert result.promises[0].text == "1. a\r  more"


def test_other_unicode_line_separators_do_not_shift_source_lines() -> None:
    # str.splitlines would also break on \x0b, \x0c and \u2028; the parser must not.
    text = "## Acceptance Criteria\n1. one\x0b\x0c\u2028 still one\n2. two\n"
    result = parse_requirements(text)
    assert [(p.id, p.source_line) for p in result.promises] == [("1", 2), ("2", 3)]
    assert result.promises[0].text == "1. one\x0b\x0c\u2028 still one"


def test_subheadings_and_rules_end_a_criterion_without_warning() -> None:
    text = (
        "## Acceptance Criteria\n\n### Group\n\n1. one\n   more\n\n---\n\n"
        "#### Deeper\n2. two\n-----\n"
    )
    result = parse_requirements(text)
    assert result.warnings == []
    assert [(p.id, p.text) for p in result.promises] == [("1", "1. one\n   more"), ("2", "2. two")]


def test_hash_without_space_and_diff_header_are_still_unparseable() -> None:
    result = parse_requirements("## Acceptance Criteria\n1. one\n###nospace\n--- a/file\n")
    assert len(result.warnings) == 2


def test_spec_requirements_file_parses_with_zero_warnings() -> None:
    with open(SPEC_REQUIREMENTS, encoding="utf-8", newline="") as handle:
        result = parse_requirements(handle.read())
    assert result.warnings == []
    assert [p.id for p in result.promises] == [f"AC-{n}" for n in range(1, 30)]