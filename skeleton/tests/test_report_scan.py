"""The Output_Scan of the report (task 1.4). Pure: no process, no file, no network."""

from __future__ import annotations

import importlib

import pytest

from _report_support import parse_page
from redrabbit.report import layout, scan, shell
from redrabbit.report.scan import Violation, violations
from redrabbit.report.shell import NavItem, Page
from redrabbit.report.text import h

NAV = (NavItem("index.html", "Index"), NavItem("map-1.html", "Map"))
REPO_URL = "https://github.com/acme/red-rabbit"
README = REPO_URL + "/blob/main/README.md"
PAGE = "map-1.html"
HOW = shell.HOW_NAME
CSS = shell.STYLESHEET_NAME


def _page(name: str = PAGE, body: str | None = None, script: str | None = None, base_url: str = "") -> bytes:
    body = body if body is not None else "<h1>" + h("Promise map") + "</h1>\n<p>" + h("Hello") + "</p>"
    return shell.render(Page(name, h("Title"), body, script), NAV, base_url).encode("utf-8")


def good_files(base_url: str = "") -> dict[str, bytes]:
    return {
        "index.html": _page("index.html", base_url=base_url),
        PAGE: _page(base_url=base_url),
        HOW: _page(HOW, base_url=base_url),
        CSS: layout.stylesheet().encode("utf-8"),
        ".nojekyll": b"",
    }


def _plant(snippet: str, name: str = PAGE) -> dict[str, bytes]:
    """A copy of the good files with ``snippet`` added to the body of ``name``."""
    files = dict(good_files())
    text = files[name].decode("utf-8")
    assert "</main>" in text
    files[name] = text.replace("</main>", snippet + "\n</main>", 1).encode("utf-8")
    return files


def _constructs(files: dict[str, bytes], file: str, **kw) -> set[str]:
    return {v.construct for v in violations(files, **kw) if v.file == file}


# ---------------------------------------------------------------------------
# A good file passes
# ---------------------------------------------------------------------------


def test_good_files_pass():
    assert violations(good_files()) == []


def test_good_files_with_a_base_url_pass():
    assert violations(good_files("/red-rabbit/")) == []


def test_escaped_record_text_passes_and_is_not_a_violation():
    body = "<h1>T</h1>\n<p>" + h("see /opt/alice/x, C:\\Users\\bob\\x, a@b.example, 3 credits used, https://x.example/") + "</p>"
    files = dict(good_files())
    files[PAGE] = _page(body=body)
    assert violations(files) == []


def test_violation_names_file_and_construct():
    found = violations(_plant("<iframe></iframe>"))
    assert found == [Violation(PAGE, "<iframe>")]
    assert str(found[0]) == PAGE + ": <iframe>"


def test_result_is_sorted_and_deterministic():
    files = _plant("<iframe></iframe><img>")
    first = violations(files)
    assert first == violations(files)
    assert first == sorted(first, key=lambda v: (v.file, v.construct))


# ---------------------------------------------------------------------------
# Each construct planted in a copy of a good file is reported by name
# ---------------------------------------------------------------------------

PLANTS = [
    ("<script>alert(1)</script>", "<script"),
    ('<a href="http://x.example/">x</a>', "http://"),
    ('<a href="https://x.example/">x</a>', "https://"),
    ("<p>file:///C:/x</p>", "file://"),
    ("<p>file:///C:/x</p>", "file_url"),
    ("<p>C:\\Users\\bob\\x</p>", "win_drive"),
    ("<p>D:/work/x</p>", "win_drive"),
    ('<a href="C:\\x\\y">x</a>', "win_drive"),
    ("<p>\\\\host\\share\\x</p>", "unc"),
    ("<p>/opt/alice/project</p>", "posix_abs"),
    ("<p>x /usr/bin/env</p>", "posix_abs"),
    ("<p>~/x</p>", "tilde"),
    ("<p>~bob/x</p>", "tilde"),
    ("<p>a@b.example</p>", "email"),
    ("<p>Credits (1 of 2 covered)</p>", "credits_plan"),
    ("<p>CREDITS  (1 OF 2)</p>", "credits_plan"),
    ("<p>xa:/b</p>", "posix_abs"),
    ("<p>cwd:/tmp</p>", "posix_abs"),
    ("<p>0.49/4000 credits used</p>", "credits_ratio_used"),
    ("<p>3 Credits Used</p>", "credits_used"),
    ("<p>1 of 2 credits</p>", "credits_of"),
    ("<p>credits: 5</p>", "credits_colon"),
    ('<a href="javascript:x">x</a>', "javascript:"),
    ("<p>JavaScript:x</p>", "javascript:"),
    ("<iframe></iframe>", "<iframe>"),
    ("<object></object>", "<object>"),
    ("<embed>", "<embed>"),
    ('<img src="x.png">', "<img>"),
    ("<form></form>", "<form>"),
    ('<base href="x/">', "<base>"),
    ('<meta http-equiv="refresh" content="0">', "meta http-equiv=refresh"),
    ('<link rel="icon" href="x.png">', "<link>"),
    ('<link rel="stylesheet" href="other.css">', "<link>"),
    ('<p onclick="x()">t</p>', "on...= attribute"),
    ('<p onmouseover=x>t</p>', "on...= attribute"),
    ('<p style="color: red">t</p>', "style= attribute"),
    ('<p data-x="1">t</p>', "data-* attribute"),
    ('<p color="#ff0000">t</p>', "colour literal"),
    ('<p color="rgb(1, 2, 3)">t</p>', "colour literal"),
    ("<style>p { color: #abc }</style>", "colour literal"),
]


