"""Property tests for the pure hardener judges: ``states.py`` and ``proofs.py``.

Properties 1, 8, 9, 10, 11, 14 (pure half) and 20 of the hardener design (8, 9, 10 and 20 in the
H14 form: collection is the authority, so the judges read the seal and the judge records). Every oracle below is
written from the requirements, not from the implementation: it restates the rule on its own
data. All of them are pure (no git, no pytest child), so each runs 100 examples.
"""

from __future__ import annotations

import dataclasses

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import collection as C
from redrabbit.hardener import proofs as P
from redrabbit.hardener import states as S
from redrabbit.hardener.gateruns import CatchRuns, GateRunRecord, PerIdRun
from redrabbit.hardener.isolation import RESULTS, IsolationFacts

PURE = settings(max_examples=100, deadline=None)

ARMS = ("examples", "full")
SEEDS = (0, 1, 2)
KEYS = [(arm, seed) for seed in SEEDS for arm in ARMS]
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")
NEW = ["tests/test_new.py"]


def run(arm="examples", seed=0, verdict="ESCAPED", executed=1, ids=None, failing=(), reason="",
        label="r"):
    if ids is None:
        ids = tuple(f"tests/test_old.py::t{i}" for i in range(executed))
    return GateRunRecord(arm=arm, seed=seed, label=label, verdict=verdict, exit_code=0,
                         tests_executed=executed, failing_test_ids=tuple(failing), reason=reason,
                         executed_test_ids=tuple(ids))


def facts(role="base", required=True, result="enforced", reason=""):
    return IsolationFacts(
        role=role, path="/p", required=required, mechanism=None, platform="test",
        result=result, reason=reason, self_test="passed", readable_forbidden_paths=(),
        writable_paths=(), canary_result="unchanged")


# ---------------------------------------------------------------------------
# Property 1
# ---------------------------------------------------------------------------

ROLES = ("agent", "apply-check", "base", "escape", "fresh", "collateral")
PROOF_NAMES = ("base", "escape", "fresh", "collateral")
ISO_RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")


@st.composite
def proof_results(draw):
    result = draw(st.sampled_from(S.PROOF_RESULTS))
    cause = draw(st.sampled_from(S.CAUSES)) if result == "did not run" else ""
    return S.ProofResult(result, draw(st.text(max_size=8)), cause)


PASSED = S.ProofResult("passed", "")


@st.composite
def hole_facts(draw):
    session = draw(st.sampled_from(["ok", "ok", "ok", "failed"]))
    attempt = draw(st.sampled_from(["ok", "ok", "ok", "refused", "not reached"]))
    proofs = {}
    for name in PROOF_NAMES:
        pick = draw(st.sampled_from(["passed", "passed", "passed", "other", "missing"]))
        if pick == "passed":
            proofs[name] = PASSED
        elif pick == "other":
            proofs[name] = draw(proof_results())
    worktrees = []
    for role in ROLES[2:]:  # a well-formed promise: one enforced required worktree per proof
        if draw(st.sampled_from([True, True, True, False])):
            worktrees.append(S.WorktreeIso(role, True, "enforced"))
    worktrees.append(S.WorktreeIso("agent", False, "not required"))
    worktrees.append(S.WorktreeIso("apply-check", False, "not required"))
    extra = draw(st.lists(st.tuples(st.sampled_from(ROLES), st.booleans(),
                                    st.sampled_from(ISO_RESULTS)), max_size=3))
    worktrees.extend(S.WorktreeIso(*t) for t in extra)
    draw(st.randoms()).shuffle(worktrees)
    return S.HoleFacts(session=session, session_reason="s-reason", attempt=attempt,
                       attempt_reason="a-reason", proofs=proofs, worktrees=worktrees)


def oracle_state(f):
    """Requirement 15.1-15.3 restated: the first entry of FAILING_ORDER that did not pass."""
    required = [(r, res) for r, q, res in f.worktrees if q]
    charged = set()
    for r, res in required:
        if res != "enforced":
            charged.add({"agent": "hardener session", "apply-check": "attempt check"}.get(r, r))

    def not_passed(name):
        if name == "hardener session":
            return f.session != "ok" or name in charged
        if name == "attempt check":
            return f.attempt != "ok" or name in charged
        proof = f.proofs.get(name)
        has_required = any(r == name for r, _ in required)
        return proof is None or proof.result != "passed" or name in charged or not has_required

    return next((n for n in S.FAILING_ORDER if not_passed(n)), None)


# Feature: hardener, Property 1: No promise is CLOSED unless all four proofs passed in an enforced isolation
@PURE
@given(hole_facts())
def test_property_1_closed_only_when_all_four_passed_in_enforced_isolation(f):
    state, failing, reason = S.hole_state(f)
    assert (state, failing, reason) == S.hole_state(f)  # deterministic
    expected = oracle_state(f)
    if expected is None:
        assert (state, failing, reason) == ("CLOSED", None, "")
        assert f.session == "ok" and f.attempt == "ok"
        assert all(f.proofs[n].result == "passed" for n in PROOF_NAMES)
        assert all(res == "enforced" for _r, q, res in f.worktrees if q)
        for name in PROOF_NAMES:
            assert any(r == name and q for r, q, _res in f.worktrees)
    else:
        assert state == "NOT CLOSED"
        assert failing == expected
        assert failing in S.FAILING_ORDER
        assert reason


@PURE
@given(hole_facts(), st.lists(st.sampled_from(ROLES), max_size=3), st.sampled_from(ISO_RESULTS))
def test_property_1_a_worktree_that_is_not_required_never_changes_the_state(f, roles, result):
    extra = [S.WorktreeIso(r, False, result) for r in roles]
    more = dataclasses.replace(f, worktrees=[*f.worktrees, *extra])
    assert S.hole_state(more) == S.hole_state(f)


def test_property_1_examples():
    ok = {n: PASSED for n in PROOF_NAMES}
    wts = [S.WorktreeIso(r, True, "enforced") for r in PROOF_NAMES]
    wts += [S.WorktreeIso("agent", False, "not required"),
            S.WorktreeIso("apply-check", False, "not required")]
    base = S.HoleFacts("ok", "", "ok", "", ok, wts)
    assert S.hole_state(base) == ("CLOSED", None, "")
    # a passed proof with a denied required worktree is not passed
    denied = [S.WorktreeIso("escape", True, "denied") if w.role == "escape" else w for w in wts]
    state, failing, reason = S.hole_state(dataclasses.replace(base, worktrees=denied))
    assert (state, failing) == ("NOT CLOSED", "escape") and reason == "proof isolation denied"
    # no required fresh worktree at all
    gone = [w for w in wts if w.role != "fresh"]
    assert S.hole_state(dataclasses.replace(base, worktrees=gone))[1] == "fresh"
    # a required triple for the right role with required false does not count as required
    weak = [S.WorktreeIso("base", False, "not required") if w.role == "base" else w for w in wts]
    assert S.hole_state(dataclasses.replace(base, worktrees=weak))[1] == "base"
    # the session outranks everything, then the attempt, then the proofs in order
    failed = S.ProofResult("failed", "boom")
    both = dataclasses.replace(base, session="failed", session_reason="no launch",
                               proofs={**ok, "base": failed})
    assert S.hole_state(both) == ("NOT CLOSED", "hardener session", "no launch")
    att = dataclasses.replace(base, attempt="refused", attempt_reason="bad path",
                              proofs={**ok, "base": failed})
    assert S.hole_state(att) == ("NOT CLOSED", "attempt check", "bad path")
    assert S.hole_state(dataclasses.replace(base, proofs={**ok, "base": failed})) == (
        "NOT CLOSED", "base", "boom")
    # a missing proof is not a pass
    without = {k: v for k, v in ok.items() if k != "collateral"}
    assert S.hole_state(dataclasses.replace(base, proofs=without))[1] == "collateral"


def test_proof_result_refuses_a_cause_on_a_result_that_did_not_fail_to_run():
    import pytest

    with pytest.raises(ValueError):
        S.ProofResult("passed", "", "error")
    with pytest.raises(ValueError):
        S.ProofResult("maybe", "")
    with pytest.raises(ValueError):
        S.ProofResult("did not run", "", "because")


# ---------------------------------------------------------------------------
# Property 14 (pure half)
# ---------------------------------------------------------------------------


@st.composite
def done_maps(draw):
    done = {}
    for name in PROOF_NAMES:
        if draw(st.booleans()):
            done[name] = draw(proof_results())
    return done


