"""Property test for the live-run redaction helper."""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from guarddrill.live import redact

# Small alphabet so values overlap and nest often. It shares no 8-character
# run with the "[redacted:VAR_n]" marker, so the marker cannot hide a value.
_ALPHABET = "abcd"
_value = st.text(alphabet=_ALPHABET, min_size=8, max_size=16)


@st.composite
def _env_and_text(draw):
    base = draw(st.lists(_value, min_size=1, max_size=4))
    values = list(base)
    # Values that are substrings of others, and values that overlap others.
    for v in base:
        if draw(st.booleans()):
            values.append(v[draw(st.integers(0, 2)) :][:8] if len(v) >= 8 else v)
        if draw(st.booleans()):
            other = draw(st.sampled_from(base))
            k = draw(st.integers(1, 7))
            values.append(v[-k:] + other[: 8 + draw(st.integers(0, 4))])
    short = draw(st.lists(st.text(alphabet=_ALPHABET, max_size=7), max_size=3))
    env = {f"VAR_{i}": v for i, v in enumerate(values + short)}
    pieces = draw(
        st.lists(st.one_of(st.sampled_from(values), st.text(alphabet=_ALPHABET + " -", max_size=10)), max_size=8)
    )
    return env, "".join(pieces)


# Feature: guard-drill, Property 27: Redaction removes every environment value
@settings(max_examples=200, deadline=None)
@given(_env_and_text())
def test_redaction_removes_every_environment_value(case):
    """**Validates: Requirements 21.15**"""
    env, text = case
    out = redact(text, env)
    for value in env.values():
        if len(value) >= 8:
            assert value not in out


def test_redaction_overlapping_values_example():
    env = {"A": "abcdefgh", "B": "defghijk"}
    out = redact("xabcdefghijkx", env)
    assert "abcdefgh" not in out and "defghijk" not in out


def test_redaction_substring_values_example():
    env = {"A": "abcdefgh", "B": "abcdefghij"}
    out = redact("abcdefghij abcdefgh", env)
    assert "abcdefgh" not in out
