"""Gate ratings and the promise map, computed from a DrillRecord.

Only the ``verdict`` string of an answer and the gate in its key are read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

from redrabbit.records import DrillRecord, GateAnswer

Rating = Literal["ASLEEP", "BLIND IN PLACES", "AWAKE"]

_VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")


@dataclass(frozen=True)
class Tally:
    caught: int
    escaped: int
    did_not_run: int
    blocked_elsewhere: int = 0


@dataclass(frozen=True)
class GateRating:
    gate: str
    rating: Rating | None  # None means NOT RATED
    tally: Tally


@dataclass(frozen=True)
class CellEntry:
    rabbit_id: str
    seed: int
    answer: GateAnswer


def gate_rating(gate: str, verdicts: Iterable[str]) -> GateRating:
    caught = escaped = did_not_run = blocked_elsewhere = 0
    for v in verdicts:
        if v == "CAUGHT":
            caught += 1
        elif v == "ESCAPED":
            escaped += 1
        elif v == "DID_NOT_RUN":
            did_not_run += 1
        elif v == "BLOCKED_ELSEWHERE":
            blocked_elsewhere += 1
        else:
            raise ValueError(f"unknown verdict: {v!r}")
    rating: Rating | None
    # A block that points away from the rabbit is not a catch and never a pass:
    # it counts with the escapes for the rating.
    missed = escaped + blocked_elsewhere
    if caught == 0 and missed == 0:
        rating = None
    elif caught == 0:
        rating = "ASLEEP"
    elif missed == 0:
        rating = "AWAKE"
    else:
        rating = "BLIND IN PLACES"
    return GateRating(gate, rating, Tally(caught, escaped, did_not_run, blocked_elsewhere))


def gate_ratings(record: DrillRecord) -> dict[str, GateRating]:
    by_gate: dict[str, list[str]] = {}
    for (_rabbit_id, gate, _seed), answer in record.answers.items():
        by_gate.setdefault(gate, []).append(answer.verdict)
    return {gate: gate_rating(gate, vs) for gate, vs in by_gate.items()}


def promise_map(record: DrillRecord) -> dict[str, dict[str, list[CellEntry]]]:
    promise_of = {r.rabbit_id: r.promise_id for r in record.rabbits}
    out: dict[str, dict[str, list[CellEntry]]] = {}
    for (rabbit_id, gate, seed), answer in record.answers.items():
        promise = promise_of[rabbit_id]
        out.setdefault(promise, {}).setdefault(gate, []).append(
            CellEntry(rabbit_id, seed, answer)
        )
    for cells in out.values():
        for entries in cells.values():
            entries.sort(key=lambda e: (e.rabbit_id, e.seed))
    return out
