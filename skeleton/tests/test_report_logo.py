"""The Red Rabbit logo on the Site: the brand mark and the favicon.

The checks read the committed ``docs/`` (CI keeps it byte-equal to the builder output; the
``--check`` test of ``test_report_drill.py`` rebuilds it) and the pure render functions.
No test starts kiro-cli or contacts a network host.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import unquote

from redrabbit.report import layout2, logo, outdir, scan, shell

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
# sha256 of the owner-approved red-rabbit-mark.svg with its CRLF line ends turned to LF.
APPROVED_LF_SHA256 = "4266d7d5ae1beb97032526482dc659eb7a642f66790659c0e3d565677c530a1e"
PAGES = sorted(DOCS.glob("*.html"))


def _mark_rule(css: str) -> str:
    match = re.search(r"\n\.rr-mark \{\n(.*?)\n\}", css, re.S)
    assert match is not None, "rr.css holds no .rr-mark rule"
    return match.group(1)


def test_the_logo_is_the_approved_artwork() -> None:
    assert hashlib.sha256(logo.LOGO_BYTES).hexdigest() == APPROVED_LF_SHA256
    assert b"\r" not in logo.LOGO_BYTES
    assert unquote(logo.MARK_URL.removeprefix('url("data:image/svg+xml,').removesuffix('")')) == logo.LOGO_SVG


def test_every_generated_page_carries_the_favicon_link() -> None:
    assert {page.name for page in PAGES} == {
        "index.html", "line.html", "drill.html", "guard.html", "cachetools.html", "how.html"}
    for page in PAGES:
        head = page.read_text(encoding="utf-8").split("</head>", 1)[0]
        assert head.count(logo.FAVICON_LINK) == 1, page.name
        assert '<link rel="icon" type="image/svg+xml" href="favicon.svg">' in head, page.name
        assert "img-src 'self' data:" in head, page.name


def test_render_v2_writes_the_favicon_link_and_the_mark() -> None:
    page = shell.Page(name=shell.CACHETOOLS_NAME, title="t", body="<h1>t</h1>")
    markup = shell.render_v2(page, (shell.NavItem(shell.INDEX_NAME, "Play"),), None, None, None)
    head, body = markup.split("</head>", 1)
    assert logo.FAVICON_LINK in head
    assert '<span class="rr-mark" aria-hidden="true"></span>' in body


def test_favicon_svg_is_emitted_and_equals_the_logo() -> None:
    assert (DOCS / logo.FAVICON_NAME).read_bytes() == logo.LOGO_BYTES
    assert outdir.NAME_RE.fullmatch(logo.FAVICON_NAME)
    manifest = (DOCS / outdir.MANIFEST_NAME).read_text(encoding="utf-8")
    assert hashlib.sha256(logo.LOGO_BYTES).hexdigest() in manifest


def test_the_mark_uses_the_logo() -> None:
    for css in (layout2.stylesheet(), (DOCS / shell.STYLESHEET_NAME).read_text(encoding="utf-8")):
        rule = _mark_rule(css)
        assert "background-image: " + logo.MARK_URL + ";" in rule
        assert "var(--rr-bad)" not in rule and "outline" not in rule
        assert css.count(logo.MARK_URL) == 1


def test_the_scan_admits_the_exact_logo_only() -> None:
    page = shell.render_v2(shell.Page(name=shell.CACHETOOLS_NAME, title="t", body="<h1>t</h1>"),
                           (shell.NavItem(shell.CACHETOOLS_NAME, "cachetools"),), None, None, None)
    files = {
        shell.CACHETOOLS_NAME: page.encode("utf-8"),
        shell.STYLESHEET_NAME: layout2.stylesheet().encode("utf-8"),
        logo.FAVICON_NAME: logo.LOGO_BYTES,
    }
    assert scan.violations(files) == []
    altered = dict(files, **{logo.FAVICON_NAME: logo.LOGO_BYTES.replace(b"#ff4d4f", b"#00ff00", 1)})
    assert scan.violations(altered)
    second = dict(files, **{shell.STYLESHEET_NAME: files[shell.STYLESHEET_NAME] + b"\n.x { background-image: url(a); }\n"})
    assert scan.Violation(shell.STYLESHEET_NAME, "url(") in scan.violations(second)
    other_icon = page.replace(logo.FAVICON_LINK, '<link rel="icon" href="x.svg">')
    assert scan.Violation(shell.CACHETOOLS_NAME, "<link>") in scan.violations(dict(files, **{shell.CACHETOOLS_NAME: other_icon.encode("utf-8")}))
