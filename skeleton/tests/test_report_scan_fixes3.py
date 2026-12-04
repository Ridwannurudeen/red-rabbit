"""Review fixes, round 3, of the Output_Scan rewrite (Requirement 27.5, 27.10). Pure: no process, no file."""

from __future__ import annotations

import time

import pytest

from redrabbit.report import allow
from redrabbit.report.allow import Privacy
from redrabbit.report.scan import violations

spotpage = pytest.importorskip("redrabbit.report.spotpage")


def _scan(files: dict[str, bytes], **kw) -> set[str]:
    with allow.using(Privacy()):
        return {v.construct for v in violations(files, **kw)}


def test_an_unencodable_override_does_not_leave_the_built_in_spot_script_exempt():
    page = ("<p>x</p><script>" + spotpage.SPOT_SCRIPT + "</script>").encode("utf-8")
    assert "<script" in _scan({"spot.html": page}, scripts={"spot.html": "\ud800"})


def test_the_built_in_spot_script_is_still_exempt_when_the_override_is_empty():
    page = ("<p>x</p><script>" + spotpage.SPOT_SCRIPT + "</script>").encode("utf-8")
    assert "<script" not in _scan({"spot.html": page}, scripts={"spot.html": ""})


def _digest_page(count: int) -> dict[str, bytes]:
    meta = "<meta name=\"description\" content=\"" + "a'sha256-b'" * count + "\">"
    return {"page.html": ("<html><head>" + meta + "</head><body></body></html>").encode("utf-8")}


def _best_time(count: int) -> float:
    files = _digest_page(count)
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        _scan(files)
        best = min(best, time.perf_counter() - start)
    return best


def test_a_page_with_many_quoted_digests_scans_in_linear_time():
    _best_time(2000)  # warm the caches
    small, large = _best_time(10000), _best_time(80000)
    assert large < small * 8 * 3 + 0.2
