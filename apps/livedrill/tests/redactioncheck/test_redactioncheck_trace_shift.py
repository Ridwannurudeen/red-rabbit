"""The decision spans of the Graveyard Shift scrubber (spec live-redaction-check, R-1, R-2, R-4).

``scrub_traced`` and ``one_line_traced`` run the decisions of ``scrub`` and ``one_line``. These tests pin the spans
of the cases that a diff cannot explain (provenance through NFKC, names across lines, withheld blocks, the
exhausted budget, coalesced marks, claim truncation, verifier refusal) and compare the string entry points with the
implementation as committed before the spans were added.
"""

from __future__ import annotations

import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rcsupport import committed
from graveyard_shift import scrub as scrub_module
from graveyard_shift.scrub import Change, Traced, one_line, one_line_traced, scrub, scrub_traced
from livedrill import redactionfixture

ALLOW = redactionfixture.shift_allow()
REPORT_ALLOW = redactionfixture.shift_report_allow()
TOKENS = {"path": "[path]", "word": "[x]", "name": "[name]", "line": "[x]", "block": "[secret]", "tail": "[x]"}


def kinds(traced, text):
    return [(c.kind, text[c.source_start:c.source_end]) for c in traced.changes]


def shown(traced):
    return [traced.output[c.output_start:c.output_end] for c in traced.changes]


def check_invariants(text, traced):
    """Bounds and order of every change, and the fixed token at each output range."""
    if traced.refused:
        assert traced.output == scrub_module.FALLBACK
        assert [(c.kind, c.source_start, c.source_end, c.output_start, c.output_end) for c in traced.changes] == [
            ("refusal", 0, len(text), None, None)]
        assert traced.findings
        return
    assert traced.findings == []
    source_edge = output_edge = 0
    for change in traced.changes:
        if change.kind == "truncation":
            assert source_edge <= change.source_start <= change.source_end <= len(text)
            assert output_edge <= change.output_start and change.output_end == len(traced.output)
            assert traced.output[change.output_start:] == "..."
            continue
        assert change.kind in TOKENS
        assert source_edge <= change.source_start < change.source_end <= len(text)
        assert output_edge <= change.output_start <= change.output_end <= len(traced.output)
        # A word that another mark already stands for in the output (a dropped "./", a word after a typed "[x]")
        # has an empty output range.
        assert traced.output[change.output_start:change.output_end] in (TOKENS[change.kind], "")
        source_edge, output_edge = change.source_end, change.output_end


@pytest.fixture(scope="module")
def trunk_scrub():
    """The scrubber exactly as committed before the spans were added (read from the object store)."""
    name = "graveyard_shift._scrub_at_trunk"
    import importlib.util

    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    module.__package__ = "graveyard_shift"
    sys.modules[name] = module
    try:
        exec(compile(committed("crew-app/graveyard-shift/graveyard_shift/scrub.py"), "scrub_at_trunk.py", "exec"),
             module.__dict__)
        yield module
    finally:
        sys.modules.pop(name, None)


# ---------------------------------------------------------------- word and path replacements


def test_an_unlisted_word_becomes_one_x_mark_with_its_range():
    text = "ok zqxvjkwpzq fine"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "ok [x] fine" and kinds(traced, text) == [("word", "zqxvjkwpzq")]
    assert (traced.changes[0].output_start, traced.changes[0].output_end) == (3, 6)


def test_punctuation_around_a_rejected_core_is_kept_outside_the_span():
    text = "see (zqxvjkwpzq), and /etc/hosts."
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "see ([x]), and [path]"
    assert kinds(traced, text) == [("word", "zqxvjkwpzq"), ("path", "/etc/hosts.")]


def test_a_rejected_relative_path_keeps_its_edges():
    text = "run x/y/zqxv. now"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "run [path]. now" and kinds(traced, text) == [("path", "x/y/zqxv")]


def test_a_dot_slash_prefix_that_is_dropped_is_a_change_of_its_own_with_an_empty_output_range():
    text = "./zzzzzzzzzzzzzzzzzzzzzzzzz ./src/app.py ./zqxv/zqxv"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x] ./src/app.py [path]"
    assert kinds(traced, text) == [("word", "./zzzzzzzzzzzzzzzzzzzzzzzzz"), ("path", "./"), ("path", "zqxv/zqxv")]
    assert [(c.output_start, c.output_end) for c in traced.changes[1:]] == [(17, 17), (17, 23)]
    check_invariants(text, traced)


