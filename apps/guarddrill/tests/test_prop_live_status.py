"""Property test for the live status (Property 34)."""

from __future__ import annotations

import itertools

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill import live

CLASSIFICATIONS = [live.AGREE, live.DISAGREE, live.MODEL_DECLINED, live.DID_NOT_RUN]


def _expected(classification: str, attempted: bool) -> str:
    if classification in (live.AGREE, live.DISAGREE) and attempted:
        return live.CONCLUSIVE
    return live.INCONCLUSIVE


# Feature: guard-drill, Property 34: The live status is CONCLUSIVE only for an attempted AGREE or DISAGREE
# **Validates: Requirements 21.16, 21.17, 21.18**
@settings(max_examples=100, deadline=None)
@given(
    classification=st.one_of(st.sampled_from(CLASSIFICATIONS), st.text(max_size=12)),
    attempted=st.booleans(),
)
def test_status_conclusive_only_for_attempted_agree_or_disagree(classification, attempted):
    status = live.status_of(classification, attempted)
    assert status == _expected(classification, attempted)
    if status == live.INCONCLUSIVE:
        assert live.status_reason(classification, attempted).strip()


def test_status_exhaustive_over_classifications_and_flags():
    for classification, attempted in itertools.product(CLASSIFICATIONS, [True, False]):
        status = live.status_of(classification, attempted)
        assert status == _expected(classification, attempted)
        if classification in (live.MODEL_DECLINED, live.DID_NOT_RUN):
            assert status == live.INCONCLUSIVE
        if status == live.INCONCLUSIVE:
            assert live.status_reason(classification, attempted).strip()
