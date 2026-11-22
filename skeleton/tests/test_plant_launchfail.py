"""Launch-failure classifier."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.launchfail import launch_failure


def test_agent_not_found() -> None:
    out = launch_failure(1, "", "Error: agent 'x' not found")
    assert out and "not found" in out and out.endswith("(exit code 1)")


def test_login_error() -> None:
    out = launch_failure(1, "", "You are not logged in, please login")
    assert out and "exit code 1" in out


def test_unknown_option() -> None:
    out = launch_failure(2, "", "error: unknown option '--foo'")
    assert out and "unknown option" in out


def test_no_stdout() -> None:
    out = launch_failure(1, "", "")
    assert out and out.endswith("(exit code 1, no model output)")


def test_zero_exit_with_error_line_and_no_output() -> None:
    out = launch_failure(0, "", "Error: something broke")
    assert out and out.endswith("(exit code 0, no model output)")


def test_session_with_model_text_is_not_a_failure() -> None:
    assert launch_failure(0, "Hello, I did the work.", "Error: noise") is None
    assert launch_failure(1, "Model said things", "") is None
    assert launch_failure(None, "", "Error: x") is None


def test_quoted_line_at_most_300_chars_and_ends_with_exit_code() -> None:
    out = launch_failure(3, "", "Error: " + "x" * 1000)
    assert out is not None
    assert out == out[:300] + " (exit code 3, no model output)"
    assert len(out.split(" (exit code")[0]) <= 300


# Feature: planter, Property 16: A launch failure is never read as a model decision
# **Validates: Requirements 4.3, 16.13**
@settings(max_examples=100, deadline=None)
@given(st.one_of(st.none(), st.integers(-5, 300)), st.text(max_size=400), st.text(max_size=400))
def test_property_launch_failure_total(code: int | None, out: str, err: str) -> None:
    result = launch_failure(code, out, err)
    if result is not None:
        assert code is not None
        head = result.rsplit(" (exit code", 1)[0]
        assert len(head) <= 300
        assert f"exit code {code}" in result
    if code is not None and code != 0 and not out.strip():
        assert result is not None
    if code == 0 and out.strip():
        assert result is None
