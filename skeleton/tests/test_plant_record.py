"""Tests for planter.plantrecord: the Planter_Record codec and load_not_tested."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.inputs import InputError
from redrabbit.outfiles import write_text_file
from redrabbit.planter import plantrecord as pr
from redrabbit.planter.states import PromiseFacts, promise_state
from redrabbit.records import Promise

SHA = "a" * 64
COMMIT = "b" * 40
OTHER_COMMIT = "c" * 40


def run_summary(outcome: str = "green", failing: tuple[str, ...] = ()) -> pr.RunSummary:
    return pr.RunSummary(0 if outcome == "green" else 1, 3, 3, failing, outcome, 0.5)


def witness(valid: bool = True) -> pr.WitnessEntry:
    runs = tuple(run_summary() for _ in range(3))
    return pr.WitnessEntry(
        file="witnesses/test_w1.py",
        original_file="witnesses/original/test_w1.py",
        sha256=SHA,
        valid=valid,
        invalid_reason="" if valid else "red on base",
        runs=runs,
        pruned=(pr.PrunedTest("test_s2_x", "AssertionError: 1 != 2"),),
        pruned_runs=runs,
        card=pr.CardRef("witnesses/card_w1.json", ("S1: empty input",)),
        combined=run_summary(),
    )


def rabbit(promise_id: str = "AC-1", quote: str = "returns the value", uncovered: tuple[str, ...] = ()) -> pr.RabbitEntry:
    iso = pr.IsolationResult(
        "partial" if uncovered else "pass",
        ("AC-2",),
        uncovered,
        (pr.OtherWitness("AC-2", "witnesses/test_w2.py", 0, "green"),),
    )
    return pr.RabbitEntry(
        rabbit_id=f"p1-{promise_id}-r1",
        promise_id=promise_id,
        diff=f"p1-{promise_id}-r1.diff",
        slot="candidate-1",
        bug_shape="change_numeric_literal",
        shape_reason="",
        situation="S1: empty input",
        quote=quote,
        quote_given=f"`{quote}`",
        witness_file="witnesses/test_w1.py",
        witness_before=pr.WitnessBefore("passed", tuple(run_summary() for _ in range(3))),
        witness_after=pr.WitnessAfter("failed", 1, ("test_s1_empty",)),
        proof=pr.ProofResult("pass", "pass", iso, "pass"),
    )


def valid_entry(pid: str = "AC-1", position: int = 1, **kw) -> pr.PromiseEntry:
    text = f"{position}. **[{pid}] T** - the call returns the value"
    return pr.PromiseEntry(pid, position, text, pr.STATE_VALID, None, "", witness(), (rabbit(pid, **kw),), ())


def not_tested(pid: str, position: int, code: str = "no witness", reason: str = "no file") -> pr.PromiseEntry:
    rejected = pr.RejectedEntry(
        "p2-x-r1", pid, "isolation", "collateral", (pr.CollateralWitness("AC-1", "w.py", ("t1",)),), "rejected/p2-x-r1.diff"
    )
    return pr.PromiseEntry(pid, position, f"{position}. text", pr.STATE_NOT_TESTED, code, reason, None, (), (rejected,))


def strip_entry() -> pr.StripEntry:
    return pr.StripEntry(2, ("tests/a.py", "tests/b.py"), ("tests",), (".kiro/hooks/h.json",))


def make_record(promises=None, isolation: str = "full") -> pr.PlanterRecord:
    reading = pr.CreditReading("t", {"plan": pr.Figure(32.5, 50.0), "k": pr.Figure(0.0, 4000.0)}, "")
    after = pr.CreditReading("t2", {"plan": pr.Figure(32.5, 50.0), "k": pr.Figure(0.49, 4000.0)}, "")
    return pr.PlanterRecord(
        run=pr.RunInfo(
            status="completed", spec_folder=".kiro/specs/x", base_commit=COMMIT, requirements_sha256=SHA,
            per_promise=3, promises=("AC-1",), controls=True, kiro_cli=("kiro-cli",),
            started_at="2026-11-22T10:00:00Z", ended_at="2026-11-22T11:00:00Z",
            python="3.12.1", pytest="8.0", hypothesis="6.150.0", git="2.44",
            test_path_rule="1: text", source_rule="1: text", isolation=isolation,
            isolation_notes=pr.ISOLATION_NOTES, notes=(pr.BUG_SHAPE_NOTE,),
        ),
        strip=pr.StripInfo(strip_entry(), strip_entry(), None, strip_entry()),
        promises=tuple(promises) if promises is not None else (valid_entry(), not_tested("AC-2", 2)),
        controls=(pr.ControlEntry("control", "loud", "ctl-loud-1", "AC-1", "CAUGHT", True, "", "ok",
                                  {"applies": "pass"}, [], None),),
        sessions=(pr.SessionEntry("witness", "AC-1", "red-rabbit-witness", ("chat", "sha256:ab"), "ran", True,
                                  "", 12.5, "out", ("pid 7",)),),
        cost=pr.CostBlock(pr.SessionCounts(1, 0, 0, 1), reading, after, {"plan": 0.0, "k": 0.49}, 0.49,
                          ("chat", "--no-interactive", "--trust-workspace", "/usage")),
        headcount=pr.HeadcountFigures("passed", 2, 2, "ok"),
    )


def write_record(folder: Path, rec: pr.PlanterRecord) -> Path:
    path = folder / pr.RECORD_FILE
    write_text_file(path, pr.dumps(rec))
    return path


# ------------------------------------------------------------------- fields


def test_record_holds_the_fields_of_requirement_12() -> None:
    d = pr.record_to_dict(make_record())
    assert d["version"] == 1
    run = d["run"]
    assert run["spec_folder"] == ".kiro/specs/x" and run["base_commit"] == COMMIT
    assert run["requirements_sha256"] == SHA
    assert run["options"] == {"per_promise": 3, "promises": ["AC-1"], "controls": True, "kiro_cli": ["kiro-cli"]}
    assert set(run["versions"]) == {"python", "pytest", "hypothesis", "git"}
    assert set(run["rules"]) == {"test_path_rule", "source_rule"}
    assert "22 Nov 2026" in run["isolation_notes"] and "kiro-cli 3.5.0" in run["isolation_notes"]
    assert "claim of the agent" in run["notes"][0] and "16 names" in run["notes"][0]
    assert list(d["strip"]) == ["witness", "planter", "validity", "proof"]
    assert d["strip"]["validity"] is None
    assert set(d["strip"]["witness"]) == {"deleted_count", "deleted_first_200", "deleted_dirs", "deleted_hooks_first_200"}
    p1, p2 = d["promises"]
    assert [p1["promise_id"], p2["promise_id"]] == ["AC-1", "AC-2"] and p1["position"] == 1
    assert p1["state"] == "valid rabbits" and p1["reason_code"] is None and p1["reason"] == ""
    r = p1["rabbits"][0]
    assert r["slot"] == "candidate-1" and r["quote"] and r["quote_given"] != r["quote"]
    assert r["witness_before"]["result"] == "passed" and len(r["witness_before"]["runs"]) == 3
    assert r["witness_after"]["result"] == "failed" and r["witness_after"]["exit_code"] == 1
    assert r["proof"]["isolation"]["covered"] == ["AC-2"] and r["proof"]["isolation"]["uncovered"] == []
    w = p1["witness"]
    assert w["original_file"] == "witnesses/original/test_w1.py"
    assert w["pruned"] == [{"test_id": "test_s2_x", "first_failure_line": "AssertionError: 1 != 2"}]
    assert w["card"]["situations"] == ["S1: empty input"]
    assert p2["state"] == "NOT TESTED" and p2["reason_code"] == "no witness"
    assert p2["rejected"][0]["stage"] == "isolation" and p2["rejected"][0]["collateral"][0]["promise_id"] == "AC-1"
    s = d["sessions"][0]
    assert s["role"] == "witness" and s["escapes"] == ["pid 7"] and s["launched"] is True
    cost = d["cost"]
    assert cost["sessions_started"] == {"witness": 1, "planter": 0, "control": 0, "total": 1}
    assert cost["credit_readings"]["before"]["figures"]["plan"] == {"used": 32.5, "total": 50.0}
    assert cost["credits_by_name"] == {"plan": 0.0, "k": 0.49} and cost["credits_used"] == 0.49
    assert d["headcount"]["planted_count"] == 2
    assert d["controls"][0]["kind"] == "control"


def test_dumps_is_utf8_lf_no_bom_through_write_text_file(tmp_path: Path) -> None:
    rec = make_record([valid_entry(), not_tested("AC-2", 2, reason="caf\u00e9 \u2603")])
    path = write_record(tmp_path, rec)
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw and raw.endswith(b"}\n")
    assert raw == pr.dumps(rec).encode("utf-8")
    assert pr.loads(raw.decode("utf-8")) == rec


def test_legacy_clean_control_loads_unverified_without_changing_observations() -> None:
    d = pr.record_to_dict(make_record())
    control = d["controls"][0]
    control.update(mode="clean", rabbit_id="ctl-clean-1", expected_verdict="ESCAPED",
                   proof={"applies": "pass", "witnesses_green": "pass"},
                   arms={"examples": "ESCAPED", "full": "ESCAPED"},
                   path="controls/ctl-clean-1.diff")
    control.pop("semantic_status", None)
    control.pop("situation", None)
    loaded = pr.record_from_dict(d).controls[0]
    assert loaded.semantic_status == "unverified"
    assert loaded.situation == ""
    assert not loaded.valid
    assert loaded.proof == control["proof"] and loaded.arms == control["arms"]
    assert control["valid"] is True and "semantic_status" not in control
    saved = pr.record_to_dict(pr.record_from_dict(d))["controls"][0]
    assert saved["semantic_status"] == "unverified" and saved["valid"] is False


@pytest.mark.parametrize("mode", ["CLEAN", "LOUD", "", "other"])
def test_control_mode_must_be_one_of_the_record_choices(mode) -> None:
    d = pr.record_to_dict(make_record())
    d["controls"][0].update(mode=mode, valid=True)
    with pytest.raises(ValueError, match=r"controls\[0\]\.mode"):
        pr.record_from_dict(d)


@pytest.mark.parametrize("legacy", [False, True])
def test_clean_control_can_never_load_as_valid(legacy) -> None:
    d = pr.record_to_dict(make_record())
    d["controls"][0].update(mode="clean", valid=True, expected_verdict="ESCAPED")
    if legacy:
        d["controls"][0].pop("semantic_status", None)
        d["controls"][0].pop("situation", None)
    loaded = pr.record_from_dict(d).controls[0]
    assert loaded.valid is False and loaded.semantic_status == "unverified"


@pytest.mark.parametrize("status", ["verified", "clean", None, True])
def test_control_semantics_cannot_be_verified_without_a_signoff(status) -> None:
    d = pr.record_to_dict(make_record())
    d["controls"][0]["semantic_status"] = status
    with pytest.raises(ValueError, match="semantic_status"):
        pr.record_from_dict(d)


@pytest.mark.parametrize("situation", [
    "x" * 201, "first\nsecond", "first\rsecond", "first\r\nsecond", "first\n", "first\r",
    "first\vsecond", "first\fsecond", "first\x1csecond", "first\x1dsecond", "first\x1esecond",
    "first\x85second", "first\u2028second", "first\u2029second", " ", "\t", None, 1, [], {},
])
def test_control_situation_is_a_bounded_single_line(situation) -> None:
    d = pr.record_to_dict(make_record())
    d["controls"][0]["situation"] = situation
    with pytest.raises(ValueError, match=r"controls\[0\]\.situation"):
        pr.record_from_dict(d)


@pytest.mark.parametrize("situation", ["", "S1: the first call", "x" * 200])
def test_control_situation_boundary_and_legacy_empty_value_round_trip(situation) -> None:
    d = pr.record_to_dict(make_record())
    d["controls"][0]["situation"] = situation
    rec = pr.record_from_dict(d)
    assert rec.controls[0].situation == situation
    assert pr.loads(pr.dumps(rec)) == rec


def test_isolation_mark_partial_when_a_selected_promise_has_no_valid_witness() -> None:
    rec = make_record([valid_entry(), not_tested("AC-2", 2, "witness invalid", "red")], isolation="partial")
    assert pr.record_to_dict(rec)["run"]["isolation"] == "partial"
    assert pr.loads(pr.dumps(rec)).run.isolation == "partial"
    r = rabbit(uncovered=("AC-2",))
    assert pr.record_to_dict(make_record([pr.PromiseEntry("AC-1", 1, "t returns the value", "valid rabbits", None, "",
                                                          witness(), (r,), ())]))["promises"][0]["rabbits"][0][
        "proof"]["isolation"]["result"] == "partial"


def test_partial_isolation_needs_uncovered_and_pass_needs_none() -> None:
    d = pr.record_to_dict(make_record())
    iso = d["promises"][0]["rabbits"][0]["proof"]["isolation"]
    iso["result"] = "partial"
    with pytest.raises(ValueError, match="isolation.result"):
        pr.record_from_dict(d)


def test_a_promise_is_never_valid_rabbits_with_an_empty_list() -> None:
    d = pr.record_to_dict(make_record())
    d["promises"][0]["rabbits"] = []
    with pytest.raises(ValueError, match=r"promises\[0\]\.rabbits"):
        pr.record_from_dict(d)
    d = pr.record_to_dict(make_record())
    d["promises"][1]["state"] = "valid rabbits"
    with pytest.raises(ValueError, match=r"promises\[1\]"):
        pr.record_from_dict(d)


def test_quote_must_be_a_substring_of_the_promise_text() -> None:
    d = pr.record_to_dict(make_record())
    d["promises"][0]["rabbits"][0]["quote"] = "not in the text at all"
    with pytest.raises(ValueError, match="quote"):
        pr.record_from_dict(d)


def test_unknown_reason_code_and_stage_are_refused() -> None:
    d = pr.record_to_dict(make_record())
    d["promises"][1]["reason_code"] = "whatever"
    with pytest.raises(ValueError, match="reason_code"):
        pr.record_from_dict(d)
    d = pr.record_to_dict(make_record())
    d["promises"][1]["rejected"][0]["stage"] = "mystery"
    with pytest.raises(ValueError, match="stage"):
        pr.record_from_dict(d)


@pytest.mark.parametrize("mutate,field", [
    (lambda d: d.pop("cost"), "record.cost"),
    (lambda d: d.update(version=2), "record.version"),
    (lambda d: d.update(version=True), "record.version"),
    (lambda d: d["run"].update(base_commit="abc"), "run.base_commit"),
    (lambda d: d["run"]["options"].update(per_promise=-1), "per_promise"),
    (lambda d: d["sessions"][0].update(duration_seconds="x"), "duration_seconds"),
    (lambda d: d.update(extra=1), "record.extra"),
])
def test_loader_is_strict_and_names_the_field(mutate, field) -> None:
    d = pr.record_to_dict(make_record())
    mutate(d)
    with pytest.raises(ValueError, match=field.replace(".", r"\.")):
        pr.record_from_dict(d)


def test_loads_rejects_non_json_and_nan() -> None:
    with pytest.raises(ValueError, match="not JSON"):
        pr.loads("{")
    with pytest.raises(ValueError):
        pr.loads('{"version": NaN}')
    with pytest.raises(ValueError, match="record"):
        pr.loads("[]")


# ----------------------------------------------------------- load_not_tested


def criteria() -> list[Promise]:
    return [Promise("AC-1", "t", 1), Promise("AC-2", "t", 2)]


def test_load_not_tested_absent_file_is_empty(tmp_path: Path) -> None:
    res = pr.load_not_tested(tmp_path, criteria(), SHA, COMMIT)
    assert res.not_tested == {} and res.notices == ()


def test_load_not_tested_returns_code_and_reason(tmp_path: Path) -> None:
    write_record(tmp_path, make_record([valid_entry(), not_tested("AC-2", 2, "no witness", "agent wrote nothing"),
                                        not_tested("AC-9", 3, "not selected", "")]))
    res = pr.load_not_tested(tmp_path, criteria(), SHA, COMMIT)
    assert res.not_tested == {"AC-2": "no witness: agent wrote nothing"}
    assert res.notices == ()


def test_load_not_tested_code_only_when_reason_empty(tmp_path: Path) -> None:
    write_record(tmp_path, make_record([valid_entry(), not_tested("AC-2", 2, "not selected", "")]))
    assert pr.load_not_tested(tmp_path, criteria(), SHA, COMMIT).not_tested == {"AC-2": "not selected"}


@pytest.mark.parametrize("content", [b"\xff\xfe\x00", b"not json", b'{"version": 2}', b"[]"])
def test_load_not_tested_invalid_file_names_the_file(tmp_path: Path, content: bytes) -> None:
    (tmp_path / pr.RECORD_FILE).write_bytes(content)
    with pytest.raises(InputError, match="planter-record.json"):
        pr.load_not_tested(tmp_path, criteria(), SHA, COMMIT)


def test_load_not_tested_unreadable_file_names_the_file(tmp_path: Path) -> None:
    (tmp_path / pr.RECORD_FILE).mkdir()
    with pytest.raises(InputError, match="planter-record.json"):
        pr.load_not_tested(tmp_path, criteria(), SHA, COMMIT)


def test_load_not_tested_hash_mismatch_names_both_hashes_and_file(tmp_path: Path) -> None:
    write_record(tmp_path, make_record())
    other = "d" * 64
    with pytest.raises(InputError) as ei:
        pr.load_not_tested(tmp_path, criteria(), other, COMMIT)
    msg = str(ei.value)
    assert SHA in msg and other in msg and "planter-record.json" in msg


def test_load_not_tested_other_base_commit_is_a_notice(tmp_path: Path) -> None:
    write_record(tmp_path, make_record())
    res = pr.load_not_tested(tmp_path, criteria(), SHA, OTHER_COMMIT)
    assert len(res.notices) == 1
    assert COMMIT in res.notices[0] and OTHER_COMMIT in res.notices[0]
    assert res.not_tested == {"AC-2": "no witness: no file"}


def test_module_imports_no_other_planter_module() -> None:
    src = Path(pr.__file__).read_text(encoding="utf-8")
    assert "redrabbit.planter" not in src and "from . " not in src and "from .\n" not in src


# ----------------------------------------------------------------- properties

short = st.text(max_size=12)
ids = st.text(alphabet="ABCabc-_123", min_size=1, max_size=6)
small = st.integers(min_value=0, max_value=50)
nums = st.floats(min_value=0, max_value=1e6, allow_nan=False, allow_infinity=False)
paths = st.text(alphabet="abc/._-", max_size=12)
strs = st.lists(short, max_size=3).map(tuple)

run_st = st.builds(
    pr.RunSummary, st.none() | st.integers(-1, 5), small, small, strs, st.sampled_from(pr.RUN_OUTCOMES), nums
)
runs3 = st.lists(run_st, min_size=3, max_size=3).map(tuple)
witness_st = st.builds(
    pr.WitnessEntry, paths, paths, st.text(alphabet="0123456789abcdef", max_size=64), st.booleans(), short, runs3,
    st.lists(st.builds(pr.PrunedTest, short, short), max_size=2).map(tuple), st.none() | runs3,
    st.none() | st.builds(pr.CardRef, paths, strs), st.none() | run_st,
)


@st.composite
def rabbit_st(draw, pid: str, text: str):
    words = text.split()
    quote = draw(st.sampled_from(words)) if words else ""
    uncovered = draw(strs)
    iso = pr.IsolationResult(
        "partial" if uncovered else "pass", draw(strs), uncovered,
        tuple(draw(st.lists(st.builds(pr.OtherWitness, ids, paths, st.none() | st.integers(0, 5), short), max_size=2))),
    )
    return pr.RabbitEntry(
        draw(ids), pid, draw(paths), draw(paths), draw(short), draw(short), draw(short), quote, draw(short),
        draw(paths), pr.WitnessBefore("passed", draw(runs3)),
        pr.WitnessAfter("failed", draw(st.none() | st.integers(0, 5)), draw(strs)), pr.ProofResult("pass", "pass", iso, "pass"),
    )


rejected_st = st.builds(
    pr.RejectedEntry, ids, ids, st.sampled_from(pr.REFUSAL_STAGES), short,
    st.lists(st.builds(pr.CollateralWitness, ids, paths, strs), max_size=2).map(tuple), st.none() | paths,
)


@st.composite
def promise_entry_st(draw, pid: str, position: int):
    text = draw(st.text(alphabet="abc def\n`*", min_size=1, max_size=30))
    valid = draw(st.booleans())
    wit = draw(st.none() | witness_st)
    rej = tuple(draw(st.lists(rejected_st, max_size=2)))
    if valid:
        rabbits = tuple(draw(st.lists(rabbit_st(pid, text), min_size=1, max_size=2)))
        return pr.PromiseEntry(pid, position, text, pr.STATE_VALID, None, "", wit, rabbits, rej)
    return pr.PromiseEntry(pid, position, text, pr.STATE_NOT_TESTED, draw(st.sampled_from(pr.REASON_CODES)),
                           draw(short), wit, (), rej)


strip_st = st.none() | st.builds(pr.StripEntry, small, strs, strs, strs)
figures_st = st.dictionaries(short, st.builds(pr.Figure, nums, nums), max_size=2)
reading_st = st.none() | st.builds(pr.CreditReading, short, figures_st, short)
json_st = st.recursive(
    st.none() | st.booleans() | st.integers(-5, 5) | short,
    lambda c: st.lists(c, max_size=2) | st.dictionaries(short, c, max_size=2), max_leaves=5,
)


@st.composite
def record_st(draw):
    n = draw(st.integers(0, 3))
    promises = tuple(draw(promise_entry_st(f"AC-{i + 1}", i + 1)) for i in range(n))
    sc = [draw(small) for _ in range(3)]
    return pr.PlanterRecord(
        run=pr.RunInfo(
            draw(st.sampled_from(pr.RUN_STATUSES)), draw(paths), draw(st.text("0123456789abcdef", min_size=40, max_size=40)),
            draw(st.text("0123456789abcdef", min_size=64, max_size=64)), draw(small), draw(st.none() | strs),
            draw(st.booleans()), draw(strs), draw(short), draw(short), draw(short), draw(short), draw(short),
            draw(short), draw(short), draw(short), draw(st.sampled_from(pr.ISOLATION_RUN)), draw(short), draw(strs),
        ),
        strip=pr.StripInfo(draw(strip_st), draw(strip_st), draw(strip_st), draw(strip_st)),
        promises=promises,
        controls=draw(st.none() | st.lists(
            st.builds(pr.ControlEntry, st.just("control"), short | st.sampled_from(("loud", "clean")), ids, ids, st.sampled_from(("CAUGHT", "ESCAPED")),
                      st.booleans(), short, short, json_st, json_st, st.none() | paths),
            max_size=2).map(tuple)),
        sessions=tuple(draw(st.lists(st.builds(
            pr.SessionEntry, st.sampled_from(pr.SESSION_ROLES), ids, short, strs, st.sampled_from(pr.SESSION_RESULTS),
            st.booleans(), short, nums, short, strs), max_size=2))),
        cost=pr.CostBlock(pr.SessionCounts(sc[0], sc[1], sc[2], sum(sc)), draw(reading_st), draw(reading_st),
                          draw(st.dictionaries(short, nums, max_size=2)), draw(st.none() | nums), draw(strs)),
        headcount=pr.HeadcountFigures(draw(st.sampled_from(pr.HEADCOUNT_RESULTS)), draw(small), draw(small), draw(short)),
    )


# Feature: planter, Property 13: The Planter_Record round-trips
# **Validates: Requirements 12.1, 12.12**
@settings(max_examples=100, deadline=None)
@given(record_st())
def test_property_13_record_round_trips_or_refuses_invalid_control_modes(rec: pr.PlanterRecord) -> None:
    text = pr.dumps(rec)
    if rec.controls and any(c.mode not in ("loud", "clean") for c in rec.controls):
        with pytest.raises(ValueError, match=r"controls\[\d+\]\.mode"):
            pr.loads(text)
        return
    back = pr.loads(text)
    assert back == rec
    assert pr.dumps(back) == text


# Feature: planter, Property 13: non-records raise ValueError
# **Validates: Requirements 12.12**
@settings(max_examples=100, deadline=None)
@given(st.data())
def test_property_13_non_records_raise_value_error(data) -> None:
    kind = data.draw(st.sampled_from(("text", "json", "drop", "retype")))
    if kind == "text":
        with pytest.raises(ValueError):
            pr.loads(data.draw(st.text(max_size=40)))
        return
    if kind == "json":
        with pytest.raises(ValueError):
            pr.loads(json.dumps(data.draw(json_st)))
        return
    d = pr.record_to_dict(make_record())
    keys = ["run", "strip", "promises", "controls", "sessions", "cost", "headcount", "version"]
    key = data.draw(st.sampled_from(keys))
    bad = copy.deepcopy(d)
    if kind == "drop":
        del bad[key]
    else:
        bad[key] = data.draw(st.sampled_from(("x", 7, [], {"a": 1}, True)))
        if key in ("controls", "promises", "sessions") and bad[key] == []:
            bad[key] = {"a": 1}
    with pytest.raises(ValueError, match="record"):
        pr.record_from_dict(bad)


facts_st = st.builds(
    PromiseFacts,
    selected=st.booleans(),
    witness_session=st.sampled_from(("not run", "ran", "did not run")),
    witness_file_present=st.booleans(),
    witness_valid=st.booleans(),
    witness_reason=short,
    validity_did_not_run=short,
    planter_session=st.sampled_from(("not run", "ran", "did not run")),
    planter_reason=short,
    rabbits=st.integers(0, 3),
    collateral=st.integers(0, 3),
    other_proofed=st.integers(0, 3),
    unjudged=st.integers(0, 3),
    stopped=short,
)


# Feature: planter, Property 4: Every promise appears exactly once with a state and a reason
# **Validates: Requirements 10.8, 10.9, 12.3, 12.4, 12.5, 12.13, 12.14**
@settings(max_examples=100, deadline=None)
@given(st.lists(facts_st, min_size=0, max_size=6), st.data())
def test_property_4_every_promise_appears_once_with_state_and_reason(facts, data) -> None:
    selection = data.draw(st.lists(st.booleans(), min_size=len(facts), max_size=len(facts)))
    entries = []
    for i, (f, sel) in enumerate(zip(facts, selection), start=1):
        f = PromiseFacts(**{**f.__dict__, "selected": sel})
        state, code, reason = promise_state(f)
        pid = f"AC-{i}"
        text = f"{i}. **[{pid}] T** - the call returns the value"
        if state == pr.STATE_VALID:
            assert f.rabbits >= 1
            entries.append(pr.PromiseEntry(pid, i, text, state, None, "", None,
                                           tuple(rabbit(pid) for _ in range(f.rabbits)), ()))
        else:
            entries.append(pr.PromiseEntry(pid, i, text, state, code, reason, None, (), ()))
    back = pr.loads(pr.dumps(make_record(entries)))
    assert [p.promise_id for p in back.promises] == [f"AC-{i}" for i in range(1, len(facts) + 1)]
    assert [p.position for p in back.promises] == list(range(1, len(facts) + 1))
    for p, f, sel in zip(back.promises, facts, selection):
        if p.state == pr.STATE_VALID:
            assert len(p.rabbits) >= 1 and p.reason_code is None
        else:
            assert p.state == pr.STATE_NOT_TESTED and p.reason_code in pr.REASON_CODES and not p.rabbits
        if not sel:
            assert (p.state, p.reason_code) == (pr.STATE_NOT_TESTED, "not selected")
        if p.rabbits:
            assert p.state == pr.STATE_VALID
