"""R6, R7: records, the night-over-night comparison and the report text (P5 to P10)."""

from __future__ import annotations

import random
import re

import pytest
from hypothesis import given, settings, strategies as st

from graveyard_shift.records import CAUGHT, DID_NOT_RUN, ESCAPED, RecordError, parse_record
from graveyard_shift.report import MAX_ITEMS, build_failure_report, build_report, compare, night_title, totals
from graveyard_shift.scrub import find_leaks

from conftest import sample

A = "20261124T020003Z"
B = "20261125T020005Z"
PATHISH = re.compile(r"[A-Za-z]:[\\/]|\\\\|/home/|/Users/|@example|token=abcd")


@pytest.fixture(scope="module")
def night_a():
    return parse_record(sample("night-a"))


@pytest.fixture(scope="module")
def night_b():
    return parse_record(sample("night-b"))


def test_parse_counts_and_controls(night_a, night_b):
    assert night_a.gates == ("examples", "full")
    assert [r.rabbit_id for r in night_a.counted] == ["r1", "r2", "r3"]
    assert night_a.controls == 1
    assert night_a.commit == "aaaaaaaaaaaa"
    assert night_b.not_drilled == 0
    assert len(night_b.counted) == 4


def test_totals_equal_a_direct_count(night_a, night_b):
    assert totals(night_a) == {
        "examples": {"caught": 2, "escaped": 1, "did_not_run": 0, "total": 3},
        "full": {"caught": 1, "escaped": 2, "did_not_run": 0, "total": 3},
    }
    assert totals(night_b)["full"] == {"caught": 2, "escaped": 1, "did_not_run": 1, "total": 4}


def test_comparison_calls_out_the_gate_that_fell_asleep(night_a, night_b):
    cmp_ = compare(night_b, night_a)
    assert [(e["rabbit_id"], e["gate"], e["now"]) for e in cmp_["fell_asleep"]] == [("r1", "examples", ESCAPED)]
    assert [(e["rabbit_id"], e["gate"]) for e in cmp_["woke_up"]] == [("r2", "full")]
    assert cmp_["paired"] == 2, "r3 changed patch id and r4 is new, so neither is paired"
    assert cmp_["code_changed"] is True


def test_report_text_for_a_second_night(night_a, night_b):
    rep = build_report("demo", B, night_b, night_a, A, credits_used=False)
    text = rep.text
    assert text.index("## Fell asleep (1)") < text.index("## Totals")
    assert "examples caught r1 (AC-1) last night and now says escaped" in text
    assert "## Woke up (1)" in text and "full now catches r2" in text
    assert "r3 (AC-3) got past examples, full" in text
    assert "- examples: caught 2, escaped 2, did not run 0 (of 4)" in text
    assert "Kiro credits: none used." in text
    assert "The code changed between the nights" in text
    assert "ctl-1" not in text
    assert rep.data["fell_asleep"][0]["rabbit_id"] == "r1"
    assert rep.data["status"] == "ok" and rep.data["previous_night"] == A


def test_secret_like_claims_never_swallow_later_verdict_rows():
    claims = [
        "Rejects a request without the auth token:",
        "Retries on a 503",
        "Keeps the session password =",
        "Logs each failure",
    ]
    rabbits = [
        {"rabbit_id": f"rr-{i:04d}", "promise_id": f"AC-{i}", "patch_id": f"p{i}", "claim": claim}
        for i, claim in enumerate(claims)
    ]
    prev, cur = [
        parse_record({
            "rabbits": rabbits,
            "answers": [
                {"rabbit_id": r["rabbit_id"], "gate": "examples", "answer": {"verdict": verdict}}
                for r in rabbits
            ],
        })
        for verdict in ("CAUGHT", "ESCAPED")
    ]
    rep = build_report("demo", B, cur, prev, A, False)
    assert rep.data["fell_asleep_count"] == rep.data["got_through_count"] == 4
    fell, through = rep.text.split("## Fell asleep (4)\n")[1].split("## Got through (4)\n")
    through = through.split("## Totals")[0]
    for section in (fell, through):
        rows = [line for line in section.splitlines() if line.startswith("- ")]
        assert len(rows) == 4
        for rabbit, row in zip(rabbits, rows):
            assert rabbit["rabbit_id"] in row and rabbit["promise_id"] in row
    assert rep.data["totals"]["examples"] == {"caught": 0, "escaped": 4, "did_not_run": 0, "total": 4}


def test_report_has_no_path_secret_or_log_text(night_b):
    rep = build_report("demo", B, night_b, None, None, credits_used=False)
    assert not PATHISH.search(rep.text)
    assert find_leaks(rep.text) == []
    assert "FAILED" not in rep.text and "stdout" not in rep.text.lower()
    assert "bob" not in rep.text and "alice" not in rep.text


