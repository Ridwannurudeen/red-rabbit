"""Tests for the gate rating and the promise map."""

from __future__ import annotations

import pytest

from redrabbit.promisemap import Tally, gate_rating, gate_ratings, promise_map
from redrabbit.records import GateAnswer

from test_records import make_answer, make_drill, make_rabbit


def test_rating_examples():
    assert gate_rating("g", ["CAUGHT", "CAUGHT"]).rating == "AWAKE"
    assert gate_rating("g", ["CAUGHT", "ESCAPED"]).rating == "BLIND IN PLACES"
    assert gate_rating("g", ["ESCAPED"]).rating == "ASLEEP"
    assert gate_rating("g", []).rating is None
    assert gate_rating("g", ["DID_NOT_RUN"]).rating is None


def test_did_not_run_only_in_tally():
    r = gate_rating("g", ["CAUGHT", "DID_NOT_RUN", "DID_NOT_RUN"])
    assert r.rating == "AWAKE"
    assert r.tally == Tally(1, 0, 2)


def test_unknown_verdict_raises():
    with pytest.raises(ValueError):
        gate_rating("g", ["MAYBE"])


def _dnr(gate, detail):
    return GateAnswer(verdict="DID_NOT_RUN", gate=gate, reason="x", detail=detail)


def test_non_applicable_unsupported_and_retained_answers_are_did_not_run_only():
    dr = make_drill([make_rabbit("r1"), make_rabbit("r2", "AC-2"), make_rabbit("r3", "AC-3")])
    dr.answers.clear()
    dr.answers[("r1", "hook-replay", 0)] = make_answer(0, "hook-replay", "CAUGHT")
    dr.answers[("r2", "hook-replay", 0)] = _dnr("hook-replay", {"applicable": False})
    dr.answers[("r3", "hook-replay", 0)] = _dnr(
        "hook-replay", {"applicable": None, "matcher_matches": "unsupported:read"}
    )
    dr.answers[("r3", "examples", 0)] = _dnr(
        "examples", {"retained_live_entry": {"id": "a", "path": "/p"}}
    )
    ratings = gate_ratings(dr)
    assert ratings["hook-replay"].rating == "AWAKE"
    assert ratings["hook-replay"].tally == Tally(1, 0, 2)
    assert ratings["examples"].rating is None
    assert ratings["examples"].tally == Tally(0, 0, 1)


def test_seeds_rated_together():
    dr = make_drill(seeds=(0, 1))
    dr.answers[("r1", "examples", 1)] = make_answer(1, verdict="ESCAPED")
    assert gate_ratings(dr)["examples"].rating == "BLIND IN PLACES"


def test_promise_map_each_answer_once_and_ordered():
    shared = [make_rabbit("rb", "AC-1"), make_rabbit("ra", "AC-1"), make_rabbit("rc", "AC-2")]
    dr = make_drill(shared, seeds=(1, 0))
    dr.answers[("rc", "hook-replay", 0)] = make_answer(0, "hook-replay", "ESCAPED")
    pm = promise_map(dr)
    cells = pm["AC-1"]["examples"]
    assert [(c.rabbit_id, c.seed) for c in cells] == [("ra", 0), ("ra", 1), ("rb", 0), ("rb", 1)]
    assert [c.rabbit_id for c in pm["AC-2"]["hook-replay"]] == ["rc"]
    total = sum(len(es) for cell in pm.values() for es in cell.values())
    assert total == len(dr.answers)
