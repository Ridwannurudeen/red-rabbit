"""Control observations must not become evidence of gate strength on a report."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from _report_site import plan_of, td_text
from _report_support import answer_dict, answer_entry, code_rabbit_dict, make_drill_dict, parse_page
from test_report_build import gate_texts
from redrabbit import maphtml, maptext
from redrabbit.report import build, scan


@pytest.mark.parametrize("markers", [
    [("ctl-loud-1", "loud edit"), ("ctl-clean-1", "candidate rewrite")],
    [("r1", "control loud: loud edit"), ("r2", "Control clean (unverified): candidate rewrite")],
])
def test_controls_only_report_has_observations_but_no_strength_rating(markers):
    rabbits = [code_rabbit_dict(rid, "AC-1", claim=claim) for rid, claim in markers]
    d = make_drill_dict(rabbits=rabbits, answers=[
        answer_entry(rid, gate, 0, answer_dict("CAUGHT", gate))
        for rid, _ in markers for gate in ("examples", "full", "reviewer")
    ])
    plan = plan_of(d)
    assert all(g.rating == "AWAKE" and g.caught == 2 for g in plan.drills[0].view.gate_lines)
    files = build.build_site(plan)
    for name in ("index.html", "map-1.html"):
        html = files.files[name].decode("utf-8")
        assert "AWAKE" not in html and 'class="rr-rating"' not in html
        assert 'class="rr-tallies"' not in html
        assert "Clean controls are unverified" in html
        assert "gate verdicts are observations" in html
        assert "Excluded rabbit ids: " + ", ".join(sorted(rid for rid, _ in markers)) in html
        assert "No gate has an answer" not in html and "No gate ran" not in html
    html = files.files["map-1.html"].decode("utf-8")
    assert "caught 2" in td_text(html, "cell-1-1")
    assert html.count("verdict: CAUGHT") == 6
    assert scan.violations(files.files) == []


@pytest.mark.parametrize("rid,claim", [
    ("ctl-clean-1", "candidate rewrite"),
    ("ctl-loud-1", "loud edit"),
    ("r2", "Control clean (unverified): candidate rewrite"),
])
@pytest.mark.parametrize("verdict,rating,tallies", [
    ("CAUGHT", "AWAKE", "caught 1, escaped 0"),
    ("ESCAPED", "ASLEEP", "caught 0, escaped 1"),
    ("BLOCKED_ELSEWHERE", "ASLEEP", "caught 0, escaped 0, BLOCKED ELSEWHERE 1"),
    ("DID_NOT_RUN", "NOT RATED", "caught 0, escaped 0"),
])
def test_mixed_report_strength_counts_only_ordinary_rabbits(rid, claim, verdict, rating, tallies):
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1"), code_rabbit_dict(rid, "AC-1", claim=claim)],
        answers=[
            answer_entry("r1", "examples", 0, answer_dict(verdict)),
            answer_entry(rid, "examples", 0, answer_dict("CAUGHT")),
        ],
    )
    files = build.build_site(plan_of(d))
    did_not_run = int(verdict == "DID_NOT_RUN")
    for name, separator in (("index.html", ", "), ("map-1.html", " | ")):
        html = files.files[name].decode("utf-8")
        assert gate_texts(html) == [
            f"examples: {rating} - {tallies}{separator}did not run {did_not_run}"
        ]
        assert "Clean controls are unverified" in html
        assert "Excluded rabbit ids: " + rid in html
    # The original observation and its evidence remain visible in the map.
    assert "verdict: CAUGHT" in files.files["map-1.html"].decode("utf-8")
    assert scan.violations(files.files) == []


def test_mixed_strength_link_skips_an_excluded_control_escape():
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("ctl-clean-1", "AC-1"), code_rabbit_dict("r1", "AC-2")],
        answers=[
            answer_entry(rid, "examples", 0, answer_dict("ESCAPED"))
            for rid in ("ctl-clean-1", "r1")
        ],
    )
    files = build.build_site(plan_of(d))
    for name, prefix in (("index.html", "map-1.html"), ("map-1.html", "")):
        page = parse_page(files.files[name].decode("utf-8"))
        links = [e.attrs["href"] for e in page.tags("a") if e.attrs.get("class") == "rr-gate-body"]
        assert links == [prefix + "#cell-2-1-evidence"]


@pytest.mark.parametrize("renderer", [maptext.render_text, maphtml.render_html])
@pytest.mark.parametrize("markers", [
    [("ctl-loud-1", "loud edit"), ("ctl-clean-1", "candidate rewrite")],
    [("r1", "control loud: loud edit"), ("r2", "Control clean (unverified): candidate rewrite")],
])
def test_controls_only_maps_keep_raw_verdicts_without_strength_ratings(renderer, markers):
    d = make_drill_dict(
        rabbits=[code_rabbit_dict(rid, "AC-1", claim=claim) for rid, claim in markers],
        answers=[answer_entry(rid, gate, 0, answer_dict("CAUGHT", gate))
                 for rid, _ in markers for gate in ("examples", "full", "reviewer")],
    )
    page = renderer(plan_of(d).drills[0].record)
    assert "AWAKE" not in page and " - caught " not in page
    shown = " ".join(page.split())
    assert "Clean controls are unverified; gate verdicts are observations" in shown
    assert "Controls are excluded from gate strength ratings and tallies." in shown
    assert "Excluded rabbit ids: " + ", ".join(sorted(rid for rid, _ in markers)) in shown
    assert "caught 2" in page
    if renderer is maphtml.render_html:
        assert page.count("verdict: CAUGHT") == 6


@pytest.mark.parametrize("renderer", [maptext.render_text, maphtml.render_html])
@pytest.mark.parametrize("rid,claim", [
    ("ctl-clean-1", "candidate rewrite"),
    ("ctl-loud-1", "loud edit"),
    ("r2", "Control clean (unverified): candidate rewrite"),
])
@pytest.mark.parametrize("verdict,rating,tallies,did_not_run", [
    ("CAUGHT", "AWAKE", "caught 1, escaped 0", 0),
    ("ESCAPED", "ASLEEP", "caught 0, escaped 1", 0),
    ("BLOCKED_ELSEWHERE", "ASLEEP", "caught 0, escaped 0, BLOCKED ELSEWHERE 1", 0),
    ("DID_NOT_RUN", "NOT RATED", "caught 0, escaped 0", 1),
])
def test_mixed_maps_rate_only_ordinary_rabbits(renderer, rid, claim, verdict, rating, tallies, did_not_run):
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1"), code_rabbit_dict(rid, "AC-1", claim=claim)],
        answers=[
            answer_entry("r1", "examples", 0, answer_dict(verdict)),
            answer_entry(rid, "examples", 0, answer_dict("CAUGHT")),
        ],
    )
    page = " ".join(renderer(plan_of(d).drills[0].record).split())
    assert f"examples: {rating} - {tallies} | did not run {did_not_run}" in page
    assert "Controls are excluded from gate strength ratings and tallies." in page
    assert "Excluded rabbit ids: " + rid in page


@pytest.mark.parametrize("renderer", [maptext.render_text, maphtml.render_html])
def test_mixed_maps_do_not_rate_a_gate_answered_only_by_controls(renderer):
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1"), code_rabbit_dict("ctl-clean-1", "AC-1")],
        answers=[answer_entry("ctl-clean-1", "examples", 0, answer_dict("CAUGHT"))],
    )
    page = " ".join(renderer(plan_of(d).drills[0].record).split())
    assert "examples: NOT RATED - caught 0, escaped 0 | did not run 0" in page


def test_committed_exhibit_without_controls_stays_byte_identical():
    folder = Path(__file__).resolve().parents[2] / "apps/line/acceptance-sample-b"
    plan = plan_of(json.loads((folder / "drill-record.json").read_text(encoding="utf-8")))
    files = dict(build.build_site(plan).files)
    files.update({
        "promise-map.txt": maptext.render_text(plan.drills[0].record).encode("utf-8"),
        "promise-map.html": maphtml.render_html(plan.drills[0].record).encode("utf-8"),
    })
    assert {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()} == {
        ".nojekyll": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "how.html": "dc8fd6e075d3a4a9cf5c6b659f69842352f91f46248c207bfaa868f2c688e8fb",
        "index.html": "0554d4940b9dcec4ac5624705bfc31beb4f9f5a9195a29a93987a40ffe9c97cf",
        "map-1.html": "19365af1c3694fe5cb911ec2cae4af60cfd53c348752a592d758dcb563cf629e",
        "rr-site.json": "6a8385d03455054eaff8b2db4e85f94ea007843e709159dcb1c73aa56c264cf5",
        "rr.css": "efc301a66f03a22037912b1e322659b5ed01889c957d00829540ac71dccad251",
        "promise-map.txt": "85120e0808e9cfd7392191617ca555d742d691520c61aeb27560a5d479a18b68",
        "promise-map.html": "14bbae9c725ab1451cc289c8e4ca77e92d700b5df9d470a4243faede8947838f",
    }
    assert files["promise-map.html"] == (folder / "promise-map.html").read_bytes().replace(b"\r\n", b"\n")
