"""The ``plant`` tool: runs ``python -m redrabbit plant`` as a Job (task 5.6).

It is registered by ``linetools.build_line_server`` only when ``redrabbit.planter``
exists. It is always a Credit_Tool_Call. The Job has no record (``record`` is null and
``record_written`` is false). The flag names come from ``childcmd.plant_argv``.
"""

from __future__ import annotations

from pathlib import Path

from redrabbit.mcpserver import argcheck, childcmd
from redrabbit.mcpserver.consts import DEFAULT_WAIT_SECONDS, MAX_STDERR_TAIL_CHARS
from redrabbit.mcpserver.framework import ToolContext, ToolResult, ToolSpec
from redrabbit.mcpserver.jobs import (
    DONE,
    FAILED,
    RUNNING,
    JobInfo,
    JobResult,
    ToolFault,
    job_fields,
    new_job_id,
    render_fields,
)

PER_PROMISE_MIN = 1  # the planter CLI accepts 1 to 10 (planter.cli.PER_PROMISE_MIN/MAX)
PER_PROMISE_MAX = 10
_STR = {"type": "string"}
PLANT_PROPERTIES: dict = {
    "repo": _STR,
    "spec": _STR,
    "out": _STR,
    "confirm_credits": {"type": "boolean"},
    "per_promise": {"type": "integer", "minimum": PER_PROMISE_MIN, "maximum": PER_PROMISE_MAX},
    "promise": {"type": "array", "items": _STR},
    "controls": {"type": "boolean"},
    "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 120},
}
# confirm_credits is not required: a missing flag is the same as false (NOT STARTED, check 6).
PLANT_REQUIRED = ("repo", "spec", "out")


class _Shape:
    properties = PLANT_PROPERTIES
    required = PLANT_REQUIRED


def _check_counts_and_promises(ctx: argcheck.CheckContext) -> None:
    v = ctx.values
    if "per_promise" in v:
        n = v["per_promise"]
        if isinstance(n, bool) or not isinstance(n, int) or not PER_PROMISE_MIN <= n <= PER_PROMISE_MAX:
            raise ToolFault(
                f"argument per_promise must be an integer from {PER_PROMISE_MIN} to {PER_PROMISE_MAX}"
            )
    if "controls" in v and not isinstance(v["controls"], bool):
        raise ToolFault("argument controls must be of type boolean")
    if "promise" in v:
        items = v["promise"]
        if not items or any(not isinstance(i, str) or i == "" for i in items):
            raise ToolFault("argument promise must hold non-empty strings")
        if len(set(items)) != len(items):
            raise ToolFault("argument promise names an entry twice")


_CHECKS = [
    argcheck.check_shape,
    argcheck.check_path_values,
    argcheck.check_absolute,
    argcheck.check_numbers,
    _check_counts_and_promises,
    argcheck.check_credits,
    argcheck.check_existence,
    argcheck.check_out_argument,
]


def _always_credit(args: dict) -> bool:
    return True


def _finish(info: JobInfo, exit_code: int, interrupted: bool, stderr_tail: str) -> JobResult:
    if exit_code != 0:
        fields = job_fields(info, FAILED)
        fields["exit_code"] = exit_code
        fields["stderr"] = stderr_tail[-MAX_STDERR_TAIL_CHARS:]
        return JobResult(FAILED, render_fields(fields), True)
    return JobResult(DONE, render_fields(job_fields(info, DONE)), False)


def _handler(ctx: ToolContext, arguments: dict) -> ToolResult:
    jobs = ctx.jobs
    cc = argcheck.CheckContext(spec=_Shape, arguments=arguments, credit_flag=_always_credit)
    v = argcheck.run_checks(_CHECKS, cc)
    out = Path(v["out"])
    info = JobInfo(
        job_id=new_job_id(),
        kind="plant",
        out=str(out),
        record_path=None,
    )
    argv = childcmd.plant_argv(
        v["repo"], v["spec"], str(out),
        per_promise=v.get("per_promise"), promise=v.get("promise"),
        controls=v.get("controls") is True,
        confirm_credits=v.get("confirm_credits") is True,  # check_credits passed: explicit true
    )
    job = jobs.register(info)
    out.mkdir(parents=True, exist_ok=True)
    jobs.launch(job, argv, _finish, ctx.ticket)
    jobs.wait(info.job_id, v.get("wait_seconds", DEFAULT_WAIT_SECONDS))
    snap_info, state, result = jobs.snapshot(info.job_id)
    if state == RUNNING or result is None:
        return ToolResult(render_fields(job_fields(snap_info, RUNNING)), job_id=info.job_id)
    return ToolResult(result.text, is_error=result.is_error, job_id=info.job_id)


def plant_spec() -> ToolSpec:
    return ToolSpec(
        name="plant",
        description=(
            "Run the planter on a spec in a throwaway worktree. Starts a Job and waits up to "
            "wait_seconds; call drill_status while it runs. It starts kiro-cli and costs "
            "credits, so confirm_credits must be true. controls is a boolean; per_promise is 1 to 10."
        ),
        properties=PLANT_PROPERTIES,
        required=PLANT_REQUIRED,
        handler=_handler,
        credit=_always_credit,
        starts_job=True,
    )
