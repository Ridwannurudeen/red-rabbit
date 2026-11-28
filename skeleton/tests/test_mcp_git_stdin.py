"""The metadata Git calls of the real Line_Server must not touch the protocol pipe.

The Server reads MCP lines from its standard input. On Windows a Git child that inherits
that pipe can hang while the reader thread is blocked on it. The main test starts the real
``python -m redrabbit.mcpserver`` child, keeps its standard input pipe open and silent
(no further bytes, no close) while real ``drill`` and ``task_promises`` calls run, and
requires an answer within a short timeout. The calls stop at an input check, so no drill,
no kiro-cli and no agent is ever started. A small temporary repository is the only fixture.

The Server's process tree is read from the process table itself (a Toolhelp snapshot on
Windows, ``/proc`` on Linux) and walked here in Python. A table that cannot be read raises
InventoryError, so "no children" and "gone" are never reported when the answer is unknown.
Only the Server is ended through its own Popen handle. Every other process is ended through
``kill_if_same``, which first checks that its pid still names the process that was found.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _gitutil import git, make_repo, remove_tree  # noqa: E402
from _mcp_client import McpClient  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

SKELETON = Path(__file__).resolve().parent.parent
ANSWER_TIMEOUT = 25.0
CLOSE_SECONDS = 30.0
CLOSE_GRACE = 15.0  # McpClient.close() also joins each pipe reader for up to 5 s
GONE_SECONDS = 10.0
SPEC = "specs/s"
REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. WHEN the value is read THEN the system SHALL give 1\n"
)
TASKS = "# Plan\n\n- [ ] 1.1 Read the value\n  - _Requirements: 1_\n"
DIFF = "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"


# ------------------------------------------------------------------ process table


class InventoryError(RuntimeError):
    """The process table could not be read, so nothing is known about the processes in it."""


class Proc(NamedTuple):
    parent: int
    start: int | None  # creation stamp; None when the process is there but cannot be read
    name: str


UNKNOWN = Proc(0, None, "")

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260),
        ]

    for _fn, _result, _args in (
        ("CreateToolhelp32Snapshot", wintypes.HANDLE, [wintypes.DWORD, wintypes.DWORD]),
        ("Process32FirstW", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_Entry)]),
        ("Process32NextW", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_Entry)]),
        ("OpenProcess", wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]),
        ("GetProcessTimes", wintypes.BOOL, [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4),
        ("TerminateProcess", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]),
        ("WaitForSingleObject", wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD]),
        ("CloseHandle", wintypes.BOOL, [wintypes.HANDLE]),
    ):
        getattr(_K32, _fn).restype = _result
        getattr(_K32, _fn).argtypes = _args

    _QUERY = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    _SYNCHRONIZE = 0x00100000
    _TERMINATE = 0x0001
    _NO_SUCH_PROCESS = 87  # ERROR_INVALID_PARAMETER: OpenProcess got a pid that names nothing
    _NO_MORE_FILES = 18
    _SIGNALED = 0  # WAIT_OBJECT_0: the process has exited

    def _open(pid: int, access: int):
        """A handle to ``pid``, or None when no process has that pid.

        Raises OSError when the process is there but cannot be opened (access denied, for
        example): that is not the same as gone.
        """
        handle = _K32.OpenProcess(access, False, pid)
        if handle:
            return handle
        err = ctypes.get_last_error()
        if err == _NO_SUCH_PROCESS:
            return None
        raise ctypes.WinError(err)

    def _created(handle) -> int:
        times = [ctypes.c_uint64() for _ in range(4)]
        if not _K32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        return times[0].value

    def _read_table() -> dict[int, Proc]:
        snap = _K32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        table: dict[int, Proc] = {}
        try:
            entry = _Entry()
            entry.dwSize = ctypes.sizeof(entry)
            more = _K32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                pid = int(entry.th32ProcessID)
                start: int | None = None
                running = pid != 0  # pid 0 is the idle process, not a real one
                if running:
                    try:
                        handle = _open(pid, _QUERY | _SYNCHRONIZE)
                    except OSError:
                        handle = 0  # there, but it cannot be read: its start stays None
                    if handle is None:
                        running = False  # it ended after the snapshot was taken
                    elif handle:
                        try:
                            if _K32.WaitForSingleObject(handle, 0) == _SIGNALED:
                                running = False  # it has exited; only a handle keeps it listed
                            else:
                                start = _created(handle)
                        finally:
                            _K32.CloseHandle(handle)
                if running:
                    table[pid] = Proc(int(entry.th32ParentProcessID), start, entry.szExeFile)
                more = _K32.Process32NextW(snap, ctypes.byref(entry))
            err = ctypes.get_last_error()
            if err != _NO_MORE_FILES:
                raise ctypes.WinError(err)
        finally:
            _K32.CloseHandle(snap)
        return table

else:

    def _stat(pid: int) -> tuple[str, Proc] | None:
        """(state, Proc) from ``/proc/<pid>/stat``, or None when no process has that pid."""
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except (FileNotFoundError, ProcessLookupError):
            return None
        head, _, tail = text.rpartition(")")
        rest = tail.split()
        return rest[0], Proc(int(rest[1]), int(rest[19]), head.partition("(")[2])

    def _read_table() -> dict[int, Proc]:
        table: dict[int, Proc] = {}
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                found = _stat(int(entry))
                if found is not None and found[0] not in ("Z", "X"):  # a zombie runs nothing
                    table[int(entry)] = found[1]
        return table


def process_table() -> dict[int, Proc]:
    """pid -> Proc for every running process. Raises InventoryError when it cannot be read."""
    try:
        table = _read_table()
    except (OSError, ValueError, IndexError) as exc:
        raise InventoryError(f"the process table cannot be read: {exc}") from exc
    if table.get(os.getpid(), UNKNOWN).start is None:
        raise InventoryError("the process table does not show this test process: it is incomplete")
    return table


def start_of(pid: int) -> int:
    """The start stamp of the running process ``pid``. Raises InventoryError when unknown."""
    start = process_table().get(pid, UNKNOWN).start
    if start is None:
        raise InventoryError(f"process {pid} is not running or cannot be read")
    return start


def descendants(table: dict[int, Proc], root: int, root_start: int) -> dict[int, Proc]:
    """Every process below ``root`` in ``table``, parents before children.

    ``root`` must still be in the table as the process that started at ``root_start``. A
    child is followed only when it started no earlier than its parent: an older process that
    names the parent's pid got that link from an earlier process with the same pid. Each pid
    is visited once, so even a cycle of such stale links ends. A process that names a tree
    member as its parent but cannot be read is kept with start None and not followed, so it
    is reported rather than dropped.
    """
    if table.get(root, UNKNOWN).start != root_start:
        raise InventoryError(f"process {root} is no longer the one that started at {root_start}")
    children: dict[int, list[int]] = {}
    for pid, proc in table.items():
        children.setdefault(proc.parent, []).append(pid)
    found: dict[int, Proc] = {}
    todo = [(root, root_start)]
    while todo:
        parent, parent_start = todo.pop(0)
        for pid in sorted(children.get(parent, ())):
            proc = table[pid]
            if pid == root or pid in found:
                continue
            if proc.start is None:
                found[pid] = proc
            elif proc.start >= parent_start:
                found[pid] = proc
                todo.append((pid, proc.start))
    return found


def still_running(procs: dict[int, Proc]) -> dict[int, Proc]:
    """Those of ``procs`` still running: the same pid and start, or a pid that cannot be read."""
    if not procs:
        return {}
    table = process_table()
    return {pid: p for pid, p in procs.items() if pid in table and table[pid].start in (p.start, None)}


def wait_until_gone(procs: dict[int, Proc]) -> dict[int, Proc]:
    """Those of ``procs`` still running after polling for up to GONE_SECONDS."""
    deadline = time.monotonic() + GONE_SECONDS
    left = still_running(procs)
    while left and time.monotonic() < deadline:
        time.sleep(0.1)
        left = still_running(left)
    return left


def kill_if_same(pid: int, start: int) -> bool:
    """End ``pid`` only while it is still the process that started at ``start``.

    True when this call ended it. False when it had already gone: it exited, or its pid now
    names another process, which is left alone. Raises OSError when it is still there but
    cannot be ended, for example because access is denied.
    """
    if sys.platform == "win32":
        handle = _open(pid, _TERMINATE | _QUERY | _SYNCHRONIZE)
        if handle is None:
            return False
        try:
            if _created(handle) != start or _K32.WaitForSingleObject(handle, 0) == _SIGNALED:
                return False
            # A process that is already exiting (a job ending it, for example) refuses
            # TerminateProcess with "access denied"; it counts as ended once it has exited.
            terminated = bool(_K32.TerminateProcess(handle, 1))
            err = ctypes.get_last_error()
            if _K32.WaitForSingleObject(handle, int(CLOSE_SECONDS * 1000)) != _SIGNALED:
                if not terminated:
                    raise ctypes.WinError(err)
                raise OSError(f"process {pid} did not end within {CLOSE_SECONDS}s of TerminateProcess")
            return terminated
        finally:
            _K32.CloseHandle(handle)
    try:  # a pidfd pins the process, so the check and the signal reach the same one
        fd: int | None = os.pidfd_open(pid)
    except ProcessLookupError:
        return False
    except (AttributeError, OSError):  # no pidfd support: check, then signal by pid
        fd = None
    try:
        found = _stat(pid)
        if found is None or found[0] in ("Z", "X") or found[1].start != start:
            return False
        try:
            if fd is not None:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return False
        return True
    finally:
        if fd is not None:
            os.close(fd)


def end_all(procs: dict[int, Proc]) -> list[str]:
    """End each of ``procs`` that is still the process found. Never raises; returns what happened.

    A process that cannot be read (start None) is reported and left alone.
    """
    notes: list[str] = []
    known: dict[int, Proc] = {}
    for pid, p in procs.items():
        label = f"{p.name} (pid {pid})"
        if p.start is None:
            notes.append(f"{label} names a process of the tree as its parent but cannot be read; left alone")
            continue
        known[pid] = p
        try:
            ended = kill_if_same(pid, p.start)
        except OSError as exc:
            notes.append(f"{label} could not be ended: {exc}")
        else:
            notes.append(f"{label} {'was killed' if ended else 'had already ended'}")
    try:
        left = wait_until_gone(known)
    except InventoryError as exc:
        notes.append(f"whether they ended is unknown: {exc}")
    else:
        notes += [f"{p.name} (pid {pid}) is still running" for pid, p in left.items()]
    return notes


def stop_tree(proc: subprocess.Popen, root_start: int | None) -> list[str]:
    """End ``proc`` and every process below it. Never raises; returns what was done.

    The tree is read while ``proc`` still runs, because on Linux its children are re-parented
    once it ends. ``proc`` itself is ended through its own Popen handle and everything below
    it through kill_if_same, so a pid that may have been recycled is never signalled.
    """
    notes: list[str] = []
    tree: dict[int, Proc] = {}
    if proc.poll() is not None:
        notes.append(
            f"process {proc.pid} had already exited with code {proc.returncode}; "
            "processes it may have left behind could not be looked for"
        )
    else:
        try:
            if root_start is None:
                raise InventoryError(f"the start time of process {proc.pid} was never read")
            tree = descendants(process_table(), proc.pid, root_start)
        except InventoryError as exc:
            notes.append(f"the processes below process {proc.pid} are unknown: {exc}")
        try:
            proc.kill()
        except OSError as exc:
            notes.append(f"process {proc.pid} could not be killed: {exc}")
    try:
        notes.append(f"process {proc.pid} ended with exit code {proc.wait(timeout=CLOSE_SECONDS)}")
    except subprocess.TimeoutExpired:
        notes.append(f"process {proc.pid} did not end within {CLOSE_SECONDS}s")
    return notes + end_all(tree)


# ------------------------------------------------------------------ process helper checks

# The Server (100) with two children that both have children, one great-grandchild, an
# unrelated family, and an older process that names the Server's pid as its parent because an
# earlier process had that pid.
TABLE = {
    1: Proc(0, 1, "init"),
    100: Proc(1, 50, "python.exe"),
    101: Proc(100, 60, "git.exe"),
    102: Proc(100, 61, "git.exe"),
    103: Proc(101, 70, "git.exe"),
    104: Proc(101, 71, "sh.exe"),
    105: Proc(102, 72, "git.exe"),
    106: Proc(105, 80, "less.exe"),
    200: Proc(1, 55, "editor.exe"),
    201: Proc(200, 56, "helper.exe"),
    300: Proc(100, 40, "older.exe"),
    301: Proc(300, 45, "older-child.exe"),
}


def test_descendants_follow_every_branch_parents_first():
    assert list(descendants(TABLE, 100, 50)) == [101, 102, 103, 104, 105, 106]
    assert list(descendants(TABLE, 102, 61)) == [105, 106]
    assert descendants(TABLE, 106, 80) == {}


def test_descendants_end_on_a_cycle_and_report_an_unreadable_child_without_following_it():
    table = {
        10: Proc(11, 5, "a.exe"),
        11: Proc(10, 5, "b.exe"),  # 10 and 11 name each other as parent: stale links
        12: Proc(11, None, "locked.exe"),  # below the tree, but it cannot be read
        13: Proc(12, 9, "below-locked.exe"),
    }
    assert descendants(table, 10, 5) == {11: table[11], 12: table[12]}


def test_descendants_refuse_a_root_that_is_gone_or_now_another_process():
    with pytest.raises(InventoryError):
        descendants({}, 100, 50)
    with pytest.raises(InventoryError):
        descendants({100: Proc(1, 90, "new.exe")}, 100, 50)


def test_an_unreadable_process_table_is_an_error_never_an_empty_answer(monkeypatch):
    def unreadable():
        raise PermissionError(13, "Permission denied")

    monkeypatch.setitem(globals(), "_read_table", unreadable)
    for ask in (
        process_table,
        lambda: start_of(os.getpid()),
        lambda: still_running({os.getpid(): Proc(0, 1, "x")}),
    ):
        with pytest.raises(InventoryError, match="cannot be read"):
            ask()
    monkeypatch.setitem(globals(), "_read_table", lambda: {1: Proc(0, 1, "init")})
    with pytest.raises(InventoryError, match="incomplete"):
        process_table()


def _sleeper() -> subprocess.Popen:
    """A Python child that runs until its standard input is closed."""
    return subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
    )


def _finish(proc: subprocess.Popen) -> None:
    """Let a sleeper end by closing its standard input; kill it only if it does not."""
    if proc.stdin is not None and not proc.stdin.closed:
        proc.stdin.close()
    try:
        proc.wait(timeout=CLOSE_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def test_kill_if_same_leaves_an_exited_or_replaced_process_alone():
    proc = _sleeper()
    try:
        start = start_of(proc.pid)
        assert kill_if_same(proc.pid, start + 1) is False  # the pid now names another process
        assert proc.poll() is None and still_running({proc.pid: Proc(0, start, "sleeper")})
    finally:
        _finish(proc)
    assert kill_if_same(proc.pid, start) is False  # it has exited: nothing to end, no error
    assert still_running({proc.pid: Proc(0, start, "sleeper")}) == {}


def test_stop_tree_on_a_root_that_already_exited_signals_nothing(monkeypatch):
    proc = _sleeper()
    try:
        start = start_of(proc.pid)
    finally:
        _finish(proc)
    signalled: list[int] = []
    monkeypatch.setitem(globals(), "kill_if_same", lambda pid, start: signalled.append(pid) or True)
    notes = stop_tree(proc, start)
    assert signalled == [] and "already exited" in notes[0], notes


def test_stop_tree_still_ends_the_root_when_the_table_cannot_be_read(monkeypatch):
    def unreadable():
        raise OSError(5, "Access is denied")

    proc = _sleeper()
    try:
        start = start_of(proc.pid)
        monkeypatch.setitem(globals(), "_read_table", unreadable)
        notes = stop_tree(proc, start)
        assert proc.poll() is not None, notes
        assert any("are unknown" in n and "cannot be read" in n for n in notes), notes
    finally:
        monkeypatch.undo()
        _finish(proc)


# Each level starts two children until depth 0, prints every pid it started, then waits.
NODE = (
    "import json, subprocess, sys, time\n"
    "depth, code = int(sys.argv[1]), sys.argv[2]\n"
    "pids = []\n"
    "for _ in range(2 if depth else 0):\n"
    "    child = subprocess.Popen([sys.executable, '-c', code, str(depth - 1), code],\n"
    "                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,\n"
    "                             encoding='utf-8', errors='replace')\n"
    "    pids += [child.pid] + json.loads(child.stdout.readline())\n"
    "print(json.dumps(pids), flush=True)\n"
    "time.sleep(120)\n"
)


def test_stop_tree_ends_a_branching_tree_and_leaves_a_bystander_running():
    bystander = _sleeper()
    root = subprocess.Popen(
        [sys.executable, "-c", NODE, "2", NODE], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace",
    )
    start = None
    try:
        start = start_of(root.pid)
        started = json.loads(root.stdout.readline())
        assert len(started) == 6
        tree = descendants(process_table(), root.pid, start)
        assert set(started) <= set(tree) and bystander.pid not in tree
        readable = {pid: p for pid, p in tree.items() if p.start is not None}
        notes = stop_tree(root, start)
        assert root.poll() is not None and still_running(readable) == {}, notes
        assert sum("was killed" in n or "had already ended" in n for n in notes) == len(readable), notes
        assert bystander.poll() is None, notes
        assert still_running({bystander.pid: Proc(0, start_of(bystander.pid), "bystander")}), notes
    finally:
        if root.poll() is None:
            stop_tree(root, start)
        root.stdout.close()
        _finish(bystander)


# ------------------------------------------------------------------ the Git calls


@pytest.fixture
def world():
    repo, _ = make_repo({
        "mod.py": "VALUE = 1\n",
        f"{SPEC}/requirements.md": REQUIREMENTS,
        f"{SPEC}/tasks.md": TASKS,
    })
    rabbits = repo.parent / (repo.name + "-rabbits")
    rabbits.mkdir()
    try:
        yield repo, rabbits
    finally:
        remove_tree(repo)
        remove_tree(rabbits)


def test_each_metadata_git_call_closes_git_stdin_and_patch_id_keeps_its_input(world, monkeypatch):
    from redrabbit import inputs
    from redrabbit.mcpserver import allowance, linetools
    from redrabbit.replay import _patch_id

    repo, _ = world
    calls: list[tuple[list[str], dict]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        calls.append((list(argv), kwargs))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    top, sha = inputs.resolve_repo(repo)  # redrabbit.replay._git, twice
    inputs.read_requirements(repo, sha, Path(SPEC))  # git rev-parse, cat-file -s, cat-file blob
    (repo / SPEC / "tasks.md").write_text(TASKS.replace("- [ ]", "- [x]"), encoding="utf-8", newline="\n")
    assert allowance.metadata_allowance(repo, SPEC, "1.1") is not None  # git status, ls-files, the blob
    assert linetools._git_status_paths(top) == [f"{SPEC}/tasks.md"]  # git status, ls-files
    # Each status first finds the gitlinks whose git dirs it checks and lists the filter
    # drivers and config hooks it switches off, then the gitlinks whose folders it reads too.
    status = ["rev-parse", "ls-files", "config", "rev-parse", "status", "ls-files"]
    blob = ["rev-parse", "cat-file", "cat-file"]
    assert [_subcommand(argv) for argv, _ in calls] == ["rev-parse", "rev-parse", *blob, *status, *blob, *status]
    assert all(argv[:2] == ["git", "--no-pager"] and kw.get("stdin") == subprocess.DEVNULL
               for argv, kw in calls), calls

    calls.clear()
    assert _patch_id(repo, DIFF, "x.diff")
    [(argv, kw)] = calls
    assert argv[:2] == ["git", "--no-pager"] and argv[-2:] == ["patch-id", "--stable"]
    assert kw["input"] == DIFF.encode("utf-8")
    assert "stdin" not in kw  # the diff is the input: nothing else may be given as stdin


def _subcommand(argv: list[str]) -> str:
    """The git command of a hardened argv: the first word after ``git --no-pager`` and its ``-c`` pairs."""
    i = 2
    while argv[i] == "-c":
        i += 2
    return argv[i]


def _call(client: McpClient, name: str, arguments: dict) -> str:
    rid = client.request("tools/call", {"name": name, "arguments": arguments})
    try:
        answer = client.read_json(timeout=ANSWER_TIMEOUT)
    except TimeoutError:
        pytest.fail(f"{name} gave no answer in {ANSWER_TIMEOUT}s while the protocol pipe was open")
    assert answer["id"] == rid
    return answer["result"]["content"][0]["text"]


def _close_client(client: McpClient) -> tuple[int | None, str | None]:
    """McpClient.close(), run where it cannot hang the test: (exit code, None) or (None, problem).

    close() ends by closing the Server's pipes, and closing a pipe blocks while a reader thread
    still waits on it, which lasts as long as a leftover process holds the pipe's other end.
    """
    outcome: list = []

    def close() -> None:
        try:
            outcome.append(client.close(timeout=CLOSE_SECONDS))
        except BaseException as exc:  # handed to the test thread below, never lost
            outcome.append(exc)

    worker = threading.Thread(target=close, daemon=True)
    worker.start()
    worker.join(CLOSE_SECONDS + CLOSE_GRACE)
    if not outcome:
        return None, f"McpClient.close() did not return within {CLOSE_SECONDS + CLOSE_GRACE}s"
    if isinstance(outcome[0], BaseException):
        return None, f"McpClient.close() raised {outcome[0]!r}"
    return outcome[0], None


def _stop_after_failure(client: McpClient, root_start: int | None) -> list[str]:
    """End the Server and its tree after a failure. Never raises.

    The test's own failure stays the one reported; these lines are added to it as notes.
    """
    notes = [f"the Server is process {client.proc.pid}"]
    try:
        notes += stop_tree(client.proc, root_start)
    except Exception as exc:  # a fault in the cleanup must not replace the test's own failure
        notes.append(f"stop_tree raised {exc!r}")
        try:
            client.proc.kill()
        except OSError as kill_exc:
            notes.append(f"kill() raised {kill_exc!r}")
    code, problem = _close_client(client)
    notes.append(problem or f"McpClient.close() returned exit code {code}")
    return notes


@contextlib.contextmanager
def server_cleanup(client: McpClient):
    """Yield the Server's start stamp; on any failure inside, end its tree and note what happened.

    The failure raised inside the block is the one reported. Each cleanup line is added to it
    as a note, including the steps that did not work.
    """
    root_start: int | None = None
    try:
        root_start = start_of(client.proc.pid)
        yield root_start
    except BaseException as exc:
        for note in _stop_after_failure(client, root_start):
            exc.add_note(f"cleanup: {note}")
        raise


def _close_server(client: McpClient, root_start: int, below: dict[int, Proc]) -> tuple[int | None, list[str]]:
    """Close the Server's stdin, wait for it to exit and check what ran below it.

    McpClient.close() kills only the Server itself after its timeout and leaves the processes
    below it running, so the wait happens here first, while the tree can still be read.
    """
    problems: list[str] = []
    try:
        client.proc.stdin.close()
    except OSError:
        pass
    try:
        client.proc.wait(timeout=CLOSE_SECONDS)
    except subprocess.TimeoutExpired:
        problems.append(f"the Server did not exit within {CLOSE_SECONDS}s of its stdin closing")
        problems += stop_tree(client.proc, root_start)
    else:
        problems += _leftovers(below)
    code, problem = _close_client(client)
    return code, problems + ([problem] if problem else [])


def _leftovers(below: dict[int, Proc]) -> list[str]:
    """Problems with the processes that ran below the idle Server, once the Server has exited.

    Each must end by itself within GONE_SECONDS. One that does not, one that cannot be read,
    and a table that cannot be read are all problems. Anything still running is then ended.
    """
    unread = [
        f"{p.name} (pid {pid}) names the Server's tree as its parent but cannot be read"
        for pid, p in below.items() if p.start is None
    ]
    known = {pid: p for pid, p in below.items() if p.start is not None}
    try:
        left = wait_until_gone(known)
    except InventoryError as exc:
        return unread + [f"whether the processes below the Server ended is unknown: {exc}"] + end_all(known)
    still = [f"{p.name} (pid {pid}) still runs after the Server exited" for pid, p in left.items()]
    return unread + still + (end_all(left) if left else [])


# A stand-in for a wedged Server: it never answers, and its child inherits the protocol pipes,
# so they stay open while the child runs.
HOLDER = (
    "import subprocess, sys, time\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'],\n"
    "                 stdin=subprocess.DEVNULL, encoding='utf-8', errors='replace')\n"
    "print('ready', file=sys.stderr, flush=True)\n"
    "time.sleep(120)\n"
)


def _holder_tree(client: McpClient, root_start: int) -> dict[int, Proc]:
    """The processes below a HOLDER client once its child has started."""
    deadline = time.monotonic() + CLOSE_SECONDS
    while not any("ready" in line for line in client.stderr_lines):
        assert time.monotonic() < deadline and client.proc.poll() is None, client.stderr_lines
        time.sleep(0.05)
    tree = descendants(process_table(), client.proc.pid, root_start)
    assert tree and all(p.start is not None for p in tree.values()), tree
    return tree


def test_a_timeout_keeps_its_failure_and_the_cleanup_ends_the_pipe_holding_tree(monkeypatch):
    monkeypatch.setitem(globals(), "ANSWER_TIMEOUT", 0.5)
    client = McpClient([sys.executable, "-c", HOLDER])
    tree: dict[int, Proc] = {}
    with pytest.raises(pytest.fail.Exception, match="drill gave no answer") as caught:
        with server_cleanup(client) as root_start:
            tree = _holder_tree(client, root_start)
            _call(client, "drill", {})
    notes = caught.value.__notes__
    assert client.proc.poll() is not None and still_running(tree) == {}, notes
    assert any("McpClient.close() returned exit code" in n for n in notes), notes


def test_a_cleanup_step_that_fails_is_noted_and_the_failure_stays_the_same(monkeypatch):
    def denied(pid: int, start: int) -> bool:
        raise PermissionError(13, "Access is denied (simulated)")

    for name, value in (("ANSWER_TIMEOUT", 0.5), ("CLOSE_SECONDS", 2.0), ("CLOSE_GRACE", 1.0),
                        ("GONE_SECONDS", 0.5)):
        monkeypatch.setitem(globals(), name, value)
    client = McpClient([sys.executable, "-c", HOLDER])
    tree: dict[int, Proc] = {}
    try:
        with pytest.raises(pytest.fail.Exception, match="drill gave no answer") as caught:
            with server_cleanup(client) as root_start:
                tree = _holder_tree(client, root_start)
                monkeypatch.setitem(globals(), "kill_if_same", denied)
                _call(client, "drill", {})
        notes = caught.value.__notes__
        assert sum("could not be ended" in n and "simulated" in n for n in notes) == len(tree), notes
        # Whether close() could finish depends on whether killing the Server took its child
        # with it (the Windows venv launcher does); either way the outcome is written down.
        assert any("McpClient.close() returned" in n or "did not return" in n for n in notes), notes
    finally:
        monkeypatch.undo()
        end_all(tree)  # the real kill_if_same: nothing of the stand-in is left running
        assert client.proc.poll() is not None and still_running(tree) == {}


def test_metadata_git_calls_answer_while_the_protocol_pipe_stays_open(world, tmp_path):
    repo, rabbits = world
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SKELETON) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    client = McpClient([sys.executable, "-m", "redrabbit.mcpserver"], env=env, cwd=tmp_path)
    with server_cleanup(client) as root_start:
        client.handshake()
        # The pipe stays open: this client never writes or closes between the calls below.
        base = {"repo": str(repo), "spec": SPEC, "rabbits": str(rabbits), "gates": ["examples"]}

        # resolve_repo (rev-parse) and read_requirements (git show) run before this refusal.
        text = _call(client, "drill", {**base, "criteria": ["no-such-id"]})
        assert "no-such-id" in text and "1" in text, text

        # A dirty tracked file that is not a checkbox flip: status and show both run, then refuse.
        (repo / SPEC / "tasks.md").write_text(TASKS + "\nextra line\n", encoding="utf-8", newline="\n")
        text = _call(client, "drill", {**base, "require_clean": True, "task": "1.1"})
        assert text.startswith("NOT STARTED:") and "tasks.md" in text, text
        text = _call(client, "drill", {**base, "require_clean": True})
        assert text.startswith("NOT STARTED:"), text

        text = _call(client, "task_promises", {"repo": str(repo), "spec": SPEC, "task": "1.1"})
        assert "matched" in text, text

        assert git(repo, "status", "--porcelain").stdout.strip().endswith("tasks.md")
        # The Server is idle: whatever runs below it now must end once it exits.
        below = descendants(process_table(), client.proc.pid, root_start)
    code, problems = _close_server(client, root_start, below)
    assert code == 0 and not problems, f"exit code {code}; " + "; ".join(problems)
