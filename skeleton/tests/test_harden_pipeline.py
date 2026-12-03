"""Tests for ``redrabbit.hardener.pipeline`` (task 4.8): the order of the proofs, the end-to-end runs with
stand-ins and ``StubBoundary(enforced)``, the reconciled rules of Requirement 19.14 and the real boundary.

Validates: Requirements 4.9, 4.13, 5.8, 10.4, 11.3, 11.6, 11.7, 13.1, 13.2, 13.3, 13.5, 13.8, 13.10, 13.12,
14.5, 14.6, 16.9, 19.3, 19.14.

Every end-to-end test runs the stand-in executable of ``_harden_standins`` as the ``--kiro-cli`` prefix, on a
real temporary repository and real worktrees (system temp folder), under the ``no_real_kiro`` fixture. No test
starts kiro-cli and no git call is mocked. Every record that a pipeline run writes is loaded again with
``hardenrecord.load_file``. The session-starting tests skip with the reason ``planter capabilities not merged``
until ``caps.check() == []``. The real-boundary test is never skipped for the boundary: it fails when the
boundary is unavailable (Requirement 22.11).
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_standins as standins
import _harden_world as world
from _harden_world import git, no_real_kiro  # noqa: F401
from redrabbit.hardener import hardenrecord, holes, output, pipeline, proofarea
from redrabbit.hardener.fresh import REASON_NOT_MERGED
from redrabbit.inputs import SpecInfo
from redrabbit.records import CodeRabbit, DrillRecord, GateAnswer, Promise

pytestmark = world.needs_planter
REAL = settings(max_examples=10, deadline=None)

APP = ("VALUE = 1\n\n\ndef value():\n    return VALUE\n\n\ndef double(x):\n    return x * 2\n\n\n"
       "def triple(x):\n    return x * 3\n")
EXISTING = "from app import value\n\n\ndef test_value():\n    assert value() == 1\n"
FILES = {
    "app.py": APP.encode("utf-8"), "tests/test_app.py": EXISTING.encode("utf-8"), "pytest.ini": b"[pytest]\n",
    "README.md": b"# sample\n",
    ".kiro/red-rabbit/witnesses/test_w1.py": b"def test_w1():\n    assert False  # the witness\n",
}
NEW_TEST = "from app import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
TRIPLE_TEST = "from app import triple\n\n\ndef test_triple():\n    assert triple(2) == 6\n"
WEAK_TEST = "from app import value\n\n\ndef test_value_is_one():\n    assert value() == 1\n"
NEW = "tests/test_new.py"
PROMISES = (Promise("AC-1", "The double function doubles its argument", 1),
            Promise("AC-2", "The value constant is one", 2),
            Promise("AC-3", "The triple function triples its argument", 3))


class _ScratchIsolation(world._DoubleIsolation):
    """The double's isolation with the ``writable_paths`` that the real boundary reports (``scratch``)."""

    def finish(self, answer, prep):
        facts = super().finish(answer, prep)
        if facts.result == "enforced":
            facts = dataclasses.replace(facts, writable_paths=("scratch",))
        return facts


class PipelineBoundary(world.StubBoundary):
    """``StubBoundary(enforced)`` that records each start with its proof name."""

    def start(self, proof, area, hole=None):
        self.starts.append((proof, Path(area.scratch)))
        return _ScratchIsolation(self, proof, area)

    @property
    def proofs(self) -> list[str]:
        return [p for p, _s in self.starts]


def _patch(repo: Path, rel: str, old: str, new: str) -> str:
    """The diff that git makes for replacing ``old`` by ``new`` in ``rel`` of ``repo`` (a scratch clone)."""
    scratch = Path(tempfile.mkdtemp(prefix="rr-harden-patch-"))
    try:
        subprocess.run(["git", *world.GIT_SAFETY, "clone", "-q", "--no-hardlinks", str(repo), str(scratch / "c")],
                       capture_output=True, check=True, encoding="utf-8", errors="replace")
        target = scratch / "c" / rel
        text = target.read_text(encoding="utf-8")
        assert old in text
        target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
        return subprocess.run(["git", *world.GIT_SAFETY, "-c", "core.autocrlf=false", "diff", "--no-color"],
                              cwd=str(scratch / "c"), capture_output=True, check=True,
                              encoding="utf-8").stdout
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _rabbit(rid: str, promise: str, patch: str, claim: str) -> CodeRabbit:
    return CodeRabbit(rabbit_id=rid, promise_id=promise, patch=patch,
                      patch_id=hashlib.sha256(patch.encode("utf-8")).hexdigest(), claim=claim,
                      situation="a " + claim, status="planted")


@dataclasses.dataclass
class Case:
    repo: Path
    base: str
    plan: pipeline.HardenPlan
    boundary: PipelineBoundary
    breeder: object
    out: Path
    patches: dict
    record_path: Path
    planter_out: Path


def _answers(rid: str, verdict: str) -> dict:
    return {(rid, arm, 0): GateAnswer(verdict=verdict, gate=arm) for arm in ("examples", "full")}


