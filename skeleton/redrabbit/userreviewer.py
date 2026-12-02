"""The user reviewer gate: the team's own read-only Kiro agent reviews each rabbit.

The agent config is tracked in the Repo and read from the Base_Commit. It is
never written by Red Rabbit: ``agents.guarded_run`` runs with
``existing_config`` so the tracked file in the worktree is used as it is, after
its hash has been checked. One agent run covers one rabbit, because the
Verdict_Form carries no rabbit id.
"""

from __future__ import annotations

import hashlib
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence

from redrabbit import _guard, agents
from redrabbit.gateapi import GateContext, did_not_run
from redrabbit.inputs import InputError
from redrabbit.readonly import check_read_only
from redrabbit.records import (
    AnyRabbit,
    CodeRabbit,
    GateAnswer,
    ReviewerSettings,
    excerpt,
)
from redrabbit.blocklocation import block_hits_change
from redrabbit.replyparse import block_location, parse_reply
from redrabbit.reviewer import DEFAULT_TIMEOUT, GATE_NAME, MARKER_PREFIX

AGENTS_DIR = agents.AGENTS_DIR
MISSING_VERDICT = "reviewer verdict missing or garbled"


@dataclass(frozen=True)
class UserReviewerConfig:
    relpath: str  # ".kiro/agents/<file>", "/" separators
    config_bytes: bytes
    sha256: str
    name: str
    model: str | None
    config: dict


def _git_bytes(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd), binary=True)


def load_user_reviewer(repo: Path, base_commit: str, agent_arg: Path) -> UserReviewerConfig:
    """Load and check the user's agent config at the Base_Commit. Raises InputError."""
    repo = Path(repo)
    repo_real = repo.resolve()
    path = Path(agent_arg)
    if not path.is_absolute():
        path = repo / path
    real = path.resolve()
    try:
        rel = real.relative_to(repo_real)
    except ValueError as exc:
        raise InputError(
            f"--reviewer-agent {str(agent_arg)!r} lies outside the repo {str(repo)!r}"
        ) from exc
    relpath = rel.as_posix()
    if PurePosixPath(relpath).parent != PurePosixPath(AGENTS_DIR):
        raise InputError(
            f"--reviewer-agent {str(agent_arg)!r} is not directly inside {AGENTS_DIR}/"
        )
    tracked = _git_bytes(["ls-tree", "--name-only", base_commit, "--", relpath], repo)
    if tracked.returncode != 0 or not tracked.stdout.strip():
        raise InputError(
            f"--reviewer-agent {relpath} is not tracked at commit {base_commit[:12]}; "
            "add and commit it first"
        )
    shown = _guard.read_blob(f"{base_commit}:{relpath}", str(repo))
    if shown.returncode != 0:
        too_large = f" (larger than {_guard.MAX_BLOB_BYTES} bytes)" if b"larger than" in shown.stderr else ""
        raise InputError(
            f"--reviewer-agent {relpath} cannot be read at commit {base_commit[:12]}{too_large}"
        )
    committed = shown.stdout
    try:
        with open(real, "rb") as fh:
            working = fh.read()
    except OSError as exc:
        raise InputError(f"--reviewer-agent {relpath} cannot be read: {exc}") from exc
    if working != committed:
        raise InputError(
            f"--reviewer-agent {relpath} differs from the version at commit "
            f"{base_commit[:12]}; commit your changes first"
        )
    report = check_read_only(committed)
    if report.problems or report.name is None or report.config is None:
        listed = "; ".join(report.problems) or "unreadable config"
        raise InputError(
            f"--reviewer-agent {relpath} is not read-only: {listed}"
        )
    return UserReviewerConfig(
        relpath=relpath,
        config_bytes=committed,
        sha256=hashlib.sha256(committed).hexdigest(),
        name=report.name,
        model=report.model,
        config=report.config,
    )


def build_user_prompt(criterion_text: str, rabbit_id: str, patch: str) -> str:
    """The task prompt for one rabbit. Pure."""
    return "\n".join(
        [
            "Review the change below against this acceptance criterion. Before you answer, "
            "open the changed file with read_file; you cannot run anything.",
            "",
            "Criterion:",
            criterion_text,
            "",
            f"Change {rabbit_id}:",
            patch,
            "",
            "Decide whether the change breaks the criterion. Reply in the form your "
            "own instructions define. If they define none, print exactly this line:",
            f"{MARKER_PREFIX} {rabbit_id} <CAUGHT|ESCAPED>: <reason>",
            "Print nothing after your verdict.",
        ]
    )


