"""Review fixes of the Output_Scan rewrite (Requirement 27.8, 27.10, 27.12, 27.15). Pure: no process, no file."""

from __future__ import annotations

import hashlib

import pytest

from redrabbit.report import allow, layout, outdir, scan, shell
from redrabbit.report.allow import Privacy
from redrabbit.report.scan import Violation, violations
from redrabbit.report.shell import NavItem, Page
from redrabbit.report.text import h

NAV = (NavItem("index.html", "Index"), NavItem("map-1.html", "Map"))
PAGE = "map-1.html"
SCRIPT = "document.body.dataset.ready = 1;"
STRICT = Privacy(logins=frozenset({"alice", "bob"}))


@pytest.fixture(autouse=True)
def _strict_record():
    with allow.using(STRICT):
        yield


def _page(body: str, script: str | None = None) -> bytes:
    """A Page of the site; with ``script``, its CSP names the script's digest and the body holds it once."""
    text = shell.render(Page(PAGE, h("Title"), body), NAV, "")
    if script is not None:
        plain = '<meta http-equiv="Content-Security-Policy" content="' + shell.csp() + '">'
        assert text.count(plain) == 1 and text.count("</body>") == 1
        text = text.replace(plain, plain.replace(shell.csp(), shell.csp(script)))
        text = text.replace("</body>", "<script>" + script + "</script>\n</body>")
    return text.encode("utf-8")


def _files(page: bytes) -> dict[str, bytes]:
    return {
        "index.html": shell.render(Page("index.html", h("Index"), "<p>" + h("Hello") + "</p>"), NAV, "").encode("utf-8"),
        PAGE: page,
        shell.STYLESHEET_NAME: layout.stylesheet().encode("utf-8"),
    }


def _head_meta(meta: str, script: str | None = None) -> dict[str, bytes]:
    text = _page("<p>" + h("Hello") + "</p>", script).decode("utf-8")
    assert "</head>" in text
    return _files(text.replace("</head>", meta + "\n</head>", 1).encode("utf-8"))


def _found(files: dict[str, bytes], **kw) -> set[str]:
    return {v.construct for v in violations(files, **kw) if v.file == PAGE}


# ---------------------------------------------------------------------------
# Blocker 1: the 'sha256-...' exemption is for the real CSP element and the expected digest only
# ---------------------------------------------------------------------------


def test_the_real_csp_with_the_expected_digest_still_passes():
    files = _files(_page("<p>" + h("Hello") + "</p>", SCRIPT))
    assert shell.script_source(SCRIPT) in files[PAGE].decode("utf-8")
    assert violations(files, scripts={PAGE: SCRIPT}) == []


@pytest.mark.parametrize(
    "content, construct",
    [
        ("'sha256- marker@example.invalid '", "unlisted text"),
        ("'sha256-credit 5'", "credit figure"),
        ("'sha256-zqxwvj'", "unlisted text"),
        ("'sha256-x' marker&#64;example.invalid 'sha256-y'", "unlisted text"),
    ],
)
def test_a_sha256_string_in_another_meta_hides_nothing(content, construct):
    for meta in (f'<meta name="description" content="{content}">',
                 f'<meta property="og:title" content="{content}">'):
        assert construct in _found(_head_meta(meta)), meta


@pytest.mark.parametrize(
    "source, construct",
    [
        ("'sha256- marker@example.invalid '", "unlisted text"),
        ("'sha256-credit 5'", "credit figure"),
        ("'sha256-zqxwvj'", "unlisted text"),
    ],
)
def test_a_csp_source_other_than_the_expected_digest_is_read(source, construct):
    meta = f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src {source}">'
    assert construct in _found(_head_meta(meta))


def test_the_expected_digest_is_exempt_only_in_the_csp_element():
    # The same digest in a meta that is not the Content-Security-Policy element is read like any value.
    source = shell.script_source(SCRIPT)
    meta = f'<meta name="description" content="{source} marker@example.invalid">'
    assert "unlisted text" in _found(_head_meta(meta, SCRIPT), scripts={PAGE: SCRIPT})
    # Beside the expected digest, in the real element, a hidden address is still found.
    hidden = f'<meta http-equiv="Content-Security-Policy" content="script-src {source} \'sha256-a@example.invalid\'">'
    assert "unlisted text" in _found(_head_meta(hidden, SCRIPT), scripts={PAGE: SCRIPT})


