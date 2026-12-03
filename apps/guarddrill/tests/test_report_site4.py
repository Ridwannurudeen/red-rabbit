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
