"""The Line tools and the Line_Server: ``drill``, ``drill_status``, ``task_promises``, ``map``.

``plant`` is registered only through one guarded registry line (design D6); its
module ``plantool.py`` is a later task. Every tool checks its arguments with
``argcheck`` first. The drill itself runs as a child process (design D3), and the
summary is read from the record file the child wrote, never from its text.
"""

from __future__ import annotations

import importlib.util
import os
import secrets
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

from redrabbit import _guard, inputs
from redrabbit.drillcmd import DEFAULT_GATES, HTML_NAME, RECORD_NAME, TEXT_NAME, red_baseline_lines
from redrabbit.inputs import InputError
from redrabbit.maptext import render_text
from redrabbit.mcpserver import argcheck, childcmd, critfilter
from redrabbit.mcpserver.allowance import metadata_allowance
from redrabbit.mcpserver.consts import (
    DEFAULT_WAIT_SECONDS,
    MAX_CHANGED_PATHS_LISTED,
    MAX_STDERR_TAIL_CHARS,
    OUT_PARENT_NAME,
)
from redrabbit.mcpserver.framework import Server, ToolContext, ToolResult, ToolSpec
from redrabbit.mcpserver.jobs import (
    DONE,
    FAILED,
    RUNNING,
    JobInfo,
    JobResult,
    JobTable,
    ToolFault,
    job_fields,
    new_job_id,
    render_fields,
)
from redrabbit.mcpserver.summary import drill_summary
from redrabbit.mcpserver.taskpromises import TaskNotFound, build_task_promises
from redrabbit.parser import parse_requirements
from redrabbit.rendercmd import load_record

SERVER_NAME = "redrabbit"
MAX_RECORD_BYTES = 16_777_216

_WAIT_PROP = {"type": "integer", "minimum": 0, "maximum": 120}
_STR = {"type": "string"}


class _Shape:
    """The part of a ToolSpec that the argument checker reads."""

    def __init__(self, properties: dict, required: tuple) -> None:
        self.properties = properties
        self.required = required


# ---------------------------------------------------------------- shared helpers


def _answer(jobs: JobTable, job_id: str) -> ToolResult:
    """The answer for a Job: the running fields, or the stored final result."""
    info, state, result = jobs.snapshot(job_id)
    if state == RUNNING or result is None:
        return ToolResult(render_fields(job_fields(info, RUNNING)), job_id=job_id)
    return ToolResult(result.text, is_error=result.is_error, job_id=job_id)


def _wait(args: dict) -> int:
    return args.get("wait_seconds", DEFAULT_WAIT_SECONDS)