def test_first_night(night_a):
    rep = build_report("demo", A, night_a, None, None, credits_used=False)
    assert "First night" in rep.text
    assert "Fell asleep" not in rep.text and "Woke up" not in rep.text
    assert rep.data["first_night"] is True and rep.data["fell_asleep"] == []


def test_no_change_when_comparing_a_record_with_itself(night_a):
    cmp_ = compare(night_a, night_a)
    assert cmp_["fell_asleep"] == [] and cmp_["woke_up"] == [] and cmp_["code_changed"] is False
    rep = build_report("demo", B, night_a, night_a, A, False)
    assert "None. No gate that caught a paired rabbit last night let it escape tonight." in rep.text
    assert "Not compared" not in rep.text


def _night(r1_examples):
    """Two paired rabbits. r2 makes the examples gate run on the night; r1's own examples verdict varies."""
    answers = [
        {"rabbit_id": "r1", "gate": "full", "answer": {"verdict": "CAUGHT"}},
        {"rabbit_id": "r2", "gate": "full", "answer": {"verdict": "CAUGHT"}},
        {"rabbit_id": "r2", "gate": "examples", "answer": {"verdict": "CAUGHT"}},
    ]
    if r1_examples is not None:
        answers.append({"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": r1_examples}})
    return parse_record({
        "rabbits": [
            {"rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1", "claim": "a bug"},
            {"rabbit_id": "r2", "promise_id": "AC-2", "patch_id": "p2", "claim": "b bug"},
        ],
        "answers": answers,
        "base_commit": "a" * 40,
    })


@pytest.mark.parametrize("did_not_run", ["DID_NOT_RUN", "PASS", None], ids=["did_not_run", "unknown", "no_answer"])
def test_a_gate_that_did_not_run_for_the_rabbit_on_one_night_is_no_change(did_not_run):
    caught, idle = _night("CAUGHT"), _night(did_not_run)
    assert "examples" in caught.gates and "examples" in idle.gates, "the gate ran on both nights"
    assert idle.verdict(idle.counted[0], "examples") == DID_NOT_RUN
    for cur, prev in ((idle, caught), (caught, idle)):  # CAUGHT to DID_NOT_RUN, and back
        cmp_ = compare(cur, prev)
        assert cmp_["fell_asleep"] == [] and cmp_["woke_up"] == []
        assert cmp_["not_compared"] == 1
        text = build_report("demo", B, cur, prev, A, False).text
        assert "## Fell asleep (0)" in text and "Woke up" not in text
        assert "Not compared: 1 verdict(s)" in text


def test_escaped_and_caught_across_nights_are_still_reported():
    escaped, caught = _night("ESCAPED"), _night("CAUGHT")
    assert [(e["rabbit_id"], e["was"], e["now"]) for e in compare(escaped, caught)["fell_asleep"]] == [("r1", CAUGHT, ESCAPED)]
    assert [(e["rabbit_id"], e["was"], e["now"]) for e in compare(caught, escaped)["woke_up"]] == [("r1", ESCAPED, CAUGHT)]


def test_an_escaped_claim_with_a_root_path_and_a_full_name_is_scrubbed():
    raw = {
        "rabbits": [{
            "rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1",
            "claim": "Drops the cache in /data when Ada Lovelace logs in; see /workspace too.",
        }],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
    }
    text = build_report("demo", B, parse_record(raw), None, None, False).text
    assert "## Got through (1)" in text
    for leaked in ("/data", "/workspace", "Ada", "Lovelace"):
        assert leaked not in text, leaked
    assert "[path]" in text and "[name]" in text and "Drops the cache in" in text


@pytest.mark.parametrize(
    "claim,gone",
    [
        (r"Reads \Users\ada\secrets\key.txt", ["secrets", "key.txt", "\\Users"]),
        (r"Fails under C:\Users\Ada Lovelace\Documents\proj", ["Lovelace", "Documents", "proj"]),
        ("Sends Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l", ["YWxhZGRpbjpvcGVuc2VzYW1l"]),
    ],
)
def test_posted_report_does_not_leak_rooted_paths_spaced_paths_or_basic_auth(claim, gone):
    """CROSSCHECK blocker B: each line went through parse_record and build_report and was posted."""
    raw = {
        "rabbits": [{"rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1", "claim": claim}],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
    }
    text = build_report("demo", B, parse_record(raw), None, None, False).text
    assert "## Got through (1)" in text
    assert find_leaks(text) == []
    for token in gone:
        assert token not in text, (claim, token)


