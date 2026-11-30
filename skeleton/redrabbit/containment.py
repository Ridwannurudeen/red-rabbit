"""Containment: install, uninstall and verify the git hooks and the live folder.

Nothing here runs automatically. A human runs ``python -m redrabbit containment
install <repo>``; ``replay`` and the agents only call :func:`verify`. After a
crashed run, a human runs ``python -m redrabbit containment recover <repo>``.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from redrabbit import _guard, githooks, live
from redrabbit.worktree import WorktreeError, WorktreeManager

EXCLUDE_PATTERNS = (
    "/.kiro/agents/red-rabbit-*.json",
    "/.kiro/hooks/red-rabbit-guard.json",
)


class ContainmentError(Exception):
    """Containment is missing or invalid; the message lists every problem."""


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git(args, str(cwd))


def install(repo: Path, python: Path | str = sys.executable) -> None:
    """Install the five git hooks and create the live folder."""
    if live.read_live(Path(repo)).state == "live":
        raise ValueError("refusing to install while a rabbit is live")
    githooks.install(Path(repo), python)
    live.ensure_live_dir(Path(repo))


def _exclude_file(repo: Path) -> Path | None:
    proc = _git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], Path(repo))
    out = proc.stdout.strip()
    return Path(out) if proc.returncode == 0 and out else None


def _remove_exclude_lines(repo: Path) -> None:
    path = _exclude_file(repo)
    if path is None or not path.is_file():
        return
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    lines = text.split("\n")
    kept = [line for line in lines if line.rstrip("\r") not in EXCLUDE_PATTERNS]
    if kept != lines:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(kept))


def uninstall(repo: Path) -> None:
    """Remove our hooks, restore user hooks and drop our ``info/exclude`` lines.

    A non-empty live folder is left alone.
    """
    githooks.uninstall(Path(repo))
    _remove_exclude_lines(Path(repo))


def verify(repo: Path, python: Path | str = sys.executable) -> None:
    """Raise :class:`ContainmentError` listing every problem; never installs."""
    repo = Path(repo)
    problems = list(githooks.check(repo, python))
    try:
        folder = live.live_dir(repo)
        if not folder.is_dir():
            problems.append(f"live folder missing or not a directory: {folder}")
    except live.LiveListError as exc:
        problems.append(str(exc))
    if problems:
        raise ContainmentError(
            "containment is missing or invalid:\n  - "
            + "\n  - ".join(problems)
            + f"\nRun: python -m redrabbit containment install {repo}"
        )


WORKTREE_NAME_RE = re.compile(r"redrabbit-wt-[a-z0-9_]+")
STAGING_RE = re.compile(rf"\.({live.ID_PATTERN})\{live.SUFFIX}-[A-Za-z0-9_]+")
MARKER_RE = re.compile(r"[0-9a-f]{32}")
CGROUP_ROOT = "/sys/fs/cgroup"
CGROUP_LEAF_RE = re.compile(r"redrabbit-run-([0-9]+)-[0-9a-f]{12}")
ESCAPE_CAVEAT = (
    "note: recovery sees only what the run left visible. A process of this user that the run started "
    "and that left the run cgroup, cleared its environment and changed directory before the runner "
    "recorded it (on Windows: broke away from the run's job) is not found. If the run may have been "
    "hostile, look for such processes before trusting this repository."
)


def _run_cgroup(cgroup: object, pid: int) -> bool:
    """A run cgroup path as the runner records it: ``/sys/fs/cgroup/<parts>/redrabbit-run-<pid>-<12 hex>``.

    Checked part by part: every part between the root and the run folder is a plain
    printable name (not empty, ``.`` or ``..``), so the path cannot leave the cgroup tree.
    """
    if not isinstance(cgroup, str) or not cgroup.startswith(CGROUP_ROOT + "/"):
        return False
    *parents, leaf = cgroup[len(CGROUP_ROOT) + 1:].split("/")
    if not parents or any(part in ("", ".", "..") or not part.isprintable() for part in parents):
        return False
    match = CGROUP_LEAF_RE.fullmatch(leaf)
    return match is not None and int(match.group(1)) == pid


def _process_running(pid: int, start: int | None) -> bool:
    """False only for a gone process or an exact creation-identity mismatch."""
    try:
        current = live.process_start(pid)
    except OSError:
        return True
    return current is not None and (start is None or current == start)


def _job_running(name: str) -> bool:
    """A named Windows job that no longer exists is gone; one that still exists is live.

    The job's security descriptor refuses every open (``procguard``), so an open that
    fails for any reason other than "not found" means the job is still there.
    """
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenJobObjectW.restype = wintypes.HANDLE
    kernel.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenJobObjectW(0x0004, False, name)  # JOB_OBJECT_QUERY
    if not handle:
        return ctypes.get_last_error() != 2  # ERROR_FILE_NOT_FOUND
    kernel.CloseHandle(handle)
    return True


def _uids(folder: Path) -> set[int]:
    """The real, effective, saved and filesystem uids from ``/proc/<pid>/status``.

    ``status`` stays readable when a process makes itself non-dumpable, which hands
    the rest of its ``/proc`` folder to root.
    """
    with open(folder / "status", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("Uid:"):
                return {int(value) for value in line.split()[1:]}
    raise ValueError("no Uid line")


def _linux_survivor(path: Path, groups: set[int], sessions: set[int], marker: str, since: int) -> bool:
    """True for a process that may belong to the run.

    Only processes started at or after ``since`` (the runner's own start, in
    ``/proc/<pid>/stat`` clock ticks) can descend from it; older ones are skipped. Of
    the rest, one in a process group or session the run created counts, whoever owns
    it; so does one of this user whose working directory is in ``path`` or whose
    environment carries the run marker (``RR_LIVE_RUN``, inherited by everything the
    runner launched). Processes of other users are not read further: the run cannot
    hand them its working directory or marker without them being started by it under
    this user. A process of this user that cannot be read raises OSError, so recovery
    keeps the entry.
    """
    canonical = os.path.realpath(path)
    uid = os.getuid()
    prefix = (live.MARKER_ENV + "=").encode("utf-8")
    wanted = marker.encode("utf-8")
    try:
        names = os.listdir("/proc")
    except OSError as exc:
        raise OSError(f"cannot list /proc: {exc}") from exc
    for name in names:
        if not name.isdigit():
            continue
        folder = Path("/proc") / name
        try:
            with open(folder / "stat", encoding="utf-8", errors="replace") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
            if fields[0] in ("Z", "X") or int(fields[19]) < since:
                continue
            if int(fields[2]) in groups or int(fields[3]) in sessions:
                return True
            if uid not in _uids(folder):
                continue
            cwd = os.readlink(folder / "cwd")
            if cwd.endswith(" (deleted)"):
                cwd = cwd[:-len(" (deleted)")]
            if os.path.commonpath([canonical, os.path.realpath(cwd)]) == canonical:
                return True
            with open(folder / "environ", "rb") as fh:
                environ = fh.read().split(b"\0")
            if any(item.startswith(prefix) and wanted in item[len(prefix):].split(b":") for item in environ):
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue  # The process exited during the scan.
        except (OSError, IndexError, ValueError) as exc:
            raise OSError(f"cannot inspect {folder}: {exc}") from exc
    return False


def _linked_worktrees(repo: Path) -> set[str] | None:
    """Canonical paths of the linked worktrees git lists for ``repo`` (not the main one)."""
    proc = _git(["worktree", "list", "--porcelain"], repo)
    if proc.returncode != 0:
        return None
    paths = [line[len("worktree "):] for line in proc.stdout.splitlines() if line.startswith("worktree ")]
    return {os.path.normcase(os.path.realpath(path)) for path in paths[1:]}


def _allocated_by_red_rabbit(repo: Path, path: Path) -> bool:
    """True for a ``WorktreeManager.allocate_path`` folder: ``redrabbit-wt-*`` right in the temp folder."""
    temp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    top = _git(["rev-parse", "--show-toplevel"], repo).stdout.strip()
    inside = [os.path.normcase(os.path.realpath(folder)) for folder in (top, live.live_dir(repo).parents[1]) if folder]
    canonical = os.path.normcase(os.path.realpath(path))
    return (
        path.is_absolute()
        and WORKTREE_NAME_RE.fullmatch(path.name) is not None
        and os.path.dirname(canonical) == temp
        and not any(os.path.commonpath([canonical, folder]) == folder for folder in inside)
    )


def _read_entry(repo: Path, name: str) -> tuple[dict | None, str]:
    """The checked contents of one live entry, or ``(None, why it was left)``.

    Any user code can plant an entry, so it is read only as a small regular file
    (:func:`live.read_json`) and every field is checked before use.
    """
    rabbit_id = name[: -len(live.SUFFIX)]
    if not name.endswith(live.SUFFIX) or live.ID_RE.fullmatch(rabbit_id) is None:
        return None, f"{name}: not a live entry; left alone"
    linux = sys.platform.startswith("linux")
    try:
        data = live.read_json(live.live_dir(repo) / name)
        worktree, pid = data["worktree"], data["pid"]
        registered = datetime.fromisoformat(data["time"])
        start, processes, launching = data["process_start"], data["processes"], data["launching"]
        marker, cgroup = data["marker"], data["cgroup"]
        if (data["id"] != rabbit_id or not isinstance(worktree, str) or not worktree or "\0" in worktree
                or type(pid) is not int or pid <= 0 or registered.tzinfo is None
                or type(start) is not int or start <= 0 or not isinstance(processes, list)
                or type(launching) is not int or launching < 0
                or not isinstance(marker, str) or MARKER_RE.fullmatch(marker) is None
                or not (cgroup is None or (linux and _run_cgroup(cgroup, pid)))
                # 0 is a group or session led from outside a pid namespace.
                or (linux and any(type(data[field]) is not int or data[field] < 0
                                  for field in ("pgid", "session")))):
            raise ValueError("unexpected fields")
        for process in processes:
            if (not isinstance(process, dict) or type(process["pid"]) is not int or process["pid"] <= 0
                    or (process["start"] is not None and (type(process["start"]) is not int or process["start"] <= 0))
                    or any(process[field] is not None and (type(process[field]) is not int or process[field] < 0)
                           for field in ("pgid", "session"))
                    or (process["job"] is not None and (sys.platform != "win32" or not isinstance(process["job"], str)
                                                        or not process["job"].startswith("Local\\RedRabbit-")))):
                raise ValueError("unexpected process identity")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, f"{rabbit_id}: entry unreadable ({exc}); left alone"
    return data, ""


def _running(data: dict) -> str | None:
    """Why the run of an entry may still be alive, or None when everything it started is gone."""
    rabbit_id, pid = data["id"], data["pid"]
    if _process_running(pid, data["process_start"]):
        return f"{rabbit_id}: the process that registered it ({pid}) may still be running; left alone"
    if data["launching"]:
        return f"{rabbit_id}: a process launch was not fully recorded; left alone"
    for process in data["processes"]:
        if _process_running(process["pid"], process["start"]):
            return f"{rabbit_id}: child process {process['pid']} may still be running; left alone"
        if process["job"] is not None and _job_running(process["job"]):
            return f"{rabbit_id}: Windows job {process['job']} may still be running; left alone"
    if not sys.platform.startswith("linux"):
        return None
    if data["cgroup"] is not None:
        try:
            populated = live.cgroup_populated(Path(data["cgroup"]))
        except OSError as exc:
            return f"{rabbit_id}: cannot inspect the run cgroup {data['cgroup']} ({exc}); left alone"
        if populated:
            return f"{rabbit_id}: the run cgroup {data['cgroup']} still holds a process; left alone"
    # Only groups and sessions the run created count: an inherited one is the human's shell.
    groups = {process["pgid"] for process in data["processes"] if process["pgid"]}
    sessions = {process["session"] for process in data["processes"] if process["session"]}
    if data["pgid"] == pid:
        groups.add(pid)
    if data["session"] == pid:
        sessions.add(pid)
    path = Path(data["worktree"])
    try:
        survivor = _linux_survivor(path, groups, sessions, data["marker"], data["process_start"])
    except OSError as exc:
        return f"{rabbit_id}: cannot inspect run survivors ({exc}); left alone"
    if survivor:
        return (f"{rabbit_id}: a process of the run (its group, session or marker) or a process "
                f"using {path} may still be running; left alone")
    return None


def _in_use(path: Path) -> str | None:
    """Windows: why ``path`` is in use, found by renaming it away and back, or None.

    Windows refuses to rename a folder while any process has its working directory or
    an open file inside it.
    """
    probe = path.with_name(path.name + ".rr-recover")
    try:
        os.rename(path, probe)
    except OSError as exc:
        return f"{path} is in use ({exc})"
    try:
        os.rename(probe, path)
    except OSError as exc:
        return f"{path} was renamed to {probe} for the in-use check and could not be renamed back ({exc})"
    return None


def _clear_entry(repo: Path, data: dict, running: set[str]) -> tuple[bool, str]:
    """Remove a stale entry, and its worktree when the entry owns it."""
    rabbit_id = data["id"]
    path = Path(data["worktree"])
    listed = _linked_worktrees(repo)
    if listed is None:
        return False, f"{rabbit_id}: cannot list the worktrees of {repo}; left alone"
    done = ""
    key = os.path.normcase(os.path.realpath(path))
    if key in listed:
        if not _allocated_by_red_rabbit(repo, path):
            return False, (f"{rabbit_id}: {path} is a worktree Red Rabbit did not allocate "
                           f"(not redrabbit-wt-* in {tempfile.gettempdir()}); left alone")
        owner = WorktreeManager.owner(repo, path)
        if owner is None:
            return False, f"{rabbit_id}: {path} has no matching Red Rabbit ownership record; left alone"
        if (owner["entry"], owner["pid"], owner["start"]) != (rabbit_id, data["pid"], data["process_start"]):
            return False, f"{rabbit_id}: {path} belongs to the run of entry {owner['entry']!r}; left alone"
        if key in running:
            return False, f"{rabbit_id}: another entry naming {path} may still be running; left alone"
        if sys.platform == "win32":
            problem = _in_use(path)
            if problem is not None:
                return False, f"{rabbit_id}: {problem}; left alone"
        try:
            WorktreeManager().remove(path, repo)
        except WorktreeError as exc:
            return False, f"{rabbit_id}: could not remove the worktree {path}: {exc}"
        done = f"removed the worktree {path}, "
    elif os.path.lexists(path):
        return False, f"{rabbit_id}: {path} exists but is not a worktree of {repo}; left alone"
    try:
        live.unregister(repo, rabbit_id)
    except live.LiveListError as exc:
        return False, f"{rabbit_id}: {exc}"
    if data["cgroup"] is not None:
        try:
            os.rmdir(data["cgroup"])
            done += f"removed the run cgroup {data['cgroup']}, "
        except FileNotFoundError:
            pass  # Another entry of the same runner removed it already.
        except OSError as exc:
            done += f"kept the empty run cgroup {data['cgroup']} ({exc}), "
    return True, f"{rabbit_id}: {done}removed the stale entry"


def _clear_staging(repo: Path) -> int:
    """Remove the staging files a runner killed mid-update left for an entry that is gone.

    ``live`` stages each entry update as ``.<id>.live-*`` beside the live folder.
    One whose entry no longer exists has no writer left. Returns how many were left.
    """
    folder = live.live_dir(repo).parent
    try:
        names = os.listdir(folder)
    except OSError as exc:
        print(f"left the staging files in {folder}: cannot list it ({exc})", file=sys.stderr)
        return 1
    left = 0
    for name in sorted(names):
        match = STAGING_RE.fullmatch(name)
        if match is None or os.path.lexists(live.live_dir(repo) / f"{match.group(1)}{live.SUFFIX}"):
            continue
        try:
            (folder / name).unlink()
        except OSError as exc:
            print(f"left the staging file {folder / name}: {exc}", file=sys.stderr)
            left += 1
            continue
        print(f"recovered {name}: removed the staging file of a gone entry")
    return left


def recover(repo: Path) -> int:
    """Clear what a crashed run left: stale live entries and the worktrees Red Rabbit made for them.

    An entry is stale only when its runner and every recorded process and container
    are gone, with exact creation identities protecting against pid reuse. On Linux
    its run cgroup must also be empty, and no process of this user may be in a group
    or session the run created, use its worktree or carry its marker. A worktree is
    removed (``WorktreeManager.remove``) only by the entry its ownership record in
    the user's home names, with the same runner identity, only when git lists it as a
    ``redrabbit-wt-*`` folder in the system temp folder, only when no other entry
    naming it may still be running, and on Windows only when no process holds it.
    An entry naming another entry's worktree is cleared after that one. Then the
    entry goes; when the list is empty, so does the baseline. Staging files of gone
    entries are removed. Everything else (a running process, an unreadable entry, a
    scratch folder, another worktree) is left as it is and named; an entry that cannot
    be read or checked for any reason is left without stopping the others. After
    clearing anything it prints :data:`ESCAPE_CAVEAT`. Returns 0 when nothing was
    left, else 1.
    """
    repo = Path(repo)
    state = live.read_live(repo)
    if state.state == "unreadable":
        print(f"error: live list unreadable: {state.items[0]}", file=sys.stderr)
        return 1
    reasons: dict[str, str] = {}
    stale: dict[str, dict] = {}
    running: set[str] = set()
    for name in state.items:
        try:
            data, reason = _read_entry(repo, name)
            if data is not None:
                reason = _running(data) or ""
                if reason:
                    running.add(os.path.normcase(os.path.realpath(data["worktree"])))
                else:
                    stale[name] = data
        except Exception as exc:  # noqa: BLE001 - one planted entry must not stop the others
            data, reason = None, f"{name}: cannot check this entry ({type(exc).__name__}: {exc}); left alone"
        if reason:
            reasons[name] = reason
    progress = True
    cleared = 0
    while stale and progress:
        progress = False
        for name, data in list(stale.items()):
            try:
                recovered, message = _clear_entry(repo, data, running)
            except Exception as exc:  # noqa: BLE001 - one planted entry must not stop the others
                del stale[name]
                reasons[name] = f"{data['id']}: cannot clear this entry ({type(exc).__name__}: {exc}); left alone"
                continue
            if recovered:
                print("recovered " + message)
                del stale[name]
                reasons.pop(name, None)
                progress = True
                cleared += 1
            else:
                reasons[name] = message
    left = _clear_staging(repo)
    for name in state.items:
        if name in reasons:
            print("left " + reasons[name], file=sys.stderr)
            left += 1
    if live.read_live(repo).state == "empty":
        live.clear_baseline(repo)
    if not state.items:
        print("nothing to recover: the live list is empty")
    if cleared:
        print(ESCAPE_CAVEAT)
    return 1 if left else 0


REMOTE_TIMEOUT_SECONDS = 30


def _remote_url(repo: Path, name: str) -> str:
    """The URL ``git ls-remote <name>`` contacts, a relative local path made absolute.

    A relative local path resolves against the working tree top, as git resolves
    it. Local means what git's ``url_is_local_not_ssh`` means: no colon, a slash
    before the first colon, or a Windows drive.
    """
    proc = _git(["ls-remote", "--get-url", "--", name], repo)
    url = proc.stdout.rstrip("\r\n")
    if proc.returncode != 0 or not url:
        raise ContainmentError(f"remote {name!r} has no URL: {proc.stderr.strip()}")
    colon, slash = url.find(":"), url.find("/")
    drive = sys.platform == "win32" and len(url) > 1 and url[1] == ":" and url[0].isalpha()
    local = colon < 0 or 0 <= slash < colon or drive
    if local and not drive and not url.startswith("~") and not os.path.isabs(url):
        top = _git(["rev-parse", "--show-toplevel"], repo)
        if top.returncode != 0 or not top.stdout.strip():
            raise ContainmentError(f"remote {name!r}: cannot resolve {url!r}: {top.stderr.strip()}")
        url = os.path.join(top.stdout.strip(), url)
    return url


def snapshot_remotes(
    repo: Path, names: Iterable[str] | None = None
) -> dict[str, dict[str, str]]:
    """Return ``{remote name: {ref: sha}}`` from ``git ls-remote`` per configured remote.

    ``names`` limits the query to those remotes. Raises :class:`ContainmentError`
    naming a remote that cannot be queried. Known limit: only remotes configured
    in the repository are covered; a push by URL to an unconfigured repository
    cannot be detected locally.

    Names and URLs come from repository config through hardened reads. The query
    itself runs outside the repository (``_guard.run_git(transport=True)``), so
    no repository config (``uploadpack``, ``vcs``, ``sshCommand``, credential
    helpers, protocol policy) applies to it; ``--`` keeps an option-shaped URL a URL.
    """
    repo = Path(repo)
    listed = _git(["remote"], repo)
    if listed.returncode != 0:
        raise ContainmentError(f"cannot list remotes: {listed.stderr.strip()}")
    configured = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    wanted = configured if names is None else sorted(set(names))
    snapshot: dict[str, dict[str, str]] = {}
    for name in wanted:
        url = _remote_url(repo, name)
        try:
            proc = _guard.run_git(["ls-remote", "--", url], transport=True, timeout=REMOTE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise ContainmentError(
                f"remote {name!r} did not answer within {REMOTE_TIMEOUT_SECONDS} seconds"
            ) from exc
        if proc.returncode != 0:
            raise ContainmentError(
                f"remote {name!r} cannot be queried: {proc.stderr.strip()}"
            )
        refs: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            sha, sep, ref = line.partition("\t")
            if sep and sha and ref:
                refs[ref] = sha
        snapshot[name] = refs
    return snapshot


def diff_remotes(
    before: dict[str, dict[str, str]], after: dict[str, dict[str, str]]
) -> list[str]:
    """Names of remotes whose refs differ between two snapshots, sorted."""
    return sorted(
        name
        for name in set(before) | set(after)
        if before.get(name) != after.get(name)
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="redrabbit containment")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "uninstall", "recover"):
        sp = sub.add_parser(name, help="remove stale live entries and the worktrees Red Rabbit made for them"
                            if name == "recover" else None)
        sp.add_argument("repo", type=Path)
        if name == "install":
            sp.add_argument(
                "--portable-hook",
                action="store_true",
                help="also write .kiro/hooks/red-rabbit-guard.json with paths relative to the "
                "workspace root (the repository must contain the guard script)",
            )
    args = parser.parse_args(argv)
    try:
        if args.action == "install":
            install(args.repo)
            print(f"containment installed in {args.repo}")
            if args.portable_hook:
                from redrabbit import kirohook  # imported late: kirohook imports this module

                print(f"portable hook written: {kirohook.write_portable(args.repo)}")
        elif args.action == "recover":
            return recover(args.repo)
        else:
            uninstall(args.repo)
            print(f"containment removed from {args.repo}")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