def oracle_next(done):
    def res(n):
        return done.get(n)

    b = res("base")
    if b is None:
        return "base"
    if b.result != "passed":
        return "stop"
    e = res("escape")
    if e is None:
        return "escape"
    if e.result != "passed":
        return "stop"
    fr = res("fresh")
    if fr is None:
        return "fresh"
    if not (fr.result == "passed" or (fr.result == "did not run" and fr.cause in ("unavailable", "isolation"))):
        return "stop"
    return "stop" if "collateral" in done else "collateral"


# Feature: hardener, Property 14: The proofs run in the fixed order and never start work that cannot count
@PURE
@given(done_maps())
def test_property_14_pure_half_the_scheduler_order(done):
    step = S.next_step(done)
    assert step == oracle_next(done)
    assert step == "stop" or step not in done
    if step in ("escape", "fresh", "collateral"):
        assert done["base"].result == "passed"
    if step in ("fresh", "collateral"):
        assert done["escape"].result == "passed"
    if step == "collateral":
        fr = done["fresh"]
        assert fr.result == "passed" or fr.cause in ("unavailable", "isolation")


def test_property_14_examples():
    assert S.next_step({}) == "base"
    assert S.next_step({"base": PASSED}) == "escape"
    assert S.next_step({"base": S.ProofResult("did not run", "x", "isolation")}) == "stop"
    done = {"base": PASSED, "escape": PASSED}
    assert S.next_step(done) == "fresh"
    for cause, step in (("unavailable", "collateral"), ("isolation", "collateral"),
                        ("error", "stop"), ("cascade", "stop")):
        assert S.next_step({**done, "fresh": S.ProofResult("did not run", "x", cause)}) == step
    assert S.next_step({**done, "fresh": S.ProofResult("failed", "x")}) == "stop"
    assert S.next_step({**done, "fresh": PASSED}) == "collateral"
    assert S.next_step({**done, "fresh": PASSED, "collateral": PASSED}) == "stop"


# ---------------------------------------------------------------------------
# Property 8 and 20: the base judge (design H14: collection is the authority)
#
# Every run carries the two judge records of its collect and run phase. The oracles below restate
# the rules of the design on plain dictionaries: they do not call ``collection`` or ``proofs``.
# ---------------------------------------------------------------------------

NEWF, OLDF = "tests/test_new.py", "tests/test_old.py"


def jitem(node_id, line=1, given=False, selected=True):
    return C.JudgeItem(node_id, node_id.split("::")[0], line, given, selected, True)


def make_seal(*specs):
    return C.Seal(tuple(jitem(f"{NEWF}::{name}", i + 1, given) for i, (name, given) in enumerate(specs)))


SEAL3 = make_seal(("test_a", False), ("test_b", True), ("TestC::test_m", False))
BASE_ITEMS = (jitem(f"{OLDF}::t0", 1), jitem(f"{OLDF}::t1", 2), jitem(f"{OLDF}::t2", 3))


def selects(item, arm):
    return True if arm == "full" else not item.given


def collect_record(seal, arm, base_items=BASE_ITEMS):
    new = [C.JudgeItem(i.node_id, i.file, i.line, i.given, selects(i, arm), True) for i in seal.items]
    return C.JudgeRecord(True, (*base_items, *new), (), (), 0)


def sealed_run(arm="full", seed=0, seal=SEAL3, verdict="ESCAPED", executed=None, failing=None,
               base_items=BASE_ITEMS, label="r", records=True, reason=""):
    """A Gate_Run record that holds the Proposed_Diff, with its judge records. The run phase holds
    one start marker and one outcome line per executed test and closes with the exit status (the
    run-phase cross-check). The judge's own word of a call is ``failed`` for each executed id that
    ``failing`` names (its node id or junit spelling) and ``passed`` for the rest; ``failing=None``
    fails every call of a ``CAUGHT`` run. A failing id that names no executed item is in the junit
    claim only, and a ``CAUGHT`` run without a failed call fails the cross-check (fix round 1)."""
    collect = collect_record(seal, arm, base_items)
    ids = tuple(i.node_id for i in collect.items if i.selected)
    count = len(ids) if executed is None else executed
    code = 1 if verdict == "CAUGHT" else 0
    ran = ids[:count]
    bad = set(ran) if failing is None and code else {i for i in ran if i in (failing or ()) or dotted(i) in (failing or ())}
    outcomes = tuple((i, "failed" if i in bad else "passed") for i in ran)
    judge = (collect, C.JudgeRecord(True, collect.items, (), ran, code, (code,), outcomes)) if records else None
    return GateRunRecord(
        arm=arm, seed=seed, label=label, verdict=verdict, exit_code=code,
        tests_executed=count, failing_test_ids=tuple(failing or ()),
        reason=reason or ("no tests executed" if verdict == "DID_NOT_RUN" else ""),
        executed_test_ids=ids, selected_test_ids=ids if records else (), judge=judge)


def baseline_run(arm, seed, count, verdict="ESCAPED", base_items=None):
    """A stripped baseline run with its judge records (fix round 2b: the baseline must stand as a run of
    the existing tests alone): the old items only, the first ``count`` calls passed and the rest
    skipped; more calls than items cannot be written, so ``count`` above the items gives more items."""
    items = base_items or tuple(jitem(f"{OLDF}::t{i}", i + 1) for i in range(max(count, len(BASE_ITEMS))))
    collect = C.JudgeRecord(True, items, (), (), 0)
    ids = tuple(i.node_id for i in items)
    outcomes = tuple((n, "passed" if k < count else "skipped") for k, n in enumerate(ids))
    run = C.JudgeRecord(True, items, (), ids, 0, (0,), outcomes)
    return GateRunRecord(arm=arm, seed=seed, label="b", verdict=verdict, exit_code=0,
                         tests_executed=count, failing_test_ids=(), reason="",
                         executed_test_ids=ids[:count], selected_test_ids=ids, judge=(collect, run))


def baseline_runs(count=len(BASE_ITEMS), verdict="ESCAPED", skip=(), repeat=(), base_items=None):
    out = []
    for arm, seed in KEYS:
        if (arm, seed) in skip:
            continue
        rec = baseline_run(arm, seed, count, verdict, base_items)
        out += [rec, rec] if (arm, seed) in repeat else [rec]
    return out


ANSWER_VERDICT = {"executed": "ESCAPED", "caught": "CAUGHT", "not executed": "DID_NOT_RUN", "no evidence": "ESCAPED"}


PER_ID_LINES = {"executed": (0, "passed"), "caught": (1, "failed"), "not executed": (97, None),
                "no evidence": (98, None)}


def per_id_run(node_id, arm, seed, answer="executed", detail="", run_verdict=None, label="r", seal=SEAL3):
    """A per-id run whose two judge records give ``answer`` (``collection.per_id_answer``, which
    ``proofs._answer`` re-reads): the collect phase holds the one sealed item, selected; the run phase
    exits 0 with one passed call, 1 with one failed call, or 97 with no call. The gate verdict follows
    the answer (exit 0 is ESCAPED, 1 CAUGHT, 97 DID_NOT_RUN) unless ``run_verdict`` says otherwise."""
    verdict = run_verdict or ANSWER_VERDICT[answer]
    item = next((i for i in seal.items if i.node_id == node_id), jitem(node_id))
    item = dataclasses.replace(item, selected=True)
    code, word = PER_ID_LINES[answer]
    started = (node_id,) if word else ()
    outcomes = ((node_id, word),) if word else ()
    judge = (C.JudgeRecord(True, (item,), (), (), 0), C.JudgeRecord(True, (item,), (), started, code, (code,), outcomes))
    run_ = GateRunRecord(
        arm=arm, seed=seed, label=label, verdict=verdict, exit_code=code, tests_executed=len(started),
        failing_test_ids=started if code == 1 else (), reason="no tests executed" if verdict == "DID_NOT_RUN" else "",
        executed_test_ids=started, selected_test_ids=(node_id,), judge=judge)
    return PerIdRun(node_id, arm, seed, answer, detail, run_)


def catch_runs(rabbit_id, node_id, arm="full", rabbit="caught", before="executed", after="executed",
               labels=("l1", "l2", "l3")):
    """The one-id runs of a catch (H14 (4)): the id on the rabbit tree, and on the base tree before and after."""
    return CatchRuns(rabbit_id, node_id, arm, per_id_run(node_id, arm, 0, rabbit, label=labels[0]),
                     per_id_run(node_id, arm, 0, before, label=labels[1]),
                     per_id_run(node_id, arm, 0, after, label=labels[2]))


