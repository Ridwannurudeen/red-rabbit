"""Argument checking for tool calls (design "Argument checking", Requirement 3).

The checks run in one fixed order and the first fault is reported as a ``ToolFault``.
Checks 1 to 5 are pure. Checks 6 to 10 only read (``os.stat``, read-only ``git``).
Only the last check (the filtered Rabbit_Folder) may write, and it is supplied by the
caller as a hook, so no check before it creates a folder, starts a Job or a child.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from redrabbit import inputs
from redrabbit.mcpserver.consts import (
    MAX_PATH_CHARS,
    MAX_TASK_CHARS,
    MAX_TIMEOUT_SECONDS,
    MAX_WAIT_SECONDS,
)
from redrabbit.mcpserver.jobs import ToolFault

# Path arguments that must be absolute; ``spec`` may be relative to the Repo.
ABSOLUTE_PATH_ARGS = ("repo", "project", "rabbits", "out", "record", "reviewer_agent")
PATH_ARGS = ABSOLUTE_PATH_ARGS + ("spec",)

_JSON_TYPES: dict = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


# ---------------------------------------------------------------- pure helpers


def check_path(name: str, value: object, *, absolute: bool) -> Path:
    """A path argument: a string, not empty, short, no NUL, absolute when required."""
    if not isinstance(value, str):
        raise ToolFault(f"argument {name} must be a string")
    if value == "":
        raise ToolFault(f"argument {name} is empty")
    if len(value) > MAX_PATH_CHARS:
        raise ToolFault(f"argument {name} is longer than {MAX_PATH_CHARS} characters")
    if "\x00" in value:
        raise ToolFault(f"argument {name} contains a NUL character")
    path = Path(value)
    if absolute and not path.is_absolute():
        raise ToolFault(f"argument {name} must be an absolute path: {value!r}")
    return path


def check_wait(value: object) -> int:
    """``wait_seconds``: an integer from 0 to MAX_WAIT_SECONDS (a boolean is not one)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolFault("argument wait_seconds must be an integer")
    if value < 0 or value > MAX_WAIT_SECONDS:
        raise ToolFault(f"argument wait_seconds must be from 0 to {MAX_WAIT_SECONDS}")
    return value


