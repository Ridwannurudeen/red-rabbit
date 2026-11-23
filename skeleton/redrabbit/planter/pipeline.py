"""The plant pipeline: the run context, the witness stage and the combined check.

``RunContext`` is the real type that ``session.run_session`` reads (``plan``, ``ledger``,
``scratch_store``, ``limits``, ``sessions``) and writes (``removal_error``). The witness
stage runs one Witness_Agent per Selected_Promise, judges its file on the Base_Commit and
prunes the tests that are not stable. The combined stage runs every Valid_Witness together.
Later tasks add the planter stage and the finalisation.
"""

from __future__ import annotations

import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redrabbit import drill, live
from redrabbit.replay import _patch_id
from redrabbit.drill import DrillLedger
from redrabbit.headcount import HeadcountError
from redrabbit.planter import candidates as slotmod
from redrabbit.planter import witness as judge
from redrabbit.planter.agentspecs import planter_spec, witness_spec
from redrabbit.planter.claims import Claim, check_quote, parse_claims
from redrabbit.planter.diffcheck import DiffCheck, check_diff
from redrabbit.planter.history import HistoryIndex
from redrabbit.planter.plan import Limits, PlantPlan
from redrabbit.planter.proof import OtherOutcome, run_proof
from redrabbit.planter.prompts import CARD_FILE, planter_prompt, witness_prompt
from redrabbit.planter.rules import is_source_path
from redrabbit.planter.session import SessionOutcome, run_session
from redrabbit.planter.states import PromiseFacts, promise_state
from redrabbit.planter.witnessrun import WitnessRun, run_witnesses, run_witnesses_together
from redrabbit.records import Promise
from redrabbit.worktree import WorktreeError

__all__ = [
    "COMBINED_REASON", "BASE_RED_REASON", "CandidateOutcome", "Limits", "PlantPlan", "PlanterState",
    "RunContext", "WitnessState", "promise_outcome", "stage_combined", "stage_controls", "stage_planter",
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
    control_diffs: dict[str, str] = field(default_factory=dict)  # valid control id -> diff text
    control_rejected_diffs: dict[str, str] = field(default_factory=dict)  # invalid control id -> diff text
    control_rejected_files: dict[str, bytes] = field(default_factory=dict)  # "<id>/<repo path>" -> bytes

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
    cmd = ["git", "ls-tree", "-r", "--name-only", "-z", base_commit]
    if prefix:
        cmd += ["--", prefix]
    try:
        proc = subprocess.run(
            cmd, cwd=str(repo), capture_output=True, encoding="utf-8", errors="replace",
            shell=False, check=False,
        )
    except OSError:
        return []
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
        proc = subprocess.run(
            ["git", "ls-tree", "-r", "-l", "-z", base_commit], cwd=str(repo), capture_output=True,
            encoding="utf-8", errors="replace", shell=False, check=False,
        )
    except OSError:
        return 0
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
        if r.valid:
            ctx.control_diffs[r.rabbit_id] = r.diff
        else:
            if r.diff:
                ctx.control_rejected_diffs[r.rabbit_id] = r.diff
            for path, data in r.files.items():
                ctx.control_rejected_files[f"{r.rabbit_id}/{path}"] = bytes(data)
    _note_stop(ctx)
    return results
