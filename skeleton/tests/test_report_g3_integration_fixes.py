"""Regressions for group-three provenance, rebuilds and source links."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from _report_g3 import OPS_PATH, fake_blob, g3_plan, ops_text, spot_drill_dict, write_rabbit_folder
from _report_site import powershell_words, shown_commands
from _report_support import drill_record_bytes, make_repo, parse_page, temp_folder
from redrabbit.report import build, cli
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger


def test_harden_link_must_match_the_drill_hash():
    plan = g3_plan()
    harden = dataclasses.replace(plan.hardens[0], view=dataclasses.replace(plan.hardens[0].view, record_sha256="9" * 64))
    with pytest.raises(ValueError, match="sha256|checksum|match"):
        build.build_site(dataclasses.replace(plan, hardens=(harden,)))


def test_spot_how_names_blob_provenance_for_visible_decoy_digits():
    files = build.build_site(g3_plan())
    page = files.files["how.html"].decode("utf-8")
    assert "unchanged code excerpts" in page
    assert "base_commit" in page and "--repo" in page
    assert "Every number on this site comes from a record file." not in page


def test_every_visible_spot_digit_is_sourced_from_records_counts_or_committed_code(monkeypatch):
    plan = g3_plan()
    unique = "987654321098765432109876543210"
    blob = ops_text().replace("8", unique)
    plan = dataclasses.replace(plan, spot=dataclasses.replace(plan.spot, rounds=tuple(
        dataclasses.replace(rnd, decoy_lines=tuple(line.replace("8", unique) for line in rnd.decoy_lines))
        for rnd in plan.spot.rounds
    )))
    ledger = NumberLedger()
    monkeypatch.setattr(build, "NumberLedger", lambda: ledger)
    files = build.build_site(plan)
    record_digits = set(re.findall(r"\d+", "\n".join(s.source.data.decode("utf-8") for s in (*plan.drills, *plan.hardens))))
    counts = {str(number) for number, _ in ledger.entries()}
    blob_digits = set(re.findall(r"\d+", blob))
    for rnd in plan.spot.rounds:
        assert "\n".join(rnd.decoy_lines) in blob
    page = parse_page(files.files["spot.html"].decode("utf-8"))
    digits = {number for node in page.text_nodes for number in re.findall(r"\d+", node)}
    assert unique in digits - record_digits - counts
    assert digits <= record_digits | counts | blob_digits


@pytest.mark.parametrize("path", ["rabbits with 'quotes'", "x;$(&echo)", "C:/private/folder", "alice@example.com", "Credits (32.50 of 50)", "private\nfolder", "caf\u00e9", OUTSIDE])
def test_spot_rebuild_inputs_are_exact_or_named_private_templates(path):
    page = build.build_site(g3_plan(), spot_paths=(path, path, path)).files["how.html"].decode("utf-8")
    words = powershell_words(shown_commands(page)[0])
    for flag, placeholder in (("--spot", "<spot>"), ("--rabbits", "<rabbits>"), ("--repo", "<repo>")):
        argument = words[words.index(flag) + 1]
        if path in ("rabbits with 'quotes'", "x;$(&echo)"):
            assert argument == path
        else:
            assert argument == placeholder
            assert "command is a template" in page


def test_printed_spot_command_rebuilds_the_exact_site(monkeypatch, capsys):
    with temp_folder("rr-g3-rebuild-") as tmp:
        repo = make_repo(tmp, {OPS_PATH: ops_text()})
        record = spot_drill_dict(repo.base_commit)
        records = repo.path / "records"
        records.mkdir()
        (records / "drill.json").write_bytes(drill_record_bytes(record))
        write_rabbit_folder(repo.path / "rabbits", record)
        with monkeypatch.context() as context:
            context.chdir(repo.path)
            args = ["--out", "docs", "--drill", "records/drill.json", "--spot", "records/drill.json", "--rabbits", "rabbits", "--repo", "."]
            assert cli.main(args) == 0
            before = {p.name: p.read_bytes() for p in (repo.path / "docs").iterdir()}
            page = before["how.html"].decode("utf-8")
            commands = shown_commands(page)
            words = powershell_words(commands[-1])
            assert words[:3] == ["python", "-m", "redrabbit.report"]
            assert cli.main(words[3:]) == 0, capsys.readouterr().err
            assert "--spot" in words and "--rabbits" in words and "--repo" in words
            assert before == {p.name: p.read_bytes() for p in (repo.path / "docs").iterdir()}


def test_printed_spot_command_uses_the_output_root_for_nested_source_repositories(monkeypatch, capsys):
    with temp_folder("rr-g3-nested-rebuild-") as root:
        (root / ".git").mkdir()
        nested = root / "nested"
        (nested / ".git").mkdir(parents=True)
        record = spot_drill_dict()
        records = nested / "records"
        records.mkdir()
        (records / "drill.json").write_bytes(drill_record_bytes(record))
        write_rabbit_folder(root / "rabbits", record)
        monkeypatch.setattr(cli.gitblob, "BlobReader", lambda repo, commit: fake_blob)
        with monkeypatch.context() as context:
            context.chdir(root)
            args = ["--out", "docs", "--drill", "nested/records/drill.json", "--spot", "nested/records/drill.json", "--rabbits", "rabbits", "--repo", "."]
            assert cli.main(args) == 0, capsys.readouterr().err
            how = (root / "docs" / "how.html").read_text(encoding="utf-8")
            words = powershell_words(shown_commands(how)[1])
            assert cli.main(words[3:]) == 0, capsys.readouterr().err
            assert words[words.index("--drill") + 1] == "nested/records/drill.json"


@pytest.mark.parametrize("name", ["test_report_golden.py", "test_report_props.py"])
def test_modified_group_three_tests_end_with_lf(name):
    data = Path(__file__).with_name(name).read_bytes()
    assert data.endswith(b"\n")


def test_golden_test_docstring_contains_real_linebreaks():
    data = Path(__file__).with_name("test_report_golden.py").read_text(encoding="utf-8")
    docstring = data.split('"""', 2)[1]
    assert re.search(r"\\n", docstring) is None
