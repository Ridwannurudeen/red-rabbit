"""Property 25: The IDE trial state follows the trials."""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from guarddrill.passmark import (
    BLOCKED,
    NOT_BLOCKED,
    NOT_RECORDED,
    evaluate_ide_trials,
)

_RESULTS = [BLOCKED, NOT_BLOCKED, NOT_RECORDED]


def _expected(code: int) -> str:
    return BLOCKED if code != 0 else NOT_BLOCKED


_arbitrary_trial = st.fixed_dictionaries(
    {"exit_code": st.integers(-2, 6), "ide_result": st.sampled_from(_RESULTS)}
)


@st.composite
def _near_valid_trials(draw):
    """Five distinct codes including 0, 1, 2; results mostly correct, sometimes perturbed."""
    extra = draw(st.lists(st.integers(3, 255), min_size=2, max_size=2, unique=True))
    codes = draw(st.permutations([0, 1, 2, *extra]))
    trials = []
    for code in codes:
        result = _expected(code)
        if draw(st.integers(0, 9)) == 0:
            result = draw(st.sampled_from(_RESULTS))
        trials.append({"exit_code": code, "ide_result": result})
    return trials


_trial_lists = st.one_of(
    st.lists(_arbitrary_trial, min_size=0, max_size=7),
    _near_valid_trials(),
)


# Feature: guard-drill, Property 25: The IDE trial state follows the trials
# **Validates: Requirements 20.11, 20.12, 20.13, 20.14, 13.12, 14.10**
@settings(max_examples=200, deadline=None)
@given(trials=_trial_lists)
def test_ide_trial_state_follows_the_trials(trials):
    state = evaluate_ide_trials(trials)
    codes = [t["exit_code"] for t in trials]

    expect_confirmed = (
        len(trials) == 5
        and len(set(codes)) == 5
        and {0, 1, 2} <= set(codes)
        and all(t["ide_result"] != NOT_RECORDED for t in trials)
        and all(t["ide_result"] == _expected(t["exit_code"]) for t in trials)
    )
    assert state.confirmed is expect_confirmed

    # Every recorded trial that disagrees with the reading is named by its exit code.
    disagreeing = [
        t["exit_code"]
        for t in trials
        if t["ide_result"] != NOT_RECORDED and t["ide_result"] != _expected(t["exit_code"])
    ]
    assert len(state.findings) == len(disagreeing)
    for code in disagreeing:
        assert any(f"exit code {code}:" in f for f in state.findings)
    if state.confirmed:
        assert state.findings == ()


def test_confirmed_example_and_not_confirmed_examples():
    good = [{"exit_code": c, "ide_result": _expected(c)} for c in (0, 1, 2, 3, 127)]
    assert evaluate_ide_trials(good).confirmed
    assert not evaluate_ide_trials(good[:4]).confirmed
    bad = [dict(t) for t in good]
    bad[2]["ide_result"] = NOT_BLOCKED
    state = evaluate_ide_trials(bad)
    assert not state.confirmed and any("exit code 2:" in f for f in state.findings)