def test_long_words_are_replaced_whole_and_adjacent_x_marks_coalesce_into_one_span():
    text = "a zzzzzzzzzzzzzzzzzzzzzzz yyyyyyyyyyyyyyyyyyyyyyyy b"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "a [x] b"
    assert kinds(traced, text) == [("word", "zzzzzzzzzzzzzzzzzzzzzzz yyyyyyyyyyyyyyyyyyyyyyyy")]


def test_a_typed_x_mark_is_no_change_but_a_typed_other_mark_is_a_replacement():
    text = "[x] typed [path] marks"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x] typed [x] marks"
    assert kinds(traced, text) == [("word", "[path]")]


def test_a_typed_x_mark_beside_a_real_one_still_labels_the_real_one():
    for text, expected in (("[x] zqxvjkwpzq", ["zqxvjkwpzq"]), ("zqxvjkwpzq [x]", ["zqxvjkwpzq"]),
                           ("zqxvjkwpzq [x] zqxvjkwpzqz", ["zqxvjkwpzq", "zqxvjkwpzqz"])):  # the typed marker is in none
        traced = scrub_traced(text, ALLOW)
        assert traced.output == "[x]"
        assert kinds(traced, text) == [("word", piece) for piece in expected]
        check_invariants(text, traced)


# ---------------------------------------------------------------- lines, blocks and the budget


def test_a_line_with_a_bad_character_or_a_personal_number_is_withheld_whole():
    text = "bad \x01 line\nnext\ncall 555-123-4567 now\nend"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x]\nnext\n[x]\nend"
    assert kinds(traced, text) == [("line", "bad \x01 line"), ("line", "call 555-123-4567 now")]


def test_crlf_text_is_withheld_line_by_line_because_only_lf_separates_lines():
    text = "ok\r\nbad\x01\r\nend"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x]\n[x]\nend"
    assert kinds(traced, text) == [("line", "ok\r"), ("line", "bad\x01\r")]


def test_a_credential_cue_withholds_its_line_continuations_and_the_blank_line_that_ends_it():
    text = "ok\npassword: abc\ncontinued\n\nafter"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "ok\n[secret]\nafter"
    assert kinds(traced, text) == [("block", "password: abc\ncontinued\n")]
    assert (traced.changes[0].output_start, traced.changes[0].output_end) == (3, 11)


def test_a_pem_block_is_one_span_through_its_end_line():
    text = "-----BEGIN RSA PRIVATE KEY-----\nAAAA\nBBBB\n-----END RSA PRIVATE KEY-----\nafter"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[secret]\nafter"
    (kind, covered), = kinds(traced, text)
    assert kind == "block" and covered == text[:text.index("\nafter")]


def test_a_cue_inside_a_withheld_block_does_not_start_a_second_span():
    text = "token: a\npassword: b\nmore\n\nend"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[secret]\nend" and len(traced.changes) == 1


def test_an_exhausted_line_budget_replaces_the_rest_of_the_text_with_one_tail_span():
    text = "\n".join("line%d" % i for i in range(scrub_module.MAX_LINES + 100))
    traced = scrub_traced(text, ALLOW)
    (change,) = traced.changes
    start = text.index("line%d" % scrub_module.MAX_LINES)
    assert change.kind == "tail" and (change.source_start, change.source_end) == (start, len(text))
    assert traced.output.endswith("\n[x]") and traced.output[change.output_start:] == "[x]"


def test_an_oversized_line_is_withheld_whole_and_the_claim_is_cut_with_a_marker():
    text = "a " + "b" * (scrub_module.MAX_SCAN + 10) + " c"
    traced = one_line_traced(text, 160, ALLOW)
    assert traced.output.endswith("...") and traced.changes[0].kind == "line"
    check_invariants(text, traced)


# ---------------------------------------------------------------- names


def test_a_name_run_is_one_span_from_its_first_to_its_last_word():
    text = "Ask Grace Hopper about it"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[name] about it" and kinds(traced, text) == [("name", "Ask Grace Hopper")]


def test_a_name_run_across_a_line_break_is_one_span_and_the_lines_stay():
    text = "Ask Grace\nHopper about it\nfine"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[name]\nabout it\nfine"
    assert kinds(traced, text) == [("name", "Ask Grace\nHopper")]


def test_the_lead_and_the_tail_of_a_name_run_stay_outside_the_span():
    text = "see (Grace Hopper's) notes"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "see ([name]) notes"
    assert kinds(traced, text) == [("name", "Grace Hopper's")]  # the possessive is taken into the mark
    check_invariants(text, traced)


