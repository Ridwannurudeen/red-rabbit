"""The live list: one file per live rabbit or running agent.

The list is the folder ``<git common dir>/red-rabbit/live/``. While it holds any
entry, or cannot be read, every containment layer treats a rabbit as live.
Removal is always by exact name; nothing here uses wildcards or recursion.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, NamedTuple

from redrabbit import _guard

LIVE_SUBPATH = ("red-rabbit", "live")
ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
ID_RE = re.compile(ID_PATTERN)
SUFFIX = ".live"
BASELINE_NAME = "baseline.json"
MARKER_ENV = "RR_LIVE_RUN"
_active_entries: set[Path] = set()
_entry_lock = threading.RLock()
# This runner's marker. On Linux every command it launches inherits it (see launch).
_run_marker = uuid.uuid4().hex
# Linux: the cgroup every launched command joins while an entry is active, or None.
_cgroup: Path | None = None
REPLACE_RETRY_SECONDS = 1.0
# Far above any real entry or ownership record (one recorded process is about 100 bytes).
FILE_LIMIT_BYTES = 8 << 20


class LiveListError(OSError):
    """A bad id, a name clash or a folder problem seen by the engine."""


def read_regular(path: Path | str, limit: int = FILE_LIMIT_BYTES) -> bytes:
    """The bytes of ``path``, which must be a regular file of at most ``limit`` bytes.

    For files other code of this user may have replaced: a final symlink is not
    followed (``lstat`` first, and ``O_NOFOLLOW`` where it exists), and a FIFO, socket,
    device or folder is refused without waiting on it (``O_NONBLOCK``, then ``fstat``
    of what was opened). Raises ValueError for anything but a small regular file and
    OSError (FileNotFoundError when it is missing) when it cannot be read.
    """
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"{path} is not a regular file")
    if before.st_size > limit:
        raise ValueError(f"{path} is larger than {limit} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path} is not a regular file")
        if not os.path.samestat(before, info):
            raise ValueError(f"{path} changed while opening")
        if info.st_size > limit:
            raise ValueError(f"{path} is larger than {limit} bytes")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path} is larger than {limit} bytes")
    return data


def read_json(path: Path | str) -> object:
    """:func:`read_regular`, parsed as UTF-8 JSON. Every parse failure raises ValueError,
    nesting too deep for the parser included."""
    raw = read_regular(path)
    try:
        return json.loads(raw.decode("utf-8"))
    except RecursionError as exc:
        raise ValueError(f"{path} is nested too deeply to parse") from exc


class LiveState(NamedTuple):
    """``("empty", [])``, ``("live", [names])`` or ``("unreadable", [reason])``."""

    state: str
    items: list[str]


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


def _check_id(rabbit_id: object) -> str:
    if not isinstance(rabbit_id, str) or ID_RE.fullmatch(rabbit_id) is None:
        raise LiveListError(f"invalid live id {rabbit_id!r}: must match {ID_PATTERN}")
    return rabbit_id


def _common_dir(repo: Path) -> Path:
    proc = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], Path(repo))
    out = proc.stdout.strip()
    if proc.returncode != 0 or not out:
        raise LiveListError(f"cannot find the git common dir of {repo}: {proc.stderr.strip()}")
    return Path(out)


def live_dir(repo: Path) -> Path:
    """Absolute live folder; the main checkout and every worktree give the same path."""
    return _common_dir(repo).joinpath(*LIVE_SUBPATH)


def _baseline_path(repo: Path) -> Path:
    return _common_dir(repo) / LIVE_SUBPATH[0] / BASELINE_NAME


def baseline_path(repo: Path) -> Path:
    """Absolute path of ``baseline.json``, beside the live folder."""
    return _baseline_path(repo)


def ensure_live_dir(repo: Path) -> Path:
    """Create the live folder. Used by install only."""
    path = live_dir(repo)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise LiveListError(f"cannot create live folder {path}: {exc}") from exc
    return path


def _entry_path(repo: Path, rabbit_id: str) -> Path:
    return live_dir(repo) / f"{_check_id(rabbit_id)}{SUFFIX}"


def process_start(pid: int) -> int | None:
    """The exact creation identity, or None for a missing or exited process.

    Inspection failures raise OSError; callers must never treat them as proof
    that a process is gone. No wall-clock conversion is involved.
    """
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER: no such pid
                return None
            raise OSError(error, f"cannot inspect process {pid}")
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                raise OSError(ctypes.get_last_error(), f"cannot inspect process {pid}")
            if code.value != 259:  # STILL_ACTIVE
                return None
            times = [ctypes.c_uint64() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
                raise OSError(ctypes.get_last_error(), f"cannot read creation time of process {pid}")
            return times[0].value
        finally:
            kernel.CloseHandle(handle)
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)[1].split()
        return None if fields[0] in ("Z", "X") else int(fields[19])
    except FileNotFoundError:
        return None
    except (IndexError, ValueError) as exc:
        raise OSError(f"cannot read creation time of process {pid}") from exc


def _replace(source: str, destination: Path, retry: bool) -> None:
    """``os.replace``; with ``retry``, retried for a while when a Windows reader holds the destination open."""
    deadline = time.monotonic() + REPLACE_RETRY_SECONDS
    delay = 0.01
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if not retry or sys.platform != "win32" or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.2)


def _update_processes(process: dict | None = None, launching: int = 0, retry: bool = True) -> None:
    """Persist launch identities in every active entry owned by this runner."""
    with _entry_lock:
        for path in list(_active_entries):
            try:
                data = read_json(path)
                if data["pid"] != os.getpid():
                    _active_entries.discard(path)
                    continue
                if process is not None and process not in data["processes"]:
                    data["processes"].append(process)
                data["launching"] += launching
            except FileNotFoundError:
                _active_entries.discard(path)
                continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                # Not the entry this runner wrote: recovery must not trust it, so the run fails.
                raise LiveListError(f"cannot update live entry {path}: it is unreadable ({exc})") from exc
            try:
                fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent.parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(data, fh)
                    _replace(temporary, path, retry)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
            except OSError as exc:
                raise LiveListError(f"cannot update live entry {path}: {exc}") from exc


def process_launching() -> None:
    """Keep recovery closed if the runner dies between spawning and recording."""
    _update_processes(launching=1)


def process_launched() -> None:
    _update_processes(launching=-1)


def record_process(pid: int, start: int | None = None, *, pgid: int | None = None,
                   session: int | None = None, job: str | None = None, retry: bool = True) -> None:
    """Add a spawned process before waiting for it, including its run container.

    Raises LiveListError when an entry cannot be written; ``retry=False`` makes one
    attempt only, for a caller that keeps the process and tries again later.
    """
    if not _active_entries:
        return
    if start is None:
        start = process_start(pid)
    # A fast-exiting command may already be gone; its process group still matters.
    _update_processes({"pid": pid, "start": start, "pgid": pgid, "session": session, "job": job}, retry=retry)


def _own_cgroup() -> Path | None:
    """This process's cgroup v2 folder when it is delegated to this user, else None."""
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("0::"):
            folder = Path("/sys/fs/cgroup" + line[3:].rstrip("/"))
            if os.access(folder / "cgroup.procs", os.W_OK):
                return folder
    return None