def test_report_json_lists_are_bounded_but_counts_are_true():
    """CROSSCHECK blocker A: report.json stores at most MAX_ITEMS entries per list, with the full
    counts alongside, so the file stays small however many rabbits escape."""
    import json as _json

    rabbits, answers = [], []
    for k in range(300):
        rid = f"rr-{k:03d}"
        rabbits.append({"rabbit_id": rid, "promise_id": f"AC-{k}", "patch_id": f"p{k}", "claim": "x" * 50})
        answers.append({"rabbit_id": rid, "gate": "examples", "answer": {"verdict": "ESCAPED"}})
    view = parse_record({"rabbits": rabbits, "answers": answers, "base_commit": "a" * 40})
    rep = build_report("demo", B, view, None, None, False)
    assert len(rep.data["got_through"]) <= MAX_ITEMS
    assert rep.data["got_through_count"] == 300
    assert "## Got through (300)" in rep.text
    assert len(_json.dumps(rep.data)) < 20_000  # far below the 200k read cap, regardless of count


def test_credits_line_says_used(night_a):
    rep = build_report("demo", A, night_a, None, None, credits_used=True)
    assert "Kiro credits: USED." in rep.text
    assert rep.data["credits_used"] is True


def test_failure_report_has_category_and_exit_code_only():
    rep = build_failure_report("demo", A, "input_rejected", 2, False)
    assert "NIGHT FAILED: input_rejected. Exit code: 2." in rep.text
    assert "No counts are shown" in rep.text
    assert build_failure_report("demo", A, "weird<script>", None, False).data["category"] == "failed"
    assert "Exit code: none" in build_failure_report("demo", A, "timeout", None, True).text


def test_hostile_label_and_title_cannot_leak():
    rep = build_failure_report("C:\\Users\\bob\\x token=abcdef123456", "bad id", "failed", 1, False)
    assert find_leaks(rep.text) == []
    assert "unknown time" in rep.text and "bob" not in rep.text
    assert night_title("20261125T020005Z") == "2026-11-25 02:00 UTC"


@pytest.mark.parametrize(
    "raw",
    [None, [], "x", {}, {"rabbits": [], "answers": "no"}, {"rabbits": {}, "answers": []}],
)
def test_bad_records_raise_record_error(raw):
    with pytest.raises(RecordError):
        parse_record(raw)


def test_odd_entries_inside_a_record_are_skipped_not_fatal():
    view = parse_record({
        "rabbits": [1, "x", {"rabbit_id": 5}, {"rabbit_id": "r1", "promise_id": 7, "claim": None, "patch_id": 3}],
        "answers": [None, {"rabbit_id": "r1", "gate": "nope"}, {"rabbit_id": "zzz", "gate": "full"},
                    {"rabbit_id": "r1", "gate": "full", "answer": "str"}],
        "plant_errors": "x", "skipped_rabbit_ids": 4, "base_commit": 9,
    })
    assert view.commit == "unknown"
    assert view.verdicts == {(("r1", ""), "full"): DID_NOT_RUN}


def test_plant_errors_and_skipped_rabbits_are_not_counted():
    raw = sample("night-a")
    raw["plant_errors"] = {"r1": "patch did not apply"}
    raw["skipped_rabbit_ids"] = ["r2"]
    view = parse_record(raw)
    assert [r.rabbit_id for r in view.counted] == ["r3"]
    assert view.not_drilled == 2


# ---------------------------------------------------------------- properties

VERDICTS = ["CAUGHT", "ESCAPED", "DID_NOT_RUN", "caught", "PASS", "", None, 7]
GATES = ["examples", "full", "reviewer"]


@st.composite
def records(draw, hostile=False):
    n = draw(st.integers(0, 6))
    claim = st.text(max_size=80) if hostile else st.just("a bug")
    rabbits = [
        {"rabbit_id": f"r{i}", "promise_id": f"AC-{i}", "patch_id": f"p{i}", "claim": draw(claim), "status": "planted"}
        for i in range(n)
    ]
    answers = []
    for i in range(n):
        for gate in draw(st.lists(st.sampled_from(GATES), max_size=5)):
            answers.append({"rabbit_id": f"r{i}", "gate": gate, "seed": 0, "answer": {"verdict": draw(st.sampled_from(VERDICTS))}})
    return {"rabbits": rabbits, "answers": answers, "base_commit": draw(st.sampled_from(["a" * 40, "b" * 40]))}


@settings(max_examples=120, deadline=None)
@given(records())
def test_property_counts_add_up_and_match_a_direct_count(raw):
    view = parse_record(raw)
    for gate, t in totals(view).items():
        assert t["caught"] + t["escaped"] + t["did_not_run"] == t["total"] == len(view.counted)
        direct = {CAUGHT: 0, ESCAPED: 0, DID_NOT_RUN: 0}
        for r in view.counted:
            seeds = [a["answer"]["verdict"] for a in raw["answers"] if a["rabbit_id"] == r.key[0] and a["gate"] == gate]
            direct[CAUGHT if "CAUGHT" in seeds else ESCAPED if "ESCAPED" in seeds else DID_NOT_RUN] += 1
        assert (t["caught"], t["escaped"], t["did_not_run"]) == (direct[CAUGHT], direct[ESCAPED], direct[DID_NOT_RUN])