@pytest.mark.parametrize("snippet,construct", PLANTS)
def test_planted_construct_is_reported_by_name(snippet, construct):
    assert construct in _constructs(_plant(snippet), PAGE)


@pytest.mark.parametrize("snippet,construct", PLANTS)
def test_planted_construct_is_reported_in_the_right_file_only(snippet, construct):
    files = _plant(snippet)
    assert {v.file for v in violations(files)} == {PAGE}


def test_each_planted_script_is_a_violation_whatever_its_text():
    for script in ("var a = 1;", "", "x"):
        files = dict(good_files())
        files["spot.html"] = _page("spot.html", script=script or "x")
        assert "<script" in _constructs(files, "spot.html")


def test_script_on_the_spot_page_is_a_violation_while_no_spot_script_exists():
    files = dict(good_files())
    files["spot.html"] = _page("spot.html", script="var a = 1;")
    assert Violation("spot.html", "<script") in violations(files)


@pytest.mark.parametrize("construct", ["attr(", "@import", "@font-face", "url("])
def test_stylesheet_constructs_are_reported(construct):
    files = dict(good_files())
    files[CSS] = files[CSS] + ("\na { b: " + construct + "x) }\n").encode("utf-8")
    assert construct in _constructs(files, CSS)


def test_http_in_the_stylesheet_is_reported():
    files = dict(good_files())
    files[CSS] = files[CSS] + b"\n/* https://x.example/ */\n"
    assert "https://" in _constructs(files, CSS)


@pytest.mark.parametrize("name", [PAGE, CSS, "rr-site.json"])
def test_byte_order_mark_is_reported_in_any_file(name):
    files = dict(good_files())
    files["rr-site.json"] = b"{}\n"
    files[name] = b"\xef\xbb\xbf" + files[name]
    assert "byte order mark" in _constructs(files, name)


@pytest.mark.parametrize("name", [PAGE, CSS, "rr-site.json"])
def test_carriage_return_is_reported_in_any_file(name):
    files = dict(good_files())
    files["rr-site.json"] = b"{}\n"
    files[name] = files[name].replace(b"\n", b"\r\n")
    assert "carriage return" in _constructs(files, name)


def test_invalid_utf8_is_reported():
    files = dict(good_files())
    files[PAGE] = files[PAGE] + b"\xff"
    assert "invalid utf-8" in _constructs(files, PAGE)


# ---------------------------------------------------------------------------
# What is read where
# ---------------------------------------------------------------------------


def test_a_sanctioned_site_link_is_exempt_and_any_other_href_is_read():
    # A link of the site (the Base_Url and a page that the site holds) is a fixed href, not text.
    assert violations(good_files("/red-rabbit/")) == []
    # Any other href is an attribute value like any other, and its private text is reported.
    assert "posix_abs" in _constructs(_plant('<a href="/opt/alice/x">x</a>'), PAGE)


def test_posix_path_in_the_stylesheet_is_reported():
    # Requirement 14.5 and 15.8: every generated file, not only the text nodes of a Page.
    files = dict(good_files())
    files[CSS] = files[CSS] + b"\n/* /opt/alice/project */\n"
    assert "posix_abs" in _constructs(files, CSS)


@pytest.mark.parametrize(
    "comment, construct",
    [("a@b.example", "email"), ("~/x", "tilde"), ("3 credits used", "credits_used"), ("x </home/a/b", "posix_abs")],
)
def test_private_text_in_the_stylesheet_is_reported(comment, construct):
    files = dict(good_files())
    files[CSS] = files[CSS] + ("\n/* " + comment + " */\n").encode("utf-8")
    assert construct in _constructs(files, CSS)


def test_the_real_stylesheet_and_an_empty_marker_pass():
    files = dict(good_files())
    assert violations({CSS: files[CSS], ".nojekyll": b""}) == []


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): the manifest is read as JSON, string by string
# ---------------------------------------------------------------------------

MANIFEST_NAME = "rr-site.json"