def _make_cgroup() -> Path | None:
    """Create the run cgroup that launched commands join, when cgroup v2 is delegated."""
    parent = _own_cgroup()
    if parent is None:
        return None
    folder = parent / f"redrabbit-run-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    try:
        folder.mkdir()
    except OSError:
        return None  # Not delegated after all: the marker and the /proc scan remain.
    if not os.access(folder / "cgroup.procs", os.W_OK):
        folder.rmdir()
        return None
    return folder


def cgroup_populated(folder: Path) -> bool | None:
    """True while the cgroup or a child of it holds a process; None when it is gone.

    Raises OSError when it exists but cannot be read.
    """
    try:
        events = read_regular(folder / "cgroup.events", 4096).decode("utf-8", errors="replace")
    except FileNotFoundError:
        if not os.path.lexists(folder):
            return None
        raise
    except ValueError as exc:
        raise OSError(str(exc)) from exc
    for line in events.splitlines():
        key, _, value = line.partition(" ")
        if key == "populated":
            return value.strip() != "0"
    raise OSError(f"no populated field in {folder / 'cgroup.events'}")


def launch(cmd: list[str], env: dict[str, str] | None) -> tuple[list[str], dict[str, str] | None, Path | None]:
    """The command, environment and run cgroup that start a run process while an entry is active.

    On Linux the environment carries this runner's marker in ``RR_LIVE_RUN`` (after
    any marker it inherited), which recovery looks for in ``/proc/<pid>/environ``.
    With a delegated cgroup the command stops itself before it execs; the caller then
    passes the started process and the returned cgroup to :func:`join_cgroup`, so
    nothing it starts begins outside the cgroup. Elsewhere, or with no active entry,
    the command and environment are returned unchanged and the cgroup is None.
    """
    if not sys.platform.startswith("linux") or not _active_entries:
        return cmd, env, None
    run_env = dict(os.environ if env is None else env)
    inherited = run_env.get(MARKER_ENV)
    run_env[MARKER_ENV] = _run_marker if not inherited else f"{inherited}:{_run_marker}"
    if _cgroup is None:
        return cmd, run_env, None
    return ["/bin/sh", "-c", 'kill -STOP $$ && exec "$@"', "sh", *cmd], run_env, _cgroup


