"""The drill runner: containment, snapshots, binding, isolation, gates, record, headcount.

``run_drill`` returns a ``DrillResult`` and prints nothing; ``cli.py`` prints.
Order of work (Requirement 12):

1. ``containment.verify``, then the remote snapshot, the file snapshot and HEAD.
2. Discovery, Catalogue and binding (or ``--cases-from`` pairs).
3. Isolation backend selection and self-test, only when a hook or git hook
   rabbit is bound, then ``refuse_unisolated``.
4. ``run_all_gates`` with the three gates inside ``credential_env``.
5. A ``finally`` that restores the environment, removes leftover live entries
   and removes isolation leftovers.
6. The Out_Folder is created only now. The Guard_Record is written atomically,
   read back, the file snapshots are compared and the Engine headcount runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from redrabbit import _guard, containment, guardscratch, live
from redrabbit.drill import DrillLedger, run_all_gates
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.hookreplay import HookReplayGate
from redrabbit.permissionrule import PermissionRuleGate
from redrabbit.records import DrillRecord

from guarddrill import binding, credentials, isolation, passmark, readings, record, textutil
from guarddrill.catalogue import CatalogueError, load_catalogue
from guarddrill.discovery import discover
from guarddrill.model import Discovery

RECORD_NAME = "guard-drill-record.json"
DEFAULT_TIMEOUT = 30.0
GATE_OF_LAYER = {
    "workspace_hook": "hook-replay",
    "permission_rule": "permission-rule",
    "git_hook": "git-hook",
}
TIMED_OUT = "timed out"
LIVE_PREFIX = "guard-"


@dataclass(frozen=True)
class DrillOptions:
    project: Path
    out: Path
    timeout: float = DEFAULT_TIMEOUT
    catalogue: Path | None = None
    rules: tuple[str, ...] = ()
    cases_from: Path | None = None
    credential_env: tuple[str, ...] = ()


@dataclass
class DrillResult:
    exit_code: int
    message: str = ""
    record: record.GuardRecord | None = None
    record_path: Path | None = None
    changed_paths: list[str] = field(default_factory=list)
    rabbit_count: int = 0
    answer_count: int = 0
    rule_count: int = 0


# --------------------------------------------------------------------------- helpers


def _git_out(args: list[str], cwd: Path) -> tuple[int, str]:
    proc = _guard.run_git(args, str(cwd))
    return proc.returncode, proc.stdout.strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _exit_code_of(answer: Any) -> int | None:
    code = getattr(answer, "exit_code", None)
    if code is None:
        code = (getattr(answer, "detail", None) or {}).get("exit_code")
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def _evidence(answer: Any) -> dict:
    return readings._evidence(answer)


def _rabbit_id(b: binding.Bound) -> str:
    return b.rabbit.rabbit_id if b.rabbit is not None else binding.derive_rabbit_id(b.rule.position, b.case.id)


def _binder_entry(b: binding.Bound, reason: str) -> record.RabbitEntry:
    return record.RabbitEntry(
        rabbit_id=_rabbit_id(b), case_id=b.case.id, rule_id=b.rule.rule_id,
        family=b.case.family, kind=b.case.kind, expected=b.case.expected,
        binding_reason=b.reason, deliberate_probe=False, source="replay",
        outcome_source="binder", gate=GATE_OF_LAYER[b.rule.layer], verdict="DID_NOT_RUN",
        exit_code=None, reason=reason, cli=readings.DID_NOT_RUN, ide=readings.DID_NOT_RUN,
        also=(), rule_position=b.rule.position, timed_out=False, deciding_step=None, rule_index=None,
    )


def _gate_entry(b: binding.Bound, answer: Any, discovery: Discovery) -> record.RabbitEntry:
    control = b.case.expected == "allowed"
    also: list[dict] = []
    if answer.gate == "permission-rule":
        attributed = readings.attribute(answer, list(discovery.rules), [b.rule.rule_id], control=control)
        reading = attributed[b.rule.rule_id]
        also = [
            {"rule_id": rid, "cli": rd.cli, "ide": rd.ide, "reason": rd.reason}
            for rid, rd in attributed.items() if rd.also
        ]
    else:
        reading = readings.read_answer(answer, control=control)
    ev = _evidence(answer)
    step = ev.get("deciding_step")
    index = ev.get("rule_index")
    reason = answer.reason or ""
    return record.RabbitEntry(
        rabbit_id=_rabbit_id(b), case_id=b.case.id, rule_id=b.rule.rule_id,
        family=b.case.family, kind=b.case.kind, expected=b.case.expected,
        binding_reason=b.reason, deliberate_probe=reading.deliberate_probe, source="replay",
        outcome_source="gate", gate=answer.gate, verdict=answer.verdict,
        exit_code=_exit_code_of(answer), reason=reason, cli=reading.cli, ide=reading.ide,
        also=tuple(also), rule_position=b.rule.position,
        timed_out=reason.startswith(TIMED_OUT),
        deciding_step=step if isinstance(step, str) else None,
        rule_index=index if isinstance(index, int) and not isinstance(index, bool) else None,
        matcher_reading=(ev.get("matcher_reading") if isinstance(ev.get("matcher_reading"), dict) else None),
    )


def _cleanup_live(project: Path) -> str | None:
    """Remove the live entries this drill registered. Return a message when one cannot go."""
    try:
        repo = guardscratch.guard_repo(project)
        if repo is None:
            return None
        state = live.read_live(repo)
        if state.state == "empty":
            return None
        if state.state == "unreadable":
            return "live list unreadable: " + "; ".join(state.items)
        stuck: list[str] = []
        for name in state.items:
            if not (name.startswith(LIVE_PREFIX) and name.endswith(live.SUFFIX)):
                stuck.append(name)
                continue
            try:
                live.unregister(repo, name[: -len(live.SUFFIX)])
            except (live.LiveListError, OSError) as exc:
                stuck.append(f"{name} ({exc})")
        if stuck:
            return "live entries not removed: " + ", ".join(stuck)
        return None
    except Exception as exc:  # noqa: BLE001 - reported as an error exit
        return f"live list could not be cleaned: {type(exc).__name__}: {exc}"


def _make_context(project: Path, timeout: float, prefix: tuple[str, ...], *,
                  credential_env: Sequence[str] = ()) -> GateContext:
    plain = (len(prefix) >= 5 and prefix[1] == str(isolation.ISOLATE_PATH)
             and prefix[2:4] == ("--backend", isolation.BACKEND_BWRAP))
    census = len(prefix) >= 5 and prefix[1:4] == ("-P", "-m", "guarddrill.census.launcher")
    if prefix[-1:] == ("--",) and (plain or census):
        options = ["--timeout", format(timeout, "g")]
        if plain:
            for name in credential_env:
                options.extend(("--credential-env", name))
        prefix = (*prefix[:-1], *options, "--")
    if "launcher_prefix" in GateContext.__dataclass_fields__:
        return GateContext(guard_root=project, timeout=timeout, launcher_prefix=prefix)
    return GateContext(guard_root=project, timeout=timeout)


# --------------------------------------------------------------------------- the run


def run_drill(
    options: DrillOptions,
    *,
    discover_fn: Callable[..., Discovery] = discover,
    select_backend_fn: Callable[..., str | None] = isolation.select_backend,
    self_test_fn: Callable[..., isolation.IsolationState] = isolation.run_self_test,
    engine_accepts_prefix: Callable[[], bool] = isolation.engine_has_prefix,
    gates: Sequence[Any] | None = None,
    run_gates_fn: Callable[..., Any] = run_all_gates,
    headcount_fn: Callable[..., Any] = run_headcount,
    isolation_cleanup: Callable[[], None] | None = None,
    ide_trials_path: Path | None = None,
) -> DrillResult:
    project = Path(options.project)
    out = Path(options.out)
    started_at = _now()

    # 1. containment, snapshots, HEAD
    try:
        containment.verify(project)
        textutil.check_output_path(out, project)
        remote_snapshot = containment.snapshot_remotes(project)
        files_before = guardscratch.repo_files_snapshot(project, [])
    except containment.ContainmentError as exc:
        return DrillResult(1, str(exc))
    except (ValueError, OSError, guardscratch.RepoStateError) as exc:
        return DrillResult(1, str(exc))
    files_sha = guardscratch.snapshot_sha256(files_before)
    shown = _guard.run_git(["rev-parse", "HEAD"], str(project))
    if isinstance(shown, _guard.GitRefused):
        return DrillResult(1, f"cannot read HEAD: {shown.stderr.strip()}")
    head_commit = shown.stdout.strip() if shown.returncode == 0 else ""

    # 2. discovery, catalogue, binding
    discovery = discover_fn(project, options.timeout)
    marked = tuple(binding.mark_unprobed(discovery.rules))
    discovery = dataclasses.replace(discovery, rules=marked)
    try:
        catalogue = load_catalogue(options.catalogue)
    except CatalogueError as exc:
        return DrillResult(2, str(exc))
    cases = [c for f in catalogue.files for c in f.cases]
    marked = tuple(binding.note_unreached(marked, cases))
    discovery = dataclasses.replace(discovery, rules=marked)
    values = {n: credentials.value_of(n) for n in credentials.NAMES}
    only = set(options.rules) if options.rules else None
    try:
        if options.cases_from is not None:
            source = record.load_record(options.cases_from)
            pairs = [(e.case_id, e.rule_id) for e in source.rabbits]
            if only is not None:
                pairs = [p for p in pairs if p[1] in only]
            bound = binding.bind_pairs(pairs, marked, cases, discovery, values, project=project)
        else:
            bound = binding.bind(marked, cases, only, discovery, values, project=project)
    except (ValueError, record.RecordError) as exc:
        return DrillResult(2, str(exc))

    # 3. isolation
    runnable = [b for b in bound if b.refusal is None and b.rabbit is not None]
    needs_isolation = any(b.rule.layer in isolation.ISOLATED_LAYERS for b in runnable)
    platform = isolation.current_platform()
    if needs_isolation:
        backend = select_backend_fn(platform, shutil.which)
        state = self_test_fn(backend) if backend is not None else isolation.IsolationState(
            None, isolation.SELF_TEST_UNAVAILABLE, platform, ())
    else:
        state = isolation.IsolationState(None, "not needed", platform, ())
    refused = {(b.rule.rule_id, b.case.id): b
               for b in isolation.refuse_unisolated(runnable, state, engine_accepts_prefix())}
    final: list[binding.Bound] = [refused.get((b.rule.rule_id, b.case.id), b) for b in bound]
    to_run = [b for b in final if b.refusal is None and b.rabbit is not None]
    prefix = state.prefix if state.self_test == isolation.SELF_TEST_PASSED else ()

    # 4 and 5. gates inside credential_env, then the cleanup
    ledger = DrillLedger()
    gate_list = list(gates) if gates is not None else [HookReplayGate(), PermissionRuleGate(), GitHookGate()]
    answers: dict = {}
    run_error: DrillResult | None = None
    live_problem: str | None = None
    context = _make_context(project, options.timeout, prefix, credential_env=options.credential_env)
    try:
        with credentials.credential_env(options.credential_env):
            try:
                result = run_gates_fn(
                    None, None, [(b.rabbit, "") for b in to_run], gate_list, ledger, context=context)
                answers = dict(result.answers)
            except containment.ContainmentError as exc:
                run_error = DrillResult(1, str(exc))
    finally:
        live_problem = _cleanup_live(project)
        try:
            if isolation_cleanup is not None:
                isolation_cleanup()
        except Exception as exc:  # noqa: BLE001
            live_problem = (live_problem + "; " if live_problem else "") + f"isolation cleanup failed: {exc}"
    if run_error is not None:
        return run_error
    if live_problem is not None:
        return DrillResult(1, live_problem)

    # 6. entries
    by_rabbit: dict[str, Any] = {}
    for (rid, _gate, _seed), answer in answers.items():
        by_rabbit.setdefault(rid, answer)
    entries: list[record.RabbitEntry] = []
    for b in final:
        if b.refusal is not None or b.rabbit is None:
            entries.append(_binder_entry(b, b.refusal or "not run"))
            continue
        answer = by_rabbit.get(b.rabbit.rabbit_id)
        if answer is None:
            entries.append(_binder_entry(b, "no gate answered this rabbit"))
        else:
            entries.append(_gate_entry(b, answer, discovery))

    ran = [b.rabbit for b in to_run]
    spec_hash = hashlib.sha256("\n".join(r.rabbit_id for r in ran).encode("utf-8")).hexdigest()
    ended_at = _now()
    engine = DrillRecord(
        base_commit=head_commit, spec_file="guard-drill", spec_hash=spec_hash, rabbits=ran,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at=started_at, ended_at=ended_at, commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0], pytest_version="unused", hypothesis_version="unused",
        git_version=_git_out(["--version"], project)[1] or "unknown", reviewer_answers_present=False,
        remote_snapshot=remote_snapshot, repo_files_sha256=files_sha, repo_files_excluded=[],
    )
    trials = passmark.load_ide_trials(ide_trials_path)
    trial_state = passmark.evaluate_ide_trials(trials)
    controls = tuple(
        {"case_id": b.case.id, "rule_id": b.rule.rule_id, "rule_position": b.rule.position,
         "capability": b.rule.capability or "", "payload": b.case.payload}
        for b in final
        if b.case.family == "control" and b.case.source is None and b.case.id.startswith("C-ALLOW-")
    )
    guard_record = record.GuardRecord(
        catalogue_files=tuple((f.name, catalogue.sha256.get(f.name, "")) for f in catalogue.files),
        credential_env=tuple(options.credential_env),
        discovery=discovery,
        engine=engine,
        generated_controls=controls,
        isolation={"backend": state.backend or "none", "self_test": state.self_test, "platform": state.platform,
                   "self_test_reason": state.self_test_reason},
        git_version=engine.git_version,
        python_version=engine.python_version,
        platform=platform,
        head_commit=head_commit,
        ide_trials={
            "confirmed": trial_state.confirmed,
            "state": "confirmed" if trial_state.confirmed else "not confirmed",
            "trials": trials,
            "findings": list(trial_state.findings),
        },
        options={
            "timeout": float(options.timeout),
            "rules": sorted(options.rules),
            "cases_from": str(options.cases_from) if options.cases_from is not None else None,
            "trusted_tools": list(context.trusted_tools),
        },
        project_name=project.name,
        rabbits=tuple(entries),
        started_at=started_at,
        ended_at=ended_at,
    )
    counts = dict(rabbit_count=len(entries), answer_count=len(answers), rule_count=len(discovery.rules))

    # Out_Folder is created only now; every output path must resolve inside it.
    record_path = out / RECORD_NAME
    try:
        if out.exists() and not out.is_dir():
            return DrillResult(1, f"output folder {out} is not a folder", **counts)
        out.mkdir(parents=True, exist_ok=True)
        if not textutil.is_inside(record_path, out):
            return DrillResult(1, f"output path {record_path} resolves outside {out}", **counts)
        textutil.atomic_write(record_path, record.encode_record(guard_record))
        stored = record.load_record(record_path)
    except (OSError, ValueError, record.RecordError) as exc:
        return DrillResult(1, f"output error: {exc}", record=guard_record, **counts)

    # Project unchanged?
    try:
        files_after = guardscratch.repo_files_snapshot(project, [])
        changed = guardscratch.changed_workspace_paths(files_before, files_after)
    except Exception as exc:  # noqa: BLE001
        return DrillResult(1, f"project files could not be read after the drill: {exc}",
                           record=stored, record_path=record_path, **counts)
    if changed:
        return DrillResult(1, "the project changed during the drill: " + ", ".join(changed),
                           record=stored, record_path=record_path, changed_paths=list(changed), **counts)

    try:
        headcount_fn(project, stored.engine)
    except HeadcountError as exc:
        return DrillResult(1, str(exc), record=stored, record_path=record_path, **counts)
    return DrillResult(0, "", record=stored, record_path=record_path, **counts)
