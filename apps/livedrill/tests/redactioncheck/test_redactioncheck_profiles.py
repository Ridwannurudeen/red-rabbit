"""Each profile against the real publishing caller (spec live-redaction-check, R-5, R-6, R-7).

The raw inputs are synthetic. The reference of each profile is driven by the test itself through the code that
publishes: ``text.h`` and ``scan.violations`` for the site, ``runner._clean_read`` for a stored Shift report and
``records.parse_record`` for a claim. An already-scrubbed committed report cannot show which characters were
removed, so the expected public outputs here are written out from raw text.
"""

from __future__ import annotations

import html
import json

import pytest

import rcsupport  # noqa: F401
from graveyard_shift import records, runner, scrub
from livedrill import redactioncheck, redactionfixture
from redrabbit.report import layout, shell
from redrabbit.report.allow import using
from redrabbit.report.scan import violations
from redrabbit.report.shell import NavItem, Page
from redrabbit.report.text import h

NAV = (NavItem("index.html", "Index"), NavItem("map-1.html", "Map"))
PAGE = "map-1.html"
PRIVACY = redactionfixture.site_privacy()


def good_files(fragment: str) -> dict[str, bytes]:
    """The known-good report envelope of ``test_report_scan`` with ``fragment`` in the body of one page."""

    def render(name, body):
        return shell.render(Page(name, h("Title"), body), NAV, "").encode("utf-8")

    plain = "<h1>" + h("Promise map") + "</h1>\n<p>" + h("Hello") + "</p>"
    return {
        "index.html": render("index.html", plain),
        PAGE: render(PAGE, "<h1>" + h("Check") + '</h1>\n<pre class="rr-pre">' + fragment + "</pre>"),
        shell.HOW_NAME: render(shell.HOW_NAME, plain),
        shell.STYLESHEET_NAME: layout.stylesheet().encode("utf-8"),
        ".nojekyll": b"",
    }


def site_reference(text: str):
    """(output or None, finding names) as the site would publish ``text``."""
    with using(PRIVACY):
        fragment = h(text)
        found = violations(good_files(fragment), privacy=PRIVACY)
    if found:
        return None, sorted({v.construct for v in found})
    return html.unescape(fragment), []


def check(profile: str, text: str) -> dict:
    return redactioncheck.run_check(profile, text)


def public(result: dict):
    return result["output"], result["findings"]


# ---------------------------------------------------------------- site report


SITE_CASES = [
    ("Contact support@fixture.invalid about /home/fixtureuser/x.py; credits used: 7; see README.md and "
     "skeleton/redrabbit/report/redact.py:12",
     "<redacted> <email> about <path>; credits used: <credits>; see README.md and <path>"),
    ("step 4 of 9 done\ncredits 12.5\nthen 3 more",
     "step <credits> of <credits> done\ncredits <credits>\nthen <credits> more"),
    ("<path> typed and <credits> typed", "<path> typed and <credits> typed"),
    ("see README.md and skeleton/redrabbit/report/redact.py:12 only", "see README.md and skeleton/redrabbit/report/redact.py:12 only"),
    ("2 + 2 = four, and so on", "2 + 2 = four, and so on"),
]


@pytest.mark.parametrize("text, expected", SITE_CASES)
def test_site_report_equals_the_site_publishing_path_and_the_expected_public_output(text, expected):
    result = check("site-report", text)
    assert result["output"] == expected and result["publishable"] is True and result["findings"] == []
    assert public(result) == site_reference(text)
    assert result["profile_version"] == redactionfixture.VERSION


def test_site_report_withholds_a_value_that_survives_rewriting_but_fails_the_independent_scan():
    text = "the fixture-private-value leaked"
    result = check("site-report", text)
    assert public(result) == site_reference(text) == (None, ["private value"])
    assert result["publishable"] is False
    assert result["changes"] == [{"kind": "refusal", "source_range": [0, len(text)], "output_range": None}]


def test_site_report_scan_findings_are_fixed_constructs_and_never_the_submitted_text():
    result = check("site-report", "the fixture-private-value leaked")
    assert all(redactioncheck._CONSTRUCT.fullmatch(finding) for finding in result["findings"])
    assert "fixture-private" not in json.dumps(result)


def test_the_site_profile_uses_the_fixture_logins_and_tracked_paths_only():
    text = "fixtureuser wrote README.md and demouser wrote LICENSE"
    result = check("site-report", text)
    assert result["output"] == "<redacted> wrote README.md and <redacted> wrote LICENSE"
    assert public(result) == site_reference(text)


# ---------------------------------------------------------------- Graveyard Shift text (a stored report)


def stored_report(tmp_path, text: str) -> str:
    """What ``runner._clean_read`` returns for a stored report that holds ``text``."""
    (tmp_path / "latest-report.md").write_bytes(text.encode("utf-8"))
    return runner._clean_read(tmp_path, tmp_path / "latest-report.md", redactionfixture.shift_allow())


