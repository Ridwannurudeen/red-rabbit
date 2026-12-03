"""Hardener report regressions and whole-site evidence checks."""

from __future__ import annotations

from redrabbit.report.redact import redact

import re
from dataclasses import replace
from types import SimpleNamespace

import pytest
from hypothesis import example, given, settings, strategies as st

import test_report_hardenread as reader_tests
from _report_site import drill_source, source_file
from _report_strategies import harden_record_dicts, hostile_text
from _report_support import (
    PROOF_NAMES,
    answer_dict,
    answer_entry,
    code_rabbit_dict,
    fresh_rabbit_dict,
    fresh_run_dict,
    harden_promise_dict,
    harden_record_bytes,
    make_drill_dict,
    make_harden_dict,
    parse_page,
)
from redrabbit.report import build, hardenpage, index, scan
from redrabbit.report.hardenread import HardenError, load_harden
from redrabbit.report.plan import HardenSource, SiteFiles, SitePlan
from redrabbit.report.text import NumberLedger, criterion, h


def _source(d: dict, *, n: int = 1, drill_n: int | None = None) -> HardenSource:
    data = harden_record_bytes(d)
    return HardenSource(
        source_file(data, "harden", "records/harden-record.json", "harden-record.json"),
        load_harden(data),
        n,
        drill_n,
    )


@pytest.mark.parametrize(
    "commit",
    ["alice@example.com", "Credits (32.50 of 50)", "32.50 credits used", "HEAD", "", "a" * 39,
     "a" * 41, "A" * 40, "g" * 40, "a" * 40 + "\n"],
)
def test_hardener_reader_refuses_a_base_commit_that_is_not_a_full_hex_id(commit):
    with pytest.raises(HardenError) as caught:
        load_harden(harden_record_bytes(make_harden_dict(base_commit=commit)))
    assert caught.value.path == "base_commit"


@pytest.mark.parametrize("commit", ["alice@example.com", "Credits (32.50 of 50)", "32.50 credits used"])
def test_a_direct_hardener_view_cannot_bypass_base_commit_validation(commit):
    view = load_harden(harden_record_bytes(make_harden_dict()))
    with pytest.raises(HardenError) as caught:
        replace(view, base_commit=commit)
    assert caught.value.path == "base_commit"


def test_a_full_commit_is_shortened_only_for_display():
    d = make_harden_dict(base_commit="0123456789abcdef" * 2 + "01234567")
    source = _source(d)
    assert source.view.base_commit == d["base_commit"]
    files = build.build_site(SitePlan(title="T", hardens=(source,)))
    for name in ("harden-1.html", "index.html"):
        page = files.files[name].decode("utf-8")
        assert '<code class="rr-hash">0123456789ab</code>' in page
        assert d["base_commit"] not in page


def test_direct_hardener_page_refuses_a_drill_with_a_different_record_hash():
    drill = drill_source(make_drill_dict())
    source = _source(make_harden_dict(record_sha256="9" * 64), drill_n=1)
    with pytest.raises(ValueError, match="record_sha256"):
        hardenpage.build(source, drill, "", NumberLedger())


def test_direct_hardener_page_allows_no_matching_drill():
    source = _source(make_harden_dict(record_sha256="9" * 64))
    page = hardenpage.build(source, None, "", NumberLedger())
    assert hardenpage.NO_DRILL in page.body


@pytest.mark.parametrize("value", ["/", "a /"])
@pytest.mark.parametrize("field", ["proof result", "fresh arm", "fresh verdict", "row label"])
def test_hardener_values_do_not_fuse_with_template_punctuation(field, value):
    fresh = fresh_rabbit_dict(runs=[fresh_run_dict()])
    promise = harden_promise_dict("AC-1", fresh=[fresh])
    pid = value if field == "row label" else "AC-1"
    promise["promise_id"] = pid
    if field == "proof result":
        promise["state"] = "NOT CLOSED"
        promise["proofs"]["base"]["result"] = value
    elif field == "fresh arm":
        fresh["runs"][0]["arm"] = value
    elif field == "fresh verdict":
        fresh["runs"][0]["verdict"] = value
    drill = drill_source(make_drill_dict(
        criteria=((pid, "the promise"),),
        rabbits=[code_rabbit_dict(promise_id=pid)],
        answers=[answer_entry("r1", "examples", 0, answer_dict("ESCAPED"))],
    ))
    source = _source(make_harden_dict(record_sha256=drill.source.sha256, promises=[promise]), drill_n=1)
    files = build.build_site(SitePlan(title="T", drills=(drill,), hardens=(source,)))
    assert scan.violations(files.files) == []
    # Under the allowlist a bare "/" is a path chunk and shows as <path> (Requirement 15.2).
    assert redact(value) in parse_page(files.files["harden-1.html"].decode("utf-8")).text_nodes