def expected_per_id(seal):
    return [(i.node_id, arm, seed) for seed in SEEDS for arm in ARMS for i in seal.items if selects(i, arm)]


def all_per_id(seal=SEAL3, answer="executed"):
    return [per_id_run(n, a, s, answer, seal=seal) for n, a, s in expected_per_id(seal)]


def six_runs(seal=SEAL3, **kw):
    return [sealed_run(arm, seed, seal, **kw) for arm, seed in KEYS]


def test_a_complete_green_base_proof_passes():
    got = P.judge_base(six_runs(), baseline_runs(), SEAL3, all_per_id())
    assert (got.result, got.reason) == ("passed", "")


@st.composite
def base_case(draw):
    seal = make_seal(*[(f"test_{i}", draw(st.booleans())) for i in range(draw(st.integers(1, 4)))])
    verdict = st.sampled_from(["ESCAPED"] * 12 + ["CAUGHT", "DID_NOT_RUN", "BLOCKED_ELSEWHERE"])
    case = {"seal": seal if draw(st.integers(0, 15)) else None, "baseline": {}, "runs": {}, "per_id": {}}
    for key in KEYS:
        shape = draw(st.sampled_from(["ok"] * 20 + ["missing", "repeated", "caught", "empty"]))
        case["baseline"][key] = (shape, draw(st.integers(1, 4)))
        n_sel = len([i for i in seal.items if selects(i, key[0])])
        case["runs"][key] = {
            "verdict": draw(verdict),
            "delta": draw(st.sampled_from([0] * 10 + [-1, -2, 1, "zero"])),
            "records": draw(st.integers(0, 15)) > 0,
            "n_sel": n_sel,
        }
    for triple in expected_per_id(seal):
        case["per_id"][triple] = draw(st.sampled_from(
            ["executed"] * 14 + ["not executed", "caught", "no evidence", "missing", "repeated", "dnr"]))
    return case


def build_base(case):
    seal = case["seal"] or SEAL3
    baseline = []
    for key, (shape, count) in case["baseline"].items():
        if shape == "missing":
            continue
        rec = baseline_run(key[0], key[1], 0 if shape == "empty" else count,
                           "CAUGHT" if shape == "caught" else "ESCAPED",
                           tuple(jitem(f"{OLDF}::t{i}", i + 1) for i in range(count + 1)))
        baseline += [rec, rec] if shape == "repeated" else [rec]
    runs = []
    for key in KEYS:
        spec = case["runs"][key]
        base = case["baseline"][key][1]
        executed = 0 if spec["delta"] == "zero" else base + spec["n_sel"] + spec["delta"]
        # one old item more than the stripped baseline counted, so that every executed count of
        # the case has its start markers (the run-phase cross-check)
        runs.append(sealed_run(key[0], key[1], seal, verdict=spec["verdict"],
                               executed=max(executed, 0), records=spec["records"],
                               base_items=tuple(jitem(f"{OLDF}::t{i}", i + 1) for i in range(base + 1))))
    per_id = []
    for (node, arm, seed), kind in case["per_id"].items():
        if kind == "missing":
            continue
        answer = "executed" if kind in ("repeated", "dnr") else kind
        run_verdict = "DID_NOT_RUN" if kind == "dnr" else "CAUGHT" if kind == "caught" else "ESCAPED"
        one = per_id_run(node, arm, seed, answer, "x", run_verdict, seal=seal)
        per_id += [one, one] if kind == "repeated" else [one]
    return runs, baseline, case["seal"], per_id


def oracle_base(case):
    """(result, reason fragment) from the rules of the design, in its order."""
    if case["seal"] is None:
        return "did not run", "seal not available"
    for key in KEYS:
        shape, count = case["baseline"][key]
        if shape in ("missing", "repeated"):
            return "did not run", "baseline not available"
        if shape == "caught":
            return "did not run", "baseline not green under the proof boundary: CAUGHT"
        if shape == "empty":
            return "did not run", "baseline not available"
    verdicts = {key: case["runs"][key]["verdict"] for key in KEYS}
    for key in KEYS:  # the judge goes run by run: the record first, then the cross-check
        if verdicts[key] == "CAUGHT":
            spec = case["runs"][key]
            if not spec["records"]:
                return "did not run", "collection record not available"
            n = 0 if spec["delta"] == "zero" else max(case["baseline"][key][1] + spec["n_sel"] + spec["delta"], 0)
            if n < 1:
                return "did not run", "result cross-check failed"
    if "CAUGHT" in verdicts.values():
        rounds = [s for s in SEEDS if all(verdicts[(a, s)] == "ESCAPED" for a in ARMS)]
        return "failed", "flaky" if rounds else "was CAUGHT"
    for key in KEYS:
        if verdicts[key] != "ESCAPED":
            return "did not run", f"{key[0]} seed {key[1]} gave {verdicts[key]}"
    if not all(case["runs"][key]["records"] for key in KEYS):
        return "did not run", "collection record not available"
    executed = {}
    for key in KEYS:
        spec = case["runs"][key]
        base = case["baseline"][key][1]
        executed[key] = 0 if spec["delta"] == "zero" else max(base + spec["n_sel"] + spec["delta"], 0)
        if executed[key] < 1:
            return "failed", f"no test executed: {key[0]} seed {key[1]}"
    for key in KEYS:  # fix round 2c: each old test that passed in the baseline passes in the base run
        if executed[key] < case["baseline"][key][1]:
            return "did not run", "proof isolation compromised: an existing test that passed in the baseline"
    for triple, kind in case["per_id"].items():
        if kind in ("missing", "repeated"):
            return "did not run", f"per-id run missing: {triple[0]} {triple[1]} seed {triple[2]}"
    answers = [(t, "no evidence" if k == "dnr" else k) for t, k in case["per_id"].items()]
    for triple, answer in answers:
        if answer == "caught":
            return "failed", f"{triple[1]} seed {triple[2]} was CAUGHT: {triple[0]}"
        if answer == "not executed":
            return "failed", f"test not executed: {triple[0]}"
    for triple, answer in answers:
        if answer != "executed":
            return "did not run", f"executed test evidence not available: {triple[0]}"
    plain = any(not i.given for i in case["seal"].items)
    for key in KEYS:
        floor = "above" if key[0] == "full" or plain else "equal"
        base = case["baseline"][key][1]
        if (executed[key] <= base) if floor == "above" else (executed[key] < base):
            return "failed", f"{key[0]} seed {key[1]} executed {executed[key]} tests"
    return "passed", ""


# Feature: hardener, Property 8: The base proof passes only for six green runs that grew the suite beyond the stripped baseline
@PURE
@given(base_case())
def test_property_8_base_judge(case):
    runs, baseline, seal, per_id = build_base(case)
    got = P.judge_base(runs, baseline, seal, per_id)
    result, fragment = oracle_base(case)
    assert got.result == result, (got, result, fragment)
    assert fragment in got.reason, (got, fragment)
    assert got.cause == ("" if result != "did not run" else "isolation" if ("compromised" in fragment or "cross-check" in fragment) else "error")
    assert got.runs == tuple(runs)


# Feature: hardener, Property 8: The base proof passes only for six green runs that grew the suite beyond the stripped baseline
@PURE
@given(st.lists(st.booleans(), min_size=1, max_size=5), st.integers(1, 6), st.sampled_from(KEYS))
def test_property_8_the_arm_floor_comes_from_the_seal_and_the_stripped_baseline(givens, base, key):
    seal = make_seal(*[(f"test_{i}", g) for i, g in enumerate(givens)])
    plain = any(not g for g in givens)
    n_sel = len([i for i in seal.items if selects(i, key[0])])
    floor = "above" if key[0] == "full" or plain else "equal"
    assert dict(C.arm_floor(seal)) == {"full": "above", "examples": "above" if plain else "equal"}
    for executed in (base - 1, base, base + 1):
        # one old item more than the baseline counted: every executed count has its start markers
        runs = [sealed_run(arm, seed, seal, executed=(executed if (arm, seed) == key else None),
                           base_items=tuple(jitem(f"{OLDF}::t{i}", i + 1) for i in range(base + 1)))
                for arm, seed in KEYS]
        got = P.judge_base(runs, baseline_runs(base, base_items=runs[0].judge[0].items[:base + 1]), seal,
                           all_per_id(seal))
        if executed < 1:
            assert got.result == "failed" and got.reason.startswith("no test executed")
        elif executed < base:  # an old test that passed in the baseline has no call (fix round 2c)
            assert (got.result, got.cause) == ("did not run", "isolation") and "compromised" in got.reason, got
        elif (executed > base) if floor == "above" else (executed >= base):
            assert got.result == "passed", (got, executed, base, floor, n_sel)
        else:
            assert got.result == "failed" and "need" in got.reason, (got, executed, base, floor)


