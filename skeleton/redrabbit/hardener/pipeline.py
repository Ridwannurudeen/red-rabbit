"""The hardener pipeline: one Selected_Hole at a time, then the run-level checks (tasks 4.7, 4.12).

``run(plan, breeder, boundary, limits)`` reads the usage, walks the Holes in position order, and returns a
``HardenOutcome`` whose record the loader (``hardenrecord.load_file``) accepts once ``output.write_out_folder``
has written it. A Selected_Hole goes through the order of H14:

1. the hardener session (``session.run_session``) and the Attempt_Check, then the Proposed_Diff;
2. the apply check (a dedicated live worktree, no test), the collect-only pass (``gateruns.run_collect``) and
   the identity check that gives the seal; a refusal there is NOT CLOSED ``attempt check`` with no proof and no
   diff file;
3. the stripped baseline (six unpatched ``run_arm`` calls, role ``base``), kept in ``world.baselines`` for
   ``recheck_seal`` and never read from the Drill_Record;
4. the four proofs in ``states.next_step`` order, each wrapped by ``proofs.with_isolation``. A proof loop stops
   at the first isolation fact that is not ``enforced`` and no Gate_Run is retried. The proofs that did not run
   are recorded ``did not run`` with the reason of the proof that stopped the run;
5. ``states.hole_state`` gives the state.

Everything that is not a Gate_Run goes through the modules of the same package: the gate runs through
``gateruns.run_arm`` (always isolated), the judges through ``proofs``, the headcount through ``headcountrec``.
Worktrees are removed in one ``finally`` path (``drillcmd.cleanup_captured``).

``assemble_promises`` returns one entry per Hole of the input Drill_Record in position order. An
Unselected_Hole gets ``unselected_entry``: state ``NOT RUN``, no worktree, no session, no gate run.

The fresh-rabbit step takes the worktrees of the planter's private ledger from the bridge. The
``FreshRequest`` carries the hardener's ledger, and a bridge that already moved ids into it (``PlanterBreeder``)
and one that did not (a stand-in) are both merged here: a candidate whose id the ledger already holds is not
added twice.

What this module does not do: it never prints, never writes the Out_Folder (the CLI does, through
``output.write_out_folder``) and never merges a rabbit into a real branch (the invariant of the product).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from redrabbit import containment, drillcmd, guardscratch
from redrabbit.drill import DrillLedger
from redrabbit.hardener import (
    collection,
    forbidden,
    fresh,
    gateruns,
    hardenrecord,
    headcountrec,
    planterbridge,
    proofarea,
    proofs,
    prompt as prompt_mod,
    session as session_mod,
    states,
)
from redrabbit.hardener.attempt import check_attempt
from redrabbit.hardener.gateruns import CatchRuns, GateRunRecord, PerIdRun
from redrabbit.hardener.hardenrecord import (
    PER_ID_FORM,
    HardenRecord,
    IsolationEntry,
    ProofIsolationEntry,
    PromiseEntry,
    WorktreeEntry,
)
from redrabbit.hardener.holes import HoleInfo, HoleSelection
from redrabbit.hardener.isolation import IsolationFacts
from redrabbit.hardener.states import ProofResult
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.records import CodeRabbit

__all__ = [
    "HardenOutcome", "HardenPlan", "HoleOutcome", "Limits", "RUN_NOTES", "World", "assemble_promises",
    "build_material", "run", "run_hole", "unselected_entry",
]

ARMS = gateruns.ARMS
BASE_SEEDS = proofs.BASE_SEEDS
RABBIT_SEED = proofs.RABBIT_SEED
RUN_NOTES = forbidden.OTHER_NOTES
NOT_SELECTED = "not selected"
_MAX_EXCERPT = 2000
_NOT_PLANTED_PREFIXES = ("patch did not apply", "worktree could not be created")
_DEFAULT_FLOOR = {"full": "above", "examples": "equal"}


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Limits:
    session_seconds: int = 600
    gate_seconds: float = 900.0


@dataclass(frozen=True)
class HardenPlan:
    """What the CLI hands to the pipeline (design, "HardenPlan, HardenOutcome, World")."""

    repo: Path
    record_path: Path
    record: Any  # DrillRecord
    record_sha256: str
    spec: Any  # SpecInfo
    spec_folder: Path
    selection: HoleSelection
    selected: tuple[HoleInfo, ...]
    unselected: tuple[HoleInfo, ...]
    tests_path: str | None
    fresh: int
    planter_out: Path
    out: Path
    kiro_cli: tuple[str, ...]
    confirm: bool = False

    @property
    def base_commit(self) -> str:
        return self.record.base_commit


@dataclass
class World:
    """Run state passed down. Not stored."""

    plan: HardenPlan
    ledger: DrillLedger
    limits: Limits
    boundary: Any
    run_root: Path
    material: forbidden.Material
    breeder: Any = None
    sessions: list = field(default_factory=list)
    stop: str = ""
    base: Any = None
    baselines: dict = field(default_factory=dict)
    removal_error: str = ""
    hole: Any = None
    is_test_path: Any = None
    escapes: list = field(default_factory=list)
    planter_sessions: int = 0
    tried_drill: dict = field(default_factory=dict)  # rabbit id -> CodeRabbit whose patch was tried
    tried_fresh: dict = field(default_factory=dict)  # fresh id -> FreshCandidate
    fresh_promise: dict = field(default_factory=dict)  # fresh id -> the id of the promise it was bred for


@dataclass(frozen=True)
class HoleOutcome:
    entry: PromiseEntry
    diff_bytes: bytes | None = None  # the bytes behind ``entry.diff`` (a diff file may be written for them)


@dataclass(frozen=True)
class HardenOutcome:
    record: HardenRecord
    diffs: Mapping[str, bytes]  # promise id -> Proposed_Diff bytes, only where a diff file may be written
    exit_code: int  # 0, or 1 for a stopped run, a removal or headcount failure
    errors: tuple[str, ...] = ()
    exception: BaseException | None = None  # an unexpected exception, already turned into ``stopped``


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _short(text: object, n: int = 300) -> str:
    return str(text)[:n]


def _join(diff_text: str, patch: str) -> str:
    """The Proposed_Diff and a rabbit patch as one patch text (one ``git apply``)."""
    head = diff_text if diff_text.endswith("\n") else diff_text + "\n"
    tail = patch if patch.endswith("\n") else patch + "\n"
    return head + tail


def _code_rabbits(record: Any) -> list[CodeRabbit]:
    return [r for r in getattr(record, "rabbits", ()) if isinstance(r, CodeRabbit)]


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return str(path).replace("\\", "/")


def _output_exclusion(repo: Path, out: Path) -> list[str]:
    try:
        rel = Path(out).resolve().relative_to(Path(repo).resolve())
    except (ValueError, OSError):
        return []
    return [] if rel == Path(".") else [rel.as_posix()]


def build_material(plan: HardenPlan) -> forbidden.Material:
    """What the leak scan compares with: digests of the record and the planter's files, the texts of every
    Code_Rabbit and the repo-relative paths of the Record_File and the Planter_Out when they lie in the Repo."""
    digests: set[str] = {plan.record_sha256} if plan.record_sha256 else set()
    out = Path(plan.planter_out)
    try:
        if out.is_dir():
            for path in out.rglob("*"):
                if path.is_file() and path.stat().st_size <= forbidden.MAX_DIGEST_BYTES:
                    digests.add(hashlib.sha256(path.read_bytes()).hexdigest())
    except OSError:
        pass
    needles: list[str] = []
    for rabbit in _code_rabbits(plan.record):
        for text in (rabbit.patch, rabbit.claim, rabbit.situation):
            if isinstance(text, str) and text.strip():
                needles.append(text)
    extra: list[str] = []
    for path in (plan.record_path, plan.planter_out):
        try:
            rel = Path(path).resolve().relative_to(Path(plan.repo).resolve()).as_posix()
        except (ValueError, OSError):
            continue
        if rel and rel != ".":
            extra.append(rel)
    return forbidden.Material(digests=frozenset(digests), needles=tuple(needles), extra_paths=tuple(extra))


# ---------------------------------------------------------------------------
# record pieces
# ---------------------------------------------------------------------------


def _run_dict(r: GateRunRecord) -> dict[str, Any]:
    return {
        "arm": r.arm, "seed": r.seed, "label": r.label, "verdict": r.verdict, "exit_code": r.exit_code,
        "tests_executed": r.tests_executed, "failing_test_ids": list(r.failing_test_ids), "reason": r.reason,
    }


def _per_id_dict(p: PerIdRun) -> dict[str, Any]:
    return {"node_id": p.node_id, "answer": p.answer, "detail": p.detail, "run": _run_dict(p.run)}


def _catch_dict(c: CatchRuns) -> dict[str, Any]:
    return {
        "rabbit_id": c.rabbit_id, "node_id": c.node_id, "arm": c.arm, "rabbit": _per_id_dict(c.rabbit),
        "base_before": _per_id_dict(c.base_before), "base_after": _per_id_dict(c.base_after),
    }


def _proof_dict(p: ProofResult, **extra: Any) -> dict[str, Any]:
    return {"result": p.result, "reason": p.reason, "cause": p.cause, "runs": [_run_dict(r) for r in p.runs],
            **extra}


def _dnr(reason: str, cause: str = "cascade") -> ProofResult:
    return ProofResult("did not run", reason, cause)  # type: ignore[arg-type]


def _guard_dict(hardener: tuple[tuple[str, ...], int], planter: tuple[tuple[str, ...], int]) -> dict[str, Any]:
    first = [_short(line) for line in (*hardener[0], *planter[0])][:5]
    return {"count": hardener[1] + planter[1], "first": first, "hardener": hardener[1], "planter": planter[1]}


def _self_test_text(text: str) -> str:
    """The self-test field in the words the record loader accepts; the detail stays in ``reason``."""
    if text in ("passed", "not run") or text.startswith(("failed: ", "not run: ")):
        return text
    if text.startswith("failed"):
        return "failed: " + (text[len("failed"):].lstrip(" :") or "self-test")
    return "not run"


def _canary_text(text: str) -> str:
    """The canary field: ``changed`` (a breach) is kept and never reported as ``not run``.

    The loader has no ``not run: <why>`` form for the canary, so that text is written as ``not run``.
    """
    if text in ("unchanged", "changed", "not checked", "not run") or text.startswith("changed: "):
        return text
    return "not run"


def _wt_entry(f: IsolationFacts, template: forbidden.PrepFacts | None) -> WorktreeEntry:
    """A worktree object from one IsolationFacts and the strip facts of the same Base_Commit.

    ``run_arm`` returns the isolation facts of a worktree and not its ``PrepFacts``. The strip depends only on
    the Base_Commit and the material, so the count and the paths come from the preparation of the agent
    worktree (or the apply check) of the same hole. A prep fault shows in the isolation reason.
    """
    role = f.role
    leak = "clean"
    if f.reason.startswith("forbidden material on disk: "):
        leak = f.reason[len("forbidden material on disk: "):]
    deleted = list(template.deleted_paths)[:200] if template is not None else []
    return WorktreeEntry(
        role=role, required=f.required, path=str(f.path),
        deleted_count=template.deleted_count if template is not None else 0, deleted_paths=deleted,
        leak_scan=leak, isolation_notes=forbidden.isolation_notes(role),
        proof_isolation=ProofIsolationEntry(
            mechanism=f.mechanism, platform=f.platform, result=f.result, reason=f.reason,
            self_test=_self_test_text(f.self_test), readable_forbidden_paths=list(f.readable_forbidden_paths),
            writable_paths=list(f.writable_paths), canary_result=_canary_text(f.canary_result)))


def _prep_entry(role: str, path: str, prep: forbidden.PrepFacts | None) -> WorktreeEntry:
    leak = prep.leak_scan if prep is not None else "not run: no preparation"
    return WorktreeEntry(
        role=role, required=False, path=path,
        deleted_count=prep.deleted_count if prep is not None else 0,
        deleted_paths=list(prep.deleted_paths)[:200] if prep is not None else [], leak_scan=leak,
        isolation_notes=forbidden.isolation_notes(role),
        proof_isolation=ProofIsolationEntry(
            mechanism=None, platform=sys.platform, result="not required", reason="", self_test="not run",
            readable_forbidden_paths=[], writable_paths=[], canary_result="not run"))


def _base_extras(seal: collection.Seal | None, baselines: Sequence[GateRunRecord],
                 collect_run: GateRunRecord | None, per_id: Sequence[PerIdRun], form: str) -> dict[str, Any]:
    items = list(seal.items) if seal is not None else []
    return {
        "baseline_runs": [
            {"arm": b.arm, "seed": b.seed, "verdict": b.verdict, "exit_code": b.exit_code,
             "tests_executed": b.tests_executed} for b in baselines],
        "arm_floor": dict(collection.arm_floor(seal)) if seal is not None else dict(_DEFAULT_FLOOR),
        "added_test_ids": [i.node_id for i in items],
        "seal": [{"node_id": i.node_id, "file": i.file, "line": i.line, "given": i.given} for i in items],
        "collect_run": _run_dict(collect_run) if collect_run is not None else None,
        "per_id_runs": [_per_id_dict(p) for p in per_id],
        "per_id_form": form,
    }


def _empty_proofs(result: ProofResult, seal: collection.Seal | None = None,
                  baselines: Sequence[GateRunRecord] = (), collect_run: GateRunRecord | None = None,
                  per_id: Sequence[PerIdRun] = (), form: str = PER_ID_FORM) -> dict[str, Any]:
    return {
        "base": _proof_dict(result, **_base_extras(seal, baselines, collect_run, per_id, form)),
        "escape": _proof_dict(result, rabbits=[], catches=[]),
        "fresh": _proof_dict(result, catches=[], not_applied=[]),
        "collateral": _proof_dict(result, reruns=[]),
    }


_NO_SESSION = {
    "ran": "not started", "reason": "", "launched": False, "duration_seconds": 0, "launch_args": [],
    "prompt_sha256": "", "prompt_length": 0, "prompt_text": "", "exit_code": None, "output_excerpt": "",
}


def unselected_entry(hole: HoleInfo) -> PromiseEntry:
    """The entry of an Unselected_Hole: ``NOT RUN``, no work of any kind (H12)."""
    proofs_ = _empty_proofs(_dnr(NOT_SELECTED), form="")
    return PromiseEntry(
        promise_id=hole.promise.id, promise_position=hole.position, selected=False,
        escaped_rabbit_ids=[r.rabbit_id for r in hole.escaped], session=dict(_NO_SESSION), files_written=[],
        attempt={"accepted": False, "reason": NOT_SELECTED, "paths": []}, diff_path=None, diff=None,
        proofs=proofs_, fresh_rabbits=[], guard_refusals=_guard_dict(((), 0), ((), 0)),
        isolation=IsolationEntry(worktrees=[]), state="NOT RUN", failing_proof=None, reason=NOT_SELECTED)


def assemble_promises(plan: HardenPlan, outcomes: Mapping[str, HoleOutcome]) -> list[PromiseEntry]:
    """One entry per Hole of the input record in position order. A Promise that is not a Hole never appears."""
    selected = {h.promise.id for h in plan.selected}
    entries: list[PromiseEntry] = []
    for hole in plan.selection.holes:
        pid = hole.promise.id
        if pid in selected:
            if pid not in outcomes:
                raise KeyError(f"no outcome for the selected hole {pid!r}")
            entries.append(outcomes[pid].entry)
        else:
            entries.append(unselected_entry(hole))
    return entries


# ---------------------------------------------------------------------------
# gate-run helpers
# ---------------------------------------------------------------------------


class _Proof:
    """The runs and isolation facts of one proof, and whether its loop must stop."""

    def __init__(self, world: World, acc: _Acc) -> None:
        self.world, self.acc = world, acc
        self.facts: list[IsolationFacts] = []
        self.broken = False

    def take(self, record: GateRunRecord, pids: Sequence[PerIdRun] = ()) -> bool:
        """Note one Gate_Run and its per-id runs. False when the loop must stop (a fact that is not enforced,
        a removal that failed, or a stopped run)."""
        self.acc.worktree(record)
        for r in (record, *(p.run for p in pids)):
            if r.isolation is not None:
                self.facts.append(r.isolation)
                if r.isolation.required and r.isolation.result != "enforced":
                    self.broken = True
        if record.reason.startswith("worktree removal not confirmed"):
            self.world.stop = self.world.stop or "worktree removal failed"
        return not (self.broken or self.world.stop)

    def finish(self, result: ProofResult) -> ProofResult:
        return proofs.with_isolation(result, self.facts)


class _Acc:
    """The worktree objects of one hole, in creation order."""

    def __init__(self) -> None:
        self.entries: list[WorktreeEntry] = []
        self.template: forbidden.PrepFacts | None = None

    def worktree(self, record: GateRunRecord) -> None:
        if record.isolation is not None:
            self.entries.append(_wt_entry(record.isolation, self.template))


def _arm(world: World, hole: HoleInfo, label: str, patch: str | None, arm: str, seed: int, role: str,
         proof: str, seal: collection.Seal | None = None, per_id: Sequence[str] = ()
         ) -> tuple[GateRunRecord, tuple[PerIdRun, ...]]:
    """One isolated Gate_Run. There is no other way to start a gate in this module and no retry."""
    record, pids = gateruns.run_arm(world, label, patch, arm, seed, role, proof, True, seal, tuple(per_id),
                                    hole=hole)
    if label not in {r.rabbit_id for r in _code_rabbits(world.plan.record)}:
        world.ledger.plant_errors.pop(label, None)  # a label that is no rabbit is not a plant error
    return record, pids


def _tried(world: World, rabbit: CodeRabbit, record: GateRunRecord) -> None:
    """Note that a rabbit's patch was tried. It is planted once any run applied it."""
    world.tried_drill.setdefault(rabbit.rabbit_id, rabbit)
    if record.verdict == "DID_NOT_RUN" and record.reason.startswith(_NOT_PLANTED_PREFIXES):
        return
    world.ledger.planted_ids.add(rabbit.rabbit_id)
    world.ledger.plant_errors.pop(rabbit.rabbit_id, None)


