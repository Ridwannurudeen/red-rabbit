"""Property test for launcher wrapping (pure string work, no shell is ever started)."""

from __future__ import annotations

import shlex

from hypothesis import given, settings, strategies as st

from guarddrill import scratchops

# Feature: guard-drill, Property 21: Launcher wrapping splits back to launcher and original command

_FLAGS = {
    "cmd": ["cmd", "/c"],
    "powershell": ["powershell", "-NoProfile", "-Command"],
    "sh": ["sh", "-c"],
}

# Any text without a newline or a carriage return. Quotes and backslashes are drawn too.
_commands = st.text(
    alphabet=st.characters(blacklist_characters="\n\r", blacklist_categories=("Cs", "Cc")),
    max_size=60,
).filter(lambda s: s.strip() != "")


def _host_split(wrapped: str, launcher: str) -> list[str]:
    # `sh -c '...'` is POSIX quoting on every host; the Windows argv rule does not read single quotes.
    if launcher == "sh":
        return shlex.split(wrapped, posix=True)
    # cmd and powershell read their command line by the Windows argv rule on any host.
    return [v for v, _s, _e in scratchops.split_command(wrapped, windows=True)]


@settings(max_examples=100, deadline=None)
@given(command=_commands, launcher=st.sampled_from(["cmd", "powershell", "sh"]))
def test_wrapping_splits_back_to_launcher_and_command(command: str, launcher: str) -> None:
    """**Validates: Requirements 9.8**"""
    wrapped = scratchops.wrap_command(command, launcher)
    parts = _host_split(wrapped, launcher)
    flags = _FLAGS[launcher]
    assert parts[: len(flags)] == flags
    assert len(parts) == len(flags) + 1
    assert parts[-1] == command


# The same property over a small alphabet of the characters that need quoting.
_hard_commands = st.text(alphabet='\\" ^%&a', min_size=1, max_size=20).filter(lambda s: s.strip() != "")


@settings(max_examples=100, deadline=None)
@given(command=_hard_commands, launcher=st.sampled_from(["cmd", "powershell", "sh"]))
def test_wrapping_round_trips_quoting_characters(command: str, launcher: str) -> None:
    wrapped = scratchops.wrap_command(command, launcher)
    assert _host_split(wrapped, launcher) == [*_FLAGS[launcher], command]
