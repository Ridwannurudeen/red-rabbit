"""Site v4 on the built pages of docs/ (Requirement 25): tiles with words, the number block and no external request."""

from __future__ import annotations

import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[3] / "docs"
PAGES = ("index.html", "line.html", "guard.html", "cachetools.html", "how.html")


def _page(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def test_every_verdict_tile_carries_a_state_word():
    tiles = re.findall(r'<li class="rr-tile rr-tile-(\w+)">(.*?)</li>', _page("line.html"), re.S)
    assert len(tiles) >= 6
    for kind, inner in tiles:
        text = re.sub(r"<[^>]+>", "", inner)
        assert any(w in text for w in ("CAUGHT", "ESCAPED", "DID NOT RUN")), (kind, text)


def test_escape_and_catch_figures_of_the_block_share_one_size_class():
    html = _page("index.html")
    assert 'class="rr-frac rr-frac-bad"><span class="rr-frac-n">' in html
    assert 'class="rr-frac rr-frac-good"><span class="rr-frac-n">' in html


def test_method_cards_are_numbered_01_02_03():
    html = _page("index.html")
    assert re.findall(r'<article class="rr-protocol-cell"><p class="rr-card-n">(\d\d)</p>', html) == ["01", "02", "03"]


def test_no_page_makes_an_external_request():
    for name in PAGES:
        html = _page(name)
        assert not re.search(r"<(script|img|iframe|link)[^>]+(src|href)=\"https?:", html), name
        assert all(u.startswith('https://github.com/') for u in re.findall(r'href="(https://[^"]*)"', html)), name


def test_every_page_has_a_dark_scheme_stylesheet():
    css = (DOCS / "rr.css").read_text(encoding="utf-8")
    assert "color-scheme: dark" in css and "--rr-canvas: #0A0A0B" in css


def test_false_alarm_stat_counts_the_answered_controls_and_names_the_one_that_did_not_run():
    html = _page("index.html")
    stats = html[html.index('<dl class="rr-stats">'):]
    assert '<dd class="rr-stat-n">0/7</dd>' in stats and "0/8" not in stats and "1 did not run" in stats


def test_reviewer_is_said_to_have_caught_and_the_before_figure_is_neutral():
    html = _page("index.html")
    assert "promises the Kiro reviewer caught" in html and "reviewer guarded" not in html
    assert 'class="rr-frac rr-frac-plain"><span class="rr-frac-n">2/6' in html


def test_line_page_says_why_the_guard_hook_has_no_tile():
    html = _page("line.html")
    assert '<a href="guard.html">Guard Drill page</a> with attack probes' in html