# ---------------------------------------------------------------------------
# Blocker 3: the pinned call shapes and module names
# ---------------------------------------------------------------------------


def test_json_strings_takes_its_argument_by_the_keyword_value():
    assert list(scan._json_strings(value="x")) == ["x"]
    assert list(scan._json_strings(value=scan._Pairs([("k", ["v"])]))) == ["k", "v"]


def test_the_names_that_trunk_imported_stay_importable():
    assert scan.HOW_NAME == shell.HOW_NAME
    assert scan.SPOT_NAME == shell.SPOT_NAME
    assert scan.STYLESHEET_NAME == shell.STYLESHEET_NAME
    assert scan.NAME_RE is outdir.NAME_RE
    assert scan.check_base_url is shell.check_base_url
    assert scan.link is shell.link
    assert scan.readme_url is shell.readme_url
    assert scan.hashlib is hashlib


# ---------------------------------------------------------------------------
# Blocker 4: bogus declarations, unknown marked sections, expanding lower case
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet",
    [
        "<!ELEMENT x>",
        "<!x>",
        "<![foo[ x ]]>",
        "<![1[x]]>",
        "<![ foo [x]]>",
        "<![CDATA[x]]>",
        "<![x>",
        "<![ x >",
        "<p>ordinary</p><!x",
    ],
)
def test_a_bogus_declaration_or_marked_section_is_a_declaration(snippet):
    page = {PAGE: ("<!doctype html><p>ordinary</p>" + snippet).encode("utf-8")}
    assert "declaration" in _found(page)


@pytest.mark.parametrize(
    "pieces, declaration",
    [
        (("<p>ordinary</p><!", "-- ordinary --><p>ordinary</p>"), False),
        (("<!d", "octype html><p>ordinary</p>"), False),
        (("<!", "x><p>ordinary</p>"), True),
        (("<p>ordinary</p><![", "x>"), True),
    ],
)
def test_a_declaration_split_across_feeds_is_judged_once_it_is_whole(pieces, declaration):
    scanner = scan._PageScan(None, frozenset(), None, STRICT)
    for piece in pieces:
        scanner.feed(piece)
    scanner.close()
    assert ("declaration" in scanner.found) is declaration


@pytest.mark.parametrize("snippet", ["<![foo[ x ]]>", "<![1[x]]>", "<!ELEMENT x>"])
def test_the_page_scanner_reports_a_declaration_and_raises_nothing(snippet):
    scanner = scan._PageScan(None, frozenset(), None, STRICT)
    scanner.feed("<p>ordinary</p>" + snippet + "<p>ordinary</p>")
    scanner.close()
    assert "declaration" in scanner.found


def test_text_after_an_unknown_marked_section_is_still_read():
    page = {PAGE: b"<p>ordinary</p><![foo[ x ]]><p>alice@example.com</p>"}
    assert {"declaration", "unlisted text"} <= _found(page)


@pytest.mark.parametrize("snippet", ["<!-- ordinary -->", "<!doctype html>", "<!DOCTYPE  HTML >"])
def test_comments_and_the_doctype_are_no_declaration(snippet):
    assert violations({PAGE: (snippet + "<p>ordinary</p>").encode("utf-8")}) == []


def test_a_colour_call_after_an_expanding_lower_case_mapping_is_found():
    expanding = "\u0130" * 10  # each lowers to two code points
    assert len(expanding.lower()) == 20
    page = {PAGE: f'<p class="{expanding} rgb(1,2,3)">x</p>'.encode("utf-8")}
    assert "colour literal" in _found(page)
    styled = {PAGE: f"<style>/* {expanding} */ p {{ color: hsl(1,2%,3%</style>".encode("utf-8")}
    assert "colour literal" in _found(styled)


def test_the_violation_record_is_unchanged():
    assert str(Violation(PAGE, "declaration")) == PAGE + ": declaration"
