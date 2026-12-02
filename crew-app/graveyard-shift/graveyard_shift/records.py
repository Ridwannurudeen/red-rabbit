"""Read a Red Rabbit ``drill-record.json`` into per-rabbit, per-gate verdicts.

Only the fields the report needs are read. Anything else in the record is ignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import re

from .allow import Allow, default_allow, with_record_paths
from .scrub import one_line, safe_id

GATE_ORDER = ("examples", "full", "reviewer")
CAUGHT = "caught"
ESCAPED = "escaped"
DID_NOT_RUN = "did_not_run"
MAX_RECORD_BYTES = 64 * 1024 * 1024
CONTROL_PREFIX = "ctl-"
_COMMIT = re.compile(r"[0-9a-f]{4,12}")
_STARTED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?")


class RecordError(ValueError):
    """The record is missing, too large, or not shaped like a drill record."""


@dataclass(frozen=True)
class RabbitView:
    key: tuple[str, str]  # (rabbit_id, patch_id)
    rabbit_id: str
    promise_id: str
    claim: str
    counted: bool  # has at least one answer, was planted, and is not a control


@dataclass(frozen=True)
class RecordView:
    commit: str  # first 12 characters
    started_at: str
    gates: tuple[str, ...]  # gates that appear in at least one answer
    rabbits: tuple[RabbitView, ...]
    verdicts: dict  # {(key, gate): CAUGHT | ESCAPED | DID_NOT_RUN}
    not_drilled: int  # rabbits that were not planted or had no answer, controls excluded
    controls: int

    @property
    def counted(self) -> tuple[RabbitView, ...]:
        return tuple(r for r in self.rabbits if r.counted)

    def verdict(self, rabbit: RabbitView, gate: str) -> str:
        return self.verdicts.get((rabbit.key, gate), DID_NOT_RUN)


def _norm(verdict: object) -> str:
    if verdict == "CAUGHT":
        return CAUGHT
    if verdict == "ESCAPED":
        return ESCAPED
    return DID_NOT_RUN


def _merge(old: str | None, new: str) -> str:
    """Caught if any seed caught it; else escaped if any let it escape; else did not run."""
    rank = {CAUGHT: 2, ESCAPED: 1, DID_NOT_RUN: 0}
    if old is None or rank[new] > rank[old]:
        return new
    return old


def _list(raw: dict, key: str) -> list:
    value = raw.get(key)
    if not isinstance(value, list):
        raise RecordError(f"record: '{key}' is missing or not a list")
    return value


def parse_record(raw: object, allow: Allow | None = None) -> RecordView:
    """Read a record into a view. Every field the view keeps is checked against a closed grammar or
    enum; the claim is the only free text and goes through the allowlist scrubber."""
    if not isinstance(raw, dict):
        raise RecordError("record: not a JSON object")
    allow = with_record_paths(allow or default_allow(), raw)
    rabbits_raw = _list(raw, "rabbits")
    answers_raw = _list(raw, "answers")

    plant_errors = raw.get("plant_errors")
    failed = set(plant_errors) if isinstance(plant_errors, dict) else set()
    skipped_raw = raw.get("skipped_rabbit_ids")
    skipped = {s for s in skipped_raw if isinstance(s, str)} if isinstance(skipped_raw, list) else set()

    # raw rabbit id -> patch id, to pair answers with rabbits
    ids: dict[str, str] = {}
    for item in rabbits_raw:
        if isinstance(item, dict) and isinstance(item.get("rabbit_id"), str):
            patch = item.get("patch_id")
            ids[item["rabbit_id"]] = patch if isinstance(patch, str) else ""

    merged: dict[tuple[str, str], str] = {}
    gates_seen: set[str] = set()
    answered: set[str] = set()
    for ans in answers_raw:
        if not isinstance(ans, dict):
            continue
        rid, gate = ans.get("rabbit_id"), ans.get("gate")
        if not isinstance(rid, str) or rid not in ids or gate not in GATE_ORDER:
            continue
        inner = ans.get("answer")
        verdict = _norm(inner.get("verdict") if isinstance(inner, dict) else None)
        gates_seen.add(gate)
        answered.add(rid)
        slot = ((rid, ids[rid]), gate)
        merged[slot] = _merge(merged.get(slot), verdict)

    views: list[RabbitView] = []
    not_drilled = 0
    controls = 0
    seen: set[str] = set()
    for item in rabbits_raw:
        if not isinstance(item, dict) or not isinstance(item.get("rabbit_id"), str):
            continue
        rid = item["rabbit_id"]
        if rid in seen:
            continue
        seen.add(rid)
        is_control = rid.startswith(CONTROL_PREFIX)
        planted = rid not in failed and rid not in skipped and item.get("status", "planted") != "failed"
        counted = planted and rid in answered and not is_control
        if is_control:
            controls += 1
        elif not counted:
            not_drilled += 1
        claim = item.get("claim")
        views.append(
            RabbitView(
                key=(rid, ids[rid]),
                rabbit_id=safe_id(rid, "[id]", allow),
                promise_id=safe_id(item.get("promise_id"), "[none]", allow),
                # one_line cuts the claim to a bound before any pattern runs; a claim that is not a
                # string is dropped, never turned into text
                claim=one_line(claim if isinstance(claim, str) else "", 160, allow),
                counted=counted,
            )
        )

    commit = raw.get("base_commit")
    started = raw.get("started_at")
    short = commit[:12] if isinstance(commit, str) else ""
    return RecordView(
        commit=short if _COMMIT.fullmatch(short) else "unknown",
        started_at=started if isinstance(started, str) and _STARTED.fullmatch(started) else "unknown",
        gates=tuple(g for g in GATE_ORDER if g in gates_seen),
        rabbits=tuple(views),
        verdicts=merged,
        not_drilled=not_drilled,
        controls=controls,
    )


def decode_record(text: str, allow: Allow | None = None) -> RecordView:
    """Parse record text. Any JSON failure, deep nesting included, is a RecordError."""
    try:
        raw = json.loads(text)
    except RecursionError as exc:
        raise RecordError("record: JSON nested too deeply") from exc
    except ValueError as exc:
        raise RecordError("record: not valid JSON") from exc
    return parse_record(raw, allow)


def load_record(path: Path, allow: Allow | None = None) -> RecordView:
    try:
        if path.stat().st_size > MAX_RECORD_BYTES:
            raise RecordError("record: file is too large")
        with open(path, encoding="utf-8") as fh:
            text = fh.read(MAX_RECORD_BYTES + 1)
    except OSError as exc:
        raise RecordError("record: file cannot be read") from exc
    except ValueError as exc:
        raise RecordError("record: not valid JSON") from exc
    if len(text) > MAX_RECORD_BYTES:
        raise RecordError("record: file is too large")
    return decode_record(text, allow)