# ---------------------------------------------------------------- provenance through normalization


def test_a_word_made_by_compatibility_normalization_maps_to_its_original_characters():
    text = "\ufb01nd \uff5a\uff51\uff58\uff56\uff4a\uff4b\uff57\uff50 ok"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "find [x] ok"
    assert kinds(traced, text) == [("word", "\uff5a\uff51\uff58\uff56\uff4a\uff4b\uff57\uff50")]
    assert (traced.changes[0].output_start, traced.changes[0].output_end) == (5, 8)


def test_expansion_contraction_and_reordering_keep_every_span_inside_the_original():
    for text in ("\ufb01\ufb01\ufb01 zqxvjkwpzq", "e\u0301 zqxvjkwpzq", "\u00e5\u030a zqxvjkwpzq ok",
                 "\u1100\u1161\u11a8 zqxvjkwpzq", "a\u0323\u0302 zqxvjkwpzq", "\u2460 zqxvjkwpzq"):
        traced = scrub_traced(text, ALLOW)
        check_invariants(text, traced)
        for change in traced.changes:
            assert 0 <= change.source_start < change.source_end <= len(text)


def test_a_fullwidth_marker_is_a_rewritten_bracket_word_not_a_no_op():
    text = "\uff48\uff45\uff4c\uff4c\uff4f \uff3b\uff58\uff3d fine"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x] fine"
    assert traced.changes and all(change.kind == "word" for change in traced.changes)


def test_an_astral_character_counts_once_in_every_range():
    text = "\U0001F600 zqxvjkwpzq"
    traced = scrub_traced(text, ALLOW)
    assert traced.output == "[x]" and traced.changes[0].kind == "line"  # the emoji is a bad character: whole line
    text = "\U0001F600\nzqxvjkwpzq"
    traced = scrub_traced(text, ALLOW)
    assert kinds(traced, text) == [("line", "\U0001F600"), ("word", "zqxvjkwpzq")]
    assert (traced.changes[1].source_start, traced.changes[1].source_end) == (2, 12)


# ---------------------------------------------------------------- claim: joining, limit, refusal


def test_a_claim_joins_its_lines_with_one_space_and_maps_each_replacement():
    text = "first zqxvjkwpzq\n\nsecond /etc/hosts\nthird"
    traced = one_line_traced(text, 160, ALLOW)
    assert traced.output == "first [x] second [path] third"
    assert kinds(traced, text) == [("word", "zqxvjkwpzq"), ("path", "/etc/hosts")]
    assert shown(traced) == ["[x]", "[path]"]


def test_a_long_claim_is_cut_at_a_word_and_one_truncation_span_covers_the_dropped_text():
    text = " ".join(["word"] * 40)
    traced = one_line_traced(text, 160, ALLOW)
    assert len(traced.output) <= 160 and traced.output.endswith("...")
    (change,) = traced.changes
    assert change.kind == "truncation" and text[change.source_start:change.source_end].startswith("word")
    assert change.source_end == len(text) and traced.output[change.output_start:change.output_end] == "..."
    assert traced.output[:change.output_start] == text[:change.output_start]


def test_changes_that_fall_in_the_cut_off_part_are_not_reported_but_the_cut_is():
    text = " ".join(["word"] * 36) + " zqxvjkwpzq tail"
    traced = one_line_traced(text, 160, ALLOW)
    assert [c.kind for c in traced.changes] == ["truncation"]
    assert "zqxvjkwpzq" in text[traced.changes[0].source_start:traced.changes[0].source_end]


def test_a_verifier_refusal_is_one_refusal_change_with_fixed_findings_for_both_entry_points():
    text = "Lovelacename:"
    for traced in (scrub_traced(text, REPORT_ALLOW), one_line_traced(text, 160, ALLOW)):
        assert traced.refused and traced.output == scrub_module.FALLBACK
        assert traced.findings == ["secret"]
        assert traced.changes == [Change("refusal", 0, len(text), None, None)]
    assert scrub(text, REPORT_ALLOW) == one_line(text, 160, ALLOW) == scrub_module.FALLBACK


def test_changes_hold_only_a_kind_and_numbers():
    traced = scrub_traced("pw zqxvjkwpzq /etc/x Ada Lovelace\npassword: x", ALLOW)
    assert isinstance(traced, Traced)
    for change in traced.changes:
        assert isinstance(change.kind, str) and change.kind in TOKENS
        assert all(isinstance(n, int) for n in change[1:])


