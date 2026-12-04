"""The decision spans of the site redactor (spec live-redaction-check, R-1 to R-3).

``redact_traced`` shares every decision with ``redact``. These tests pin the spans of the cases that a diff cannot
explain: repeated chunks, paths with kept punctuation, merged credit figures, CR LF, controls and typed tokens.
"""

from __future__ import annotations

import importlib.util
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rcsupport import committed
from livedrill import redactionfixture
from redrabbit.report import redact as redact_module
from redrabbit.report.allow import Privacy, using
from redrabbit.report.redact import redact, redact_traced

PRIVACY = redactionfixture.site_privacy()
TOKENS = {"path": "<path>", "email": "<email>", "credits": "<credits>", "redacted": "<redacted>"}


def spans_of(text, privacy=PRIVACY):
    out, spans = redact_traced(text, privacy)
    return out, [(s.kind, text[s.source_start:s.source_end], out[s.output_start:s.output_end]) for s in spans], spans


def check_invariants(text, out, spans):
    """Bounds, order, fixed tokens, and reconstruction: outside the spans the two texts are equal."""
    source_edge = output_edge = 0
    kept_source: list[str] = []
    kept_output: list[str] = []
    for span in spans:
        assert span.kind in TOKENS
        assert source_edge <= span.source_start < span.source_end <= len(text)
        assert output_edge <= span.output_start < span.output_end <= len(out)
        assert out[span.output_start:span.output_end] == TOKENS[span.kind]
        kept_source.append(text[source_edge:span.source_start])
        kept_output.append(out[output_edge:span.output_start])
        source_edge, output_edge = span.source_end, span.output_end
    kept_source.append(text[source_edge:])
    kept_output.append(out[output_edge:])
    assert kept_source == kept_output


@pytest.fixture(scope="module")
def trunk_redact():
    """The site redactor exactly as committed before the spans were added (read from the object store)."""
    name = "redrabbit.report._redact_at_trunk"
    spec = importlib.util.spec_from_loader(name, loader=None)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "redrabbit.report"
    sys.modules[name] = module
    try:
        exec(compile(committed("skeleton/redrabbit/report/redact.py"), "redact_at_trunk.py", "exec"), module.__dict__)
        yield module
    finally:
        sys.modules.pop(name, None)


# ---------------------------------------------------------------- pinned cases


def test_literal_tokens_typed_by_the_reader_get_no_span():
    text = "see <path> and <email> and <credits> and <redacted> here"
    out, found, spans = spans_of(text)
    assert out == text and spans == []


def test_a_typed_token_beside_a_real_replacement_labels_only_the_real_one():
    text = "<path> /etc/hosts <redacted>"
    out, found, _ = spans_of(text)
    assert out == "<path> <path> <redacted>"
    assert found == [("path", "/etc/hosts", "<path>")]


def test_repeated_chunks_each_get_their_own_ranges():
    text = "a@b.example x a@b.example\nz a@b.example"
    out, found, spans = spans_of(text)
    assert out == "<email> x <email>\nz <email>"
    assert [(s.source_start, s.output_start) for s in spans] == [(0, 0), (14, 10), (28, 20)]
    assert all(source == "a@b.example" and shown == "<email>" for _, source, shown in found)


def test_a_path_keeps_its_punctuation_and_the_span_holds_only_the_core():
    text = "see (/etc/hosts), then \"/opt/x\"."
    out, found, _ = spans_of(text)
    assert out == "see (<path>), then \"<path>\"."
    assert [source for _, source, _ in found] == ["/etc/hosts", "/opt/x"]


def test_tracked_and_untracked_paths():
    text = "README.md skeleton/redrabbit/report/redact.py:12 other/file.py"
    out, found, _ = spans_of(text)
    assert out == "README.md skeleton/redrabbit/report/redact.py:12 <path>"
    assert found == [("path", "other/file.py", "<path>")]


def test_a_path_with_a_synthetic_login_is_replaced_even_when_tracked_otherwise():
    privacy = Privacy(tracked=frozenset({"src/fixtureuser/app.py"}), logins=frozenset({"fixtureuser"}))
    text = "src/fixtureuser/app.py"
    out, found, _ = spans_of(text, privacy)
    assert out == "<path>" and found == [("path", text, "<path>")]


def test_login_names_and_unlisted_words_are_redacted_words():
    text = "hello fixtureuser zqxvjkwp"
    out, found, _ = spans_of(text)
    assert out == "hello <redacted> <redacted>"
    assert [source for _, source, _ in found] == ["fixtureuser", "zqxvjkwp"]


def test_credit_lines_and_their_neighbours_replace_each_figure_and_merge_joined_ones():
    text = "step 4 done\ncredits used 12.5 of 30\nnext 7 here"
    out, found, _ = spans_of(text)
    assert out == "step <credits> done\ncredits used <credits> of <credits>\nnext <credits> here"
    assert [source for _, source, _ in found] == ["4", "12.5", "30", "7"]