def build_case(tmp: Path, *, prefix, holes_wanted=("AC-1",), named=(), breeder=None, fresh_n=1,
               caught_patch_text: str | None = None, collateral_lost: bool = False, boundary=None,
               extra_files: dict | None = None) -> Case:
    """A repository, a Drill_Record and a ``HardenPlan``.

    AC-1: ``double``'s ``* 2`` became ``* 3`` (r1, escaped: no existing test uses ``double``).
    AC-3: ``triple`` changed in a way that no test can see (r3, escaped, equivalent).
    AC-2: ``VALUE`` became 2 (r2, caught by the existing test: the one catch the Collateral_Proof re-runs).
    """
    repo, base = world.make_sample_repo({**FILES, **(extra_files or {})})
    patches = {
        "r1": _patch(repo, "app.py", "return x * 2", "return x * 3"),
        "r3": _patch(repo, "app.py", "return x * 3", "return x * 3 + 0"),
        "r2": _patch(repo, "app.py", "VALUE = 1", "VALUE = 2"),
        "fresh-caught": _patch(repo, "app.py", "return x * 2", "return x * 4"),
        "fresh-through": _patch(repo, "app.py", "return x * 3", "return x * 3 - 0"),
    }
    if collateral_lost:  # the record says r2 was caught; its patch is one that nothing catches
        patches["r2"] = patches["r3"]
    rabbits = [_rabbit("r1", "AC-1", patches["r1"], "double gives three times"),
               _rabbit("r3", "AC-3", patches["r3"], "triple adds nothing"),
               _rabbit("r2", "AC-2", patches["r2"], "value is two")]
    answers = {**_answers("r1", "ESCAPED"), **_answers("r3", "ESCAPED"), **_answers("r2", "CAUGHT")}
    record = DrillRecord(
        base_commit=base, spec_file=".kiro/specs/x/requirements.md", spec_hash="0" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=3, started_at="t0", ended_at="t1",
        commands=[], python_version=sys.version.split()[0], pytest_version="9", hypothesis_version="6",
        git_version="2", reviewer_answers_present=False, criteria=list(PROMISES))
    selection = holes.select_holes(record, {}, list(PROMISES))
    wanted = [p for p in holes_wanted]
    selection = holes.HoleSelection(
        holes=tuple(h for h in selection.holes if h.promise.id in wanted), status=selection.status)
    selected, unselected = holes.partition(selection, named)
    planter_out = tmp / "planter-out"
    record_path = tmp / "drill-record.json"
    record_path.write_text("{}\n", encoding="utf-8")
    spec = SpecInfo(spec_rel=".kiro/specs/x/requirements.md", sha256="0" * 64, criteria=tuple(PROMISES))
    plan = pipeline.HardenPlan(
        repo=repo, record_path=record_path, record=record,
        record_sha256=hashlib.sha256(record_path.read_bytes()).hexdigest(), spec=spec,
        spec_folder=Path(".kiro/specs/x"), selection=selection, selected=selected, unselected=unselected,
        tests_path="tests", fresh=fresh_n, planter_out=planter_out, out=tmp / "out", kiro_cli=tuple(prefix),
        confirm=True)
    return Case(repo, base, plan, boundary or PipelineBoundary("enforced"), breeder, tmp / "out", patches,
                record_path, planter_out)


def _files_env(monkeypatch, files: dict[str, str], mode: str = "write-files", **extra: str) -> None:
    monkeypatch.setenv("RR_STANDIN_MODE", mode)
    monkeypatch.setenv("RR_STANDIN_FILES", json.dumps(files))
    for key, value in extra.items():
        monkeypatch.setenv(key, value)


@contextlib.contextmanager
def case(tmp_path, monkeypatch, **kwargs):
    prefix = standins.write_standin(tmp_path / "stand in")
    c = build_case(tmp_path, prefix=prefix, **kwargs)
    try:
        yield c
    finally:
        with contextlib.suppress(Exception):
            world.drop_repo(c.repo)


def fake_breeder(c_patches: dict, mode: str):
    return standins.FakeBreeder(mode, caught_patch=c_patches["fresh-caught"],
                                let_through_patch=c_patches["fresh-through"])


def go(c: Case, breeder=None):
    """Run the pipeline and write the record as the CLI does; return ``(outcome, loaded record)``."""
    outcome = pipeline.run(c.plan, breeder if breeder is not None else c.breeder, c.boundary)
    written = output.write_out_folder(c.out, outcome.record, dict(outcome.diffs))
    loaded = hardenrecord.load_file(c.out / output.RECORD_NAME)
    assert written[-1].name == output.RECORD_NAME
    return outcome, loaded


def entry(loaded, promise_id: str):
    return next(p for p in loaded.promises if p.promise_id == promise_id)


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


def _snapshot(c: Case) -> dict:
    """What a run must leave alone: the Repo's files and git config, the Record_File and the Planter_Out."""
    files = {}
    for path in sorted(c.repo.rglob("*")):
        rel = path.relative_to(c.repo).as_posix()
        if path.is_file() and not rel.startswith(".git/"):
            files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    git_dir = c.repo / ".git"
    return {"files": files, "config": (git_dir / "config").read_bytes(), "head": (git_dir / "HEAD").read_bytes(),
            "record": c.record_path.read_bytes(),
            "planter_out": sorted(p.name for p in c.planter_out.glob("*")) if c.planter_out.exists() else None}


# ---------------------------------------------------------------------------------------------
# a sealed world, for the tests that need one proof but not a whole hole (test_harden_fresh.py uses it too)
# ---------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Sealed:
    case: Case
    world: pipeline.World
    hole: object
    diff_text: str
    diff_sha: str
    seal: object


@contextlib.contextmanager
def sealed_world(tmp: Path, breeder=None, boundary=None):
    """A world over a case, with the collect-only pass done (the seal) and the seed-0 stripped baseline of
    both arms taken: what ``pipeline._fresh_proof`` needs."""
    from redrabbit import drillcmd
    from redrabbit.drill import DrillLedger
    from redrabbit.hardener import attempt, gateruns, session

    prefix = standins.write_standin(tmp / "stand in")
    c = build_case(tmp, prefix=prefix, breeder=breeder, boundary=boundary)
    run_root = proofarea.new_run_root()
    w = pipeline.World(plan=c.plan, ledger=DrillLedger(), limits=pipeline.Limits(), boundary=c.boundary,
                       run_root=run_root, material=pipeline.build_material(c.plan), breeder=breeder)
    try:
        w.base = session.read_base_facts(c.repo, c.base, "tests")
        diff_text = world.make_diff(c.repo, {NEW: NEW_TEST})
        listed = attempt.listed_tests({NEW: NEW_TEST.encode("utf-8")})
        hole = c.plan.selected[0]
        collected = gateruns.run_collect(w, "collect-1", diff_text, listed, (NEW,), hole=hole)
        assert collected.outcome == "sealed", collected.reason
        world.fill_baselines(w, None)
        yield Sealed(c, w, hole, diff_text, hashlib.sha256(diff_text.encode("utf-8")).hexdigest(), collected.seal)
    finally:
        with contextlib.suppress(Exception):
            drillcmd.cleanup_captured(w.ledger, c.repo)
        with contextlib.suppress(Exception):
            proofarea.cleanup_run_root(run_root)
        with contextlib.suppress(Exception):
            world.drop_repo(c.repo)