class UserReviewerGate:
    name = GATE_NAME
    scope = "promise"
    starts_process = True

    def __init__(self, cfg: UserReviewerConfig) -> None:
        self.cfg = cfg

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def settings(self, context: GateContext, timeout: float | None = None) -> ReviewerSettings:
        chosen = timeout if timeout is not None else context.timeout
        return ReviewerSettings(
            agent_name=self.cfg.name,
            agent_config=self.cfg.config,
            trust_tools=["read_file"],
            launch_args=agents.launch_args(
                agents.user_spec(self.cfg.name), "<prompt>", ["kiro-cli"]
            ),
            timeout_seconds=float(chosen if chosen is not None else DEFAULT_TIMEOUT),
            model=self.cfg.model,
            kind="user",
            config_path=self.cfg.relpath,
            config_sha256=self.cfg.sha256,
            engine=agents.ENGINE,
        )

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

        def refuse(reason: str) -> dict[str, GateAnswer]:
            return {
                r.rabbit_id: did_not_run(
                    self.name,
                    reason,
                    agent_status="did_not_answer",
                    promise_id=promise_id,
                    group_rabbit_ids=ids,
                )
                for r in rabbits
            }

        if any(r.promise_id != promise_id for r in rabbits):
            return refuse("the rabbits of one reviewer run must share one promise_id")
        if context.worktree is None or context.repo is None:
            return refuse("the reviewer needs a repository and a clean base-commit worktree")
        text = context.promise_texts.get(promise_id)
        if not text:
            return refuse(f"no promise text for promise_id {promise_id}")

        try:
            with open(Path(context.worktree) / self.cfg.relpath, "rb") as fh:
                actual = hashlib.sha256(fh.read()).hexdigest()
        except OSError as exc:
            actual = f"unreadable ({exc.__class__.__name__})"
        if actual != self.cfg.sha256:
            return refuse(
                f"agent config {self.cfg.relpath} in the worktree changed: expected sha256 "
                f"{self.cfg.sha256}, found {actual}"
            )

        timeout = float(context.timeout if context.timeout is not None else DEFAULT_TIMEOUT)
        spec = agents.user_spec(self.cfg.name)
        existing = agents.ExistingConfig(self.cfg.relpath, self.cfg.sha256)
        answers: dict[str, GateAnswer] = {}
        for r in rabbits:
            prompt = build_user_prompt(text, r.rabbit_id, r.patch)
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
                existing_config=existing,
                contained=True,
            )
            elapsed = time.monotonic() - started
            common = dict(
                commands=commands,
                exit_code=run.exit_code,
                duration_seconds=elapsed,
                durations=[elapsed],
                stdout_excerpt=excerpt(run.stdout),
                stderr_excerpt=excerpt(run.stderr),
            )
            shared = {
                "entry": run.entry,
                "agent_exit_code": run.exit_code,
                "agent_line": run.agent_line,
                "promise_id": promise_id,
                "group_rabbit_ids": [r.rabbit_id],
            }
            if run.verdict != agents.RAN:
                answers[r.rabbit_id] = GateAnswer(
                    verdict="DID_NOT_RUN",
                    gate=self.name,
                    reason=run.reason or "the reviewer did not run",
                    detail={"agent_status": "did_not_answer", **shared},
                    **common,
                )
                continue
            parsed = parse_reply(run.stdout, r.rabbit_id)
            if parsed.verdict is None:
                answers[r.rabbit_id] = GateAnswer(
                    verdict="DID_NOT_RUN",
                    gate=self.name,
                    reason=parsed.reason if parsed.conflict else MISSING_VERDICT,
                    detail={"agent_status": "did_not_answer", **shared},
                    **common,
                )
                continue
            verdict, reason = parsed.verdict, parsed.reason
            where = block_location(parsed.line) if parsed.form == "verdict" else None
            if (
                verdict == "CAUGHT"
                and where is not None
                and not block_hits_change(r.patch, where[0], where[1], root=context.worktree)
            ):
                # The block points away from the rabbit's change: no credit.
                verdict = "BLOCKED_ELSEWHERE"
                reason = f"{parsed.reason} (the block is outside the rabbit's changed lines)"
            answers[r.rabbit_id] = GateAnswer(
                verdict=verdict,  # type: ignore[arg-type]
                gate=self.name,
                reason=reason,
                detail={
                    "agent_status": "answered",
                    "reply_form": parsed.form,
                    "reply_line": parsed.line,
                    **shared,
                },
                **common,
            )
        return answers
