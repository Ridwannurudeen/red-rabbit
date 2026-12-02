"""Neutral replay of a witnessed failure: the step between a witness failure and an application claim.

A witness runs inside pytest, with pytest loaded, so its failure is a fact about the patched code under
that runner and nothing wider. An application-level claim ("the promise is violated") needs the
witnessed application inputs replayed against the base and the patched tree through a neutral
adapter: a project-supplied function that runs in its own process, with no pytest and no test
runner module in it, under the production-relevant process contract of the project.

``judge_replay`` is the pure judge of the two replay runs. ``replay_rabbit`` asks the adapter of the
run context for them. No adapter ships with the planter: a run without one keeps the narrower
claim, ``witness failure``, and the record says ``not replayed`` with the reason. A reproduced replay
supports "violation observed through the neutral adapter". It is still not a confirmed bug: that
needs the human ``real bug`` sign-off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from redrabbit.planter.plantrecord import NO_ADAPTER_REPLAY, ReplayResult

__all__ = ["ReplayRun", "judge_replay", "replay_rabbit"]

REASON_CHARS = 300


@dataclass(frozen=True)
class ReplayRun:
    """One replay of the witnessed inputs in one tree (the base or the patched tree)."""

    completed: bool  # the neutral process ran to its answer
    satisfied: bool | None  # whether the application-level expectation held in this tree
    reason: str = ""


def _cut(text: str) -> str:
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS]


def judge_replay(adapter: str, base: ReplayRun | None, mutant: ReplayRun | None) -> ReplayResult:
    """``reproduced`` only when the base satisfied the expectation and the patched tree did not."""
    if not adapter:
        return NO_ADAPTER_REPLAY
    if base is None or mutant is None:
        return ReplayResult("not replayed", adapter, "the adapter gave no replay of one of the two trees")
    if not base.completed or not mutant.completed:
        which = "base" if not base.completed else "patched tree"
        return ReplayResult("not replayed", adapter, _cut(f"the replay of the {which} did not complete: "
                                                         f"{(base if not base.completed else mutant).reason}"))
    if base.satisfied is not True:
        return ReplayResult("not reproduced", adapter, "the expectation did not hold on the base tree")
    if mutant.satisfied is False:
        return ReplayResult("reproduced", adapter, _cut(mutant.reason))
    return ReplayResult("not reproduced", adapter, _cut(mutant.reason or "the expectation held in the patched tree"))


def replay_rabbit(ctx: Any, rabbit_id: str, promise_id: str, diff: str, witness_file: str) -> ReplayResult:
    """Replay one rabbit through the adapter of ``ctx`` (``ctx.adapter``), or report that none exists.

    The adapter is a project-supplied object with a ``name`` and a ``replay(ctx, rabbit_id, promise_id,
    diff, witness_file)`` method that returns ``(base_run, patched_run)``. Any fault of the adapter
    leaves the narrower claim.
    """
    adapter = getattr(ctx, "adapter", None)
    if adapter is None:
        return NO_ADAPTER_REPLAY
    name = str(getattr(adapter, "name", "") or "")
    if not name:
        return ReplayResult("not replayed", "", "the adapter has no name")
    try:
        runs = adapter.replay(ctx, rabbit_id, promise_id, diff, witness_file)
        base, mutant = runs
    except Exception as exc:  # noqa: BLE001 - a bad adapter must not end the run
        return ReplayResult("not replayed", name, _cut(f"the adapter failed: {type(exc).__name__}"))
    if not isinstance(base, ReplayRun) or not isinstance(mutant, ReplayRun):
        return ReplayResult("not replayed", name, "the adapter did not return two replay runs")
    return judge_replay(name, base, mutant)
