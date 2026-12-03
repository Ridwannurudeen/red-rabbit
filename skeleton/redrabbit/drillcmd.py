"""The ``drill`` command: plant rabbits from a folder, run the chosen gates, write the record and maps."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from redrabbit import containment, guardscratch, outfiles
from redrabbit import tracked
from redrabbit.drill import DrillLedger, _is_green, run_all_gates
from redrabbit.gate import PYTEST_GATES
from redrabbit.gateapi import GateContext
from redrabbit.headcount import HeadcountError, run_headcount
from redrabbit.inputs import (
    InputError,
    SpecInfo,
    check_gate_names,
    check_seeds,
    gates_spend_credits,
    read_requirements,
    resolve_repo,
)
from redrabbit.manifest import load_rabbits
from redrabbit.maphtml import render_html
from redrabbit.maptext import control_ids, render_text
from redrabbit.records import CodeRabbit, DrillRecord, drill_record_from_dict
from redrabbit.replay import _git_version, _version
from redrabbit.reviewer import ReviewerGate
from redrabbit.userreviewer import UserReviewerConfig, UserReviewerGate, load_user_reviewer
from redrabbit.worktree import WorktreeManager, WorktreeRemoveError

DEFAULT_GATES = ["examples", "full", "reviewer"]
RECORD_NAME = "drill-record.json"
TEXT_NAME = "promise-map.txt"
HTML_NAME = "promise-map.html"
CREDITS_LINE = (
    "drill starts kiro-cli and costs credits. Nothing was started. "
    "Run it again with --confirm-credits to confirm."
)
CONTROLS_NOTICE = (
    "controls run: a loud control should read caught; clean controls are unverified. "
    "Gate verdicts are observations, not proof of cleanliness."
)
CONTROLS_MIXED_NOTICE = (
    "controls and rabbits are mixed in this run: a loud control should read caught; "
    "clean controls are unverified, "
    "gate verdicts are observations, and gate strength ratings and tallies exclude controls."
)


_PLANTER_MODULES = ("redrabbit.planter", "redrabbit.planter.plantrecord")


def _load_not_tested(folder: Path, criteria, requirements_sha256: str, base_commit: str):
    """Read the planter record, if the optional planter package exists.

    Without ``redrabbit.planter`` there is no planter record to read, so nothing is
    marked not tested. Any other import failure is raised as it is.
    """
    try:
        from redrabbit.planter import plantrecord
    except ModuleNotFoundError as exc:
        if exc.name not in _PLANTER_MODULES:
            raise
        record = Path(folder) / "planter-record.json"
        if record.exists():
            raise InputError(
                f"{record}: this folder holds a planter record, but the planter package is not "
                "installed, so its integrity checks and NOT TESTED rows cannot be read. "
                "Install the full redrabbit package or remove the record."
            )
        return SimpleNamespace(not_tested={}, notices=())
    return plantrecord.load_not_tested(folder, criteria, requirements_sha256, base_commit)


@dataclass(frozen=True)
class DrillPlan:
    repo: Path
    base_commit: str
    spec: SpecInfo
    spec_folder: Path
    rabbits: tuple[tuple[CodeRabbit, str], ...]
    gates: tuple[str, ...]
    seeds: tuple[int, ...]
    kiro_cli: tuple[str, ...]
    out: Path
    user_reviewer: UserReviewerConfig | None = None
    not_tested: dict[str, str] = field(default_factory=dict)
    notices: tuple[str, ...] = ()
    confirm_credits: bool = False

@dataclass(frozen=True)
class CleanupError:
    path: str
    message: str


def add_subparsers(sub) -> None:
    dp = sub.add_parser("drill", help="plant rabbits per acceptance criterion and report the map")
    dp.add_argument("--repo", type=Path, required=True)
    dp.add_argument("--spec", type=Path, required=True)
    dp.add_argument("--rabbits", type=Path, required=True)
    dp.add_argument("--out", type=Path, required=True)
    dp.add_argument("--gates", nargs="+", default=list(DEFAULT_GATES))
    dp.add_argument("--seeds", type=int, nargs="+", default=[0])
    dp.add_argument("--reviewer-agent", type=Path, default=None)
    dp.add_argument("--kiro-cli", nargs="+", default=["kiro-cli"])
    dp.add_argument("--confirm-credits", action="store_true")
    rp = sub.add_parser("render", help="render the maps again from a drill record")
    rp.add_argument("--record", type=Path, required=True)
    rp.add_argument("--out", type=Path, required=True)


def check_kiro_cli(argv: Sequence[str]) -> tuple[str, ...]:
    if len(argv) == 0:
        raise InputError("--kiro-cli needs at least one argument")
    for item in argv:
        if not isinstance(item, str) or item == "":
            raise InputError("--kiro-cli must not contain an empty argument")
    return tuple(argv)


def prepare(args: argparse.Namespace) -> DrillPlan:
    """Check every input in order. Creates no worktree, starts no gate, writes no file."""
    gates = check_gate_names(args.gates)
    seeds = check_seeds(args.seeds)
    kiro_cli = check_kiro_cli(args.kiro_cli)
    repo, base_commit = resolve_repo(args.repo)
    spec = read_requirements(repo, base_commit, args.spec)
    rabbits = load_rabbits(args.rabbits, repo, spec.criteria)
    loaded = _load_not_tested(Path(args.rabbits), spec.criteria, spec.sha256, base_commit)
    if args.reviewer_agent is not None and "reviewer" not in gates:
        raise InputError("--reviewer-agent needs the reviewer gate: add it to --gates")
    user = None
    if args.reviewer_agent is not None:
        user = load_user_reviewer(repo, base_commit, args.reviewer_agent)
    return DrillPlan(
        repo=repo,
        base_commit=base_commit,
        spec=spec,
        spec_folder=Path(args.spec),
        rabbits=tuple(rabbits),
        gates=gates,
        seeds=seeds,
        kiro_cli=kiro_cli,
        out=Path(args.out),
        user_reviewer=user,
        not_tested=dict(loaded.not_tested),
        notices=tuple(loaded.notices),
        confirm_credits=bool(getattr(args, "confirm_credits", False)),
    )


def plan_text(plan: DrillPlan) -> str:
    """The Credit_Plan without the Credits_Line. Pure."""
    credit_gates = [g for g in plan.gates if gates_spend_credits([g])]
    lines = [
        f"repo: {plan.repo}",
        f"base commit: {plan.base_commit[:12]}",
        f"spec folder: {plan.spec_folder}",
        f"rabbits: {len(plan.rabbits)}",
        f"gates: {' '.join(plan.gates)}",
        f"credit gates: {' '.join(credit_gates)}",
        f"kiro-cli: {' '.join(plan.kiro_cli)}",
    ]
    return "\n".join(lines) + "\n"


def select_gates(plan: DrillPlan) -> list:
    chosen: list = []
    for name in plan.gates:
        if name == "reviewer":
            chosen.append(
                UserReviewerGate(plan.user_reviewer)
                if plan.user_reviewer is not None
                else ReviewerGate()
            )
        else:
            chosen.append(PYTEST_GATES[name])
    return chosen


def skipped_ids(rabbit_ids: Sequence[str], ledger: DrillLedger, gate_names: Sequence[str]) -> list[str]:
    if "examples" not in gate_names and "full" not in gate_names:
        return list(rabbit_ids)
    return [
        rid
        for rid in rabbit_ids
        if rid in ledger.skipped_ids
        and rid not in ledger.planted_ids
        and rid not in ledger.plant_errors
    ]


def cleanup_captured(ledger: DrillLedger, repo: Path) -> list[CleanupError]:
    """Remove every worktree of the ledger; collect failures instead of raising."""
    manager = WorktreeManager()
    errors: list[CleanupError] = []
    for p in list(ledger.worktree_paths):
        try:
            manager.remove(Path(p), repo)
        except WorktreeRemoveError as exc:
            errors.append(CleanupError(str(p), str(exc)))
    return errors


def _output_exclusion(repo: Path, out: Path) -> list[str]:
    try:
        rel = Path(os.path.abspath(out)).resolve().relative_to(Path(os.path.abspath(repo)).resolve())
    except (ValueError, OSError):
        return []
    return [] if rel == Path(".") else [rel.as_posix()]


def assemble_record(plan: DrillPlan, run, ledger: DrillLedger, started_at: str,
                    remote_snapshot, repo_files_sha256: str, excluded: list[str],
                    reviewer_settings) -> DrillRecord:
    rabbits = [r for r, _ in plan.rabbits]
    return DrillRecord(
        base_commit=plan.base_commit,
        spec_file=plan.spec.spec_rel,
        spec_hash=plan.spec.sha256,
        rabbits=rabbits,
        answers=dict(run.answers),
        baseline_answers=dict(ledger.baseline_answers),
        worktree_paths=list(ledger.worktree_paths),
        planted_count=ledger.planted_count,
        started_at=started_at,
        ended_at=datetime.now(timezone.utc).isoformat(),
        commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0],
        pytest_version=_version("pytest"),
        hypothesis_version=_version("hypothesis"),
        git_version=_git_version(plan.repo),
        reviewer_answers_present=run.reviewer_answers_present,
        plant_errors=dict(ledger.plant_errors),
        skipped_rabbit_ids=skipped_ids([r.rabbit_id for r in rabbits], ledger, plan.gates),
        remote_snapshot=remote_snapshot,
        reviewer_settings=reviewer_settings if "reviewer" in plan.gates else None,
        repo_files_sha256=repo_files_sha256,
        repo_files_excluded=list(excluded),
        criteria=list(plan.spec.criteria),
        not_tested=dict(plan.not_tested),
    )


def _err(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)


def red_baseline_lines(record) -> list[str]:
    """Plain lines for every gate whose clean baseline was not green; empty when all were.

    A red baseline means no rabbit was planted for that gate, so every answer reads did not run and
    the gate is NOT RATED. The drill still writes its record and maps, but exits 3 unless an
    error with exit code 1 or 2 takes precedence.
    """
    lines: list[str] = []
    for (arm, seed), answer in record.baseline_answers.items():
        if _is_green(answer):
            continue
        why = " ".join(str(answer.reason or "").split())
        if not why:
            failing = [str(i) for i in (answer.detail or {}).get("failing_test_ids", [])][:3]
            why = f"pytest exited with code {answer.exit_code}"
            if failing:
                why += "; failing: " + ", ".join(failing)
        lines.append(
            f"NOT RATED: the {arm} gate (seed {seed}) was not rated. Its baseline was red on the "
            f"clean base commit ({why}), so no rabbit was tested against it and every answer for "
            f"it reads did not run."
        )
        shown = [" ".join(t.split())[:110] for t in str(answer.stdout_excerpt or "").splitlines()
                 if t.strip()][:8]
        lines.extend("    " + t for t in shown)
    if lines:
        decided = any(a.verdict != "DID_NOT_RUN" for a in getattr(record, "answers", {}).values())
        lines.insert(0, (
            "some gates were not rated: a gate with a red baseline gives no verdict on any rabbit."
            if decided else
            "nothing was rated: a gate with a red baseline gives no verdict on any rabbit."
        ))
    return lines


def _print_cleanup(errors: list[CleanupError]) -> None:
    for e in errors:
        _err(f"could not remove {e.path}: {e.message}")


def _print_console(text: str) -> None:
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
    sys.stdout.write(safe)
    sys.stdout.flush()


def execute(plan: DrillPlan) -> int:
    for notice in plan.notices:
        print(notice)
    containment.verify(plan.repo)
    remote_snapshot = containment.snapshot_remotes(plan.repo)
    excluded = _output_exclusion(plan.repo, plan.out)
    repo_files_sha256 = guardscratch.snapshot_sha256(
        guardscratch.repo_files_snapshot(plan.repo, excluded))
    started_at = datetime.now(timezone.utc).isoformat()
    ledger = DrillLedger(watch_exclude=list(excluded))
    gates = select_gates(plan)
    context = GateContext(
        promise_texts={c.id: c.text for c in plan.spec.criteria},
        kiro_cli=plan.kiro_cli,
    )
    try:
        run = run_all_gates(
            plan.repo, plan.base_commit, [(r, d) for r, d in plan.rabbits], gates, ledger,
            seeds=plan.seeds, context=context,
        )
    except Exception as exc:  # noqa: BLE001 - reported as the primary error
        errors = cleanup_captured(ledger, plan.repo)
        if isinstance(exc, containment.ContainmentError):
            _err(str(exc))
        else:
            _err(f"{type(exc).__name__}: {exc}")
        _print_cleanup(errors)
        return 1
    except BaseException:
        cleanup_captured(ledger, plan.repo)
        raise
    cleanup_errors = cleanup_captured(ledger, plan.repo)

    reviewer_settings = run.reviewer_settings
    if reviewer_settings is None and "reviewer" in plan.gates:
        for g in gates:
            if g.name == "reviewer":
                reviewer_settings = g.settings(context)
    record = assemble_record(
        plan, run, ledger, started_at, remote_snapshot, repo_files_sha256, excluded,
        reviewer_settings,
    )
    plan.out.mkdir(parents=True, exist_ok=True)
    record_path = plan.out / RECORD_NAME
    outfiles.write_record(record_path, record)
    tracked.sidecar_after_drill(record_path, plan.repo)
    with open(record_path, encoding="utf-8") as fh:
        stored = drill_record_from_dict(json.load(fh))

    headcount_error: HeadcountError | None = None
    try:
        run_headcount(plan.repo, stored)
    except HeadcountError as exc:
        headcount_error = exc
    if cleanup_errors or headcount_error is not None:
        _print_cleanup(cleanup_errors)
        if headcount_error is not None:
            _err(str(headcount_error))
        print(f"record kept at {record_path}", file=sys.stderr)
        return 1

    text = render_text(stored)
    html_text = render_html(stored)
    outfiles.write_text_file(plan.out / TEXT_NAME, text)
    outfiles.write_text_file(plan.out / HTML_NAME, html_text)
    _print_console(text)
    red = red_baseline_lines(stored)
    if red:
        _print_console("\n".join(red) + "\n")
        print(
            f"drill finished with a red baseline, not a rating: {len(stored.rabbits)} rabbits, "
            f"{len(stored.answers)} answers, written to {plan.out}"
        )
    else:
        print(
            f"drill complete: {len(stored.rabbits)} rabbits, {len(stored.answers)} answers, "
            f"written to {plan.out}"
        )
    ctl = len(control_ids(stored))
    if ctl == len(stored.rabbits) and ctl:
        print(CONTROLS_NOTICE)
    elif ctl:
        print(CONTROLS_MIXED_NOTICE)
    return 3 if red else 0


def run_drill(args: argparse.Namespace) -> int:
    try:
        plan = prepare(args)
        if gates_spend_credits(plan.gates) and not plan.confirm_credits:
            print(plan_text(plan), end="")
            print(CREDITS_LINE)
            return 2
        return execute(plan)
    except InputError as exc:
        _err(str(exc))
        return 2
    except containment.ContainmentError as exc:
        _err(str(exc))
        return 1
    except HeadcountError as exc:
        _err(str(exc))
        return 1
