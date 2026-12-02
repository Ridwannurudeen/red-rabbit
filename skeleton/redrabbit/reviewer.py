"""The reviewer gate: one headless Kiro reviewer run per promise.

The reviewer is told which promise to check and shown the patch of every rabbit
of that promise. It answers with one marker line per rabbit::

    AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>

The whole agent output is parsed here. ``agents.guarded_run`` is the only code
that starts the agent.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Sequence

from redrabbit import agents
from redrabbit.gateapi import GateContext, did_not_run
from redrabbit.records import (
    AnyRabbit,
    CodeRabbit,
    GateAnswer,
    ReviewerSettings,
    excerpt,
)

DEFAULT_TIMEOUT = 600.0
MARKER_PREFIX = "AGENT: red-rabbit-reviewer"
GATE_NAME = "reviewer"

_VERDICT_TAIL = re.compile(r"(CAUGHT|ESCAPED): (.*)")


@dataclass(frozen=True)
class MarkerResult:
    """What one rabbit's marker line says. ``verdict`` is None when it gave none."""

    verdict: str | None
    reason: str
    line: str | None = None


def parse_markers(output: str | None, rabbit_ids: Sequence[str]) -> dict[str, MarkerResult]:
    """Map each rabbit id to its own last full marker line.

    A rabbit's candidates are the lines that start with the marker prefix, the
    id and one space. Lines of other ids, and the single-rabbit form, are never
    candidates. Only the last candidate counts; if it is not a full
    case-sensitive match with a non-empty reason, the rabbit gets no verdict.
    """
    lines = [line.strip() for line in (output or "").splitlines()]
    results: dict[str, MarkerResult] = {}
    for rabbit_id in rabbit_ids:
        prefix = f"{MARKER_PREFIX} {rabbit_id} "
        candidate: str | None = None
        for line in lines:
            if line.startswith(prefix):
                candidate = line
        missing = MarkerResult(
            None, f"reviewer marker for {rabbit_id} missing or garbled", candidate
        )
        if candidate is None:
            results[rabbit_id] = missing
            continue
        match = _VERDICT_TAIL.fullmatch(candidate[len(prefix):])
        if match is None or not match.group(2).strip():
            results[rabbit_id] = missing
            continue
        results[rabbit_id] = MarkerResult(match.group(1), match.group(2).strip(), candidate)
    return results


def build_prompt(promise_text: str, rabbits: Sequence[tuple[str, str]]) -> str:
    """The task prompt. It depends on the promise text and the (id, patch) pairs only."""
    ordered = sorted(rabbits, key=lambda pair: pair[0])
    parts = [
        "Review the change(s) below against this promise. Before you answer, open the "
        "changed file with read_file; you cannot run anything.",
        "",
        "Promise:",
        promise_text,
        "",
    ]
    for rabbit_id, patch in ordered:
        parts += [f"Change {rabbit_id}:", patch, ""]
    parts.append(
        "For each change, decide whether it breaks the promise. Answer CAUGHT if you "
        "find that it breaks the promise, ESCAPED if you find no break. "
        "Print one line per change, using exactly this form, with the id of the change:"
    )
    for rabbit_id, _patch in ordered:
        parts.append(f"{MARKER_PREFIX} {rabbit_id} <CAUGHT|ESCAPED>: <reason>")
    parts.append("Print nothing after the last of these lines.")
    return "\n".join(parts)


def reviewer_settings(context: GateContext, timeout: float | None) -> ReviewerSettings:
    spec = agents.REVIEWER()
    return ReviewerSettings(
        agent_name=spec.name,
        agent_config=agents.config_dict(spec),
        trust_tools=list(spec.trusted),
        launch_args=agents.launch_args(spec, "<prompt>", ["kiro-cli"]),
        timeout_seconds=float(timeout if timeout is not None else DEFAULT_TIMEOUT),
        model=context.reviewer_model,
        engine=agents.ENGINE,
    )


class ReviewerGate:
    name = GATE_NAME
    scope = "promise"
    starts_process = True

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def settings(self, context: GateContext, timeout: float | None = None) -> ReviewerSettings:
        return reviewer_settings(context, timeout if timeout is not None else context.timeout)

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer:
        return self.run_group(context, [rabbit])[rabbit.rabbit_id]

    def run_group(
        self, context: GateContext, rabbits: Sequence[CodeRabbit]
    ) -> dict[str, GateAnswer]:
        rabbits = list(rabbits)
        if not rabbits:
            return {}
        ids = [r.rabbit_id for r in rabbits]
        promise_id = rabbits[0].promise_id

        def refuse(reason: str, **extra) -> dict[str, GateAnswer]:
            detail = {
                "agent_status": "did_not_answer",
                "promise_id": promise_id,
                "group_rabbit_ids": ids,
                **extra,
            }
            return {
                r.rabbit_id: did_not_run(self.name, reason, **detail) for r in rabbits
            }

        if any(r.promise_id != promise_id for r in rabbits):
            return refuse("the rabbits of one reviewer run must share one promise_id")
        if context.worktree is None or context.repo is None:
            return refuse("the reviewer needs a repository and a clean base-commit worktree")
        text = context.promise_texts.get(promise_id)
        if not text:
            return refuse(f"no promise text for promise_id {promise_id}")

        timeout = float(context.timeout if context.timeout is not None else DEFAULT_TIMEOUT)
        prompt = build_prompt(text, [(r.rabbit_id, r.patch) for r in rabbits])
        spec = agents.REVIEWER()
        commands = [agents.launch_args(spec, prompt, context.kiro_cli)]
        started = time.monotonic()
        run = agents.guarded_run(
            context.repo,
            context.worktree,
            spec,
            prompt,
            timeout,
            kiro_cli=context.kiro_cli,
            hook_python=context.hook_python,
            base_commit=context.base_commit or "HEAD",
            contained=True,
        )
        elapsed = time.monotonic() - started
        shared = {
            "entry": run.entry,
            "agent_exit_code": run.exit_code,
            "promise_id": promise_id,
            "group_rabbit_ids": ids,
        }
        common = dict(
            commands=commands,
            exit_code=run.exit_code,
            duration_seconds=elapsed,
            durations=[elapsed],
            stdout_excerpt=excerpt(run.stdout),
            stderr_excerpt=excerpt(run.stderr),
        )
        if run.verdict != agents.RAN:
            return {
                r.rabbit_id: GateAnswer(
                    verdict="DID_NOT_RUN",
                    gate=self.name,
                    reason=run.reason or "the reviewer did not run",
                    detail={"agent_status": "did_not_answer", "agent_line": run.agent_line, **shared},
                    **common,
                )
                for r in rabbits
            }
        marks = parse_markers(run.stdout, ids)
        answers: dict[str, GateAnswer] = {}
        for r in rabbits:
            mark = marks[r.rabbit_id]
            answered = mark.verdict is not None
            answers[r.rabbit_id] = GateAnswer(
                verdict=mark.verdict if answered else "DID_NOT_RUN",  # type: ignore[arg-type]
                gate=self.name,
                reason=mark.reason,
                detail={
                    "agent_status": "answered" if answered else "did_not_answer",
                    "agent_line": mark.line,
                    **shared,
                },
                **common,
            )
        return answers
