"""Site v5 (Requirement 26): the cinematic hero and three wordings.

The pages are read from the committed ``docs/``, which CI keeps byte-equal to the builder output
(``--check``). The figures are compared with the committed records. Nothing here starts a process.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from redrabbit.report import layout2, tokens2

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
BEFORE = ROOT / "apps" / "line" / "exhibit-self" / "results-before" / "drill-record.json"
CONTROLS = ROOT / "apps" / "line" / "exhibit-self" / "results-controls" / "drill-record.json"
CSS = layout2.stylesheet()


def _page(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def _hero(page: str) -> str:
    start = page.index('<header class="rr-cine">')
    return page[start:page.index("</header>", start)]


def _tx(chunk: str) -> list[str]:
    return re.findall(r'<span class="rr-tx">(.*?)</span>', chunk)


def _lum(hexcolour: str) -> float:
    channels = [int(hexcolour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _mix(fg: str, bg: str, alpha: float) -> str:
    out = "".join(f"{round(int(fg[i:i + 2], 16) * alpha + int(bg[i:i + 2], 16) * (1 - alpha)):02X}" for i in (1, 3, 5))
    return "#" + out


def test_the_hero_visual_is_aria_hidden_and_shows_the_diff_of_round_1():
    page = _page("index.html")
    hero = _hero(page)
    assert hero.count('<div class="rr-vis" aria-hidden="true">') == 1
    vis = hero[hero.index('<div class="rr-vis"'):hero.index('<div class="rr-head">')]
    round1 = page[page.index('id="round-1"'):page.index('id="round-2"')]
    assert _tx(vis) and _tx(vis) == _tx(round1)
    assert "rr-cl-del" in vis and "rr-cl-add" in vis
    for focusable in ("<a ", "<button", "tabindex", "<input", "role="):
        assert focusable not in vis


def test_the_hero_has_no_image_and_no_external_asset():
    page = _page("index.html")
    hero = _hero(page)
    for banned in ("<img", "<svg", "<canvas", "<video", "<iframe", "src=", "http:", "https:", "url(", "style="):
        assert banned not in hero, banned
    for banned in ("url(", "@import", "@font-face", "http"):
        assert banned not in CSS


def test_the_inline_script_count_of_every_page_is_unchanged():
    counts = {"index.html": 1, "line.html": 1, "guard.html": 1, "cachetools.html": 0, "how.html": 0}
    for name, count in counts.items():
        assert _page(name).count("<script") == count, name


def test_the_strip_figures_match_the_records():
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    controls = json.loads(CONTROLS.read_text(encoding="utf-8"))
    strip = _page("index.html")
    strip = strip[strip.index('<ol class="rr-strip"'):]
    strip = strip[:strip.index("</ol>")]
    lines = re.findall(r'<span class="rr-strip-t">(.*?)</span>', strip)
    assert re.findall(r'<span class="rr-strip-n">(.*?)</span>', strip) == ["01.", "02.", "03.", "04."]
    assert re.findall(r"<b>(.*?)</b>", strip) == ["Planted", "Gates", "Controls", "Record"]
    assert lines[0] == f"{len(before['rabbits'])} bugs, one per promise"
    assert lines[1] == "tests, AI reviewer, guard hook"
    assert lines[2] == f"{len(controls['rabbits'])} clean changes"
    assert lines[3] == "9 committed records, seed 7"


def test_the_hero_text_meets_contrast_on_the_canvas():
    canvas = tokens2.resolve("--rr-canvas")
    for token in ("--rr-ink", "--rr-ink-secondary", "--rr-muted", "--rr-faint", "--rr-bad"):
        assert _ratio(tokens2.resolve(token), canvas) >= 4.5, token
    # The button text on the solid button and the outlined one.
    assert _ratio(tokens2.resolve("--rr-canvas"), tokens2.resolve("--rr-ink")) >= 4.5
    # The rule is a hairline; the 1 px rule of the strip is decoration.
    assert _ratio(tokens2.resolve("--rr-rule-strong"), canvas) >= 3.0


def test_the_visual_text_meets_contrast_on_its_lightest_point_including_the_glow():
    canvas = tokens2.resolve("--rr-canvas")
    alphas = [int(a) / 100 for a in re.findall(r"var\(--rr-bad\) (\d+)%, transparent", CSS)]
    assert len(alphas) == 2
    stacked = 1.0
    for a in alphas:  # both shadows may stack on one point
        stacked *= 1 - a
    lightest = _mix(tokens2.resolve("--rr-bad"), canvas, 1 - stacked)
    assert _ratio(tokens2.resolve("--rr-bad"), lightest) >= 4.5
    assert _ratio(tokens2.resolve("--rr-faint"), canvas) >= 4.5


def test_the_text_column_does_not_overlap_the_visual():
    assert re.search(r"\.rr-cine \.rr-head \{[^}]*max-width: 48%", CSS)
    assert re.search(r"\.rr-vis \{[^}]*width: 54%", CSS)
    assert "transparent, var(--rr-ink) 32%" in CSS  # the left fade of the mask


def test_the_visual_is_dropped_under_860_and_motion_is_one_short_fade():
    block = CSS[CSS.index("@media (max-width: 860px) {\n  .rr-cine"):]
    assert re.search(r"\.rr-vis \{\s*display: none;", block[:600])
    assert tokens2.SHARED["--rr-fade"] == "600ms"
    assert CSS.count("@keyframes rr-vis-in") == 1
    reduced = CSS[CSS.rindex("@media (prefers-reduced-motion: reduce)"):]
    assert "animation: none !important" in reduced
    assert re.search(r"@media \(prefers-reduced-motion: reduce\) \{\s*\.rr-vis \{\s*animation: none;", CSS)


def test_the_strip_is_four_then_two_then_one_column():
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in CSS[CSS.index(".rr-strip {"):]
    assert re.search(r"@media \(max-width: 860px\) \{[^@]*\.rr-strip \{\s*grid-template-columns: repeat\(2", CSS)
    assert re.search(r"@media \(max-width: 520px\) \{\s*\.rr-strip \{\s*grid-template-columns: 1fr;", CSS)


def test_the_hero_comes_before_the_play_card_and_the_number_block_after_it():
    page = _page("index.html")
    assert page.index('class="rr-cine"') < page.index('id="play"') < page.index('id="numbers"')
    assert page.index('<h1 class="rr-hero-h1">') < page.index('class="rr-strip"')


def test_the_tagline_has_a_rule_and_no_chip():
    hero = _hero(_page("index.html"))
    assert '<span class="rr-rule" aria-hidden="true"></span></p>' in hero
    assert "A fire drill for agent-written code" in hero
    assert re.search(r"\.rr-cine \.rr-head \.rr-eyebrow \{[^}]*border: 0", CSS)


def test_wording_fix_1_the_reviewer_column_says_caught():
    line = _page("line.html")
    column = line[line.index('id="rv-h"'):]
    column = column[:column.index("</section>")]
    assert "6/6 promises caught." in column
    assert "promises guarded" not in column


def test_wording_fix_2_the_index_false_alarm_label_names_the_answered_base():
    assert "Reviewer false alarms, of 7 answered (1 did not run)" in _page("index.html")
    assert "Reviewer false alarms of answered" not in _page("index.html")


def test_wording_fix_3_the_line_kpi_shows_the_same_split():
    line = _page("line.html")
    kpi = line[line.index("Flagged (false alarms)"):]
    kpi = kpi[:kpi.index("</div>")]
    assert "0 of 7" in kpi and "answered, 1 did not run." in kpi
    assert "0 of 8" not in kpi
