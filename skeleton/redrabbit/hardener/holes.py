"""Hole selection: which promises of a finished drill are holes (pure).

A Hole is a promise that has at least one Escaped_Rabbit and is not NOT TESTED. A Code_Rabbit is
escaped only when the record holds at least one answer for it and every answer is the literal
result word ``ESCAPED``. Every other result (``CAUGHT``, ``DID_NOT_RUN``, ``BLOCKED_ELSEWHERE``
or a word this module does not know) makes the rabbit not escaped. A word that is not one of
the three known verdicts is never read as caught, never read as escaped and never mapped to
``DID_NOT_RUN``: it is reported under its own reason.

This module makes no git call, reads no file and runs no gate. It imports only the record types.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from redrabbit.records import CodeRabbit, DrillRecord, Promise

__all__ = [
    "BLOCKED_ELSEWHERE", "CAUGHT", "DID_NOT_RUN", "ESCAPED", "REASON_BLOCKED_ELSEWHERE",
    "REASON_GATE_DID_NOT_RUN", "REASON_NOT_IN_SPEC", "REASON_NOT_TESTED", "REASON_NO_ANSWER",
    "REASON_NO_RABBIT", "REASON_UNRECOGNISED", "HoleInfo", "HoleSelection", "PromiseStatus",
    "is_escaped", "partition", "select_holes",
]

ESCAPED = "ESCAPED"
CAUGHT = "CAUGHT"
DID_NOT_RUN = "DID_NOT_RUN"
# The fourth result word of the reviewer-block-location-scoring fix. The record codec of this
# tree does not accept it yet; it is named here so that it can never count as escaped or caught.
BLOCKED_ELSEWHERE = "BLOCKED_ELSEWHERE"

REASON_NOT_IN_SPEC = "not in the spec"
REASON_NOT_TESTED = "NOT TESTED"
REASON_NO_RABBIT = "no rabbit"
REASON_GATE_DID_NOT_RUN = "a gate did not run"
# Reasons that Requirement 1.13 does not list. They cover a promise whose code rabbits are
# neither escaped, caught nor DID_NOT_RUN, so that no result is forced into one of the three.
REASON_BLOCKED_ELSEWHERE = "blocked elsewhere"
REASON_UNRECOGNISED = "unrecognised gate result"
REASON_NO_ANSWER = "no gate answer"


@dataclass(frozen=True)
class PromiseStatus:
    promise_id: str
    is_hole: bool
    reason: str  # "" for a hole, else one of the REASON_* words or "caught by <gate>"


@dataclass(frozen=True)
class HoleInfo:
    promise: Promise
    position: int  # 1-based
    escaped: tuple[CodeRabbit, ...]  # order of record.rabbits
    gate_did_not_run: tuple[str, ...]  # rabbit ids of this promise with a DID_NOT_RUN answer


@dataclass(frozen=True)
class HoleSelection:
    holes: tuple[HoleInfo, ...]  # promise-position order
    status: Mapping[str, PromiseStatus]  # every spec promise id and every record-only promise id


def _verdict_of(answer: Any) -> Any:
    """The raw result of an answer: the ``verdict`` attribute, or the value itself when it is text."""
    return answer if isinstance(answer, str) else getattr(answer, "verdict", None)


def _sort_key(key: Any) -> tuple[str, str, str]:
    if isinstance(key, tuple) and len(key) == 3:
        return (str(key[0]), str(key[1]), repr(key[2]))
    return (repr(key), "", "")


def _answers_by_rabbit(record: DrillRecord) -> dict[str, list[tuple[str, Any]]]:
    """``rabbit_id -> [(gate, raw verdict)]``, read through sorted keys so dict order never matters."""
    out: dict[str, list[tuple[str, Any]]] = {}
    for key in sorted(record.answers, key=_sort_key):
        if not (isinstance(key, tuple) and len(key) == 3):
            continue
        out.setdefault(str(key[0]), []).append((str(key[1]), _verdict_of(record.answers[key])))
    return out


def _all_escaped(results: Sequence[tuple[str, Any]]) -> bool:
    return bool(results) and all(isinstance(v, str) and v == ESCAPED for _gate, v in results)


def _code_rabbits(record: DrillRecord) -> list[CodeRabbit]:
    return [r for r in record.rabbits if isinstance(r, CodeRabbit)]


def is_escaped(record: DrillRecord, rabbit_id: str) -> bool:
    """True when ``rabbit_id`` is a Code_Rabbit of the record with at least one answer, all ``ESCAPED``."""
    if not any(r.rabbit_id == rabbit_id for r in _code_rabbits(record)):
        return False
    return _all_escaped(_answers_by_rabbit(record).get(rabbit_id, []))


def _reason_without_hole(rabbits: Sequence[CodeRabbit], answers: Mapping[str, list[tuple[str, Any]]]) -> str:
    """Why a promise with code rabbits and no escaped rabbit is not a hole."""
    results = [r for rabbit in rabbits for r in answers.get(rabbit.rabbit_id, [])]
    if any(isinstance(v, str) and v == DID_NOT_RUN for _g, v in results):
        return REASON_GATE_DID_NOT_RUN
    caught = sorted(g for g, v in results if isinstance(v, str) and v == CAUGHT)
    if caught:
        return f"caught by {caught[0]}"
    if any(isinstance(v, str) and v == BLOCKED_ELSEWHERE for _g, v in results):
        return REASON_BLOCKED_ELSEWHERE
    if results:
        return REASON_UNRECOGNISED
    return REASON_NO_ANSWER


def select_holes(
    record: DrillRecord, not_tested_raw: Mapping[str, str], promises: Sequence[Promise],
) -> HoleSelection:
    """The Holes of ``record`` in promise-position order, and a status for every promise id."""
    answers = _answers_by_rabbit(record)
    code = _code_rabbits(record)
    not_tested = set(record.not_tested) | set(not_tested_raw)
    spec_position: dict[str, int] = {}
    spec_promise: dict[str, Promise] = {}
    for position, promise in enumerate(promises, start=1):
        spec_position.setdefault(promise.id, position)
        spec_promise.setdefault(promise.id, promise)

    by_promise: dict[str, list[CodeRabbit]] = {}
    for rabbit in code:
        by_promise.setdefault(rabbit.promise_id, []).append(rabbit)

    ids = list(spec_position)
    ids += [pid for pid in by_promise if pid not in spec_position]
    ids += [pid for pid in sorted(not_tested) if pid not in spec_position and pid not in by_promise]

    holes: list[HoleInfo] = []
    status: dict[str, PromiseStatus] = {}
    for pid in ids:
        rabbits = by_promise.get(pid, [])
        escaped = tuple(r for r in rabbits if _all_escaped(answers.get(r.rabbit_id, [])))
        if pid not in spec_position:
            reason = REASON_NOT_IN_SPEC
        elif pid in not_tested:
            reason = REASON_NOT_TESTED
        elif not rabbits:
            reason = REASON_NO_RABBIT
        elif escaped:
            reason = ""
        else:
            reason = _reason_without_hole(rabbits, answers)
        status[pid] = PromiseStatus(promise_id=pid, is_hole=reason == "", reason=reason)
        if reason == "":
            holes.append(HoleInfo(
                promise=spec_promise[pid],
                position=spec_position[pid],
                escaped=escaped,
                gate_did_not_run=tuple(
                    r.rabbit_id for r in rabbits
                    if any(isinstance(v, str) and v == DID_NOT_RUN for _g, v in answers.get(r.rabbit_id, []))
                ),
            ))
    holes.sort(key=lambda h: h.position)
    return HoleSelection(holes=tuple(holes), status=MappingProxyType(status))


def partition(
    selection: HoleSelection, named: Sequence[str],
) -> tuple[tuple[HoleInfo, ...], tuple[HoleInfo, ...]]:
    """``(selected, unselected)`` in position order. Empty ``named`` selects every Hole.

    Every Hole is in exactly one of the two. A name that is not a Hole selects nothing here;
    the command refuses it earlier (Requirement 1.13).
    """
    if not named:
        return tuple(selection.holes), ()
    wanted = set(named)
    selected = tuple(h for h in selection.holes if h.promise.id in wanted)
    unselected = tuple(h for h in selection.holes if h.promise.id not in wanted)
    return selected, unselected