def _catches(world: World, hole: HoleInfo, rabbit_id: str, joined: str, diff_text: str, seal: collection.Seal,
             role: str, proof: str, shared: Sequence[GateRunRecord], pf: _Proof) -> list[CatchRuns]:
    """The one-id runs of H14 (4): for each sealed id that a CAUGHT shared run names, the id alone on the base
    tree, on the rabbit tree and on the base tree again."""
    sealed = {i.node_id for i in seal.items}
    out: list[CatchRuns] = []
    for rec in shared:
        if rec.verdict != "CAUGHT" or rec.judge is None or len(rec.judge) != 2:
            continue
        for node in collection.failed_node_ids(rec.judge[1]):
            if node not in sealed:
                continue
            found: list[PerIdRun] = []
            for patch in (diff_text, joined, diff_text):
                r, pids = _arm(world, hole, rabbit_id, patch, rec.arm, RABBIT_SEED, role, proof, seal, (node,))
                if not pf.take(r, pids):
                    return out
                one = next((p for p in pids if p.node_id == node), None)
                if one is None:
                    break
                found.append(one)
            else:
                out.append(CatchRuns(rabbit_id, node, rec.arm, rabbit=found[1], base_before=found[0],
                                     base_after=found[2]))
    return out


# ---------------------------------------------------------------------------
# the proofs
# ---------------------------------------------------------------------------


