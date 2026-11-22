"""The Job_Table, the child runner and the shutdown steps (design D12 and D14).

One ``threading.Condition`` over one lock protects every start, wait, completion,
status, retention and shutdown operation. Finished Jobs stay for the life of the
process. Nothing here writes to standard output.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from redrabbit.mcpserver.consts import MAX_CAPTURE_BYTES

RUNNING = "running"
DONE = "done"
FAILED = "failed"

SERVER_STOPPING = "NOT STARTED: server stopping"
INTERRUPTED = "interrupted"
_TAIL_CHARS = 64 * 1024


class ToolFault(Exception):
    """A Tool_Error: the call fails, the Server goes on."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class JobInfo:
    job_id: str
    kind: str  # "drill" | "guard_drill" | "plant"
    out: str
    record_path: Optional[str]
    repo_head: Optional[str] = None
    repo_dirty: Optional[bool] = None
    allowance: Optional[tuple[str, str]] = None


@dataclass(frozen=True)
class JobResult:
    state: str  # "done" | "failed"
    text: str
    is_error: bool
    reason: Optional[str] = None


def new_job_id() -> str:
    return uuid.uuid4().hex


def job_fields(info: JobInfo, state: str) -> dict:
    """The fields that every answer holding a job_id carries (Requirements 7.11, 4.14)."""
    fields: dict = {
        "job_id": info.job_id,
        "state": state,
        "out": info.out,
        "record": info.record_path,
        "record_written": bool(info.record_path) and os.path.isfile(info.record_path),
        "metadata_only_allowance": (
            {"path": info.allowance[0], "task": info.allowance[1]} if info.allowance else None
        ),
    }
    if info.kind == "drill":
        fields["repo_head"] = info.repo_head
        fields["repo_dirty"] = info.repo_dirty
    return fields


def render_fields(fields: dict) -> str:
    return json.dumps(fields, ensure_ascii=False)


class Child(Protocol):
    pid: int

    def wait(self, timeout: Optional[float] = None) -> int: ...
    def terminate_tree(self) -> None: ...
    def join_readers(self, timeout: Optional[float] = None) -> None: ...
    def stderr_tail(self) -> str: ...
    def stdout_tail(self) -> str: ...


class ChildRun:
    """One Popen with stdin closed and both output streams drained into bounded tails."""

    def __init__(self, argv: list[str]) -> None:
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self._proc = subprocess.Popen(  # noqa: S603 - argument list, shell=False
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
        self.pid = self._proc.pid
        self._out: deque[str] = deque()
        self._err: deque[str] = deque()
        self._out_len = [0]
        self._err_len = [0]
        self._threads = [
            threading.Thread(
                target=self._drain, args=(self._proc.stdout, self._out, self._out_len), daemon=True
            ),
            threading.Thread(
                target=self._drain, args=(self._proc.stderr, self._err, self._err_len), daemon=True
            ),
        ]
        for t in self._threads:
            t.start()

    @staticmethod
    def _drain(stream, chunks: "deque[str]", size: list[int]) -> None:
        try:
            while True:
                data = stream.read(4096)
                if not data:
                    break
                chunks.append(data)
                size[0] += len(data)
                while size[0] - len(chunks[0]) >= _TAIL_CHARS:
                    size[0] -= len(chunks.popleft())
        except (OSError, ValueError):
            pass

    def wait(self, timeout: Optional[float] = None) -> int:
        return self._proc.wait(timeout)

    def join_readers(self, timeout: Optional[float] = None) -> None:
        for t in self._threads:
            t.join(timeout)

    def stdout_tail(self) -> str:
        return "".join(self._out)[-_TAIL_CHARS:]

    def stderr_tail(self) -> str:
        return "".join(self._err)[-_TAIL_CHARS:]

    def terminate_tree(self) -> None:
        proc = self._proc
        if proc.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                check=False,
                encoding="utf-8",
                errors="replace",
            )
        else:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            pass


