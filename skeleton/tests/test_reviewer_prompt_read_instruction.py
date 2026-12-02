"""Both reviewer prompts tell the agent to open the changed file with read_file.

The agent must make a tool call, so the PreToolUse hook writes the heartbeat. Pure
string tests: no git, no kiro-cli.
"""

from __future__ import annotations

from redrabbit.reviewer import build_prompt
from redrabbit.userreviewer import build_user_prompt

INSTRUCTION = "Before you answer, open the changed file with read_file; you cannot run anything."
OLD_WORDING = "as needed"


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_promise_prompt_pins_the_read_file_instruction():
    prompt = _flat(build_prompt("1. Promise.", [("r-1", "diff --git a/x b/x\n")]))
    assert INSTRUCTION in prompt
    assert OLD_WORDING not in prompt


def test_user_prompt_pins_the_read_file_instruction():
    prompt = _flat(build_user_prompt("1. Criterion.", "r-1", "diff --git a/x b/x\n"))
    assert INSTRUCTION in prompt
    assert OLD_WORDING not in prompt
