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


# --- Kiro native layout and the single-section layout -------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_single_section_fixture_keeps_plain_ids() -> None:
    result = parse_requirements(_read("single-section.md"))
    assert result.warnings == []
    assert [(p.id, p.source_line) for p in result.promises] == [("1", 5), ("AC-2", 6)]
    assert result.promises[1].text == "2. **[AC-2]** Second promise\n   with a second line."


def test_kiro_native_fixture_ids_text_and_lines() -> None:
    text = _read("kiro-native.md")
    source = _LINE_BREAK.split(text)
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["1.1", "1.2", "AC-LOCK", "2.1", "2.2", "10.1"]
    assert result.warnings == []
    first = result.promises[0]
    assert first.text == (
        "1. WHEN the password is right, THE System SHALL open a session.\n"
        "   It SHALL last one hour."
    )
    for promise in result.promises:
        assert source[promise.source_line - 1] == promise.text.split("\n")[0]
    assert result.promises[3].text == "1. WHEN the user logs out, THE System SHALL end the session."


def test_native_block_ends_at_heading() -> None:
    text = "### Requirement 3: X\n\n#### Acceptance Criteria\n\n1. one\n\n#### Notes\n\n2. not a promise\n"
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["3.1"]
    assert result.warnings == []


def test_native_heading_levels_two_to_four() -> None:
    for marks in ("##", "###", "####"):
        result = parse_requirements(f"### Requirement 4: X\n\n{marks} Acceptance Criteria\n1. a\n")
        assert [p.id for p in result.promises] == ["4.1"], marks
    assert parse_requirements("##### Acceptance Criteria\n1. a\n").promises == []


def test_native_block_outside_requirement_warns_and_uses_bare_number() -> None:
    result = parse_requirements("#### Acceptance Criteria\n1. a\n")
    assert [p.id for p in result.promises] == ["1"]
    assert len(result.warnings) == 1


def test_native_duplicate_ids_warn() -> None:
    text = "### Requirement 1: A\n#### Acceptance Criteria\n1. a\n### Requirement 1: B\n#### Acceptance Criteria\n1. b\n"
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["1.1", "1.1-2"]
    assert any("Duplicate" in w.message for w in result.warnings)


def test_missing_section_warning_names_both_layouts() -> None:
    message = parse_requirements("# Title\n").warnings[0].message
    assert "## Acceptance Criteria" in message
    assert "#### Acceptance Criteria" in message


def test_single_section_without_requirement_headings_is_the_first_layout() -> None:
    text = "## Acceptance Criteria\n1. a\n\n### Group\n#### Acceptance Criteria\n1. b\n"
    result = parse_requirements(text)
    assert [(p.id, p.text) for p in result.promises] == [("1", "1. a"), ("1", "1. b")]


def test_h2_block_under_a_requirement_is_native() -> None:
    result = parse_requirements("### Requirement 4: X\n\n## Acceptance Criteria\n1. a\n")
    assert [p.id for p in result.promises] == ["4.1"]

def test_every_repository_spec_gives_unique_promises() -> None:
    paths = sorted((REPO_ROOT / ".kiro" / "specs").glob("*/requirements.md"))
    assert paths
    for path in paths:
        with open(path, encoding="utf-8", newline="") as handle:
            result = parse_requirements(handle.read())
        ids = [p.id for p in result.promises]
        assert ids, f"{path}: no promises"
        assert len(ids) == len(set(ids)), f"{path}: duplicate ids"


# --- Spec-derived tests: AC-1, AC-2, AC-3, AC-6 of skeleton-core/requirements.md ----------


def test_ac1_indented_numbered_line_continues_criterion_not_new_promise() -> None:
    """AC-1: one promise per numbered criterion; an indented '2.' line does not start another (AC-6: only indented lines continue a criterion)."""
    text = "## Acceptance Criteria\n\n1. WHEN a, SHALL b;\n   2. AND WHEN c, SHALL d\n3. next\n"
    result = parse_requirements(text)
    assert result.warnings == []
    assert [p.id for p in result.promises] == ["1", "3"]
    assert result.promises[0].text == "1. WHEN a, SHALL b;\n   2. AND WHEN c, SHALL d"


def test_ac1_tab_indented_numbered_line_stays_inside_its_criterion() -> None:
    """AC-1: a tab-indented numbered line is also part of the open criterion (AC-6: only indented lines continue a criterion)."""
    result = parse_requirements("## Acceptance Criteria\n1. one\n\t2. two\n\t3. three\n")
    assert [p.id for p in result.promises] == ["1"]
    assert result.promises[0].text == "1. one\n\t2. two\n\t3. three"


