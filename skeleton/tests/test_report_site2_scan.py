"""The Output_Scan rules of site v2: the one Repo anchor per page and scripts by page name (Requirement 23.4, 23.5).

Pure: the scan reads bytes in memory. Runs under a strict Privacy_Record, as test_report_scan.py does.
"""

from __future__ import annotations

import pytest

from redrabbit.report import allow, layout, shell
from redrabbit.report.allow import Privacy
from redrabbit.report.scan import violations
from redrabbit.report.shell import NavItem, Page
from redrabbit.report.text import h

REPO_URL = "https://github.com/acme/red-rabbit"
NAV = (NavItem("index.html", "Play"), NavItem("line.html", "Line"))
SCRIPT = "(function(){var n=1;})();"
REPO_ANCHOR = '<a href="' + REPO_URL + '">' + h("Repo") + "</a>"


@pytest.fixture(autouse=True)
def _strict_record():
    with allow.using(Privacy(logins=frozenset({"alice"}))):
        yield


def _page(name: str, extra: str = "") -> bytes:
    body = "<h1>" + h("Play") + "</h1>\n<p>" + h("Hello") + "</p>" + extra
    return shell.render(Page(name, h("Title"), body), NAV, "").encode("utf-8")


def _files(index_extra: str = "", line_extra: str = "") -> dict[str, bytes]:
    return {
        "index.html": _page("index.html", index_extra),
        "line.html": _page("line.html", line_extra),
        shell.HOW_NAME: _page(shell.HOW_NAME),
        shell.STYLESHEET_NAME: layout.stylesheet().encode("utf-8"),
        ".nojekyll": b"",
    }


def _found(files: dict[str, bytes], name: str, **kw) -> set[str]:
    return {v.construct for v in violations(files, REPO_URL, **kw) if v.file == name}


def test_one_repo_anchor_per_page_is_allowed_only_on_a_v2_site():
    files = _files(index_extra=REPO_ANCHOR)
    assert _found(files, "index.html", repo_anchor=True) == set()
    assert _found(files, "index.html") != set()  # v1: the same anchor stays a violation


@pytest.mark.parametrize("extra", [
    REPO_ANCHOR + REPO_ANCHOR,  # a second copy
    '<a href="' + REPO_URL + '" rel="x">' + h("Repo") + "</a>",  # another attribute
    '<a href="' + REPO_URL + '/issues">' + h("Repo") + "</a>",  # another URL
    REPO_ANCHOR + "<p>" + h("see") + " " + REPO_URL + "</p>",  # the URL again as text
])
def test_every_other_absolute_url_stays_a_violation(extra):
    assert _found(_files(index_extra=extra), "index.html", repo_anchor=True) != set()


def test_a_script_is_allowed_only_on_its_page_and_only_byte_for_byte():
    tag = "<script>" + SCRIPT + "</script>"
    files = _files(index_extra=tag)
    assert _found(files, "index.html", scripts={"index.html": SCRIPT}) == set()
    assert "<script" in _found(files, "index.html")  # not named as a script page
    assert "<script" in _found(files, "index.html", scripts={"index.html": SCRIPT + " "})  # other bytes
    moved = _files(line_extra=tag)
    assert "<script" in _found(moved, "line.html", scripts={"index.html": SCRIPT})  # another page
    twice = _files(index_extra=tag + tag)
    assert "<script" in _found(twice, "index.html", scripts={"index.html": SCRIPT})