# ---------------------------------------------------------------------------------------------
# a mixed run, once, shared by the tests that only read its result: AC-1 closes, AC-3 does not
# ---------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def closed_run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("closed")
    prefix = standins.write_standin(tmp / "stand in")
    c = build_case(tmp, prefix=prefix, holes_wanted=("AC-1", "AC-3"))
    c.breeder = fake_breeder(c.patches, "one-caught")
    before = _snapshot(c)
    with pytest.MonkeyPatch.context() as patch:
        _files_env(patch, {NEW: NEW_TEST})
        outcome, loaded = go(c)
    after = _snapshot(c)
    try:
        yield SimpleNamespace(case=c, outcome=outcome, loaded=loaded, before=before, after=after)
    finally:
        with contextlib.suppress(Exception):
            world.drop_repo(c.repo)


def test_one_hole_is_closed_and_the_written_record_loads(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    assert (e.state, e.failing_proof, e.reason) == ("CLOSED", None, ""), e.reason
    assert e.selected and e.files_written == [NEW]
    assert all(e.proofs[name]["result"] == "passed" for name in ("base", "escape", "fresh", "collateral"))
    assert closed_run.loaded.headcount["result"] == "passed" and closed_run.loaded.stopped is None


def test_a_mixed_run_exits_zero_and_holds_both_results(closed_run):
    loaded = closed_run.loaded
    assert closed_run.outcome.exit_code == 0 and not closed_run.outcome.errors
    assert [p.promise_id for p in loaded.promises] == ["AC-1", "AC-3"]
    e3 = entry(loaded, "AC-3")
    assert (e3.state, e3.failing_proof) == ("NOT CLOSED", "escape"), e3.reason
    lines = output.apply_lines(loaded, closed_run.case.repo, closed_run.case.out)
    assert len(lines) == 2 and "p1-AC-1" in lines[1] and "AC-3" not in "".join(lines)
    assert loaded.sessions_started == {"hardener": 2, "planter": 0, "total": 2}


def test_a_closed_hole_carries_a_diff_that_hashes_to_its_file(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    data = (closed_run.case.out / e.diff_path).read_bytes()
    assert hashlib.sha256(data).hexdigest() == e.diff["sha256"] and len(data) == e.diff["bytes"]
    assert closed_run.outcome.diffs["AC-1"] == data


def test_record_pieces_preserve_the_gate_evidence():
    from redrabbit.hardener import collection, gateruns

    item = collection.JudgeItem("test_x.py::test_x", "test_x.py", 1, False, True, True)
    phase = collection.JudgeRecord(True, items=(item,), exit_code=0)
    gate = gateruns.GateRunRecord("full", 2, "base", "ESCAPED", 0, 1, (), "",
                                  executed_test_ids=(item.node_id,), selected_test_ids=(item.node_id,),
                                  judge=(phase, phase))
    per_id = gateruns.PerIdRun(item.node_id, "full", 2, "executed", "", gate)
    extras = pipeline._base_extras(collection.Seal((item,)), [gate], gate, [per_id], hardenrecord.PER_ID_FORM)
    pieces = pipeline._proof_dict(pipeline.ProofResult("passed", "", runs=(gate,)), **extras)
    assert hardenrecord.gate_run_from_dict(pieces["baseline_runs"][0]) == gate
    assert pieces["collect_run"] == pieces["baseline_runs"][0]
    assert pieces["seal"] == [dataclasses.asdict(item)]
    assert (pieces["per_id_runs"][0]["arm"], pieces["per_id_runs"][0]["seed"]) == ("full", 2)


@pytest.mark.parametrize(("self_test", "canary"), [
    ("failed: unreadable", "unchanged"), ("passed", "changed"), ("passed", "not run: no check"),
])
def test_contradictory_enforcement_stops_the_proof(self_test, canary):
    from redrabbit.hardener import gateruns, isolation, states

    facts = isolation.IsolationFacts("base", "tree", True, "test-double", "stub", "enforced", "",
                                    self_test, (), ("scratch",), canary)
    record = gateruns.GateRunRecord("full", 0, "base", "ESCAPED", 0, 1, (), "", isolation=facts)
    proof = pipeline._Proof(SimpleNamespace(stop=""), pipeline._Acc())
    assert not proof.take(record)
    result = proof.finish(states.ProofResult("passed", "", runs=(record,)))
    assert (result.result, result.cause) == ("did not run", "isolation")
    assert (self_test if self_test != "passed" else canary) in result.reason
    assert pipeline._wt_entry(facts, None).proof_isolation.canary_result == canary
    trees = [states.WorktreeIso.from_evidence(role, True, "enforced", "passed", "unchanged")
             for role in states.PROOFS]
    trees.append(states.WorktreeIso.from_evidence("base", True, "enforced", self_test, canary))
    passed = {name: states.ProofResult("passed", "") for name in states.PROOFS}
    assert states.hole_state(states.HoleFacts("ok", "", "ok", "", passed, trees))[:2] == ("NOT CLOSED", "base")


def test_the_closed_record_holds_the_seal_the_per_id_runs_and_the_catches(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    base = e.proofs["base"]
    assert [s["node_id"] for s in base["seal"]] == [f"{NEW}::test_double"] == base["added_test_ids"]
    assert base["per_id_form"] == hardenrecord.PER_ID_FORM and base["collect_run"] is not None
    assert len(base["baseline_runs"]) == 6 and len(base["runs"]) == 6
    assert all("source" not in b for b in base["baseline_runs"])
    assert len(base["per_id_runs"]) == 6 and {p["answer"] for p in base["per_id_runs"]} == {"executed"}
    assert e.proofs["escape"]["catches"] and e.proofs["fresh"]["catches"]
    assert [r["rabbit_id"] for r in e.proofs["escape"]["rabbits"]] == ["r1"]
    for rabbit in (e.proofs["escape"]["rabbits"][0], e.fresh_rabbits[0]):
        assert {r["arm"] for r in rabbit["runs"]} == {"examples", "full"}
        assert {r["arm"] for r in rabbit["existing_runs"]} == {"examples", "full"}
        assert all(r["verdict"] == "CAUGHT" for r in rabbit["runs"])
        assert all(r["verdict"] == "ESCAPED" for r in rabbit["existing_runs"])
    assert e.proofs["collateral"]["reruns"][0]["rabbit_id"] == "r2"
    assert entry(closed_run.loaded, "AC-3").proofs["base"]["per_id_form"] == hardenrecord.PER_ID_FORM


def test_the_repo_files_git_config_record_file_and_planter_out_are_unchanged(closed_run):
    assert closed_run.after == closed_run.before


def test_the_collateral_proof_runs_no_witness(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    runs = e.proofs["collateral"]["runs"]
    assert runs and all(r["verdict"] == "CAUGHT" for r in runs)
    assert not any("witness" in f for r in runs for f in r["failing_test_ids"])
    assert all(w.leak_scan == "clean" for w in e.isolation.worktrees)  # the witness was stripped everywhere
    assert all(w.deleted_count >= 1 for w in e.isolation.worktrees)


def test_every_required_worktree_is_enforced_and_the_roles_are_those_of_the_design(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    assert {"agent", "apply-check", "base", "escape", "fresh", "collateral"} <= {w.role for w in e.isolation.worktrees}
    for w in e.isolation.worktrees:
        assert w.required == (w.role in hardenrecord.REQUIRED_ROLES)
        assert w.proof_isolation.result == ("enforced" if w.required else "not required")


def test_the_proofs_were_started_in_the_fixed_order(closed_run):
    first: dict[str, int] = {}
    for i, name in enumerate(closed_run.case.boundary.proofs):
        first.setdefault(name, i)
    assert first["base"] < first["escape"] < first["fresh"] < first["collateral"]


def test_the_session_prompt_is_stored_once_and_the_launch_args_hold_its_hash(closed_run):
    s = entry(closed_run.loaded, "AC-1").session
    assert s["ran"] is True and s["launched"] is True and s["prompt_text"]
    assert hashlib.sha256(s["prompt_text"].encode("utf-8")).hexdigest() == s["prompt_sha256"]
    assert s["launch_args"][-1] == f"sha256:{s['prompt_sha256']}" and s["prompt_text"] not in s["launch_args"]


def test_rule_10_4_the_apply_check_is_a_dedicated_stripped_worktree_that_runs_no_test(closed_run):
    e = entry(closed_run.loaded, "AC-1")
    apply = [w for w in e.isolation.worktrees if w.role == "apply-check"]
    assert len(apply) == 1 and apply[0].required is False and apply[0].leak_scan == "clean"
    assert apply[0].proof_isolation.result == "not required" and apply[0].deleted_count >= 1
    assert set(closed_run.case.boundary.proofs) == {"base", "escape", "fresh", "collateral"}  # no start for it


def test_rule_11_3_a_plain_test_function_must_raise_the_examples_count_and_the_baseline_is_stripped(closed_run):
    base = entry(closed_run.loaded, "AC-1").proofs["base"]
    assert base["arm_floor"] == {"full": "above", "examples": "above"}
    assert len(base["baseline_runs"]) == 6
    assert {b["tests_executed"] for b in base["baseline_runs"]} == {1}  # the stripped suite: one existing test
    assert {r["tests_executed"] for r in base["runs"]} == {2}


def test_a_stopped_run_turns_a_closed_entry_into_not_closed_at_hardener_session(closed_run):
    record = closed_run.outcome.record
    closed = next(p for p in record.promises if p.state == "CLOSED")
    cases = (("worktree removal failed", {"stopped": "worktree removal failed"}),
             ("headcount failed", {"headcount": {**record.headcount, "result": "failed",
                                                 "message": "headcount failed: x"}}))
    for veto, changed in cases:
        vetoed = pipeline._veto(closed, f"run stopped: {veto}")
        assert (vetoed.state, vetoed.failing_proof, vetoed.diff_path, vetoed.diff) == (
            "NOT CLOSED", "hardener session", None, None)
        promises = [pipeline._veto(p, veto) for p in record.promises]
        again = hardenrecord.loads(hardenrecord.dumps(dataclasses.replace(record, promises=promises, **changed)))
        assert again.promises[0].failing_proof == "hardener session"
        with pytest.raises(hardenrecord.RecordError):  # the loader refuses the run when CLOSED stays CLOSED
            hardenrecord.loads(json.dumps({**hardenrecord.to_dict(record), **changed}))


# ---------------------------------------------------------------------------------------------
# one NOT CLOSED hole per failing proof, and the run-level failures
# ---------------------------------------------------------------------------------------------

def _run_single(tmp_path, monkeypatch, *, mode=None, files=None, breeder_mode="one-caught", env=None, **kw):
    with case(tmp_path, monkeypatch, **kw) as c:
        c.breeder = fake_breeder(c.patches, breeder_mode)
        if files is not None:
            _files_env(monkeypatch, files)
        else:
            monkeypatch.setenv("RR_STANDIN_MODE", mode)
        for key, value in (env or {}).items():
            monkeypatch.setenv(key, value)
        before = _snapshot(c)
        outcome, loaded = go(c)
        assert _snapshot(c) == before
    return c, outcome, loaded


def test_a_session_that_cannot_launch_is_not_closed_at_hardener_session(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="launch-error")
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "hardener session")
    assert e.diff_path is None and not c.boundary.starts and c.breeder.calls == [] and outcome.exit_code == 0


def test_a_source_write_is_not_closed_at_attempt_check_and_writes_no_diff(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-source")
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "attempt check")
    assert e.diff_path is None and not (c.out / output.promise_folder_name(1, "AC-1")).exists()
    assert not c.boundary.starts and e.session["ran"] is True


@pytest.mark.parametrize("mode", ["write-failing", "write-flaky"])
def test_a_failing_or_flaky_test_is_not_closed_at_base(tmp_path, monkeypatch, mode):
    # the stand-in bakes the counter path into the test text, and the output refuses a diff that holds a
    # user name, so the counter lives in a fresh folder of the system temp and not under pytest's basetemp
    counter_dir = Path(tempfile.mkdtemp(prefix="rr-ctr-"))
    try:
        env = {"RR_STANDIN_COUNTER": str(counter_dir / "counter.txt")}
        c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode=mode, env=env)
    finally:
        shutil.rmtree(counter_dir, ignore_errors=True)
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "base"), e.reason
    assert e.proofs["base"]["result"] == "failed"
    assert e.diff_path is not None  # a diff file is written for a failing proof other than the first two
    assert not {"escape", "fresh", "collateral"} & set(c.boundary.proofs)
    assert e.proofs["escape"]["cause"] == "cascade" and "base" in e.proofs["escape"]["reason"]
    assert c.breeder.calls == []


def test_a_new_test_that_catches_nothing_is_not_closed_at_escape(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: WEAK_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "escape"), e.reason
    assert e.proofs["base"]["result"] == "passed" and e.proofs["escape"]["result"] == "failed"
    assert "fresh" not in c.boundary.proofs and c.breeder.calls == []


def test_a_lost_catch_is_not_closed_at_collateral(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST}, collateral_lost=True)
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "collateral"), e.reason
    assert "lost catch" in e.proofs["collateral"]["reason"]
    assert e.proofs["collateral"]["reruns"][0]["old_verdict"] == "CAUGHT"
    assert e.proofs["collateral"]["reruns"][0]["new_verdict"] == "ESCAPED"


