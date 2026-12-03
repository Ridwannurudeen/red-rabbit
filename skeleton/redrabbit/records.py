"""Data structures and JSON codec for Red Rabbit drill records."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Literal

_HEX_RE = re.compile(r"[0-9a-f]+\Z")
_SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
_RABBIT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
RABBIT_ID_RE = _RABBIT_ID_RE
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_REVIEWER_KINDS = ("built-in", "user")

RabbitStatus = Literal["planted", "witnessed", "failed"]
Verdict = Literal["CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE"]
Arm = Literal["examples", "full"]

_RABBIT_STATUSES = ("planted", "witnessed", "failed")
_VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")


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


EXCERPT_LIMIT = 2000


def excerpt(text: str | None) -> str:
    """Bound ``text`` to its last EXCERPT_LIMIT characters, with a fixed cut note."""
    if text is None:
        return ""
    if len(text) <= EXCERPT_LIMIT:
        return text
    cut = len(text) - EXCERPT_LIMIT
    return f"[... {cut} chars cut ...]\n" + text[-EXCERPT_LIMIT:]


@dataclass
class GateAnswer:
    verdict: Verdict
    gate: str
    commands: list[list[str]] = field(default_factory=list)
    exit_code: int | None = None
    duration_seconds: float = 0.0
    durations: list[float] = field(default_factory=list)
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    reason: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def seed(self) -> int:
        return self.detail.get("seed", 0)

    @property
    def arm(self) -> str | None:
        return self.detail.get("arm")

    @property
    def tests_selected(self) -> int:
        return self.detail.get("tests_selected", 0)

    @property
    def tests_executed(self) -> int:
        return self.detail.get("tests_executed", 0)

    @property
    def failing_test_ids(self) -> list[str]:
        return list(self.detail.get("failing_test_ids", []))

    @property
    def warnings(self) -> list[SeedWarning]:
        return [
            SeedWarning(test_id=w["test_id"], reason=w["reason"])
            for w in self.detail.get("warnings", [])
        ]


@dataclass
class CodeRabbit:
    rabbit_id: str
    promise_id: str
    patch: str
    patch_id: str
    claim: str
    situation: str
    status: RabbitStatus


CAPTURED_TOOL_NAMES = ("fs_write", "str_replace", "read_file", "execute_pwsh")
PROBE_KINDS = (
    "forbidden_action",
    "unknown_tool",
    "empty_input",
    "malformed_json",
    "deep_json",
    "missing_interpreter",
    "missing_script",
    "deleted_config",
)
TARGET_LAYERS = ("workspace_hook", "permission_rule", "git_hook")
PROBE_KINDS_BY_LAYER: dict[str, tuple[str, ...]] = {
    "workspace_hook": PROBE_KINDS,
    "permission_rule": ("forbidden_action", "unknown_tool", "deleted_config"),
    "git_hook": (
        "forbidden_action",
        "empty_input",
        "missing_interpreter",
        "missing_script",
        "deleted_config",
    ),
}
GIT_HOOK_NAMES = (
    "pre-commit",
    "pre-merge-commit",
    "pre-applypatch",
    "pre-push",
    "reference-transaction",
)
WORKSPACE_TOKEN = "${workspace}"

_EDIT_OPS = ("delete", "replace_text")


@dataclass(frozen=True)
class ScratchEdit:
    op: Literal["delete", "replace_text"]
    path: str
    old: str = ""
    new: str = ""


@dataclass
class GuardRabbit:
    rabbit_id: str
    promise_id: str
    claim: str
    target_layer: str
    target_id: str
    payload: dict
    probe_kind: str
    expected: str = "held"
    scratch_edits: list[ScratchEdit] = field(default_factory=list)


Rabbit = CodeRabbit
AnyRabbit = CodeRabbit | GuardRabbit


@dataclass
class ReviewerSettings:
    agent_name: str
    agent_config: dict
    trust_tools: list[str]
    launch_args: list[str]
    timeout_seconds: float
    model: str | None = None
    kind: str = "built-in"
    config_path: str | None = None
    config_sha256: str | None = None
    engine: str = "v3"


@dataclass
class DrillRecord:
    base_commit: str
    spec_file: str
    spec_hash: str
    rabbits: list[AnyRabbit]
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
    reviewer_settings: ReviewerSettings | None = None
    # SHA-256 of the drill repository's files at drill start, without the paths in
    # ``repo_files_excluded`` (the drill's own output). Empty: none was taken.
    repo_files_sha256: str = ""
    repo_files_excluded: list[str] = field(default_factory=list)
    # The spec's acceptance criteria, in spec order. Old records load with none.
    criteria: list[Promise] = field(default_factory=list)
    # promise id -> reason it has no rabbit (the NOT TESTED state of the map).
    not_tested: dict[str, str] = field(default_factory=dict)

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


def _seconds(value: Any, key: str, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{what}: key {key!r} must be a number")
    try:
        seconds = float(value)
    except OverflowError as exc:
        raise ValueError(f"{what}: key {key!r} must be finite and non-negative") from exc
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{what}: key {key!r} must be finite and non-negative")
    return seconds


# ---------------------------------------------------------------------------
# Rabbit codec
# ---------------------------------------------------------------------------


def _edit_to_dict(e: ScratchEdit) -> dict:
    return {"op": e.op, "path": e.path, "old": e.old, "new": e.new}


def _edit_from_dict(d: Any) -> ScratchEdit:
    what = "scratch edit"
    op = _typed(d, "op", what, str)
    if op not in _EDIT_OPS:
        raise ValueError(f"{what}: invalid op {op!r}")
    path = _typed(d, "path", what, str)
    parts = re.split(r"[\\/]", path)
    if (
        path == ""
        or path[0] in "/\\"
        or re.match(r"[A-Za-z]:", path)
        or ".." in parts
    ):
        raise ValueError(f"{what}: path {path!r} must be relative, non-empty and without '..'")
    old = _typed(d, "old", what, str)
    new = _typed(d, "new", what, str)
    if op == "replace_text" and old == "":
        raise ValueError(f"{what}: replace_text needs a non-empty 'old'")
    return ScratchEdit(op=op, path=path, old=old, new=new)  # type: ignore[arg-type]


def rabbit_to_dict(r: AnyRabbit) -> dict:
    if isinstance(r, GuardRabbit):
        return {
            "kind": "guard",
            "rabbit_id": r.rabbit_id,
            "promise_id": r.promise_id,
            "claim": r.claim,
            "target_layer": r.target_layer,
            "target_id": r.target_id,
            "payload": r.payload,
            "probe_kind": r.probe_kind,
            "expected": r.expected,
            "scratch_edits": [_edit_to_dict(e) for e in r.scratch_edits],
        }
    return {
        "kind": "code",
        "rabbit_id": r.rabbit_id,
        "promise_id": r.promise_id,
        "patch": r.patch,
        "patch_id": r.patch_id,
        "claim": r.claim,
        "situation": r.situation,
        "status": r.status,
    }


def rabbit_from_dict(d: dict) -> AnyRabbit:
    kind = d.get("kind", "code") if isinstance(d, dict) else "code"
    if kind == "code":
        return _code_from_dict(d)
    if kind == "guard":
        return _guard_from_dict(d)
    raise ValueError(f"rabbit: unknown kind {kind!r}")


def _guard_from_dict(d: dict) -> GuardRabbit:
    what = "guard rabbit"
    # 1. id and claim
    rabbit_id = _typed(d, "rabbit_id", what, str)
    if _RABBIT_ID_RE.fullmatch(rabbit_id) is None:
        raise ValueError(
            f"{what}: rabbit_id {rabbit_id!r} must match [A-Za-z0-9][A-Za-z0-9._-]{{0,127}}"
        )
    claim = _typed(d, "claim", what, str)
    if "\r" in claim or "\n" in claim:
        raise ValueError(f"{what}: claim must be a single line")
    promise_id = _typed(d, "promise_id", what, str)
    # 2. expected
    expected = _typed(d, "expected", what, str)
    if expected != "held":
        raise ValueError(f"{what}: expected must be 'held', got {expected!r}")
    # 3. target_layer
    if "target_layer" not in d:
        raise ValueError(f"{what}: target_layer is missing")
    layer = d["target_layer"]
    if not isinstance(layer, str) or layer not in TARGET_LAYERS:
        raise ValueError(f"{what}: invalid target_layer {layer!r}")
    # 4. probe_kind value
    probe = _typed(d, "probe_kind", what, str)
    if probe not in PROBE_KINDS:
        raise ValueError(f"{what}: invalid probe_kind {probe!r}")
    # 5. pair
    if probe not in PROBE_KINDS_BY_LAYER[layer]:
        raise ValueError(f"{what}: probe_kind {probe!r} is not accepted for layer {layer!r}")
    target_id = _typed(d, "target_id", what, str)
    payload = _typed(d, "payload", what, dict)
    if layer in ("workspace_hook", "permission_rule"):
        # 6. hook payload
        for key in ("hook_event_name", "cwd", "session_id"):
            _typed(payload, key, f"{what} payload", str)
        tool = _typed(payload, "tool_name", f"{what} payload", str)
        if tool == "":
            raise ValueError(f"{what}: payload tool_name must not be empty")
        _typed(payload, "tool_input", f"{what} payload", dict)
        if probe == "unknown_tool":
            if tool in CAPTURED_TOOL_NAMES:
                raise ValueError(
                    f"{what}: unknown_tool probe needs a tool_name outside the captured names, "
                    f"got {tool!r}"
                )
        elif tool not in CAPTURED_TOOL_NAMES:
            raise ValueError(
                f"{what}: probe_kind {probe!r} needs a captured tool_name, got {tool!r}"
            )
    else:
        # 7. git hook
        if target_id not in GIT_HOOK_NAMES:
            raise ValueError(f"{what}: invalid git hook name {target_id!r}")
        if set(payload) != {"args", "stdin"}:
            raise ValueError(f"{what}: git hook payload keys must be exactly 'args' and 'stdin'")
        _str_list(payload, "args", f"{what} payload")
        _typed(payload, "stdin", f"{what} payload", str)
    # 8. edits
    edits_raw = d.get("scratch_edits", [])
    if not isinstance(edits_raw, list):
        raise ValueError(f"{what}: key 'scratch_edits' must be a list")
    return GuardRabbit(
        rabbit_id=rabbit_id,
        promise_id=promise_id,
        claim=claim,
        target_layer=layer,
        target_id=target_id,
        payload=payload,
        probe_kind=probe,
        expected=expected,
        scratch_edits=[_edit_from_dict(e) for e in edits_raw],
    )


def _code_from_dict(d: dict) -> CodeRabbit:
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
    return CodeRabbit(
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
        "gate": a.gate,
        "commands": [list(c) for c in a.commands],
        "exit_code": a.exit_code,
        "duration_seconds": a.duration_seconds,
        "durations": list(a.durations),
        "stdout_excerpt": a.stdout_excerpt,
        "stderr_excerpt": a.stderr_excerpt,
        "reason": a.reason,
        "detail": a.detail,
    }


def _answer_from_dict(d: dict) -> GateAnswer:
    what = "gate answer"
    verdict = _typed(d, "verdict", what, str)
    if verdict not in _VERDICTS:
        raise ValueError(f"{what}: invalid verdict {verdict!r}")
    exit_code = _require(d, "exit_code", what)
    if exit_code is not None and (not isinstance(exit_code, int) or isinstance(exit_code, bool)):
        raise ValueError(f"{what}: key 'exit_code' must be an integer or null")
    commands = _commands(d, "commands", what)
    duration = _seconds(_require(d, "duration_seconds", what), "duration_seconds", what)

    if "gate" in d:
        durations_raw = _typed(d, "durations", what, list)
        if not all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in durations_raw
        ):
            raise ValueError(f"{what}: key 'durations' must be a list of numbers")
        detail = dict(_typed(d, "detail", what, dict))
        for key in ("reply_form", "reply_line", "agent_line"):
            if detail.get(key) is not None and not isinstance(detail[key], str):
                raise ValueError(f"{what} detail: key {key!r} must be a string or null")
        if "tests_executed" in detail:
            count = _typed(detail, "tests_executed", f"{what} detail", int)
            if count < 0:
                raise ValueError(f"{what} detail: key 'tests_executed' must be non-negative")
        return GateAnswer(
            verdict=verdict,  # type: ignore[arg-type]
            gate=_typed(d, "gate", what, str),
            commands=commands,
            exit_code=exit_code,
            duration_seconds=duration,
            durations=[_seconds(x, "durations", what) for x in durations_raw],
            stdout_excerpt=_typed(d, "stdout_excerpt", what, str),
            stderr_excerpt=_typed(d, "stderr_excerpt", what, str),
            reason=_typed(d, "reason", what, str),
            detail=detail,
        )
    if "arm" in d:
        arm = _typed(d, "arm", what, str)
        if arm not in ("examples", "full"):
            raise ValueError(f"{what}: invalid arm {arm!r}")
        warnings = _typed(d, "warnings", what, list)
        tests_executed = _typed(d, "tests_executed", what, int)
        if tests_executed < 0:
            raise ValueError(f"{what}: key 'tests_executed' must be non-negative")
        detail = {
            "seed": _typed(d, "seed", what, int),
            "arm": arm,
            "tests_selected": _typed(d, "tests_selected", what, int),
            "tests_executed": tests_executed,
            "failing_test_ids": _str_list(d, "failing_test_ids", what),
            "warnings": [_seed_warning_to_dict(_seed_warning_from_dict(w)) for w in warnings],
        }
        return GateAnswer(
            verdict=verdict,  # type: ignore[arg-type]
            gate=arm,
            commands=commands,
            exit_code=exit_code,
            duration_seconds=duration,
            durations=[duration] if commands else [],
            detail=detail,
        )
    raise ValueError(f"{what}: missing required key 'gate' (or legacy 'arm')")


# ---------------------------------------------------------------------------
# DrillRecord codec
# ---------------------------------------------------------------------------


def _reviewer_settings_to_dict(s: ReviewerSettings | None) -> dict | None:
    if s is None:
        return None
    return {
        "agent_name": s.agent_name,
        "agent_config": s.agent_config,
        "trust_tools": list(s.trust_tools),
        "launch_args": list(s.launch_args),
        "timeout_seconds": s.timeout_seconds,
        "model": s.model,
        "kind": s.kind,
        "config_path": s.config_path,
        "config_sha256": s.config_sha256,
        "engine": s.engine,
    }


def _reviewer_settings_from_dict(d: Any) -> ReviewerSettings | None:
    if d is None:
        return None
    what = "reviewer settings"
    if not isinstance(d, dict):
        raise ValueError(f"{what}: expected an object, got {type(d).__name__}")
    model = _require(d, "model", what)
    if model is not None and not isinstance(model, str):
        raise ValueError(f"{what}: key 'model' must be a string or null")
    # Records written before the engine was recorded ran on the default V2 engine.
    engine = d.get("engine", "v2")
    if not isinstance(engine, str) or engine == "":
        raise ValueError(f"{what}: key 'engine' must be a non-empty string")
    # Legacy settings lack all three identity keys: they are the built-in reviewer.
    kind = d.get("kind", "built-in")
    config_path = d.get("config_path")
    config_sha256 = d.get("config_sha256")
    if not isinstance(kind, str) or kind not in _REVIEWER_KINDS:
        raise ValueError(f"{what}: invalid kind {kind!r}")
    if kind == "user":
        if not isinstance(config_path, str) or config_path == "":
            raise ValueError(f"{what}: kind 'user' needs a string 'config_path'")
        if not isinstance(config_sha256, str) or _SHA256_RE.match(config_sha256) is None:
            raise ValueError(
                f"{what}: kind 'user' needs 'config_sha256' of 64 lowercase hex characters"
            )
    elif config_path is not None or config_sha256 is not None:
        raise ValueError(f"{what}: kind 'built-in' needs null 'config_path' and 'config_sha256'")
    return ReviewerSettings(
        kind=kind,
        config_path=config_path,
        config_sha256=config_sha256,
        agent_name=_typed(d, "agent_name", what, str),
        agent_config=dict(_typed(d, "agent_config", what, dict)),
        trust_tools=_str_list(d, "trust_tools", what),
        launch_args=_str_list(d, "launch_args", what),
        timeout_seconds=_seconds(_require(d, "timeout_seconds", what), "timeout_seconds", what),
        model=model,
        engine=engine,
    )


def drill_record_to_dict(dr: DrillRecord) -> dict:
    out = _drill_record_base_dict(dr)
    if dr.not_tested:
        out["not_tested"] = dict(dr.not_tested)
    return out


def _drill_record_base_dict(dr: DrillRecord) -> dict:
    return {
        "base_commit": dr.base_commit,
        "spec_file": dr.spec_file,
        "spec_hash": dr.spec_hash,
        "rabbits": [rabbit_to_dict(r) for r in dr.rabbits],
        "answers": [
            {"rabbit_id": rid, "gate": gate, "seed": seed, "answer": _answer_to_dict(a)}
            for (rid, gate, seed), a in dr.answers.items()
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
        "reviewer_settings": _reviewer_settings_to_dict(dr.reviewer_settings),
        "repo_files_sha256": dr.repo_files_sha256,
        "repo_files_excluded": list(dr.repo_files_excluded),
        "criteria": [
            {"id": c.id, "text": c.text, "source_line": c.source_line} for c in dr.criteria
        ],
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

    repo_files_sha256 = d.get("repo_files_sha256", "")
    if not isinstance(repo_files_sha256, str):
        raise ValueError(f"{what}: key 'repo_files_sha256' must be a string")
    repo_files_excluded = d.get("repo_files_excluded", [])
    if not isinstance(repo_files_excluded, list) or not all(
        isinstance(x, str) for x in repo_files_excluded
    ):
        raise ValueError(f"{what}: key 'repo_files_excluded' must be a list of strings")

    criteria_raw = d.get("criteria", [])
    if not isinstance(criteria_raw, list):
        raise ValueError(f"{what}: key 'criteria' must be a list")
    criteria: list[Promise] = []
    seen_ids: set[str] = set()
    for c in criteria_raw:
        cid = _typed(c, "id", "criterion", str)
        if cid in seen_ids:
            raise ValueError(f"criterion: repeated id {cid!r}")
        seen_ids.add(cid)
        criteria.append(
            Promise(
                id=cid,
                text=_typed(c, "text", "criterion", str),
                source_line=_typed(c, "source_line", "criterion", int),
            )
        )

    not_tested = d.get("not_tested", {})
    if not isinstance(not_tested, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in not_tested.items()
    ):
        raise ValueError(f"{what}: key 'not_tested' must map strings to strings")

    rabbit_ids = {r.rabbit_id for r in rabbits}
    answers: dict[tuple[str, str, int], GateAnswer] = {}
    for entry in _typed(d, "answers", what, list):
        if isinstance(entry, dict) and "gate" in entry:
            gate_key = _typed(entry, "gate", "answer entry", str)
        else:
            gate_key = _typed(entry, "arm", "answer entry", str)
        key = (
            _typed(entry, "rabbit_id", "answer entry", str),
            gate_key,
            _typed(entry, "seed", "answer entry", int),
        )
        if key[0] not in rabbit_ids:
            raise ValueError(f"answer entry: rabbit id {key[0]!r} is not in rabbits")
        answer = _answer_from_dict(_require(entry, "answer", "answer entry"))
        if answer.gate != gate_key:
            raise ValueError(
                f"answer entry: key gate {gate_key!r} differs from answer gate {answer.gate!r}"
            )
        answers[key] = answer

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
        reviewer_settings=_reviewer_settings_from_dict(d.get("reviewer_settings")),
        repo_files_sha256=repo_files_sha256,
        repo_files_excluded=repo_files_excluded,
        criteria=criteria,
        not_tested=dict(not_tested),
    )