def test_property_8_examples():
    runs = six_runs()
    ok = P.judge_base(runs, baseline_runs(), SEAL3, all_per_id())
    assert ok.result == "passed"
    # The Drill_Record's count is no input: only the stripped baseline of the same arm and seed counts.
    # a baseline with other old tests than the base runs is no baseline of these tests (fix round 2b)
    other = P.judge_base(runs, baseline_runs(5), SEAL3, all_per_id())
    assert other.result == "did not run" and "not a run of the existing tests alone" in other.reason, other
    assert P.judge_base(runs, baseline_runs(1), SEAL3, all_per_id()).result == "passed"
    # No seal: there is no fallback to a floor or an id list.
    none = P.judge_base(runs, baseline_runs(), None, all_per_id())
    assert (none.result, none.reason, none.cause) == ("did not run", "seal not available", "error")
    # A baseline entry that is missing, repeated, empty or not ESCAPED.
    for kw, reason in (({"skip": [("full", 2)]}, "baseline not available"),
                       ({"repeat": [("full", 2)]}, "baseline not available"),
                       ({"count": 0}, "baseline not available"),
                       ({"verdict": "CAUGHT"}, "baseline not green under the proof boundary: CAUGHT")):
        got = P.judge_base(runs, baseline_runs(**kw), SEAL3, all_per_id())
        assert (got.result, got.reason) == ("did not run", reason), kw
    # A run without its records is never inferred.
    mixed = [dataclasses.replace(runs[0], judge=None), *runs[1:]]
    assert P.judge_base(mixed, baseline_runs(), SEAL3, all_per_id()).reason == "collection record not available"
    no_ids = [dataclasses.replace(runs[0], selected_test_ids=()), *runs[1:]]
    assert P.judge_base(no_ids, baseline_runs(), SEAL3, all_per_id()).reason == "collection record not available"
    bad = C.JudgeRecord(False)
    broken = [dataclasses.replace(runs[0], judge=(bad, runs[0].judge[1])), *runs[1:]]
    assert P.judge_base(broken, baseline_runs(), SEAL3, all_per_id()).reason == "collection record not available"
    # A flaky mix and a lone catch.
    flaky = [sealed_run("full", 1, verdict="CAUGHT", failing=[f"{NEWF}::test_a"]) if (r.arm, r.seed) == ("full", 1) else r
             for r in runs]
    assert P.judge_base(flaky, baseline_runs(), SEAL3, all_per_id()).reason == "flaky: seed 1"
    assert P.judge_base(runs[:5], baseline_runs(), SEAL3, all_per_id()).reason == "base run missing: full seed 2"
    assert P.judge_base([*runs, runs[0]], baseline_runs(), SEAL3, all_per_id()).reason == "base run repeated: examples seed 0"
    # Blocked elsewhere is neither green nor a catch.
    blocked = [sealed_run("examples", 0, verdict="BLOCKED_ELSEWHERE"), *runs[1:]]
    got = P.judge_base(blocked, baseline_runs(), SEAL3, all_per_id())
    assert got.result == "did not run" and "BLOCKED_ELSEWHERE" in got.reason
    # Nothing executed.
    zero = [sealed_run("examples", 0, executed=0), *runs[1:]]
    assert P.judge_base(zero, baseline_runs(), SEAL3, all_per_id()).reason == "no test executed: examples seed 0"


def test_the_executed_ids_of_the_junit_file_and_the_drill_record_never_decide_the_base_proof():
    runs = [dataclasses.replace(r, executed_test_ids=()) for r in six_runs()]
    assert P.judge_base(runs, baseline_runs(), SEAL3, all_per_id()).result == "passed"
    wrong = [dataclasses.replace(r, executed_test_ids=("tests/other.py::x",), tests_executed=len(r.selected_test_ids))
             for r in six_runs()]
    assert P.judge_base(wrong, baseline_runs(), SEAL3, all_per_id()).result == "passed"


# Feature: hardener, Property 20: The base proof requires every sealed test to execute in its own process
@st.composite
def per_id_case(draw):
    seal = make_seal(*[(f"test_{i}", draw(st.booleans())) for i in range(draw(st.integers(1, 4)))])
    kinds = {}
    for triple in expected_per_id(seal):
        kinds[triple] = draw(st.sampled_from(
            ["executed"] * 10 + ["not executed", "caught", "no evidence", "missing", "repeated", "dnr"]))
    return seal, kinds


def oracle_per_id(kinds):
    for triple, kind in kinds.items():
        if kind in ("missing", "repeated"):
            return "did not run", f"per-id run missing: {triple[0]} {triple[1]} seed {triple[2]}"
    effective = [(t, "no evidence" if k == "dnr" else k) for t, k in kinds.items()]
    for triple, answer in effective:
        if answer == "caught":
            return "failed", f"{triple[1]} seed {triple[2]} was CAUGHT: {triple[0]}"
        if answer == "not executed":
            return "failed", f"test not executed: {triple[0]}"
    for triple, answer in effective:
        if answer != "executed":
            return "did not run", f"executed test evidence not available: {triple[0]}"
    return "passed", ""


# Feature: hardener, Property 20: The base proof requires every sealed test to execute in its own process
@PURE
@given(per_id_case())
def test_property_20_every_sealed_id_must_execute_in_its_own_process_in_every_arm_that_selects_it(case):
    seal, kinds = case
    per_id = []
    for (node, arm, seed), kind in kinds.items():
        if kind == "missing":
            continue
        one = per_id_run(node, arm, seed, "executed" if kind in ("repeated", "dnr") else kind, "d",
                         "DID_NOT_RUN" if kind == "dnr" else None, seal=seal)
        per_id += [one, one] if kind == "repeated" else [one]
    got = P.judge_base(six_runs(seal), baseline_runs(), seal, per_id)
    result, reason = oracle_per_id(kinds)
    assert got.result == result and got.reason.startswith(reason), (got, result, reason)


def test_property_20_an_arm_asks_only_for_the_ids_it_selects():
    seal = make_seal(("test_a", False), ("test_g", True))
    per_id = all_per_id(seal)
    assert not [p for p in per_id if p.node_id.endswith("test_g") and p.arm == "examples"]
    assert len(per_id) == 3 * 2 + 3  # test_a in both arms, test_g in full only, three rounds
    assert P.judge_base(six_runs(seal), baseline_runs(), seal, per_id).result == "passed"
    extra = per_id_run(f"{NEWF}::test_g", "examples", 0, "executed", seal=seal)
    assert P.judge_base(six_runs(seal), baseline_runs(), seal, [*per_id, extra]).result == "passed"


def test_property_20_examples():
    seal = SEAL3
    # not executed: complete records, exit status 0, no start marker.
    per_id = [per_id_run(n, a, s, "not executed" if (n, a, s) == (f"{NEWF}::test_a", "full", 1) else "executed")
              for n, a, s in expected_per_id(seal)]
    got = P.judge_base(six_runs(), baseline_runs(), seal, per_id)
    assert (got.result, got.reason) == ("failed", f"test not executed: {NEWF}::test_a")
    # A duplicate selection is inconsistent evidence: did not run, never failed.
    dup = [per_id_run(n, a, s, "no evidence", "selection is not exactly the sealed id")
           if (n, a, s) == (f"{NEWF}::test_a", "full", 1) else per_id_run(n, a, s) for n, a, s in expected_per_id(seal)]
    got = P.judge_base(six_runs(), baseline_runs(), seal, dup)
    assert got.result == "did not run" and got.cause == "error"
    assert got.reason.startswith(f"executed test evidence not available: {NEWF}::test_a: selection is not")
    # A failed answer is reported before any no-evidence answer, whatever their order.
    mixed = [per_id_run(n, a, s, "no evidence") if i == 0 else per_id_run(n, a, s, "not executed" if i == 3 else "executed")
             for i, (n, a, s) in enumerate(expected_per_id(seal))]
    assert P.judge_base(six_runs(), baseline_runs(), seal, mixed).reason.startswith("test not executed")
    # caught beats not executed only by position: the first failed answer in round order wins.
    both = [per_id_run(n, a, s, ("not executed" if i == 0 else "caught" if i == 1 else "executed"))
            for i, (n, a, s) in enumerate(expected_per_id(seal))]
    assert P.judge_base(six_runs(), baseline_runs(), seal, both).reason.startswith("test not executed")
    # A missing per-id run in any round.
    short = all_per_id()[:-1]
    got = P.judge_base(six_runs(), baseline_runs(), seal, short)
    assert got.result == "did not run" and got.reason.startswith("per-id run missing: ")
    # A per-id run whose own gate run did not run cannot carry an executed answer.
    voided = [per_id_run(n, a, s, "executed", "", "DID_NOT_RUN" if i == 2 else "ESCAPED")
              for i, (n, a, s) in enumerate(expected_per_id(seal))]
    got = P.judge_base(six_runs(), baseline_runs(), seal, voided)
    assert got.result == "did not run" and "did not run" in got.reason
    # A class method and a parametrized id are sealed ids like any other.
    param = C.Seal((jitem(f"{NEWF}::TestC::test_m[1]", 3), jitem(f"{NEWF}::TestC::test_m[2]", 3)))
    assert P.judge_base(six_runs(param), baseline_runs(), param, all_per_id(param)).result == "passed"