def test_an_unselected_hole_is_not_run_and_has_no_work(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing",
                                     holes_wanted=("AC-1", "AC-3"), named=("AC-3",))
    e1 = entry(loaded, "AC-1")
    assert (e1.state, e1.reason, e1.selected, e1.diff_path) == ("NOT RUN", "not selected", False, None)
    assert e1.isolation.worktrees == [] and e1.session["ran"] == "not started"
    assert entry(loaded, "AC-3").state == "NOT CLOSED" and loaded.sessions_started["hardener"] == 1
    assert output.apply_lines(loaded, c.repo, c.out) == []


def test_a_removal_failure_exits_one_and_no_hole_is_closed(tmp_path, monkeypatch):
    import redrabbit.drillcmd as drillcmd

    real = drillcmd.cleanup_captured

    def failing(ledger, repo):
        real(ledger, repo)
        return [SimpleNamespace(path="/x/wt", message="busy")]

    monkeypatch.setattr(drillcmd, "cleanup_captured", failing)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing")
    e = entry(loaded, "AC-1")
    assert outcome.exit_code == 1 and loaded.stopped == "worktree removal failed"
    assert e.state == "NOT CLOSED" and e.diff_path is None and outcome.diffs == {}
    assert any("busy" in m for m in outcome.errors)


