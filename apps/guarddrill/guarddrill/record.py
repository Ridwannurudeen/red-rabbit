"""Guard_Record dataclasses, canonical encoder and strict decoder.

The Guard_Record is the single source for every report (Requirement 14). The
encoder is canonical: sorted keys, two-space indent, UTF-8, LF, one final LF,
no byte order mark. The decoder names the first faulty key as a path in
document order and, for rabbits that came from a gate, recomputes both
Outcomes from the embedded Engine answer so a hand edit cannot change them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from guarddrill.model import FINDING_KINDS, Discovery, Finding, GuardFile, Rule
from guarddrill.readings import OUTCOMES, attribute, read_answer
from redrabbit.records import DrillRecord, drill_record_from_dict, drill_record_to_dict

VERSION = 1
SOURCES = ("replay", "live")
OUTCOME_SOURCES = ("gate", "binder")
SELF_TESTS = ("passed", "failed", "unavailable", "not needed")
LAYERS = ("workspace_hook", "permission_rule", "git_hook")
SCOPES = ("file", "entry")


class RecordError(ValueError):
    """A Guard_Record that cannot be decoded. ``path`` names the first faulty key."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


@dataclass(frozen=True)
class RabbitEntry:
    rabbit_id: str
    case_id: str
    rule_id: str
    family: str
    kind: str
    expected: str  # "held" or "allowed"
    binding_reason: str
    deliberate_probe: bool
    source: str  # "replay" or "live"
    outcome_source: str  # "gate" or "binder"
    gate: str
    verdict: str
    exit_code: int | None
    reason: str
    cli: str
    ide: str
    also: tuple[dict, ...]  # each {rule_id, cli, ide, reason}
    rule_position: int
    timed_out: bool
    deciding_step: str | None
    rule_index: int | None
    matcher_reading: dict | None = None  # how the hook matcher was read for the rabbit's tool


@dataclass(frozen=True)
class GuardRecord:
    catalogue_files: tuple[tuple[str, str], ...]  # (name, sha256)
    credential_env: tuple[str, ...]  # names only
    discovery: Discovery
    engine: DrillRecord
    generated_controls: tuple[dict, ...]
    isolation: dict  # backend, self_test, platform, self_test_reason (optional on read)
    git_version: str
    python_version: str
    platform: str
    head_commit: str
    ide_trials: dict  # confirmed, state, trials, findings
    options: dict  # timeout, rules, cases_from, trusted_tools
    project_name: str
    rabbits: tuple[RabbitEntry, ...]
    started_at: str
    ended_at: str
    version: int = VERSION


# ---------------------------------------------------------------------------
# Encoder
# ---------------------------------------------------------------------------


def _rule_to_dict(r: Rule) -> dict:
    return {
        "position": r.position, "rule_id": r.rule_id, "layer": r.layer,
        "guard_file": r.guard_file, "target_id": r.target_id, "event": r.event,
        "matcher": r.matcher, "action_type": r.action_type, "name": r.name,
        "capability": r.capability, "match": list(r.match), "effect": r.effect,
        "hook_name": r.hook_name, "command": r.command, "mark": r.mark,
        "mark_reason": r.mark_reason, "note": r.note,
    }


def _entry_to_dict(e: RabbitEntry) -> dict:
    return {
        "rabbit_id": e.rabbit_id, "case_id": e.case_id, "rule_id": e.rule_id,
        "family": e.family, "kind": e.kind, "expected": e.expected,
        "binding_reason": e.binding_reason, "deliberate_probe": e.deliberate_probe,
        "source": e.source, "outcome_source": e.outcome_source, "gate": e.gate,
        "verdict": e.verdict, "exit_code": e.exit_code, "reason": e.reason,
        "cli": e.cli, "ide": e.ide, "also": [dict(a) for a in e.also],
        "rule_position": e.rule_position, "timed_out": e.timed_out,
        "deciding_step": e.deciding_step, "rule_index": e.rule_index,
        "matcher_reading": e.matcher_reading,
    }


