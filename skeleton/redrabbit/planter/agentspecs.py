"""Agent specs of the planter: the Witness_Agent and the Planter_Agent."""

from __future__ import annotations

import dataclasses

from redrabbit import agents
from redrabbit.agents import AgentSpec

SCRATCH_DIR = ".red-rabbit-scratch"

WITNESS_NAME = "red-rabbit-witness"

_PLACEHOLDER_PROMPT = (
    "You work only through the task prompt that you are given. You have no shell. "
    "You may write only inside the scratch folder. "
)


def witness_spec() -> AgentSpec:
    """The Witness_Agent: read and write tools, one allow rule on the scratch folder."""
    return AgentSpec(
        name=WITNESS_NAME,
        tools=("read", "write"),
        trusted=agents.TRUSTED_TOOLS,
        write_root=SCRATCH_DIR,
        description="Writes a held-out witness test for one promise.",
        prompt=_PLACEHOLDER_PROMPT + agents._closing(WITNESS_NAME),
    )


def planter_spec() -> AgentSpec:
    """The Planter_Agent: the engine planter spec with a prompt of its own."""
    base = agents.PLANTER(SCRATCH_DIR)
    return dataclasses.replace(base, prompt=_PLACEHOLDER_PROMPT + agents._closing(base.name))