@settings(max_examples=80, deadline=None)
@given(records(), st.integers(0, 10**6))
def test_property_answer_order_does_not_change_verdicts(raw, seed):
    shuffled = dict(raw, answers=list(raw["answers"]))
    random.Random(seed).shuffle(shuffled["answers"])
    assert parse_record(raw).verdicts == parse_record(shuffled).verdicts


@settings(max_examples=80, deadline=None)
@given(records())
def test_property_unrecognised_verdicts_are_never_caught(raw):
    view = parse_record(raw)
    for a in raw["answers"]:
        if a["answer"]["verdict"] != "CAUGHT":
            continue
    for (key, gate), verdict in view.verdicts.items():
        if verdict == CAUGHT:
            assert any(
                a["rabbit_id"] == key[0] and a["gate"] == gate and a["answer"]["verdict"] == "CAUGHT" for a in raw["answers"]
            )


@settings(max_examples=120, deadline=None)
@given(records(), records())
def test_property_fell_asleep_and_woke_up_are_sound_and_disjoint(raw_a, raw_b):
    prev, cur = parse_record(raw_a), parse_record(raw_b)
    cmp_ = compare(cur, prev)
    fell = {(e["rabbit_id"], e["gate"]) for e in cmp_["fell_asleep"]}
    woke = {(e["rabbit_id"], e["gate"]) for e in cmp_["woke_up"]}
    assert not fell & woke
    for e in cmp_["fell_asleep"]:
        assert e["was"] == CAUGHT and e["now"] == ESCAPED, "both verdicts come from a gate that ran"
    for e in cmp_["woke_up"]:
        assert e["was"] == ESCAPED and e["now"] == CAUGHT, "both verdicts come from a gate that ran"
    prev_keys = {r.key: r for r in prev.counted}
    idle = sum(
        1 for r in cur.counted if r.key in prev_keys for g in cmp_["shared_gates"]
        if DID_NOT_RUN in (prev.verdict(prev_keys[r.key], g), cur.verdict(r, g))
    )
    assert cmp_["not_compared"] == idle
    same = compare(cur, cur)
    assert same["fell_asleep"] == [] and same["woke_up"] == []


@settings(max_examples=120, deadline=None)
@given(records(hostile=True), records(hostile=True))
def test_property_reports_never_leak(raw_a, raw_b):
    prev, cur = parse_record(raw_a), parse_record(raw_b)
    text = build_report("demo", B, cur, prev, A, False).text
    assert find_leaks(text) == []
    assert find_leaks(build_report("demo", B, cur, None, None, True).text) == []


@settings(max_examples=60, deadline=None)
@given(st.text(max_size=100), st.text(max_size=100))
def test_property_hostile_claims_and_ids_never_leak(claim, promise):
    raw = {
        "rabbits": [{
            "rabbit_id": "r1", "promise_id": promise, "patch_id": "p",
            "claim": claim + " C:\\Users\\bob\\x token=abcd1234 /home/alice/p.py /data Ada Lovelace",
        }],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
    }
    text = build_report("demo", B, parse_record(raw), None, None, False).text
    assert find_leaks(text) == [] and "bob" not in text and "alice" not in text
    assert "/data" not in text and "Lovelace" not in text


# ---------------------------------------------------------------- RECHECK blockers E, F (posted)

@pytest.mark.parametrize(
    "claim,gone",
    [
        ("redis://:s3cretpass@cache:6379", ["s3cretpass"]),
        ("https://ada:hunter2@localhost:8080/x", ["hunter2"]),
        ("mongodb://admin:Pa55word@mongo:27017", ["Pa55word"]),
        ("Backs up to server1:/home/ada/backup nightly", ["home", "ada", "backup"]),
        ("rsync to 10.0.0.5:/home/ada/data", ["home", "ada", "data"]),
        ("Mails ad\u00e4@example.com on failure", ["ad\u00e4"]),
        ("Mails jose.garc\u00eda@example.com", ["garc\u00eda"]),
    ],
)
def test_posted_report_does_not_leak_url_credentials_host_paths_or_unicode_email(claim, gone):
    raw = {
        "rabbits": [{"rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1", "claim": claim}],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
    }
    text = build_report("demo", B, parse_record(raw), None, None, False).text
    assert "## Got through (1)" in text
    assert find_leaks(text) == []
    for token in gone:
        assert token not in text, (claim, token)