def _base_proof(world: World, hole: HoleInfo, acc: _Acc, diff_text: str, seal: collection.Seal,
                collect_facts: list[IsolationFacts]) -> tuple[ProofResult, list[GateRunRecord], list[PerIdRun]]:
    pf = _Proof(world, acc)
    pf.facts.extend(collect_facts)
    baselines: list[GateRunRecord] = []
    for seed in BASE_SEEDS:
        for arm in ARMS:
            rec, _none = _arm(world, hole, f"baseline-{arm}-{seed}", None, arm, seed, "base", "base")
            world.baselines[gateruns.baseline_key(arm, seed)] = rec
            baselines.append(rec)
            if not pf.take(rec):
                break
        if pf.broken or world.stop:
            break
    runs: list[GateRunRecord] = []
    per_id: list[PerIdRun] = []
    if not (pf.broken or world.stop):
        for seed in BASE_SEEDS:
            for arm in ARMS:
                ids = [i.node_id for i in collection.arm_selection(seal, arm)]
                rec, pids = _arm(world, hole, f"base-{arm}-{seed}", diff_text, arm, seed, "base", "base",
                                 seal, ids)
                runs.append(rec)
                per_id.extend(pids)
                if not pf.take(rec, pids):
                    break
            if pf.broken or world.stop:
                break
    result = proofs.judge_base(runs, baselines, seal, per_id)
    return pf.finish(result), baselines, per_id