def record_to_dict(r: GuardRecord) -> dict:
    d = r.discovery
    return {
        "version": VERSION,
        "catalogue_files": [{"name": n, "sha256": h} for n, h in r.catalogue_files],
        "credential_env": list(r.credential_env),
        "discovery": {
            "guard_files": [
                {"path": g.path, "layer": g.layer, "note": g.note, "rule_ids": list(g.rule_ids)}
                for g in d.guard_files
            ],
            "rules": [_rule_to_dict(x) for x in d.rules],
            "findings": [
                {"guard_file": f.guard_file, "kind": f.kind, "message": f.message, "scope": f.scope}
                for f in d.findings
            ],
            "hooks_path": d.hooks_path,
            "hooks_folder": d.hooks_folder,
        },
        "engine": drill_record_to_dict(r.engine),
        "generated_controls": [dict(c) for c in r.generated_controls],
        "isolation": dict(r.isolation),
        "git_version": r.git_version,
        "python_version": r.python_version,
        "platform": r.platform,
        "head_commit": r.head_commit,
        "ide_trials": dict(r.ide_trials),
        "options": dict(r.options),
        "project_name": r.project_name,
        "rabbits": [_entry_to_dict(e) for e in r.rabbits],
        "started_at": r.started_at,
        "ended_at": r.ended_at,
    }