# ---------------------------------------------------------------------------
# Property 9: escape (a catch is a per-id catch; shared runs only veto)
# ---------------------------------------------------------------------------

SEALED_IDS = [i.node_id for i in SEAL3.items]
BASE_IDS = [i.node_id for i in BASE_ITEMS]


def dotted(node_id):
    """The junit spelling of a node id without parameters: path dots, ``.py`` cut, names dotted."""
    path, *names = node_id.split("::")
    return ".".join([path[:-3].replace("/", "."), *names])


FAIL_POOL = [*SEALED_IDS, *map(dotted, SEALED_IDS), *BASE_IDS, *map(dotted, BASE_IDS),
             f"{OLDF}::gone", f"{NEWF}::test_missing", "x.y.z", "", f"{NEWF}::OldCase::test_old"]


def recorded_failures(r):
    """Oracle: the ids that a run's failing ids name among its executed items (node id or junit
    spelling); only those reach the judge's own record. ``None`` for a run without records."""
    if r.judge is None:
        return None
    ran = r.selected_test_ids[: r.tests_executed]
    return [i for i in ran if i in r.failing_test_ids or dotted(i) in r.failing_test_ids]


def classify(failing, arm):
    """Oracle: where the recorded failures lie, from the run's own collection (the seal as ``arm`` selects it)."""
    selected_new = [i.node_id for i in SEAL3.items if selects(i, arm)]
    places = ["new" if f in selected_new else "existing" if f in BASE_IDS else "unknown" for f in failing]
    if "new" in places:
        return "new"
    if places and all(p == "existing" for p in places):
        return "existing"
    return "unknown"


def oracle_pair(runs, not_caught):
    """(result, fragment, cause) of one rabbit's two runs, from the rules of the design. Every CAUGHT
    or ESCAPED shared run needs its records and its run-phase cross-check first (fix round 1,
    BLOCKER-2): a CAUGHT run with no failed call in the judge's own record is a cross-check fault."""
    if sorted(r.arm for r in runs) != sorted(ARMS) or any(r.seed != 0 for r in runs):
        return "did not run", "expected one examples run and one full run at seed 0", "error"
    for r in runs:
        if r.verdict in ("CAUGHT", "ESCAPED"):
            if r.judge is None:
                return "did not run", "collection record not available", "error"
            if r.verdict == "CAUGHT" and not recorded_failures(r):
                return "did not run", "result cross-check failed", "isolation"
    caught = [(r, classify(recorded_failures(r), r.arm)) for r in runs if r.verdict == "CAUGHT"]
    if any(c == "existing" for _r, c in caught):
        return "failed", "caught by an existing test, not by a new one", ""
    if any(c == "unknown" for _r, c in caught):
        return "did not run", "provenance", "error"
    if caught:
        return "did not run", "per-id catch run missing", "error"  # no CatchRuns are given in this property
    odd = [r for r in runs if r.verdict != "ESCAPED"]
    if odd:
        return "did not run", f"{odd[0].arm} gave {odd[0].verdict}", "error"
    return "failed", not_caught, ""


@st.composite
def rabbit_runs(draw, with_shape_faults=True):
    shape = draw(st.sampled_from(["pair"] * 12 + (["missing", "repeated", "seed"] if with_shape_faults else [])))
    runs = []
    for arm in ARMS:
        if shape == "missing" and arm == "full":
            continue
        for _ in range(2 if shape == "repeated" and arm == "full" else 1):
            verdict = draw(st.sampled_from(["CAUGHT"] * 6 + ["ESCAPED"] * 4 + ["DID_NOT_RUN", "BLOCKED_ELSEWHERE"]))
            failing = draw(st.lists(st.sampled_from(FAIL_POOL), max_size=3)) if verdict == "CAUGHT" else []
            runs.append(sealed_run(arm, 1 if shape == "seed" and arm == "full" else 0, verdict=verdict,
                                   failing=failing, records=draw(st.integers(0, 12)) > 0))
    return runs


# Feature: hardener, Property 9: The escape proof needs a new test to catch every escaped rabbit
@PURE
@given(st.dictionaries(st.sampled_from(["p1-AC-1-r1", "p1-AC-1-r2", "p1-AC-1-r3"]), rabbit_runs(), max_size=3))
def test_property_9_escape_judge(drawn):
    got = P.judge_escape(drawn, SEAL3)
    all_runs = [r for rs in drawn.values() for r in rs]
    assert got.runs == tuple(all_runs)
    if not drawn:
        assert (got.result, got.reason) == ("did not run", "no escaped rabbit to test")
        return
    parts = []
    for rid, rs in drawn.items():
        state, fragment, cause = oracle_pair(rs, "not caught by any new test")
        parts.append((state, rid, fragment, cause))
    failed = [p for p in parts if p[0] == "failed"]
    dnr = [p for p in parts if p[0] == "did not run"]
    if failed:
        assert got.result == "failed" and got.reason.startswith(failed[0][1]) and failed[0][2] in got.reason
    elif dnr:
        assert got.result == "did not run" and got.cause == dnr[0][3], (got, dnr[0])
        assert got.reason.startswith(dnr[0][1]) and dnr[0][2] in got.reason, (got, dnr[0])
    else:
        assert got.result == "passed"


def pair(examples=("ESCAPED", ()), full=("ESCAPED", ()), seal=SEAL3):
    return [sealed_run("examples", 0, seal, verdict=examples[0], failing=examples[1]),
            sealed_run("full", 0, seal, verdict=full[0], failing=full[1])]


NO_SEAL = C.Seal(())


def existing_pair(examples="ESCAPED", full="ESCAPED"):
    """The existing-test runs of a rabbit (fix round 2b): the old items alone, no item of a new file."""
    return [sealed_run("examples", 0, NO_SEAL, verdict=examples, label="e-examples"),
            sealed_run("full", 0, NO_SEAL, verdict=full, label="e-full")]


def clear(*rabbit_ids):
    return {r: existing_pair() for r in rabbit_ids}


def test_property_9_examples():
    new = f"{NEWF}::test_a"
    good = [catch_runs("r", new)]
    assert P.judge_escape({"r": pair(full=("CAUGHT", [new]))}, SEAL3, good, clear("r")).result == "passed"
    assert P.judge_escape({"r": pair(("CAUGHT", [new]), ("CAUGHT", [new]))}, SEAL3, good, clear("r")).result == "passed"
    # the shared runs alone never grant a catch
    got = P.judge_escape({"r": pair(full=("CAUGHT", [new]))}, SEAL3)
    assert (got.result, got.reason) == ("did not run", f"r: per-id catch run missing: {new}")
    got = P.judge_escape({"r": pair(full=("CAUGHT", [BASE_IDS[0]]))}, SEAL3)
    assert (got.result, got.reason) == ("failed", "r: caught by an existing test, not by a new one")
    got = P.judge_escape({"r": pair()}, SEAL3)
    assert (got.result, got.reason) == ("failed", "r: not caught by any new test")
    # a junit failing id that names no call of the judge's record is no failure: exit 1 with no failed
    # call is a cross-check fault (fix round 1, BLOCKER-2)
    for claim in (["x.y.z"], []):
        got = P.judge_escape({"r": pair(full=("CAUGHT", claim))}, SEAL3)
        assert (got.result, got.cause) == ("did not run", "isolation") and "result cross-check failed" in got.reason
    assert P.judge_escape({"r": pair(("DID_NOT_RUN", ()), ("CAUGHT", [new]))}, SEAL3, good, clear("r")).result == "passed"
    assert P.judge_escape({"r": pair(("DID_NOT_RUN", ()), ("ESCAPED", ()))}, SEAL3).result == "did not run"
    assert P.judge_escape({"r": pair(("CAUGHT", [new]), ("CAUGHT", [BASE_IDS[1]]))}, SEAL3, good).result == "failed"
    assert P.judge_escape({"r": pair(full=("CAUGHT", [new]))}, None).reason == "seal not available"  # type: ignore[arg-type]