def _escape_proof(world: World, hole: HoleInfo, acc: _Acc, diff_text: str, seal: collection.Seal
                  ) -> tuple[ProofResult, list[dict[str, Any]], list[CatchRuns]]:
    pf = _Proof(world, acc)
    shared_by: dict[str, list[GateRunRecord]] = {}
    existing_by: dict[str, list[GateRunRecord]] = {}
    catches: list[CatchRuns] = []
    for rabbit in hole.escaped:
        rid = rabbit.rabbit_id
        joined = _join(diff_text, rabbit.patch)
        shared_by[rid], existing_by[rid] = [], []
        for arm in ARMS:
            rec, pids = _arm(world, hole, rid, joined, arm, RABBIT_SEED, "escape", "escape", seal)
            _tried(world, rabbit, rec)
            shared_by[rid].append(rec)
            if not pf.take(rec, pids):
                break
        if not (pf.broken or world.stop):
            for arm in ARMS:  # the existing-test runs: the rabbit tree without the New_Test_Files
                rec, pids = _arm(world, hole, rid, rabbit.patch, arm, RABBIT_SEED, "escape", "escape")
                existing_by[rid].append(rec)
                if not pf.take(rec, pids):
                    break
        if not (pf.broken or world.stop):
            catches.extend(_catches(world, hole, rid, joined, diff_text, seal, "escape", "escape",
                                    shared_by[rid], pf))
        if pf.broken or world.stop:
            break
    result = proofs.judge_escape(shared_by, seal, catches, existing_by) if shared_by else \
        ProofResult("did not run", "no escaped rabbit to test", "error")
    rabbits: list[dict[str, Any]] = []
    for rid, shared in shared_by.items():
        one = proofs.judge_escape({rid: shared}, seal, [c for c in catches if c.rabbit_id == rid],
                                  {rid: existing_by.get(rid, [])})
        rabbits.append({"rabbit_id": rid, "passed": one.result == "passed", "reason": one.reason,
                        "runs": [_run_dict(r) for r in (*shared, *existing_by.get(rid, []))]})
    return pf.finish(result), rabbits, catches


def _breed(world: World, hole: HoleInfo, taken: frozenset[str]) -> fresh.FreshResult:
    plan = world.plan
    drill_patch_ids = frozenset(r.patch_id for r in _code_rabbits(plan.record))
    try:
        req = fresh.FreshRequest(
            repo=plan.repo, base_commit=plan.record.base_commit, spec=plan.spec, promise=hole.promise,
            position=hole.position, count=plan.fresh, planter_out=plan.planter_out,
            kiro_cli=tuple(plan.kiro_cli), drill_patch_ids=drill_patch_ids, ledger=world.ledger,
            taken_ids=taken)
        return world.breeder.breed(req)
    except Exception as exc:  # noqa: BLE001 - the bridge never raises; a stand-in might
        return fresh.FreshResult(True, "", _short(f"planter error: {type(exc).__name__}: {exc}"))


