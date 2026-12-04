"""The harden record codec: dataclasses, ``dumps``, ``loads``, ``load_file`` and ``validate`` (tasks 4.1, 4.12).

``harden-record.json`` (version 2) is UTF-8, no BOM, LF, ``json.dumps(indent=2)`` plus a final newline
with a fixed key order, so ``dumps(loads(dumps(r))) == dumps(r)`` (Req 16.6, 16.8).

The loader fails closed. Every refusal is a ``RecordError`` whose message starts with the dotted
path of the key at fault (``promises[0].isolation.worktrees[1].required: missing key``). It
refuses, besides the rules of Req 16.7 and design Property 13:

* a record larger than ``MAX_RECORD_BYTES`` (the file is never read past that limit),
* text that is not valid JSON, JSON nested too deep for the parser, a duplicate object key,
  ``NaN`` or an infinity, and an integer outside 64 bits,
* an unknown key anywhere (every object of the format has a fixed key list), a missing key, a
  wrong type (a ``bool`` is never an integer),
* a list or a text that is longer than the format allows.

A record that the loader rejects is never printed as CLOSED. ``validate`` is the only place that
decides what a valid record is, and ``dumps`` runs it too, so a record that cannot be loaded back
cannot be written.

Uses the pure judge record types and loads without git or a gate.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .collection import OUTCOMES, PHASES, JudgeItem, JudgeRecord
from .gateruns import GateRunRecord

__all__ = [
    "MAX_RECORD_BYTES", "PER_ID_FORM", "RecordError", "HardenRecord", "PromiseEntry",
    "IsolationEntry", "WorktreeEntry", "ProofIsolationEntry", "dumps", "loads", "load_file",
    "validate", "to_dict", "gate_run_from_dict",
]

VERSION = "2"
MAX_RECORD_BYTES = 16 * 1024 * 1024
PER_ID_FORM = "each sealed id, each round, each arm that selects it"

_MAX_INT = 2**63 - 1
_MAX_LIST = 100_000
_MAX_PROMISES = 10_000
_MAX_KEY = 4096
_MAX_EXCERPT = 2000
_MAX_DELETED_PATHS = 200
_MAX_GUARD_LINES = 5
_MAX_GUARD_LINE = 300

STATES = ("CLOSED", "NOT CLOSED", "NOT RUN")
PROOFS = ("base", "escape", "fresh", "collateral")
FAILING_ORDER = ("hardener session", "attempt check", "base", "escape", "fresh", "collateral")
PROOF_RESULTS = ("passed", "failed", "did not run")
CAUSES = ("", "cascade", "unavailable", "isolation", "error")
ARMS = ("examples", "full")
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")
PER_ID_ANSWERS = ("executed", "not executed", "caught", "no evidence")
ROLES = ("agent", "base", "escape", "fresh", "collateral", "apply-check")
REQUIRED_ROLES = ("base", "escape", "fresh", "collateral")
ISO_RESULTS = ("enforced", "denied", "unavailable", "compromised", "not required")
HEADCOUNT_RESULTS = ("passed", "failed", "not run")
SCRATCH_PATTERN = "scratch"
ROUNDS = (0, 1, 2)

_ROLE_TO_FAILING = {"agent": 0, "apply-check": 1, "base": 2, "escape": 3, "fresh": 4, "collateral": 5}
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")


class RecordError(ValueError):
    """The record is not a valid harden record. The message names the key."""


# ---------------------------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ProofIsolationEntry:
    mechanism: str | None
    platform: str
    result: str
    reason: str
    self_test: str
    readable_forbidden_paths: list[str]
    writable_paths: list[str]
    canary_result: str


@dataclass(frozen=True)
class WorktreeEntry:
    role: str
    required: bool  # top level; proof_isolation has no such key
    path: str
    deleted_count: int
    deleted_paths: list[str]
    leak_scan: str
    isolation_notes: str
    proof_isolation: ProofIsolationEntry


@dataclass(frozen=True)
class IsolationEntry:
    worktrees: list[WorktreeEntry]


@dataclass(frozen=True)
class PromiseEntry:
    promise_id: str
    promise_position: int
    selected: bool
    escaped_rabbit_ids: list[str]
    session: dict[str, Any]
    files_written: list[str]
    attempt: dict[str, Any]
    diff_path: str | None
    diff: dict[str, Any] | None
    proofs: dict[str, Any]
    fresh_rabbits: list[dict[str, Any]]
    guard_refusals: dict[str, Any]
    isolation: IsolationEntry
    state: str
    failing_proof: str | None
    reason: str


@dataclass(frozen=True)
class HardenRecord:
    version: str
    repo: str
    base_commit: str
    spec_folder: str
    record_file: str
    record_sha256: str
    planter_out: str
    fresh_requested: int
    tests_path: str | None
    started_at: str
    ended_at: str
    kiro_cli_prefix: list[str]
    sessions_started: dict[str, int]
    usage: dict[str, Any]
    headcount: dict[str, Any]
    escapes: list[str]
    isolation_notes: str
    stopped: str | None
    promises: list[PromiseEntry] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# Field checkers. Each takes (value, path) and returns the normalised value or raises.
# ---------------------------------------------------------------------------------------------

Check = Callable[[Any, str], Any]


def _fail(path: str, message: str) -> Any:
    raise RecordError(f"{path or '<record>'}: {message}")


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _str(value: Any, path: str) -> str:
    if not isinstance(value, str):
        _fail(path, f"wrong type, expected text, got {type(value).__name__}")
    return value


def _int_in(low: int, high: int = _MAX_INT) -> Check:
    def check(value: Any, path: str) -> int:
        if type(value) is not int:
            _fail(path, f"wrong type, expected an integer, got {type(value).__name__}")
        if not low <= value <= high:
            _fail(path, f"integer out of range {low}..{high}")
        return value
    return check


_int = _int_in(-_MAX_INT)
_nat = _int_in(0)


def _bool(value: Any, path: str) -> bool:
    if type(value) is not bool:
        _fail(path, f"wrong type, expected true or false, got {type(value).__name__}")
    return value


def _num(value: Any, path: str) -> int | float:
    if type(value) is int:
        return _int(value, path)
    if type(value) is float:
        if not math.isfinite(value) or abs(value) > 1e18:
            _fail(path, "number is not finite or too large")
        return value
    return _fail(path, f"wrong type, expected a number, got {type(value).__name__}")


def _opt(inner: Check) -> Check:
    def check(value: Any, path: str) -> Any:
        return None if value is None else inner(value, path)
    return check


def _lit(*allowed: str) -> Check:
    def check(value: Any, path: str) -> str:
        if not isinstance(value, str):
            _fail(path, f"wrong type, expected text, got {type(value).__name__}")
        if value not in allowed:
            _fail(path, f"must be one of {', '.join(allowed)}")
        return value
    return check


def _hex(pattern: re.Pattern[str], what: str) -> Check:
    def check(value: Any, path: str) -> str:
        text = _str(value, path)
        if not pattern.match(text):
            _fail(path, f"must be {what}")
        return text
    return check


def _list(inner: Check, limit: int = _MAX_LIST) -> Check:
    def check(value: Any, path: str) -> list[Any]:
        if not isinstance(value, (list, tuple)):
            _fail(path, f"wrong type, expected a list, got {type(value).__name__}")
        if len(value) > limit:
            _fail(path, f"list longer than {limit}")
        return [inner(item, f"{path}[{i}]") for i, item in enumerate(value)]
    return check


def _strs(limit: int = _MAX_LIST) -> Check:
    return _list(_str, limit)


def _map(inner: Check) -> Check:
    def check(value: Any, path: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            _fail(path, f"wrong type, expected an object, got {type(value).__name__}")
        if len(value) > _MAX_LIST:
            _fail(path, "object has too many keys")
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > _MAX_KEY:
                _fail(path, "a key is not text or is too long")
            out[key] = inner(item, _join(path, key))
        return out
    return check


def _obj(*fields: tuple[str, Check]) -> Check:
    names = {name for name, _ in fields}

    def check(value: Any, path: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            _fail(path, f"wrong type, expected an object, got {type(value).__name__}")
        for name, _ in fields:
            if name not in value:
                _fail(_join(path, name), "missing key")
        for key in value:
            if not isinstance(key, str) or key not in names:
                _fail(_join(path, str(key)[:80]), "unknown key")
        return {name: inner(value[name], _join(path, name)) for name, inner in fields}
    return check


def _utc_time(value: Any, path: str) -> str:
    text = _str(value, path)
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return _fail(path, "not an ISO 8601 time")
    if when.utcoffset() != timedelta(0):
        _fail(path, "not a UTC time")
    return text


def _rel_path(value: Any, path: str) -> str:
    text = _str(value, path)
    parts = text.replace("\\", "/").split("/")
    if (not text or text.startswith(("/", "\\")) or ".." in parts or "\x00" in text
            or re.match(r"[A-Za-z]:", text)):
        _fail(path, "must be a relative path inside the out folder")
    return text


# ---- leaf object schemas ---------------------------------------------------------------------

def _pair(first: Check, second: Check) -> Check:
    def check(value: Any, path: str) -> list[Any]:
        if not isinstance(value, (tuple, list)) or len(value) != 2:
            _fail(path, "expected a pair")
        return [first(value[0], f"{path}[0]"), second(value[1], f"{path}[1]")]
    return check


def _judge_item(line: Check) -> Check:
    return _obj(
        ("node_id", _str), ("file", _str), ("line", line), ("given", _bool),
        ("selected", _bool), ("location_agrees", _bool),
    )


_JUDGE = _obj(
    ("complete", _bool), ("items", _list(_judge_item(_int))), ("errors", _strs()), ("started", _strs()),
    ("exit_code", _opt(_int)), ("ended", _list(_int)),
    ("outcomes", _list(_pair(_str, _lit(*OUTCOMES)))),
    ("phase_errors", _list(_pair(_lit(*PHASES), _str))), ("fault", _str),
)
_RUN = _obj(
    ("arm", _lit(*ARMS)), ("seed", _nat), ("label", _str), ("verdict", _lit(*VERDICTS)),
    ("exit_code", _opt(_int)), ("tests_executed", _nat), ("failing_test_ids", _strs()),
    ("reason", _str), ("executed_test_ids", _strs()), ("selected_test_ids", _strs()),
    ("judge", _opt(_obj(("collect", _JUDGE), ("run", _JUDGE)))),
)
_PER_ID = _obj(("node_id", _str), ("arm", _lit(*ARMS)), ("seed", _nat),
               ("answer", _lit(*PER_ID_ANSWERS)), ("detail", _str), ("run", _RUN))
_CATCH = _obj(
    ("rabbit_id", _str), ("node_id", _str), ("arm", _lit(*ARMS)), ("rabbit", _PER_ID),
    ("base_before", _PER_ID), ("base_after", _PER_ID),
)
_FLOOR = _lit("above", "equal")


def _proof(*extra: tuple[str, Check]) -> Check:
    return _obj(
        ("result", _lit(*PROOF_RESULTS)), ("reason", _str), ("cause", _lit(*CAUSES)),
        ("runs", _list(_RUN)), *extra,
    )


_PROOFS = _obj(
    ("base", _proof(
        ("baseline_runs", _list(_RUN)),
        ("arm_floor", _obj(("full", _FLOOR), ("examples", _FLOOR))),
        ("added_test_ids", _strs()), ("seal", _list(_judge_item(_nat))),
        ("collect_run", _opt(_RUN)), ("per_id_runs", _list(_PER_ID)),
        ("per_id_form", _lit("", PER_ID_FORM)),
    )),
    ("escape", _proof(
        ("rabbits", _list(_obj(("rabbit_id", _str), ("passed", _bool), ("reason", _str),
                               ("runs", _list(_RUN)), ("existing_runs", _list(_RUN))))),
        ("catches", _list(_CATCH)),
    )),
    ("fresh", _proof(
        ("catches", _list(_CATCH)),
        ("not_applied", _list(_obj(("rabbit_id", _str), ("reason", _str)))),
    )),
    ("collateral", _proof(
        ("reruns", _list(_obj(("rabbit_id", _str), ("arm", _lit(*ARMS)), ("seed", _nat),
                              ("old_verdict", _lit(*VERDICTS)), ("new_verdict", _lit(*VERDICTS))))),
    )),
)


def _session_ran(value: Any, path: str) -> Any:
    if value is True or value is False:
        return value
    if isinstance(value, str) and value == "not started":
        return value
    return _fail(path, "must be true, false or \"not started\"")


_SESSION = _obj(
    ("ran", _session_ran), ("reason", _str), ("launched", _bool), ("duration_seconds", _num),
    ("launch_args", _strs()), ("prompt_sha256", _str),
    ("prompt_length", _nat), ("prompt_text", _str), ("exit_code", _opt(_int)),
    ("output_excerpt", _str),
)
_ATTEMPT = _obj(("accepted", _bool), ("reason", _str), ("paths", _strs()))
_DIFF = _obj(("sha256", _hex(_HEX64, "64 lowercase hex digits")), ("bytes", _nat), ("files", _nat))
_FRESH_RABBIT = _obj(
    ("rabbit_id", _str), ("planter_rabbit_id", _str), ("patch_id", _str), ("bug_shape", _str),
    ("quote", _str), ("diff", _str), ("accepted", _bool), ("applied", _bool),
    ("reject_stage", _str), ("runs", _list(_RUN)), ("existing_runs", _list(_RUN)),
)
_GUARD = _obj(
    ("count", _nat), ("first", _strs(_MAX_GUARD_LINES)), ("hardener", _nat), ("planter", _nat),
)
_PROOF_ISOLATION = _obj(
    ("mechanism", _opt(_str)), ("platform", _str), ("result", _lit(*ISO_RESULTS)),
    ("reason", _str), ("self_test", _str), ("readable_forbidden_paths", _strs()),
    ("writable_paths", _strs()), ("canary_result", _str),
)
_WORKTREE = _obj(
    ("role", _lit(*ROLES)), ("required", _bool), ("path", _str), ("deleted_count", _nat),
    ("deleted_paths", _strs(_MAX_DELETED_PATHS)), ("leak_scan", _str),
    ("isolation_notes", _str), ("proof_isolation", _PROOF_ISOLATION),
)
_ISOLATION = _obj(("worktrees", _list(_WORKTREE)))

_READING = _opt(_obj(
    ("text", _opt(_str)),
    ("figures", _map(_obj(("used", _num), ("total", _num)))),
    ("reason", _str),
))
_USAGE = _obj(
    ("before", _READING), ("after", _READING), ("by_name", _map(_num)),
    ("credits_used", _opt(_num)), ("reason", _str),
)
_HEADCOUNT = _obj(
    ("result", _lit(*HEADCOUNT_RESULTS)), ("planted_count", _nat),
    ("counted_back_count", _opt(_nat)), ("message", _str),
)
_SESSIONS = _obj(("hardener", _nat), ("planter", _nat), ("total", _nat))

_PROMISE = _obj(
    ("promise_id", _str), ("promise_position", _nat), ("selected", _bool),
    ("escaped_rabbit_ids", _strs()), ("session", _SESSION), ("files_written", _strs()),
    ("attempt", _ATTEMPT), ("diff_path", _opt(_rel_path)), ("diff", _opt(_DIFF)),
    ("proofs", _PROOFS), ("fresh_rabbits", _list(_FRESH_RABBIT)), ("guard_refusals", _GUARD),
    ("isolation", _ISOLATION), ("state", _lit(*STATES)),
    ("failing_proof", _opt(_lit(*FAILING_ORDER))), ("reason", _str),
)
_RECORD = _obj(
    ("version", _lit(VERSION)), ("repo", _str),
    ("base_commit", _hex(_HEX40, "40 lowercase hex digits")), ("spec_folder", _str),
    ("record_file", _str), ("record_sha256", _hex(_HEX64, "64 lowercase hex digits")),
    ("planter_out", _str), ("fresh_requested", _int_in(1, 5)), ("tests_path", _opt(_str)),
    ("started_at", _utc_time), ("ended_at", _utc_time), ("kiro_cli_prefix", _strs()),
    ("sessions_started", _SESSIONS), ("usage", _USAGE), ("headcount", _HEADCOUNT),
    ("escapes", _strs()), ("isolation_notes", _str), ("stopped", _opt(_str)),
    ("promises", _list(_PROMISE, _MAX_PROMISES)),
)


# ---------------------------------------------------------------------------------------------
# Cross-field rules
# ---------------------------------------------------------------------------------------------

# The only reasons an ``enforced`` worktree carries (``isolation._facts``): "" (Linux), and off Linux
# ``isolation.NO_OUTSIDE_COPY`` or ``isolation.OUTSIDE_COPY_NOT_ENFORCED`` (Requirement 22.13 (f)). Kept equal
# to those constants by a test; not imported, so this module stays free of the boundary code.
ENFORCED_REASONS = (
    "",
    "no-outside-copy",
    "the outside-copy guarantee is not enforced on this platform (no mask and no proved "
    "absence); the import check is a best-effort veto",
)



def _check_worktree(w: dict[str, Any], path: str) -> None:
    iso = w["proof_isolation"]
    ipath = _join(path, "proof_isolation")
    role = w["role"]
    if role in REQUIRED_ROLES and not w["required"]:
        _fail(_join(path, "required"), f"a {role} worktree runs a test, so required must be true")
    if role not in REQUIRED_ROLES and w["required"]:
        _fail(_join(path, "required"), f"a {role} worktree runs no test, so required must be false")
    if not w["required"] and iso["result"] != "not required":
        _fail(_join(ipath, "result"), "a worktree with required false must have the result not required")
    if w["required"] and iso["result"] == "not required":
        _fail(_join(ipath, "result"), "a worktree with required true cannot have the result not required")
    if iso["result"] == "not required" and iso["reason"] != "":
        _fail(_join(ipath, "reason"), "must be empty for this result")
    if iso["result"] == "enforced" and iso["reason"] not in ENFORCED_REASONS:
        _fail(_join(ipath, "reason"), "must be empty, no-outside-copy or the outside-copy note for this result")
    if iso["result"] == "enforced":
        if iso["readable_forbidden_paths"]:
            _fail(_join(ipath, "readable_forbidden_paths"), "must be empty when the result is enforced")
        if iso["writable_paths"] != [SCRATCH_PATTERN]:
            _fail(_join(ipath, "writable_paths"),
                  f"must be exactly [{SCRATCH_PATTERN!r}] when the result is enforced")
    st = iso["self_test"]
    if st not in ("passed", "not run") and not st.startswith(("failed: ", "not run: ")):
        _fail(_join(ipath, "self_test"), "must be passed, not run, 'not run: <why>' or 'failed: <what>'")
    cr = iso["canary_result"]
    if cr not in ("unchanged", "not run", "not checked", "changed") and not cr.startswith(("changed: ", "not run: ")):
        _fail(_join(ipath, "canary_result"),
              "must be unchanged, not run, 'not run: <why>', not checked, changed or 'changed: <path>'")


def _arm_floor(seal: list[dict[str, Any]]) -> dict[str, str]:
    plain = any(not item["given"] for item in seal)
    return {"full": "above", "examples": "above" if plain else "equal"}


def _check_closed(p: dict[str, Any], path: str) -> None:
    if p["session"]["ran"] is not True:
        _fail(_join(_join(path, "session"), "ran"), "a CLOSED promise needs a session that ran and succeeded")
    if not p["attempt"]["accepted"]:
        _fail(_join(_join(path, "attempt"), "accepted"), "a CLOSED promise needs an accepted attempt")
    if p["diff_path"] is None:
        _fail(_join(path, "diff_path"), "a CLOSED promise needs a proposed-tests diff")
    if not p["files_written"]:
        _fail(_join(path, "files_written"), "a CLOSED promise needs the files the hardener wrote")
    proofs = p["proofs"]
    for name in PROOFS:
        if proofs[name]["result"] != "passed":
            _fail(_join(_join(_join(path, "proofs"), name), "result"),
                  "a CLOSED promise needs all four proofs passed")
    if p["failing_proof"] is not None:
        _fail(_join(path, "failing_proof"), "must be null for a CLOSED promise")
    wts = p["isolation"]["worktrees"]
    wpath = _join(_join(path, "isolation"), "worktrees")
    for i, w in enumerate(wts):
        here = f"{wpath}[{i}]"
        if w["leak_scan"] != "clean":
            _fail(_join(here, "leak_scan"), "a CLOSED promise needs every leak scan clean")
        if w["required"]:
            iso = w["proof_isolation"]
            if iso["result"] != "enforced":
                _fail(_join(_join(here, "proof_isolation"), "result"),
                      "a required worktree of a CLOSED promise must be enforced")
            if iso["self_test"] != "passed":
                _fail(_join(_join(here, "proof_isolation"), "self_test"),
                      "a required worktree of a CLOSED promise needs the self test passed")
            if iso["canary_result"] != "unchanged":
                _fail(_join(_join(here, "proof_isolation"), "canary_result"),
                      "a required worktree of a CLOSED promise needs the canary unchanged")
    have = {w["role"] for w in wts if w["required"]}
    for role in REQUIRED_ROLES:
        if role not in have:
            _fail(wpath, f"a CLOSED promise needs a required {role} worktree")
    base = proofs["base"]
    bpath = _join(_join(path, "proofs"), "base")
    seal = base["seal"]
    if not seal:
        _fail(_join(bpath, "seal"), "a CLOSED promise needs a non-empty seal")
    ids = [item["node_id"] for item in seal]
    if len(set(ids)) != len(ids):
        _fail(_join(bpath, "seal"), "a node id appears twice")
    if base["per_id_form"] != PER_ID_FORM:
        _fail(_join(bpath, "per_id_form"), f"must be the fixed text {PER_ID_FORM!r}")
    if sorted(base["added_test_ids"]) != sorted(ids):
        _fail(_join(bpath, "added_test_ids"), "must be the node ids of the seal")
    if base["arm_floor"] != _arm_floor(seal):
        _fail(_join(bpath, "arm_floor"), "is not the floor that the seal gives")
    found: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for e in base["per_id_runs"]:
        found.setdefault((e["node_id"], e["run"]["arm"], e["run"]["seed"]), []).append(e)
    for key, entries in found.items():
        if len(entries) > 1:
            _fail(_join(bpath, "per_id_runs"),
                  f"{len(entries)} per-id runs for {key[0]!r}, arm {key[1]}, round {key[2]}; exactly one is allowed")
    for seed in ROUNDS:
        for arm in ARMS:
            for item in seal:
                if arm == "examples" and item["given"]:
                    continue
                where = f"{item['node_id']!r}, arm {arm}, round {seed}"
                entry = found.get((item["node_id"], arm, seed), [None])[0]
                if entry is None or entry["answer"] != "executed":
                    _fail(_join(bpath, "per_id_runs"), f"no executed per-id run for {where}")
                r = entry["run"]
                # proofs.py counts an executed answer only when the run verdict is exactly ESCAPED.
                if r["verdict"] != "ESCAPED" or r["exit_code"] != 0 or r["tests_executed"] < 1:
                    _fail(_join(bpath, "per_id_runs"),
                          f"the run for {where} says executed but records verdict {r['verdict']}, "
                          f"exit code {r['exit_code']}, tests executed {r['tests_executed']}")


def _isolation_failed(worktree: dict[str, Any]) -> bool:
    iso = worktree["proof_isolation"]
    return worktree["required"] and (
        iso["result"] != "enforced" or iso["self_test"] != "passed" or iso["canary_result"] != "unchanged"
    )


def _first_evident(p: dict[str, Any]) -> int | None:
    found: list[int] = []
    if p["session"]["ran"] is not True:
        found.append(0)
    if not p["attempt"]["accepted"]:
        found.append(1)
    for i, name in enumerate(PROOFS):
        if p["proofs"][name]["result"] != "passed":
            found.append(2 + i)
    have = {w["role"] for w in p["isolation"]["worktrees"] if w["required"]}
    for i, name in enumerate(PROOFS):
        if name not in have and p["proofs"][name]["result"] == "passed":
            found.append(2 + i)  # states.hole_state: a passed proof with no required worktree is not closed
    for w in p["isolation"]["worktrees"]:
        if _isolation_failed(w):
            found.append(_ROLE_TO_FAILING[w["role"]])
    return min(found) if found else None


def _shown_passed(p: dict[str, Any]) -> set[str]:
    """Labels of FAILING_ORDER that the record itself shows as passed."""
    shown: set[str] = set()
    if p["attempt"]["accepted"]:
        shown.add("attempt check")
    bad_roles = {w["role"] for w in p["isolation"]["worktrees"] if _isolation_failed(w)}
    have = {w["role"] for w in p["isolation"]["worktrees"] if w["required"]}
    bad_roles |= {name for name in PROOFS if name not in have}
    for name in PROOFS:
        if p["proofs"][name]["result"] == "passed" and name not in bad_roles:
            shown.add(name)
    return shown


def _check_session(p: dict[str, Any], path: str) -> None:
    s = p["session"]
    spath = _join(path, "session")
    if len(s["output_excerpt"]) > _MAX_EXCERPT:
        _fail(_join(spath, "output_excerpt"), f"longer than {_MAX_EXCERPT} characters")
    sha = s["prompt_sha256"]
    if sha != "" and not _HEX64.match(sha):
        _fail(_join(spath, "prompt_sha256"), "must be empty or 64 lowercase hex digits")
    text = s["prompt_text"]
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        _fail(_join(spath, "prompt_text"), "is not valid text")
    if sha == "":
        if text or s["prompt_length"]:
            _fail(_join(spath, "prompt_sha256"), "the prompt text needs its sha256")
    else:
        if hashlib.sha256(raw).hexdigest() != sha:
            _fail(_join(spath, "prompt_sha256"), "does not match prompt_text")
        if s["prompt_length"] != len(text):
            _fail(_join(spath, "prompt_length"), "does not match prompt_text")
    if text and text in s["launch_args"]:
        _fail(_join(spath, "launch_args"), "holds the prompt text; it must hold sha256:<hex>")


def _check_promise(p: dict[str, Any], path: str, vetoed: str | None = None) -> None:
    state, selected = p["state"], p["selected"]
    if vetoed is not None and state == "CLOSED":
        _fail(_join(path, "state"), f"a promise cannot be CLOSED when {vetoed}")
    _check_session(p, path)
    g = p["guard_refusals"]
    if g["count"] != g["hardener"] + g["planter"]:
        _fail(_join(_join(path, "guard_refusals"), "count"), "is not the sum of hardener and planter")
    for i, line in enumerate(g["first"]):
        if len(line) > _MAX_GUARD_LINE:
            _fail(f"{_join(_join(path, 'guard_refusals'), 'first')}[{i}]",
                  f"longer than {_MAX_GUARD_LINE} characters")
    if (p["diff_path"] is None) != (p["diff"] is None):
        _fail(_join(path, "diff"), "diff and diff_path must both be null or both be set")
    for i, w in enumerate(p["isolation"]["worktrees"]):
        _check_worktree(w, f"{_join(_join(path, 'isolation'), 'worktrees')}[{i}]")
    if not selected:
        if state != "NOT RUN":
            _fail(_join(path, "state"), "an unselected promise must be NOT RUN")
    else:
        if state == "NOT RUN":
            _fail(_join(path, "state"), "a selected promise cannot be NOT RUN")
    if state == "NOT RUN":
        if p["reason"] != "not selected":
            _fail(_join(path, "reason"), "a NOT RUN promise must have the reason 'not selected'")
        if p["failing_proof"] is not None:
            _fail(_join(path, "failing_proof"), "must be null for a NOT RUN promise")
        if p["session"]["ran"] != "not started":
            _fail(_join(_join(path, "session"), "ran"), "must be 'not started' for a NOT RUN promise")
        if p["diff_path"] is not None:
            _fail(_join(path, "diff_path"), "must be null for a NOT RUN promise")
        if p["isolation"]["worktrees"]:
            _fail(_join(_join(path, "isolation"), "worktrees"), "must be empty for a NOT RUN promise")
        if p["files_written"]:
            _fail(_join(path, "files_written"), "must be empty for a NOT RUN promise")
        if p["proofs"]["base"]["per_id_form"] != "":
            _fail(_join(_join(_join(path, "proofs"), "base"), "per_id_form"),
                  "must be empty for a NOT RUN promise")
        for name in PROOFS:
            proof = p["proofs"][name]
            if proof["runs"]:
                _fail(_join(_join(_join(path, "proofs"), name), "runs"),
                      "must be empty for a NOT RUN promise")
            if proof["result"] != "did not run":
                _fail(_join(_join(_join(path, "proofs"), name), "result"),
                      "must be 'did not run' for a NOT RUN promise")
    elif p["session"]["ran"] == "not started" and state == "CLOSED":
        _fail(_join(_join(path, "session"), "ran"), "a CLOSED promise ran a session")
    if state == "CLOSED":
        _check_closed(p, path)
    elif state == "NOT CLOSED":
        fp = p["failing_proof"]
        if fp is None:
            _fail(_join(path, "failing_proof"), "a NOT CLOSED promise needs a failing proof")
        shown = _shown_passed(p)
        if fp in shown:
            _fail(_join(path, "failing_proof"), f"names {fp!r}, which the record shows as passed")
        evident = _first_evident(p)
        if evident is not None and FAILING_ORDER.index(fp) > evident:
            _fail(_join(path, "failing_proof"),
                  f"must be the first failed proof, not later than {FAILING_ORDER[evident]!r}")


def _check_record(r: dict[str, Any]) -> None:
    s = r["sessions_started"]
    if s["total"] != s["hardener"] + s["planter"]:
        _fail("sessions_started.total", "is not the sum of hardener and planter")
    headcount = r["headcount"]
    if headcount["result"] == "passed" and headcount["counted_back_count"] != headcount["planted_count"]:
        _fail("headcount.counted_back_count", "must match planted_count for a passed headcount")
    veto: str | None = None
    if r["stopped"] is not None:
        veto = f"the run was stopped ({r['stopped']!r})"
    elif r["headcount"]["result"] != "passed":
        veto = f"the headcount result is {r['headcount']['result']!r}, not 'passed'"
    elif r["escapes"]:
        veto = "the run recorded escapes"
    seen: set[str] = set()
    last = -1
    for i, p in enumerate(r["promises"]):
        path = f"promises[{i}]"
        if p["promise_id"] in seen:
            _fail(_join(path, "promise_id"), f"repeated promise id {p['promise_id']!r}")
        seen.add(p["promise_id"])
        if p["promise_position"] <= last:
            _fail(_join(path, "promise_position"), "promises must be in strictly rising position order")
        last = p["promise_position"]
        _check_promise(p, path, veto)


# ---------------------------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------------------------


def _plain(value: Any) -> Any:
    if isinstance(value, GateRunRecord):
        run = {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)
               if f.name not in ("isolation", "judge")}
        judge = value.judge
        if judge is None:
            run["judge"] = None
        else:
            if (not isinstance(judge, tuple) or len(judge) != 2
                    or not all(isinstance(phase, JudgeRecord) for phase in judge)):
                _fail("judge", "expected collect and run JudgeRecords")
            collect, ran = judge
            run["judge"] = {"collect": _plain(collect), "run": _plain(ran)}
        return run
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def to_dict(record: HardenRecord | dict[str, Any]) -> dict[str, Any]:
    """The record as plain JSON data, in the fixed key order. Does not validate."""
    return _plain(record)


def _judge_from_dict(judge: dict[str, Any]) -> JudgeRecord:
    return JudgeRecord(
        complete=judge["complete"], items=tuple(JudgeItem(**item) for item in judge["items"]),
        errors=tuple(judge["errors"]), started=tuple(judge["started"]), exit_code=judge["exit_code"],
        ended=tuple(judge["ended"]), outcomes=tuple((a, b) for a, b in judge["outcomes"]),
        phase_errors=tuple((a, b) for a, b in judge["phase_errors"]), fault=judge["fault"],
    )


def gate_run_from_dict(run: dict[str, Any]) -> GateRunRecord:
    """Rebuild the proof input from a validated v2 gate run."""
    judge = run["judge"]
    return GateRunRecord(
        arm=run["arm"], seed=run["seed"], label=run["label"], verdict=run["verdict"],
        exit_code=run["exit_code"], tests_executed=run["tests_executed"],
        failing_test_ids=tuple(run["failing_test_ids"]), reason=run["reason"],
        executed_test_ids=tuple(run["executed_test_ids"]), selected_test_ids=tuple(run["selected_test_ids"]),
        judge=None if judge is None else (_judge_from_dict(judge["collect"]), _judge_from_dict(judge["run"])),
    )


def _build(n: dict[str, Any]) -> HardenRecord:
    promises = []
    for p in n["promises"]:
        wts = [WorktreeEntry(**{**w, "proof_isolation": ProofIsolationEntry(**w["proof_isolation"])})
               for w in p["isolation"]["worktrees"]]
        promises.append(PromiseEntry(**{**p, "isolation": IsolationEntry(worktrees=wts)}))
    return HardenRecord(**{**n, "promises": promises})


def validate(data: Any) -> HardenRecord:
    """Check a parsed record (a ``HardenRecord`` or plain JSON data) and return it normalised.

    Raises ``RecordError`` naming the key at fault. Never returns a record that fails a rule.
    """
    try:
        plain = _plain(data) if isinstance(data, HardenRecord) else data
        if isinstance(plain, dict) and plain.get("version") == "1":
            _fail("version", "this record predates v2 and must be re-exported")
        norm = _RECORD(plain, "")
        _check_record(norm)
        return _build(norm)
    except RecordError:
        raise
    except (RecursionError, TypeError, ValueError, KeyError, AttributeError) as exc:
        raise RecordError(f"<record>: malformed ({type(exc).__name__})") from None


def dumps(record: HardenRecord) -> str:
    """The record as text: ``json.dumps(indent=2)`` plus a final newline. Refuses an invalid record."""
    checked = validate(record)
    text = json.dumps(to_dict(checked), indent=2) + "\n"
    if len(text) > MAX_RECORD_BYTES:
        raise RecordError(f"<record>: text longer than {MAX_RECORD_BYTES} bytes")
    return text


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise RecordError(f"{key}: duplicate key")
        out[key] = value
    return out


def _no_constant(name: str) -> Any:
    raise RecordError(f"{name}: not a JSON number")


def loads(text: str) -> HardenRecord:
    """Parse and validate record text. Raises ``RecordError``; never anything else."""
    if not isinstance(text, str):
        raise RecordError(f"<record>: expected text, got {type(text).__name__}")
    if len(text) > MAX_RECORD_BYTES:
        raise RecordError(f"<record>: text longer than {MAX_RECORD_BYTES} characters")
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except RecordError:
        raise
    except RecursionError:
        raise RecordError("<record>: nested too deeply") from None
    except ValueError as exc:
        raise RecordError(f"<record>: not valid JSON ({type(exc).__name__})") from None
    return validate(data)


def load_file(path: str | Path) -> HardenRecord:
    """Read a record file (at most ``MAX_RECORD_BYTES``) and load it. Raises ``RecordError``."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_RECORD_BYTES + 1)
    except OSError as exc:
        raise RecordError(f"<record>: cannot read the file ({type(exc).__name__})") from None
    if len(raw) > MAX_RECORD_BYTES:
        raise RecordError(f"<record>: file longer than {MAX_RECORD_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise RecordError("<record>: not valid UTF-8") from None
    return loads(text)
