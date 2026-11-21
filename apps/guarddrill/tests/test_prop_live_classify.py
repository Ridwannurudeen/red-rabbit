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