def test_a_headcount_failure_exits_one_and_the_record_says_so(tmp_path, monkeypatch):
    def refuse(repo, drill):
        raise pipeline.HeadcountError("headcount failed: rabbit count mismatch")

    monkeypatch.setattr(pipeline, "run_headcount", refuse)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing")
    assert outcome.exit_code == 1 and loaded.headcount["result"] == "failed"
    assert loaded.headcount["message"].startswith("headcount failed")
    assert entry(loaded, "AC-1").state == "NOT CLOSED" and outcome.diffs == {}
    assert entry(loaded, "AC-1").diff_path is None


def test_a_changed_repository_file_stops_the_run(tmp_path, monkeypatch):
    seen = {"n": 0}
    real = pipeline.guardscratch.snapshot_sha256

    def drifting(snapshot):
        seen["n"] += 1
        return real(snapshot) + ("x" if seen["n"] > 1 else "")

    monkeypatch.setattr(pipeline.guardscratch, "snapshot_sha256", drifting)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing")
    assert loaded.stopped == "repository files changed during the run" and outcome.exit_code == 1


def test_a_run_with_no_selected_hole_starts_nothing(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing", named=("AC-9",))
    assert loaded.headcount["result"] == "not run" and not c.boundary.starts and c.breeder.calls == []
    assert [p.state for p in loaded.promises] == ["NOT RUN"] and loaded.usage["before"] is None


def test_a_hole_after_a_stopped_run_reads_run_stopped(tmp_path, monkeypatch):
    from redrabbit.hardener import session

    real = session.run_session

    def escaping(world_, hole, prompt, check=None):
        result = real(world_, hole, prompt, check=check)
        return dataclasses.replace(result, escapes=("a survivor of the session",))

    monkeypatch.setattr(session, "run_session", escaping)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="write-failing", holes_wanted=("AC-1", "AC-3"))
    assert loaded.stopped == "escaped process" and outcome.exit_code == 1
    assert loaded.escapes == ["a survivor of the session"] and loaded.sessions_started["hardener"] == 1
    first, second = entry(loaded, "AC-1"), entry(loaded, "AC-3")
    assert (first.state, first.failing_proof) == ("NOT CLOSED", "hardener session")
    assert (second.state, second.failing_proof, second.reason) == (
        "NOT CLOSED", "hardener session", "run stopped: escaped process")
    assert second.session["ran"] == "not started" and not c.boundary.starts


def test_a_breeder_escape_without_stopped_stops_the_run_and_vetoes_closed(tmp_path, monkeypatch):
    real = pipeline._breed

    def escaping(world_, hole, taken):
        return dataclasses.replace(real(world_, hole, taken), escapes=("a straggler of the planter",), stopped="")

    monkeypatch.setattr(pipeline, "_breed", escaping)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert loaded.stopped == "escaped process" and outcome.exit_code == 1
    assert loaded.escapes == ["a straggler of the planter"]
    assert e.state == "NOT CLOSED" and e.diff_path is None and outcome.diffs == {}


def test_the_veto_reasons_are_the_spec_words(tmp_path, monkeypatch):
    import redrabbit.drillcmd as drillcmd

    real = drillcmd.cleanup_captured
    monkeypatch.setattr(drillcmd, "cleanup_captured",
                        lambda ledger, repo: (real(ledger, repo), [SimpleNamespace(path="/x/wt", message="busy")])[1])
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof, e.reason) == ("NOT CLOSED", "hardener session", "worktree removal failed")