def join_cgroup(pid: int, cgroup: Path) -> None:
    """Move a command :func:`launch` started into the run cgroup while it is stopped, then continue it.

    Raises LiveListError, with the process killed, when it ended before it stopped or
    cannot be moved; the command then never ran.
    """
    try:
        state = os.waitid(os.P_PID, pid, os.WSTOPPED | os.WEXITED | os.WNOWAIT)
        if state is None or state.si_code != os.CLD_STOPPED:
            raise OSError(f"it ended before it stopped ({state})")
        with open(cgroup / "cgroup.procs", "w", encoding="ascii") as fh:
            fh.write(str(pid))
        os.kill(pid, signal.SIGCONT)
    except OSError as exc:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # It has ended already: nothing of it can run.
        raise LiveListError(f"cannot move process {pid} into the run cgroup {cgroup}: {exc}") from exc


def register(repo: Path, rabbit_id: str, worktree: Path | str) -> Path:
    """Create ``<id>.live`` exclusively. Raises ``LiveListError`` on a clash or bad id.

    A portable Kiro hook install whose launcher, guard or hook file no longer
    matches its integrity record, or that git is redirected away from, also
    raises, before any entry exists. For a portable install the entry goes to
    ``<root>/.git/red-rabbit/live``, the folder its hook reads, not where git points.
    """
    _check_id(rabbit_id)
    from redrabbit import kirohook

    try:
        root = kirohook.verify_integrity(Path(repo))
    except (OSError, ValueError, TypeError) as exc:
        raise LiveListError(f"hook integrity check failed: {exc}") from exc
    folder = live_dir(repo) if root is None else root.joinpath(".git", *LIVE_SUBPATH)
    path = folder / f"{rabbit_id}{SUFFIX}"
    global _cgroup
    with _entry_lock:
        if _cgroup is None and sys.platform.startswith("linux"):
            _cgroup = _make_cgroup()
        cgroup = _cgroup
    body = {
        "id": rabbit_id,
        "worktree": str(worktree),
        "pid": os.getpid(),
        "process_start": process_start(os.getpid()),
        "pgid": os.getpgrp() if sys.platform != "win32" else None,
        "session": os.getsid(0) if sys.platform != "win32" else None,
        "processes": [],
        "launching": 0,
        "marker": _run_marker,
        "cgroup": None if cgroup is None else str(cgroup),
        "time": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with open(path, "x", encoding="utf-8") as fh:
            json.dump(body, fh)
    except FileExistsError as exc:
        with _entry_lock:
            _drop_cgroup()
        raise LiveListError(f"live entry already exists: {path}") from exc
    except OSError as exc:
        with _entry_lock:
            _drop_cgroup()
        raise LiveListError(f"cannot create live entry {path}: {exc}") from exc
    with _entry_lock:
        _active_entries.add(path)
    return path


def unregister(repo: Path, rabbit_id: str) -> bool:
    """Remove exactly ``<id>.live``. ``False`` when it was already absent."""
    path = _entry_path(repo, rabbit_id)
    with _entry_lock:
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise LiveListError(f"cannot remove live entry {path}: {exc}") from exc
        _active_entries.discard(path)
        _drop_cgroup()
    return True


def _drop_cgroup() -> None:
    """Remove the run cgroup once no entry of this runner is active (lock held).

    A member that is still alive keeps the folder (``rmdir`` fails with EBUSY). The
    next registration then makes a new one, so an entry never names a cgroup that an
    earlier, cleanly ended run left members in.
    """
    global _cgroup
    if _cgroup is None or _active_entries:
        return
    try:
        _cgroup.rmdir()
    except OSError:
        pass  # Members keep the folder; no entry names it any more, so recovery never reads it.
    _cgroup = None


def read_live(repo: Path) -> LiveState:
    """Read the list. Never raises; any problem is ``unreadable``."""
    try:
        folder = live_dir(repo)
        names: list[str] = []
        with os.scandir(folder) as it:
            for entry in it:
                names.append(entry.name)
    except (OSError, ValueError) as exc:
        return LiveState("unreadable", [f"{type(exc).__name__}: {exc}"])
    if names:
        return LiveState("live", sorted(names))
    return LiveState("empty", [])


def _commit_of(repo: Path, obj: str) -> str | None:
    proc = _git(["rev-parse", "--verify", "-q", f"{obj}^{{commit}}"], repo)
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out else None


def _tips(repo: Path) -> list[str]:
    objects: list[str] = []
    refs = _git(["for-each-ref", "--format=%(objectname)"], repo)
    if refs.returncode == 0:
        objects.extend(refs.stdout.split())
    trees = _git(["worktree", "list", "--porcelain"], repo)
    if trees.returncode == 0:
        for line in trees.stdout.splitlines():
            if line.startswith("HEAD "):
                objects.append(line[len("HEAD "):].strip())
    stashes = _git(["stash", "list", "--format=%H"], repo)
    if stashes.returncode == 0:
        for sha in stashes.stdout.split():
            objects.append(sha)
            objects.append(f"{sha}^2")
            objects.append(f"{sha}^3")
    tips: list[str] = []
    for obj in objects:
        if set(obj) == {"0"}:
            continue
        commit = _commit_of(repo, obj)
        if commit is not None and commit not in tips:
            tips.append(commit)
    return tips


def snapshot_baseline(repo: Path) -> None:
    """Write ``baseline.json`` beside the live folder, when the list is empty."""
    if read_live(repo).state != "empty":
        return
    path = _baseline_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"tips": _tips(Path(repo))}, fh)


