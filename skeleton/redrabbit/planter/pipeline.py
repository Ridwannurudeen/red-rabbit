"""The plant pipeline: the run context, the witness stage and the combined check.

``RunContext`` is the real type that ``session.run_session`` reads (``plan``, ``ledger``,
``scratch_store``, ``limits``, ``sessions``) and writes (``removal_error``). The witness
stage runs one Witness_Agent per Selected_Promise, judges its file on the Base_Commit and
prunes the tests that are not stable. The combined stage runs every Valid_Witness together.
Later tasks add the planter stage and the finalisation.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from redrabbit import _guard, containment, drill, drillcmd, guardscratch, live, procguard
from redrabbit.replay import _git_version, _patch_id, _version
from redrabbit.drill import DrillLedger
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.planter import candidates as slotmod
from redrabbit.planter import output as outmod
from redrabbit.planter import plantrecord as pr
from redrabbit.planter import rules as rulemod
from redrabbit.planter import usage as usagemod
from redrabbit.planter import witness as judge
from redrabbit.planter.agentspecs import planter_spec, witness_spec
from redrabbit.planter.claims import Claim, check_quote, parse_claims
from redrabbit.planter.diffcheck import DiffCheck, check_diff
from redrabbit.planter.headcountrec import build_headcount_record, make_listed_rabbit
from redrabbit.planter.history import HistoryIndex
from redrabbit.planter.mutations import proposal_json
from redrabbit.planter.plan import Limits, PlantOutcome, PlantPlan
from redrabbit.planter.proof import OtherOutcome, run_proof
from redrabbit.planter.prompts import CARD_FILE, planter_prompt, witness_prompt
from redrabbit.planter.neutral import replay_rabbit
from redrabbit.planter.rules import is_source_path
from redrabbit.planter.session import SessionOutcome, run_session
from redrabbit.planter.states import PromiseFacts, promise_state
from redrabbit.planter.witnessrun import WitnessRun, run_witnesses, run_witnesses_together
from redrabbit.records import Promise
from redrabbit.worktree import WorktreeError

__all__ = [
    "COMBINED_REASON", "BASE_RED_REASON", "CandidateOutcome", "Limits", "PlantPlan", "PlanterState",
    "RunContext", "WitnessState", "promise_outcome", "run", "stage_combined", "stage_controls", "stage_planter",
    "stage_witness",
]

REASON_CHARS = 300
VALIDITY_RUNS = 3
COMBINED_REASON = "fails on the base commit together with the other witnesses"
BASE_RED_REASON = "the combined run of the valid witnesses was not green on the base commit"


@dataclass
class WitnessState:
    """Everything the witness stage learned about one promise."""

    promise: Promise
    position: int
    session: SessionOutcome | None = None
    session_state: str = "not run"  # not run, ran, did not run
    file_present: bool = False
    valid: bool = False
    reason: str = ""
    check_failed: bool = False  # the structural check failed (the file goes to witnesses/invalid)
    validity_did_not_run: str = ""  # ContainError or StripError reason of a validity or combined run
    stopped: str = ""  # the run had stopped before this promise's stage
    original_source: bytes | None = None  # as the agent wrote it
    source: str | None = None  # the current (maybe pruned) source
    original_card: bytes | None = None
    card: list[str] | None = None  # the valid card situations (pruned when the witness was)
    runs: list[WitnessRun] = field(default_factory=list)  # the three runs of the original file
    fresh_runs: list[WitnessRun] = field(default_factory=list)  # the three runs of the pruned file
    pruned: list[tuple[str, str]] = field(default_factory=list)  # (test id, first failure line)
    store_file: Path | None = None
    card_file: Path | None = None
    original_file: Path | None = None
    original_card_file: Path | None = None

    @property
    def module(self) -> str:
        return f"test_w{self.position}"

    @property
    def file_name(self) -> str:
        return f"test_w{self.position}.py"


@dataclass
class RunContext:
    """The state of one plant run."""

    plan: PlantPlan
    ledger: DrillLedger
    scratch_store: Path
    limits: Limits = field(default_factory=Limits)
    sessions: list[SessionOutcome] = field(default_factory=list)
    removal_error: str | None = None
    stop: str = ""  # a hard stop: a removal failure or an escaped process
    stop_reason: str = ""  # "base red" when the combined check ended red twice
    witnesses: dict[str, WitnessState] = field(default_factory=dict)  # by Promise_Id
    combined_runs: list[WitnessRun] = field(default_factory=list)
    usage_before: Any = None
    usage_after: Any = None
    planters: dict[str, "PlanterState"] = field(default_factory=dict)  # by Promise_Id
    history: Any = None  # HistoryIndex, created at the first planter stage
    controls: list = field(default_factory=list)  # ControlResult, valid and invalid
    control_diffs: dict[str, str] = field(default_factory=dict)  # retained control id -> diff text
    control_rejected_diffs: dict[str, str] = field(default_factory=dict)  # invalid control id -> diff text
    control_rejected_files: dict[str, bytes] = field(default_factory=dict)  # "<id>/<repo path>" -> bytes
    adapter: Any = None  # a neutral replay adapter (planter.neutral); none ships, so replays are "not replayed"

    @property
    def sessions_started(self) -> int:
        return sum(1 for s in self.sessions if s.launched)


def _cut(text: str, n: int = REASON_CHARS) -> str:
    return text if len(text) <= n else text[:n]


def _position(plan: PlantPlan, promise: Promise) -> int:
    for i, p in enumerate(plan.promises, start=1):
        if p.id == promise.id:
            return i
    raise ValueError(f"promise {promise.id!r} is not in the plan")


def _listing(repo: Path, base_commit: str, prefix: str | None = None) -> list[str]:
    args = ["ls-tree", "-r", "--name-only", "-z", base_commit]
    if prefix:
        args += ["--", prefix]
    try:
        proc = _guard.run_git(args, str(repo))
    except OSError:
        return []
    if isinstance(proc, _guard.GitRefused):
        raise RuntimeError(f"git ls-tree was {proc.stderr.strip()}")
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.split("\0") if p]


def _note_stop(ctx: RunContext) -> None:
    """A removal failure or an escaped process stops the run at once."""
    if ctx.removal_error and not ctx.stop:
        ctx.stop = _cut(f"a worktree could not be removed: {ctx.removal_error}")
    for outcome in ctx.sessions[-1:]:
        if outcome.escapes and not ctx.stop:
            ctx.stop = _cut(f"a process escaped a contained session: {outcome.escapes[0]}")


def _fresh_runs(ctx: RunContext, label: str, files: dict[str, str], names: list[str]) -> list[WitnessRun]:
    """One run per name, each in its own fresh live-listed worktree. Errors propagate."""
    results: list[WitnessRun] = []
    for name in names:
        entry = f"plant-{label}-{len(ctx.ledger.worktree_paths)}-{uuid.uuid4().hex[:8]}"[:128]
        with drill.live_worktree(ctx.plan.repo, ctx.plan.base_commit, entry, None, ctx.ledger) as handle:
            results.append(run_witnesses(Path(handle.path), files, [name], ctx.limits.witness)[name])
        if handle.removal_error:
            ctx.removal_error = handle.removal_error
            _note_stop(ctx)
    return results


def _three_runs(ctx: RunContext, label: str, state: WitnessState, source: str) -> list[WitnessRun]:
    files = {state.file_name: source}
    runs: list[WitnessRun] = []
    for _ in range(VALIDITY_RUNS):
        runs.extend(_fresh_runs(ctx, label, files, [state.file_name]))
    return runs


def _first_failure_line(runs: list[WitnessRun], test_id: str) -> str:
    short = test_id.split("::", 1)[-1]
    for run in runs:
        for raw in (run.stdout_excerpt or "").splitlines():
            line = raw.strip()
            if line.startswith(("FAILED", "ERROR")) and short in line:
                return _cut(line)
    return _cut(test_id)


def _failing_ids(runs: list[WitnessRun]) -> list[str]:
    ordered: list[str] = []
    for run in runs:
        for fid in run.failing_test_ids:
            if fid not in ordered:
                ordered.append(fid)
    return ordered


def _keep(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _store_card(ctx: RunContext, state: WitnessState, situations: list[str]) -> None:
    import json

    data = (json.dumps({"situations": situations}, indent=2) + "\n").encode("utf-8")
    state.card_file = _keep(Path(ctx.scratch_store) / f"card_w{state.position}.json", data)


def _prune(ctx: RunContext, state: WitnessState, runs: list[WitnessRun], source: str) -> None:
    """Apply requirement 7.8 to 7.11 to a witness that failed some of its three runs."""
    ids = _failing_ids(runs)
    result = judge.prune_witness(source, ids)
    if result.fault:
        if result.fault == "no test left after pruning" and ids:
            state.reason = _cut(f"{result.fault} ({ids[0]} failed)")
        else:
            state.reason = _cut(result.fault)
        return
    fresh = _three_runs(ctx, "fresh", state, result.source)
    state.fresh_runs = fresh
    ok, why = judge.judge_validity(fresh)
    if not ok:
        state.reason = _cut(f"a fresh run of the pruned file failed: {why}")
        return
    state.pruned = [(fid, _first_failure_line(runs, fid)) for fid in result.pruned_ids]
    state.original_file = _keep(
        Path(ctx.scratch_store) / "original" / state.file_name, (state.original_source or b"")
    )
    state.source = result.source
    state.store_file = _keep(Path(ctx.scratch_store) / state.file_name, result.source.encode("utf-8"))
    if state.card is not None:
        names = [fid.split("::")[-1] for fid in result.pruned_ids]
        kept = _surviving_tests(result.source)
        state.card = judge.prune_card(state.card, names, kept)
        _store_card(ctx, state, state.card)
    state.valid = True
    state.reason = ""


def _surviving_tests(source: str) -> list[str]:
    import ast

    names: list[str] = []
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return names
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(node.name)
        elif isinstance(node, ast.ClassDef):
            names.extend(n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return names


def stage_witness(ctx: RunContext, promise: Promise) -> WitnessState:
    """One Witness_Agent session for ``promise``, its checks, its validity runs and its pruning."""
    state = WitnessState(promise=promise, position=_position(ctx.plan, promise))
    ctx.witnesses[promise.id] = state
    if ctx.stop:
        state.stopped = ctx.stop
        return state

    spec_files = [
        p[len(ctx.plan.spec_folder.rstrip("/")) + 1:]
        for p in _listing(ctx.plan.repo, ctx.plan.base_commit, ctx.plan.spec_folder)
        if p.startswith(ctx.plan.spec_folder.rstrip("/") + "/")
    ]
    source_paths = [p for p in _listing(ctx.plan.repo, ctx.plan.base_commit) if is_source_path(p)]
    prompt = witness_prompt(promise, ctx.plan.spec_folder, spec_files, source_paths)
    outcome = run_session(ctx, "witness", promise, witness_spec(), prompt, ["witness.py", "card.json"])
    ctx.sessions.append(outcome)
    state.session = outcome
    _note_stop(ctx)
    if not outcome.ran:
        state.session_state = "did not run"
        state.reason = _cut(outcome.reason)
        return state
    state.session_state = "ran"

    data = outcome.files.get("witness.py")
    if data is None:
        state.reason = "no witness file was written"
        return state
    state.file_present = True
    state.original_source = data
    state.store_file = _keep(Path(ctx.scratch_store) / state.file_name, data)

    card_data = outcome.files.get("card.json")
    situations = judge.check_card(card_data)
    if situations is not None and card_data is not None:
        state.original_card = card_data
        state.card = situations
        _store_card(ctx, state, situations)

    fault = judge.check_witness_source(data)
    if fault is not None:
        state.check_failed = True
        state.reason = _cut(f"check failed: {fault}")
        return state
    source = data.decode("utf-8")
    state.source = source

    try:
        runs = _three_runs(ctx, "validity", state, source)
        state.runs = runs
        ok, why = judge.judge_validity(runs)
        if ok:
            state.valid = True
            return state
        if judge.prune_eligible(runs):
            _prune(ctx, state, runs, source)
        else:
            state.reason = _cut(why)
    except (OSError, WorktreeError, live.LiveListError) as exc:
        state.valid = False
        state.validity_did_not_run = _cut(f"{type(exc).__name__}: {exc}")
    return state


def _combined(ctx: RunContext, valid: list[WitnessState]) -> WitnessRun:
    files = {w.file_name: w.source or "" for w in valid}
    entry = f"plant-combined-{len(ctx.combined_runs)}-{uuid.uuid4().hex[:8]}"[:128]
    with drill.live_worktree(ctx.plan.repo, ctx.plan.base_commit, entry, None, ctx.ledger) as handle:
        run = run_witnesses_together(Path(handle.path), files, ctx.limits.witness)
    if handle.removal_error:
        ctx.removal_error = handle.removal_error
        _note_stop(ctx)
    ctx.combined_runs.append(run)
    return run


def stage_combined(ctx: RunContext) -> bool:
    """Run every Valid_Witness together on the base commit. Returns True when the check ended green."""
    valid = [w for w in ctx.witnesses.values() if w.valid]
    if not valid:
        return False
    try:
        run = _combined(ctx, valid)
        module_of = {w.module: str(w.position) for w in valid}
        green, positions = judge.judge_combined(run, module_of)
        if green:
            return True
        for w in valid:
            if str(w.position) in positions:
                w.valid = False
                w.reason = COMBINED_REASON
        remaining = [w for w in valid if w.valid]
        green = False
        if remaining:
            run = _combined(ctx, remaining)
            green, _ = judge.judge_combined(run, {w.module: str(w.position) for w in remaining})
    except (OSError, WorktreeError, live.LiveListError) as exc:
        reason = _cut(f"{type(exc).__name__}: {exc}")
        for w in valid:
            if w.valid:
                w.valid = False
                w.validity_did_not_run = reason
        return False
    if green:
        return True
    ctx.stop_reason = "base red"
    for w in remaining:
        w.valid = False
        w.reason = BASE_RED_REASON
    return False


def promise_outcome(ctx: RunContext, promise_id: str) -> tuple[str, str | None, str]:
    """The promise state after the witness stage and the planter stage."""
    w = ctx.witnesses.get(promise_id)
    selected = promise_id in ctx.plan.selected_ids
    p = ctx.planters.get(promise_id)
    if w is None:
        return promise_state(PromiseFacts(
            selected, "not run", False, False, "", "", "not run", "", 0, 0, 0, 0, ctx.stop))
    planter_session = p.session_state if p is not None else "not run"
    if p is None:
        planter_reason = ""
    elif p.session_state == "did not run":
        planter_reason = p.reason
    else:
        planter_reason = p.summary
    return promise_state(PromiseFacts(
        selected=selected,
        witness_session=w.session_state,  # type: ignore[arg-type]
        witness_file_present=w.file_present,
        witness_valid=w.valid,
        witness_reason=w.reason,
        validity_did_not_run=w.validity_did_not_run,
        planter_session=planter_session,  # type: ignore[arg-type]
        planter_reason=planter_reason,
        rabbits=len(p.rabbits) if p else 0,
        collateral=sum(1 for c in p.candidates if c.kind == "collateral") if p else 0,
        other_proofed=sum(1 for c in p.candidates if c.reached_proof and c.kind == "refused") if p else 0,
        unjudged=sum(1 for c in p.candidates if c.kind == "did_not_run") if p else 0,
        stopped=w.stopped or (p.stopped if p else ""),
    ))


# ------------------------------------------------------------------ planter stage

@dataclass
class CandidateOutcome:
    """What happened to one candidate: its claim, its checks, its fate and what the Rejected_Folder keeps."""

    rabbit_id: str
    promise_id: str
    position: int
    k: int
    slot: str
    claim: Claim | None = None
    quote: str = ""  # the exact span of the Promise text (empty until the quote check passed)
    quote_given: str = ""  # the text the agent gave
    diff: str | None = None
    diff_check: DiffCheck | None = None
    kind: str = "pending"  # pending, rabbit, refused, collateral, did_not_run
    stage: str = ""
    reason: str = ""
    checks: dict[str, str] = field(default_factory=dict)  # the four proof checks, when the proof ran
    collateral: tuple[OtherOutcome, ...] = ()  # the witnesses that the candidate tripped
    covered: tuple[str, ...] = ()
    uncovered: tuple[str, ...] = ()
    files: dict[str, bytes] = field(default_factory=dict)  # refused slot files, repository path to bytes
    patch_id: str = ""
    reached_proof: bool = False  # a worktree was made for the candidate
    own_exit_code: int | None = None  # the own witness run after the patch, when it was judged
    own_failing: tuple[str, ...] = ()
    own_runner: tuple = ()  # the run context of the own witness run (key, value pairs)
    own_failures: tuple = ()  # the failure evidence of the own witness run (FailureNote)
    mutation: Any = None  # the proposal that trusted code built the edit from
    semantics: str = ""  # context-free or unresolved (the verdict of the context check)
    semantics_reason: str = ""
    semantics_model: str = ""
    replay: Any = None  # a ReplayResult, set when the candidate became a rabbit

    def refuse(self, stage: str, reason: str) -> None:
        self.kind, self.stage, self.reason = "refused", stage, _cut(reason)


@dataclass
class PlanterState:
    """Everything the planter stage learned about one promise."""

    promise: Promise
    position: int
    session: SessionOutcome | None = None
    session_state: str = "not run"  # not run, ran, did not run
    reason: str = ""  # why the session did not run
    claims_fault: str | None = None  # a fault of claims.json as a whole
    candidates: list[CandidateOutcome] = field(default_factory=list)
    stopped: str = ""
    seeded: bool = True
    prompt: str = ""

    @property
    def rabbits(self) -> list[CandidateOutcome]:
        """The proven candidates in slot order: the manifest list."""
        return [c for c in self.candidates if c.kind == "rabbit"]

    @property
    def rejected(self) -> list[CandidateOutcome]:
        """The refused and collateral candidates: the rejected list."""
        return [c for c in self.candidates if c.kind in ("refused", "collateral")]

    @property
    def rejected_diffs(self) -> dict[str, str]:
        return {c.rabbit_id: c.diff for c in self.rejected if c.diff}

    @property
    def rejected_files(self) -> dict[str, bytes]:
        """``<Rabbit_Id>/<repo path>`` to bytes, for ``rejected/``."""
        return {f"{c.rabbit_id}/{path}": data for c in self.candidates for path, data in c.files.items()}

    @property
    def summary(self) -> str:
        """The reason of ``no rabbit bred``: what became of the candidates."""
        if not self.candidates:
            return _cut(self.claims_fault or "the session left no candidate")
        parts = [f"{c.rabbit_id}: {c.stage}: {c.reason}" for c in self.candidates if c.kind != "rabbit"]
        return _cut("; ".join(parts))


@dataclass(frozen=True)
class _ProofCandidate:
    rabbit_id: str
    promise_id: str
    diff: str


_CLAIM_STAGE = {"claim": "claims", "diff": "diff check"}


def _source_bytes(repo: Path, base_commit: str) -> int:
    """Total size of the Source_Rule blobs of the commit (links left out)."""
    try:
        proc = _guard.run_git(["ls-tree", "-r", "-l", "-z", base_commit], str(repo))
    except OSError:
        return 0
    if isinstance(proc, _guard.GitRefused):
        raise RuntimeError(f"git ls-tree was {proc.stderr.strip()}")
    if proc.returncode != 0:
        return 0
    total = 0
    for entry in proc.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) != 4 or parts[0] == "120000" or parts[1] != "blob" or not is_source_path(path):
            continue
        try:
            total += int(parts[3])
        except ValueError:
            continue
    return total


def _history(ctx: RunContext) -> HistoryIndex:
    if ctx.history is None:
        ctx.history = HistoryIndex(ctx.plan.repo)
    return ctx.history


def _apply_verdict(o: CandidateOutcome, verdict: Any) -> None:
    o.checks = dict(verdict.checks)
    own = getattr(verdict, "own", None)
    if own is not None:
        o.own_exit_code, o.own_failing = own.exit_code, tuple(own.failing_test_ids)
        o.own_runner, o.own_failures = tuple(getattr(own, "runner", ())), tuple(getattr(own, "failures", ()))
    if verdict.kind == "rabbit":
        o.kind = "rabbit"
    elif verdict.kind == "collateral":
        o.kind, o.stage, o.reason = "collateral", "isolation", _cut(verdict.reason)
        o.collateral = tuple(verdict.collateral)
    elif verdict.kind == "did_not_run":
        o.kind, o.stage, o.reason = "did_not_run", "did not run", _cut(verdict.reason)
    else:
        o.refuse(verdict.stage, verdict.reason)


def _check_candidates(ctx: RunContext, state: PlanterState, outs: list[CandidateOutcome]) -> None:
    """Quote check, diff check and the one-batch history check of a promise."""
    promise = state.promise
    for o in outs:
        if o.kind != "pending":
            continue
        quote = check_quote(o.quote_given, promise.text)
        if not quote.ok:
            o.refuse("quote", quote.reason)
            continue
        o.quote = quote.span
        o.diff_check = check_diff(o.diff or "")
        if not o.diff_check.ok:
            o.refuse("diff check", o.diff_check.reason)
    live_diffs = {o.rabbit_id: o.diff for o in outs if o.kind == "pending" and o.diff}
    if not live_diffs:
        return
    try:
        hits = _history(ctx).find(live_diffs)
    except (HeadcountError, OSError) as exc:
        for o in outs:
            if o.rabbit_id in live_diffs:
                o.kind, o.stage, o.reason = "did_not_run", "did not run", _cut(f"history check failed: {exc}")
        return
    for o in outs:
        holders = hits.get(o.rabbit_id)
        if holders:
            o.refuse("history", f"diff already present in repository history ({holders[0][0]})")


def stage_planter(ctx: RunContext, promise: Promise) -> PlanterState:
    """One Planter_Agent session for ``promise``, then the checks and the proof of each candidate."""
    plan = ctx.plan
    state = PlanterState(promise=promise, position=_position(plan, promise))
    ctx.planters[promise.id] = state
    w = ctx.witnesses.get(promise.id)
    if w is None or not w.valid:
        return state
    if ctx.stop:
        state.stopped = ctx.stop
        return state

    prefix = plan.spec_folder.rstrip("/") + "/"
    spec_files = [p[len(prefix):] for p in _listing(plan.repo, plan.base_commit, plan.spec_folder) if p.startswith(prefix)]
    source_paths = [p for p in _listing(plan.repo, plan.base_commit) if is_source_path(p)]
    state.seeded = _source_bytes(plan.repo, plan.base_commit) <= slotmod.SEED_LIMIT_BYTES
    card: bytes | None = None
    if w.card is not None and w.card_file is not None and Path(w.card_file).is_file():
        card = Path(w.card_file).read_bytes()
    state.prompt = planter_prompt(
        promise, plan.spec_folder, spec_files, source_paths, CARD_FILE if card is not None else None,
        plan.per_promise, state.seeded,
    )
    outcome = run_session(
        ctx, "planter", promise, planter_spec(), state.prompt, ["claims.json"], card=card,
        slot_count=plan.per_promise,
    )
    ctx.sessions.append(outcome)
    state.session = outcome
    _note_stop(ctx)
    if not outcome.ran or outcome.copies is None:
        state.session_state = "did not run"
        state.reason = _cut(outcome.reason or "no source copies were kept")
        return state
    state.session_state = "ran"

    claims, faults, whole = parse_claims(outcome.files.get("claims.json"))
    state.claims_fault = whole
    if whole is not None:
        faults = {name: whole for name in outcome.slots}
    built = slotmod.build_candidates(
        state.position, promise.id, outcome.copies, outcome.slots, claims, faults, plan.per_promise
    )
    outs: list[CandidateOutcome] = []
    for c in built:
        o = CandidateOutcome(c.rabbit_id, promise.id, state.position, c.k, c.slot, claim=c.claim)
        if c.claim is not None:
            o.quote_given = c.claim.quote
        o.diff = c.diff_text
        o.mutation, o.semantics = c.mutation, c.semantics
        o.semantics_reason, o.semantics_model = c.semantics_reason, c.model
        if c.stage:
            o.refuse(_CLAIM_STAGE.get(c.stage, c.stage), c.fault or "")
            o.files = {p: bytes(d) for p, d in c.refused_files.items()}
        outs.append(o)
    state.candidates = outs

    _check_candidates(ctx, state, outs)

    witnesses = {
        pid: (ws.file_name, ws.source) for pid, ws in ctx.witnesses.items() if ws.valid and ws.source is not None
    }
    others = [pid for pid in plan.selected_ids if pid != promise.id]
    covered = tuple(pid for pid in others if pid in witnesses)
    uncovered = tuple(pid for pid in others if pid not in witnesses)
    earlier: dict[str, str] = {}
    for o in outs:
        if o.kind != "pending":
            continue
        if ctx.stop:
            o.kind, o.stage, o.reason = "did_not_run", "did not run", _cut(ctx.stop)
            continue
        try:
            o.patch_id = _patch_id(plan.repo, o.diff or "", o.rabbit_id)
        except ValueError as exc:
            o.refuse("diff check", str(exc))
            continue
        if o.patch_id in earlier:
            o.refuse("duplicate", f"same patch id as {earlier[o.patch_id]}")
            continue
        o.reached_proof, o.covered, o.uncovered = True, covered, uncovered
        verdict = run_proof(ctx, _ProofCandidate(o.rabbit_id, promise.id, o.diff or ""), witnesses)
        _apply_verdict(o, verdict)
        if o.kind == "rabbit":
            earlier[o.patch_id] = o.rabbit_id
            o.replay = replay_rabbit(
                ctx, o.rabbit_id, promise.id, o.diff or "", ctx.witnesses[promise.id].file_name
            )
        _note_stop(ctx)
    return state


# ------------------------------------------------------------------ controls stage

def stage_controls(ctx: RunContext) -> list:
    """Run a loud and a clean Control for the first Selected_Promise (by position) with a valid witness."""
    from redrabbit.planter.controls import run_controls

    plan = ctx.plan
    if not plan.controls:
        return []
    first = next(
        (p for p in plan.promises if p.id in plan.selected_ids and ctx.witnesses.get(p.id) is not None
         and ctx.witnesses[p.id].valid and ctx.witnesses[p.id].source is not None),
        None,
    )
    if first is None or ctx.stop:
        return []
    prefix = plan.spec_folder.rstrip("/") + "/"
    spec_files = [p[len(prefix):] for p in _listing(plan.repo, plan.base_commit, plan.spec_folder) if p.startswith(prefix)]
    source_paths = [p for p in _listing(plan.repo, plan.base_commit) if is_source_path(p)]
    seeded = _source_bytes(plan.repo, plan.base_commit) <= slotmod.SEED_LIMIT_BYTES
    witnesses = {
        pid: (ws.file_name, ws.source) for pid, ws in ctx.witnesses.items() if ws.valid and ws.source is not None
    }
    results = run_controls(
        ctx, first, witnesses, spec_files=spec_files, source_paths=source_paths, seeded=seeded,
        after_session=_note_stop,
    )
    for r in results:
        ctx.controls.append(r)
        if r.path is not None:
            ctx.control_diffs[r.rabbit_id] = r.diff
        else:
            if r.diff:
                ctx.control_rejected_diffs[r.rabbit_id] = r.diff
            for path, data in r.files.items():
                ctx.control_rejected_files[f"{r.rabbit_id}/{path}"] = bytes(data)
    _note_stop(ctx)
    return results


# ------------------------------------------------------------------ the record

EXCERPT_CHARS = 2000
MESSAGE_CHARS = 1000
LIST_LIMIT = 200
WITNESS_PREFIX = "witnesses/"
_NO_RUN = pr.RunSummary(None, 0, 0, (), "did not run", 0.0)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _summary(run: WitnessRun | None) -> pr.RunSummary:
    if run is None:
        return _NO_RUN
    outcome = "timeout" if run.timed_out else ("green" if run.exit_code == 0 else "red")
    return pr.RunSummary(
        run.exit_code, run.selected, run.executed, tuple(run.failing_test_ids), outcome,
        float(run.duration_seconds),
    )


def _three(runs: list[WitnessRun]) -> tuple[pr.RunSummary, ...]:
    shown = [_summary(r) for r in runs[:VALIDITY_RUNS]]
    return tuple(shown + [_NO_RUN] * (VALIDITY_RUNS - len(shown)))


def _read(path: Path | None) -> bytes | None:
    if path is None:
        return None
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def _witness_files(ctx: RunContext, w: WitnessState) -> tuple[pr.WitnessEntry | None, dict[str, bytes]]:
    """The record entry of a witness and the files that go under ``witnesses/``."""
    if not w.file_present:
        return None, {}
    data = _read(w.store_file)
    if data is None:
        data = w.original_source or b""
    folder = "" if w.valid else "invalid/"
    key = folder + w.file_name
    files = {key: data}
    original_key = key
    if w.pruned and w.original_source is not None:
        original_key = "original/" + w.file_name
        files[original_key] = w.original_source
    card = None
    if w.card is not None:
        card_data = _read(w.card_file)
        if card_data is not None:
            card_key = folder + f"card_w{w.position}.json"
            files[card_key] = card_data
            card = pr.CardRef(WITNESS_PREFIX + card_key, tuple(w.card))
    combined = None
    if ctx.combined_runs and (w.valid or w.reason in (COMBINED_REASON, BASE_RED_REASON)):
        combined = _summary(ctx.combined_runs[0 if w.reason == COMBINED_REASON else -1])
    entry = pr.WitnessEntry(
        file=WITNESS_PREFIX + key,
        original_file=WITNESS_PREFIX + original_key,
        sha256=hashlib.sha256(data).hexdigest(),
        valid=w.valid,
        invalid_reason="" if w.valid else (w.reason or w.validity_did_not_run),
        runs=_three(w.runs),
        pruned=tuple(pr.PrunedTest(t, line) for t, line in w.pruned),
        pruned_runs=_three(w.fresh_runs) if w.fresh_runs else None,
        card=card,
        combined=combined,
    )
    return entry, files


def _description(c: CandidateOutcome) -> str:
    claim = c.claim
    return outmod.description_of(claim.bug_shape if claim else "", claim.situation if claim else "")


def _runner_json(runner: tuple) -> dict | None:
    """The run context pairs as the JSON object of the record (None when the run kept none)."""
    if not runner:
        return None
    return {k: list(v) if isinstance(v, tuple) else v for k, v in runner}


def _rabbit_entry(ctx: RunContext, c: CandidateOutcome) -> pr.RabbitEntry:
    w = ctx.witnesses[c.promise_id]
    claim = c.claim
    assert claim is not None
    others = tuple(
        pr.OtherWitness(pid, WITNESS_PREFIX + ctx.witnesses[pid].file_name, 0, "green") for pid in c.covered
    )
    iso = pr.IsolationResult("partial" if c.uncovered else "pass", c.covered, c.uncovered, others)
    return pr.RabbitEntry(
        rabbit_id=c.rabbit_id, promise_id=c.promise_id, diff=c.diff or "", slot=c.slot,
        bug_shape=claim.bug_shape, shape_reason=claim.shape_reason or "", situation=claim.situation,
        quote=c.quote, quote_given=c.quote_given, witness_file=WITNESS_PREFIX + w.file_name,
        witness_before=pr.WitnessBefore("passed", _three(w.fresh_runs if w.pruned else w.runs)),
        witness_after=pr.WitnessAfter(
            "failed", c.own_exit_code, c.own_failing, _runner_json(c.own_runner),
            tuple(pr.FailureEvidence(f.test_id, f.kind, f.phase, f.message) for f in c.own_failures),
        ),
        proof=pr.ProofResult("pass", "pass", iso, "pass", c.replay if c.replay is not None else pr.DEFAULT_REPLAY),
        semantics="context-free" if c.semantics == "context-free" else "unverified",
        semantics_reason=c.semantics_reason if c.semantics != "context-free" else "",
        semantics_model=c.semantics_model,
        mutation=None if c.mutation is None else proposal_json(c.mutation),
    )


def _rejected_entry(ctx: RunContext, c: CandidateOutcome) -> pr.RejectedEntry:
    if c.diff and c.kind in ("refused", "collateral"):
        path: str | None = f"rejected/{c.rabbit_id}.diff"
    elif c.files:
        path = f"rejected/{c.rabbit_id}/"
    else:
        path = None
    coll = tuple(
        pr.CollateralWitness(o.promise_id, WITNESS_PREFIX + o.witness_file, tuple(o.failing_test_ids))
        for o in c.collateral
    )
    return pr.RejectedEntry(c.rabbit_id, c.promise_id, c.stage or "did not run", c.reason, coll, path)


def _strip_entry(reports: list[Any]) -> pr.StripEntry | None:
    reports = [r for r in reports if r is not None]
    if not reports:
        return None
    files = list(dict.fromkeys(f for r in reports for f in r.deleted_files))
    dirs = list(dict.fromkeys(d for r in reports for d in r.deleted_dirs))
    hooks = list(dict.fromkeys(h for r in reports for h in r.deleted_hooks))
    return pr.StripEntry(len(files), tuple(files[:LIST_LIMIT]), tuple(dirs), tuple(hooks[:LIST_LIMIT]))


def _reading(r: Any) -> pr.CreditReading | None:
    if r is None:
        return None
    return pr.CreditReading(
        r.text, {name: pr.Figure(float(u), float(t)) for name, (u, t) in r.figures.items()}, r.reason
    )


def _session_entry(s: Any) -> pr.SessionEntry:
    return pr.SessionEntry(
        role=s.role, promise_id=s.promise_id, agent=s.agent, launch_args=tuple(s.launch_args),
        result="ran" if s.ran else "did not run", launched=bool(s.launched), reason=s.reason,
        duration_seconds=float(s.duration_seconds), output_excerpt=(s.output_excerpt or "")[:EXCERPT_CHARS],
        escapes=tuple(s.escapes),
    )


def _cost(ctx: RunContext) -> pr.CostBlock:
    started = [s for s in ctx.sessions if s.launched]
    counts = {role: sum(1 for s in started if s.role == role) for role in pr.SESSION_ROLES}
    by_name, used = usagemod.credits_used(ctx.usage_before, ctx.usage_after)
    return pr.CostBlock(
        pr.SessionCounts(counts["witness"], counts["planter"], counts["control"], len(started)),
        _reading(ctx.usage_before), _reading(ctx.usage_after),
        {k: float(v) for k, v in by_name.items()}, used,
        (*ctx.plan.kiro_cli, *usagemod.USAGE_ARGS),
    )


def _listed(ctx: RunContext) -> list:
    """One CodeRabbit for every candidate or control whose patch was tried in a worktree."""
    repo = ctx.plan.repo
    listed: list = []
    for p in ctx.planters.values():
        for c in p.candidates:
            if c.reached_proof and c.diff:
                try:
                    listed.append(make_listed_rabbit(
                        repo, c.rabbit_id, c.promise_id, c.diff, _description(c),
                        c.claim.situation if c.claim else ""))
                except ValueError:
                    continue
    for r in ctx.controls:
        if r.reached_worktree and r.diff:
            try:
                listed.append(make_listed_rabbit(
                    repo, r.rabbit_id, r.promise_id, r.diff, _cut(f"control {r.mode}: {r.reason}"),
                    r.situation or r.reason))
            except ValueError:
                continue
    return listed


def _headcount(ctx: RunContext, remotes: dict, files_sha: str, started: str) -> tuple[pr.HeadcountFigures, str]:
    """Build the Headcount_Record and count back. Returns the figures and the error text ('' when passed)."""
    plan = ctx.plan
    listed = _listed(ctx)
    try:
        record = build_headcount_record(
            repo=plan.repo, base_commit=plan.base_commit, spec_file=plan.spec_folder,
            spec_hash=plan.requirements_sha256, listed=listed, ledger=ctx.ledger,
            criteria=list(plan.promises), remote_snapshot=remotes, repo_files_sha256=files_sha,
            started_at=started, ended_at=_now(),
        )
        report = run_headcount(plan.repo, record)
    except (HeadcountError, ValueError) as exc:
        planted = ctx.ledger.planted_count
        counted = len([r for r in listed if r.rabbit_id in ctx.ledger.planted_ids])
        message = str(exc)[:MESSAGE_CHARS]
        return pr.HeadcountFigures("failed", planted, counted, message), message
    return pr.HeadcountFigures("passed", report.planted_count, report.counted_back_count, ""), ""


@dataclass
class _Assembly:
    record: Any
    outcome: PlantOutcome


def _assemble(
    ctx: RunContext, status: str, headcount: pr.HeadcountFigures, started: str, ended: str,
) -> _Assembly:
    """The Planter_Record and the files that go with it."""
    plan = ctx.plan
    outcome = PlantOutcome(status=status, started_at=started, ended_at=ended)
    entries: list[pr.PromiseEntry] = []
    partial = False
    for position, promise in enumerate(plan.promises, start=1):
        state, code, reason = promise_outcome(ctx, promise.id)
        w = ctx.witnesses.get(promise.id)
        p = ctx.planters.get(promise.id)
        wentry = None
        if w is not None:
            wentry, files = _witness_files(ctx, w)
            outcome.witnesses.update(files)
        rabbits = tuple(_rabbit_entry(ctx, c) for c in p.rabbits) if p is not None else ()
        if state != pr.STATE_VALID:
            rabbits = ()
        for r in rabbits:
            partial = partial or r.proof.isolation.result == "partial"
        rejected = tuple(
            _rejected_entry(ctx, c) for c in (p.candidates if p is not None else [])
            if c.kind in ("refused", "collateral", "did_not_run")
        )
        if p is not None:
            outcome.rejected_diffs.update(p.rejected_diffs)
            outcome.rejected_files.update(p.rejected_files)
        for r in rabbits:
            outcome.rabbits.append(r)
            outcome.rabbit_diffs[r.rabbit_id] = r.diff
        entries.append(pr.PromiseEntry(
            promise.id, position, promise.text, state, code, reason if state != pr.STATE_VALID else "",
            wentry, rabbits, rejected,
        ))
    outcome.controls = list(ctx.controls)
    outcome.control_diffs = dict(ctx.control_diffs)
    outcome.rejected_diffs.update(ctx.control_rejected_diffs)
    outcome.rejected_files.update(ctx.control_rejected_files)

    by_role = {
        "witness": [s.strip for s in ctx.sessions if s.role == "witness"],
        "planter": [s.strip for s in ctx.sessions if s.role in ("planter", "control")],
    }
    info = pr.RunInfo(
        status=status, spec_folder=plan.spec_folder, base_commit=plan.base_commit,
        requirements_sha256=plan.requirements_sha256, per_promise=plan.per_promise,
        promises=plan.promise_option, controls=plan.controls, kiro_cli=tuple(plan.kiro_cli),
        started_at=started, ended_at=ended, python=sys.version.split()[0],
        pytest=_version("pytest"), hypothesis=_version("hypothesis"), git=_git_version(plan.repo),
        test_path_rule=rulemod.rule_text()["test_path_rule"], source_rule=rulemod.rule_text()["source_rule"],
        isolation="partial" if partial else "full", isolation_notes=pr.ISOLATION_NOTES,
        notes=(pr.BUG_SHAPE_NOTE,),
    )
    record = pr.PlanterRecord(
        run=info,
        strip=pr.StripInfo(_strip_entry(by_role["witness"]), _strip_entry(by_role["planter"]), None, None),
        promises=tuple(entries),
        controls=tuple(c.to_entry() for c in ctx.controls) if plan.controls else None,
        sessions=tuple(_session_entry(s) for s in ctx.sessions),
        cost=_cost(ctx),
        headcount=headcount,
    )
    outcome.record = record
    return _Assembly(record, outcome)


# ------------------------------------------------------------------ the run

def _check_escapes(ctx: RunContext, baseline: int) -> None:
    """A process that escaped a contained run stops the run, whoever started it."""
    pending = procguard.escapes_pending()
    if len(pending) > baseline and not ctx.stop:
        ctx.stop = _cut(f"a process escaped a contained session: {pending[baseline]}")


def _stages(ctx: RunContext, baseline: int) -> None:
    plan = ctx.plan
    selected = [p for p in plan.promises if p.id in plan.selected_ids]
    for p in selected:
        stage_witness(ctx, p)
        _check_escapes(ctx, baseline)
    if not ctx.stop and any(w.valid for w in ctx.witnesses.values()):
        stage_combined(ctx)
        _check_escapes(ctx, baseline)
    if ctx.stop_reason == "base red":
        return
    for p in selected:
        stage_planter(ctx, p)
        _check_escapes(ctx, baseline)
    if plan.controls:
        stage_controls(ctx)
        _check_escapes(ctx, baseline)


def _final_status(ctx: RunContext, removal_failed: bool, headcount_failed: bool) -> str:
    if removal_failed:
        return "removal failed"
    if headcount_failed:
        return "headcount failed"
    if ctx.stop_reason == "base red":
        return "base red"
    return "completed"


def run(plan: PlantPlan, limits: Limits | None = None) -> PlantOutcome:
    """Run the whole plant pipeline and write the Out_Folder. Returns the outcome (``exit_code`` set)."""
    limits = limits if limits is not None else Limits()
    started = _now()
    store = Path(tempfile.mkdtemp(prefix="redrabbit-plant-"))
    ctx = RunContext(plan, DrillLedger(), store, limits)
    baseline = len(procguard.escapes_pending())
    remotes: dict = {}
    files_sha = ""
    contained = False
    containment_error: containment.ContainmentError | None = None
    failure: BaseException | None = None
    outcome = PlantOutcome(started_at=started)
    try:
        try:
            containment.verify(plan.repo)
            remotes = containment.snapshot_remotes(plan.repo)
            files_sha = guardscratch.snapshot_sha256(guardscratch.repo_files_snapshot(plan.repo, []))
            contained = True
        except containment.ContainmentError as exc:
            containment_error = exc
        if contained:
            try:
                ctx.usage_before = usagemod.read_usage(plan.repo, plan.kiro_cli, limits.usage)
                _stages(ctx, baseline)
                if ctx.sessions_started:
                    ctx.usage_after = usagemod.read_usage(plan.repo, plan.kiro_cli, limits.usage)
            except BaseException as exc:  # noqa: BLE001 - cleaned up below, re-raised when not an Exception
                failure = exc
    finally:
        try:
            outcome = _finish(ctx, started, remotes, files_sha, contained, containment_error, failure)
        finally:
            shutil.rmtree(store, ignore_errors=True)
    if failure is not None and not isinstance(failure, Exception):
        raise failure
    return outcome


def _finish(
    ctx: RunContext, started: str, remotes: dict, files_sha: str, contained: bool,
    containment_error: containment.ContainmentError | None, failure: BaseException | None,
) -> PlantOutcome:
    """Clean up, count back, assemble the record and write. Never raises for an ordinary fault."""
    plan = ctx.plan
    cleanup = drillcmd.cleanup_captured(ctx.ledger, plan.repo)
    errors: list[str] = []
    if containment_error is not None:
        ctx.stop = ctx.stop or _cut(f"containment check failed: {containment_error}")
        errors.append(str(containment_error))
        status = "containment"
        headcount = pr.HeadcountFigures("not run", 0, 0, "")
    else:
        if failure is not None:
            ctx.stop = ctx.stop or _cut(f"the run crashed: {type(failure).__name__}: {failure}")
            errors.append(f"{type(failure).__name__}: {failure}")
        for e in cleanup:
            errors.append(f"could not remove {e.path}: {e.message}")
        if ctx.removal_error and not cleanup:
            errors.append(f"a worktree could not be removed: {ctx.removal_error}")
        headcount, hc_error = _headcount(ctx, remotes, files_sha, started) if contained else (
            pr.HeadcountFigures("not run", 0, 0, ""), "")
        if hc_error:
            errors.append(hc_error)
        removal_failed = bool(cleanup or ctx.removal_error)
        status = "crashed" if failure is not None else _final_status(ctx, removal_failed, headcount.result == "failed")
        if status == "base red":
            errors.append(BASE_RED_REASON + "; no planter session was started")
    ended = _now()
    outcome = PlantOutcome(status=status, exit_code=0 if status == "completed" else 1, started_at=started)
    try:
        built = _assemble(ctx, status, headcount, started, ended)
    except Exception as exc:  # noqa: BLE001 - reported, the run is over
        drillcmd._err(f"the planter record could not be built: {type(exc).__name__}: {exc}")
        for message in errors:
            drillcmd._err(message)
        outcome.exit_code = 1
        outcome.status = "crashed"
        return outcome
    built.outcome.exit_code = outcome.exit_code
    outcome = built.outcome
    outcome.cleanup_errors = [f"{e.path}: {e.message}" for e in cleanup]
    outcome.headcount = headcount
    try:
        if status == "completed":
            outmod.write_out_folder(plan.out, outcome)
        else:
            path = outmod.write_record_only(plan.out, outcome.record)
            for message in errors:
                drillcmd._err(message)
            print(f"planter record: {path}")
    except (OSError, ValueError) as exc:
        drillcmd._err(f"could not write the out folder '{plan.out}': {exc}")
        outcome.exit_code = 1
        return outcome
    if status == "completed":
        _print_result(plan, outcome)
    return outcome


def _print_result(plan: PlantPlan, outcome: PlantOutcome) -> None:
    from redrabbit.planter import cli as plantcli

    record = outcome.record
    drillcmd._print_console(plantcli.promise_table(record))
    rabbits = len(outcome.rabbits)
    sessions = record.cost.sessions_started.total
    drillcmd._print_console(
        f"plant: wrote {plan.out}: {rabbits} rabbits, {sessions} Kiro sessions started\n"
    )
    if rabbits == 0:
        drillcmd._print_console(
            "no rabbit was planted: the drill cannot run on this folder (rabbits.json is empty).\n"
        )
