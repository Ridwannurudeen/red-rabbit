"""The public self-drill finding is bound to the committed evidence."""

from __future__ import annotations

import dataclasses
import html
from pathlib import Path
import re

from redrabbit.report import build, cli, index, outdir, scan, spotpage
from redrabbit.report.plan import SitePlan, SpotInput
from redrabbit.report.text import NumberLedger


def self_source():
    record = Path(__file__).resolve().parents[2] / "apps/line/exhibit-self/results-before/drill-record.json"
    return cli._load_drill(str(record), 1)


def test_self_drill_opens_on_the_finding_before_the_evidence_cards():
    source = self_source()
    files = build.build_site(SitePlan(title="Red Rabbit", base_url="/red-rabbit/", drills=(source,),
                                     spot=SpotInput(1, ())))
    page = files.files["index.html"].decode()
    assert "28 green tests guarded 2 of 6 promises." in page
    assert "All green. That is the scary part." in page
    assert "140 of 141" in page and "99.3%" in page
    assert "executable lines" in page and "measured separately" in page
    assert page.index('class="rr-finding"') < page.index('class="rr-card"')
    assert '<a href="/red-rabbit/spot.html">Spot the rabbit</a>' in page
    assert page.index("Spot the rabbit</a>", page.index('class="rr-finding"')) < page.index('class="rr-card"')
    assert "BLIND IN PLACES" in page
    how = files.files["how.html"].decode()
    assert "Coverage was measured separately" in how
    assert "apps/line/exhibit-self/README.md" in how and "Results" in how
    assert scan.violations(files.files, base_url="/red-rabbit/") == []


def test_self_drill_finding_is_not_attached_to_a_different_record_or_spot():
    source = self_source()
    changed = dataclasses.replace(source, source=dataclasses.replace(source.source, sha256="a" * 64, run_id="a" * 12))
    for drills, spot in (((source,), None), ((changed,), SpotInput(1, ()))):
        page = build.build_site(SitePlan(title="Other report", drills=drills, spot=spot)).files["index.html"].decode()
        assert "28 green tests guarded" not in page
        assert "99.3%" not in page


def test_coverage_claim_matches_the_exhibit_results_and_records_are_unchanged():
    folder = Path(__file__).resolve().parents[2] / "apps/line/exhibit-self"
    exhibit = (folder / "README.md").read_text(encoding="utf-8")
    assert "140/141 (99.29%)" in exhibit
    record = self_source().record
    assert record.baseline_answers[("full", 0)].tests_executed == 28
    assert {r.promise_id for r in record.rabbits} == {"AC-1", "AC-2", "AC-3", "AC-4", "AC-6", "AC-7"}
    caught = {rid for (rid, gate, _), answer in record.answers.items() if gate == "full" and answer.verdict == "CAUGHT"}
    assert caught == {"sc-rabbit-4", "sc-rabbit-6"}


def test_finding_numbers_have_record_and_exhibit_provenance():
    source = self_source()
    ledger = NumberLedger()
    index.build((), "Red Rabbit", "", spot=True, feature=source, ledger=ledger)
    assert (28, "self-drill full baseline tests") in ledger.entries()
    assert (2, "self-drill promises caught by full") in ledger.entries()
    assert (6, "self-drill promises drilled") in ledger.entries()
    assert (140, "exhibit-self Results full line hits") in ledger.entries()
    assert (141, "exhibit-self Results executable lines") in ledger.entries()


def test_spot_keeps_instructions_and_discloses_unplayable_changes_with_a_base_link():
    from _report_g3 import rounds_of, spot_drill_dict
    from _report_site import drill_source

    data = spot_drill_dict()
    source = drill_source(data)
    rounds = rounds_of(data)
    page = spotpage.build(SpotInput(1, rounds[:1]), source, NumberLedger(), base_url="/red-rabbit/")
    assert '<details class="rr-instructions"><summary>How to play</summary>' in page.body
    assert spotpage.HOW_IT_READS in page.body and spotpage.NO_SCRIPT in page.body
    assert "1 playable round from 2 planted changes" in page.body
    assert 'href="/red-rabbit/map-1.html"' in page.body
    assert "Would your tests notice?" in page.body
    assert "Bug shape" not in page.body and "Claimed bug shape" not in page.body


def test_wrapped_code_keeps_each_source_line_and_its_number_in_one_group():
    lines = ("        result = '<value>'", "            return result", "")
    markup = spotpage._block(lines, NumberLedger())
    groups = re.findall(r'<span class="rr-source-line">(.*?)</span></span>', markup, re.S)
    assert len(groups) == len(lines)
    for number, (group, original) in enumerate(zip(groups, lines), start=1):
        assert f'<span class="rr-ln">{number}</span>' in group
        source = group.split('<span class="rr-source-text">', 1)[1]
        assert html.unescape(source) == original


def test_existing_public_containment_document_coexists_without_becoming_generated(tmp_path):
    site = build.build_site(SitePlan(title="Report", drills=(self_source(),)))
    document = Path(__file__).resolve().parents[2] / "docs/CONTAINMENT.md"
    raw = document.read_bytes()
    companion = tmp_path / "CONTAINMENT.md"
    companion.write_bytes(raw)
    state = outdir.preflight(outdir.check_out_folder(tmp_path), site)
    outdir.write_site(tmp_path, site, state)
    assert companion.read_bytes() == raw
    assert "CONTAINMENT.md" not in site.files
    assert outdir.compare_site(tmp_path, site) == []
    companion.write_bytes(raw + b"changed\n")
    assert outdir.compare_site(tmp_path, site) == ["extra: CONTAINMENT.md"]
    companion.write_bytes(raw)
    (tmp_path / "other.md").write_bytes(raw)
    assert outdir.compare_site(tmp_path, site) == ["extra: other.md"]


def test_unverifiable_or_non_file_companion_stays_extra(tmp_path, monkeypatch):
    site = build.build_site(SitePlan(title="Report"))
    for name, data in site.files.items():
        (tmp_path / name).write_bytes(data)
    companion = tmp_path / "CONTAINMENT.md"
    companion.mkdir()
    assert outdir.compare_site(tmp_path, site) == ["extra: CONTAINMENT.md"]
    companion.rmdir()
    companion.write_bytes((Path(__file__).resolve().parents[2] / "docs/CONTAINMENT.md").read_bytes())
    original = outdir._observe

    def refuse(path, **kwargs):
        if path == companion:
            raise outdir._Uncertain("symbolic link or reparse point")
        return original(path, **kwargs)

    monkeypatch.setattr(outdir, "_observe", refuse)
    assert outdir.compare_site(tmp_path, site) == ["extra: CONTAINMENT.md"]