class Ticket:
    """A call ticket: held from dispatch until the worker launches a child or aborts."""

    def __init__(self, table: "JobTable") -> None:
        self._table = table
        self._open = True

    def release(self) -> None:
        self._table._release_ticket(self)


class Job:
    """Fields are read and written only under the table lock."""

    def __init__(self, info: JobInfo) -> None:
        self.info = info
        self.state: str = RUNNING
        self.result: Optional[JobResult] = None
        self.child: Optional[Child] = None
        self.interrupt_requested = False
        self.watcher: Optional[threading.Thread] = None


# finish(info, exit_code, interrupted, stderr_tail) -> JobResult, runs outside the lock.
FinishFn = Callable[[JobInfo, int, bool, str], JobResult]


class JobTable:
    def __init__(
        self,
        runner: Callable[[list[str]], Child] = ChildRun,
        before_register: Optional[Callable[[], None]] = None,
        before_launch: Optional[Callable[[], None]] = None,
    ) -> None:
        self._runner = runner
        self._before_register = before_register
        self._before_launch = before_launch
        self._cond = threading.Condition(threading.Lock())
        self._jobs: dict[str, Job] = {}
        self._shutdown = False
        self._stop_started = False
        self._stop_finished = False
        self._stop_result: list[str] = []
        self._tickets: set[Ticket] = set()

    # ---- tickets -------------------------------------------------------
    def issue_ticket(self) -> Ticket:
        with self._cond:
            if self._shutdown:
                raise ToolFault(SERVER_STOPPING)
            ticket = Ticket(self)
            self._tickets.add(ticket)
            return ticket

    def _release_ticket(self, ticket: Ticket) -> None:
        with self._cond:
            if ticket in self._tickets:
                self._tickets.discard(ticket)
                self._cond.notify_all()

    @property
    def shutting_down(self) -> bool:
        with self._cond:
            return self._shutdown

    # ---- start ---------------------------------------------------------
    def register(self, info: JobInfo) -> Job:
        if self._before_register is not None:
            self._before_register()
        with self._cond:
            if self._shutdown:
                raise ToolFault(SERVER_STOPPING)
            for other in self._jobs.values():
                if other.state == RUNNING:
                    raise ToolFault(
                        f"a Job is already running: {other.info.job_id}. "
                        "Call the status tool for it, or wait until it ends."
                    )
            job = Job(info)
            self._jobs[info.job_id] = job
            return job

    def launch(self, job: Job, argv: list[str], finish: FinishFn, ticket: Ticket) -> None:
        try:
            if self._before_launch is not None:
                self._before_launch()
            with self._cond:
                if self._shutdown:
                    self._publish_locked(job, self._interrupted_result(job.info))
                    raise ToolFault(SERVER_STOPPING)
                try:
                    child = self._runner(list(argv))
                except OSError as exc:
                    text = job_fields(job.info, FAILED)
                    text["error"] = f"could not start the child: {exc}"
                    self._publish_locked(job, JobResult(FAILED, render_fields(text), True))
                    raise ToolFault(f"could not start the child: {exc}") from exc
                job.child = child
                watcher = threading.Thread(
                    target=self._watch, args=(job, child, finish), daemon=True
                )
                job.watcher = watcher
                watcher.start()
        finally:
            ticket.release()

    def _interrupted_result(self, info: JobInfo) -> JobResult:
        fields = job_fields(info, FAILED)
        fields["reason"] = INTERRUPTED
        fields["error"] = "the Server stopped before this Job finished"
        return JobResult(FAILED, render_fields(fields), True, INTERRUPTED)

    def _publish_locked(self, job: Job, result: JobResult) -> None:
        job.result = result
        job.state = result.state
        self._cond.notify_all()

    def _watch(self, job: Job, child: Child, finish: FinishFn) -> None:
        try:
            code = child.wait()
            child.join_readers(10)
        except Exception:  # noqa: BLE001 - a watcher never dies silently
            code = -1
        with self._cond:
            interrupted = job.interrupt_requested
        if interrupted:
            result = self._interrupted_result(job.info)
        else:
            try:
                result = finish(job.info, code, False, child.stderr_tail())
            except Exception as exc:  # noqa: BLE001
                fields = job_fields(job.info, FAILED)
                fields["error"] = f"could not build the result: {type(exc).__name__}"
                result = JobResult(FAILED, render_fields(fields), True)
        with self._cond:
            if job.interrupt_requested and result.reason != INTERRUPTED:
                result = self._interrupted_result(job.info)
            self._publish_locked(job, result)

    # ---- read ----------------------------------------------------------
    def wait(self, job_id: str, seconds: float) -> Job:
        with self._cond:
            job = self._lookup_locked(job_id)
            self._cond.wait_for(lambda: job.state != RUNNING, timeout=max(0, seconds))
            return job

    def snapshot(self, job_id: str) -> tuple[JobInfo, str, Optional[JobResult]]:
        with self._cond:
            job = self._lookup_locked(job_id)
            return job.info, job.state, job.result

    def _lookup_locked(self, job_id: str) -> Job:
        job = self._jobs.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise ToolFault(f"unknown job_id {job_id!r}: this Server process never started it")
        return job

    def running_job_id(self) -> Optional[str]:
        with self._cond:
            for job in self._jobs.values():
                if job.state == RUNNING:
                    return job.info.job_id
        return None

    # ---- shutdown (D12) ------------------------------------------------
    def stop_all(self, grace: int = 30) -> list[str]:
        with self._cond:
            if self._stop_started:
                self._cond.wait_for(lambda: self._stop_finished)
                return list(self._stop_result)
            self._stop_started = True
            self._shutdown = True  # step 1
            self._cond.notify_all()
            # step 2: workers that have not launched
            self._cond.wait_for(lambda: not self._tickets, timeout=grace)
            # step 3: snapshot and mark
            ended: list[str] = []
            targets: list[tuple[Job, Child]] = []
            for job in self._jobs.values():
                if job.state != RUNNING:
                    continue
                job.interrupt_requested = True
                ended.append(job.info.job_id)
                if job.child is None:
                    self._publish_locked(job, self._interrupted_result(job.info))
                else:
                    targets.append((job, job.child))
        for _job, child in targets:  # outside the lock
            try:
                child.terminate_tree()
            except Exception as exc:  # noqa: BLE001
                print(f"stop_all: could not end a child: {type(exc).__name__}", file=sys.stderr)
        for job, _child in targets:  # step 4
            watcher = job.watcher
            if watcher is not None:
                watcher.join(grace)
        live = "python -m redrabbit live list <repo>"
        for job_id in ended:  # step 5
            print(
                f"red-rabbit-mcp: Job {job_id} ended by shutdown; "
                f"leftover worktrees are named by `{live}`",
                file=sys.stderr,
            )
        try:
            sys.stderr.flush()
        except (OSError, ValueError):
            pass
        with self._cond:
            self._stop_result = ended
            self._stop_finished = True
            self._cond.notify_all()
        return list(ended)

    def live_children(self) -> int:
        """Number of registered children that have not exited (for serve's exit check)."""
        with self._cond:
            children = [j.child for j in self._jobs.values() if j.child is not None]
        count = 0
        for child in children:
            try:
                child.wait(0)
            except Exception:  # noqa: BLE001 - TimeoutExpired or a fake child still live
                count += 1
        return count


__all__ = [
    "RUNNING", "DONE", "FAILED", "SERVER_STOPPING", "INTERRUPTED", "MAX_CAPTURE_BYTES",
    "ToolFault", "JobInfo", "JobResult", "Job", "Ticket", "JobTable", "ChildRun",
    "job_fields", "render_fields", "new_job_id",
]