SHIFT_TEXT_CASES = [
    ("plain words here, nothing private", "plain words here, nothing private"),
    ("see README.md\nand src/app.py", None),
    ("ok\npassword: hunter2\nmore\n\nfine", "ok\n[secret]\nfine"),
    ("zqxvjkwpzq failed\n/etc/hosts too", "[x] failed\n[path] too"),
]


@pytest.mark.parametrize("text, expected", SHIFT_TEXT_CASES)
def test_shift_text_equals_the_stored_report_path(tmp_path, text, expected):
    result = check("shift-text", text)
    shown = stored_report(tmp_path, text)
    if result["publishable"]:
        assert result["output"] == shown
        if expected is not None:
            assert result["output"] == expected
    else:
        assert shown in (scrub.FALLBACK, runner.WITHHELD) and result["output"] is None


def test_shift_text_passes_verified_text_unchanged_with_no_change_listed():
    result = check("shift-text", "plain words here, nothing private")
    assert result["output"] == "plain words here, nothing private" and result["changes"] == []


def test_shift_text_rewrites_unverified_text_and_lists_the_changes(tmp_path):
    text = "ok\npassword: hunter2\nmore\n\nfine"
    result = check("shift-text", text)
    assert result["output"] == "ok\n[secret]\nfine" == stored_report(tmp_path, text)
    assert [c["kind"] for c in result["changes"]] == ["block"]


def test_shift_text_refusal_is_the_verifier_notice_of_the_stored_report_path(tmp_path):
    text = "Ask Grace Hopper (grace@example.com) about it\npassword: hunter2\nmore\n\nSee README.md for the rest."
    result = check("shift-text", text)
    assert stored_report(tmp_path, text) == scrub.FALLBACK
    assert result["publishable"] is False and result["output"] is None and result["findings"] == ["private"]
    assert [c["kind"] for c in result["changes"]] == ["refusal"]


def test_shift_text_denies_the_fixture_user_and_the_fixture_report_folder():
    result = check("shift-text", "ran under fixtureuser in d:/fixture/private/out today")
    assert result["output"] is not None
    assert "fixtureuser" not in result["output"] and "fixture/private" not in result["output"]


# ---------------------------------------------------------------- Graveyard Shift claim


def claim_of(text: str) -> str:
    raw = {"rabbits": [{"rabbit_id": "ab-rabbit-1", "patch_id": "p", "promise_id": "1.1", "claim": text}], "answers": []}
    return records.parse_record(raw, redactionfixture.shift_allow()).rabbits[0].claim


SHIFT_CLAIM_CASES = [
    "Grace Hopper says /etc/hosts changed and zqxvjkwpzq failed",
    "first line\n\nsecond line\nthird",
    "word " * 60,
    "plain claim about src/app.py",
    "line one with password: x\nline two",
    "Lovelacename:",
    "",
]


@pytest.mark.parametrize("text", SHIFT_CLAIM_CASES)
def test_shift_claim_equals_the_record_parser(text):
    result = check("shift-claim", text)
    expected = claim_of(text)
    if result["publishable"]:
        assert result["output"] == expected
    else:
        assert expected == scrub.FALLBACK and result["output"] is None


def test_shift_claim_expected_public_outputs_from_raw_text():
    assert check("shift-claim", "Grace Hopper says /etc/hosts changed and zqxvjkwpzq failed")["output"] == (
        "[name] says [path] changed and [x] failed")
    assert check("shift-claim", "first line\n\nsecond line\nthird")["output"] == "first line second line third"


def test_shift_claim_is_cut_to_160_characters_with_a_marker_and_one_truncation():
    result = check("shift-claim", "word " * 60)
    assert len(result["output"]) <= 160 and result["output"].endswith("...")
    assert [c["kind"] for c in result["changes"]] == ["truncation"]


def test_shift_claim_verifier_refusal_is_a_result_not_an_error():
    result = check("shift-claim", "Lovelacename:")
    assert result["ok"] is True and result["publishable"] is False and result["output"] is None
    assert result["findings"] == ["secret"] and [c["kind"] for c in result["changes"]] == ["refusal"]


# ---------------------------------------------------------------- the same passage under each profile


def test_one_passage_can_be_checked_under_every_profile():
    text = "Grace Hopper wrote /etc/hosts and a@b.example"
    outputs = {profile: check(profile, text) for profile in redactioncheck.PROFILES}
    assert outputs["site-report"]["output"] == "<redacted> <redacted> wrote <path> and <email>"
    # an at sign is outside the Shift alphabet, so the scrubber withholds the whole line\n    assert outputs["shift-claim"]["output"] == "[x]"\n    assert [c["kind"] for c in outputs["shift-claim"]["changes"]] == ["line"]
    assert {r["profile_version"] for r in outputs.values()} == {redactionfixture.VERSION}
