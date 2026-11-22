"""Tests for planter.plan and planter.states."""

from __future__ import annotations

import dataclasses

from hypothesis import given, settings, strategies as st

from redrabbit.planter.plan import Limits, PlantOutcome, PlantPlan
from redrabbit.planter.states import PromiseFacts, promise_state

CODES = {"not selected", "no witness", "witness invalid", "no rabbit bred",
         "all rabbits collateral", "did not run"}


def facts(**kw) -> PromiseFacts:
    base = dict(selected=True, witness_session="ran", witness_file_present=True,
                witness_valid=True, witness_reason="", validity_did_not_run="",
                planter_session="ran", planter_reason="", rabbits=0, collateral=0,
                other_proofed=0, unjudged=0, stopped="")
    base.update(kw)
    return PromiseFacts(**base)


def test_each_state_and_code():
    assert promise_state(facts(selected=False))[:2] == ("NOT TESTED", "not selected")
    assert promise_state(facts(stopped="removal failed"))[:2] == ("NOT TESTED", "did not run")
    assert promise_state(facts(validity_did_not_run="ContainError: x"))[2] == "ContainError: x"
    assert promise_state(facts(witness_session="did not run"))[1] == "no witness"
    assert promise_state(facts(witness_file_present=False))[1] == "no witness"
    assert promise_state(facts(witness_valid=False, witness_reason="red"))[1:] == ("witness invalid", "red")
    assert promise_state(facts(planter_session="did not run", planter_reason="boom"))[1:] == ("did not run", "boom")
    assert promise_state(facts(rabbits=1)) == ("valid rabbits", None, "")
    assert promise_state(facts(unjudged=2))[1] == "did not run"
    assert promise_state(facts(collateral=2))[1] == "all rabbits collateral"
    assert promise_state(facts(collateral=1, other_proofed=1))[1] == "no rabbit bred"
    assert promise_state(facts())[1] == "no rabbit bred"


def test_precedence():
    assert promise_state(facts(selected=False, stopped="x"))[1] == "not selected"
    assert promise_state(facts(stopped="x", validity_did_not_run="y"))[2] == "x"
    both = facts(validity_did_not_run="y", witness_session="did not run", witness_valid=False)
    assert promise_state(both)[1:] == ("did not run", "y")
    assert promise_state(facts(witness_file_present=False, witness_valid=False))[1] == "no witness"
    assert promise_state(facts(witness_valid=False, planter_session="did not run"))[1] == "witness invalid"
    assert promise_state(facts(rabbits=1, unjudged=1, collateral=1))[0] == "valid rabbits"
    assert promise_state(facts(unjudged=1, collateral=1))[1] == "did not run"


@settings(max_examples=100, deadline=None)
@given(
    selected=st.booleans(),
    ws=st.sampled_from(["not run", "ran", "did not run"]),
    present=st.booleans(), valid=st.booleans(),
    vdnr=st.sampled_from(["", "ContainError"]),
    ps=st.sampled_from(["not run", "ran", "did not run"]),
    rabbits=st.integers(0, 3), collateral=st.integers(0, 3),
    other=st.integers(0, 3), unjudged=st.integers(0, 3),
    stopped=st.sampled_from(["", "stop"]),
)
def test_state_is_total_and_valid_needs_rabbits(selected, ws, present, valid, vdnr, ps,
                                                rabbits, collateral, other, unjudged, stopped):
    # Feature: planter, Property 4: Every promise appears exactly once with a state and a reason
    # **Validates: Requirements 10.8, 10.9, 12.3, 12.4, 12.5, 12.14**
    state, code, _ = promise_state(facts(
        selected=selected, witness_session=ws, witness_file_present=present,
        witness_valid=valid, validity_did_not_run=vdnr, planter_session=ps,
        rabbits=rabbits, collateral=collateral, other_proofed=other,
        unjudged=unjudged, stopped=stopped))
    if state == "valid rabbits":
        assert rabbits >= 1 and code is None
    else:
        assert state == "NOT TESTED" and code in CODES


def test_plan_types_are_plain():
    assert Limits() == Limits(600, 300, 60)
    assert dataclasses.is_dataclass(PlantPlan) and dataclasses.is_dataclass(PlantOutcome)
    assert PlantOutcome().exit_code == 0