def test_the_veto_reason_of_a_failed_headcount_is_headcount_failed(tmp_path, monkeypatch):
    def refuse(repo, drill):
        raise pipeline.HeadcountError("headcount failed: rabbit count mismatch")

    monkeypatch.setattr(pipeline, "run_headcount", refuse)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.reason) == ("NOT CLOSED", "headcount failed")


def test_a_headcount_that_is_not_passed_vetoes_closed(tmp_path, monkeypatch):
    real = pipeline._headcount
    monkeypatch.setattr(pipeline, "_headcount",
                        lambda *a, **k: {**real(*a, **k), "result": "not run", "message": "x"})
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert e.state == "NOT CLOSED" and e.diff_path is None and outcome.diffs == {}


def test_a_null_usage_text_stays_null():
    assert pipeline._reading({"text": None, "figures": {}, "reason": "r"})["text"] is None
    assert pipeline._reading({"text": "t", "figures": {}, "reason": ""})["text"] == "t"


def test_a_usage_reading_that_raises_is_a_stopped_record(tmp_path, monkeypatch):
    def boom(world_):
        raise RuntimeError("usage exploded")

    monkeypatch.setattr(pipeline.planterbridge, "read_usage", boom)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    assert loaded.stopped == "crashed: RuntimeError" and outcome.exit_code == 1
    assert isinstance(outcome.exception, RuntimeError) and c.boundary.starts == []
    assert entry(loaded, "AC-1").state == "NOT CLOSED" and outcome.diffs == {}


def test_a_base_facts_read_that_raises_is_a_stopped_record(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("git went away")

    monkeypatch.setattr(pipeline.session_mod, "read_base_facts", boom)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    assert loaded.stopped == "crashed: OSError" and outcome.exit_code == 1
    assert isinstance(outcome.exception, OSError) and c.boundary.starts == []
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "hardener session")


# ---------------------------------------------------------------------------------------------
# Property 14 (pipeline half): the order, with the gate runs and the judges replaced by recording stubs
# ---------------------------------------------------------------------------------------------

class RecordingBreeder:
    """A stand-in breeder that notes what had happened when it was called."""

    def __init__(self, inner, log: list) -> None:
        self.inner, self.log = inner, log
        self.at_call: list[list[str]] = []
        self.calls: list = []

    def breed(self, req):
        self.calls.append(req)
        self.at_call.append(list(self.log))
        return self.inner.breed(req)


def _stub_gate(monkeypatch, log: list, verdicts: dict, cause: str):
    from redrabbit.hardener import collection, gateruns, proofs
    from redrabbit.hardener.states import ProofResult

    item = collection.JudgeItem(node_id=f"{NEW}::test_double", file=NEW, line=4, given=False, selected=True,
                                location_agrees=True)

    def collect(world_, label, diff_text, listed=(), new_files=(), *, hole=None):
        log.append("collect")
        return gateruns.CollectRunRecord("sealed", "", collection.Seal((item,)), None)

    def run_arm(world_, label, patch, arm, seed, role, proof, isolated=True, seal=None, per_id=(), *, hole=None):
        log.append(proof)
        return gateruns.GateRunRecord(arm=arm, seed=seed, label=label, verdict="ESCAPED", exit_code=0,
                                      tests_executed=1, failing_test_ids=(), reason=""), ()

    def judge(name):
        def inner(*args, **kwargs):
            result = verdicts[name]
            return ProofResult(result, f"stub {name}", cause if result == "did not run" else "")
        return inner

    monkeypatch.setattr(gateruns, "run_collect", collect)
    monkeypatch.setattr(gateruns, "run_arm", run_arm)
    for name in ("base", "escape", "fresh", "collateral"):
        monkeypatch.setattr(proofs, f"judge_{name}", judge(name))


@REAL
@given(base=st.sampled_from(["passed", "failed", "did not run"]),
       escape=st.sampled_from(["passed", "failed", "did not run"]),
       fresh_=st.sampled_from(["passed", "failed", "did not run"]),
       cause=st.sampled_from(["unavailable", "isolation", "error"]),
       mode=st.sampled_from(["one-caught", "one-let-through", "none"]))
def test_property_14_the_proofs_run_in_the_fixed_order_and_never_start_work_that_cannot_count(
        base, escape, fresh_, cause, mode):
    # Feature: hardener, Property 14: The proofs run in the fixed order and never start work that cannot count
    # **Validates: Requirements 13.1, 13.3, 14.5**
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(prefix="rr-harden-p14-") as raw:
        tmp = Path(raw)
        prefix = standins.write_standin(tmp / "stand in")
        c = build_case(tmp, prefix=prefix)
        try:
            log: list[str] = []
            verdicts = {"base": base, "escape": escape, "fresh": fresh_, "collateral": "passed"}
            _stub_gate(patch, log, verdicts, cause)
            breeder = RecordingBreeder(fake_breeder(c.patches, mode), log)
            _files_env(patch, {NEW: NEW_TEST})
            outcome = pipeline.run(c.plan, breeder, c.boundary)
            e = outcome.record.promises[0]
            proofs_run = [n for n in dict.fromkeys(log) if n in ("base", "escape", "fresh", "collateral")]
            assert proofs_run == [n for n in ("base", "escape", "fresh", "collateral") if n in proofs_run]
            base_ok, escape_ok = base == "passed", escape == "passed"
            assert ("escape" in log) == base_ok
            assert bool(breeder.calls) == (base_ok and escape_ok)
            fresh_ok = fresh_ == "passed" or (fresh_ == "did not run" and cause in ("unavailable", "isolation"))
            assert ("collateral" in log) == (base_ok and escape_ok and fresh_ok)
            if breeder.calls:
                at = breeder.at_call[0]
                assert "base" in at and "escape" in at and "collateral" not in at
                assert e.diff is not None  # the diff hash was recorded before the breeder was called
            if e.diff is not None:
                assert e.diff["sha256"] == hashlib.sha256(outcome.diffs["AC-1"]).hexdigest()
        finally:
            world.drop_repo(c.repo)


# ---------------------------------------------------------------------------------------------
# the reconciled rules of Requirement 19.14 (4.9, 5.8, 10.4, 11.3, 11.7)
# ---------------------------------------------------------------------------------------------