def _git_status_paths(top: Path) -> list[str]:
    """Changed paths from read-only ``git status``, inside gitlink folders too; raises ToolFault when git fails."""
    try:
        proc = _guard.run_git(
            ["status", "--porcelain=v1", "-z", "--untracked-files=all"], str(top), protected=True,
            timeout=_guard.STATUS_TIMEOUT_SECONDS,
        )
        inner = _guard.submodule_changes(str(top), timeout=_guard.STATUS_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolFault(f"cannot run git: {exc}") from exc
    if proc.returncode != 0 or inner is None:
        raise ToolFault(f"git status failed in {str(top)!r}")
    paths: list[str] = []
    entries = [e for e in proc.stdout.split("\0") if e]
    skip = False
    for entry in entries:
        if skip:  # the original path that follows a rename or copy entry
            skip = False
            continue
        if entry[0] in "RC" or entry[1] in "RC":
            skip = True
        paths.append(entry[3:])
    return paths + [path for _, path in inner]


def _abs_spec(repo: str, spec: str) -> Path:
    p = Path(spec)
    return p if p.is_absolute() else Path(repo) / p


# ---------------------------------------------------------------- drill

DRILL_PROPERTIES: dict = {
    "repo": _STR,
    "spec": _STR,
    "rabbits": _STR,
    "out": _STR,
    "gates": {"type": "array", "items": {"type": "string", "enum": list(inputs.GATE_NAMES)}},
    "seeds": {"type": "array", "items": {"type": "integer"}},
    "reviewer_agent": _STR,
    "criteria": {"type": "array", "items": _STR},
    "require_clean": {"type": "boolean"},
    "task": _STR,
    "confirm_credits": {"type": "boolean"},
    "wait_seconds": _WAIT_PROP,
}
DRILL_REQUIRED = ("repo", "spec", "rabbits")
_DRILL_SHAPE = _Shape(DRILL_PROPERTIES, DRILL_REQUIRED)


def _drill_is_credit(args: dict) -> bool:
    gates = args.get("gates")
    return inputs.gates_spend_credits(DEFAULT_GATES if gates is None else gates)


def _drill_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    jobs = ctx.jobs
    state: dict = {"head": None, "dirty": None, "allowance": None, "filtered": None}

    def clean_tree(cc: argcheck.CheckContext) -> None:
        v = cc.values
        try:
            top, head = inputs.resolve_repo(Path(v["repo"]))
        except InputError as exc:
            raise ToolFault(str(exc)) from exc
        changed = _git_status_paths(top)
        state["head"], state["dirty"] = head[:12], bool(changed)
        if v.get("require_clean") is True and changed:
            task = v.get("task")
            allowance = None
            if task is not None:
                allowance = metadata_allowance(top, _abs_spec(v["repo"], v["spec"]), task)
            if allowance is None:
                listed = changed[:MAX_CHANGED_PATHS_LISTED]
                more = len(changed) - len(listed)
                tail = f" (and {more} more)" if more > 0 else ""
                raise ToolFault(
                    "NOT STARTED: require_clean is true and the Repo has changes: "
                    + ", ".join(listed) + tail
                )
            state["allowance"] = (allowance.path, allowance.task)

    def rabbit_filter(cc: argcheck.CheckContext) -> None:
        v = cc.values
        if "criteria" not in v:
            return
        dest = critfilter.new_filter_dest()
        try:
            matched = critfilter.filter_rabbits(Path(v["rabbits"]), v["criteria"], dest)
        except InputError as exc:
            critfilter.remove_filter_dest(dest)
            raise ToolFault(str(exc)) from exc
        except OSError as exc:
            critfilter.remove_filter_dest(dest)
            raise ToolFault(f"cannot filter the rabbits: {exc}") from exc
        if not matched:
            critfilter.remove_filter_dest(dest)
            missing = ", ".join(v["criteria"])
            raise ToolFault(f"NOT TESTED: no rabbit names these criteria: {missing}")
        state["filtered"] = dest

    cc = argcheck.CheckContext(
        spec=_DRILL_SHAPE,
        arguments=arguments,
        credit_flag=_drill_is_credit,
        clean_tree=clean_tree,
        rabbit_filter=rabbit_filter,
    )
    try:
        v = argcheck.run_checks(argcheck.LINE_DRILL_CHECKS, cc)
        return _start_drill(jobs, ctx, v, state)
    except BaseException:
        if state["filtered"] is not None and not state.get("handed_over"):
            critfilter.remove_filter_dest(state["filtered"])
        raise


def _start_drill(jobs: JobTable, ctx: ToolContext, v: dict, state: dict) -> ToolResult:
    created_out: Optional[Path] = None
    if "out" in v:
        out = Path(v["out"])
    else:
        out = Path(tempfile.gettempdir()) / OUT_PARENT_NAME / secrets.token_hex(16)
        created_out = out
    record_path = out / RECORD_NAME
    spec = _abs_spec(v["repo"], v["spec"])
    filtered: Optional[Path] = state["filtered"]
    rabbits = str(filtered) if filtered is not None else v["rabbits"]
    info = JobInfo(
        job_id=new_job_id(),
        kind="drill",
        out=str(out),
        record_path=str(record_path),
        repo_head=state["head"],
        repo_dirty=state["dirty"],
        allowance=state["allowance"],
    )
    argv = childcmd.drill_argv(
        v["repo"], str(spec), rabbits, str(out),
        gates=v.get("gates"), seeds=v.get("seeds"), reviewer_agent=v.get("reviewer_agent"),
        confirm_credits=v.get("confirm_credits") is True and _drill_is_credit(v),
    )

    def finish(i: JobInfo, exit_code: int, interrupted: bool, stderr_tail: str) -> JobResult:
        try:
            return _finish_drill(i, exit_code, stderr_tail)
        finally:
            if filtered is not None:
                critfilter.remove_filter_dest(filtered)

    job = jobs.register(info)
    state["handed_over"] = True  # from here the Job (or the failure below) removes the folder
    try:
        out.mkdir(parents=True, exist_ok=True)
        jobs.launch(job, argv, finish, ctx.ticket)
    except BaseException:
        if filtered is not None:
            critfilter.remove_filter_dest(filtered)
        if created_out is not None:
            try:
                created_out.rmdir()
            except OSError:
                pass
        raise
    jobs.wait(info.job_id, _wait(v))
    return _answer(jobs, info.job_id)


def _finish_drill(info: JobInfo, exit_code: int, stderr_tail: str) -> JobResult:
    if exit_code != 0:
        fields = job_fields(info, FAILED)
        fields["exit_code"] = exit_code
        fields["stderr"] = stderr_tail[-MAX_STDERR_TAIL_CHARS:]
        if exit_code == 3:
            fields["notice"] = "NOT RATED: a gate baseline was red."
            try:
                lines = red_baseline_lines(load_record(Path(info.record_path)))
            except (InputError, OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
                fields["error"] = f"cannot read the red baseline notice from the drill record: {type(exc).__name__}"
            else:
                if lines:
                    fields["notice"] = "\n".join(lines)
        return JobResult(FAILED, render_fields(fields), True)
    try:
        record = load_record(Path(info.record_path))
        summary = drill_summary(record)
    except (InputError, OSError, ValueError, KeyError, TypeError) as exc:
        fields = job_fields(info, FAILED)
        fields["error"] = f"the drill ended with code 0 but its record is unusable: {type(exc).__name__}"
        return JobResult(FAILED, render_fields(fields), True)
    fields = job_fields(info, DONE)
    out = Path(info.out)
    files = {
        "record": out / RECORD_NAME,
        "map_text": out / TEXT_NAME,
        "map_html": out / HTML_NAME,
    }
    fields["files"] = {k: str(p) for k, p in files.items() if p.is_file()}
    fields["summary"] = summary
    return JobResult(DONE, render_fields(fields), False)


def drill_spec() -> ToolSpec:
    return ToolSpec(
        name="drill",
        description=(
            "Plant the known rabbits of a spec in a throwaway worktree and send them through "
            "the project's gates. Starts a Job and waits up to wait_seconds; call drill_status "
            "while it is running. The default gates include reviewer, which starts kiro-cli "
            "and costs credits, so the call needs confirm_credits true unless gates leaves "
            "reviewer out."
        ),
        properties=DRILL_PROPERTIES,
        required=DRILL_REQUIRED,
        handler=_drill_handler,
        credit=_drill_is_credit,
        starts_job=True,
    )


# ---------------------------------------------------------------- drill_status

STATUS_PROPERTIES: dict = {"job_id": _STR, "wait_seconds": _WAIT_PROP}
STATUS_REQUIRED = ("job_id",)
_STATUS_SHAPE = _Shape(STATUS_PROPERTIES, STATUS_REQUIRED)


def _status_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    v = argcheck.check_arguments(_STATUS_SHAPE, arguments)
    ctx.jobs.wait(v["job_id"], _wait(v))
    return _answer(ctx.jobs, v["job_id"])


def drill_status_spec() -> ToolSpec:
    return ToolSpec(
        name="drill_status",
        description=(
            "Report a Job of this Server process, waiting up to wait_seconds for it to end. "
            "A finished Job returns the same answer every time."
        ),
        properties=STATUS_PROPERTIES,
        required=STATUS_REQUIRED,
        handler=_status_handler,
        read_only=True,
    )


# ---------------------------------------------------------------- task_promises

PROMISES_PROPERTIES: dict = {"repo": _STR, "spec": _STR, "task": _STR}
PROMISES_REQUIRED = ("repo", "spec", "task")
_PROMISES_SHAPE = _Shape(PROMISES_PROPERTIES, PROMISES_REQUIRED)
_PROMISES_CHECKS = [
    argcheck.check_shape,
    argcheck.check_path_values,
    argcheck.check_absolute,
    argcheck.check_lists_and_task,
    argcheck.check_existence,
]


def _read_text(path: Path, label: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        raise ToolFault(f"cannot read {label} {str(path)!r}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ToolFault(f"{label} {str(path)!r} is not valid UTF-8") from exc


def _promises_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    cc = argcheck.CheckContext(spec=_PROMISES_SHAPE, arguments=arguments)
    v = argcheck.run_checks(_PROMISES_CHECKS, cc)
    spec = _abs_spec(v["repo"], v["spec"])
    tasks_text = _read_text(spec / "tasks.md", "tasks.md")
    req_text = _read_text(spec / "requirements.md", "requirements.md")
    ids = [p.id for p in parse_requirements(req_text).promises]
    try:
        found = build_task_promises(tasks_text, ids, v["task"])
    except TaskNotFound as exc:
        raise ToolFault(str(exc)) from exc
    return ToolResult(render_fields({
        "task": found.task,
        "matched": list(found.matched),
        "unmatched": list(found.unmatched),
        "requirements_source": found.requirements_source,
    }))


def task_promises_spec() -> ToolSpec:
    return ToolSpec(
        name="task_promises",
        description=(
            "Split the _Requirements: line of one task in tasks.md (working tree) into "
            "matched criterion ids and unmatched tokens."
        ),
        properties=PROMISES_PROPERTIES,
        required=PROMISES_REQUIRED,
        handler=_promises_handler,
        read_only=True,
    )


# ---------------------------------------------------------------- map

MAP_PROPERTIES: dict = {"record": _STR}
MAP_REQUIRED = ("record",)
_MAP_SHAPE = _Shape(MAP_PROPERTIES, MAP_REQUIRED)
_MAP_CHECKS = [
    argcheck.check_shape,
    argcheck.check_path_values,
    argcheck.check_absolute,
    argcheck.check_existence,
]


def _map_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    cc = argcheck.CheckContext(spec=_MAP_SHAPE, arguments=arguments)
    v = argcheck.run_checks(_MAP_CHECKS, cc)
    path = Path(v["record"])
    try:
        size = os.stat(path).st_size
    except OSError as exc:
        raise ToolFault(f"cannot read record {str(path)!r}: {exc}") from exc
    if size > MAX_RECORD_BYTES:
        raise ToolFault(f"record {str(path)!r} is larger than {MAX_RECORD_BYTES} bytes")
    try:
        return ToolResult(render_text(load_record(path)))
    except (InputError, ValueError, KeyError, TypeError) as exc:
        raise ToolFault(f"record {str(path)!r}: {exc}") from exc


def map_spec() -> ToolSpec:
    return ToolSpec(
        name="map",
        description="Render the text Promise_Map of a stored drill record. Writes no file.",
        properties=MAP_PROPERTIES,
        required=MAP_REQUIRED,
        handler=_map_handler,
        read_only=True,
    )


# ---------------------------------------------------------------- plant (conditional)


def _plant_spec() -> Optional[ToolSpec]:
    """The ``plant`` ToolSpec from ``plantool.py`` (task 5.6), or None while it is absent."""
    try:
        from redrabbit.mcpserver.plantool import plant_spec  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        return None
    return plant_spec()


def _planter_present() -> bool:
    try:
        return importlib.util.find_spec("redrabbit.planter") is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------- the server


def build_line_server(
    jobs: Optional[JobTable] = None,
    find_planter: Callable[[], bool] = _planter_present,
    version: Optional[str] = None,
) -> Server:
    """Build the Line_Server. It lists no Guard tool."""
    registry: list[tuple[str, Callable[[], Optional[ToolSpec]], Callable[[], bool]]] = [
        ("drill", drill_spec, lambda: True),
        ("drill_status", drill_status_spec, lambda: True),
        ("task_promises", task_promises_spec, lambda: True),
        ("map", map_spec, lambda: True),
        ("plant", _plant_spec, find_planter),  # present only when redrabbit.planter is found
    ]
    tools = []
    for _name, make, enabled in registry:
        if enabled():
            spec = make()
            if spec is not None:
                tools.append(spec)
    if version is None:
        from redrabbit.mcpserver.__main__ import package_version

        version = package_version()
    return Server(SERVER_NAME, version, tools, jobs if jobs is not None else JobTable())