def check_timeout(value: object) -> float:
    """``timeout``: a finite number greater than 0 and at most MAX_TIMEOUT_SECONDS."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolFault("argument timeout must be a number")
    if not math.isfinite(value) or value <= 0 or value > MAX_TIMEOUT_SECONDS:
        raise ToolFault(f"argument timeout must be greater than 0 and at most {MAX_TIMEOUT_SECONDS}")
    return float(value)


def is_inside(path: "Path | str", root: "Path | str") -> bool:
    """True when ``path`` is ``root`` or lies below it, after resolving links and ``..``."""
    p = os.path.normcase(os.path.realpath(path))
    r = os.path.normcase(os.path.realpath(root))
    if p == r:
        return True
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:  # different drives
        return False


def check_out(out: Optional[Path], anchor: Path, label: str = "repo") -> Optional[Path]:
    """``out``: outside the anchor, and not an existing file or non-empty folder."""
    if out is None:
        return None
    real = Path(os.path.realpath(out))
    if is_inside(real, anchor):
        raise ToolFault(
            f"argument out must be outside the {label}: out is {str(out)!r}, "
            f"the {label} is {str(anchor)!r}"
        )
    if real.exists():
        if not real.is_dir():
            raise ToolFault(f"argument out is an existing file: {str(out)!r}")
        if any(real.iterdir()):
            raise ToolFault(f"argument out is a non-empty folder: {str(out)!r}")
    return real


def _check_names_list(name: str, value: list) -> None:
    if not value:
        raise ToolFault(f"argument {name} is empty")
    for item in value:
        if not isinstance(item, str) or item == "":
            raise ToolFault(f"argument {name} must hold non-empty strings")
    if len(set(value)) != len(value):
        raise ToolFault(f"argument {name} names an entry twice")


def check_task(value: object) -> str:
    if not isinstance(value, str):
        raise ToolFault("argument task must be a string")
    if value == "" or len(value) > MAX_TASK_CHARS or any(c.isspace() for c in value):
        raise ToolFault(
            f"argument task must be 1 to {MAX_TASK_CHARS} characters with no white space"
        )
    return value


# ---------------------------------------------------------------- the checks


@dataclass
class CheckContext:
    spec: "object"  # a ToolSpec
    arguments: object
    values: dict = field(default_factory=dict)  # arguments after check 1
    repo_head: Optional[str] = None
    # Hooks supplied by the caller (tasks 2.2, 2.3). A hook raises ToolFault to refuse.
    credit_flag: Callable[[dict], bool] = lambda args: False
    clean_tree: Optional[Callable[["CheckContext"], None]] = None
    rabbit_filter: Optional[Callable[["CheckContext"], None]] = None  # the only side effect


def check_shape(ctx: CheckContext) -> None:
    """1. Object, no missing, no undeclared property, right JSON types."""
    arguments = ctx.arguments
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolFault("arguments must be a JSON object")
    spec = ctx.spec
    for name in spec.required:
        if name not in arguments:
            raise ToolFault(f"missing required argument: {name}")
    for name, value in arguments.items():
        schema = spec.properties.get(name)
        if schema is None:
            raise ToolFault(f"undeclared argument: {name}")
        kind = schema.get("type")
        if name == "confirm_credits":
            continue  # type judged by check 6 (a non-boolean is "not confirmed")
        if kind in _JSON_TYPES and not _JSON_TYPES[kind](value):
            raise ToolFault(f"argument {name} must be of type {kind}")
    ctx.values = dict(arguments)


def check_path_values(ctx: CheckContext) -> None:
    """2. Each path argument: a string, not empty, short, no NUL."""
    for name in PATH_ARGS:
        if name in ctx.values:
            check_path(name, ctx.values[name], absolute=False)


def check_absolute(ctx: CheckContext) -> None:
    """3. The absolute-path rule (``spec`` may be relative to the Repo)."""
    for name in ABSOLUTE_PATH_ARGS:
        if name in ctx.values:
            check_path(name, ctx.values[name], absolute=True)


def check_numbers(ctx: CheckContext) -> None:
    """4. ``wait_seconds`` and ``timeout``."""
    if "wait_seconds" in ctx.values:
        check_wait(ctx.values["wait_seconds"])
    if "timeout" in ctx.values:
        check_timeout(ctx.values["timeout"])


def check_lists_and_task(ctx: CheckContext) -> None:
    """5. gates, seeds, criteria, rules and task."""
    v = ctx.values
    if "gates" in v:
        _check_names_list("gates", v["gates"])
        try:
            inputs.check_gate_names(v["gates"])
        except inputs.InputError as exc:
            raise ToolFault(f"argument gates: {exc}") from exc
    if "seeds" in v:
        seeds = v["seeds"]
        if not seeds:
            raise ToolFault("argument seeds is empty")
        if any(isinstance(s, bool) or not isinstance(s, int) for s in seeds):
            raise ToolFault("argument seeds must hold integers")
        try:
            inputs.check_seeds(seeds)
        except inputs.InputError as exc:
            raise ToolFault(f"argument seeds: {exc}") from exc
    if "criteria" in v:
        _check_names_list("criteria", v["criteria"])
    if "rules" in v:
        rules = v["rules"]
        for item in rules:
            if not isinstance(item, str) or item == "":
                raise ToolFault("argument rules must hold non-empty strings")
        if len(set(rules)) != len(rules):
            raise ToolFault("argument rules names an entry twice")
    if "task" in v:
        check_task(v["task"])


def check_credits(ctx: CheckContext) -> None:
    """6. A Credit_Tool_Call needs ``confirm_credits`` true."""
    flag = ctx.values.get("confirm_credits")
    if ctx.credit_flag(ctx.values) and flag is not True:
        raise ToolFault(
            "NOT STARTED: this call can spend Kiro credits. "
            "Set confirm_credits to true to run it."
        )
    if "confirm_credits" in ctx.values and not isinstance(flag, bool):
        raise ToolFault("argument confirm_credits must be of type boolean")


def check_existence(ctx: CheckContext) -> None:
    """7. The Repo, project, rabbits, spec, record and reviewer agent exist."""
    v = ctx.values
    for name in ("repo", "project", "rabbits"):
        if name in v and not Path(v[name]).is_dir():
            raise ToolFault(f"argument {name} is not an existing folder: {v[name]!r}")
    if "project" in v and not (Path(v["project"]) / ".git").exists():
        raise ToolFault(f"argument project holds no .git entry: {v['project']!r}")
    if "spec" in v:
        spec = Path(v["spec"])
        if not spec.is_absolute() and "repo" in v:
            spec = Path(v["repo"]) / spec
        if not spec.is_dir():
            raise ToolFault(f"argument spec is not an existing folder: {v['spec']!r}")
    for name in ("record", "reviewer_agent"):
        if name in v and not Path(v[name]).is_file():
            raise ToolFault(f"argument {name} is not an existing file: {v[name]!r}")


def check_out_argument(ctx: CheckContext) -> None:
    """8. ``out`` lies outside the Repo and is not an existing file or non-empty folder."""
    v = ctx.values
    if "out" not in v:
        return
    anchor = v.get("repo", v.get("project"))
    if anchor is None:
        return
    check_out(Path(v["out"]), Path(anchor))


def check_criteria_at_head(ctx: CheckContext) -> None:
    """9. ``criteria`` against the Requirements_File at HEAD (read-only git)."""
    v = ctx.values
    if "criteria" not in v:
        return
    try:
        top, head = inputs.resolve_repo(Path(v["repo"]))
        info = inputs.read_requirements(top, head, Path(v["spec"]))
    except inputs.InputError as exc:
        raise ToolFault(str(exc)) from exc
    ids = [p.id for p in info.criteria]
    for cid in v["criteria"]:
        if cid not in ids:
            raise ToolFault(
                f"criterion {cid!r} is not in the requirements; the ids are: {', '.join(ids)}"
            )


def check_clean_tree(ctx: CheckContext) -> None:
    """10. Clean-tree check (read-only git); the caller supplies the logic."""
    if ctx.clean_tree is not None:
        ctx.clean_tree(ctx)


def check_rabbit_filter(ctx: CheckContext) -> None:
    """11. The filtered Rabbit_Folder. The only check that may write."""
    if ctx.rabbit_filter is not None:
        ctx.rabbit_filter(ctx)


LINE_DRILL_CHECKS: list = [
    check_shape,
    check_path_values,
    check_absolute,
    check_numbers,
    check_lists_and_task,
    check_credits,
    check_existence,
    check_out_argument,
    check_criteria_at_head,
    check_clean_tree,
    check_rabbit_filter,
]

# Checks that may have a side effect. Only the last check of the list may be in it.
SIDE_EFFECT_CHECKS = frozenset({"check_rabbit_filter"})


def run_checks(checks: list, ctx: CheckContext) -> dict:
    """Run the checks in order; the first ToolFault ends the run."""
    for check in checks:
        check(ctx)
    return ctx.values


def check_arguments(spec, arguments: object) -> dict:
    """Pure checks 1 to 5 for any tool: shape, paths, numbers, lists, task."""
    ctx = CheckContext(spec=spec, arguments=arguments)
    run_checks(LINE_DRILL_CHECKS[:5], ctx)
    return ctx.values
