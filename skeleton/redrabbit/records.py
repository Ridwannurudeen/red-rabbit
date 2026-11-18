"""Data structures and JSON codec for Red Rabbit drill records."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

_HEX_RE = re.compile(r"[0-9a-f]+\Z")
_SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
_RABBIT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

RabbitStatus = Literal["planted", "witnessed", "failed"]
Verdict = Literal["CAUGHT", "ESCAPED", "DID_NOT_RUN"]
Arm = Literal["examples", "full"]

_RABBIT_STATUSES = ("planted", "witnessed", "failed")
_VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN")


@dataclass
class Promise:
    id: str
    text: str
    source_line: int


@dataclass
class ParseWarning:
    message: str
    lines: list[int] = field(default_factory=list)


@dataclass
class ParseResult:
    promises: list[Promise] = field(default_factory=list)
    warnings: list[ParseWarning] = field(default_factory=list)


@dataclass
class SeedWarning:
    test_id: str
    reason: str


@dataclass
class GateAnswer:
    verdict: Verdict
    commands: list[list[str]]
    exit_code: int | None
    seed: int
    arm: Arm
    duration_seconds: float
    tests_selected: int
    tests_executed: int
    failing_test_ids: list[str] = field(default_factory=list)
    warnings: list[SeedWarning] = field(default_factory=list)


@dataclass
class Rabbit:
    rabbit_id: str
    promise_id: str
    patch: str
    patch_id: str
    claim: str
    situation: str
    status: RabbitStatus


@dataclass
class DrillRecord:
    base_commit: str
    spec_file: str
    spec_hash: str
    rabbits: list[Rabbit]
    answers: dict[tuple[str, str, int], GateAnswer]
    baseline_answers: dict[tuple[str, int], GateAnswer]
    worktree_paths: list[str]
    planted_count: int
    started_at: str
    ended_at: str
    commands: list[list[str]]
    python_version: str
    pytest_version: str
    hypothesis_version: str
    git_version: str
    reviewer_answers_present: bool
    # rabbit_id -> why its patch could not be planted (e.g. "git apply failed: ...").
    plant_errors: dict[str, str] = field(default_factory=dict)
    # Rabbits never planted because every baseline they met was red. The
    # headcount does not expect these to be planted.
    skipped_rabbit_ids: list[str] = field(default_factory=list)
    # remote name -> ref -> sha, from ``git ls-remote`` at drill start.
    remote_snapshot: dict[str, dict[str, str]] = field(default_factory=dict)

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _require(d: Any, key: str, what: str) -> Any:
    if not isinstance(d, dict):
        raise ValueError(f"{what}: expected an object, got {type(d).__name__}")
    if key not in d:
        raise ValueError(f"{what}: missing required key {key!r}")
    return d[key]


def _typed(d: Any, key: str, what: str, typ: type | tuple[type, ...]) -> Any:
    value = _require(d, key, what)
    # bool is an int subclass; reject it where a number is expected.
    if isinstance(value, bool) and bool not in (typ if isinstance(typ, tuple) else (typ,)):
        raise ValueError(f"{what}: key {key!r} has wrong type bool")
    if not isinstance(value, typ):
        raise ValueError(f"{what}: key {key!r} has wrong type {type(value).__name__}")
    return value


def _str_list(d: Any, key: str, what: str) -> list[str]:
    value = _typed(d, key, what, list)
    if not all(isinstance(x, str) for x in value):
        raise ValueError(f"{what}: key {key!r} must be a list of strings")
    return list(value)


def _commands(d: Any, key: str, what: str) -> list[list[str]]:
    value = _typed(d, key, what, list)
    out: list[list[str]] = []
    for cmd in value:
        if not isinstance(cmd, list) or not all(isinstance(x, str) for x in cmd):
            raise ValueError(f"{what}: key {key!r} must be a list of lists of strings")
        out.append(list(cmd))
    return out


# ---------------------------------------------------------------------------
# Rabbit codec
# ---------------------------------------------------------------------------


def rabbit_to_dict(r: Rabbit) -> dict:
    return {
        "rabbit_id": r.rabbit_id,
        "promise_id": r.promise_id,
        "patch": r.patch,
        "patch_id": r.patch_id,
        "claim": r.claim,
        "situation": r.situation,
        "status": r.status,
    }


def rabbit_from_dict(d: dict) -> Rabbit:
    what = "rabbit"
    status = _typed(d, "status", what, str)
    if status not in _RABBIT_STATUSES:
        raise ValueError(f"{what}: invalid status {status!r}")
    patch_id = _typed(d, "patch_id", what, str)
    if not _HEX_RE.match(patch_id):
        raise ValueError(f"{what}: patch_id {patch_id!r} is not a lowercase hex string")
    claim = _typed(d, "claim", what, str)
    if "\r" in claim or "\n" in claim:
        raise ValueError(f"{what}: claim must be a single line")
    rabbit_id = _typed(d, "rabbit_id", what, str)
    if _RABBIT_ID_RE.fullmatch(rabbit_id) is None:
        raise ValueError(
            f"{what}: rabbit_id {rabbit_id!r} must match [A-Za-z0-9][A-Za-z0-9._-]{{0,127}}"
        )
    return Rabbit(
        rabbit_id=rabbit_id,
        promise_id=_typed(d, "promise_id", what, str),
        patch=_typed(d, "patch", what, str),
        patch_id=patch_id,
        claim=claim,
        situation=_typed(d, "situation", what, str),
        status=status,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# GateAnswer codec (internal)
# ---------------------------------------------------------------------------


def _seed_warning_to_dict(w: SeedWarning) -> dict:
    return {"test_id": w.test_id, "reason": w.reason}


def _seed_warning_from_dict(d: dict) -> SeedWarning:
    what = "seed warning"
    return SeedWarning(
        test_id=_typed(d, "test_id", what, str),
        reason=_typed(d, "reason", what, str),
    )


def _answer_to_dict(a: GateAnswer) -> dict:
    return {
        "verdict": a.verdict,
        "commands": [list(c) for c in a.commands],
        "exit_code": a.exit_code,
        "seed": a.seed,
        "arm": a.arm,
        "duration_seconds": a.duration_seconds,
        "tests_selected": a.tests_selected,
        "tests_executed": a.tests_executed,
        "failing_test_ids": list(a.failing_test_ids),
        "warnings": [_seed_warning_to_dict(w) for w in a.warnings],
    }


def _answer_from_dict(d: dict) -> GateAnswer:
    what = "gate answer"
    verdict = _typed(d, "verdict", what, str)
    if verdict not in _VERDICTS:
        raise ValueError(f"{what}: invalid verdict {verdict!r}")
    exit_code = _require(d, "exit_code", what)
    if exit_code is not None and (not isinstance(exit_code, int) or isinstance(exit_code, bool)):
        raise ValueError(f"{what}: key 'exit_code' must be an integer or null")
    arm = _typed(d, "arm", what, str)
    if arm not in ("examples", "full"):
        raise ValueError(f"{what}: invalid arm {arm!r}")
    warnings = _typed(d, "warnings", what, list)
    return GateAnswer(
        verdict=verdict,  # type: ignore[arg-type]
        commands=_commands(d, "commands", what),
        exit_code=exit_code,
        seed=_typed(d, "seed", what, int),
        arm=arm,  # type: ignore[arg-type]
        duration_seconds=float(_typed(d, "duration_seconds", what, (int, float))),
        tests_selected=_typed(d, "tests_selected", what, int),
        tests_executed=_typed(d, "tests_executed", what, int),
        failing_test_ids=_str_list(d, "failing_test_ids", what),
        warnings=[_seed_warning_from_dict(w) for w in warnings],
    )


# ---------------------------------------------------------------------------
# DrillRecord codec
# ---------------------------------------------------------------------------


def drill_record_to_dict(dr: DrillRecord) -> dict:
    return {
        "base_commit": dr.base_commit,
        "spec_file": dr.spec_file,
        "spec_hash": dr.spec_hash,
        "rabbits": [rabbit_to_dict(r) for r in dr.rabbits],
        "answers": [
            {"rabbit_id": rid, "arm": arm, "seed": seed, "answer": _answer_to_dict(a)}
            for (rid, arm, seed), a in dr.answers.items()
        ],
        "baseline_answers": [
            {"arm": arm, "seed": seed, "answer": _answer_to_dict(a)}
            for (arm, seed), a in dr.baseline_answers.items()
        ],
        "worktree_paths": list(dr.worktree_paths),
        "planted_count": dr.planted_count,
        "started_at": dr.started_at,
        "ended_at": dr.ended_at,
        "commands": [list(c) for c in dr.commands],
        "python_version": dr.python_version,
        "pytest_version": dr.pytest_version,
        "hypothesis_version": dr.hypothesis_version,
        "git_version": dr.git_version,
        "reviewer_answers_present": dr.reviewer_answers_present,
        "plant_errors": dict(dr.plant_errors),
        "skipped_rabbit_ids": list(dr.skipped_rabbit_ids),
        "remote_snapshot": {name: dict(refs) for name, refs in dr.remote_snapshot.items()},
    }


def drill_record_from_dict(d: dict) -> DrillRecord:
    what = "drill record"
    base_commit = _typed(d, "base_commit", what, str)
    if not _SHA_RE.match(base_commit):
        raise ValueError(f"{what}: base_commit {base_commit!r} is not 40 lowercase hex characters")

    plant_errors = _typed(d, "plant_errors", what, dict)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in plant_errors.items()):
        raise ValueError(f"{what}: key 'plant_errors' must map strings to strings")

    rabbits = [rabbit_from_dict(r) for r in _typed(d, "rabbits", what, list)]

    remote_snapshot = d.get("remote_snapshot", {})
    if not isinstance(remote_snapshot, dict):
        raise ValueError(f"{what}: key 'remote_snapshot' must be an object")
    for name, refs in remote_snapshot.items():
        if (
            not isinstance(name, str)
            or not isinstance(refs, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in refs.items())
        ):
            raise ValueError(
                f"{what}: key 'remote_snapshot' must map remote names to objects of "
                "ref -> sha strings"
            )

    answers: dict[tuple[str, str, int], GateAnswer] = {}
    for entry in _typed(d, "answers", what, list):
        key = (
            _typed(entry, "rabbit_id", "answer entry", str),
            _typed(entry, "arm", "answer entry", str),
            _typed(entry, "seed", "answer entry", int),
        )
        answers[key] = _answer_from_dict(_require(entry, "answer", "answer entry"))

    baseline: dict[tuple[str, int], GateAnswer] = {}
    for entry in _typed(d, "baseline_answers", what, list):
        key2 = (
            _typed(entry, "arm", "baseline entry", str),
            _typed(entry, "seed", "baseline entry", int),
        )
        baseline[key2] = _answer_from_dict(_require(entry, "answer", "baseline entry"))

    return DrillRecord(
        base_commit=base_commit,
        spec_file=_typed(d, "spec_file", what, str),
        spec_hash=_typed(d, "spec_hash", what, str),
        rabbits=rabbits,
        answers=answers,
        baseline_answers=baseline,
        worktree_paths=_str_list(d, "worktree_paths", what),
        planted_count=_typed(d, "planted_count", what, int),
        started_at=_typed(d, "started_at", what, str),
        ended_at=_typed(d, "ended_at", what, str),
        commands=_commands(d, "commands", what),
        python_version=_typed(d, "python_version", what, str),
        pytest_version=_typed(d, "pytest_version", what, str),
        hypothesis_version=_typed(d, "hypothesis_version", what, str),
        git_version=_typed(d, "git_version", what, str),
        reviewer_answers_present=_typed(d, "reviewer_answers_present", what, bool),
        plant_errors=dict(plant_errors),
        skipped_rabbit_ids=_str_list(d, "skipped_rabbit_ids", what),
        remote_snapshot={name: dict(refs) for name, refs in remote_snapshot.items()},
    )
