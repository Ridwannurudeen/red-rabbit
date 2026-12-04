"""Site v4 (Requirement 25): contrast on every surface, custom properties, tiles and the type scale."""

from __future__ import annotations

import re

from redrabbit.report import layout2, tokens2
from redrabbit.report.logo import MARK_URL
from redrabbit.report.ui import tile, tile_row

CSS = layout2.stylesheet()
RULES = layout2._RULES


def _lum(hexcolour: str) -> float:
    channels = [int(hexcolour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_pair_meets_its_minimum():
    for fg, bg, minimum in tokens2.PAIRS:
        got = _ratio(tokens2.resolve(fg), tokens2.resolve(bg))
        assert got >= minimum, (fg, bg, round(got, 2), minimum)


def test_text_inks_are_checked_on_all_four_surfaces():
    pairs = {(fg, bg) for fg, bg, _ in tokens2.PAIRS}
    for fg in ("--rr-ink", "--rr-ink-secondary", "--rr-muted", "--rr-bad", "--rr-good", "--rr-wait", "--rr-clean"):
        for bg in tokens2.SURFACES:
            assert (fg, bg) in pairs, (fg, bg)


def test_faint_is_never_paired_with_hover_and_would_fail_there():
    assert ("--rr-faint", "--rr-surface-hover") not in {(f, b) for f, b, _ in tokens2.PAIRS}
    assert _ratio(tokens2.COLOURS["--rr-faint"], tokens2.COLOURS["--rr-surface-hover"]) < 4.5
    for m in re.finditer(r"([^{}]+)\{[^}]*var\(--rr-faint\)", RULES):
        assert "hover" not in m.group(1)


def test_the_brief_tokens():
    c = tokens2.COLOURS
    assert (c["--rr-canvas"], c["--rr-paper"], c["--rr-surface"], c["--rr-surface-hover"]) == (
        "#0A0A0B", "#111214", "#17181B", "#1D1E22")  # Requirement 28.1 (site v6) amends the panel steps
    assert (c["--rr-ink"], c["--rr-bad"], c["--rr-good"], c["--rr-wait"], c["--rr-clean"]) == (
        "#F4F4F5", "#FF5A5F", "#3DD68C", "#F5B544", "#6CB2FF")
    assert "color-scheme: dark" in RULES


def test_type_scale_and_rhythm_tokens():
    s = tokens2.SHARED
    assert (s["--rr-t-hero"], s["--rr-t-hero-small"], s["--rr-t-h2"], s["--rr-t-h2-small"]) == ("72px", "40px", "44px", "30px")
    assert (s["--rr-t-h3"], s["--rr-t-lead"], s["--rr-t-body"], s["--rr-t-big"], s["--rr-t-figure"]) == (
        "22px", "20px", "16px", "96px", "32px")
    assert (s["--rr-max"], s["--rr-pad"], s["--rr-pad-small"], s["--rr-section"], s["--rr-section-small"]) == (
        "1200px", "32px", "20px", "128px", "72px")


def test_no_undefined_or_unused_custom_property():
    defined = set(re.findall(r"^\s+(--rr-[a-z0-9-]+):", CSS.split("}")[0], re.M))
    used = set(re.findall(r"var\((--rr-[a-z0-9-]+)\)", CSS))
    assert used <= defined, sorted(used - defined)
    assert defined <= used, sorted(defined - used)


def test_stylesheet_makes_no_external_request():
    css = CSS.replace(MARK_URL, "", 1)  # the logo of the brand mark: a self-contained data: URI
    for banned in ("url(", "@import", "http:", "https:", "@font-face", "//"):
        assert banned not in css, banned


def test_no_shadow_gradient_blob_or_scroll_reveal():
    assert "box-shadow: 0" not in CSS
    assert "radial-gradient" not in CSS
    assert "IntersectionObserver" not in CSS
    # v5 (Requirement 26.8): the one fade-in of the hero visual is the only opacity change.
    assert "opacity: 0;" not in CSS.replace("@keyframes rr-vis-in {\n  from {\n    opacity: 0;", "")


def _body(selector: str) -> str:
    m = re.search(re.escape(selector) + r" \{([^}]*)\}", RULES)
    assert m, selector
    return m.group(1)


def test_an_escape_tile_is_the_size_of_a_catch_tile():
    base = _body(".rr-tile")
    assert "width" in base and "padding" in base and "min-height" in base
    for kind in ("caught", "escaped", "dnr"):
        body = _body(f".rr-tile-{kind}")
        for prop in ("width", "height", "padding", "font-size", "border-width", "min-height", "margin"):
            assert prop + ":" not in body, (kind, prop)
    a, b = tile("Tests", "ESCAPED"), tile("Tests", "CAUGHT")
    assert a.replace("escaped", "X").replace("ESCAPED", "W").replace("!", "G") == (
        b.replace("caught", "X").replace("CAUGHT", "W").replace("\u2713", "G"))


def test_every_tile_carries_a_state_word():
    assert "ESCAPED" in tile("Tests", "ESCAPED")
    assert "CAUGHT" in tile("Tests", "CAUGHT")
    assert "DID NOT RUN" in tile("Tests", "DID_NOT_RUN")
    assert "DID NOT RUN" in tile("Tests", "DID NOT RUN")
    # an unknown word is printed as it is, escaped
    assert "&lt;b&gt;" in tile("Tests", "<b>") or "redacted" in tile("Tests", "<b>")


def test_tile_row_escapes_nothing_it_is_given_as_markup_but_tiles_are_lists():
    html = tile_row("<b>AC-1</b>", "", [tile("Tests", "CAUGHT")])
    assert html.startswith('<li class="rr-rabbit">') and '<ul class="rr-tiles">' in html


def test_breakpoint_is_640_and_reduced_motion_is_kept():
    assert "@media (max-width: 640px)" in RULES and "@media (max-width: 600px)" not in RULES
    assert "prefers-reduced-motion: reduce" in RULES


def test_escaped_and_caught_tiles_are_both_solid_fills_of_one_size_and_weight():
    escaped, caught = _body(".rr-tile-escaped"), _body(".rr-tile-caught")
    assert "background: var(--rr-bad);" in escaped and "border-color: var(--rr-bad);" in escaped
    assert "background: var(--rr-good);" in caught and "border-color: var(--rr-good);" in caught
    assert "color: var(--rr-canvas);" in escaped and "color: var(--rr-canvas);" in caught
    for body in (escaped, caught):
        assert "tint" not in body and "border-style" not in body
        for prop in ("width", "height", "padding", "font-size", "font-weight", "border-width", "min-height"):
            assert prop + ":" not in body, prop
    assert _ratio(tokens2.COLOURS["--rr-canvas"], tokens2.COLOURS["--rr-bad"]) >= 6.4


def test_sections_have_one_gap_not_padding_plus_margin():
    for selector in (".rr-section", ".rr-final"):
        body = _body(selector)
        assert "padding: var(--rr-section)" in body and "margin-top" not in body, selector


def test_final_heading_is_88px_on_desktop_and_40px_small():
    assert tokens2.SHARED["--rr-t-final"] == "88px" and tokens2.SHARED["--rr-t-final-small"] == "40px"


def test_number_band_is_a_panel_and_tile_rows_use_a_fixed_column():
    band = _body(".rr-band .rr-numbers")
    assert "background: var(--rr-paper)" in band and "border: 1px solid" in band
    assert "calc(3 * var(--rr-tile-w)" in _body(".rr-rabbit")