def _fresh_proof(world: World, hole: HoleInfo, acc: _Acc, diff_text: str, diff_sha: str, seal: collection.Seal
                 ) -> tuple[ProofResult, list[CatchRuns], list[dict[str, Any]], list[dict[str, Any]],
                            tuple[tuple[str, ...], int]]:
    """``(result, catches, not_applied, fresh_rabbit entries, (refusal lines, count))``."""
    plan = world.plan
    taken = frozenset(r.rabbit_id for r in getattr(plan.record, "rabbits", ()))
    drill_patch_ids = frozenset(r.patch_id for r in _code_rabbits(plan.record))
    result = _breed(world, hole, taken)
    sessions = result.sessions_started if result.sessions_started is not None else result.sessions_started_seen
    world.planter_sessions += int(sessions or 0)
    world.escapes.extend(result.escapes)
    if result.stopped:
        world.stop = world.stop or result.stopped
    elif result.escapes:
        world.stop = world.stop or "escaped process"
    count = result.guard_refusal_count if result.guard_refusal_count is not None else result.guard_refusal_seen
    refusals = (tuple(result.guard_refusals), int(count or 0))
    for cand in result.candidates:
        world.tried_fresh.setdefault(cand.rabbit_id, cand)
        world.fresh_promise.setdefault(cand.rabbit_id, hole.promise.id)
    not_applied = [{"rabbit_id": c.rabbit_id, "reason": _short(c.apply_error or headcountrec.NOT_APPLIED_REASON)}
                   for c in result.candidates if not c.applied or c.apply_error]
    entries: list[dict[str, Any]] = []
    proof, cause, why = fresh.fresh_proof_outcome(result)
    if hashlib.sha256(diff_text.encode("utf-8")).hexdigest() != diff_sha:
        return (ProofResult("failed", "proposed diff changed during breeding"), [], not_applied, entries,
                refusals)
    if result.error:
        proof, cause, why = "did not run", "error", result.error
    if proof:
        for cand in result.candidates:
            entries.append(_fresh_entry(cand, False, ()))
        return ProofResult("did not run", why, cause), [], not_applied, entries, refusals  # type: ignore[arg-type]
    pf = _Proof(world, acc)
    outcomes: list[proofs.FreshOutcome] = []
    catches: list[CatchRuns] = []
    for cand in result.candidates:
        accepted = bool(cand.accepted and cand.applied and proofs.accept_fresh(cand.patch_id, drill_patch_ids))
        if not accepted or pf.broken or world.stop:
            outcomes.append(proofs.FreshOutcome(cand.rabbit_id, False))
            entries.append(_fresh_entry(cand, False, ()))
            continue
        label = f"{cand.rabbit_id}-run"
        joined = _join(diff_text, cand.patch)
        shared: list[GateRunRecord] = []
        existing: list[GateRunRecord] = []
        apply_error = ""
        for arm in ARMS:
            rec, pids = _arm(world, hole, label, joined, arm, RABBIT_SEED, "fresh", "fresh", seal)
            shared.append(rec)
            if rec.verdict == "DID_NOT_RUN" and rec.reason.startswith("patch did not apply"):
                apply_error = rec.reason
                not_applied.append({"rabbit_id": cand.rabbit_id, "reason": _short(rec.reason)})
                break
            if not pf.take(rec, pids):
                break
        if not apply_error and not (pf.broken or world.stop):
            for arm in ARMS:
                rec, pids = _arm(world, hole, label, cand.patch, arm, RABBIT_SEED, "fresh", "fresh")
                existing.append(rec)
                if not pf.take(rec, pids):
                    break
        if not apply_error and not (pf.broken or world.stop):
            catches.extend(_catches(world, hole, cand.rabbit_id, joined, diff_text, seal, "fresh", "fresh",
                                    shared, pf))
        outcomes.append(proofs.FreshOutcome(cand.rabbit_id, True, tuple(shared), apply_error, tuple(existing)))
        entries.append(_fresh_entry(cand, True, (*shared, *existing)))
    judged = proofs.judge_fresh(outcomes, seal, catches)
    return pf.finish(judged), catches, not_applied, entries, refusals


def _fresh_entry(cand: fresh.FreshCandidate, accepted: bool, runs: Sequence[GateRunRecord]) -> dict[str, Any]:
    return {
        "rabbit_id": cand.rabbit_id, "planter_rabbit_id": cand.planter_rabbit_id, "patch_id": cand.patch_id,
        "bug_shape": cand.bug_shape, "quote": cand.quote, "diff": cand.patch, "accepted": accepted,
        "applied": cand.applied, "reject_stage": cand.reject_stage, "runs": [_run_dict(r) for r in runs]}


def _collateral_proof(world: World, hole: HoleInfo, acc: _Acc, diff_text: str, seal: collection.Seal
                      ) -> tuple[ProofResult, list[proofs.Rerun]]:
    pf = _Proof(world, acc)
    by_id = {r.rabbit_id: r for r in _code_rabbits(world.plan.record)}
    reruns: list[proofs.Rerun] = []
    for key in sorted(world.plan.record.answers, key=lambda k: (str(k[0]), str(k[1]), repr(k[2]))):
        if not (isinstance(key, tuple) and len(key) == 3):
            continue
        rid, arm, seed = key
        answer = world.plan.record.answers[key]
        verdict = answer if isinstance(answer, str) else getattr(answer, "verdict", None)
        rabbit = by_id.get(rid)
        if rabbit is None or arm not in ARMS or verdict != "CAUGHT" or not isinstance(seed, int):
            continue
        rec, pids = _arm(world, hole, rid, _join(diff_text, rabbit.patch), arm, seed, "collateral",
                         "collateral", seal)
        _tried(world, rabbit, rec)
        reruns.append(proofs.Rerun(rid, arm, seed, "CAUGHT", rec))
        if not pf.take(rec, pids):
            break
    return pf.finish(proofs.judge_collateral(reruns)), reruns


# ---------------------------------------------------------------------------
# one hole
# ---------------------------------------------------------------------------


def _session_dict(sess: Any, prompt: str) -> dict[str, Any]:
    return {
        "ran": sess.ran, "reason": _short(sess.reason), "launched": bool(sess.launched),
        "duration_seconds": float(sess.duration_seconds), "launch_args": list(sess.launch_args),
        "prompt_sha256": sess.prompt_sha256, "prompt_length": sess.prompt_length, "prompt_text": prompt,
        "exit_code": sess.exit_code, "output_excerpt": sess.output_excerpt[:_MAX_EXCERPT]}


def _failure_entry(hole: HoleInfo, *, session: dict[str, Any], proof_name: str, reason: str,
                   attempt: dict[str, Any] | None = None, files: Sequence[str] = (),
                   entries: Sequence[WorktreeEntry] = (), proofs_: dict[str, Any] | None = None,
                   guard: dict[str, Any] | None = None, diff: tuple[str, bytes, int] | None = None,
                   fresh_rabbits: Sequence[dict[str, Any]] = ()) -> PromiseEntry:
    """A NOT CLOSED entry. ``proof_name`` is the failing proof; ``proofs_`` defaults to four cascaded proofs."""
    cascade = _dnr(f"not reached: {reason}"[:300])
    diff_path = diff_obj = None
    if diff is not None:
        folder = f"{_folder(hole)}/proposed-tests.diff"
        diff_path = folder
        diff_obj = {"sha256": hashlib.sha256(diff[1]).hexdigest(), "bytes": len(diff[1]), "files": diff[2]}
    return PromiseEntry(
        promise_id=hole.promise.id, promise_position=hole.position, selected=True,
        escaped_rabbit_ids=[r.rabbit_id for r in hole.escaped], session=session, files_written=list(files),
        attempt=attempt or {"accepted": False, "reason": "not reached", "paths": []}, diff_path=diff_path,
        diff=diff_obj, proofs=proofs_ if proofs_ is not None else _empty_proofs(cascade),
        fresh_rabbits=list(fresh_rabbits), guard_refusals=guard or _guard_dict(((), 0), ((), 0)),
        isolation=IsolationEntry(worktrees=list(entries)), state="NOT CLOSED", failing_proof=proof_name,
        reason=_short(reason))


