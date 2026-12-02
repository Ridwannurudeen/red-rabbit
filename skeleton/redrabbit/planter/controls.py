"""Controls: a loud edit and a candidate clean rewrite, with their observed outcomes.

``judge_loud`` and ``judge_clean`` are pure. ``run_controls`` runs one Control session in
each mode for one promise, applies the slot checks, the git-computed diff, ``check_diff``
and the history check before any worktree exists, and proves the diff.

A clean control is called verified only on evidence that is independent of the gates it calibrates:
a trusted transformation with checked preconditions (``mutations.CLEAN_RULES``), a human sign-off, or
an out-of-process neutral evaluation, each under a stated model. Green witnesses and two ``ESCAPED``
pytest arms are not such evidence: they are observations of the calibration itself. Without
independent evidence the control is published as unverified. When an arm catches a verified clean
control, the control stays in the record as a calibration finding.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from redrabbit import drill, live
from redrabbit.headcount import HeadcountError
from redrabbit.planter import candidates as slotmod
from redrabbit.planter.agentspecs import planter_spec
from redrabbit.planter.claims import parse_claims
from redrabbit.planter.diffcheck import DiffCheck, check_diff
from redrabbit.planter.history import HistoryIndex
from redrabbit.planter.plantrecord import ControlEntry
from redrabbit.planter.mutations import proposal_json
from redrabbit.planter.proof import ProofInputs, judge_proof
from redrabbit.planter.prompts import control_prompt
from redrabbit.planter.strip import StripError
from redrabbit.planter.witnessrun import WitnessRun, run_witnesses
from redrabbit.procguard import ContainError
from redrabbit.records import Promise
from redrabbit.worktree import PatchApplyError, WorktreeError

__all__ = [
    "ACCEPTED_EVIDENCE", "ARMS", "CONTROL_IDS", "ControlResult", "clean_status", "finding_of", "judge_clean",
    "judge_loud", "run_controls",
]

REASON_CHARS = 300
ARMS = ("examples", "full")
CONTROL_IDS = {"loud": "ctl-loud-1", "clean": "ctl-clean-1"}
EXPECTED = {"loud": "CAUGHT", "clean": "ESCAPED"}
SLOT = "candidate-1"
# The only evidence that makes a clean control verified. None of them is a result of the arms.
ACCEPTED_EVIDENCE = ("trusted_transformation", "human_signoff", "neutral_evaluation")
FINDING_VERIFIED = "calibration finding"
FINDING_UNVERIFIED = "caught a control not proven clean"


@dataclass(frozen=True)
class ControlResult:
    mode: Literal["loud", "clean"]
    rabbit_id: str
    promise_id: str
    valid: bool
    reason: str  # the situation of a valid control, the refusal of an invalid one
    diff_check: DiffCheck | None
    proof: dict[str, str]
    arms: dict[str, str] | None  # clean only: {"examples": verdict, "full": verdict}
    situation: str = ""
    diff: str = ""  # the computed diff text, empty when none was computed
    files: Mapping[str, bytes] = field(default_factory=dict)  # refused slot files
    reached_worktree: bool = False  # a worktree was made and a patch tried
    stage: str = ""
    path: str | None = None  # controls/<id>.diff for a retained control
    semantic_status: Literal["unverified", "verified"] = "unverified"
    evidence: str = "none"  # one of ACCEPTED_EVIDENCE when verified
    evidence_model: str = ""  # the stated model that the evidence holds under
    finding: str = ""  # FINDING_VERIFIED or FINDING_UNVERIFIED when an arm caught the control
    mutation: Any = None  # the proposal that trusted code built the edit from (JSON object)

    @property
    def expected_verdict(self) -> str:
        return EXPECTED[self.mode]

    def to_entry(self) -> ControlEntry:
        """The Planter_Record entry of this control."""
        if self.diff_check is None:
            shown = self.stage or "not run"
        else:
            shown = "ok" if self.diff_check.ok else self.diff_check.reason
        return ControlEntry(
            kind="control", mode=self.mode, rabbit_id=self.rabbit_id, promise_id=self.promise_id,
            expected_verdict=self.expected_verdict, valid=self.valid, reason=self.reason,
            diff_check=shown, proof=dict(self.proof), arms=None if self.arms is None else dict(self.arms),
            path=self.path, semantic_status=self.semantic_status, situation=self.situation,
            evidence=self.evidence, evidence_model=self.evidence_model, finding=self.finding,
            mutation=self.mutation,
        )


def _cut(text: str) -> str:
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS]


def judge_loud(diff: DiffCheck | None, p: ProofInputs) -> tuple[bool, str]:
    """A loud control is valid when the diff passes, the patch applies and the own witness fails."""
    if diff is None:
        return False, "no diff was computed"
    if not diff.ok:
        return False, diff.reason
    verdict = judge_proof(ProofInputs(p.applies, p.apply_error, p.own, (), (), (), True, p.did_not_run))
    if verdict.kind == "rabbit":
        return True, ""
    return False, verdict.reason


def clean_status(evidence: str) -> Literal["unverified", "verified"]:
    """``verified`` only for evidence that does not come from the arms being calibrated."""
    return "verified" if evidence in ACCEPTED_EVIDENCE else "unverified"


def finding_of(arms: Mapping[str, str] | None, evidence: str) -> str:
    """The finding of a clean control that an arm caught, or an empty text."""
    if not arms or "CAUGHT" not in arms.values():
        return ""
    return FINDING_VERIFIED if clean_status(evidence) == "verified" else FINDING_UNVERIFIED


def judge_clean(
    diff: DiffCheck | None,
    changed_lines: int,
    witnesses_green: bool,
    arms: Mapping[str, str],
    arm_reasons: Mapping[str, str] | None = None,
    evidence: str = "none",
) -> tuple[bool, str]:
    """Whether the clean-control observations completed. This never proves the change clean.

    Cleanliness comes only from ``evidence`` (see ``clean_status``). The arms and the witnesses are
    observations: a ``CAUGHT`` arm is a finding, a calibration finding for a verified control and
    a catch of a control not proven clean otherwise.
    """
    if diff is None:
        return False, "no diff was computed"
    if not diff.ok:
        return False, diff.reason
    if changed_lines < 1:
        return False, "no change"
    if not witnesses_green:
        return False, "a valid witness is not green with the patch applied"
    reasons = arm_reasons or {}
    findings: list[str] = []
    incomplete: list[str] = []
    for arm in ARMS:
        verdict = arms.get(arm)
        if verdict is None:
            incomplete.append(f"the {arm} arm did not run")
        elif verdict == "DID_NOT_RUN":
            incomplete.append(f"the {arm} arm did not run: {reasons.get(arm) or 'no reason given'}")
        elif verdict == "CAUGHT":
            findings.append(
                f"{FINDING_VERIFIED}: the {arm} arm caught a verified clean control"
                if clean_status(evidence) == "verified"
                else f"the {arm} arm caught a control not proven clean"
            )
        elif verdict != "ESCAPED":
            incomplete.append(f"the {arm} arm answered {verdict}")
    return not incomplete, _cut("; ".join(findings + incomplete))


def _make(mode: str, promise_id: str, valid: bool, reason: str, **given: Any) -> ControlResult:
    return ControlResult(
        mode=mode, rabbit_id=CONTROL_IDS[mode], promise_id=promise_id, valid=valid, reason=_cut(reason),
        diff_check=given.pop("diff_check", None), proof=given.pop("proof", {}), arms=given.pop("arms", None),
        **given,
    )


def _position(ctx: Any, promise: Promise) -> int:
    for i, p in enumerate(ctx.plan.promises, start=1):
        if p.id == promise.id:
            return i
    raise ValueError(f"promise {promise.id!r} is not in the plan")


def _patched_runs(
    ctx: Any, rid: str, diff: str, files: Mapping[str, str], names: list[str]
) -> tuple[dict[str, WitnessRun], str, str]:
    """Run ``names`` in a worktree with ``diff`` applied. Returns (runs, apply error, did-not-run reason)."""
    plan, ledger = ctx.plan, ctx.ledger
    entry = f"plant-control-{len(ledger.worktree_paths)}-{uuid.uuid4().hex[:8]}"[:128]
    try:
        with drill.live_worktree(plan.repo, plan.base_commit, entry, diff, ledger) as handle:
            ledger.planted_ids.add(rid)
            runs = run_witnesses(Path(handle.path), dict(files), names, ctx.limits.witness)
        if handle.removal_error:
            ctx.removal_error = handle.removal_error
        return runs, "", ""
    except PatchApplyError as exc:
        ledger.plant_errors[rid] = str(exc)
        return {}, str(exc), ""
    except (StripError, ContainError, OSError, WorktreeError, live.LiveListError) as exc:
        return {}, "", _cut(f"{type(exc).__name__}: {exc}")


def _witness_ok(run: WitnessRun) -> bool:
    return (
        not run.timed_out and run.exit_code == 0 and run.executed >= 1
        and run.skipped == 0 and run.deselected == 0
    )


def _one(
    ctx: Any, mode: str, promise: Promise, witnesses: Mapping[str, tuple[str, str]],
    spec_files: list[str], source_paths: list[str], seeded: bool,
    after_session: Callable[[Any], None] | None,
) -> ControlResult:
    from redrabbit.planter.session import run_session

    pid = promise.id
    rid = CONTROL_IDS[mode]
    prompt = control_prompt(mode, promise, ctx.plan.spec_folder, spec_files, source_paths, seeded)  # type: ignore[arg-type]
    outcome = run_session(
        ctx, "control", promise, planter_spec(), prompt, ["claims.json"], card=None, slot_count=1
    )
    ctx.sessions.append(outcome)
    if after_session is not None:
        after_session(ctx)
    if not outcome.ran or outcome.copies is None:
        return _make(mode, pid, False, outcome.reason or "no source copies were kept", stage="session")

    claims, faults, whole = parse_claims(outcome.files.get("claims.json"), "control")
    if whole is not None:
        faults = {name: whole for name in outcome.slots}
    built = slotmod.build_candidates(
        _position(ctx, promise), pid, outcome.copies, outcome.slots, claims, faults, 1, mode=mode
    )
    cand = next((c for c in built if c.k == 1), None)
    if cand is None:
        return _make(mode, pid, False, whole or "the session left no candidate-1 edit", stage="slot")
    situation = cand.claim.situation if cand.claim is not None else ""
    if cand.stage:
        return _make(
            mode, pid, False, f"{cand.stage}: {cand.fault}", situation=situation,
            files=dict(cand.refused_files), stage=cand.stage,
        )
    diff = cand.diff_text or ""
    check = check_diff(diff)
    if not check.ok:
        return _make(mode, pid, False, check.reason, diff_check=check, situation=situation,
                     diff=diff, stage="diff check")

    # The history check runs before any worktree is made.
    if ctx.history is None:
        ctx.history = HistoryIndex(ctx.plan.repo)
    try:
        hits = ctx.history.find({rid: diff})
    except (HeadcountError, OSError) as exc:
        return _make(mode, pid, False, f"history check failed: {exc}", diff_check=check,
                     situation=situation, diff=diff, stage="did not run")
    if hits.get(rid):
        return _make(
            mode, pid, False, f"diff already present in repository history ({hits[rid][0][0]})",
            diff_check=check, situation=situation, diff=diff, stage="history",
        )

    files = {name: source for name, source in witnesses.values()}
    own_file = witnesses[pid][0]
    if mode == "loud":
        runs, apply_error, dnr = _patched_runs(ctx, rid, diff, files, [own_file])
        inputs = ProofInputs(not apply_error, apply_error, runs.get(own_file), (), (), (), True, dnr)
        ok, reason = judge_loud(check, inputs)
        verdict = judge_proof(inputs)
        proof = {k: v for k, v in verdict.checks.items() if k in ("applies", "own_witness_fails")}
        return _make(
            mode, pid, ok, situation if ok else reason, diff_check=check, proof=proof, situation=situation,
            diff=diff, reached_worktree=bool(runs) or bool(apply_error), stage="" if ok else "proof",
            path=f"controls/{rid}.diff" if ok else None,
            mutation=None if cand.mutation is None else proposal_json(cand.mutation),
        )

    names = [witnesses[w][0] for w in witnesses]
    runs, apply_error, dnr = _patched_runs(ctx, rid, diff, files, names)
    reached = bool(runs) or bool(apply_error)
    proof = {"applies": "pass" if runs else ("fail" if apply_error else "did not run"),
             "witnesses_green": "not run"}
    if apply_error or dnr:
        reason = f"patch did not apply: {apply_error}" if apply_error else dnr
        return _make(mode, pid, False, reason, diff_check=check, proof=proof, situation=situation,
                     diff=diff, reached_worktree=reached, stage="proof")
    green = all(_witness_ok(runs[n]) for n in names)
    proof["witnesses_green"] = "pass" if green else "fail"
    arms: dict[str, str] = {}
    arm_reasons: dict[str, str] = {}
    if green:
        from redrabbit.planter.headcountrec import make_listed_rabbit

        rabbit = make_listed_rabbit(ctx.plan.repo, rid, pid, diff, "control clean", situation)
        for arm in ARMS:
            answer = drill.run_gate_with_baseline(
                ctx.plan.repo, ctx.plan.base_commit, arm, 0, [(rabbit, diff)], ctx.ledger
            )[rid]
            arms[arm] = answer.verdict
            arm_reasons[arm] = answer.reason or ""
    evidence = cand.evidence
    verified = clean_status(evidence) == "verified"
    observed, reason = judge_clean(check, check.lines_changed, green, arms, arm_reasons, evidence)
    retained = observed or "CAUGHT" in arms.values()
    unproven = "control not proven clean" + (f": {cand.semantics_reason}" if cand.semantics_reason else "")
    return _make(
        mode, pid, verified and observed, reason or ("" if verified else unproven),
        diff_check=check, proof=proof, arms=arms or None,
        situation=situation, diff=diff, reached_worktree=True, stage="" if observed else "proof",
        path=f"controls/{rid}.diff" if retained else None,
        semantic_status="verified" if verified else "unverified",
        evidence=evidence if verified else "none", evidence_model=cand.model if verified else "",
        finding=finding_of(arms, evidence),
        mutation=None if cand.mutation is None else proposal_json(cand.mutation),
    )


def run_controls(
    ctx: Any,
    first_valid: Promise,
    witnesses: Mapping[str, tuple[str, str]],
    *,
    spec_files: list[str] | None = None,
    source_paths: list[str] | None = None,
    seeded: bool = True,
    after_session: Callable[[Any], None] | None = None,
) -> list[ControlResult]:
    """One loud and one clean Control for ``first_valid``. ``witnesses`` maps Promise_Id to (file, source)."""
    results: list[ControlResult] = []
    for mode in ("loud", "clean"):
        if getattr(ctx, "stop", ""):
            results.append(_make(mode, first_valid.id, False, ctx.stop, stage="did not run"))
            continue
        results.append(_one(
            ctx, mode, first_valid, witnesses, list(spec_files or []), list(source_paths or []),
            seeded, after_session,
        ))
    return results