def test_ac1_promise_count_equals_numbered_criteria() -> None:
    """AC-1: the count of promises equals the count of unindented numbered criteria (AC-6: only indented lines continue a criterion)."""
    text = (
        "## Acceptance Criteria\n1. a; AND b\n   1. sub\n   2. sub\n2. c AND d\n  3. sub\n3. e\n"
    )
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["1", "2", "3"]


def test_ac2_bracket_label_used_verbatim_case_preserved() -> None:
    """AC-2: the bracket label is the promise id exactly as written (no case change)."""
    text = "## Acceptance Criteria\n1. [ac-1] lower\n2. [Req-Mixed_7] mixed\n3. **[AC-3]** bold\n"
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["ac-1", "Req-Mixed_7", "AC-3"]


def test_ac2_bare_number_when_no_label() -> None:
    """AC-2: without a bracket label the bare number is the id."""
    result = parse_requirements("## Acceptance Criteria\n3. plain\n12. also plain\n")
    assert [p.id for p in result.promises] == ["3", "12"]


def test_ac2_label_only_on_first_line_of_criterion_counts() -> None:
    """AC-2: a bracket label in a continuation line does not become the id (the label's place is set in design.md, line 151)."""
    result = parse_requirements("## Acceptance Criteria\n1. text\n   [AC-9] later\n")
    assert [p.id for p in result.promises] == ["1"]


def test_ac3_trailing_whitespace_on_last_line_is_kept() -> None:
    """AC-3: no trimming; trailing spaces and tabs of the last line are preserved."""
    result = parse_requirements("## Acceptance Criteria\n1. one  \n   last \t \n2. two \n")
    assert result.promises[0].text == "1. one  \n   last \t "
    assert result.promises[1].text == "2. two "


def test_ac3_trailing_whitespace_at_end_of_file_without_newline() -> None:
    """AC-3: verbatim text also holds for the final criterion of a file with no final newline."""
    result = parse_requirements("## Acceptance Criteria\n1. one   ")
    assert result.promises[0].text == "1. one   "


def test_ac3_mixed_line_endings_kept_between_lines() -> None:
    """AC-3: CRLF, CR and LF between the lines of one criterion are each kept as they were."""
    text = "## Acceptance Criteria\n1. a\r\n  b\r  c\n  d\n2. z\n"
    result = parse_requirements(text)
    assert result.promises[0].text == "1. a\r\n  b\r  c\n  d"


def test_ac3_interior_whitespace_and_blank_lines_not_normalised() -> None:
    """AC-3: inner blank lines and runs of spaces stay as written."""
    text = "## Acceptance Criteria\n1.  two   spaces\n\n   \n  tail\n"
    result = parse_requirements(text)
    assert result.promises[0].text == "1.  two   spaces\n\n   \n  tail"


def test_ac6_indented_line_before_any_criterion_warns_with_line_number() -> None:
    """AC-6: an indented line that belongs to no criterion is reported, not dropped."""
    result = parse_requirements("## Acceptance Criteria\n\n   orphan\n1. one\n")
    assert [p.id for p in result.promises] == ["1"]
    assert len(result.warnings) == 1
    assert result.warnings[0].lines == [3]


def test_ac6_indented_line_after_boundary_warns() -> None:
    """AC-6: after a sub-heading or rule ends a criterion, an indented line is orphaned."""
    for boundary in ("### Group", "---"):
        text = f"## Acceptance Criteria\n1. one\n{boundary}\n  orphan\n2. two\n"
        result = parse_requirements(text)
        assert [p.id for p in result.promises] == ["1", "2"], boundary
        assert [w.lines for w in result.warnings] == [[4]], boundary


def test_ac6_every_unclassifiable_line_gets_a_warning() -> None:
    """AC-6: no line of the section is silently discarded; each bad line is named."""
    text = "## Acceptance Criteria\n  a\nb\n1. ok\nc\n"
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["1"]
    assert sorted(n for w in result.warnings for n in w.lines) == [2, 3, 5]


def test_ac6_warning_describes_the_offending_line() -> None:
    """AC-6: the warning message names the offending text."""
    result = parse_requirements("## Acceptance Criteria\n  orphan-text\n")
    assert "orphan-text" in result.warnings[0].message