def clear_baseline(repo: Path) -> None:
    try:
        _baseline_path(repo).unlink()
    except FileNotFoundError:
        pass


@contextmanager
def live_rabbit(repo: Path, rabbit_id: str, worktree: Path | str) -> Iterator[Path]:
    """Register, yield, and unregister only when the body finished without error."""
    path = register(repo, rabbit_id, worktree)
    yield path
    unregister(repo, rabbit_id)


def entry_worktree(repo: Path, rabbit_id: str) -> Path | None:
    """Worktree path recorded in an entry; ``None`` when absent or unreadable."""
    try:
        worktree = read_json(_entry_path(repo, rabbit_id))["worktree"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return Path(worktree) if isinstance(worktree, str) and worktree else None


# ---------------------------------------------------------------------------
# Human-only recovery commands: ``live list`` and ``live remove``.
# ---------------------------------------------------------------------------


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _registered(repo: Path, target: Path) -> bool:
    proc = _git(["worktree", "list", "--porcelain"], repo)
    if proc.returncode != 0:
        return True  # cannot tell, so refuse
    want = _norm(target)
    for line in proc.stdout.splitlines():
        if line.startswith("worktree ") and _norm(line[len("worktree "):]) == want:
            return True
    return False


def cmd_list(repo: Path) -> int:
    state = read_live(repo)
    if state.state == "unreadable":
        print(f"error: live list unreadable: {state.items[0]}", file=sys.stderr)
        return 1
    for name in state.items:
        # Print the id that ``live remove`` takes; stray files print as they are.
        print(name[: -len(SUFFIX)] if name.endswith(SUFFIX) else name)
    return 0


def cmd_remove(repo: Path, rabbit_id: str) -> int:
    if rabbit_id.endswith(SUFFIX) or ID_RE.fullmatch(rabbit_id) is None:
        print(f"error: invalid id {rabbit_id!r}: must match {ID_PATTERN}, no {SUFFIX} suffix",
              file=sys.stderr)
        return 2
    try:
        entry = _entry_path(repo, rabbit_id)
    except LiveListError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not entry.is_file():
        print(f"error: no live entry {rabbit_id!r}", file=sys.stderr)
        return 1
    worktree = entry_worktree(repo, rabbit_id)
    if worktree is None:
        print(f"error: entry {rabbit_id!r} is unreadable; not removing it", file=sys.stderr)
        return 1
    if worktree.exists() or _registered(Path(repo), worktree):
        print(f"error: worktree {worktree} still exists or is registered; remove it first",
              file=sys.stderr)
        return 1
    try:
        unregister(repo, rabbit_id)
    except LiveListError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"removed live entry {rabbit_id}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="redrabbit live")
    sub = parser.add_subparsers(dest="action", required=True)
    lp = sub.add_parser("list", help="print each live entry name")
    lp.add_argument("repo", type=Path)
    rp = sub.add_parser("remove", help="remove one stale entry (humans only)")
    rp.add_argument("repo", type=Path)
    rp.add_argument("id")
    args = parser.parse_args(argv)
    if args.action == "list":
        return cmd_list(args.repo)
    return cmd_remove(args.repo, args.id)
