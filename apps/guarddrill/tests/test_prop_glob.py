"""Property test for glob matching against a recursive reference matcher (pure function)."""

from __future__ import annotations

from functools import lru_cache

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.binding import glob_matches

_chars = st.sampled_from(list("abAB.-_/\\\n[]()+^$|{}"))
_pattern = st.text(alphabet=st.one_of(_chars, st.sampled_from("*?")), max_size=10)
_text = st.text(alphabet=st.one_of(_chars, st.just("*"), st.just("?")), max_size=10)


def _model(pattern: str, text: str) -> bool:
    @lru_cache(maxsize=None)
    def go(i: int, j: int) -> bool:
        if i == len(pattern):
            return j == len(text)
        c = pattern[i]
        if c == "*":
            return go(i + 1, j) or (j < len(text) and go(i, j + 1))
        if j == len(text):
            return False
        if c == "?" or c == text[j]:
            return go(i + 1, j + 1)
        return False

    return go(0, 0)


# Feature: guard-drill, Property 18: Glob matching follows a model
# **Validates: Requirements 11.6**
@settings(max_examples=200, deadline=None)
@given(pattern=_pattern, text=_text)
def test_glob_matches_agrees_with_reference_model(pattern: str, text: str) -> None:
    assert glob_matches(pattern, text) == _model(pattern, text)


@settings(max_examples=100, deadline=None)
@given(text=_text)
def test_glob_matches_is_case_sensitive_and_self_matching(text: str) -> None:
    assert glob_matches("*", text)
    if text.lower() != text.upper() and "*" not in text and "?" not in text:
        assert not glob_matches(text.swapcase(), text) or text.swapcase() == text
