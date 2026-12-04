"""Review fixes, round 2, of the Output_Scan rewrite (Requirement 27.5, 27.10). Pure: no process, no file."""

from __future__ import annotations

import pytest

from redrabbit.report import allow
from redrabbit.report.allow import Privacy
from redrabbit.report.scan import violations

LOGIN = Privacy(logins=frozenset({"readername"}))


@pytest.fixture(autouse=True)
def _login_record():
    with allow.using(LOGIN):
        yield


def _meta_page(meta: str) -> dict[str, bytes]:
    return {"page.html": ("<html><head>" + meta + "</head><body></body></html>").encode("utf-8")}


def _found(files: dict[str, bytes], **kw) -> set[str]:
    return {v.construct for v in violations(files, **kw)}


@pytest.mark.parametrize("name", ["description", "keywords"])
def test_a_login_split_by_a_quoted_sha256_text_is_found(name):
    found = _found(_meta_page(f"<meta name=\"{name}\" content=\"reader'sha256-x'name\">"))
    assert {"private value", "unlisted text"} <= found


def test_a_login_split_by_a_quoted_sha256_text_is_found_in_the_csp_element_too():
    meta = "<meta http-equiv=\"Content-Security-Policy\" content=\"reader'sha256-x'name\">"
    assert "private value" in _found(_meta_page(meta))


def test_a_credit_figure_made_by_a_quoted_sha256_text_is_found():
    found = _found(_meta_page("<meta name=\"description\" content=\"cre'sha256-x'dit 5\">"))
    assert "credit figure" in found


def test_the_text_inside_the_quotes_is_still_read():
    found = _found(_meta_page("<meta name=\"description\" content=\"'sha256-zqxwvj'\">"))
    assert "unlisted text" in found


@pytest.mark.parametrize("script", ["\ud800", "x\udfff", "a\ud800b"])
def test_an_unencodable_script_is_ignored_and_the_page_is_scanned(script):
    assert violations({"index.html": b""}, scripts={"index.html": script}) == []
    page = {"index.html": b"<p>x</p><script>y</script>"}
    assert "<script" in _found(page, scripts={"index.html": script})


def test_an_unencodable_script_for_the_spot_page_raises_nothing():
    assert violations({"spot.html": b""}, scripts={"spot.html": "\ud800"}) == []
