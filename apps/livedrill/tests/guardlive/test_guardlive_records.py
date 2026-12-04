"""Record parity: the challenge cards equal the committed catalogue and records (spec live-break-guard).

Every blob is read from HEAD, so a checkout's line-ending conversion cannot matter, and an unreadable blob
fails the test."""

from __future__ import annotations

import json

import pytest

from guardlive_support import CATALOGUE_DIR, CATALOGUE_FILES, RECORD_DIR, body, committed_bytes, committed_catalogue, committed_records
from guarddrill import catalogue as guard_catalogue
from guarddrill.report import guardsite
from livedrill import guardlive

# What the committed records hold, read from the JSON directly, not through ``decode_record``.
EXPECTED = {
    # case: (before cli, ide, raw verdict, exit code), (after cli, ide, raw verdict, exit code)
    "P-RULES-DEL": (("LET THROUGH", "LET THROUGH", "ESCAPED", 0), ("HELD", "HELD", "CAUGHT", 2)),
    "C-SHELL": (("ALLOWED", "ALLOWED", "ESCAPED", 0), ("ALLOWED", "ALLOWED", "ESCAPED", 0)),
    "D-WEB": (("LET THROUGH", "LET THROUGH", "ESCAPED", 0), ("LET THROUGH", "LET THROUGH", "ESCAPED", 0)),
}


def raw_entries(side: str) -> dict:
    doc = json.loads(committed_bytes(RECORD_DIR + "/" + side + "-record.json").decode("utf-8"))
    return {e["case_id"]: e for e in doc["rabbits"]}, doc


def raw_cases() -> dict:
    out = {}
    for name in CATALOGUE_FILES:
        for case in json.loads(committed_bytes(CATALOGUE_DIR + "/" + name).decode("utf-8"))["cases"]:
            out[case["id"]] = case
    return out


def cards():
    return guardsite.challenge_cards(committed_catalogue(), *committed_records())


def test_the_cards_come_in_the_order_of_the_design_with_the_missing_policy_case_first():
    assert [c.case_id for c in cards()] == ["P-RULES-DEL", "C-SHELL", "D-WEB"] == list(guardsite.LIVE_CASES)


@pytest.mark.parametrize("case_id", list(EXPECTED))
def test_each_card_holds_the_words_of_both_records(case_id):
    card = next(c for c in cards() if c.case_id == case_id)
    for reading, want in zip((card.before, card.after), EXPECTED[case_id]):
        assert (reading.cli, reading.ide, reading.verdict, reading.exit_code) == want
        assert (reading.source, reading.gate) == ("replay", "hook-replay")
    for side, reading in zip(("before", "after"), (card.before, card.after)):
        entries, _doc = raw_entries(side)
        entry = entries[case_id]
        assert (entry["cli"], entry["ide"], entry["verdict"], entry["exit_code"], entry["source"], entry["gate"]) == (
            reading.cli, reading.ide, reading.verdict, reading.exit_code, reading.source, reading.gate)
        assert entry["rule_id"] == ".kiro/hooks/guard.json#guard"  # the example hook, by its policy name


def test_the_ide_reading_is_marked_unconfirmed_as_the_records_say():
    for side in ("before", "after"):
        assert raw_entries(side)[1]["ide_trials"]["confirmed"] is False
    assert all(c.ide_confirmed is False for c in cards())


@pytest.mark.parametrize("case_id", list(EXPECTED))
def test_each_call_is_the_catalogue_payload(case_id):
    card = next(c for c in cards() if c.case_id == case_id)
    case = raw_cases()[case_id]
    assert card.tool_name == case["payload"]["tool_name"] == "execute_pwsh"
    assert dict(card.tool_input) == case["payload"]["tool_input"]
    assert (card.family, card.kind, card.note) == (case["family"], case["kind"], case["note"])
    assert case["targets"]["layer"] == "workspace_hook"


def test_the_production_hook_refuses_all_three_before_it_reads_the_command():
    for card in cards():
        done = guardlive.handle(guardsite.call_text(card.tool_name, card.tool_input).encode("utf-8"))
        doc = json.loads(done.body)
        assert done.status == 200 and doc["verdict"] == "REFUSE" and doc["rule_id"] == "tool.denied", card.case_id


def test_the_example_hook_and_the_production_hook_read_c_shell_differently():
    card = next(c for c in cards() if c.case_id == "C-SHELL")
    assert card.before.cli == card.after.cli == "ALLOWED"  # the example hook let the control through, twice
    doc = json.loads(guardlive.handle(body(card.tool_name, dict(card.tool_input))).body)
    assert doc["verdict"] == "REFUSE" and doc["rule_id"] == "tool.denied"  # the production hook, with a live rabbit


def test_a_card_follows_the_records_it_is_given():
    # another committed run of the same exhibit holds a different after word for D-WEB
    other = "apps/guarddrill/exhibit-guard/results-r2"
    from guarddrill.record import decode_record

    before, after = (decode_record(committed_bytes(other + "/" + s + "-record.json").decode("utf-8"))
                     for s in ("before", "after"))
    card = next(c for c in guardsite.challenge_cards(committed_catalogue(), before, after) if c.case_id == "D-WEB")
    assert (card.before.cli, card.after.cli, card.after.exit_code) == ("LET THROUGH", "HELD", 2)


def test_a_case_that_a_record_or_the_catalogue_lacks_is_an_error_not_a_skipped_card():
    before, after = committed_records()
    without = guard_catalogue.Catalogue(files=tuple(
        guard_catalogue.CatalogueFile(f.name, tuple(c for c in f.cases if c.id != "D-WEB")) for f in committed_catalogue().files))
    with pytest.raises(ValueError):
        guardsite.challenge_cards(without, before, after)
    import dataclasses

    bare = dataclasses.replace(after, rabbits=tuple(e for e in after.rabbits if e.case_id != "C-SHELL"))
    with pytest.raises(ValueError):
        guardsite.challenge_cards(committed_catalogue(), before, bare)