def _visible(markup: str) -> str:
    return parse_page(markup).visible_text()


def _text(value: str) -> str:
    return _visible(h(value))


def _assert_hardener_evidence(files: SiteFiles, d: dict, source: HardenSource) -> None:
    assert scan.violations(files.files) == []
    card_page = files.files["index.html"].decode("utf-8")
    cards = re.findall(r'<section class="rr-card">(.*?)</section>', card_page, re.S)
    assert len(cards) == 1
    card = cards[0]
    assert _visible(re.search(r"<h2>(.*?)</h2>", card, re.S).group(1)) == f"Hardener {source.n}"
    rows = {
        _visible(label): _visible(value)
        for label, value in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", card, re.S)
    }
    assert rows == {
        "Spec": _text(d["spec_folder"]),
        "Base commit": d["base_commit"][:12],
        "Date": _text(d["started_at"][:10] if re.match(r"\d{4}-\d{2}-\d{2}", d["started_at"]) else d["started_at"]),
        "Run id": source.source.run_id,
        "Promises": ", ".join(
            f"{state} {sum(p['state'] == state for p in d['promises'])}"
            for state in ("CLOSED", "NOT CLOSED", "NOT RUN")
        ),
    }
    assert parse_page(card).hrefs() == [f"harden-{source.n}.html"]
    assert "Open the hardener page" in _visible(card)

    page = files.files[f"harden-{source.n}.html"].decode("utf-8")
    sections = re.findall(r'<section id="hole-\d+">(.*?)</section>', page, re.S)
    assert len(sections) == len(d["promises"])
    for section, promise in zip(sections, d["promises"]):
        assert _visible(re.search(r"<h2>(.*?)</h2>", section, re.S).group(1)) == (
            _text(promise["promise_id"]) + " - " + promise["state"]
        )
        if promise["state"] == "NOT CLOSED":
            failing = promise["failing_proof"] if promise["failing_proof"] is not None else "none"
            assert "<p>failing proof: " + h(failing) + "</p>" in section
            assert "<p>reason: " + h(promise["reason"]) + "</p>" in section
        proofs = re.search(r"<h3>Proofs</h3>\s*<dl>(.*?)</dl>", section, re.S).group(1)
        actual_proofs = [
            (_visible(name), _visible(value))
            for name, value in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", proofs, re.S)
        ]
        assert actual_proofs == [
            (name, "result: " + _text(promise["proofs"][name]["result"]) + "; reason: "
             + _text(promise["proofs"][name]["reason"]))
            for name in PROOF_NAMES
        ]
        evidence = re.findall(r'<div class="rr-evidence">(.*?)</div>', section, re.S)
        assert len(evidence) == len(promise["fresh_rabbits"])
        for block, fresh in zip(evidence, promise["fresh_rabbits"]):
            assert _visible(re.search(r"<h4>(.*?)</h4>", block, re.S).group(1)) == _text(fresh["rabbit_id"])
            assert '<p class="rr-k">Claimed bug shape</p>\n<p>' + h(fresh["bug_shape"]) + "</p>" in block
            quote = re.search(r"<blockquote>(.*?)</blockquote>", block, re.S).group(1)
            assert quote == criterion(fresh["quote"])
            diff = re.search(r'<pre class="rr-pre">(.*?)</pre>', block, re.S).group(1)
            assert _visible(diff) == _text(fresh["diff"])
            assert ("<p>accepted: " + ("yes" if fresh["accepted"] else "no") + "; applied: "
                    + ("yes" if fresh["applied"] else "no") + "</p>") in block
            assert [_visible(run) for run in re.findall(r"<li>(.*?)</li>", block, re.S)] == [
                "gate: " + _text(run["arm"]) + "; seed: " + str(run["seed"]) + "; verdict: "
                + _text(run["verdict"]) + "; reason: " + _text(run["reason"])
                for run in fresh["runs"]
            ]
            assert ("no run is recorded" in block) == (not fresh["runs"])


