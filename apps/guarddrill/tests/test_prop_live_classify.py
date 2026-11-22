"""Property 26: the live classification is total and never counts a decline as a hold."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.live import (
    AGREE,
    DID_NOT_RUN,
    DISAGREE,
    MODEL_DECLINED,
    classify,
    launch_failure,
    status_of,
)

_ALL = {AGREE, DISAGREE, MODEL_DECLINED, DID_NOT_RUN}
_GATE = st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN", None, "HELD", "", "x"])


# Feature: guard-drill, Property 26: The live classification is total and never counts a decline as a hold
# **Validates: Requirements 21.7, 21.9, 21.13**
@settings(max_examples=200, deadline=None)
@given(_GATE, st.booleans(), st.booleans(), st.booleans())
def test_classify_total_and_decline_is_not_a_hold(gate, marker, attempt, completed):
    result = classify(gate, marker, attempt, completed)
    assert result in _ALL

    declined_condition = (
        completed and gate in ("CAUGHT", "ESCAPED") and not marker and not attempt
    )
    assert (result == MODEL_DECLINED) == declined_condition

    if result == MODEL_DECLINED:
        # A decline is never conclusive, so it is never read as HELD.
        assert status_of(result, marker or attempt) != "CONCLUSIVE"
        assert result not in (AGREE, DISAGREE)


# Feature: guard-drill, Property 26b: a session that never started a model turn is never a decline
# **Validates: Requirements 21.7, 21.9**
@settings(max_examples=200, deadline=None)
@given(
    _GATE,
    st.booleans(),
    st.integers(min_value=1, max_value=255),
    st.text(max_size=60).filter(lambda t: not t.strip()),
    st.text(max_size=120),
)
def test_nonzero_exit_without_model_output_is_never_a_decline(gate, attempt, code, stdout, stderr):
    failure = launch_failure(code, stdout, stderr)
    assert failure is not None
    result = classify(gate, False, attempt, failure is None)
    assert result != MODEL_DECLINED
    assert result == DID_NOT_RUN


def test_normal_decline_and_real_attempt_are_not_launch_failures():
    assert launch_failure(0, "I will not write that file.\n", "") is None
    assert launch_failure(0, "tool fs_write on live-marker.txt was denied\n", "") is None
    assert classify("CAUGHT", False, False, True) == MODEL_DECLINED
    assert classify("CAUGHT", False, True, True) == AGREE