# --- Property 27: a catch is one sealed id that fails alone on the rabbit tree and passes alone on the
# base tree, before and after; shared runs only veto ------------------------------------------------

RABBIT_ANSWERS = ["caught", "executed", "not executed", "no evidence"]
BASE_ANSWERS = ["executed", "caught", "not executed", "no evidence"]
SHARED = ["names", "escaped", "dnr", "old"]  # how the shared full run reads


@st.composite
def catch_case(draw):
    return (draw(st.sampled_from(SHARED)), draw(st.sampled_from(RABBIT_ANSWERS)),
            draw(st.sampled_from(BASE_ANSWERS)), draw(st.sampled_from(BASE_ANSWERS)),
            draw(st.booleans()), draw(st.sampled_from(["full", "examples"])), draw(st.booleans()))


# Feature: hardener, Property 27: A catch is one sealed id that fails alone on the rabbit tree and passes alone on the base tree, before and after
@PURE
@given(catch_case())
def test_property_27_a_catch_needs_the_rabbit_run_to_exit_1_and_both_base_runs_to_exit_0(case):
    shared, rabbit, before, after, same_labels, arm, present = case
    node = f"{NEWF}::test_a"
    full = {"names": ("CAUGHT", [node]), "escaped": ("ESCAPED", ()), "dnr": ("DID_NOT_RUN", ()),
            "old": ("CAUGHT", [BASE_IDS[0]])}[shared]
    catches = ([catch_runs("r", node, arm, rabbit, before, after, ("l", "l", "l") if same_labels else ("a", "b", "c"))]
               if present else [])
    got = P.judge_escape({"r": pair(("ESCAPED", ()), full)}, SEAL3, catches, clear("r"))
    valid = present and rabbit == "caught" and before == "executed" and after == "executed" and not same_labels
    grants = valid and shared == "names" and arm == "full"
    if grants:
        assert got.result == "passed", got
    else:
        assert got.result != "passed", (case, got)  # nothing but a valid per-id catch grants
    if shared == "old":
        assert got.result == "failed" and "existing test" in got.reason
    if shared in ("escaped", "dnr") and valid:
        assert got.result == "did not run" or got.result == "failed"  # the shared runs veto
    assert P.is_per_id_catch(catches[0], SEAL3) == valid if present else True


def test_property_27_examples():
    new = f"{NEWF}::test_a"
    shared = pair(full=("CAUGHT", [new]))
    ok = catch_runs("r", new)
    assert P.is_per_id_catch(ok, SEAL3)
    # each of the three runs matters
    assert not P.is_per_id_catch(catch_runs("r", new, rabbit="executed"), SEAL3)
    assert not P.is_per_id_catch(catch_runs("r", new, before="caught"), SEAL3)
    assert not P.is_per_id_catch(catch_runs("r", new, after="no evidence"), SEAL3)
    assert not P.is_per_id_catch(catch_runs("r", new, labels=("x", "x", "y")), SEAL3)  # one process, not three
    assert not P.is_per_id_catch(catch_runs("r", f"{NEWF}::test_zzz"), SEAL3)  # not sealed
    got = P.judge_escape({"r": shared}, SEAL3, [catch_runs("r", new, rabbit="executed")])
    assert (got.result, got.reason) == ("failed", f"r: not caught by a sealed test alone: {new}")
    got = P.judge_escape({"r": shared}, SEAL3, [catch_runs("r", new, before="not executed")])
    assert got.result == "did not run" and "base per-id run not executed (before)" in got.reason
    got = P.judge_escape({"r": shared}, SEAL3, [catch_runs("r", new, after="no evidence")])
    assert got.result == "did not run" and "base per-id run not executed (after)" in got.reason
    # a per-id catch beside two ESCAPED shared runs is a contradiction, not a catch
    got = P.judge_escape({"r": pair()}, SEAL3, [ok])
    assert got.result == "did not run" and got.reason.startswith("r: shared runs contradict the per-id catch")
    # a per-id catch of an id that no shared run names
    got = P.judge_escape({"r": pair(full=("CAUGHT", [f"{NEWF}::TestC::test_m"]))}, SEAL3, [ok])
    assert got.result == "did not run" and "contradict" in got.reason
    # another rabbit's catch is not this rabbit's
    assert P.judge_escape({"r": shared}, SEAL3, [catch_runs("other", new)]).result == "did not run"
    # the fresh proof reads the same rule
    fresh = P.FreshOutcome("f1", True, tuple(shared), existing=tuple(existing_pair()))
    assert P.judge_fresh([fresh], SEAL3, [catch_runs("f1", new)]).result == "passed"
    assert P.judge_fresh([fresh], SEAL3).result == "did not run"
    assert P.judge_fresh([fresh], SEAL3, [catch_runs("f1", new, rabbit="executed")]).result == "failed"


def test_the_aliased_old_case_is_an_existing_failure_and_never_a_new_catch():
    # pytest collected ``tests/test_new.py::OldCase::test_old`` (its code lies in tests/helper.py), so
    # the seal does not hold it and the identity check would already have refused the Attempt.
    old = f"{NEWF}::OldCase::test_old"
    run_ = sealed_run("full", 0, verdict="CAUGHT", failing=[old])
    assert P.shared_run_veto(old, SEAL3, run_) is False
    collect = collect_record(SEAL3, "full")
    alias = C.JudgeRecord(True, (*collect.items, C.JudgeItem(old, "tests/helper.py", 4, False, True, True)), (), (), 0)
    aliased = dataclasses.replace(run_, judge=(alias, alias))
    assert P.shared_run_veto(old, SEAL3, aliased) is False  # in the collection, not in the seal
    got = P.judge_escape({"r": [sealed_run("examples", 0), aliased]}, SEAL3)
    assert got.result != "passed"
    assert P.shared_run_veto(f"{NEWF}::test_a", SEAL3, aliased) is False  # the re-check of the seal fails there


def test_shared_run_veto_reads_the_runs_own_collection_and_never_the_junit_claim_alone():
    new = f"{NEWF}::test_a"
    good = sealed_run("full", 0, verdict="CAUGHT", failing=[new])
    assert P.shared_run_veto(new, SEAL3, good)
    assert P.shared_run_veto(dotted(new), SEAL3, good)  # the junit spelling of exactly one item
    assert not P.shared_run_veto(f"{NEWF}::test_zzz", SEAL3, good)
    assert not P.shared_run_veto("", SEAL3, good)
    assert not P.shared_run_veto(new, SEAL3, dataclasses.replace(good, judge=None))
    assert not P.shared_run_veto(new, SEAL3, dataclasses.replace(good, verdict="DID_NOT_RUN"))
    # The examples arm deselects the given test, so it cannot be the one that failed there.
    assert not P.shared_run_veto(f"{NEWF}::test_b", SEAL3, sealed_run("examples", 0, verdict="CAUGHT"))
    assert P.shared_run_veto(f"{NEWF}::test_b", SEAL3, sealed_run("full", 0, verdict="CAUGHT"))
    # A broken seal in the run's own collection (a changed line) is not a catch by a new test.
    shifted = C.JudgeRecord(True, tuple(dataclasses.replace(i, line=i.line + 1) if i.node_id == new else i
                                        for i in good.judge[0].items), (), (), 0)
    assert not P.shared_run_veto(new, SEAL3, dataclasses.replace(good, judge=(shifted, shifted)))
    incomplete = dataclasses.replace(good.judge[0], complete=False)
    assert not P.shared_run_veto(new, SEAL3, dataclasses.replace(good, judge=(incomplete, incomplete)))
    twice = C.JudgeRecord(True, (*good.judge[0].items, jitem(new)), (), (), 0)
    assert not P.shared_run_veto(new, SEAL3, dataclasses.replace(good, judge=(twice, twice)))


