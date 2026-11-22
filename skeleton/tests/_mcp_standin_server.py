"""A Server built from the framework with stand-in tools. Test support only.

Run as ``python _mcp_standin_server.py``. It is also the server of Driver trial T4.

Tools:
- hold(seconds): a call that stays open for that long (ends early on shutdown).
- say(text): prints ``text`` to standard output (which the framework has moved to
  standard error) so a test can show that stray output never reaches the protocol.
- slowjob(heartbeat, block_at?, release?, seconds?): starts the slow child of
  _mcp_standins as a Job. ``block_at`` is "register" or "launch": the worker then
  waits inside that step until the file ``release`` exists.
- drill, plant: only record a start request (one line appended to the file named
  by the environment variable RR_STANDIN_RECORD). They start nothing.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))

from _mcp_standins import write_slow_child  # noqa: E402
from redrabbit.mcpserver.framework import (  # noqa: E402
    Server, ToolContext, ToolFault, ToolResult, ToolSpec,
)
from redrabbit.mcpserver.jobs import (  # noqa: E402
    DONE, FAILED, JobInfo, JobResult, JobTable, job_fields, new_job_id, render_fields,
)

_block: dict = {"register": None, "launch": None}


def _wait_for_file(path: str | None) -> None:
    if not path:
        return
    deadline = time.monotonic() + 60
    while not os.path.exists(path) and time.monotonic() < deadline:
        time.sleep(0.05)


def _hook(step: str):
    def hook() -> None:
        _wait_for_file(_block[step])
    return hook


def _hold(ctx: ToolContext, args: dict) -> ToolResult:
    end = time.monotonic() + float(args["seconds"])
    while time.monotonic() < end and not ctx.jobs.shutting_down:
        time.sleep(0.05)
    return ToolResult(f"held {args['seconds']}")


def _say(ctx: ToolContext, args: dict) -> ToolResult:
    print(args["text"])
    sys.stdout.flush()
    return ToolResult("said")


def _finish(info: JobInfo, exit_code: int, interrupted: bool, stderr_tail: str) -> JobResult:
    state = DONE if exit_code == 0 else FAILED
    fields = job_fields(info, state)
    fields["exit_code"] = exit_code
    return JobResult(state, render_fields(fields), state == FAILED)


def _slowjob(ctx: ToolContext, args: dict) -> ToolResult:
    jobs = ctx.jobs
    at = args.get("block_at")
    _block["register"] = args.get("release") if at == "register" else None
    _block["launch"] = args.get("release") if at == "launch" else None
    work = Path(args["heartbeat"]).parent
    argv = write_slow_child(work, Path(args["heartbeat"]), float(args.get("seconds", 60)))
    info = JobInfo(new_job_id(), "stand-in", str(work), None)
    job = jobs.register(info)
    jobs.launch(job, argv, _finish, ctx.ticket)
    return ToolResult(render_fields(job_fields(info, "running")), job_id=info.job_id)


def _recorder(name: str):
    def handler(ctx: ToolContext, args: dict) -> ToolResult:
        target = os.environ.get("RR_STANDIN_RECORD")
        if target:
            with open(target, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(name + "\n")
        return ToolResult(f"{name} start requested")
    return handler


def build_standin_server() -> Server:
    jobs = JobTable(before_register=_hook("register"), before_launch=_hook("launch"))
    tools = [
        ToolSpec("hold", "Stay open for some seconds.",
                 {"seconds": {"type": "number"}}, ("seconds",), _hold, read_only=True),
        ToolSpec("say", "Print text to standard output.",
                 {"text": {"type": "string"}}, ("text",), _say, read_only=True),
        ToolSpec("slowjob", "Start the slow child as a Job.",
                 {"heartbeat": {"type": "string"}, "block_at": {"type": "string"},
                  "release": {"type": "string"}, "seconds": {"type": "number"}},
                 ("heartbeat",), _slowjob, starts_job=True),
        ToolSpec("drill", "Record a drill start request.", {"task": {"type": "string"}},
                 (), _recorder("drill"), credit=lambda a: True, starts_job=False),
        ToolSpec("plant", "Record a plant start request.", {"task": {"type": "string"}},
                 (), _recorder("plant"), credit=lambda a: True, starts_job=False),
    ]
    return Server("redrabbit-standin", "0.0.0", tools, jobs)


def main() -> int:
    return build_standin_server().serve(sys.stdin.buffer)


if __name__ == "__main__":
    sys.exit(main())
