"""The ``plant`` command: argument parsing, input checks, the plan text and the promise table.

The checks run in the order of Requirement 2.7: the Requirement 1 checks (with the
Drill_Command's resolvers and messages), the Out_Folder checks, the credits gate, and then
containment inside ``pipeline.run``. Exit codes: 0 completed, 1 containment error, removal
failure, headcount error or an unexpected error, 2 any input fault or a missing
``--confirm-credits``.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from redrabbit import containment, guardscratch
from redrabbit.drillcmd import _err, check_kiro_cli
from redrabbit.headcount import HeadcountError
from redrabbit.inputs import InputError, read_requirements, resolve_repo
from redrabbit.planter.plan import PlantPlan

DEFAULT_KIRO_CLI = ("kiro-cli",)
CREDITS_LINE = (
    "plant starts kiro-cli and costs credits. Nothing was started. "
    "Run it again with --confirm-credits to confirm."
)
PER_PROMISE_DEFAULT = "3"
PER_PROMISE_MIN = 1
PER_PROMISE_MAX = 10
CREDIT_READINGS = 2


def add_subparsers(sub) -> None:
    pp = sub.add_parser("plant", help="breed rabbits per acceptance criterion of a spec")
    pp.add_argument("--repo", type=Path, required=True)
    pp.add_argument("--spec", type=Path, required=True)
    pp.add_argument("--out", type=Path, required=True)
    pp.add_argument("--confirm-credits", action="store_true")
    pp.add_argument("--controls", action="store_true")
    pp.add_argument("--per-promise", type=str, default=PER_PROMISE_DEFAULT)
    pp.add_argument("--promise", action="append", default=None)
    pp.add_argument("--kiro-cli", nargs="*", default=None)


def check_per_promise(text: object) -> int:
    """Accept ASCII digits only, with a value from 1 to 10."""
    shown = text if isinstance(text, str) else repr(text)
    if not (isinstance(text, str) and text.isascii() and text.isdigit()):
        raise InputError(
            f"--per-promise {shown!r} is not an integer from {PER_PROMISE_MIN} to {PER_PROMISE_MAX}"
        )
    value = int(text)
    if not PER_PROMISE_MIN <= value <= PER_PROMISE_MAX:
        raise InputError(
            f"--per-promise {shown!r} is not an integer from {PER_PROMISE_MIN} to {PER_PROMISE_MAX}"
        )
    return value


def _check_kiro_cli(value) -> tuple[str, ...]:
    if value is None:
        return DEFAULT_KIRO_CLI
    return check_kiro_cli(list(value))


def _select(promise_ids: list[str], given: list[str] | None) -> tuple[str, ...]:
    if given is None:
        return tuple(promise_ids)
    existing = ", ".join(promise_ids)
    seen: list[str] = []
    for value in given:
        if value not in promise_ids:
            raise InputError(f"--promise {value!r} is not a Promise_Id of the spec; existing ids: {existing}")
        if value in seen:
            raise InputError(f"--promise {value!r} is named twice; existing ids: {existing}")
        seen.append(value)
    return tuple(pid for pid in promise_ids if pid in seen)


def check_out_folder(out: Path, repo: Path) -> None:
    """Requirement 2.5 and 2.6: a new or empty folder that lies outside the Repo."""
    out = Path(out)
    if out.exists() and not out.is_dir():
        raise InputError(f"out folder '{out}' exists and is not a folder; give a new or empty folder")
    if out.is_dir() and any(out.iterdir()):
        raise InputError(f"out folder '{out}' is not empty; give a new or empty folder")
    out_real = os.path.realpath(out)
    repo_real = os.path.realpath(repo)
    if guardscratch.path_within(os.path.normcase(repo_real), os.path.normcase(out_real)):
        raise InputError(
            f"out folder '{out_real}' is the repo or lies inside the repo '{repo_real}'; "
            "give a folder outside the repo"
        )


def prepare(args: argparse.Namespace) -> PlantPlan:
    """Check every input in order. Creates no worktree, starts no process, writes no file."""
    per_promise = check_per_promise(args.per_promise)
    kiro_cli = _check_kiro_cli(args.kiro_cli)
    repo, base_commit = resolve_repo(args.repo)
    spec = read_requirements(repo, base_commit, args.spec)
    selected = _select([p.id for p in spec.criteria], args.promise)
    check_out_folder(Path(args.out), repo)
    return PlantPlan(
        repo=repo,
        base_commit=base_commit,
        spec_folder=spec.spec_rel,
        requirements_sha256=spec.sha256,
        promises=tuple(spec.criteria),
        selected_ids=selected,
        out=Path(args.out),
        per_promise=per_promise,
        controls=bool(args.controls),
        kiro_cli=kiro_cli,
        promise_option=None if args.promise is None else tuple(args.promise),
        confirm_credits=bool(args.confirm_credits),
    )


def session_estimate(plan: PlantPlan) -> int:
    return 2 * len(plan.selected_ids) + (2 if plan.controls else 0)


def plan_text(plan: PlantPlan) -> str:
    lines = [
        f"repo: {plan.repo}",
        f"base commit: {plan.base_commit[:12]}",
        f"spec folder: {plan.spec_folder or '.'}",
        f"selected promises: {', '.join(plan.selected_ids)}",
        f"per promise: {plan.per_promise}",
        f"controls: {'yes' if plan.controls else 'no'}",
        f"kiro-cli: {' '.join(plan.kiro_cli)}",
        f"estimate: at most {session_estimate(plan)} Kiro sessions",
        f"plus {CREDIT_READINGS} credit readings (/usage), separate from the sessions",
    ]
    return "\n".join(lines) + "\n"


def promise_table(record) -> str:
    """One line per Promise: id, state, reason code and the number of Rabbits."""
    lines = []
    for p in record.promises:
        code = p.reason_code if p.reason_code else "-"
        lines.append(f"{p.promise_id}: {p.state} ({code}), {len(p.rabbits)} rabbits")
    return "\n".join(lines) + ("\n" if lines else "")


def run_plant(args: argparse.Namespace) -> int:
    try:
        plan = prepare(args)
        if not plan.confirm_credits:
            print(plan_text(plan), end="")
            print(CREDITS_LINE)
            return 2
        from redrabbit.planter import pipeline

        outcome = pipeline.run(plan)
        return int(outcome.exit_code)
    except InputError as exc:
        _err(str(exc))
        return 2
    except containment.ContainmentError as exc:
        _err(str(exc))
        return 1
    except HeadcountError as exc:
        _err(str(exc))
        return 1