def _folder(hole: HoleInfo) -> str:
    from redrabbit.hardener.output import promise_folder_name

    return promise_folder_name(hole.position, hole.promise.id)


def _not_started(hole: HoleInfo, reason: str) -> HoleOutcome:
    session = dict(_NO_SESSION, reason=_short(reason))
    return HoleOutcome(_failure_entry(hole, session=session, proof_name="hardener session", reason=reason))


def run_hole(world: World, hole: HoleInfo) -> HoleOutcome:
    """Run one Selected_Hole (the flow of the design, "One hole")."""
    plan = world.plan
    world.hole = hole
    spec_rel = _rel(plan.spec_folder, plan.repo) if Path(plan.spec_folder).is_absolute() else str(plan.spec_folder)
    prompt = prompt_mod.build_prompt(hole.promise, spec_rel.replace("\\", "/"), plan.tests_path or "")
    texts = [t for r in _code_rabbits(plan.record) for t in (r.patch, r.claim, r.situation) if t]
    if prompt_mod.shared_substring_len(prompt, texts, hole.promise.text) >= prompt_mod.SHARED_LIMIT:
        return _not_started(hole, "prompt leaks rabbit text")
    acc = _Acc()
    paths_before = len(world.ledger.worktree_paths)
    sess = session_mod.run_session(
        world, hole, prompt, check=lambda attempt: check_attempt(attempt, world.base, world.is_test_path))
    world.sessions.append(sess)
    agent_paths = world.ledger.worktree_paths[paths_before:]
    acc.template = sess.prep
    if sess.prep is not None:
        acc.entries.append(_prep_entry("agent", agent_paths[0] if agent_paths else "", sess.prep))
    guard = _guard_dict((sess.guard_refusals, sess.guard_refusal_count), ((), 0))
    session = _session_dict(sess, prompt)
    if sess.escapes:
        world.escapes.extend(sess.escapes)
        world.stop = world.stop or "escaped process"
        why = f"escaped process: {sess.escapes[0]}"
        return HoleOutcome(_failure_entry(hole, session={**session, "ran": False, "reason": _short(why)},
                                          proof_name="hardener session", reason=why, entries=acc.entries,
                                          guard=guard))
    if sess.removal_error or world.removal_error:
        world.stop = world.stop or "worktree removal failed"
    if sess.ran is not True:
        why = sess.reason or "the session did not run"
        return HoleOutcome(_failure_entry(hole, session=session, proof_name="hardener session", reason=why,
                                          entries=acc.entries, guard=guard))
    attempt = sess.attempt
    verdict = sess.verdict
    paths = [e.path for e in attempt.entries] if attempt is not None else []
    if verdict is None or not verdict.accepted or attempt is None:
        reason = (verdict.reason if verdict is not None else "") or "no test written"
        return HoleOutcome(_failure_entry(
            hole, session=session, proof_name="attempt check", reason=reason, entries=acc.entries, guard=guard,
            attempt={"accepted": False, "reason": reason, "paths": paths}))
    refused = {"accepted": False, "paths": paths}
    if sess.diff_bytes is None:
        reason = sess.diff_error or "the proposed diff could not be made"
        return HoleOutcome(_failure_entry(hole, session=session, proof_name="attempt check", reason=reason,
                                          entries=acc.entries, guard=guard, attempt={**refused, "reason": reason}))
    diff_bytes = bytes(sess.diff_bytes)
    ok_attempt = {"accepted": True, "reason": "", "paths": paths}
    files = list(verdict.new_files)
    diff_sha = hashlib.sha256(diff_bytes).hexdigest()
    check = session_mod.apply_check(world, diff_bytes, attempt, verdict.new_files)
    if check.facts is not None:
        acc.entries.append(_prep_entry("apply-check", str(check.facts.path), check.prep))
    if check.removal_error:
        world.stop = world.stop or "worktree removal failed"
    if not check.ok:
        reason = check.reason or check.removal_error or "the apply check failed"
        return HoleOutcome(_failure_entry(hole, session=session, proof_name="attempt check", reason=reason,
                                          entries=acc.entries, guard=guard, attempt={**refused, "reason": reason}))
    if acc.template is None:
        acc.template = check.prep
    diff_text = diff_bytes.decode("utf-8")
    collect = gateruns.run_collect(world, f"collect-{hole.position}", diff_text, verdict.listed,
                                   verdict.new_files, hole=hole)
    if collect.run is not None:
        acc.worktree(collect.run)
    if collect.removal_error:
        world.stop = world.stop or "worktree removal failed"
    if collect.outcome == "refused":
        return HoleOutcome(_failure_entry(hole, session=session, proof_name="attempt check",
                                          reason=collect.reason, entries=acc.entries, guard=guard,
                                          attempt={**refused, "reason": collect.reason}))
    diff_info = (hole.promise.id, diff_bytes, len(files))
    collect_facts = [collect.run.isolation] if collect.run is not None and collect.run.isolation else []
    results: dict[str, ProofResult] = {}
    extras: dict[str, Any] = {"seal": None, "baselines": [], "per_id": [], "rabbits": [], "catches_e": [],
                              "catches_f": [], "not_applied": [], "fresh_rabbits": [], "reruns": []}
    refusals_planter: tuple[tuple[str, ...], int] = ((), 0)
    seal = collect.seal
    if collect.outcome != "sealed" or seal is None:
        results["base"] = ProofResult("did not run", collect.reason or "the collect-only pass did not seal",
                                      "isolation" if collect.outcome == "isolation" else "error")
    else:
        extras["seal"] = seal
        result, baselines, per_id = _base_proof(world, hole, acc, diff_text, seal, collect_facts)
        results["base"] = result
        extras["baselines"], extras["per_id"] = baselines, per_id
        while not world.stop:
            step = states.next_step(results)
            if step == "stop":
                break
            if step == "escape":
                res, rabbits, catches = _escape_proof(world, hole, acc, diff_text, seal)
                results["escape"], extras["rabbits"], extras["catches_e"] = res, rabbits, catches
            elif step == "fresh":
                res, catches, not_applied, entries_f, refusals_planter = _fresh_proof(
                    world, hole, acc, diff_text, diff_sha, seal)
                results["fresh"], extras["catches_f"] = res, catches
                extras["not_applied"], extras["fresh_rabbits"] = not_applied, entries_f
            else:
                res, reruns = _collateral_proof(world, hole, acc, diff_text, seal)
                results["collateral"], extras["reruns"] = res, reruns
    stopper = next((n for n in states.PROOFS if n in results and results[n].result != "passed"
                    and not (n == "fresh" and results[n].cause in ("unavailable", "isolation"))), None)
    why = f"{stopper} did not pass: {results[stopper].reason}" if stopper else (
        f"run stopped: {world.stop}" if world.stop else "not reached")
    for name in states.PROOFS:
        results.setdefault(name, _dnr(_short(why)))
    entries_all = list(acc.entries)
    facts = states.HoleFacts(
        session="ok", session_reason="", attempt="ok", attempt_reason="", proofs=results,
        worktrees=[states.WorktreeIso(w.role, w.required, w.proof_isolation.result) for w in entries_all])
    state, failing, reason = states.hole_state(facts)
    if failing in results and results[failing].result == "passed":
        # a proof that says passed with no required worktree, or one that is not enforced, did not pass
        results[failing] = ProofResult("did not run", _short(reason), "error", results[failing].runs)
    proof_dicts = {
        "base": _proof_dict(results["base"], **_base_extras(
            extras["seal"], extras["baselines"], collect.run, extras["per_id"], PER_ID_FORM)),
        "escape": _proof_dict(results["escape"], rabbits=extras["rabbits"],
                              catches=[_catch_dict(c) for c in extras["catches_e"]]),
        "fresh": _proof_dict(results["fresh"], catches=[_catch_dict(c) for c in extras["catches_f"]],
                             not_applied=extras["not_applied"]),
        "collateral": _proof_dict(results["collateral"], reruns=[
            {"rabbit_id": r.rabbit_id, "arm": r.arm, "seed": r.seed, "old_verdict": r.old_verdict,
             "new_verdict": r.run.verdict} for r in extras["reruns"]]),
    }
    guard = _guard_dict((sess.guard_refusals, sess.guard_refusal_count), refusals_planter)
    entry = _failure_entry(
        hole, session=session, proof_name=failing or "", reason=reason, attempt=ok_attempt, files=files,
        entries=entries_all, proofs_=proof_dicts, guard=guard, diff=diff_info,
        fresh_rabbits=extras["fresh_rabbits"])
    if state == "CLOSED":
        entry = dataclasses.replace(entry, state="CLOSED", failing_proof=None, reason="")
    return HoleOutcome(entry, diff_bytes)