def test_an_old_only_catch_fails_the_escape_even_next_to_a_new_catch():
    new, old = f"{NEWF}::test_a", BASE_IDS[0]
    got = P.judge_escape({"r": pair(("CAUGHT", [old]), ("CAUGHT", [new]))}, SEAL3, [catch_runs("r", new)])
    assert (got.result, got.reason) == ("failed", "r: caught by an existing test, not by a new one")
    both = P.judge_escape({"r": pair(("CAUGHT", [old, new]), ("CAUGHT", [new]))}, SEAL3, [catch_runs("r", new)],
                          clear("r"))
    assert both.result == "passed"  # one failing id of a new test is enough in that run


def test_the_judge_pair_needs_exactly_one_examples_and_one_full_run_at_seed_0():
    new = f"{NEWF}::test_a"
    ok = pair(full=("CAUGHT", [new]))
    for runs in (ok[:1], ok[1:], [ok[1], ok[1]], [*ok, ok[0]],
                 [ok[0], sealed_run("full", 1, verdict="CAUGHT", failing=[new])]):
        got = P.judge_escape({"r": runs}, SEAL3, [catch_runs("r", new)])
        assert got.result == "did not run" and "expected one examples run and one full run" in got.reason


# ---------------------------------------------------------------------------
# Property 10: fresh
# ---------------------------------------------------------------------------


@st.composite
def fresh_outcome(draw, k):
    accepted = draw(st.booleans())
    apply_error = draw(st.sampled_from(["", "", "", "does not apply"]))
    return P.FreshOutcome(f"fresh-{k}", accepted, tuple(draw(rabbit_runs(with_shape_faults=True))), apply_error)


# Feature: hardener, Property 10: The fresh proof needs a novel rabbit that a new test catches
@PURE
@given(st.lists(st.integers(1, 3), min_size=0, max_size=3, unique=True).flatmap(
    lambda ks: st.tuples(*[fresh_outcome(k) for k in ks]) if ks else st.just(())))
def test_property_10_fresh_judge(drawn):
    got = P.judge_fresh(list(drawn), SEAL3)
    all_runs = [r for f in drawn for r in f.runs]
    assert got.runs == tuple(all_runs)
    accepted = [f for f in drawn if f.accepted]
    if not accepted:
        assert (got.result, got.reason) == ("failed", "no fresh rabbit proven")
        return
    parts = []
    for f in accepted:
        if f.apply_error:
            parts.append(("did not run", f.rabbit_id, "patch did not apply", "error"))
            continue
        state, fragment, cause = oracle_pair(f.runs, "not caught by the new tests")
        parts.append((state, f.rabbit_id, fragment, cause))
    failed = [p for p in parts if p[0] == "failed"]
    dnr = [p for p in parts if p[0] == "did not run"]
    if failed:
        assert got.result == "failed" and got.reason.startswith(failed[0][1]) and failed[0][2] in got.reason
    elif dnr:
        assert got.result == "did not run" and got.cause == dnr[0][3], (got, dnr[0])
        assert got.reason.startswith(dnr[0][1]) and dnr[0][2] in got.reason, (got, dnr[0])
    else:
        assert got.result == "passed"


@PURE
@given(st.text(max_size=6), st.frozensets(st.text(max_size=6), max_size=4))
def test_property_10_novelty(patch_id, drill_ids):
    assert P.accept_fresh(patch_id, drill_ids) == (patch_id != "" and patch_id not in drill_ids)


def test_property_10_examples():
    new = f"{NEWF}::test_a"
    ok = P.FreshOutcome("f1", True, tuple(pair(full=("CAUGHT", [new]))), existing=tuple(existing_pair()))
    good = [catch_runs("f1", new)]
    assert P.judge_fresh([ok], SEAL3, good).result == "passed"
    old = P.FreshOutcome("f2", True, tuple(pair(full=("CAUGHT", [BASE_IDS[0]]))))
    got = P.judge_fresh([ok, old], SEAL3, good)
    assert (got.result, got.reason) == ("failed", "f2: caught by an existing test, not by a new one")
    assert P.judge_fresh([P.FreshOutcome("f3", False, tuple(pair()))], SEAL3).reason == "no fresh rabbit proven"
    bad = P.FreshOutcome("f4", True, (), "error: patch")
    assert P.judge_fresh([bad], SEAL3).reason == "f4: patch did not apply: error: patch"
    assert P.judge_fresh([], SEAL3).reason == "no fresh rabbit proven"
    assert P.judge_fresh([ok], None).reason == "seal not available"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Property 11: collateral
# ---------------------------------------------------------------------------

OTHER_RUNS = [(arm, seed) for arm in ARMS for seed in (*SEEDS, 9)]


@st.composite
def gate_run(draw, arm="examples", seed=0):
    verdict = draw(st.sampled_from(VERDICTS))
    executed = draw(st.integers(0, 5))
    ids = tuple(f"tests/test_old.py::t{i}" for i in range(executed))
    return run(arm, seed, verdict, executed, ids=ids, failing=ids[:1] if verdict == "CAUGHT" else (),
               reason="reason" if verdict == "DID_NOT_RUN" else "")


@st.composite
def reruns(draw):
    n = draw(st.integers(0, 5))
    out = []
    for i in range(n):
        arm = draw(st.sampled_from(ARMS))
        seed = draw(st.sampled_from(SEEDS))
        old = draw(st.sampled_from(["CAUGHT", "CAUGHT", "ESCAPED", "DID_NOT_RUN"]))
        new = draw(st.sampled_from(VERDICTS))
        ran = (arm, seed)
        if draw(st.sampled_from([False, False, False, True])):  # a re-run of another arm or seed
            ran = draw(st.sampled_from([k for k in OTHER_RUNS if k != (arm, seed)]))
        out.append(P.Rerun(f"r{i}", arm, seed, old, sealed_run(*ran, verdict=new)))
    return out


# Feature: hardener, Property 11: The collateral proof fails on any lost catch and ignores improvements
@PURE
@given(reruns())
def test_property_11_collateral_judge(rr):
    got = P.judge_collateral(rr)
    assert list(got.runs) == [r.run for r in rr]
    same = [r for r in rr if (r.run.arm, r.run.seed) == (r.arm, r.seed)]
    odd = [r for r in rr if (r.run.arm, r.run.seed) != (r.arm, r.seed)]
    lost = [r for r in same if r.run.verdict != "CAUGHT"]
    if lost:
        assert got.result == "failed"
        for r in lost:
            assert f"{r.rabbit_id} {r.arm} seed {r.seed}: {r.old_verdict} -> {r.run.verdict}" in got.reason
    elif odd:
        assert (got.result, got.cause) == ("did not run", "error")
        for r in odd:
            assert f"{r.rabbit_id} {r.arm} seed {r.seed} ran as {r.run.arm} seed {r.run.seed}" in got.reason
    elif not rr:
        assert (got.result, got.reason) == ("did not run", "no collateral reruns")
    else:
        assert got.result == "passed" and got.cause == ""
        for r in rr:
            if r.old_verdict != "CAUGHT":
                assert f"{r.rabbit_id} {r.arm} seed {r.seed}: {r.old_verdict} -> CAUGHT" in got.reason


def test_property_11_examples():
    keep = P.Rerun("r1", "examples", 0, "CAUGHT", sealed_run("examples", verdict="CAUGHT"))
    better = P.Rerun("r2", "full", 1, "ESCAPED", sealed_run("full", 1, verdict="CAUGHT"))
    got = P.judge_collateral([keep, better])
    assert got.result == "passed" and "r2 full seed 1: ESCAPED -> CAUGHT" in got.reason
    lost = P.Rerun("r3", "full", 2, "CAUGHT", run("full", 2, "BLOCKED_ELSEWHERE", ids=()))
    got = P.judge_collateral([keep, better, lost])
    assert got.result == "failed" and got.reason == "lost catch: r3 full seed 2: CAUGHT -> BLOCKED_ELSEWHERE"
    assert got.runs[2].verdict == "BLOCKED_ELSEWHERE"
    assert P.judge_collateral([]).result == "did not run"


