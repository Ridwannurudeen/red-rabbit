"""Tokens and layout of the report: contrast, no colour outside tokens.py, fixed constructs."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from redrabbit import maphtml
from redrabbit.report import layout, tokens

_LAYOUT_SOURCE = Path(layout.__file__).read_text(encoding="utf-8")

_COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(")
_COLOUR_NAMES = (
    "aqua black blue brown crimson cyan fuchsia gold gray grey green indigo lime "
    "magenta maroon navy olive orange pink purple red salmon silver tan teal "
    "tomato violet white yellow transparent currentcolor"
).split()
_COLOUR_NAME = re.compile(
    r"(?<![\w-])(?:" + "|".join(_COLOUR_NAMES) + r")(?![\w-])", re.IGNORECASE
)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")


def _rules_only() -> str:
    sheet = layout.stylesheet()
    variables = tokens.css_variables()
    assert sheet.startswith(variables)
    return sheet[len(variables):]


@pytest.mark.parametrize("scheme", tokens.SCHEMES)
@pytest.mark.parametrize("pair", tokens.PAIRS, ids=lambda p: f"{p[0]}-on-{p[1]}")
def test_pair_meets_minimum_in_both_schemes(scheme: str, pair: tuple[str, str, float]) -> None:
    text, background, minimum = pair
    ratio = maphtml.contrast_ratio(
        tokens.resolve(scheme, text), tokens.resolve(scheme, background)
    )
    assert ratio >= minimum, f"{scheme} {text}/{background}: {ratio:.2f} < {minimum}"


def test_pairs_cover_the_required_and_the_inherited_pairs() -> None:
    by_minimum = {(t, b): m for t, b, m in tokens.PAIRS}
    assert len(by_minimum) == len(tokens.PAIRS)
    required = {
        ("--rr-fg", "--rr-bg"), ("--rr-muted", "--rr-bg"), ("--rr-fg", "--rr-surface"),
        ("--rr-muted", "--rr-surface"), ("--rr-accent", "--rr-bg"), ("--rr-accent", "--rr-surface"),
        ("--rr-accent-fg", "--rr-accent-bg"), ("--rr-link", "--rr-bg"), ("--rr-link", "--rr-surface"),
    }
    assert required <= set(by_minimum)
    assert by_minimum[("--rr-border", "--rr-bg")] == 3.0
    # .rr-evidence sets color: var(--rr-fg) and sits inside .rr-cell--escaped.
    assert ("--rr-fg", "--rr-accent-bg") in by_minimum
    assert all(m == 4.5 for k, m in by_minimum.items() if k != ("--rr-border", "--rr-bg"))

def test_layout_source_and_rules_hold_no_colour_literal() -> None:
    assert _COLOUR_LITERAL.search(_LAYOUT_SOURCE) is None
    rules = _rules_only()
    assert _COLOUR_LITERAL.search(rules) is None
    assert _COLOUR_NAME.search(rules) is None


def test_colours_live_in_the_variable_block() -> None:
    block = tokens.css_variables()
    for scheme in tokens.SCHEMES:
        for name in tokens.COLOURS:
            assert tokens.resolve(scheme, name) in block


def test_rules_use_variables_for_size_and_space() -> None:
    rules = _rules_only().replace("(max-width: 40em)", "")
    assert re.search(r"\d(?:px|rem|em|pt|vw|vh|ch)\b", rules) is None


def test_stylesheet_holds_required_and_no_forbidden_constructs() -> None:
    sheet = layout.stylesheet()
    assert "prefers-color-scheme: dark" in sheet
    assert "40em" in sheet
    for forbidden in ("@font-face", "@import", "url(", "@keyframes", "animation", "attr("):
        assert forbidden not in sheet


def test_classes_of_the_design_have_rules() -> None:
    sheet = layout.stylesheet()
    for cls in (
        "rr-table", "rr-cell", "rr-cell--escaped", "rr-cell--neutral", "rr-label",
        "rr-pre", "rr-evidence", "rr-answer", "rr-card", "rr-nav", "rr-reveal", "rr-legend",
    ):
        assert f".{cls}" in sheet, cls
    assert "focus-visible" in sheet
    assert re.search(r"\.rr-pre\s*\{[^}]*overflow-x:\s*auto", sheet)


def test_accent_appears_only_in_escaped_rules() -> None:
    seen = 0
    for selector, body in _RULE.findall(_rules_only()):
        if "var(--rr-accent" in body:
            seen += 1
            assert "rr-cell--escaped" in selector, selector
    assert seen >= 1


def test_stacked_table_hides_label_wide_and_shows_it_narrow() -> None:
    rules = _rules_only()
    wide, narrow = rules.split("@media (max-width: 40em)")
    wide_label = re.search(r"\.rr-label\s*\{([^}]*)\}", wide)
    assert wide_label is not None and "clip-path" in wide_label.group(1)
    narrow_label = re.search(r"(?:^|\n)\s*\.rr-label\s*\{([^}]*)\}", narrow)
    assert narrow_label is not None and "display: block" in narrow_label.group(1)


def test_every_variable_used_is_defined() -> None:
    defined = set(tokens.COLOURS) | set(tokens.SHARED)
    used = set(re.findall(r"var\((--rr-[a-z0-9-]+)\)", _rules_only()))
    assert used <= defined, used - defined


def test_stylesheet_is_lf_only_and_deterministic() -> None:
    sheet = layout.stylesheet()
    assert "\r" not in sheet
    assert sheet.endswith("\n")
    assert sheet == layout.stylesheet()


def test_scroll_bounds_apply_only_to_panes_with_enough_recorded_lines() -> None:
    rules = _rules_only()
    plain = re.search(r"\.rr-evidence \.rr-pre\s*\{([^}]*)\}", rules).group(1)
    scroll = re.search(r"\.rr-evidence \.rr-pre--scroll\s*\{([^}]*)\}", rules).group(1)
    assert "max-height" not in plain and "overflow-y" not in plain
    assert "max-height: var(--rr-code-height)" in scroll
    assert "overflow-y: scroll" in scroll
    assert tokens.SHARED["--rr-code-lines"] == str(tokens.CODE_LINES)
    assert "white-space: pre-wrap" in rules and "overflow-wrap: anywhere" in rules
    diff = re.search(r"\.rr-evidence > \.rr-pre\s*\{([^}]*)\}", rules).group(1)
    assert "white-space: pre;" in diff and "overflow-wrap: normal" in diff


def test_evidence_pill_has_different_closed_and_open_disclosure_glyphs() -> None:
    rules = _rules_only()
    assert 'content: "\u25b8 evidence"' in rules
    assert '.rr-verdict[open] > summary > .rr-pill::after' in rules
    assert 'content: "\u25be evidence"' in rules


def test_map_grids_cover_zero_one_and_additional_gates_deterministically() -> None:
    sheet = layout.stylesheet((4, 0, 1, 4))
    assert sheet == layout.stylesheet((1, 4, 0))
    assert sheet.count(".rr-map--gates-4 .rr-table") == 1
    assert "repeat(0," not in sheet
    assert "repeat(1, minmax(0, 1fr))" in sheet
    assert "repeat(4, minmax(0, 1fr))" in sheet
    assert ".rr-map td:nth-child(6) > .rr-verdict > summary" in sheet


_DECLARATION = re.compile(r"([a-z-]+)\s*:\s*([^;]+);")
_VAR = re.compile(r"var\((--rr-[a-z0-9-]+)\)")
_BORDER_PROPS = ("border", "border-left", "border-right", "border-top", "border-bottom", "outline")


def _used_pairs() -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """(text, background) and (border, background) pairs that the rules of the Stylesheet use.

    A rule that sets no background of its own is read on every background its
    contents can sit on: the page, the neutral surface, and, unless the selector
    names the escaped cell, nothing else; inside the escaped cell it is the
    accent background.
    """
    text_pairs: set[tuple[str, str]] = set()
    border_pairs: set[tuple[str, str]] = set()
    rules = [
        (selector, dict(_DECLARATION.findall(body)))
        for selector, body in _RULE.findall(_rules_only())
    ]
    tracks = {
        selector.strip(): _VAR.findall(declarations.get("background", ""))
        for selector, declarations in rules
        if selector.strip().endswith("::-webkit-scrollbar")
    }
    backgrounds = {"--rr-bg"}
    for selector, declarations in rules:
        if "::-webkit-scrollbar-thumb" in selector:
            continue  # a thumb is a foreground graphic, never a surface under text
        found = _VAR.findall(declarations.get("background", ""))
        backgrounds.update(found)
    for selector, declarations in rules:
        own = _VAR.findall(declarations.get("background", ""))
        if "::-webkit-scrollbar-thumb" in selector:
            track = tracks[selector.strip().removesuffix("-thumb")]
            border_pairs.update((colour, background) for colour in own for background in track)
            continue
        if own:
            context = set(own)
        elif "rr-cell--escaped" in selector:
            context = {"--rr-accent-bg"}
        else:
            context = {"--rr-bg", "--rr-surface"}
        for colour in _VAR.findall(declarations.get("color", "")):
            text_pairs.update((colour, background) for background in context)
        for prop in _BORDER_PROPS:
            for colour in _VAR.findall(declarations.get(prop, "")):
                # A border or outline sits on the box it surrounds and on what lies around it.
                border_pairs.update((colour, background) for background in context | backgrounds)
    return text_pairs, border_pairs


def test_every_text_and_border_pair_the_stylesheet_uses_meets_its_minimum_in_both_schemes() -> None:
    text_pairs, border_pairs = _used_pairs()
    assert ("--rr-border", "--rr-surface") in border_pairs
    assert ("--rr-accent-fg", "--rr-accent-bg") in text_pairs
    assert ("--rr-link", "--rr-surface") in text_pairs
    for scheme in tokens.SCHEMES:
        for pairs, minimum in ((text_pairs, 4.5), (border_pairs, 3.0)):
            for foreground, background in sorted(pairs):
                ratio = maphtml.contrast_ratio(
                    tokens.resolve(scheme, foreground), tokens.resolve(scheme, background)
                )
                assert ratio >= minimum, f"{scheme} {foreground}/{background}: {ratio:.2f} < {minimum}"


def test_the_border_on_the_surface_has_its_own_check() -> None:
    for scheme in tokens.SCHEMES:
        ratio = maphtml.contrast_ratio(
            tokens.resolve(scheme, "--rr-border"), tokens.resolve(scheme, "--rr-surface")
        )
        assert ratio >= 3.0, f"{scheme}: {ratio:.2f}"


def _nav_markup() -> str:
    from redrabbit.report import shell

    nav = (shell.NavItem("index.html", "Index"), shell.NavItem("map-1.html", "Map"))
    page = shell.Page("index.html", "T", "<h1>T</h1>")
    html = shell.render(page, nav, "")
    match = re.search(r'<nav class="rr-nav"[^>]*>(.*?)</nav>', html, re.DOTALL)
    assert match is not None
    return match.group(1)


def test_nav_rule_styles_the_anchors_the_shell_writes() -> None:
    inner = _nav_markup()
    # The shell writes direct anchors in the nav, no list.
    assert "<ul" not in inner and "<li" not in inner
    assert len(re.findall(r"<a ", inner)) == 2
    rules = {selector.strip(): body for selector, body in _RULE.findall(_rules_only())}
    assert ".rr-nav" in rules
    body = rules[".rr-nav"]
    assert "display: flex" in body and "flex-wrap: wrap" in body and "gap:" in body
    # No rule of the Stylesheet depends on markup that the shell does not write.
    for selector in rules:
        assert not re.search(r"\.rr-nav\s+(ul|li)\b", selector), selector


def test_resolve_rejects_unknown_names() -> None:
    with pytest.raises(KeyError):
        tokens.resolve("sepia", "--rr-bg")
    with pytest.raises(KeyError):
        tokens.resolve("light", "--rr-nope")