def _manifest_bytes(location: str = "records/drill-record.json", raw: str | None = None) -> bytes:
    if raw is not None:
        return raw.encode("utf-8")
    import json

    document = {
        "files": [{"bytes": 0, "name": ".nojekyll", "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}],
        "format": "rr-site/1",
        "sources": [{"kind": "drill", "location": location, "run_id": "a" * 12, "sha256": "a" * 64}],
    }
    return (json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def test_a_good_manifest_passes():
    assert violations({MANIFEST_NAME: _manifest_bytes()}) == []
    assert violations({MANIFEST_NAME: _manifest_bytes("held outside the repository")}) == []


@pytest.mark.parametrize(
    "location, construct",
    [
        ("marker@example.invalid/drill.json", "email"),
        ("/home/alice/drill.json", "posix_abs"),
        ("C:\\Users\\alice\\drill.json", "win_drive"),
        ("~bob/drill.json", "tilde"),
        ("records/3 credits used/x.json", "credits_used"),
        ("records/https://evil.example/x", "https://"),
        ("records/javascript:x", "javascript:"),
        ("<script>x</script>", "<script"),
    ],
)
def test_private_text_in_a_manifest_string_is_reported(location, construct):
    assert construct in _constructs({MANIFEST_NAME: _manifest_bytes(location)}, MANIFEST_NAME)


@pytest.mark.parametrize(
    "escaped, construct",
    [
        ("marker\\u0040example.invalid", "email"),  # @ written as a JSON escape
        ("\\/home\\/alice\\/x", "posix_abs"),  # / written as \/
        ("C:\\\\Users\\\\alice", "win_drive"),  # \ written as \\
        ("\\u003cscript>x", "<script"),  # < written as a JSON escape
        ("https:\\/\\/evil.example", "https://"),
    ],
)
def test_a_json_escape_cannot_hide_a_construct_from_the_scan(escaped, construct):
    raw = (
        '{"files": [], "format": "rr-site/1", "sources": [{"kind": "drill", "location": "'
        + escaped + '", "run_id": "aaaaaaaaaaaa", "sha256": "' + "a" * 64 + '"}]}\n'
    )
    assert construct in _constructs({MANIFEST_NAME: _manifest_bytes(raw=raw)}, MANIFEST_NAME)


def test_private_text_in_a_manifest_key_is_reported():
    raw = '{"files": [], "format": "rr-site/1", "sources": [], "a@b.example": 1}\n'
    assert "email" in _constructs({MANIFEST_NAME: _manifest_bytes(raw=raw)}, MANIFEST_NAME)


@pytest.mark.parametrize("raw", ["not json\n", "{\n", '{"a": 1} {"b": 2}\n'])
def test_a_manifest_that_is_not_json_is_reported(raw):
    assert "invalid json" in _constructs({MANIFEST_NAME: _manifest_bytes(raw=raw)}, MANIFEST_NAME)


def test_the_readme_url_is_no_exception_in_the_manifest():
    found = _constructs({MANIFEST_NAME: _manifest_bytes("records/" + README)}, MANIFEST_NAME, repo_url=REPO_URL)
    assert "https://" in found


def test_a_backslash_that_json_doubles_is_not_read_as_a_unc_path():
    # records/a\b\c.json is written a\\b\\c.json in JSON; the decoded value is no UNC path.
    assert violations({MANIFEST_NAME: _manifest_bytes("records/a\\b\\c.json")}) == []
    assert "unc" in _constructs({MANIFEST_NAME: _manifest_bytes("\\\\host\\share\\x.json")}, MANIFEST_NAME)


def test_a_manifest_that_does_not_parse_is_read_as_raw_text_for_private_text():
    found = _constructs({MANIFEST_NAME: _manifest_bytes(raw='{"a": "C:\\Users\\alice" ')}, MANIFEST_NAME)
    assert {"invalid json", "win_drive"} <= found


def test_windows_path_counts_in_a_stylesheet_too():
    files = dict(good_files())
    files[CSS] = files[CSS] + b"\n/* C:\\Users\\bob\\x */\n"
    assert "win_drive" in _constructs(files, CSS)


def test_unescaped_entities_of_text_are_read():
    assert "email" in _constructs(_plant("<p>a&#64;b.example</p>"), PAGE)


def test_a_word_a_colon_and_plain_text_are_not_violations():
    snippet = "<p>credits and http and a:b and and/or and ratio 1/2 and #1</p>"
    assert violations(_plant(snippet)) == []


# ---------------------------------------------------------------------------
# The Repo_Url exception
# ---------------------------------------------------------------------------

README_LINK = '<a href="' + README + '">README</a>'


def test_repo_url_readme_link_is_allowed_once_on_how_html():
    assert violations(_plant(README_LINK, HOW), repo_url=REPO_URL) == []


def test_repo_url_readme_link_is_a_violation_without_repo_url():
    assert "https://" in _constructs(_plant(README_LINK, HOW), HOW)


@pytest.mark.parametrize("name", [PAGE, "index.html"])
def test_repo_url_readme_link_is_refused_on_any_other_page(name):
    files = _plant(README_LINK, name)
    assert "https://" in _constructs(files, name, repo_url=REPO_URL)
    assert violations(files, repo_url=REPO_URL) == [Violation(name, "https://")]


def test_a_second_readme_link_on_how_html_is_a_violation():
    files = _plant(README_LINK + README_LINK, HOW)
    assert "https://" in _constructs(files, HOW, repo_url=REPO_URL)


def test_readme_link_on_how_html_and_on_another_page_reports_only_the_other_page():
    files = _plant(README_LINK, PAGE)
    files[HOW] = _plant(README_LINK, HOW)[HOW]
    assert violations(files, repo_url=REPO_URL) == [Violation(PAGE, "https://")]


def test_another_url_is_a_violation_even_with_a_repo_url():
    other = '<a href="https://github.com/acme/other/blob/main/README.md">x</a>'
    assert "https://" in _constructs(_plant(other, HOW), HOW, repo_url=REPO_URL)


def test_exception_is_the_exact_href_only():
    assert "https://" in _constructs(_plant("<p>" + README + "</p>", HOW), HOW, repo_url=REPO_URL)
    assert "https://" in _constructs(_plant('<a href="' + README + 'x">x</a>', HOW), HOW, repo_url=REPO_URL)
    both = README_LINK + '<a href="https://evil.example/">x</a>'
    assert "https://" in _constructs(_plant(both, HOW), HOW, repo_url=REPO_URL)


def test_readme_text_next_to_the_one_anchor_is_a_violation():
    files = _plant("<p>" + README + "</p>" + README_LINK, HOW)
    assert "https://" in _constructs(files, HOW, repo_url=REPO_URL)
    files = _plant(README_LINK + "<p>" + README + "</p>", HOW)
    assert "https://" in _constructs(files, HOW, repo_url=REPO_URL)


def test_readme_anchor_with_extra_attributes_is_not_the_exact_anchor():
    for tag in (
        '<a href="' + README + '" target="_blank">x</a>',
        '<a class="x" href="' + README + '">x</a>',
        '<a href="' + README + '" href="' + README + '">x</a>',
    ):
        assert "https://" in _constructs(_plant(tag, HOW), HOW, repo_url=REPO_URL)


def test_readme_url_in_another_element_is_not_the_anchor():
    for tag in ('<div href="' + README + '">x</div>', '<link rel="stylesheet" href="' + README + '">'):
        assert "https://" in _constructs(_plant(tag, HOW), HOW, repo_url=REPO_URL)


def test_an_encoded_url_in_an_attribute_is_read_as_the_url_it_is():
    for tag in (
        '<a href="https&#58;//evil.example/">x</a>',
        '<a href="&#104;ttps://evil.example/">x</a>',
        '<a href="java&#115;cript:x">x</a>',
        '<a href="java&Tab;script:x">x</a>',
    ):
        found = _constructs(_plant(tag), PAGE)
        assert found & {"https://", "javascript:"}, tag


def test_encoded_readme_anchor_does_not_hide_a_second_url():
    encoded = '<a href="https&#58;//github.com/acme/red-rabbit/blob/main/README.md">x</a>'
    files = _plant(encoded + '<a href="https://evil.example/">x</a>', HOW)
    assert "https://" in _constructs(files, HOW, repo_url=REPO_URL)


@pytest.mark.parametrize(
    "bad",
    ["http://github.com/acme/red-rabbit", "https://github.com/acme", "https://evil.example/a/b", "", REPO_URL + "/"],
)
def test_an_invalid_repo_url_allows_nothing(bad):
    assert "https://" in _constructs(_plant(README_LINK, HOW), HOW, repo_url=bad)


# ---------------------------------------------------------------------------
# Tags are read by a tokenizer: ``>`` inside a quoted attribute is not a tag end
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snippet,construct",
    [
        ("<p title='Value > 2' data-label='Count'>t</p>", "data-* attribute"),
        ('<p title="a > b" data-label="Count">t</p>', "data-* attribute"),
        ("<p title='a > b' onclick='x()'>t</p>", "on...= attribute"),
        ("<p title='>' style='color: red'>t</p>", "style= attribute"),
        ("<p title='x>y'><img src=a>t</p>", "<img>"),
        ("<a title='>' href='https://evil.example/'>x</a>", "https://"),
        ("<p title='>'><iframe></iframe></p>", "<iframe>"),
        ('<p title="a>b" data-x=1>t</p>', "data-* attribute"),
        ("<p title='a'data-x=1>t</p>", "data-* attribute"),
        ("<p/data-x=1>t</p>", "data-* attribute"),
        ("<P DATA-X=1>t</P>", "data-* attribute"),
        ("<P ONCLICK=x()>t</P>", "on...= attribute"),
        ("<IFRAME></IFRAME>", "<iframe>"),
        ("<p color='> #ff0000'>t</p>", "colour literal"),
        ("<meta http-equiv='Refresh' content='0'>", "meta http-equiv=refresh"),
        ("<meta http-equiv=' refresh;url=x'>", "meta http-equiv=refresh"),
    ],
)
def test_quoted_greater_than_does_not_hide_a_forbidden_construct(snippet, construct):
    assert construct in _constructs(_plant(snippet), PAGE)


def test_text_after_a_quoted_greater_than_is_not_read_as_a_text_node_early():
    # The tokenizer keeps `> y` inside the quoted attribute: harmless text gives no violation, and
    # the element's only text node is `t`.
    assert violations(_plant("<p title='x > y'>t</p>")) == []
    parsed = parse_page("<p title='x > y'>t</p>")
    assert parsed.text_nodes == ["t"] and parsed.tags("p")[0].attrs == {"title": "x > y"}
    # A real text node is still read.
    assert "posix_abs" in _constructs(_plant("<p title='x > y'>/opt/alice</p>"), PAGE)
    # And so is the attribute value itself (Requirement 15.8).
    assert "posix_abs" in _constructs(_plant("<p title='x > /opt/alice'>t</p>"), PAGE)


def test_private_text_in_a_comment_or_unclosed_tag_is_read():
    assert "email" in _constructs(_plant("<!-- a@b.example -->"), PAGE)
    assert "email" in _constructs(_plant("<p>a@b.example"), PAGE)


def test_markup_declarations_other_than_the_doctype_are_violations():
    assert "declaration" in _constructs(_plant("<![CDATA[x]]>"), PAGE)
    assert "processing instruction" in _constructs(_plant("<?php x ?>"), PAGE)
    assert "declaration" not in _constructs(good_files(), PAGE)


def test_style_body_is_read_for_colour_and_private_text():
    assert "colour literal" in _constructs(_plant("<style>p { color: #abc }</style>"), PAGE)
    assert "email" in _constructs(_plant("<style>/* a@b.example */</style>"), PAGE)


@pytest.mark.parametrize("value", ["#106;", "#abc", "#ff0000", "rgb(1, 2, 3)"])
def test_a_colour_literal_in_a_non_colour_attribute_is_not_a_violation(value):
    # An aria-label or title may hold a hash or a colour word as ordinary text; only style-,
    # fill- and color-like attributes declare a colour.
    snippet = f'<span aria-label="{value}">x</span>'
    assert violations({PAGE: snippet.encode("utf-8")}) == []
    assert violations({PAGE: f'<span title="{value}">x</span>'.encode("utf-8")}) == []


@pytest.mark.parametrize("attr", ["style", "color", "fill", "bgcolor", "colour", "border-color", "stop-color"])
def test_a_colour_literal_in_a_colour_attribute_is_still_a_violation(attr):
    assert "colour literal" in _constructs(_plant(f'<p {attr}="#abc">t</p>'), PAGE)



# ---------------------------------------------------------------------------
# The stylesheet link and the Base_Url: what the shell renders, the scan accepts
# ---------------------------------------------------------------------------

BASE_URLS = ["", "/", "/red-rabbit/", "/a/b/", "/a//b/", "/~user/", "/a.b_c-d/"]


@pytest.mark.parametrize("base_url", BASE_URLS)
def test_render_and_scan_agree_for_every_valid_base_url(base_url):
    files = good_files(base_url)
    assert violations(files) == []
    assert ('href="' + base_url + 'rr.css"') in files[PAGE].decode("utf-8")


@pytest.mark.parametrize("base_url", ["//", "///", "//evil.example/", "//evil.example/x/", "https://evil.example/", "/a b/", "a/"])
def test_a_base_url_that_is_not_local_never_reaches_a_page(base_url):
    with pytest.raises(ValueError):
        _page(base_url=base_url)


@pytest.mark.parametrize(
    "href",
    [
        "//evil.example/rr.css",
        "//rr.css",
        "https://evil.example/rr.css",
        "http://x/rr.css",
        "evil/rr.css",
        "/a b/rr.css",
        "/rr.css?x=1",
        "/rr.css#x",
        "rr.css/",
        "/other.css",
        "x/y/rr.css",
        "",
    ],
)
def test_a_stylesheet_link_that_is_not_a_local_prefix_is_a_violation(href):
    files = dict(good_files())
    text = files[PAGE].decode("utf-8")
    assert '<link rel="stylesheet" href="rr.css">' in text
    files[PAGE] = text.replace('href="rr.css"', 'href="' + href + '"', 1).encode("utf-8")
    assert "<link>" in _constructs(files, PAGE)


@pytest.mark.parametrize(
    "tag",
    [
        '<link rel="stylesheet" href="rr.css" media="print">',
        '<link rel="stylesheet" href="rr.css" href="x.css">',
        '<link rel="stylesheet" href="rr.css" data-x="1">',
        '<link rel="preload" href="rr.css">',
        '<link href="rr.css">',
        '<link rel="stylesheet">',
    ],
)
def test_a_link_with_other_attributes_is_a_violation(tag):
    assert "<link>" in _constructs(_plant(tag), PAGE)


def test_the_one_stylesheet_link_in_either_attribute_order_is_not_a_violation():
    assert violations(_plant('<link href="rr.css" rel="stylesheet">')) == []


# ---------------------------------------------------------------------------
# The spot script
# ---------------------------------------------------------------------------


def _spot_script() -> str | None:
    try:
        module = importlib.import_module("redrabbit.report.spotpage")
    except ImportError:
        return None
    return getattr(module, "SPOT_SCRIPT", None)


def test_scan_does_not_define_a_spot_script():
    assert not hasattr(scan, "SPOT_SCRIPT")
    assert not hasattr(shell, "SPOT_SCRIPT")


def test_spot_script_constant_is_small_and_free_of_forbidden_calls():
    script = _spot_script()
    if script is None:
        pytest.skip("spot page not built")
    for word in ("fetch", "XMLHttpRequest", "eval", "innerHTML", "document.write", "location", "http"):
        assert word not in script
    assert len(script.encode("utf-8")) <= 1000


def test_scan_module_is_utf8_without_bom_and_lf():
    raw = open(scan.__file__, "rb").read()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw


def test_credits_acknowledgements_is_ordinary_text():
    assert violations(_plant("<p>Credits (Acknowledgements)</p>")) == []


@pytest.mark.parametrize("name", [CSS, "rr-site.json"])
def test_raw_script_is_reported_in_every_generated_file(name):
    files = dict(good_files())
    files[name] = files.get(name, b"{}\n") + b"\n/* <script */\n"
    assert "<script" in _constructs(files, name)
    assert {v.file for v in violations(files)} == {name}


# ---------------------------------------------------------------------------
# Final fix: decoded text and attribute values are read for every private pattern
# ---------------------------------------------------------------------------


def _plant_in(files: dict[str, bytes], snippet: str, name: str = PAGE) -> dict[str, bytes]:
    """A copy of ``files`` with ``snippet`` added to the body of ``name``."""
    out = dict(files)
    text = out[name].decode("utf-8")
    out[name] = text.replace("</main>", snippet + "\n</main>", 1).encode("utf-8")
    return out


@pytest.mark.parametrize(
    "snippet, construct",
    [
        ('<p title="marker@example.invalid">ordinary</p>', "email"),
        ('<p title="/home/alice/private.txt">ordinary</p>', "posix_abs"),
        ('<p title="3 credits used">ordinary</p>', "credits_used"),
        ("<p>&#67;:\\Users\\alice\\private.txt</p>", "win_drive"),
        ("<p>&#92;&#92;host&#92;share&#92;alice.txt</p>", "unc"),
    ],
)
def test_the_reported_counterexamples_are_violations(snippet, construct):
    files = _plant(snippet)
    assert construct in _constructs(files, PAGE)
    assert {v.file for v in violations(files)} == {PAGE}


@pytest.mark.parametrize(
    "snippet, construct",
    [
        ('<p title="&#67;:\\Users\\alice\\x">t</p>', "win_drive"),
        ('<p title="&#92;&#92;host&#92;share&#92;x">t</p>', "unc"),
        ('<p title="marker&#64;example.invalid">t</p>', "email"),
        ('<p title="&#47;home&#47;alice&#47;x">t</p>', "posix_abs"),
        ('<p title="&#126;/x">t</p>', "tilde"),
        ('<p title="file&#58;///C:/x">t</p>', "file_url"),
        ('<p title="Credits (1 of 2)">t</p>', "credits_plan"),
        ('<p title="0.49/4000 credits used">t</p>', "credits_ratio_used"),
        ('<p title="credits: 5">t</p>', "credits_colon"),
        ('<p class="x" aria-label="see ~bob/x">t</p>', "tilde"),
        ("<p>&#x43;&#x3a;&#x5c;Users</p>", "win_drive"),
        ("<p>a&#64;b.example</p>", "email"),
        ("<p>&#102;ile:///C:/x</p>", "file_url"),
    ],
)
def test_an_encoded_or_attribute_private_construct_is_a_violation(snippet, construct):
    assert construct in _constructs(_plant(snippet), PAGE)


def test_private_text_in_a_comment_and_a_style_body_is_read_with_every_pattern():
    assert "win_drive" in _constructs(_plant("<!-- C:\\Users\\alice\\x -->"), PAGE)
    assert "unc" in _constructs(_plant("<style>/* \\\\host\\share\\x */</style>"), PAGE)
    assert "posix_abs" in _constructs(_plant("<style>/* /home/alice/x */</style>"), PAGE)


@pytest.mark.parametrize(
    "snippet, construct",
    [
        ("<p>https:/\u200b/<code>/</code>home/alice</p>", "posix_abs"),
        ("<p>/<code>home/alice</code></p>", "posix_abs"),
        ("<p>C:<code>\\Users\\alice</code></p>", "win_drive"),
        ("<p>alice<code>@example.com</code></p>", "email"),
    ],
)
def test_private_text_split_across_inline_elements_is_reported(snippet, construct):
    assert construct in _constructs(_plant(snippet), PAGE)


@pytest.mark.parametrize(
    "snippet, construct",
    [
        ("<p>&#47;<code>home&#47;alice</code></p>", "posix_abs"),
        ("<p>&#67;<code>&#58;&#92;Users&#92;alice</code></p>", "win_drive"),
        ("<p>&#92;<code>&#92;host&#92;share&#92;alice</code></p>", "unc"),
        ("<p>file<code>:</code>///C:/x</p>", "file_url"),
        ("<p>~<code>alice/x</code></p>", "tilde"),
        ("<p>alice<code>&#64;example.com</code></p>", "email"),
        ("<p>Credits <code>(1 of 2)</code></p>", "credits_plan"),
        ("<p>3/<code>4 credits used</code></p>", "credits_ratio_used"),
        ("<p>3 <strong>credits</strong> used</p>", "credits_used"),
        ("<p>3<code> of </code>4 credits</p>", "credits_of"),
        ("<p>credits<code>:</code> 5</p>", "credits_colon"),
        ("<p>https<code>:</code>//example.com</p>", "https://"),
        ("<p>http<code>:</code>//example.com</p>", "http://"),
        ("<p>file<code>:</code>//example.com</p>", "file://"),
        ("<p>java<code>script</code>:x</p>", "javascript:"),
        ("<p>alice<!-- hidden -->@example.com</p>", "email"),
        ("<p>alice<style>hidden text</style>@example.com</p>", "email"),
        ("<p>alice<script>hidden text</script>@example.com</p>", "email"),
    ],
)
def test_decoded_visible_inline_text_is_scanned(snippet, construct):
    assert construct in _constructs(_plant(snippet), PAGE)


@pytest.mark.parametrize(
    "snippet",
    [
        "<p>alice<code>@example.com</code>",
        "<p>ordinary</p>alice<code>@example.com</code>",
        "alice<code>@example.com",
        "alice<code>@example.com</code><p>ordinary",
    ],
)
def test_inline_text_is_scanned_at_block_boundaries_and_end_of_input(snippet):
    assert violations({PAGE: snippet.encode("utf-8")}) == [Violation(PAGE, "email")]


def test_entities_split_across_parser_feeds_are_decoded_once_and_scanned():
    scanner = scan._PageScan(None, frozenset(), None)
    for fragment in ("<p>ali", "ce<code>&#6", "4;example.com", "</code>"):
        scanner.feed(fragment)
    scanner.close()
    assert scanner.found == {"email"}
    assert violations({PAGE: b"<p>alice<code>&amp;#64;example.com</code></p>"}) == []


@pytest.mark.parametrize(
    "tag",
    [
        "p", "td", "th", "li", "dd", "dt", "blockquote", "pre", "summary",
        "h1", "h2", "h3", "h4", "h5", "h6", "div", "section", "article", "aside",
        "main", "nav", "header", "footer", "table", "tbody", "tr", "caption", "ul", "ol", "dl",
    ],
)
def test_visible_text_does_not_join_independent_blocks(tag):
    snippet = f"<{tag}>alice</{tag}><{tag}>@example.com</{tag}>"
    assert violations({PAGE: snippet.encode("utf-8")}) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "<div>alice<p>ordinary</p>@example.com</div>",
        "<p>alice<p>@example.com",
        "<p>alice<p/><code>@example.com</code></p>",
        "<p>alice<br>@example.com</p>",
        "<p>alice<hr>@example.com</p>",
        "<p>alice <code>@example.com</code></p>",
        "<p>alice<code>&nbsp;@example.com</code></p>",
        "<p>alice<style>@example.com</style></p>",
        "<p>alice<!-- @example.com --></p>",
    ],
)
def test_block_boundaries_spaces_and_hidden_text_cannot_create_an_address(snippet):
    assert violations({PAGE: snippet.encode("utf-8")}) == []


