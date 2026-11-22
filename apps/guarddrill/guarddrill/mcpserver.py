"""The Guard_Server: ``guard_drill``, ``guard_drill_status``, ``guard_map``.

It builds on the framework in ``redrabbit.mcpserver`` and registers only the Guard
tools. There is no tool for ``live`` or ``compare``, and no tool starts ``kiro-cli``.
The drill runs as a child process (``python -m guarddrill drill``); the result is read
from the Guard_Record the child wrote, never from the child's text.
"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Optional

from guarddrill import textutil
from guarddrill.cli import MAP_NAME
from guarddrill.guardmap import render_map
from guarddrill.record import RecordError, load_record
from guarddrill.runner import RECORD_NAME
from redrabbit.mcpserver import argcheck, childcmd
from redrabbit.mcpserver.consts import (
    DEFAULT_WAIT_SECONDS,
    MAX_STDERR_TAIL_CHARS,
    OUT_PARENT_NAME,
)
from redrabbit.mcpserver.__main__ import package_version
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
from redrabbit.mcpserver.summary import guard_summary

SERVER_NAME = "guarddrill"
USAGE = "usage: guarddrill-mcp (takes no arguments; speaks MCP on standard input and output)"
MAX_RECORD_BYTES = 16_777_216

_WAIT_PROP = {"type": "integer", "minimum": 0, "maximum": 120}
_STR = {"type": "string"}


class _Shape:
    """The part of a ToolSpec that the argument checker reads."""

    def __init__(self, properties: dict, required: tuple) -> None:
        self.properties = properties
        self.required = required


def _answer(jobs: JobTable, job_id: str) -> ToolResult:
    info, state, result = jobs.snapshot(job_id)
    if state == RUNNING or result is None:
        return ToolResult(render_fields(job_fields(info, RUNNING)), job_id=job_id)
    return ToolResult(result.text, is_error=result.is_error, job_id=job_id)


def _wait(args: dict) -> int:
    return args.get("wait_seconds", DEFAULT_WAIT_SECONDS)


# ---------------------------------------------------------------- guard_drill

GUARD_DRILL_PROPERTIES: dict = {
    "project": _STR,
    "out": _STR,
    "timeout": {"type": "number", "exclusiveMinimum": 0, "maximum": 3600},
    "rules": {"type": "array", "items": _STR},
    "confirm_credits": {"type": "boolean"},
    "wait_seconds": _WAIT_PROP,
}
GUARD_DRILL_REQUIRED = ("project",)
_DRILL_SHAPE = _Shape(GUARD_DRILL_PROPERTIES, GUARD_DRILL_REQUIRED)


def check_guard_out(ctx: argcheck.CheckContext) -> None:
    """``out`` is outside the project (``textutil.check_output_path``) and unused."""
    v = ctx.values
    if "out" not in v:
        return
    try:
        textutil.check_output_path(Path(v["out"]), Path(v["project"]))
    except ValueError as exc:
        raise ToolFault(f"argument out must be outside the project: {exc}") from exc
    argcheck.check_out(Path(v["out"]), Path(v["project"]), "project")


GUARD_DRILL_CHECKS: list = [
    argcheck.check_shape,
    argcheck.check_path_values,
    argcheck.check_absolute,
    argcheck.check_numbers,
    argcheck.check_lists_and_task,
    argcheck.check_credits,  # confirm_credits: type only; no Guard call is a Credit_Tool_Call
    argcheck.check_existence,
    check_guard_out,
]


def _guard_drill_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    cc = argcheck.CheckContext(spec=_DRILL_SHAPE, arguments=arguments)
    v = argcheck.run_checks(GUARD_DRILL_CHECKS, cc)
    jobs = ctx.jobs
    created_out: Optional[Path] = None
    if "out" in v:
        out = Path(v["out"])
    else:
        out = Path(tempfile.gettempdir()) / OUT_PARENT_NAME / secrets.token_hex(16)
        created_out = out
    info = JobInfo(
        job_id=new_job_id(),
        kind="guard_drill",
        out=str(out),
        record_path=str(out / RECORD_NAME),
    )
    argv = childcmd.guard_argv(v["project"], str(out), v.get("timeout"), v.get("rules"))

    def finish(i: JobInfo, exit_code: int, interrupted: bool, stderr_tail: str) -> JobResult:
        return _finish_guard_drill(i, exit_code, stderr_tail)

    job = jobs.register(info)
    try:
        out.mkdir(parents=True, exist_ok=True)
        jobs.launch(job, argv, finish, ctx.ticket)
    except BaseException:
        if created_out is not None:
            try:
                created_out.rmdir()
            except OSError:
                pass
        raise
    jobs.wait(info.job_id, _wait(v))
    return _answer(jobs, info.job_id)


def _finish_guard_drill(info: JobInfo, exit_code: int, stderr_tail: str) -> JobResult:
    if exit_code != 0:
        fields = job_fields(info, FAILED)
        fields["exit_code"] = exit_code
        fields["stderr"] = stderr_tail[-MAX_STDERR_TAIL_CHARS:]
        return JobResult(FAILED, render_fields(fields), True)
    try:
        record = load_record(Path(info.record_path))
        summary = guard_summary(record)
    except (RecordError, OSError, ValueError, KeyError, TypeError) as exc:
        fields = job_fields(info, FAILED)
        fields["error"] = f"the drill ended with code 0 but its record is unusable: {exc}"
        return JobResult(FAILED, render_fields(fields), True)
    # A layer appears only for an entry whose stored result has one.
    for entry in summary["entries"]:
        if entry.get("layer") is None:
            entry.pop("layer", None)
    fields = job_fields(info, DONE)
    out = Path(info.out)
    files = {"record": out / RECORD_NAME, "map_text": out / MAP_NAME}
    fields["files"] = {k: str(p) for k, p in files.items()}
    fields["summary"] = summary
    return JobResult(DONE, render_fields(fields), False)


def guard_drill_spec() -> ToolSpec:
    return ToolSpec(
        name="guard_drill",
        description=(
            "Drill the guards of a git project in an offline hook replay: workspace hooks, "
            "permission rules and the git hooks layer. Needs no Kiro login and spends no "
            "credits. Starts a Job and waits up to wait_seconds; call guard_drill_status while "
            "it is running. confirm_credits is accepted and ignored."
        ),
        properties=GUARD_DRILL_PROPERTIES,
        required=GUARD_DRILL_REQUIRED,
        handler=_guard_drill_handler,
        starts_job=True,
    )


# ---------------------------------------------------------------- guard_drill_status

STATUS_PROPERTIES: dict = {"job_id": _STR, "wait_seconds": _WAIT_PROP}
STATUS_REQUIRED = ("job_id",)
_STATUS_SHAPE = _Shape(STATUS_PROPERTIES, STATUS_REQUIRED)


def _status_handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    v = argcheck.check_arguments(_STATUS_SHAPE, arguments)
    ctx.jobs.wait(v["job_id"], _wait(v))
    return _answer(ctx.jobs, v["job_id"])


def guard_drill_status_spec() -> ToolSpec:
    return ToolSpec(
        name="guard_drill_status",
        description=(
            "Report a Job of this Server process, waiting up to wait_seconds for it to end. "
            "A finished Job returns the same answer every time."
        ),
        properties=STATUS_PROPERTIES,
        required=STATUS_REQUIRED,
        handler=_status_handler,
        read_only=True,
    )


# ---------------------------------------------------------------- guard_map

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
        return ToolResult(render_map(load_record(path)))
    except (RecordError, ValueError, KeyError, TypeError) as exc:
        raise ToolFault(f"record {str(path)!r}: {exc}") from exc


def guard_map_spec() -> ToolSpec:
    return ToolSpec(
        name="guard_map",
        description="Render the text Guard_Map of a stored Guard_Record. Writes no file.",
        properties=MAP_PROPERTIES,
        required=MAP_REQUIRED,
        handler=_map_handler,
        read_only=True,
    )


# ---------------------------------------------------------------- the server


def build_guard_server(jobs: Optional[JobTable] = None, version: Optional[str] = None) -> Server:
    """Build the Guard_Server. It lists only the three Guard tools."""
    tools = [guard_drill_spec(), guard_drill_status_spec(), guard_map_spec()]
    if version is None:
        version = package_version(
            "guarddrill", Path(__file__).resolve().parents[1] / "pyproject.toml"
        )
    return Server(SERVER_NAME, version, tools, jobs if jobs is not None else JobTable())


def main(argv: Optional[list[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        sys.stderr.write(USAGE + "\n")
        sys.stderr.flush()
        return 2
    return build_guard_server().serve(sys.stdin.buffer)


if __name__ == "__main__":
    sys.exit(main())