def test_rule_4_9_planted_and_rejected_fresh_candidates_are_counted_with_fresh_ids(tmp_path):
    from redrabbit.hardener import fresh

    with sealed_world(tmp_path) as s:
        patches = s.case.patches
        good = standins.FakeBreeder("one-caught", caught_patch=patches["fresh-caught"])._candidate(
            patches["fresh-caught"], number=1)
        bad = standins.FakeBreeder("plant-error").breed(None).candidates[0]
        good = dataclasses.replace(good, rabbit_id="fresh-p1-AC-1-r1", planter_rabbit_id="p1-AC-1-r1")
        bad = dataclasses.replace(bad, rabbit_id="fresh-p1-AC-1-r2", planter_rabbit_id="p1-AC-1-r2")

        class Two:
            def breed(self, req):
                return fresh.FreshResult(True, "", "", (good, bad))

        s.world.breeder = Two()
        result, _catches, not_applied, entries, _refusals = pipeline._fresh_proof(
            s.world, s.hole, pipeline._Acc(), s.diff_text, s.diff_sha, s.seal)
        assert result.result == "passed", result.reason
        assert [e["rabbit_id"] for e in entries] == ["fresh-p1-AC-1-r1", "fresh-p1-AC-1-r2"]
        assert [n["rabbit_id"] for n in not_applied] == ["fresh-p1-AC-1-r2"]
        ledger = pipeline._merged_ledger(s.world)
        assert "fresh-p1-AC-1-r1" in ledger.planted_ids and "fresh-p1-AC-1-r2" in ledger.plant_errors
        assert all(i.startswith("fresh-") for i in ledger.plant_errors)
        from redrabbit import drillcmd

        assert drillcmd.cleanup_captured(ledger, s.case.repo) == []
        s.world.ledger = ledger
        head = pipeline._headcount(s.world, {}, "", "t0", "t1", "", [])
        assert head["result"] == "passed", head["message"]
        assert head["planted_count"] == head["counted_back_count"] == 1


def test_rule_5_8_a_dirty_status_before_the_session_is_did_not_run(tmp_path, monkeypatch):
    from redrabbit.hardener import forbidden

    monkeypatch.setattr(forbidden, "hide_deleted", lambda *a, **k: None)  # the strip leaves a dirty status
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "hardener session")
    assert e.session["ran"] == "not started" and not c.boundary.starts


def test_rule_5_8_a_changed_head_or_index_is_did_not_run(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, mode="touch-git-admin")
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "hardener session")
    assert "git admin files changed" in e.reason and e.session["ran"] is False


def test_rule_10_4_a_byte_that_differs_is_a_refusal(tmp_path, monkeypatch):
    from redrabbit.hardener import session

    real = session.apply_check

    def tampered(world_, diff_bytes, attempt, new_files, label="apply-check"):
        broken = {p: dataclasses.replace(f, data=(f.data or b"") + b"#") for p, f in attempt.files.items()}
        return real(world_, diff_bytes, dataclasses.replace(attempt, files=broken), new_files, label)

    monkeypatch.setattr(session, "apply_check", tampered)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "attempt check")
    assert e.reason.startswith("diff does not reproduce") and e.diff_path is None
    assert not c.boundary.starts  # no test ran in the apply check or after it
    assert [w.role for w in e.isolation.worktrees] == ["agent", "apply-check"]


def test_rule_11_3_a_hypothesis_only_attempt_passes_with_an_unchanged_examples_count(tmp_path, monkeypatch):
    given_test = ("from hypothesis import given, strategies as st\n\nfrom app import double\n\n\n"
                  "@given(st.integers(min_value=0, max_value=5))\ndef test_double_is_twice(n):\n"
                  "    assert double(n) == n + n\n")
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: given_test}, holes_wanted=("AC-3",),
                                      extra_files={"hyp_note.py": b"import hypothesis  # the base names it\n"})
    e = entry(loaded, "AC-3")
    base = e.proofs["base"]
    assert e.failing_proof in (None, "base", "escape", "fresh", "collateral"), (e.failing_proof, e.reason)
    assert base["arm_floor"] == {"full": "above", "examples": "equal"}
    assert [s["given"] for s in base["seal"]] == [True]
    examples = [b["tests_executed"] for b in base["baseline_runs"] if b["arm"] == "examples"]
    assert [r["tests_executed"] for r in base["runs"] if r["arm"] == "examples"] == examples
    assert base["result"] == "passed", base["reason"]
    assert {p["run"]["arm"] for p in base["per_id_runs"]} == {"full"}  # the examples arm selects no sealed id


NEVER = ("import pytest\n\nfrom app import double\n\n\n@pytest.mark.parametrize(\"n\", [])\n"
         "def test_double(n):\n    assert double(n) == n * 2\n")  # an empty parameter set: the body never starts


def test_rule_11_7_a_sealed_test_whose_body_never_starts_gives_test_not_executed(tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEVER})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "base"), e.reason
    assert e.proofs["base"]["result"] == "failed"
    assert e.proofs["base"]["reason"].startswith(f"test not executed: {NEW}::test_double")  # the id may carry [NOTSET]


def test_rule_11_7_a_duplicate_selection_gives_did_not_run_never_not_executed(tmp_path, monkeypatch):
    from redrabbit.hardener import gateruns

    real = gateruns.run_arm

    def duplicating(world_, label, patch, arm, seed, role, proof, isolated=True, seal=None, per_id=(), **kw):
        ids = tuple(per_id)
        return real(world_, label, patch, arm, seed, role, proof, isolated, seal,
                    ids + ids if label == "base-full-1" else ids, **kw)

    monkeypatch.setattr(gateruns, "run_arm", duplicating)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    base = e.proofs["base"]
    assert (base["result"], e.failing_proof) == ("did not run", "base"), base["reason"]
    assert "test not executed" not in base["reason"]


