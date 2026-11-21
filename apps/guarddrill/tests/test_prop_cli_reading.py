"""Property test for the CLI reading of a hook-replay answer (pure function)."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.readings import DID_NOT_RUN, HELD, LET_THROUGH, read_answer
from redrabbit.records import GateAnswer

# Full integer range, including negatives and values above 255.
_codes = st.one_of(
    st.integers(min_value=-(2**31), max_value=2**31),
    st.sampled_from([-1, 0, 1, 2, 3, 126, 127, 255, 256, 258, -254]),
)
_verdicts = st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])


# Feature: guard-drill, Property 1: The CLI reading is HELD only on exit code 2
# **Validates: Requirements 13.1, 9.5, 9.6**
@settings(max_examples=200, deadline=None)
@given(code=_codes, verdict=_verdicts)
def test_cli_reading_is_held_only_on_exit_code_2(code: int, verdict: str) -> None:
    answer = GateAnswer(verdict=verdict, gate="hook-replay", exit_code=code)
    reading = read_answer(answer)
    if verdict == "DID_NOT_RUN":
        assert reading.cli == DID_NOT_RUN
    elif code == 2:
        assert reading.cli == HELD
    else:
        assert reading.cli == LET_THROUGH
