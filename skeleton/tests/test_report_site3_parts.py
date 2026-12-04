"""Pure parts of the Site v3 look (Requirement 24): tokens, stamps, code and patch cards, times, pins,
method boxes, charts, the line script and the Stylesheet.

No file is written and no process starts. Record-like text is planted with markup in it, so every
component is shown to escape what it is given.
"""

from __future__ import annotations

import re

import pytest

from redrabbit.report import allow, layout2, linepage, playscript, tokens2, ui
from redrabbit.report.logo import MARK_URL
from redrabbit.report.allow import Privacy
from redrabbit.report.rounds import Card, CardLine
from redrabbit.report.text import NumberLedger

HOSTILE = '<img src=x onerror="alert(1)"> & \'quote\' </script><b>bold</b>'


def _luminance(hex_colour: str) -> float:
    values = [int(hex_colour[k:k + 2], 16) / 255 for k in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.fixture(autouse=True)
def _record():
    with allow.using(Privacy(logins=frozenset({"alice"}))):
        yield


# -- tokens and contrast ------------------------------------------------------------------------


def test_every_v3_token_pair_meets_wcag_aa():
    assert len(tokens2.PAIRS) >= 60
    for fg, bg, minimum in tokens2.PAIRS:
        assert minimum in (tokens2.TEXT, tokens2.UI, tokens2.DECORATION)
        assert contrast(tokens2.resolve(fg), tokens2.resolve(bg)) >= minimum, (fg, bg)


def test_every_text_ink_has_a_text_pair_on_every_light_surface():
    pairs = {(fg, bg) for fg, bg, minimum in tokens2.PAIRS if minimum >= tokens2.TEXT}
    for ink in ("--rr-ink", "--rr-ink-secondary", "--rr-muted", "--rr-bad", "--rr-good", "--rr-wait", "--rr-clean"):
        for surface in ("--rr-canvas", "--rr-paper", "--rr-surface"):
            assert (ink, surface) in pairs, (ink, surface)
    for ink, tint in (("--rr-bad", "--rr-bad-tint"), ("--rr-good", "--rr-good-tint"), ("--rr-wait", "--rr-wait-tint"),
                      ("--rr-clean", "--rr-clean-tint")):
        assert (ink, tint) in pairs


def test_every_chart_fill_has_a_ui_pair_against_the_track():
    fills = {fg for fg, bg, minimum in tokens2.PAIRS if bg == "--rr-viz-track" and minimum >= tokens2.UI}
    assert {name for name in tokens2.COLOURS if name.startswith("--rr-viz-") and name != "--rr-viz-track"} <= fills


def split_css(css: str) -> tuple[str, list[str]]:
    """(the executable CSS, the comment bodies) of ``css``. A comment starts at ``/*`` outside a quoted string
    and ends at the next ``*/``; the delimiters inside a ``"..."`` or ``'...'`` string (with ``\\`` escapes) are
    text of the string and stay in the executable CSS. A comment that is never closed fails the test."""
    code: list[str] = []
    comments: list[str] = []
    quote = ""
    i = 0
    while i < len(css):
        ch = css[i]
        if quote:
            code.append(ch)
            if ch == "\\" and i + 1 < len(css):
                code.append(css[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            code.append(ch)
        elif css.startswith("/*", i):
            end = css.find("*/", i + 2)
            assert end >= 0, "a CSS comment is never closed"
            comments.append(css[i + 2:end])
            code.append(" ")  # a comment separates two tokens: the text around it never joins into one word
            i = end + 2
            continue
        else:
            code.append(ch)
        i += 1
    return "".join(code), comments


def test_the_css_splitter_is_quote_aware_and_a_commented_rule_is_not_executable():
    code, comments = split_css('a::after { content: "/*"; }\n/* real */\nb::after { content: \'*/\'; }\n')
    assert comments == [" real "]
    assert 'content: "/*";' in code and "content: '*/';" in code and "real" not in code
    code, comments = split_css('c { content: "a\\"/* still a string */"; }\n/* x */ d { }\n')
    assert comments == [" x "] and "still a string" in code
    code, comments = split_css("/* .rr-pct-0 {\n  width: 0%;\n} */\n.rr-pct-1 {\n  width: 1%;\n}\n")
    assert ".rr-pct-0 {\n  width: 0%;\n}" not in code and ".rr-pct-1 {\n  width: 1%;\n}" in code
    assert len(comments) == 1
    with pytest.raises(AssertionError):
        split_css("a { } /* open")


def test_a_comment_inside_a_word_does_not_join_the_two_halves():
    # In CSS a comment separates tokens: ``wi/**/dth`` is two identifiers, never ``width``.
    code, comments = split_css("a {\n  wi/**/dth: 37%;\n}\n")
    assert comments == [""] and "width" not in code
    assert "width: 37%" not in split_css("a {\n  width/* x */: 37%;\n}\n")[0]
    assert "37%" in split_css("a {\n  wi/**/dth: 37%;\n}\n")[0]
    # the stylesheet with its required declaration broken by a comment no longer holds the required rule
    css = layout2.stylesheet((("x", 1, 3),))
    assert ".rr-pct-37 {\n  width: 37%;\n}" in split_css(css)[0]
    broken = css.replace("  width: 37%;", "  wi/**/dth: 37%;", 1)
    assert broken != css and ".rr-pct-37 {\n  width: 37%;\n}" not in split_css(broken)[0]


def test_colours_live_only_in_the_tokens_and_the_stylesheet_names_no_font_file_or_url():
    css = layout2.stylesheet((("x", 1, 3),)).replace(MARK_URL, "", 1)  # the logo of the brand mark: a data: URI
    # CSS comments are parsed out first, with quotes respected: a comment loads nothing, and a rule that
    # only sits in a comment is not a rule. Every required rule is looked for in the executable CSS.
    code, comments = split_css(css)
    for comment in comments:
        for forbidden in ("url(", "@import", "@font-face", "http", "\\"):
            assert forbidden not in comment, (forbidden, comment)
    rules = code[code.index("}") + 1:]
    assert not re.search(r"#[0-9A-Fa-f]{3,8}\b", rules)
    assert not re.search(r"\b(rgb|rgba|hsl|hsla)\(", rules)
    for forbidden in ("url(", "@import", "@font-face", "attr(", "http", "prefers-color-scheme", "/", "\\"):
        assert forbidden not in code, forbidden
    assert "color-scheme: dark;" in code
    assert "prefers-reduced-motion: reduce" in code
    for n in (0, 37, 100):
        assert f".rr-pct-{n} {{\n  width: {n}%;\n}}" in code
    assert ".rr-fill-x {\n  width: 33.3%;\n}" in code


def test_reduced_motion_removes_every_animation_transition_and_transform():
    css, _ = split_css(layout2.stylesheet())
    block = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    assert "animation: none !important" in block and "transition: none !important" in block
    assert "transform: none !important" in block and ".rr-tilt" in block

# -- stamps --------------------------------------------------------------------------------------


@pytest.mark.parametrize("word, clean, kind, glyph", [
    ("ESCAPED", False, "bad", "!"), ("BLIND IN PLACES", False, "bad", "!"), ("ASLEEP", False, "bad", "!"),
    ("LET THROUGH", False, "bad", "!"), ("CAUGHT", True, "bad", "!"),
    ("CAUGHT", False, "good", "\u2713"), ("AWAKE", False, "good", "\u2713"), ("HELD", False, "good", "\u2713"),
    ("DID_NOT_RUN", False, "wait", "?"), ("DID NOT RUN", False, "wait", "?"), ("OPEN", False, "wait", "?"),
    ("ESCAPED", True, "clean", "\u25cb"), ("ALLOWED", False, "clean", "\u25cb"),
])
def test_each_word_has_its_tone_and_glyph(word, clean, kind, glyph):
    out = ui.stamp(word, clean=clean)
    assert f'class="rr-stamp rr-stamp-{kind}"' in out
    assert '<span aria-hidden="true">' + glyph + "</span>" in out
    assert out.endswith(word + "</span>")


def test_an_escape_stamp_is_drawn_like_a_catch_stamp():
    css, _ = split_css(layout2.stylesheet())
    assert ".rr-stamp-bad, .rr-stamp-good, .rr-stamp-wait, .rr-stamp-clean {\n  border-width: 2px;" in css
    assert re.search(r"\.rr-stamp-bad \{\n  border-style: solid;", css)
    assert re.search(r"\.rr-stamp-good \{\n  border-style: solid;", css)
    assert re.search(r"\.rr-stamp-wait \{\n  border-style: dashed;", css)
    assert re.search(r"\.rr-stamp-clean \{\n  border-style: dotted;", css)


def test_an_unknown_word_is_a_neutral_escaped_stamp():
    out = ui.stamp(HOSTILE)
    assert out.startswith('<span class="rr-stamp">')
    assert "<img" not in out and "<b>" not in out and "</script>" not in out


# -- cards, times, pins, boxes ---------------------------------------------------------------------


def test_a_code_card_escapes_its_path_and_lines_and_ledgers_every_number():
    ledger = NumberLedger()
    card = Card(HOSTILE, (CardLine(" ", 7, HOSTILE), CardLine("-", None, "old"), CardLine("+", 8, "new")))
    out = ui.code_card(card, ledger)
    assert "<img" not in out and "<b>" not in out and "</script>" not in out
    assert "&lt;" in out
    assert 'class="rr-cl rr-cl-add"' in out and 'class="rr-cl rr-cl-del"' in out
    assert {n for n, _ in ledger.entries()} >= {7, 8, 3}
    assert out.startswith('<div class="rr-code" role="group" aria-label="The candidate change">')


def test_a_patch_card_numbers_the_new_side_and_marks_headers():
    ledger = NumberLedger()
    patch = ("diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -10,3 +10,3 @@\n keep\n-gone\n+came " + HOSTILE + "\n same\n")
    out = ui.patch_card(patch, ledger)
    rows = re.findall(r'<span class="rr-cl([^"]*)"><span class="rr-ln">([^<]*)</span>', out)
    assert [r[0] for r in rows] == [" rr-cl-meta", " rr-cl-meta", " rr-cl-meta", " rr-cl-hunk", "", " rr-cl-del", " rr-cl-add", ""]
    assert [r[1] for r in rows][4:] == ["10", "", "11", "12"]
    assert "<img" not in out and "</script>" not in out


def test_seconds_and_ranges_are_tenths_through_the_ledger():
    ledger = NumberLedger()
    assert ui.seconds(0.7781, ledger, "t") == "0.8"
    assert ui.time_range([2.17, 0.75, 1.24], ledger, "r") == "0.8" + ui.DASH + "2.2 s"
    assert ui.time_range([1.0], ledger, "one") == "1.0 s"
    assert (8, "t, tenths of a second") in ledger.entries()
    assert ui.time_range([], ledger, "none") == "no time recorded"


@pytest.mark.parametrize("value", [1e308, 1e20, 1_000_000.1])
def test_a_time_too_large_to_show_is_refused_not_redacted(value):
    ledger = NumberLedger()
    with pytest.raises(ValueError, match="too large to show"):
        ui.seconds(value, ledger, "t")
    assert ledger.entries() == ()


def test_the_largest_time_that_can_be_shown_prints_its_digits():
    assert ui.seconds(1_000_000, NumberLedger(), "t") == "1000000.0"


def test_a_pin_chip_links_to_a_how_page_row_and_escapes_its_label():
    out = ui.pin(HOSTILE, "b15f143222f2", "rec-self-before")
    assert out.startswith('<a class="rr-pin" href="how.html#rec-self-before">')
    assert "<img" not in out
    assert ui.pin("head", "abc").startswith('<span class="rr-pin">')
    with pytest.raises(ValueError):
        ui.pin("x", "y", "bad fragment")


def test_strips_boxes_tables_and_gaps_escape_their_text():
    strip = ui.meta_strip(((HOSTILE, "v"),), HOSTILE)
    box = ui.method_box("h", (("t", "d"),), fragment="method")
    tbl = ui.table((HOSTILE,), ["<tr><td>x</td></tr>"], HOSTILE)
    gap = ui.gap(HOSTILE)
    for out in (strip, tbl, gap):
        assert "<img" not in out and "<b>" not in out
    assert 'id="method"' in box and "<dl class=\"rr-rules\">" in box
    assert gap.startswith('<p class="rr-gap"><span class="rr-gap-mark" aria-hidden="true">\u2205</span>')


def test_a_chart_row_writes_only_fixed_classes_and_its_numbers_as_text():
    row = ui.chart_row("Label", (("caught", "pct-33"), ("escaped", "pct-67")), "2 CAUGHT", "sub")
    assert 'class="rr-seg rr-viz-caught rr-pct-33"' in row and 'class="rr-seg rr-viz-escaped rr-pct-67"' in row
    assert '<span class="rr-track" aria-hidden="true">' in row
    assert '<span class="rr-chart-num">2 CAUGHT</span>' in row


@pytest.mark.parametrize("top, bottom, expected", [(2, 6, 33), (4, 6, 67), (6, 6, 100), (0, 6, 0), (1, 0, 0), (9, 4, 100)])
def test_width_is_a_whole_percent_between_0_and_100(top, bottom, expected):
    assert ui.width(top, bottom) == expected


# -- scripts -------------------------------------------------------------------------------------


@pytest.mark.parametrize("script", [linepage.LINE_SCRIPT, playscript.PLAY_SCRIPT])
def test_the_scripts_are_plain(script):
    for forbidden in ("innerHTML", "outerHTML", "eval(", "Function(", "localStorage", "sessionStorage", "fetch(",
                      "XMLHttpRequest", "http", "location", "document.write", "</script", "import("):
        assert forbidden not in script
    assert script.isascii()


def test_the_line_script_holds_no_figure_and_reads_verdicts_from_classes():
    script = linepage.LINE_SCRIPT
    # Only the counters that start at 0, the escape of the middle dot and split("#")[1].
    assert set(re.findall(r"\d+", script)) <= {"0", "00", "1", "7"}
    # No one-letter word enters the allowlist through the script (a drive letter must stay unlisted).
    assert not {"c", "l", "v", "w"} & {w.lower() for w in re.findall(r"[A-Za-z0-9_]+", script)}
    assert "rr-verdict-caught" in script and "rr-verdict-escaped" in script and "textContent" in script
    for col, _name in linepage.GATES:
        assert col not in script  # the columns come from the options of the markup


def test_the_play_script_colours_the_rail_and_keeps_the_choice():
    script = playscript.PLAY_SCRIPT
    assert "rr-step-ok" in script and "rr-step-miss" in script and "rr-picked" in script
    assert "if(armed&&!still" in script