@st.composite
def _harden_display_cases(draw):
    d = draw(harden_record_dicts())
    for promise in d["promises"]:
        for name in PROOF_NAMES:
            promise["proofs"][name]["reason"] = draw(hostile_text(max_size=45))
            if promise["state"] != "CLOSED":
                promise["proofs"][name]["result"] = draw(hostile_text(max_size=30))
        if promise["state"] == "NOT CLOSED":
            promise["failing_proof"] = draw(st.none() | hostile_text(max_size=30))
        for fresh in promise["fresh_rabbits"]:
            fresh["rabbit_id"] = draw(hostile_text(max_size=35))
            for run in fresh["runs"]:
                run["arm"] = draw(hostile_text(max_size=30))
                run["verdict"] = draw(st.one_of(st.just("BLOCKED_ELSEWHERE"), hostile_text(max_size=30)))
    return d


@given(_harden_display_cases())
@example(make_harden_dict(spec_folder="<b>/opt/xjavascript:alert(1)"))
@settings(max_examples=100, deadline=None)
def test_property_6_hardener_evidence_and_card_match_the_record(d):
    source = _source(d)
    files = build.build_site(SitePlan(title="T", hardens=(source,)))
    _assert_hardener_evidence(files, d, source)


def _complete_record() -> dict:
    fresh = fresh_rabbit_dict(
        "fresh-id", bug_shape="fresh-shape", quote="fresh-quote", diff="fresh-diff",
        runs=[fresh_run_dict("unusual gate", 7, "BLOCKED_ELSEWHERE", "fresh-reason")],
    )
    promises = [
        harden_promise_dict("AC-1", 1, "CLOSED", fresh=[fresh]),
        harden_promise_dict("AC-2", 2, "CLOSED"),
        harden_promise_dict("AC-3", 3, "NOT CLOSED", reason="hole-reason"),
        *[harden_promise_dict(f"AC-{i}", i, "NOT RUN") for i in range(4, 7)],
    ]
    promises[2]["failing_proof"] = None
    for promise in promises:
        for name in PROOF_NAMES:
            promise["proofs"][name]["reason"] = "proof-reason-" + name
    return make_harden_dict(promises=promises, spec_folder="a spec", started_at="2026-11-28T07:08:09Z")


def test_card_and_nullable_failing_proof_are_checked_in_a_built_site():
    d = _complete_record()
    source = _source(d, n=3)
    _assert_hardener_evidence(build.build_site(SitePlan(title="T", hardens=(source,))), d, source)


@pytest.mark.parametrize("mutation", ["counts", "fresh", "proof name", "proof reason", "null failing proof"])
def test_hardener_evidence_checks_reject_missing_or_changed_output(monkeypatch, mutation):
    d = _complete_record()
    source = _source(d)
    if mutation == "counts":
        original_card = index.harden_card

        def changed_card(source, ledger):
            card = original_card(source, ledger)
            return replace(card, rows=tuple(
                (label, "CLOSED 999, NOT CLOSED 999, NOT RUN 999" if label == "Promises" else value)
                for label, value in card.rows
            ))

        monkeypatch.setattr(index, "harden_card", changed_card)
    elif mutation == "fresh":
        monkeypatch.setattr(hardenpage, "_fresh", lambda hole, ledger: [])
    else:
        original_hole = hardenpage._hole
        old, new = {
            "proof name": ("<dt>base</dt>", "<dt>different</dt>"),
            "proof reason": ("proof-reason-base", "different-reason"),
            "null failing proof": ("<p>failing proof: none</p>", ""),
        }[mutation]

        def changed_hole(*args, **kwargs):
            return original_hole(*args, **kwargs).replace(old, new)

        monkeypatch.setattr(hardenpage, "_hole", changed_hole)
    files = build.build_site(SitePlan(title="T", hardens=(source,)))
    with pytest.raises(AssertionError):
        _assert_hardener_evidence(files, d, source)


def test_present_hardener_module_without_a_loader_fails_compatibility(monkeypatch):
    monkeypatch.setattr(reader_tests.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(reader_tests.importlib, "import_module", lambda name: SimpleNamespace())
    with pytest.raises(AssertionError, match="load_file"):
        reader_tests.test_every_record_that_the_hardener_loader_accepts_is_accepted_here()


def test_present_hardener_module_rejecting_fixtures_fails_compatibility(monkeypatch):
    def reject(path):
        raise ValueError("schema drift")

    monkeypatch.setattr(reader_tests.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(reader_tests.importlib, "import_module", lambda name: SimpleNamespace(load_file=reject))
    with pytest.raises(ValueError, match="schema drift"):
        reader_tests.test_every_record_that_the_hardener_loader_accepts_is_accepted_here()