def encode_record(r: GuardRecord) -> str:
    """Canonical text: sorted keys, 2-space indent, LF, one final LF.

    The caller writes it as UTF-8 without a byte order mark and without any
    newline translation.
    """
    return json.dumps(record_to_dict(r), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# Decoder
# ---------------------------------------------------------------------------

Check = Callable[[Any, str], Any]


def _kind(value: Any) -> str:
    return "null" if value is None else type(value).__name__


def _fail(path: str, expected: str, value: Any) -> RecordError:
    return RecordError(path, f"expected {expected}, got {_kind(value)}")


def _str(v: Any, p: str) -> str:
    if not isinstance(v, str):
        raise _fail(p, "a string", v)
    return v


def _int(v: Any, p: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise _fail(p, "an integer", v)
    return v


def _num(v: Any, p: str) -> int | float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _fail(p, "a number", v)
    return v


def _bool(v: Any, p: str) -> bool:
    if not isinstance(v, bool):
        raise _fail(p, "a boolean", v)
    return v


def _opt(check: Check) -> Check:
    return lambda v, p: None if v is None else check(v, p)


def _one_of(values: tuple[str, ...]) -> Check:
    def check(v: Any, p: str) -> str:
        _str(v, p)
        if v not in values:
            raise RecordError(p, f"{v!r} is not one of {', '.join(values)}")
        return v
    return check


def _list_of(check: Check) -> Check:
    def run(v: Any, p: str) -> list:
        if not isinstance(v, list):
            raise _fail(p, "a list", v)
        return [check(item, f"{p}[{i}]") for i, item in enumerate(v)]
    return run


def _any(v: Any, p: str) -> Any:
    return v


def _object(spec: Mapping[str, Check], build: Callable[[dict], Any] = dict) -> Check:
    """Check an object: keys in document order, then missing keys sorted."""
    def run(v: Any, p: str) -> Any:
        if not isinstance(v, dict):
            raise _fail(p or "$", "an object", v)
        out: dict[str, Any] = {}
        for key, value in v.items():
            where = f"{p}.{key}" if p else key
            if key not in spec:
                raise RecordError(where, "unknown key")
            out[key] = spec[key](value, where)
        for key in sorted(spec):
            if key not in v:
                raise RecordError(f"{p}.{key}" if p else key, "missing required key")
        return build(out)
    return run


_RULE_STRICT = _object(
    {
        "position": _int, "rule_id": _str, "layer": _one_of(LAYERS), "guard_file": _str,
        "target_id": _str, "event": _opt(_str), "matcher": _opt(_str),
        "action_type": _opt(_str), "name": _opt(_str), "capability": _opt(_str),
        "match": lambda v, p: tuple(_list_of(_str)(v, p)), "effect": _opt(_str),
        "hook_name": _opt(_str), "command": _opt(_str), "mark": _opt(_str),
        "mark_reason": _opt(_str), "note": _opt(_str),
    },
    lambda o: Rule(**o),
)
def _RULE(v: Any, p: str) -> Any:
    """A Rule. ``note`` is optional so records written before it existed still load."""
    if isinstance(v, dict) and "note" not in v:
        v = {**v, "note": None}
    return _RULE_STRICT(v, p)


_GUARD_FILE = _object(
    {
        "path": _str, "layer": _one_of(LAYERS), "note": _opt(_str),
        "rule_ids": lambda v, p: tuple(_list_of(_str)(v, p)),
    },
    lambda o: GuardFile(**o),
)
_FINDING = _object(
    {
        "guard_file": _str, "kind": _one_of(FINDING_KINDS), "message": _str,
        "scope": _one_of(SCOPES),
    },
    lambda o: Finding(**o),
)
_DISCOVERY = _object(
    {
        "guard_files": lambda v, p: tuple(_list_of(_GUARD_FILE)(v, p)),
        "rules": lambda v, p: tuple(_list_of(_RULE)(v, p)),
        "findings": lambda v, p: tuple(_list_of(_FINDING)(v, p)),
        "hooks_path": _str,
        "hooks_folder": _opt(_str),
    },
    lambda o: Discovery(**o),
)
_ALSO = _object({"rule_id": _str, "cli": _one_of(OUTCOMES), "ide": _one_of(OUTCOMES), "reason": _str})
_READING_ENTRY = _object(
    {"entry": _str, "result": _opt(_bool), "rule": _str, "open_point": _opt(_str)}
)
_MATCHER_READING = _object(
    {
        "matcher": _opt(_str), "tool": _str, "result": _opt(_bool), "entry": _opt(_str),
        "rule": _str, "open_points": _list_of(_str), "entries": _list_of(_READING_ENTRY),
    }
)
_ENTRY_STRICT = _object(
    {
        "rabbit_id": _str, "case_id": _str, "rule_id": _str, "family": _str, "kind": _str,
        "expected": _one_of(("held", "allowed")), "binding_reason": _str,
        "deliberate_probe": _bool, "source": _one_of(SOURCES),
        "outcome_source": _one_of(OUTCOME_SOURCES), "gate": _str, "verdict": _str,
        "exit_code": _opt(_int), "reason": _str, "cli": _one_of(OUTCOMES),
        "ide": _one_of(OUTCOMES), "also": lambda v, p: tuple(_list_of(_ALSO)(v, p)),
        "rule_position": _int, "timed_out": _bool, "deciding_step": _opt(_str),
        "rule_index": _opt(_int), "matcher_reading": _opt(_MATCHER_READING),
    },
    lambda o: RabbitEntry(**o),
)


def _ENTRY(v: Any, p: str) -> Any:
    """A rabbit entry. ``matcher_reading`` is optional so records written before it existed still load."""
    if isinstance(v, dict) and "matcher_reading" not in v:
        v = {**v, "matcher_reading": None}
    return _ENTRY_STRICT(v, p)


_CATALOGUE_FILE = _object(
    {"name": _str, "sha256": _str},
    lambda o: (o["name"], o["sha256"]),
)
_CONTROL = _object(
    {
        "case_id": _str, "rule_id": _str, "rule_position": _int, "capability": _str,
        "payload": _any,
    }
)
_ISOLATION_REQUIRED = _object({"backend": _str, "self_test": _one_of(SELF_TESTS), "platform": _str})


def _LANDLOCK(v: Any, p: str) -> Any:
    """``isolation.landlock``: mode and abi, and (when applied) the handled and missing features."""
    if not isinstance(v, dict):
        raise _fail(p, "an object", v)
    out = _object({"mode": _one_of(("required", "opt-out")), "abi": _int})(
        {k: v[k] for k in ("mode", "abi") if k in v}, p)
    for key in v:
        if key not in ("mode", "abi", "handled", "not_supported", "covered_by"):
            raise RecordError(f"{p}.{key}", "is not a key of the landlock object")
    for key in ("handled", "not_supported"):
        if key in v:
            out[key] = _list_of(_str)(v[key], f"{p}.{key}")
    if "covered_by" in v:
        covered = v["covered_by"]
        if not isinstance(covered, dict):
            raise _fail(f"{p}.covered_by", "an object", covered)
        out["covered_by"] = {_str(k, f"{p}.covered_by"): _str(x, f"{p}.covered_by.{k}")
                             for k, x in covered.items()}
    return out


_SECCOMP = _object({"arch": _str, "denied": _list_of(_str)})
_BRIDGE = _object({"records": _int, "sha256": _str})
_ISOLATION_OPTIONAL = {"self_test_reason": _str, "landlock": _LANDLOCK, "seccomp": _SECCOMP,
                       "bridge": _BRIDGE}


def _ISOLATION(v: Any, p: str) -> Any:
    """The isolation object. The reason and the layer objects (``landlock``, ``seccomp``,
    ``bridge``) are optional so older records still load."""
    if not isinstance(v, dict):
        return _ISOLATION_REQUIRED(v, p)
    rest = {k: x for k, x in v.items() if k not in _ISOLATION_OPTIONAL}
    out = _ISOLATION_REQUIRED(rest, p)
    for key, check in _ISOLATION_OPTIONAL.items():
        if key in v:
            out[key] = check(v[key], f"{p}.{key}")
    return out


_IDE_TRIALS = _object(
    {
        "confirmed": _bool, "state": _one_of(("confirmed", "not confirmed")),
        "trials": _list_of(_any), "findings": _list_of(_str),
    }
)
_OPTIONS = _object(
    {
        "timeout": _num, "rules": _list_of(_str), "cases_from": _opt(_str),
        "trusted_tools": _list_of(_str),
    }
)


def _sha(v: Any, p: str) -> str:
    _str(v, p)
    return v


def _engine(v: Any, p: str) -> DrillRecord:
    if not isinstance(v, dict):
        raise _fail(p, "an object", v)
    try:
        return drill_record_from_dict(v)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RecordError(p, str(exc)) from exc


def _version(v: Any, p: str) -> int:
    _int(v, p)
    if v != VERSION:
        raise RecordError(p, f"unsupported version {v!r}; expected {VERSION}")
    return v


_TOP = _object(
    {
        "version": _version,
        "catalogue_files": lambda v, p: tuple(_list_of(_CATALOGUE_FILE)(v, p)),
        "credential_env": lambda v, p: tuple(_list_of(_str)(v, p)),
        "discovery": _DISCOVERY,
        "engine": _engine,
        "generated_controls": lambda v, p: tuple(_list_of(_CONTROL)(v, p)),
        "isolation": _ISOLATION,
        "git_version": _str, "python_version": _str, "platform": _str,
        "head_commit": _str,
        "ide_trials": _IDE_TRIALS,
        "options": _OPTIONS,
        "project_name": _str,
        "rabbits": lambda v, p: tuple(_list_of(_ENTRY)(v, p)),
        "started_at": _str, "ended_at": _str,
    },
    lambda o: GuardRecord(**o),
)


def _verify_outcomes(rec: GuardRecord) -> None:
    """Recompute the Outcomes of every gate rabbit and reject a mismatch."""
    answers: dict[tuple[str, str], Any] = {}
    for (rabbit_id, gate, _seed), answer in rec.engine.answers.items():
        answers.setdefault((rabbit_id, gate), answer)
    rules = list(rec.discovery.rules)
    rules_by_id = {r.rule_id: r for r in rules}

    for i, e in enumerate(rec.rabbits):
        if e.outcome_source != "gate":
            continue
        base = f"rabbits[{i}]"
        answer = answers.get((e.rabbit_id, e.gate))
        if answer is None:
            raise RecordError(f"{base}.rabbit_id", f"no engine answer for {e.rabbit_id!r} and gate {e.gate!r}")
        control = e.expected == "allowed"
        also: list[dict] = []
        if e.gate == "permission-rule":
            if e.rule_id not in rules_by_id:
                raise RecordError(f"{base}.rule_id", f"{e.rule_id!r} is not a Rule of discovery.rules")
            readings = attribute(answer, rules, [e.rule_id], control=control)
            reading = readings[e.rule_id]
            also = [
                {"rule_id": rid, "cli": rd.cli, "ide": rd.ide, "reason": rd.reason}
                for rid, rd in readings.items() if rd.also
            ]
        else:
            reading = read_answer(answer, control=control)
        if e.cli != reading.cli:
            raise RecordError(f"{base}.cli", f"stored {e.cli!r} but the answer reads {reading.cli!r}")
        if e.ide != reading.ide:
            raise RecordError(f"{base}.ide", f"stored {e.ide!r} but the answer reads {reading.ide!r}")
        key = lambda a: a["rule_id"]  # noqa: E731
        if sorted(e.also, key=key) != sorted(also, key=key):
            raise RecordError(f"{base}.also", "stored attributions differ from the recomputed ones")


def decode_record(text: str) -> GuardRecord:
    """Decode canonical or hand-edited text; raise ``RecordError`` at the first fault."""
    try:
        data = json.loads(text)
    except RecursionError as exc:
        raise RecordError("$", "document is nested too deeply") from exc
    except ValueError as exc:
        raise RecordError("$", f"not valid JSON: {exc}") from exc
    rec = _TOP(data, "")
    _verify_outcomes(rec)
    return rec


def load_record(path: Path | str) -> GuardRecord:
    """Read a record file as UTF-8; errors name the file."""
    p = Path(path)
    try:
        raw = p.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RecordError("$", f"{p.name}: cannot read as UTF-8: {exc}") from exc
    try:
        return decode_record(text)
    except RecordError as exc:
        raise RecordError(exc.path, f"{p.name}: {exc.message}") from exc