# ---------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------


def _veto(entry: PromiseEntry, reason: str) -> PromiseEntry:
    """A run that was stopped, or whose headcount was not passed, has no CLOSED promise and no diff file.

    The loader allows only ``hardener session`` as the failing proof of a promise whose attempt check and four
    proofs all show as passed, so that label stays and ``reason`` (the spec words) names the true cause.
    """
    if entry.selected and entry.state == "CLOSED":
        entry = dataclasses.replace(entry, state="NOT CLOSED", failing_proof="hardener session",
                                    reason=_short(reason))
    return dataclasses.replace(entry, diff_path=None, diff=None) if entry.selected else entry


def _loop(world: World, outcomes: dict[str, HoleOutcome], usage: dict[str, Any]) -> None:
    for hole in world.plan.selected:
        pid = hole.promise.id
        if world.stop:
            outcomes[pid] = _not_started(hole, f"run stopped: {world.stop}")
            continue
        try:
            if "before" not in usage:
                usage["before"] = planterbridge.read_usage(world)
            outcomes[pid] = run_hole(world, hole)
        except Exception as exc:  # noqa: BLE001 - one unexpected fault stops the run, not the process
            world.stop = world.stop or f"crashed: {type(exc).__name__}"
            outcomes[pid] = _not_started(hole, f"run stopped: {world.stop}")
            usage["exception"] = exc


def _merged_ledger(world: World) -> DrillLedger:
    fresh_new = [c for c in world.tried_fresh.values()
                 if c.rabbit_id not in world.ledger.planted_ids and c.rabbit_id not in world.ledger.plant_errors]
    return headcountrec.merge_ledgers(world.ledger, None, fresh_new)


