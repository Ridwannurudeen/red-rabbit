"""The Kiro session runner: the only place the planter starts an agent.

``run_session`` plays the eleven steps of the design. It never raises for a session
that did not run: every failure is a ``SessionOutcome`` with ``ran`` false and a reason.
``ctx`` is the run context of the pipeline. This module reads only these attributes of it:
``plan`` (``repo``, ``base_commit``, ``kiro_cli``), ``ledger``, ``scratch_store``,
``limits`` (``session``) and, optionally, ``sessions`` (a sized collection used to number
the live entry). It sets ``removal_error`` on it when a worktree could not be removed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from redrabbit import _guard, agents, containment, drill, kirohook, launchfail, live, procguard
from redrabbit.planter import candidates
from redrabbit.planter.agentspecs import SCRATCH_DIR
from redrabbit.planter.strip import StripError, StripReport, delete_repo_hooks, strip_tree
from redrabbit.records import Promise
from redrabbit.worktree import WorktreeError

MAX_FILE_BYTES = 1_048_576
EXCERPT_CHARS = 2000
REASON_CHARS = 300

_REFUSAL_PREFIX = "red-rabbit:"
_STATUS_FAILED = re.compile(r"status:\s*Failed\b", re.IGNORECASE)


@dataclass(frozen=True)
class SessionOutcome:
    role: str
    promise_id: str
    agent: str
    launch_args: tuple[str, ...]
    ran: bool
    launched: bool
    reason: str
    duration_seconds: float
    output_excerpt: str
    files: Mapping[str, bytes] = field(default_factory=dict)
    slots: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    escapes: tuple[str, ...] = ()
    strip: StripReport | None = None
    copies: candidates.SourceCopies | None = None  # base copies of the sources (planter and control)


def _status(root: Path) -> set[tuple[str, str]] | None:
    """``(status, path)`` pairs of ``git status --porcelain=v1 -z --untracked-files=all --ignored=traditional``.

    Ignored files count too, and ``core.excludesFile`` is empty (git refuses the null device), since the session's before
    and after are compared: an ignore rule the agent adds (``.gitignore``,
    ``info/exclude``, ``core.excludesFile``) cannot hide a new file. Changes inside
    gitlink folders count too (``_guard.submodule_changes``).
    """
    try:
        proc = _guard.run_git(
            ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=traditional"], str(root),
            protected=True, timeout=_guard.STATUS_TIMEOUT_SECONDS, config=("core.excludesFile=",),
        )
        inner = _guard.submodule_changes(str(root), timeout=_guard.STATUS_TIMEOUT_SECONDS, ignored=True)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or inner is None:
        return None
    fields = proc.stdout.split("\0")
    found: set[tuple[str, str]] = set(inner)
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC" or code[1] in "RC":
            i += 1  # the original path of a rename or copy
        found.add((code, path))
    return found


def _ignored(path: str, config_path: str) -> bool:
    return (
        path == SCRATCH_DIR
        or path.startswith(SCRATCH_DIR + "/")
        or path == config_path
        or path == kirohook.HOOK_FILE
    )


def _changed_paths(before: set[tuple[str, str]], after: set[tuple[str, str]], config_path: str) -> list[str]:
    return sorted({p for _, p in before ^ after if not _ignored(p, config_path)})


def _read_named(scratch: Path, names: Sequence[str]) -> dict[str, bytes]:
    """Read regular files by exact name; a link, a folder or a missing file is skipped."""
    found: dict[str, bytes] = {}
    for name in names:
        if name != os.path.basename(name) or name in ("", ".", ".."):
            continue
        path = scratch / name
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            with open(path, "rb") as fh:
                found[name] = fh.read(MAX_FILE_BYTES + 1)
        except OSError:
            continue
    return found


def _slots_changed(slots: Mapping[str, Mapping[str, Any]], copies: candidates.SourceCopies | None) -> bool:
    """True when any slot file differs from its seeded base copy or was created."""
    for files in slots.values():
        for rel, value in files.items():
            if not isinstance(value, bytes):
                return True
            base = None
            if copies is not None:
                try:
                    base = (copies.folder / rel).read_bytes()
                except OSError:
                    base = None
            if base is None or base != value:
                return True
    return False


def _refusal_line(stdout: str, stderr: str) -> str | None:
    """The first output line that is a guard refusal or a failed write-tool status."""
    for text in (stderr, stdout):
        for raw in (text or "").splitlines():
            line = raw.strip()
            if line.startswith(_REFUSAL_PREFIX) or _STATUS_FAILED.search(line):
                return line[:REASON_CHARS]
    return None


def _excerpt(run: agents.AgentRun) -> str:
    text = (run.stdout or "") + (("\n" + run.stderr) if run.stderr else "")
    return text[:EXCERPT_CHARS]


def run_session(
    ctx: Any,
    role: str,
    promise: Promise,
    spec: agents.AgentSpec,
    prompt: str,
    wanted: Sequence[str],
    card: bytes | None = None,
    slot_count: int = 0,
) -> SessionOutcome:
    """Run one agent session in a stripped worktree and describe what happened."""
    started = time.monotonic()
    plan = ctx.plan
    repo = Path(plan.repo)
    prefix = tuple(plan.kiro_cli)
    number = len(getattr(ctx, "sessions", ()) or ())
    entry_id = f"plant-{role}-{number}-{uuid.uuid4().hex[:8]}"[:128]
    digest = "sha256:" + hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    shown = tuple(agents.launch_args(spec, prompt, prefix)[:-1]) + (digest,)
    escapes_before = procguard.escapes_pending()

    def outcome(reason: str, ran: bool = False, launched: bool = False, excerpt: str = "",
                files: Mapping[str, bytes] | None = None, slots: Mapping[str, Any] | None = None,
                escapes: tuple[str, ...] = (), strip: StripReport | None = None,
                copies: candidates.SourceCopies | None = None) -> SessionOutcome:
        return SessionOutcome(
            role=role, promise_id=promise.id, agent=spec.name, launch_args=shown, ran=ran,
            launched=launched, reason=reason, duration_seconds=time.monotonic() - started,
            output_excerpt=excerpt, files=dict(files or {}), slots=dict(slots or {}),
            escapes=escapes, strip=strip, copies=copies,
        )

    def inside(handle: drill.WorktreeHandle) -> SessionOutcome:
        root = Path(handle.path)
        # Step 2: strip the tests, delete the repository hooks, then make the scratch folder.
        try:
            report = strip_tree(root)
            hooks = delete_repo_hooks(root)
        except OSError as exc:  # StripError is an OSError
            kind = "strip failed" if isinstance(exc, StripError) else "cleaning the worktree failed"
            return outcome(f"{kind}: {exc}"[:REASON_CHARS])
        report = dataclasses.replace(report, deleted_hooks=tuple(hooks))
        scratch = root / SCRATCH_DIR
        try:
            scratch.mkdir()
            # Step 3: source copies, the card and the seeded slots.
            copies = None
            if role in ("planter", "control"):
                store = Path(ctx.scratch_store) / entry_id
                store.mkdir(parents=True, exist_ok=True)
                copies = candidates.collect_sources(root, store)
                if card is not None:
                    (scratch / "card.json").write_bytes(card)
                candidates.seed_slots(scratch, copies, slot_count)
        except OSError as exc:
            return outcome(f"could not prepare the scratch folder: {exc}"[:REASON_CHARS], strip=report)

        # Step 4: the status before.
        before = _status(root)
        if before is None:
            return outcome("git status failed before the session", strip=report, copies=copies)

        # Step 5: the contained run, holding the Turn.
        config_path = f"{agents.AGENTS_DIR}/{spec.name}.json"
        limit = int(ctx.limits.session)
        try:
            with procguard.exclusive_run(os.environ):
                run = agents.guarded_run(
                    repo, root, spec, prompt, limit, kiro_cli=list(prefix), hook_python=sys.executable,
                    base_commit=plan.base_commit, read_root=root, contained=True,
                )
        except (OSError, ValueError, containment.ContainmentError) as exc:
            return outcome(f"the session could not start: {exc}"[:REASON_CHARS], strip=report, copies=copies)

        # Step 10 (read now, while the run is fresh): escapes the session added.
        pending = procguard.escapes_pending()
        new_escapes = tuple(pending[len(escapes_before):]) if len(pending) >= len(escapes_before) else tuple(pending)
        launched = run.launched or bool(new_escapes)

        # Step 6: the status after.
        after = _status(root)
        if after is None:
            return outcome("git status failed after the session", launched=launched,
                           escapes=new_escapes, strip=report, copies=copies)
        changed = _changed_paths(before, after, config_path)
        if changed:
            shown_paths = ", ".join(changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
            return outcome(f"the session changed a path outside the scratch folder: {shown_paths}"[:REASON_CHARS],
                           launched=launched, escapes=new_escapes, strip=report, copies=copies)

        # Step 7: a failed run.
        if run.verdict != agents.RAN:
            quote = launchfail.launch_failure(run.exit_code, run.stdout, run.stderr)
            reason = f"{quote}; {run.reason}" if quote else run.reason
            return outcome(reason, launched=launched, excerpt=_excerpt(run), escapes=new_escapes,
                           strip=report, copies=copies)

        # Step 8: read the files by exact name and the slots.
        files = _read_named(scratch, wanted)
        slots = candidates.read_slots(scratch) if role in ("planter", "control") else {}

        # Step 9: a platform refusal is not a model decision.
        if role == "witness":
            missing = "witness.py" in wanted and "witness.py" not in files
        else:
            missing = ("claims.json" in wanted and "claims.json" not in files) or (
                slot_count > 0 and not _slots_changed(slots, copies))
        if missing:
            line = _refusal_line(run.stdout, run.stderr)
            if line is not None:
                return outcome(line, launched=launched, escapes=new_escapes, strip=report, copies=copies)
        return outcome("", ran=True, launched=launched, excerpt=_excerpt(run), files=files, slots=slots,
                       escapes=new_escapes, strip=report, copies=copies)

    result: SessionOutcome | None = None
    removal_error: str | None = None
    try:
        with drill.live_worktree(repo, plan.base_commit, entry_id, None, ctx.ledger) as handle:
            result = inside(handle)
        removal_error = handle.removal_error
    except (WorktreeError, live.LiveListError, OSError) as exc:
        if result is None:
            result = outcome(f"the worktree could not be created: {exc}"[:REASON_CHARS])
    if removal_error:
        ctx.removal_error = removal_error  # step 11: the pipeline stops on it
    assert result is not None
    return result
