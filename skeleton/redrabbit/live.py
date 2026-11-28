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
import subprocess
import sys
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


class LiveListError(OSError):
    """A bad id, a name clash or a folder problem seen by the engine."""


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
    body = {
        "id": rabbit_id,
        "worktree": str(worktree),
        "pid": os.getpid(),
        "time": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with open(path, "x", encoding="utf-8") as fh:
            json.dump(body, fh)
    except FileExistsError as exc:
        raise LiveListError(f"live entry already exists: {path}") from exc
    except OSError as exc:
        raise LiveListError(f"cannot create live entry {path}: {exc}") from exc
    return path


def unregister(repo: Path, rabbit_id: str) -> bool:
    """Remove exactly ``<id>.live``. ``False`` when it was already absent."""
    path = _entry_path(repo, rabbit_id)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise LiveListError(f"cannot remove live entry {path}: {exc}") from exc
    return True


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
        with open(_entry_path(repo, rabbit_id), encoding="utf-8") as fh:
            data = json.load(fh)
        worktree = data["worktree"]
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