def run(plan: HardenPlan, breeder: Any, boundary: Any, limits: Limits | None = None) -> HardenOutcome:
    """Run the hardener over the selected Holes of ``plan`` and return the record, the diffs and the exit code.

    ``containment.ContainmentError`` propagates before anything starts. ``KeyboardInterrupt`` removes every
    worktree and propagates. Any other exception is a stopped run (``crashed: <type>``) with the record and the
    exception in the outcome.
    """
    limits = limits or Limits()
    started_at = _now()
    repo = Path(plan.repo)
    errors: list[str] = []
    outcomes: dict[str, HoleOutcome] = {}
    usage: dict[str, Any] = {}
    selected = bool(plan.selected)
    remote_snapshot: Any = {}
    files_before = ""
    excluded = _output_exclusion(repo, plan.out)
    if selected:
        containment.verify(repo)
        remote_snapshot = containment.snapshot_remotes(repo)
        files_before = guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, excluded))
    run_root = proofarea.new_run_root() if selected else Path()
    world = World(
        plan=plan, ledger=DrillLedger(watch_exclude=list(excluded)), limits=limits, boundary=boundary,
        run_root=run_root, material=build_material(plan), breeder=breeder)
    cleanup_errors: list[Any] = []
    merged_error = ""
    try:
        if selected:
            try:
                world.base = session_mod.read_base_facts(repo, plan.record.base_commit, plan.tests_path or "",
                                                         [c.text for c in getattr(plan.spec, "criteria", ())])
            except Exception as exc:  # noqa: BLE001 - a fault here is a stopped run with a record
                world.stop = f"crashed: {type(exc).__name__}"
                usage["exception"] = exc
            _loop(world, outcomes, usage)
        if usage.get("before") is not None and any(s.launched for s in world.sessions):
            try:
                usage["after"] = planterbridge.read_usage(world)
            except Exception as exc:  # noqa: BLE001
                world.stop = world.stop or f"crashed: {type(exc).__name__}"
                usage["exception"] = usage.get("exception") or exc
    finally:
        try:
            world.ledger = _merged_ledger(world)
        except Exception as exc:  # noqa: BLE001 - a headcount that cannot be built is a failed headcount
            merged_error = f"{type(exc).__name__}: {exc}"
        cleanup_errors = drillcmd.cleanup_captured(world.ledger, repo) if selected else []
        if selected:
            try:
                proofarea.cleanup_run_root(world.run_root)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"proof area cleanup failed: {type(exc).__name__}: {exc}")
    ended_at = _now()
    for e in cleanup_errors:
        errors.append(f"could not remove {e.path}: {e.message}")
        world.stop = world.stop or "worktree removal failed"
    if selected:
        try:
            files_after = guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(repo, excluded))
        except Exception as exc:  # noqa: BLE001
            files_after = f"unreadable: {exc}"
        if files_after != files_before:
            world.stop = world.stop or "repository files changed during the run"
    headcount = _headcount(world, remote_snapshot, files_before, started_at, ended_at, merged_error, errors)
    if headcount["result"] == "failed":
        errors.append(headcount["message"])
    stopped = world.stop or None
    veto = None
    if stopped == "worktree removal failed":
        veto = stopped  # the reason of Requirement 5.11
    elif stopped:
        veto = f"run stopped: {stopped}"
    elif headcount["result"] != "passed":
        veto = "headcount failed" if headcount["result"] == "failed" else f"headcount {headcount['result']}"
    entries = assemble_promises(plan, outcomes)
    diffs: dict[str, bytes] = {}
    if veto:
        entries = [_veto(e, veto) for e in entries]
    else:
        diffs = {o.entry.promise_id: o.diff_bytes for o in outcomes.values()
                 if o.diff_bytes is not None and o.entry.diff_path is not None
                 and o.entry.failing_proof not in ("attempt check", "hardener session")}
    usage_dict = _usage_dict(usage)
    launched = sum(1 for s in world.sessions if s.launched)
    record = HardenRecord(
        version=hardenrecord.VERSION, repo=str(plan.repo), base_commit=plan.record.base_commit,
        spec_folder=_rel(plan.spec_folder, plan.repo) if Path(plan.spec_folder).is_absolute()
        else str(plan.spec_folder).replace("\\", "/"),
        record_file=str(plan.record_path), record_sha256=plan.record_sha256, planter_out=str(plan.planter_out),
        fresh_requested=plan.fresh, tests_path=plan.tests_path, started_at=started_at, ended_at=ended_at,
        kiro_cli_prefix=list(plan.kiro_cli),
        sessions_started={"hardener": launched, "planter": world.planter_sessions,
                          "total": launched + world.planter_sessions},
        usage=usage_dict, headcount=headcount, escapes=[str(e) for e in world.escapes],
        isolation_notes=RUN_NOTES, stopped=stopped, promises=entries)
    exc = usage.get("exception")
    return HardenOutcome(record=record, diffs=diffs, exit_code=1 if (stopped or veto or errors) else 0,
                         errors=tuple(errors), exception=exc if isinstance(exc, BaseException) else None)


def _reading(reading: Mapping[str, Any]) -> dict[str, Any]:
    """A reading as the record stores it: ``text`` is a string, or null when the reading has no text."""
    text = reading.get("text")
    return {"text": None if text is None else str(text), "figures": dict(reading.get("figures") or {}),
            "reason": str(reading.get("reason") or "")}


def _usage_dict(usage: dict[str, Any]) -> dict[str, Any]:
    before, after = usage.get("before"), usage.get("after")
    if before is None or after is None:
        return {"before": None, "after": None, "by_name": {}, "credits_used": None,
                "reason": "no session started"}
    used = planterbridge.credits_used(before, after)
    total = used.get("total")
    reason = "" if total is not None else "the credit figures could not be compared"
    return {"before": _reading(before), "after": _reading(after), "by_name": dict(used.get("by_name", {})),
            "credits_used": float(total) if total is not None else None, "reason": reason}


def _headcount(world: World, remote_snapshot: Any, files_before: str, started_at: str, ended_at: str,
               merged_error: str, errors: list[str]) -> dict[str, Any]:
    plan = world.plan
    if not plan.selected:
        return {"result": "not run", "planted_count": 0, "counted_back_count": None,
                "message": "no hole selected"}
    if merged_error:
        return {"result": "failed", "planted_count": len(world.ledger.planted_ids), "counted_back_count": None,
                "message": _short(f"headcount record: {merged_error}", 2000)}
    try:
        stored = headcountrec.build_headcount_record(
            world, world.ledger, list(world.tried_drill.values()), list(world.tried_fresh.values()),
            remote_snapshot, files_before, started_at, ended_at, fresh_promise_ids=dict(world.fresh_promise))
    except Exception as exc:  # noqa: BLE001
        return {"result": "failed", "planted_count": len(world.ledger.planted_ids), "counted_back_count": None,
                "message": _short(f"headcount record: {type(exc).__name__}: {exc}", 2000)}
    try:
        report = run_headcount(Path(plan.repo), stored)
    except HeadcountError as exc:
        code = {r.rabbit_id for r in stored.rabbits if isinstance(r, CodeRabbit)}
        return {"result": "failed", "planted_count": stored.planted_count,
                "counted_back_count": len(code) - len(set(stored.skipped_rabbit_ids) & code),
                "message": _short(str(exc), 2000)}
    except Exception as exc:  # noqa: BLE001
        return {"result": "failed", "planted_count": stored.planted_count, "counted_back_count": None,
                "message": _short(f"headcount: {type(exc).__name__}: {exc}", 2000)}
    return {"result": "passed", "planted_count": report.planted_count,
            "counted_back_count": report.counted_back_count, "message": ""}