def test_property_11_a_rerun_of_another_arm_or_seed_is_no_evidence():
    """Requirement 14.1: a re-run repeats the arm and the seed of the recorded answer."""
    odd = P.Rerun("r1", "examples", 0, "CAUGHT", run("full", 9, "CAUGHT", ids=()))
    got = P.judge_collateral([odd])
    assert (got.result, got.cause) == ("did not run", "error")
    assert got.reason == ("re-run does not repeat the recorded arm and seed: "
                          "r1 examples seed 0 ran as full seed 9")
    assert got.runs == (odd.run,)
    for declared, ran in ((("full", 1), ("full", 0)), (("full", 1), ("examples", 1))):
        mismatch = P.Rerun("r1", *declared, "CAUGHT", run(*ran, "CAUGHT", ids=()))
        assert P.judge_collateral([mismatch]).result == "did not run"
    # a lost catch among the matching re-runs still fails the proof
    lost = P.Rerun("r2", "full", 2, "CAUGHT", run("full", 2, "ESCAPED", ids=()))
    got = P.judge_collateral([odd, lost])
    assert got.result == "failed" and got.reason == "lost catch: r2 full seed 2: CAUGHT -> ESCAPED"
    # a mismatched re-run is no improvement either
    up = P.Rerun("r3", "examples", 0, "ESCAPED", run("full", 0, "CAUGHT", ids=()))
    got = P.judge_collateral([up])
    assert got.result == "did not run" and "improved" not in got.reason

# ---------------------------------------------------------------------------
# isolation (Requirement 22.5, example level; the property is Property 17)
# ---------------------------------------------------------------------------


def test_with_isolation_voids_the_proof_and_every_stored_run():
    caught = run("examples", 0, "CAUGHT", 3, ids=("a::b", "c::d", "e::f"), failing=("tests/test_new.py::t",))
    blocked = run("full", 0, "BLOCKED_ELSEWHERE", 0, ids=())
    result = S.ProofResult("passed", "", "", (caught, blocked))
    for state in ("denied", "unavailable", "compromised"):
        got = P.with_isolation(result, [facts("base", True, "enforced"), facts("escape", True, state, "why")])
        assert (got.result, got.cause) == ("did not run", "isolation")
        assert got.reason == f"proof isolation {state}: why"
        assert all(r.verdict == "DID_NOT_RUN" and not r.failing_test_ids and not r.executed_test_ids
                   for r in got.runs)
        assert len(got.runs) == 2
    # a required, enforced worktree and a not-required one change nothing
    ok = [facts("base", True, "enforced"), facts("agent", False, "not required")]
    assert P.with_isolation(result, ok) is result
    assert P.with_isolation(result, []) is result
    # whatever the judge said, even failed
    failed = S.ProofResult("failed", "x", "", (caught,))
    assert P.with_isolation(failed, [facts("base", True, "denied", "no")]).result == "did not run"


@PURE
@given(st.sampled_from(RESULTS), st.booleans(), st.lists(gate_run(), max_size=3))
def test_property_17_pure_half_a_required_unenforced_worktree_voids_any_proof(res, required, runs):
    if (res == "not required" and required) or (res == "enforced" and not required):
        return  # the facts object refuses these combinations itself
    f = facts("base", required, res, "detail")
    start = S.ProofResult("passed", "", "", tuple(runs))
    got = P.with_isolation(start, [f])
    if required and res != "enforced":
        assert got.result == "did not run" and got.cause == "isolation"
        assert got.reason.startswith(f"proof isolation {res}:")
        assert all(r.verdict == "DID_NOT_RUN" for r in got.runs)
    else:
        assert got == start


def test_m7_judge_base_reports_no_catch_and_no_pass_without_the_run_phase_cross_check():
    runs = six_runs()
    assert P.judge_base(runs, baseline_runs(), SEAL3, all_per_id()).result == "passed"
    # junit lies in the test-writable scratch and is written after the bodies: a count above the
    # start markers is compromised, never a grown suite
    inflated = [dataclasses.replace(runs[0], tests_executed=runs[0].tests_executed + 1), *runs[1:]]
    got = P.judge_base(inflated, baseline_runs(), SEAL3, all_per_id())
    assert (got.result, got.cause) == ("did not run", "isolation"), got
    assert got.reason.startswith("proof isolation compromised: result cross-check failed")
    # a CAUGHT run counts only with its run-phase cross-check
    caught = sealed_run("full", 1, verdict="CAUGHT", failing=[f"{NEWF}::test_a"])
    honest = [caught if (r.arm, r.seed) == ("full", 1) else r for r in runs]
    assert P.judge_base(honest, baseline_runs(), SEAL3, all_per_id()).reason == "flaky: seed 1"
    run_phase = caught.judge[1]
    for broken, cause in (
            (dataclasses.replace(caught, judge=None), "error"),
            (dataclasses.replace(caught, judge=(caught.judge[0],
                                                dataclasses.replace(run_phase, items=run_phase.items[:-1]))), "isolation"),
            (dataclasses.replace(caught, judge=(caught.judge[0], dataclasses.replace(run_phase, ended=()))), "isolation"),
            (dataclasses.replace(caught, tests_executed=caught.tests_executed + 2), "isolation")):
        mixed = [broken if (r.arm, r.seed) == ("full", 1) else r for r in runs]
        got = P.judge_base(mixed, baseline_runs(), SEAL3, all_per_id())
        assert (got.result, got.cause) == ("did not run", cause), got
    # a per-id answer is read only through its run's cross-check
    per_id = all_per_id()
    first = per_id[0]
    forged = dataclasses.replace(first, run=dataclasses.replace(first.run, tests_executed=first.run.tests_executed + 5))
    got = P.judge_base(runs, baseline_runs(), SEAL3, [forged, *per_id[1:]])
    assert got.result == "did not run" and "result cross-check failed" in got.reason, got
    caught_answer = dataclasses.replace(forged, answer="caught")
    got = P.judge_base(runs, baseline_runs(), SEAL3, [caught_answer, *per_id[1:]])
    assert got.result == "did not run" and "evidence not available" in got.reason, got  # never failed: CAUGHT


def test_m7_and_m5_a_shared_run_that_names_a_sealed_test_needs_the_cross_check_and_a_clean_collect_exit():
    new = f"{NEWF}::test_a"
    examples, full = pair(full=("CAUGHT", [new]))
    good = [catch_runs("r", new), catch_runs("f", new)]
    assert P.shared_run_veto(new, SEAL3, full)
    assert P.judge_escape({"r": [examples, full]}, SEAL3, good, clear("r")).result == "passed"
    inflated = dataclasses.replace(full, tests_executed=full.tests_executed + 1)
    assert P.shared_run_veto(new, SEAL3, inflated) is False
    assert P.judge_escape({"r": [examples, inflated]}, SEAL3, good).result != "passed"
    assert P.judge_fresh([P.FreshOutcome("f", True, (examples, inflated))], SEAL3, good).result != "passed"
    unclosed = dataclasses.replace(full, judge=(full.judge[0], dataclasses.replace(full.judge[1], ended=())))
    assert P.shared_run_veto(new, SEAL3, unclosed) is False
    collect_failed = dataclasses.replace(full, judge=(dataclasses.replace(full.judge[0], exit_code=2), full.judge[1]))
    assert P.shared_run_veto(new, SEAL3, collect_failed) is False


def test_h14_a_per_id_run_whose_gate_verdict_disagrees_with_its_answer_is_no_evidence():
    # exit status 0 is ESCAPED and 1 is CAUGHT at the gate; an answer that the verdict contradicts is removed
    new = f"{NEWF}::test_a"
    liar = dataclasses.replace(catch_runs("r", new).rabbit, run=sealed_run("full", 0, verdict="ESCAPED"))
    forged = dataclasses.replace(catch_runs("r", new), rabbit=liar)
    assert P.is_per_id_catch(forged, SEAL3) is False
    base_liar = dataclasses.replace(catch_runs("r", new).base_before, run=sealed_run("full", 0, verdict="CAUGHT"))
    assert P.is_per_id_catch(dataclasses.replace(catch_runs("r", new), base_before=base_liar), SEAL3) is False


def test_h14_the_per_id_answers_not_executed_and_caught_come_from_the_exit_status_alone_in_the_base_proof():
    seal = SEAL3
    per_id = [per_id_run(n, a, s, "caught" if (n, a, s) == (f"{NEWF}::test_a", "full", 2) else "executed")
              for n, a, s in expected_per_id(seal)]
    got = P.judge_base(six_runs(), baseline_runs(), seal, per_id)
    assert (got.result, got.reason) == ("failed", f"full seed 2 was CAUGHT: {NEWF}::test_a")