def test_script_data_is_checked_without_joining_it_to_visible_text():
    assert violations({PAGE: b"<p>alice<script>@example.com</script></p>"}) == [Violation(PAGE, "<script")]
    assert violations({PAGE: b"<script>alice@example.com</script>"}) == [
        Violation(PAGE, "<script"), Violation(PAGE, "email"),
    ]


@pytest.mark.parametrize("shape", ["nested", "inline", "blocks"])
def test_200k_html_scans_only_linear_total_visible_text(monkeypatch, shape):
    ending = "<p>alice<code>@example.com</code></p>"
    remaining = 200_000 - len(ending)
    if shape == "nested":
        depth = remaining // 22
        body = "<div>" * depth + "a" * (remaining - depth * 11) + "</div>" * depth
    else:
        unit = "<span>a</span>" if shape == "inline" else "<p>a</p>"
        body = unit * (remaining // len(unit)) + "a" * (remaining % len(unit))
    snippet = body + ending
    assert len(snippet) == 200_000
    private_size = 0
    url_size = 0
    real_private = scan._private
    real_urls = scan._url_constructs

    def bounded_private(text, names=scan._PRIVATE_NAMES):
        nonlocal private_size
        private_size += len(text)
        assert private_size <= 3 * len(snippet)
        return real_private(text, names)

    def bounded_urls(value, *, attribute):
        nonlocal url_size
        url_size += len(value)
        assert url_size <= 2 * len(snippet)
        return real_urls(value, attribute=attribute)

    monkeypatch.setattr(scan, "_private", bounded_private)
    monkeypatch.setattr(scan, "_url_constructs", bounded_urls)
    assert violations({PAGE: snippet.encode("utf-8")}) == [Violation(PAGE, "email")]


BASE = "/red-rabbit/"


def test_exact_generated_links_with_the_site_prefix_are_exempt():
    files = good_files(BASE)
    assert violations(files) == []
    same_prefix = _plant_in(files, '<a href="/red-rabbit/map-1.html">map</a> <a href="/red-rabbit/how.html">how</a>')
    assert violations(same_prefix) == []
    assert violations(same_prefix, base_url=BASE) == []


@pytest.mark.parametrize(
    "snippet, construct",
    [
        ('<a href="/opt/alice/map-1.html">x</a>', "posix_abs"),  # a page name on an unrelated prefix
        ('<a href="/red-rabbit/alice-notes.html">x</a>', "posix_abs"),  # the prefix, but no page of the site
        ('<a href="/red-rabbit/map-1.html" title="/home/alice/x">x</a>', "posix_abs"),  # another attribute
        ('<a href="/red-rabbit/map-1.html#row-1">x</a>', "posix_abs"),  # no such id on that page
        ('<a href="/red-rabbit/rr.css">x</a>', "posix_abs"),  # the stylesheet is not a page link
        ('<div href="/red-rabbit/index.html">x</div>', "posix_abs"),  # not a link element
        ('<a href="/red-rabbit/map-1.html/../../home/alice">x</a>', "posix_abs"),
        ('<a href="/red-rabbit/~alice/x.html">x</a>', "tilde"),
    ],
)
def test_a_link_that_only_resembles_a_site_link_is_read(snippet, construct):
    assert construct in _constructs(_plant_in(good_files(BASE), snippet), PAGE)


def test_a_fragment_link_is_exempt_only_when_the_target_page_holds_that_id():
    files = dict(good_files(BASE))
    files["index.html"] = _page("index.html", body='<h1>Index</h1>\n<p id="row-1">r</p>', base_url=BASE)
    linked = _plant_in(files, '<a href="/red-rabbit/index.html#row-1">x</a>')
    assert violations(linked) == []
    assert "posix_abs" in _constructs(_plant_in(files, '<a href="/red-rabbit/index.html#row-2">x</a>'), PAGE)


def test_the_stylesheet_link_must_use_the_site_prefix():
    files = dict(good_files())
    text = files[PAGE].decode("utf-8")
    files[PAGE] = text.replace('href="rr.css"', 'href="/home/alice/rr.css"', 1).encode("utf-8")
    assert {"<link>", "posix_abs"} <= _constructs(files, PAGE)


def test_a_given_base_url_is_the_one_trusted_prefix():
    files = good_files(BASE)
    assert violations(files, base_url=BASE) == []
    found = _constructs(files, PAGE, base_url="")
    assert {"<link>", "posix_abs"} <= found  # the pages use a prefix that the build did not give
    assert _constructs(good_files(), PAGE, base_url="") == set()


def test_pages_that_disagree_on_the_prefix_get_no_exemption():
    files = dict(good_files(BASE))
    files["index.html"] = _page("index.html", base_url="/other/")
    assert "posix_abs" in _constructs(files, PAGE) and "<link>" in _constructs(files, PAGE)
    assert "<link>" in _constructs(files, "index.html")


@pytest.mark.parametrize("base_url", ["/", "/a//b/", "/~user/", "/a.b_c-d/"])
def test_every_documented_local_prefix_still_passes(base_url):
    assert violations(good_files(base_url)) == []
    assert violations(good_files(base_url), base_url=base_url) == []


def test_the_readme_anchor_is_exempt_only_as_the_one_exact_anchor_of_how_html():
    files = _plant(README_LINK, HOW)
    assert violations(files, repo_url=REPO_URL) == []  # one exact anchor
    assert "https://" in _constructs(files, HOW)  # zero: no repo_url given
    twice = _plant(README_LINK + README_LINK, HOW)
    assert "https://" in _constructs(twice, HOW, repo_url=REPO_URL)  # a duplicate
    assert "https://" in _constructs(_plant(README_LINK, "index.html"), "index.html", repo_url=REPO_URL)
    titled = _plant('<a href="' + README + '" title="/home/alice/x">README</a>', HOW)
    assert {"https://", "posix_abs"} <= _constructs(titled, HOW, repo_url=REPO_URL)


def test_the_command_scans_with_the_base_url_it_was_given(monkeypatch, capsys):
    """The command passes its validated --base-url, so pages built with any other prefix are refused."""
    import dataclasses

    from _report_site import golden_drill_dict
    from _report_support import drill_record_bytes, temp_folder
    from redrabbit.report import build, cli

    real_build = build.build_site
    with temp_folder("rr-scan-cli-") as tmp:
        record = tmp / "drill-record.json"
        record.write_bytes(drill_record_bytes(golden_drill_dict()))
        assert cli.main(["--out", str(tmp / "ok"), "--drill", str(record), "--base-url", BASE]) == 0
        # A build that ignores the given prefix and links every page under /home/alice/.
        monkeypatch.setattr(build, "build_site", lambda plan: real_build(dataclasses.replace(plan, base_url="/home/alice/")))
        capsys.readouterr()
        assert cli.main(["--out", str(tmp / "bad"), "--drill", str(record)]) == 1
        err = capsys.readouterr().err
        assert "<link>" in err and "posix_abs" in err
        assert not (tmp / "bad").exists()  # the scan stops the run before the write
