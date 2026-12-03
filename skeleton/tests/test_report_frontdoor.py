"""The public self-drill finding is bound to the committed evidence."""

from __future__ import annotations

import dataclasses
import html
from pathlib import Path
import re

import pytest

from redrabbit.report import allow, build, cli, index, outdir, scan, spotpage
from redrabbit.report.allow import Privacy
from redrabbit.report.plan import SitePlan, SpotInput
from redrabbit.report.text import NumberLedger


def self_source():
    record = Path(__file__).resolve().parents[2] / "apps/line/exhibit-self/results-before/drill-record.json"
    return cli._load_drill(str(record), 1)[0]


def test_self_drill_opens_on_the_finding_before_the_evidence_cards():
    source = self_source()
    files = build.build_site(SitePlan(title="Red Rabbit", base_url="/red-rabbit/", drills=(source,),
                                     spot=SpotInput(1, ())))
    page = files.files["index.html"].decode()
    assert "28 green tests caught planted changes for 2 of 6 promises." in page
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
    assert (4, "self-drill planted changes escaped both gates") in ledger.entries()


def after_source(n=2):
    path = Path(__file__).resolve().parents[2] / "apps/line/exhibit-self/results-after/drill-record.json"
    return cli._load_drill(str(path), n)[0]


def test_after_comparison_is_record_bound_and_keeps_before_spot_answers():
    before, after = self_source(), after_source()
    plan = SitePlan(title="Red Rabbit", base_url="/red-rabbit/", drills=(before, after),
                    spot=SpotInput(1, ()), after_n=2)
    files = build.build_site(plan)
    page = files.files["index.html"].decode()
    comparison = page.split('<section class="rr-comparison">', 1)[1].split('</section>', 1)[0]
    assert "Before" in comparison and "After" in comparison
    assert "Kiro wrote 14 new tests from the spec." in comparison
    assert "Same pinned parser" in comparison and "same 6 planted changes" in comparison
    assert comparison.count("2 of 6") == 2 and comparison.count("6 of 6") == 2
    assert comparison.count("BLIND IN PLACES") == 2 and comparison.count("AWAKE") == 2
    for tests in (26, 28, 40, 42):
        assert f"{tests} tests executed" in comparison
    assert "134 of 141" in comparison and "95.04%" in comparison
    assert comparison.count("140 of 141") == 3 and comparison.count("99.29%") == 3
    assert "of parser.py" in comparison
    assert 'href="/red-rabbit/map-1.html"' in comparison
    assert 'href="/red-rabbit/map-2.html"' in comparison
    how = files.files["how.html"].decode()
    assert "--after" in how
    for value in (before.record.base_commit, after.record.base_commit,
                  "51296d916ca671e0e1fbe711e9657ae0b956eec3", before.source.sha256, after.source.sha256):
        assert value in how
    assert "results-before/drill-record.json" in how and "results-after/drill-record.json" in how
    assert "AWAKE" in files.files["map-2.html"].decode()
    assert "ESCAPED" in files.files["map-1.html"].decode()
    assert scan.violations(files.files, base_url="/red-rabbit/") == []


def test_after_comparison_numbers_pass_through_the_ledger():
    before, after = self_source(), after_source()
    ledger = NumberLedger()
    index.build((), "Red Rabbit", "", spot=True, feature=before, after=after, ledger=ledger)
    for gate, tests in (("examples", 40), ("full", 42)):
        assert (tests, f"after {gate} baseline tests executed") in ledger.entries()
        assert (6, f"after {gate} caught planted changes") in ledger.entries()
        assert (6, f"after {gate} planted changes") in ledger.entries()
        assert (140, f"exhibit-self Results after {gate} line hits") in ledger.entries()
        assert (141, f"exhibit-self Results after {gate} executable lines") in ledger.entries()
    assert (14, "after minus before full baseline tests executed") in ledger.entries()


@pytest.mark.parametrize("bad", ("after", "before", "no-spot", "missing"))
def test_unbound_after_plan_is_refused(bad):
    before, after = self_source(), after_source()
    if bad == "after":
        after = dataclasses.replace(after, source=dataclasses.replace(after.source, sha256="a" * 64, run_id="a" * 12))
    if bad == "before":
        before = dataclasses.replace(before, source=dataclasses.replace(before.source, sha256="b" * 64, run_id="b" * 12))
    with pytest.raises(ValueError, match="after"):
        build.build_site(SitePlan(title="Report", drills=(before, after),
                                 spot=None if bad == "no-spot" else SpotInput(1, ()),
                                 after_n=3 if bad == "missing" else 2))


def test_cli_after_adds_a_map_and_rebuild_option_without_changing_spot(tmp_path, monkeypatch):
    before, after = self_source(), after_source()
    calls = []

    def spot(record, rabbits, repo, drills, spot_ref=None):
        calls.append((record, tuple(d.source.sha256 for d in drills)))
        return SpotInput(1, ())

    monkeypatch.setattr(cli, "_load_spot", spot)
    args = ["--out", str(tmp_path), "--drill", str(before.source.location),
            "--spot", str(before.source.location), "--rabbits", "unused", "--repo", "unused",
            "--after", str(after.source.location)]
    assert cli.main(args) == 0
    assert cli.main(args + ["--check"]) == 0
    assert (tmp_path / "map-2.html").exists()
    assert calls == [(str(before.source.location), (before.source.sha256, after.source.sha256))] * 2
    assert "--after" in (tmp_path / "how.html").read_text(encoding="utf-8")


def test_cli_after_requires_before_spot_and_exact_after_bytes(tmp_path, monkeypatch, capsys):
    before, after = self_source(), after_source()
    assert cli.main(["--out", str(tmp_path), "--drill", str(before.source.location),
                     "--after", str(after.source.location)]) == 2
    assert "--after needs --spot" in capsys.readouterr().err
    changed = tmp_path / "changed.json"
    changed.write_bytes(after.source.data + b"\n")
    monkeypatch.setattr(cli, "_load_spot", lambda *args: pytest.fail("must refuse before Git reads"))
    assert cli.main(["--out", str(tmp_path / "site"), "--drill", str(before.source.location),
                     "--spot", str(before.source.location), "--rabbits", "unused", "--repo", "unused",
                     "--after", str(changed)]) == 2
    assert "--after" in capsys.readouterr().err
    assert not (tmp_path / "site").exists()


def test_comparison_bar_widths_come_from_the_counts_and_are_not_global_tokens(monkeypatch):
    source = self_source()
    monkeypatch.setattr(index, "SELF_COVERAGE_LINES", (70, 141))
    files = build.build_site(SitePlan(title="Report", drills=(source,), spot=SpotInput(1, ())))
    page, css = files.files["index.html"].decode(), files.files["rr.css"].decode()
    assert "executable lines of parser.py ran" in page
    assert "drilled promises with a caught change" in page
    assert "4 planted changes passed both test gates" in page
    assert "width: 49.6%" in css and "width: 33.3%" in css
    assert "--rr-coverage:" not in css and "--rr-guarded:" not in css
    plain = build.build_site(SitePlan(title="Other")).files["rr.css"].decode()
    assert "49.6%" not in plain and "33.3%" not in plain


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


def test_source_gutters_cannot_fuse_with_allowed_code_in_the_independent_scan():
    privacy = Privacy(identifiers=frozenset({"result"}))
    with allow.using(privacy):
        markup = spotpage._block(("result = 1", "return result"), NumberLedger())
    assert scan.violations({"spot.html": markup.encode("utf-8")}, privacy=privacy) == []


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