def test_rule_11_7_missing_per_id_evidence_gives_did_not_run(tmp_path, monkeypatch):
    from redrabbit.hardener import gateruns

    real = gateruns.run_arm

    def dropping(world_, label, patch, arm, seed, role, proof, isolated=True, seal=None, per_id=(), **kw):
        record, pids = real(world_, label, patch, arm, seed, role, proof, isolated, seal, per_id, **kw)
        return record, (pids[:-1] if label == "base-full-2" else pids)

    monkeypatch.setattr(gateruns, "run_arm", dropping)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST})
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "base")
    assert e.proofs["base"]["result"] == "did not run"
    assert e.proofs["base"]["reason"].startswith("per-id run missing")


def test_the_stripped_baseline_is_taken_before_the_diff_is_applied_to_a_testing_worktree(tmp_path, monkeypatch):
    from redrabbit.hardener import gateruns

    calls: list[tuple[str, bool]] = []
    real = gateruns.run_arm

    def spy(world_, label, patch, arm, seed, role, proof, *a, **kw):
        calls.append((label, patch is None))
        return real(world_, label, patch, arm, seed, role, proof, *a, **kw)

    monkeypatch.setattr(gateruns, "run_arm", spy)
    _run_single(tmp_path, monkeypatch, mode="write-failing")
    first_patched = next(i for i, (_lab, unpatched) in enumerate(calls) if not unpatched)
    assert [lab for lab, _u in calls[:first_patched]] == [f"baseline-{a}-{s}" for s in (0, 1, 2)
                                                          for a in ("examples", "full")]


def test_an_isolation_fault_in_the_collect_only_pass_is_base_did_not_run_with_cause_isolation(
        tmp_path, monkeypatch):
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST},
                                     boundary=PipelineBoundary("unavailable", reason="no sandbox"))
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("NOT CLOSED", "base")
    assert (e.proofs["base"]["result"], e.proofs["base"]["cause"]) == ("did not run", "isolation")
    assert e.proofs["base"]["seal"] == [] and e.proofs["base"]["baseline_runs"] == []
    assert c.boundary.proofs == ["base"]  # one start: the collect-only pass; no Gate_Run was retried


# ---------------------------------------------------------------------------------------------
# the real boundary (Requirement 22.11): never skipped for the boundary; on Windows it runs only
# with RR_NATIVE_WINDOWS_ISOLATION=1 (Requirement 23.6)
# ---------------------------------------------------------------------------------------------

@world.needs_native_windows  # Windows: only with RR_NATIVE_WINDOWS_ISOLATION=1 (Requirement 23.6)
def test_end_to_end_with_the_real_boundary_and_a_valid_stand_in_test(tmp_path, monkeypatch):
    from redrabbit.hardener import isolation

    boundary = isolation.OsBoundary()
    mechanism, why = boundary.probe()
    assert mechanism, f"the real boundary is unavailable on this machine: {why}"  # never a skip (Requirement 22.11)
    c, outcome, loaded = _run_single(tmp_path, monkeypatch, files={NEW: NEW_TEST}, boundary=boundary)
    e = entry(loaded, "AC-1")
    assert (e.state, e.failing_proof) == ("CLOSED", None), e.reason
    for w in e.isolation.worktrees:
        if w.required:
            assert w.proof_isolation.result == "enforced" and w.proof_isolation.canary_result == "unchanged"
            assert w.proof_isolation.mechanism in ("landlock", "appcontainer")


def test_the_isolation_text_of_an_unavailable_boundary_is_written_in_the_words_the_loader_accepts():
    from redrabbit.hardener.isolation import IsolationFacts

    def facts(self_test, canary):
        return IsolationFacts(role="base", path="p", required=True, mechanism="", platform="linux",
                              result="unavailable", reason="why", self_test=self_test, readable_forbidden_paths=(),
                              writable_paths=("scratch",), canary_result=canary)

    entry_ = pipeline._wt_entry(facts("not run: the import check still reads rebindable state", "not checked"), None)
    assert (entry_.proof_isolation.self_test, entry_.proof_isolation.canary_result) == (
        "not run: the import check still reads rebindable state", "not checked")
    assert entry_.proof_isolation.reason == "why"
    for text in ("unchanged", "changed", "not checked", "not run", "not run: why", "changed: zone/x"):
        assert pipeline._wt_entry(facts("passed", text), None).proof_isolation.canary_result == text
    assert pipeline._wt_entry(facts("not run", "weird"), None).proof_isolation.canary_result == "not run"
    assert pipeline._wt_entry(facts("not run", "x"), None).proof_isolation.self_test == "not run"
    kept = pipeline._wt_entry(facts("failed: a read was allowed", "changed: zone/x"), None).proof_isolation
    assert (kept.self_test, kept.canary_result) == ("failed: a read was allowed", "changed: zone/x")
    assert pipeline._wt_entry(facts("failed", "unchanged"), None).proof_isolation.self_test == "failed: self-test"
    assert pipeline._wt_entry(facts("passed", "unchanged"), None).proof_isolation.self_test == "passed"


def test_the_skip_condition_of_this_file_is_the_planter_capabilities_and_nothing_else():
    from redrabbit.hardener import caps

    mark = world.needs_planter.mark
    assert mark.name == "skipif" and mark.kwargs["reason"] == "planter capabilities not merged"
    assert bool(mark.args[0]) == (caps.check() != [])


def test_assemble_promises_walks_the_holes_in_position_order_and_raises_on_a_missing_outcome(tmp_path):
    prefix = standins.write_standin(tmp_path / "stand in")
    c = build_case(tmp_path, prefix=prefix, holes_wanted=("AC-1", "AC-3"), named=("AC-3",))
    try:
        assert [h.promise.id for h in c.plan.selection.holes] == ["AC-1", "AC-3"]
        with pytest.raises(KeyError):
            pipeline.assemble_promises(c.plan, {})
        out = pipeline._not_started(c.plan.selected[0], "a test reason")
        entries = pipeline.assemble_promises(c.plan, {"AC-3": out})
        assert [e.promise_id for e in entries] == ["AC-1", "AC-3"]
        assert entries[1] is out.entry and entries[1].failing_proof == "hardener session"
        assert entries[0].state == "NOT RUN" and entries[0].isolation.worktrees == []
        assert "AC-2" not in {e.promise_id for e in entries}  # a Promise that is not a Hole never appears
    finally:
        world.drop_repo(c.repo)
