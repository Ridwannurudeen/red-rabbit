"""Property test for launcher wrapping (pure string work, no shell is ever started)."""

from __future__ import annotations

import shlex
import sys

from hypothesis import given, settings, strategies as st

from guarddrill import scratchops
from redrabbit.hookreplay import split_command

# Feature: guard-drill, Property 21: Launcher wrapping splits back to launcher and original command

_FLAGS = {
    "cmd": ["cmd", "/c"],
    "powershell": ["powershell", "-NoProfile", "-Command"],
    "sh": ["sh", "-c"],
}

# Any text without a double quote or a newline (carriage return also excluded).
_commands = st.text(
    alphabet=st.characters(blacklist_characters='"\n\r', blacklist_categories=("Cs", "Cc")),
    max_size=60,
).filter(lambda s: s.strip() != "")


def _host_split(wrapped: str, launcher: str) -> list[str]:
    # `sh -c '...'` is POSIX quoting; the Windows argv rule does not read single quotes.
    if launcher == "sh" and sys.platform == "win32":
        return shlex.split(wrapped, posix=True)
    return split_command(wrapped)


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