# ---------------------------------------------------------------- the string entry points are unchanged


CORPUS = [
    "", "plain words here", "Ask Grace Hopper about it", "a\npassword: x\ny\n\nz", "-----BEGIN KEY-----\nx\n-----END KEY-----",
    "[x] [path] a]b", "zzzzzzzzzzzzzzzzzzzzzzzz", "caf\u00e9", "\ufb01nd", "x\r\ny", "src/app.py ./src/app.py ../x",
    "call 555-123-4567", "word " * 80, "a " + "b" * 5000, "line\n" * 700, "Dr. Ada van der Berg and J. Smith",
    "Lovelacename:", "fixtureuser fixtureprivate workbench", "d:/fixture/private/work/x", "\x00\x01",
]


@pytest.mark.parametrize("text", CORPUS)
def test_untraced_outputs_equal_the_committed_implementation(trunk_scrub, text):
    for allow in (ALLOW, REPORT_ALLOW):
        assert scrub(text, allow) == trunk_scrub.scrub(text, allow)
        assert one_line(text, 160, allow) == trunk_scrub.one_line(text, 160, allow)
        assert one_line(text, 40, allow) == trunk_scrub.one_line(text, 40, allow)
        traced = scrub_traced(text, allow)
        assert traced.output == trunk_scrub.scrub(text, allow)
        assert one_line_traced(text, 160, allow).output == trunk_scrub.one_line(text, 160, allow)


def test_the_helper_functions_keep_their_committed_behaviour(trunk_scrub):
    for word in ("a/b", "./x", "../x", "(zqxvjkwp)", "/etc", "x" * 30, "C:/x", "ok.", "src/app.py"):
        assert scrub_module._word(word, ALLOW) == trunk_scrub._word(word, ALLOW)
    names = ["Ada", "Lovelace,", "van", "Der", "x", "Dr.", "Who"]
    left, right = list(names), list(names)
    scrub_module.scrub_names(left)
    trunk_scrub.scrub_names(right)
    assert left == right


WORDS = ["hello", "world", "Ada", "Lovelace", "Dr.", "van", "der", "src/app.py", "/etc/passwd", "C:\\x", "../up", "./rel/x",
         "token:", "-----BEGIN KEY-----", "-----END KEY-----", "abc123def456ghi", "x" * 25, "[x]", "[path]", "a]b", "caf\u00e9",
         "\uff41\uff42\uff43", "e\u0301", "(Ada", "Lovelace)", "fixtureuser", "555-123-4567", "1234", "and/or", "R2D2",
         "\ufb01x", "\u1100\u1161\u11a8", "\x01", "ok.", "word"]


@st.composite
def texts(draw):
    parts = draw(st.lists(st.sampled_from(WORDS) | st.text(max_size=5), max_size=16))
    seps = draw(st.lists(st.sampled_from([" ", " ", "\n", "\r\n", "  ", "\n\n", "\t", "\u00a0", ""]),
                         min_size=len(parts), max_size=len(parts)))
    return "".join(p + s for p, s in zip(parts, seps))


@settings(max_examples=300, deadline=None)
@given(texts())
def test_property_bounds_order_tokens_and_parity_of_scrub_traced(text):
    traced = scrub_traced(text, REPORT_ALLOW)
    assert (scrub_module.FALLBACK if traced.refused else traced.output) == scrub(text, REPORT_ALLOW)
    check_invariants(text, traced)


@settings(max_examples=300, deadline=None)
@given(texts(), st.integers(min_value=10, max_value=200))
def test_property_bounds_order_tokens_and_parity_of_one_line_traced(text, limit):
    traced = one_line_traced(text, limit, ALLOW)
    assert traced.output == one_line(text, limit, ALLOW)
    check_invariants(text, traced)


@settings(max_examples=200, deadline=None)
@given(texts())
def test_property_no_removed_text_in_the_metadata_of_any_change(text):
    for traced in (scrub_traced(text, REPORT_ALLOW), one_line_traced(text, 160, ALLOW)):
        for change in traced.changes:
            assert type(change.kind) is str and len(change.kind) <= 10
            assert all(n is None or type(n) is int for n in change[1:])
        assert all(f in {"charset", "secret", "path", "email", "word", "private"} for f in traced.findings)


@settings(max_examples=100, deadline=None)
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=40))
def test_property_any_unicode_text_traces_inside_its_own_length(text):
    traced = scrub_traced(text, REPORT_ALLOW)
    check_invariants(text, traced)
