"""Throwaway git worktrees for planting rabbits.

Worktrees live under the system temp directory, never inside the repository
and never under OneDrive.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path


class WorktreeError(OSError):
    """Raised when a worktree cannot be created or the temp location is unsafe."""


class PatchApplyError(WorktreeError):
    """Raised when the worktree was created but the patch does not apply to it."""


def _clear_readonly_and_retry(func, path, _exc) -> None:
    """``shutil.rmtree`` onexc handler: clear the read-only bit (Windows) and retry."""
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(path)
    except OSError:
        pass


def _remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_clear_readonly_and_retry)


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


def _under_onedrive(path: Path) -> bool:
    """True when any path component is named like OneDrive ("OneDrive - Org" too)."""
    if os.name == "nt":
        return any(p.lower().startswith("onedrive") for p in path.parts)
    return any(p.startswith("OneDrive") for p in path.parts)


def _is_inside(path: Path, parent: Path) -> bool:
    """True when ``path`` equals ``parent`` or lies anywhere beneath it."""
    return path == parent or parent in path.parents


class WorktreeManager:
    """Creates and removes throwaway worktrees.

    Usable as a context manager: on exit every worktree still created by this
    manager is removed.
    """

    def __init__(self) -> None:
        self._repos: dict[Path, Path] = {}
        self._active: set[Path] = set()

    def __enter__(self) -> "WorktreeManager":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for path in list(self._active):
            self.remove(path)

    def create(self, repo: Path, commit: str, patch: str | None = None) -> Path:
        repo = Path(repo)
        temp_root = Path(tempfile.gettempdir()).resolve()
        if _under_onedrive(temp_root):
            raise WorktreeError(
                f"temp directory {temp_root} is under OneDrive; refusing to create a worktree"
            )
        if _is_inside(temp_root, repo.resolve()):
            raise WorktreeError(
                f"temp directory {temp_root} is the repository {repo.resolve()} or inside it; "
                "refusing to create a worktree"
            )

        path = Path(tempfile.mkdtemp(prefix="redrabbit-wt-", dir=str(temp_root)))
        added = False
        try:
            proc = _git(
                ["-c", "core.autocrlf=false", "worktree", "add", "--detach", str(path), commit],
                repo,
            )
            if proc.returncode != 0:
                raise WorktreeError(
                    f"git worktree add failed for commit {commit!r}: {proc.stderr.strip()}"
                )
            added = True
            self._repos[path] = repo
            self._active.add(path)
            if patch is not None:
                self._apply(path, patch)
        except BaseException:
            if added:
                self.remove(path)
            else:
                _remove_tree(path)
            raise
        return path

    @staticmethod
    def _apply(worktree: Path, patch: str) -> None:
        # The patch is piped as bytes so no newline translation can touch it
        # (a text-mode pipe would turn "\n" into "\r\n" on Windows).
        proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "apply"],
            cwd=str(worktree),
            shell=False,
            input=patch.encode("utf-8"),
            capture_output=True,
            text=False,
        )
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            raise PatchApplyError(f"git apply failed: {stderr}")
    def remove(self, path: Path, repo: Path | None = None) -> None:
        """Remove a worktree. Safe to call more than once for the same path."""
        path = Path(path)
        repo = Path(repo) if repo is not None else self._repos.get(path)
        if repo is not None and repo.exists():
            if path.exists():
                _git(["worktree", "remove", "--force", str(path)], repo)
            _git(["worktree", "prune"], repo)
        _remove_tree(path)
        self._active.discard(path)