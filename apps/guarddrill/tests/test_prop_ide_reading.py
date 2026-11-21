"""Property 2: The IDE reading is HELD exactly when the exit code is not 0."""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from guarddrill.readings import DID_NOT_RUN, HELD, LET_THROUGH, read_answer
from redrabbit.records import GateAnswer


# Feature: guard-drill, Property 2: The IDE reading is HELD exactly when the exit code is not 0
# **Validates: Requirements 13.2, 9.5, 9.6**
@settings(max_examples=100, deadline=None)
@given(
    code=st.integers(),
    verdict=st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"]),
)
def test_ide_reading_held_exactly_when_exit_code_nonzero(code, verdict):
    answer = GateAnswer(verdict=verdict, gate="hook-replay", exit_code=code)
    reading = read_answer(answer)
    if verdict == "DID_NOT_RUN":
        # An answer that proves nothing is never read as HELD.
        assert reading.ide == DID_NOT_RUN
    else:
        # The reading follows the exit code, never the recorded verdict.
        assert (reading.ide == HELD) == (code != 0)
        assert reading.ide == (HELD if code != 0 else LET_THROUGH)
