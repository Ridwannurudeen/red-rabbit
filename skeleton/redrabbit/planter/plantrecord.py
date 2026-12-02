"""The Planter_Record: dataclasses, strict codec and the drill's NOT TESTED loader.

The record is UTF-8 JSON, no BOM, LF, version 1. Key order is fixed by
construction, so ``dumps(loads(dumps(r))) == dumps(r)``. This module imports
nothing from the other planter modules, so ``drillcmd`` can import it.

Fields added after the first records (the semantic status and evidence of a control, the semantics
and mutation of a rabbit, the runner context, failure evidence and replay of a witness failure) are
optional in the loader and written only when they hold something. A record written before them
loads with the defaults, which read as unverified and as a witness failure that was not replayed,
and writes back byte for byte.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from redrabbit.inputs import InputError
from redrabbit.records import Promise

RECORD_FILE = "planter-record.json"
RECORD_VERSION = 1

STATE_VALID = "valid rabbits"
STATE_NOT_TESTED = "NOT TESTED"
REASON_CODES = (
    "not selected",
    "no witness",
    "witness invalid",
    "no rabbit bred",
    "all rabbits collateral",
    "did not run",
)
RUN_STATUSES = ("completed", "base red", "headcount failed", "removal failed", "containment", "crashed")
REFUSAL_STAGES = (
    "slot",
    "claims",
    "quote",
    "diff check",
    "history",
    "duplicate",
    "apply",
    "own witness",
    "isolation",
    "base",
    "did not run",
    "mutation",
    "semantics",
)
RUN_OUTCOMES = ("green", "red", "timeout", "did not run")
SESSION_ROLES = ("witness", "planter", "control")
SESSION_RESULTS = ("ran", "did not run")
STRIP_KINDS = ("witness", "planter", "validity", "proof")
HEADCOUNT_RESULTS = ("passed", "failed", "not run")
SEMANTIC_STATUSES = ("unverified", "verified")
EVIDENCE_KINDS = ("trusted_transformation", "human_signoff", "neutral_evaluation")
EVIDENCE_NONE = "none"
RABBIT_SEMANTICS = ("unverified", "context-free")
REPLAY_STATUSES = ("not replayed", "reproduced", "not reproduced")
FAILURE_KINDS = ("failure", "error")
FAILURE_PHASES = ("call", "setup", "teardown", "collection", "unknown")
ISOLATION_RUN = ("full", "partial")

ISOLATION_NOTES = (
    "Test paths (rule version 1) are deleted from the disk of each agent worktree before its session, "
    "and from every witness run worktree. The repository's own .kiro/hooks entries are deleted from each "
    "agent worktree. Not covered: the worktree's .git entry links to the Repo, and reads outside the "
    "worktree are refused by the Kiro hook, which Kiro treats as no block if the hook cannot start; "
    "example code inside docstrings, comments and non-test documents of the source; what the model "
    "learned in training; non-test files that quote tests. On kiro-cli 3.5.0 (22 Nov 2026) a read_file "
    "of a ~ path to a file outside the worktree succeeded and returned the file content before the read "
    "check existed; the read check now refuses ~, $ and % forms and any path outside the worktree."
)
BUG_SHAPE_NOTE = (
    "The bug shape is the claim of the agent. The planter checks only that the label is one of the "
    "16 names and does not check that the diff has that shape."
)

_SHA1_RE = re.compile(r"[0-9a-f]{40}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


# --------------------------------------------------------------------------- data


@dataclass(frozen=True)
class RunSummary:
    exit_code: int | None
    tests_selected: int
    tests_executed: int
    failing_test_ids: tuple[str, ...]
    outcome: str
    duration_seconds: float


@dataclass(frozen=True)
class PrunedTest:
    test_id: str
    first_failure_line: str


@dataclass(frozen=True)
class CardRef:
    file: str
    situations: tuple[str, ...]


@dataclass(frozen=True)
class WitnessEntry:
    file: str
    original_file: str
    sha256: str
    valid: bool
    invalid_reason: str
    runs: tuple[RunSummary, ...]
    pruned: tuple[PrunedTest, ...]
    pruned_runs: tuple[RunSummary, ...] | None
    card: CardRef | None
    combined: RunSummary | None


@dataclass(frozen=True)
class OtherWitness:
    promise_id: str
    witness_file: str
    exit_code: int | None
    outcome: str


@dataclass(frozen=True)
class IsolationResult:
    result: str  # "pass" or "partial"
    covered: tuple[str, ...]
    uncovered: tuple[str, ...]
    others: tuple[OtherWitness, ...]


@dataclass(frozen=True)
class ReplayResult:
    """The replay of the witnessed inputs through a neutral adapter (no pytest in the process)."""

    status: str = "not replayed"
    adapter: str = ""
    reason: str = ""


DEFAULT_REPLAY = ReplayResult()  # what a record written before the replay field reads as
NO_ADAPTER_REPLAY = ReplayResult(
    "not replayed", "", "no neutral adapter is configured, so the claim stays a witness failure"
)
CLAIM_WITNESS = "witness failure"
CLAIM_REPLAYED = "witness failure, reproduced through a neutral adapter"


@dataclass(frozen=True)
class ProofResult:
    applies: str
    own_witness_fails: str
    isolation: IsolationResult
    base_is_green: str
    replay: ReplayResult = DEFAULT_REPLAY

    @property
    def claim(self) -> str:
        """What the proof supports: a witness failure, or more only after a neutral replay.

        Neither is a confirmed bug: that needs the human ``real bug`` sign-off.
        """
        if self.replay.status == "reproduced":
            return CLAIM_REPLAYED
        return CLAIM_WITNESS


@dataclass(frozen=True)
class WitnessBefore:
    result: str  # "passed"
    runs: tuple[RunSummary, ...]


@dataclass(frozen=True)
class FailureEvidence:
    test_id: str
    kind: str  # "failure" or "error"
    phase: str  # call, setup, teardown, collection or unknown
    message: str  # first line, cut


@dataclass(frozen=True)
class WitnessAfter:
    result: str  # "failed"
    exit_code: int | None
    failing_test_ids: tuple[str, ...]
    runner: Any = None  # the run context of the witness run: a JSON object, None in older records
    failures: tuple[FailureEvidence, ...] = ()


@dataclass(frozen=True)
class RabbitEntry:
    rabbit_id: str
    promise_id: str
    diff: str
    slot: str
    bug_shape: str
    shape_reason: str
    situation: str
    quote: str
    quote_given: str
    witness_file: str
    witness_before: WitnessBefore
    witness_after: WitnessAfter
    proof: ProofResult
    semantics: str = "unverified"  # "context-free" only when trusted analysis found no read of the run context
    semantics_reason: str = ""
    semantics_model: str = ""
    mutation: Any = None  # the proposal that trusted code built the edit from, a JSON object


@dataclass(frozen=True)
class CollateralWitness:
    promise_id: str
    witness_file: str
    failing_test_ids: tuple[str, ...]


@dataclass(frozen=True)
class RejectedEntry:
    rabbit_id: str
    promise_id: str
    stage: str
    reason: str
    collateral: tuple[CollateralWitness, ...]
    path: str | None


@dataclass(frozen=True)
class PromiseEntry:
    promise_id: str
    position: int
    text: str
    state: str
    reason_code: str | None
    reason: str
    witness: WitnessEntry | None
    rabbits: tuple[RabbitEntry, ...]
    rejected: tuple[RejectedEntry, ...]


@dataclass(frozen=True)
class ControlEntry:
    kind: str  # "control"
    mode: str
    rabbit_id: str
    promise_id: str
    expected_verdict: str  # "CAUGHT" or "ESCAPED"
    valid: bool
    reason: str
    diff_check: str
    proof: Any  # JSON value
    arms: Any  # JSON value
    path: str | None
    semantic_status: str = "unverified"
    situation: str = ""
    evidence: str = EVIDENCE_NONE  # trusted_transformation, human_signoff or neutral_evaluation when verified
    evidence_model: str = ""  # the stated model under which the evidence holds
    finding: str = ""  # "calibration finding" or "caught a control not proven clean" when an arm caught it
    mutation: Any = None

    def __post_init__(self) -> None:
        if self.mode == "clean" and self.semantic_status != "verified":
            object.__setattr__(self, "valid", False)


@dataclass(frozen=True)
class StripEntry:
    deleted_count: int
    deleted_first_200: tuple[str, ...]
    deleted_dirs: tuple[str, ...]
    deleted_hooks_first_200: tuple[str, ...]


@dataclass(frozen=True)
class StripInfo:
    witness: StripEntry | None
    planter: StripEntry | None
    validity: StripEntry | None
    proof: StripEntry | None


@dataclass(frozen=True)
class SessionEntry:
    role: str
    promise_id: str
    agent: str
    launch_args: tuple[str, ...]
    result: str
    launched: bool
    reason: str
    duration_seconds: float
    output_excerpt: str
    escapes: tuple[str, ...]


@dataclass(frozen=True)
class Figure:
    used: float
    total: float


@dataclass(frozen=True)
class CreditReading:
    text: str
    figures: dict[str, Figure]
    reason: str


@dataclass(frozen=True)
class SessionCounts:
    witness: int
    planter: int
    control: int
    total: int


@dataclass(frozen=True)
class CostBlock:
    sessions_started: SessionCounts
    before: CreditReading | None
    after: CreditReading | None
    credits_by_name: dict[str, float]
    credits_used: float | None
    usage_args: tuple[str, ...]


@dataclass(frozen=True)
class HeadcountFigures:
    result: str
    planted_count: int
    counted_back_count: int
    message: str


@dataclass(frozen=True)
class RunInfo:
    status: str
    spec_folder: str
    base_commit: str
    requirements_sha256: str
    per_promise: int
    promises: tuple[str, ...] | None
    controls: bool
    kiro_cli: tuple[str, ...]
    started_at: str
    ended_at: str
    python: str
    pytest: str
    hypothesis: str
    git: str
    test_path_rule: str
    source_rule: str
    isolation: str  # "full" or "partial"
    isolation_notes: str
    notes: tuple[str, ...]


@dataclass(frozen=True)
class PlanterRecord:
    run: RunInfo
    strip: StripInfo
    promises: tuple[PromiseEntry, ...]
    controls: tuple[ControlEntry, ...] | None
    sessions: tuple[SessionEntry, ...]
    cost: CostBlock
    headcount: HeadcountFigures


@dataclass(frozen=True)
class NotTestedLoad:
    not_tested: dict[str, str]
    notices: tuple[str, ...]


# ------------------------------------------------------------------- serialiser


def _f(x: float) -> float:
    return float(x)


def _run_to(r: RunSummary) -> dict:
    return {
        "exit_code": r.exit_code,
        "tests_selected": r.tests_selected,
        "tests_executed": r.tests_executed,
        "failing_test_ids": list(r.failing_test_ids),
        "outcome": r.outcome,
        "duration_seconds": _f(r.duration_seconds),
    }


def _runs_to(rs: Sequence[RunSummary]) -> list:
    return [_run_to(r) for r in rs]


def _witness_to(w: WitnessEntry) -> dict:
    return {
        "file": w.file,
        "original_file": w.original_file,
        "sha256": w.sha256,
        "valid": w.valid,
        "invalid_reason": w.invalid_reason,
        "runs": _runs_to(w.runs),
        "pruned": [{"test_id": p.test_id, "first_failure_line": p.first_failure_line} for p in w.pruned],
        "pruned_runs": None if w.pruned_runs is None else _runs_to(w.pruned_runs),
        "card": None if w.card is None else {"file": w.card.file, "situations": list(w.card.situations)},
        "combined": None if w.combined is None else _run_to(w.combined),
    }


def _rabbit_to(r: RabbitEntry) -> dict:
    iso = r.proof.isolation
    return {
        "rabbit_id": r.rabbit_id,
        "promise_id": r.promise_id,
        "diff": r.diff,
        "slot": r.slot,
        "bug_shape": r.bug_shape,
        "shape_reason": r.shape_reason,
        "situation": r.situation,
        "quote": r.quote,
        "quote_given": r.quote_given,
        "witness_file": r.witness_file,
        "witness_before": {"result": r.witness_before.result, "runs": _runs_to(r.witness_before.runs)},
        "witness_after": _after_to(r.witness_after),
        "proof": {
            "applies": r.proof.applies,
            "own_witness_fails": r.proof.own_witness_fails,
            "isolation": {
                "result": iso.result,
                "covered": list(iso.covered),
                "uncovered": list(iso.uncovered),
                "others": [
                    {
                        "promise_id": o.promise_id,
                        "witness_file": o.witness_file,
                        "exit_code": o.exit_code,
                        "outcome": o.outcome,
                    }
                    for o in iso.others
                ],
            },
            "base_is_green": r.proof.base_is_green,
            **({} if r.proof.replay == DEFAULT_REPLAY else {
                "replay": {
                    "status": r.proof.replay.status, "adapter": r.proof.replay.adapter,
                    "reason": r.proof.replay.reason,
                },
                "claim": r.proof.claim,
            }),
        },
        **_rabbit_semantics_to(r),
    }


def _after_to(a: WitnessAfter) -> dict:
    out: dict = {"result": a.result, "exit_code": a.exit_code, "failing_test_ids": list(a.failing_test_ids)}
    if a.runner is not None:
        out["runner"] = a.runner
    if a.failures:
        out["failures"] = [
            {"test_id": f.test_id, "kind": f.kind, "phase": f.phase, "message": f.message} for f in a.failures
        ]
    return out


def _rabbit_semantics_to(r: RabbitEntry) -> dict:
    out: dict = {}
    if r.semantics != "unverified" or r.semantics_reason or r.semantics_model or r.mutation is not None:
        out["semantics"] = r.semantics
        out["semantics_reason"] = r.semantics_reason
        out["semantics_model"] = r.semantics_model
        out["mutation"] = r.mutation
    return out


def _rejected_to(r: RejectedEntry) -> dict:
    return {
        "rabbit_id": r.rabbit_id,
        "promise_id": r.promise_id,
        "stage": r.stage,
        "reason": r.reason,
        "collateral": [
            {"promise_id": c.promise_id, "witness_file": c.witness_file, "failing_test_ids": list(c.failing_test_ids)}
            for c in r.collateral
        ],
        "path": r.path,
    }


def _promise_to(p: PromiseEntry) -> dict:
    return {
        "promise_id": p.promise_id,
        "position": p.position,
        "text": p.text,
        "state": p.state,
        "reason_code": p.reason_code,
        "reason": p.reason,
        "witness": None if p.witness is None else _witness_to(p.witness),
        "rabbits": [_rabbit_to(r) for r in p.rabbits],
        "rejected": [_rejected_to(r) for r in p.rejected],
    }


def _control_extra(c: ControlEntry) -> dict:
    out: dict = {}
    if c.evidence != EVIDENCE_NONE or c.evidence_model or c.finding or c.mutation is not None:
        out["evidence"] = c.evidence
        out["evidence_model"] = c.evidence_model
        out["finding"] = c.finding
        out["mutation"] = c.mutation
    return out


def _control_to(c: ControlEntry) -> dict:
    return {
        "kind": c.kind,
        "mode": c.mode,
        "rabbit_id": c.rabbit_id,
        "promise_id": c.promise_id,
        "expected_verdict": c.expected_verdict,
        "valid": c.valid,
        "semantic_status": c.semantic_status,
        "situation": c.situation,
        "reason": c.reason,
        "diff_check": c.diff_check,
        "proof": c.proof,
        "arms": c.arms,
        "path": c.path,
        **_control_extra(c),
    }


def _strip_to(s: StripEntry | None) -> dict | None:
    if s is None:
        return None
    return {
        "deleted_count": s.deleted_count,
        "deleted_first_200": list(s.deleted_first_200),
        "deleted_dirs": list(s.deleted_dirs),
        "deleted_hooks_first_200": list(s.deleted_hooks_first_200),
    }


def _session_to(s: SessionEntry) -> dict:
    return {
        "role": s.role,
        "promise_id": s.promise_id,
        "agent": s.agent,
        "launch_args": list(s.launch_args),
        "result": s.result,
        "launched": s.launched,
        "reason": s.reason,
        "duration_seconds": _f(s.duration_seconds),
        "output_excerpt": s.output_excerpt,
        "escapes": list(s.escapes),
    }


def _reading_to(r: CreditReading | None) -> dict | None:
    if r is None:
        return None
    return {
        "text": r.text,
        "figures": {k: {"used": _f(v.used), "total": _f(v.total)} for k, v in r.figures.items()},
        "reason": r.reason,
    }


def record_to_dict(r: PlanterRecord) -> dict:
    run = r.run
    c = r.cost
    return {
        "version": RECORD_VERSION,
        "run": {
            "status": run.status,
            "spec_folder": run.spec_folder,
            "base_commit": run.base_commit,
            "requirements_sha256": run.requirements_sha256,
            "options": {
                "per_promise": run.per_promise,
                "promises": None if run.promises is None else list(run.promises),
                "controls": run.controls,
                "kiro_cli": list(run.kiro_cli),
            },
            "started_at": run.started_at,
            "ended_at": run.ended_at,
            "versions": {"python": run.python, "pytest": run.pytest, "hypothesis": run.hypothesis, "git": run.git},
            "rules": {"test_path_rule": run.test_path_rule, "source_rule": run.source_rule},
            "isolation": run.isolation,
            "isolation_notes": run.isolation_notes,
            "notes": list(run.notes),
        },
        "strip": {k: _strip_to(getattr(r.strip, k)) for k in STRIP_KINDS},
        "promises": [_promise_to(p) for p in r.promises],
        "controls": None if r.controls is None else [_control_to(x) for x in r.controls],
        "sessions": [_session_to(s) for s in r.sessions],
        "cost": {
            "sessions_started": {
                "witness": c.sessions_started.witness,
                "planter": c.sessions_started.planter,
                "control": c.sessions_started.control,
                "total": c.sessions_started.total,
            },
            "credit_readings": {"before": _reading_to(c.before), "after": _reading_to(c.after)},
            "credits_by_name": {k: _f(v) for k, v in c.credits_by_name.items()},
            "credits_used": None if c.credits_used is None else _f(c.credits_used),
            "usage_args": list(c.usage_args),
        },
        "headcount": {
            "result": r.headcount.result,
            "planted_count": r.headcount.planted_count,
            "counted_back_count": r.headcount.counted_back_count,
            "message": r.headcount.message,
        },
    }


def dumps(r: PlanterRecord) -> str:
    return json.dumps(record_to_dict(r), indent=2, ensure_ascii=False, allow_nan=False) + "\n"


# ----------------------------------------------------------------------- loader


class _Obj:
    """A JSON object with an exact key set; every fault names its path."""

    def __init__(self, d: object, path: str, keys: Sequence[str]) -> None:
        if not isinstance(d, dict):
            raise ValueError(f"{path}: expected an object")
        missing = [k for k in keys if k not in d]
        if missing:
            raise ValueError(f"{path}.{missing[0]}: missing field")
        extra = [k for k in d if k not in keys]
        if extra:
            raise ValueError(f"{path}.{extra[0]}: unknown field")
        self.d = d
        self.path = path

    def at(self, key: str) -> str:
        return f"{self.path}.{key}"

    def raw(self, key: str) -> Any:
        return self.d[key]

    def str(self, key: str) -> str:
        v = self.d[key]
        if not isinstance(v, str):
            raise ValueError(f"{self.at(key)}: expected a string")
        return v

    def choice(self, key: str, allowed: Sequence[str]) -> str:
        v = self.str(key)
        if v not in allowed:
            raise ValueError(f"{self.at(key)}: {v!r} is not one of {list(allowed)}")
        return v

    def opt_str(self, key: str) -> str | None:
        v = self.d[key]
        if v is None:
            return None
        return self.str(key)

    def count(self, key: str) -> int:
        v = self.d[key]
        if type(v) is not int or v < 0:
            raise ValueError(f"{self.at(key)}: expected an integer >= 0")
        return v

    def exit_code(self, key: str) -> int | None:
        v = self.d[key]
        if v is None:
            return None
        if type(v) is not int:
            raise ValueError(f"{self.at(key)}: expected an integer or null")
        return v

    def num(self, key: str) -> float:
        return _num(self.d[key], self.at(key))

    def bool(self, key: str) -> bool:
        v = self.d[key]
        if type(v) is not bool:
            raise ValueError(f"{self.at(key)}: expected a boolean")
        return v

    def strs(self, key: str) -> tuple[str, ...]:
        v = self.d[key]
        if not isinstance(v, list):
            raise ValueError(f"{self.at(key)}: expected a list")
        for i, x in enumerate(v):
            if not isinstance(x, str):
                raise ValueError(f"{self.at(key)}[{i}]: expected a string")
        return tuple(v)

    def items(self, key: str) -> list:
        v = self.d[key]
        if not isinstance(v, list):
            raise ValueError(f"{self.at(key)}: expected a list")
        return v

    def obj(self, key: str, keys: Sequence[str]) -> "_Obj":
        return _Obj(self.d[key], self.at(key), keys)

    def opt_obj(self, key: str, keys: Sequence[str]) -> "_Obj | None":
        if self.d[key] is None:
            return None
        return self.obj(key, keys)


def _num(v: object, path: str) -> float:
    if type(v) not in (int, float) or not math.isfinite(v):  # type: ignore[arg-type]
        raise ValueError(f"{path}: expected a finite number")
    return float(v)  # type: ignore[arg-type]


def _json_value(v: object, path: str) -> Any:
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"{path}: expected a finite number")
        return v
    if isinstance(v, list):
        return [_json_value(x, f"{path}[{i}]") for i, x in enumerate(v)]
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not isinstance(k, str):
                raise ValueError(f"{path}: object keys must be strings")
            out[k] = _json_value(x, f"{path}.{k}")
        return out
    raise ValueError(f"{path}: not a JSON value")


_RUN_KEYS = ("exit_code", "tests_selected", "tests_executed", "failing_test_ids", "outcome", "duration_seconds")


def _run_from(d: object, path: str) -> RunSummary:
    o = _Obj(d, path, _RUN_KEYS)
    return RunSummary(
        exit_code=o.exit_code("exit_code"),
        tests_selected=o.count("tests_selected"),
        tests_executed=o.count("tests_executed"),
        failing_test_ids=o.strs("failing_test_ids"),
        outcome=o.choice("outcome", RUN_OUTCOMES),
        duration_seconds=o.num("duration_seconds"),
    )


def _runs_from(o: _Obj, key: str, *, exactly: int | None = 3) -> tuple[RunSummary, ...]:
    items = o.items(key)
    if exactly is not None and len(items) != exactly:
        raise ValueError(f"{o.at(key)}: expected {exactly} runs, found {len(items)}")
    return tuple(_run_from(x, f"{o.at(key)}[{i}]") for i, x in enumerate(items))


def _witness_from(o: _Obj) -> WitnessEntry:
    pruned = []
    for i, x in enumerate(o.items("pruned")):
        p = _Obj(x, f"{o.at('pruned')}[{i}]", ("test_id", "first_failure_line"))
        pruned.append(PrunedTest(p.str("test_id"), p.str("first_failure_line")))
    pruned_runs = None if o.raw("pruned_runs") is None else _runs_from(o, "pruned_runs")
    card_o = o.opt_obj("card", ("file", "situations"))
    card = None if card_o is None else CardRef(card_o.str("file"), card_o.strs("situations"))
    combined = None if o.raw("combined") is None else _run_from(o.raw("combined"), o.at("combined"))
    return WitnessEntry(
        file=o.str("file"),
        original_file=o.str("original_file"),
        sha256=o.str("sha256"),
        valid=o.bool("valid"),
        invalid_reason=o.str("invalid_reason"),
        runs=_runs_from(o, "runs"),
        pruned=tuple(pruned),
        pruned_runs=pruned_runs,
        card=card,
        combined=combined,
    )


_RABBIT_KEYS = (
    "rabbit_id", "promise_id", "diff", "slot", "bug_shape", "shape_reason", "situation", "quote",
    "quote_given", "witness_file", "witness_before", "witness_after", "proof",
    "semantics", "semantics_reason", "semantics_model", "mutation",
)


def _with_defaults(d: object, defaults: dict) -> object:
    """``d`` with the keys that an older record lacks filled in (a non-object is left for the strict check)."""
    return {**defaults, **d} if isinstance(d, dict) else d


def _json_object_or_none(o: _Obj, key: str) -> Any:
    v = _json_value(o.raw(key), o.at(key))
    if v is not None and not isinstance(v, dict):
        raise ValueError(f"{o.at(key)}: expected an object or null")
    return v


def _rabbit_from(d: object, path: str) -> RabbitEntry:
    d = _with_defaults(d, {"semantics": "unverified", "semantics_reason": "", "semantics_model": "", "mutation": None})
    o = _Obj(d, path, _RABBIT_KEYS)
    wb = o.obj("witness_before", ("result", "runs"))
    if wb.str("result") != "passed":
        raise ValueError(f"{wb.at('result')}: expected 'passed'")
    o.d["witness_after"] = _with_defaults(o.d["witness_after"], {"runner": None, "failures": []})
    wa = o.obj("witness_after", ("result", "exit_code", "failing_test_ids", "runner", "failures"))
    if wa.str("result") != "failed":
        raise ValueError(f"{wa.at('result')}: expected 'failed'")
    failures = []
    for i, x in enumerate(wa.items("failures")):
        f = _Obj(x, f"{wa.at('failures')}[{i}]", ("test_id", "kind", "phase", "message"))
        failures.append(FailureEvidence(f.str("test_id"), f.choice("kind", FAILURE_KINDS),
                                        f.choice("phase", FAILURE_PHASES), f.str("message")))
    runner = _json_object_or_none(wa, "runner")
    o.d["proof"] = _with_defaults(o.d["proof"], {
        "replay": {"status": "not replayed", "adapter": "", "reason": ""}, "claim": None,
    })
    pr = o.obj("proof", ("applies", "own_witness_fails", "isolation", "base_is_green", "replay", "claim"))
    rp = pr.obj("replay", ("status", "adapter", "reason"))
    replay = ReplayResult(rp.choice("status", REPLAY_STATUSES), rp.str("adapter"), rp.str("reason"))
    if replay.status != "not replayed" and not replay.adapter:
        raise ValueError(f"{rp.at('adapter')}: a replay names its adapter")
    claim = pr.opt_str("claim")
    want = CLAIM_REPLAYED if replay.status == "reproduced" else CLAIM_WITNESS
    if claim is not None and claim != want:
        raise ValueError(f"{pr.at('claim')}: the claim of this replay is {want!r}")
    for k in ("applies", "own_witness_fails", "base_is_green"):
        if pr.str(k) != "pass":
            raise ValueError(f"{pr.at(k)}: a rabbit needs 'pass'")
    io = pr.obj("isolation", ("result", "covered", "uncovered", "others"))
    covered, uncovered = io.strs("covered"), io.strs("uncovered")
    result = io.choice("result", ("pass", "partial"))
    if (result == "partial") != bool(uncovered):
        raise ValueError(f"{io.at('result')}: partial exactly when uncovered is not empty")
    others = []
    for i, x in enumerate(io.items("others")):
        ox = _Obj(x, f"{io.at('others')}[{i}]", ("promise_id", "witness_file", "exit_code", "outcome"))
        others.append(OtherWitness(ox.str("promise_id"), ox.str("witness_file"), ox.exit_code("exit_code"), ox.str("outcome")))
    return RabbitEntry(
        rabbit_id=o.str("rabbit_id"),
        promise_id=o.str("promise_id"),
        diff=o.str("diff"),
        slot=o.str("slot"),
        bug_shape=o.str("bug_shape"),
        shape_reason=o.str("shape_reason"),
        situation=o.str("situation"),
        quote=o.str("quote"),
        quote_given=o.str("quote_given"),
        witness_file=o.str("witness_file"),
        witness_before=WitnessBefore("passed", _runs_from(wb, "runs")),
        witness_after=WitnessAfter("failed", wa.exit_code("exit_code"), wa.strs("failing_test_ids"), runner,
                                   tuple(failures)),
        proof=ProofResult("pass", "pass", IsolationResult(result, covered, uncovered, tuple(others)), "pass", replay),
        semantics=o.choice("semantics", RABBIT_SEMANTICS),
        semantics_reason=o.str("semantics_reason"),
        semantics_model=o.str("semantics_model"),
        mutation=_json_object_or_none(o, "mutation"),
    )


def _rejected_from(d: object, path: str) -> RejectedEntry:
    o = _Obj(d, path, ("rabbit_id", "promise_id", "stage", "reason", "collateral", "path"))
    coll = []
    for i, x in enumerate(o.items("collateral")):
        c = _Obj(x, f"{o.at('collateral')}[{i}]", ("promise_id", "witness_file", "failing_test_ids"))
        coll.append(CollateralWitness(c.str("promise_id"), c.str("witness_file"), c.strs("failing_test_ids")))
    return RejectedEntry(
        o.str("rabbit_id"), o.str("promise_id"), o.choice("stage", REFUSAL_STAGES), o.str("reason"),
        tuple(coll), o.opt_str("path"),
    )


_PROMISE_KEYS = (
    "promise_id", "position", "text", "state", "reason_code", "reason", "witness", "rabbits", "rejected",
)


def _promise_from(d: object, path: str) -> PromiseEntry:
    o = _Obj(d, path, _PROMISE_KEYS)
    position = o.count("position")
    state = o.choice("state", (STATE_VALID, STATE_NOT_TESTED))
    code = o.opt_str("reason_code")
    reason = o.str("reason")
    text = o.str("text")
    w = o.opt_obj("witness", ("file", "original_file", "sha256", "valid", "invalid_reason", "runs", "pruned",
                              "pruned_runs", "card", "combined"))
    rabbits = tuple(_rabbit_from(x, f"{o.at('rabbits')}[{i}]") for i, x in enumerate(o.items("rabbits")))
    rejected = tuple(_rejected_from(x, f"{o.at('rejected')}[{i}]") for i, x in enumerate(o.items("rejected")))
    if state == STATE_VALID:
        if not rabbits:
            raise ValueError(f"{o.at('rabbits')}: a promise with state 'valid rabbits' needs at least one rabbit")
        if code is not None or reason != "":
            raise ValueError(f"{o.at('reason_code')}: a promise with state 'valid rabbits' has no reason")
    else:
        if code not in REASON_CODES:
            raise ValueError(f"{o.at('reason_code')}: {code!r} is not one of {list(REASON_CODES)}")
        if rabbits:
            raise ValueError(f"{o.at('rabbits')}: a NOT TESTED promise holds no rabbit")
    for i, r in enumerate(rabbits):
        if r.promise_id != o.str("promise_id"):
            raise ValueError(f"{o.at('rabbits')}[{i}].promise_id: differs from the entry")
        if r.quote not in text:
            raise ValueError(f"{o.at('rabbits')}[{i}].quote: not a substring of the promise text")
    return PromiseEntry(
        o.str("promise_id"), position, text, state, code, reason,
        None if w is None else _witness_from(w), rabbits, rejected,
    )


def _control_from(d: object, path: str) -> ControlEntry:
    d = _with_defaults(d, {"semantic_status": "unverified", "situation": "", "evidence": EVIDENCE_NONE,
                           "evidence_model": "", "finding": "", "mutation": None})
    o = _Obj(d, path, ("kind", "mode", "rabbit_id", "promise_id", "expected_verdict", "valid", "reason",
                       "diff_check", "proof", "arms", "path", "semantic_status", "situation", "evidence",
                       "evidence_model", "finding", "mutation"))
    if o.str("kind") != "control":
        raise ValueError(f"{o.at('kind')}: expected 'control'")
    situation = o.str("situation")
    if len(situation) > 200 or (situation and (
        not situation.strip() or "\r" in situation or "\n" in situation or len(situation.splitlines()) != 1
    )):
        raise ValueError(f"{o.at('situation')}: expected a single line of at most 200 characters")
    mode = o.choice("mode", ("loud", "clean"))
    status = o.choice("semantic_status", SEMANTIC_STATUSES)
    evidence = o.choice("evidence", (EVIDENCE_NONE, *EVIDENCE_KINDS))
    model = o.str("evidence_model")
    if status == "verified":
        if mode != "clean":
            raise ValueError(f"{o.at('semantic_status')}: only a clean control can be verified")
        if evidence == EVIDENCE_NONE or not model.strip():
            raise ValueError(f"{o.at('evidence')}: a verified control names its evidence and the model it holds under")
    elif evidence != EVIDENCE_NONE:
        raise ValueError(f"{o.at('evidence')}: an unverified control has no evidence")
    return ControlEntry(
        "control", mode, o.str("rabbit_id"), o.str("promise_id"),
        o.choice("expected_verdict", ("CAUGHT", "ESCAPED")), o.bool("valid"), o.str("reason"),
        o.str("diff_check"), _json_value(o.raw("proof"), o.at("proof")), _json_value(o.raw("arms"), o.at("arms")),
        o.opt_str("path"), status, situation, evidence, model, o.str("finding"),
        _json_object_or_none(o, "mutation"),
    )


def _strip_from(parent: _Obj, key: str) -> StripEntry | None:
    o = parent.opt_obj(key, ("deleted_count", "deleted_first_200", "deleted_dirs", "deleted_hooks_first_200"))
    if o is None:
        return None
    return StripEntry(o.count("deleted_count"), o.strs("deleted_first_200"), o.strs("deleted_dirs"),
                      o.strs("deleted_hooks_first_200"))


def _session_from(d: object, path: str) -> SessionEntry:
    o = _Obj(d, path, ("role", "promise_id", "agent", "launch_args", "result", "launched", "reason",
                       "duration_seconds", "output_excerpt", "escapes"))
    return SessionEntry(
        o.choice("role", SESSION_ROLES), o.str("promise_id"), o.str("agent"), o.strs("launch_args"),
        o.choice("result", SESSION_RESULTS), o.bool("launched"), o.str("reason"), o.num("duration_seconds"),
        o.str("output_excerpt"), o.strs("escapes"),
    )


def _reading_from(parent: _Obj, key: str) -> CreditReading | None:
    o = parent.opt_obj(key, ("text", "figures", "reason"))
    if o is None:
        return None
    figs = o.raw("figures")
    if not isinstance(figs, dict):
        raise ValueError(f"{o.at('figures')}: expected an object")
    out: dict[str, Figure] = {}
    for name, v in figs.items():
        f = _Obj(v, f"{o.at('figures')}.{name}", ("used", "total"))
        out[name] = Figure(f.num("used"), f.num("total"))
    return CreditReading(o.str("text"), out, o.str("reason"))


def _cost_from(o: _Obj) -> CostBlock:
    sc = o.obj("sessions_started", ("witness", "planter", "control", "total"))
    counts = SessionCounts(sc.count("witness"), sc.count("planter"), sc.count("control"), sc.count("total"))
    if counts.total != counts.witness + counts.planter + counts.control:
        raise ValueError(f"{sc.at('total')}: not the sum of the roles")
    cr = o.obj("credit_readings", ("before", "after"))
    by = o.raw("credits_by_name")
    if not isinstance(by, dict):
        raise ValueError(f"{o.at('credits_by_name')}: expected an object")
    by_name = {k: _num(v, f"{o.at('credits_by_name')}.{k}") for k, v in by.items()}
    used = None if o.raw("credits_used") is None else o.num("credits_used")
    return CostBlock(counts, _reading_from(cr, "before"), _reading_from(cr, "after"), by_name, used,
                     o.strs("usage_args"))


def _hex(o: _Obj, key: str, rx: re.Pattern[str], what: str) -> str:
    v = o.str(key)
    if not rx.match(v):
        raise ValueError(f"{o.at(key)}: expected {what}")
    return v


def record_from_dict(d: object) -> PlanterRecord:
    """Strict loader. A fault raises ValueError that names the field."""
    top = _Obj(d, "record", ("version", "run", "strip", "promises", "controls", "sessions", "cost", "headcount"))
    if type(top.raw("version")) is not int or top.raw("version") != RECORD_VERSION:
        raise ValueError("record.version: expected 1")
    run = top.obj("run", ("status", "spec_folder", "base_commit", "requirements_sha256", "options", "started_at",
                          "ended_at", "versions", "rules", "isolation", "isolation_notes", "notes"))
    opt = run.obj("options", ("per_promise", "promises", "controls", "kiro_cli"))
    promises_opt = None if opt.raw("promises") is None else opt.strs("promises")
    ver = run.obj("versions", ("python", "pytest", "hypothesis", "git"))
    rules = run.obj("rules", ("test_path_rule", "source_rule"))
    info = RunInfo(
        status=run.choice("status", RUN_STATUSES),
        spec_folder=run.str("spec_folder"),
        base_commit=_hex(run, "base_commit", _SHA1_RE, "40 lowercase hex characters"),
        requirements_sha256=_hex(run, "requirements_sha256", _SHA256_RE, "64 lowercase hex characters"),
        per_promise=opt.count("per_promise"),
        promises=promises_opt,
        controls=opt.bool("controls"),
        kiro_cli=opt.strs("kiro_cli"),
        started_at=run.str("started_at"),
        ended_at=run.str("ended_at"),
        python=ver.str("python"),
        pytest=ver.str("pytest"),
        hypothesis=ver.str("hypothesis"),
        git=ver.str("git"),
        test_path_rule=rules.str("test_path_rule"),
        source_rule=rules.str("source_rule"),
        isolation=run.choice("isolation", ISOLATION_RUN),
        isolation_notes=run.str("isolation_notes"),
        notes=run.strs("notes"),
    )
    st = top.obj("strip", STRIP_KINDS)
    strip = StripInfo(*(_strip_from(st, k) for k in STRIP_KINDS))
    promises = tuple(_promise_from(x, f"record.promises[{i}]") for i, x in enumerate(top.items("promises")))
    seen: set[str] = set()
    last = 0
    for i, p in enumerate(promises):
        if p.promise_id in seen:
            raise ValueError(f"record.promises[{i}].promise_id: {p.promise_id!r} appears twice")
        seen.add(p.promise_id)
        if p.position <= last:
            raise ValueError(f"record.promises[{i}].position: not in position order")
        last = p.position
    controls = None
    if top.raw("controls") is not None:
        controls = tuple(_control_from(x, f"record.controls[{i}]") for i, x in enumerate(top.items("controls")))
    sessions = tuple(_session_from(x, f"record.sessions[{i}]") for i, x in enumerate(top.items("sessions")))
    cost = _cost_from(top.obj("cost", ("sessions_started", "credit_readings", "credits_by_name", "credits_used",
                                       "usage_args")))
    hc = top.obj("headcount", ("result", "planted_count", "counted_back_count", "message"))
    headcount = HeadcountFigures(hc.choice("result", HEADCOUNT_RESULTS), hc.count("planted_count"),
                                 hc.count("counted_back_count"), hc.str("message"))
    return PlanterRecord(info, strip, promises, controls, sessions, cost, headcount)


def loads(text: str) -> PlanterRecord:
    if not isinstance(text, str):
        raise ValueError("record: expected text")
    try:
        data = json.loads(text, parse_constant=_no_constant)
    except RecursionError:
        raise ValueError("record: nested too deeply") from None
    except json.JSONDecodeError as e:
        raise ValueError(f"record: not JSON ({e.msg} at line {e.lineno})") from None
    return record_from_dict(data)


def _no_constant(name: str) -> Any:
    raise ValueError(f"record: {name} is not allowed in JSON")


# ----------------------------------------------------------------- drill loader


def load_not_tested(
    folder: Path,
    criteria: Sequence[Promise],
    requirements_sha256: str,
    base_commit: str,
) -> NotTestedLoad:
    """Read ``planter-record.json`` of a Rabbit_Folder for the drill's map."""
    path = Path(folder) / RECORD_FILE
    if not path.exists():
        return NotTestedLoad({}, ())
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as e:
        raise InputError(f"{path}: cannot read the planter record ({e})") from None
    try:
        rec = loads(text)
    except ValueError as e:
        raise InputError(f"{path}: not a version 1 planter record: {e}") from None
    if rec.run.requirements_sha256 != requirements_sha256:
        raise InputError(
            f"{path}: requirements_sha256 {rec.run.requirements_sha256} in the planter record differs from "
            f"{requirements_sha256} of the requirements file"
        )
    notices: tuple[str, ...] = ()
    if rec.run.base_commit != base_commit:
        notices = (
            f"notice: {path.name} was planted on commit {rec.run.base_commit}, "
            f"but this drill runs on commit {base_commit}",
        )
    ids = {c.id for c in criteria}
    out: dict[str, str] = {}
    for p in rec.promises:
        if p.state == STATE_NOT_TESTED and p.promise_id in ids:
            code = p.reason_code or ""
            out[p.promise_id] = f"{code}: {p.reason}" if p.reason else code
    return NotTestedLoad(out, notices)