def test_adjacent_credit_figures_joined_by_comma_are_one_span():
    text = "credits 1,2,3"
    out, found, spans = spans_of(text)
    assert out == "credits <credits>"
    assert found == [("credits", "1,2,3", "<credits>")] and spans[0].source_start == 8


def test_an_address_consumes_the_whole_chunk_with_its_punctuation():
    text = "mail (user@example.com), now"
    out, found, _ = spans_of(text)
    assert out == "mail <email> now"
    assert found == [("email", "(user@example.com),", "<email>")]


def test_a_chunk_with_a_forbidden_character_is_replaced_whole():
    text = "ok tab\there caf\u00e9 /x/\u00e9"
    out, found, _ = spans_of(text)
    assert out == "ok <redacted> <redacted> <path>"
    assert [kind for kind, _, _ in found] == ["redacted", "redacted", "path"]


def test_crlf_is_one_line_break_and_offsets_count_both_characters():
    text = "first a@b.example\r\nsecond zqxvjkwp\r\nthird"
    out, found, spans = spans_of(text)
    assert out == "first <email>\r\nsecond <redacted>\r\nthird"
    assert [(s.source_start, s.output_start) for s in spans] == [(6, 6), (26, 22)]
    assert [source for _, source, _ in found] == ["a@b.example", "zqxvjkwp"]


def test_a_lone_carriage_return_stays_inside_its_chunk():
    text = "a\rb the"
    out, found, _ = spans_of(text)
    assert out == "<redacted> the" and found == [("redacted", "a\rb", "<redacted>")]


def test_the_javascript_scheme_atom_is_replaced_and_the_colon_survives():
    out, found, spans = spans_of("click javascript:go now")
    assert out.startswith("click <redacted>:") and found[0] == ("redacted", "javascript", "<redacted>")


def test_unicode_offsets_are_code_points_not_utf16_units():
    text = "\U0001F600 \U0001F600 a@b.example"
    out, found, spans = spans_of(text)
    assert [(s.source_start, s.source_end) for s in spans[-1:]] == [(4, 15)]
    assert found[-1][1] == "a@b.example"


def test_empty_and_whitespace_texts_have_no_spans():
    for text in ("", " ", "\n\n", "   \n  "):
        out, spans = redact_traced(text, PRIVACY)
        assert out == text and spans == []


def test_spans_never_hold_removed_text():
    _, spans = redact_traced("secret zqxvjkwp a@b.example /etc/x 99 credits", PRIVACY)
    for span in spans:
        assert tuple(map(type, span)) == (str, int, int, int, int)
        assert span.kind in TOKENS


# ---------------------------------------------------------------- the string entry point is unchanged


CORPUS = [
    "", "plain words", "a@b.example", "credits 1.5\n2", "x\r\ny\rz", "(/etc/x),", "javascript:alert(1)",
    "tab\there", "<path> <credits>", "README.md:12::node", "xjavascript:", "\u00e9\u00e9 caf\u00e9 /x",
    "credits_used 3\n4 5\n6 7\n\n8", "~/x C:\\x \\\\h\\s", "support'@x.y \"mark\"@x", "fixtureuser/x README.md",
    "a " * 300 + "b@c.d", "0123456789abcdef0123456789abcdef", "128efa090020 128efa09002081be7530b7b0b17b8cbd270c9e2c",
]


@pytest.mark.parametrize("text", CORPUS)
def test_untraced_output_equals_the_committed_implementation(trunk_redact, text):
    for privacy in (PRIVACY, Privacy(), None):
        assert redact(text, privacy) == trunk_redact.redact(text, privacy) == redact_traced(text, privacy)[0]


PIECES = ["hello", "README.md", "/etc/hosts", "a@b.example", "credits", "12", "3.5", "<path>", "<credits>", "fixtureuser",
          "zqxvjkwp", "javascript:", "(", ")", ",", ".", "\t", "\r", "\u00e9", "~/x", "C:\\x", "src/a.py", "128efa090020"]


@st.composite
def texts(draw):
    parts = draw(st.lists(st.sampled_from(PIECES) | st.text(max_size=6), max_size=14))
    seps = draw(st.lists(st.sampled_from([" ", " ", "\n", "\r\n", "  ", ""]), min_size=len(parts), max_size=len(parts)))
    return "".join(p + s for p, s in zip(parts, seps))


@settings(max_examples=300, deadline=None)
@given(texts())
def test_property_bounds_reconstruction_and_parity(text):
    out, spans = redact_traced(text, PRIVACY)
    assert out == redact(text, PRIVACY)
    check_invariants(text, out, spans)


@settings(max_examples=300, deadline=None)
@given(texts())
def test_property_the_site_redactor_is_idempotent_and_its_second_pass_has_no_span(text):
    once = redact(text, PRIVACY)
    twice, spans = redact_traced(once, PRIVACY)
    assert twice == once and spans == []


@settings(max_examples=200, deadline=None)
@given(texts())
def test_property_the_current_privacy_is_used_when_none_is_given(text):
    with using(PRIVACY):
        assert redact_traced(text)[0] == redact(text, PRIVACY)
    assert redact_module.current() is not PRIVACY

