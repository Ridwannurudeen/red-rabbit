"""The Output_Scan and the shell for Site v3 (Requirement 24.4, 24.10 and 24.19).

Pure: the scan reads bytes in memory, under a strict Privacy_Record, as test_report_site2_scan.py does.
"""

from __future__ import annotations

import pytest

from redrabbit.report import allow, layout2, linepage, shell
from redrabbit.report.logo import MARK_URL
from redrabbit.report.allow import Privacy
from redrabbit.report.scan import violations
from redrabbit.report.shell import NavItem, Page
from redrabbit.report.text import h

REPO_URL = "https://github.com/acme/red-rabbit"
NAV = (NavItem("index.html", "Play"), NavItem("line.html", "Line"), NavItem("how.html", "How it's made"))


@pytest.fixture(autouse=True)
def _strict_record():
    with allow.using(Privacy(logins=frozenset({"alice"}))):
        yield


def _page(name: str, body: str = "", script: str | None = None) -> bytes:
    page = Page(name, h("Title"), "<h1>" + h("Play") + "</h1>" + body, script=script)
    return shell.render_v2(page, NAV, REPO_URL, shell.footer_v2(h("Built from") + " 9")).encode("utf-8")


def _files(line_script: str | None = None, line_body: str = "") -> dict[str, bytes]:
    return {
        "index.html": _page("index.html"),
        "line.html": _page("line.html", line_body, line_script),
        "how.html": _page("how.html", '<p id="rebuild">' + h("Rebuild") + "</p>"),
        "rr.css": layout2.stylesheet((("cov-before", 140, 141),)).encode("utf-8"),
        ".nojekyll": b"",
    }


def _found(files, name, **kw):
    return {v.construct for v in violations(files, REPO_URL, repo_anchor=True, **kw) if v.file == name}


def test_the_line_page_is_a_script_page_and_its_script_passes_byte_for_byte():
    assert "line.html" in shell.SCRIPT_PAGES
    files = _files(linepage.LINE_SCRIPT)
    assert _found(files, "line.html", scripts={"line.html": linepage.LINE_SCRIPT}) == set()
    assert "<script" in _found(files, "line.html")  # not named by the build
    assert "<script" in _found(files, "line.html", scripts={"line.html": linepage.LINE_SCRIPT + ";"})


def test_the_csp_of_the_line_page_holds_the_hash_of_its_own_script_only():
    text = _files(linepage.LINE_SCRIPT)["line.html"].decode("utf-8")
    assert shell.script_source(linepage.LINE_SCRIPT) in text
    assert text.count("'sha256-") == 1
    assert "script-src" not in _files()["index.html"].decode("utf-8")


def test_a_v3_frame_has_a_skip_link_a_main_landmark_and_the_footer_links():
    text = _page("how.html").decode("utf-8")
    assert '<a class="rr-skip" href="how.html#main">' in text
    assert '<main id="main" class="rr-wrap">' in text
    assert '<a href="how.html#rebuild">' in text and "<footer" in text
    assert text.count("<h1>") == 1


def test_the_stylesheet_and_a_frame_pass_the_scan_with_no_external_request():
    files = _files(linepage.LINE_SCRIPT)
    found = {v for v in violations(files, REPO_URL, repo_anchor=True, scripts={"line.html": linepage.LINE_SCRIPT})}
    assert found == set(), found
    for name, data in files.items():
        lowered = data.decode("utf-8").replace(MARK_URL, "", 1).lower()  # the logo of the brand mark: a data: URI
        for forbidden in ("src=", "@import", "url(", "@font-face", "http://"):
            assert forbidden not in lowered, (name, forbidden)


@pytest.mark.parametrize("extra", [
    '<img alt="" src="x.png">',
    '<a href="https://example.com/">' + h("away") + "</a>",
    '<p style="color: red">' + h("x") + "</p>",
    '<button onclick="go()">' + h("x") + "</button>",
    '<span data-x="1">' + h("x") + "</span>",
    '<link rel="preload" href="font.woff2">',
])
def test_an_external_request_or_an_inline_handler_on_a_v3_page_is_a_violation(extra):
    assert _found(_files(line_body=extra), "line.html") != set()
