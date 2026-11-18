"""Throwaway git worktrees for planting rabbits.

Worktrees live under the system temp directory, never inside the repository
and never under OneDrive.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class WorktreeError(OSError):
    """Raised when a worktree cannot be created or the temp location is unsafe."""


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
    parts = path.parts
    if os.name == "nt":
        return any(p.lower() == "onedrive" for p in parts)
    return any(p == "OneDrive" for p in parts)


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

        path = Path(tempfile.mkdtemp(prefix="redrabbit-wt-"))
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
                shutil.rmtree(path, ignore_errors=True)
            raise
        return path

    @staticmethod
    def _apply(worktree: Path, patch: str) -> None:
        # The patch goes through a binary file so no newline translation can
        # touch it (a text-mode pipe would turn "\n" into "\r\n" on Windows).
        fd, patch_file = tempfile.mkstemp(prefix="redrabbit-patch-", suffix=".diff")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(patch.encode("utf-8"))
            proc = _git(["-c", "core.autocrlf=false", "apply", patch_file], worktree)
        finally:
            try:
                os.unlink(patch_file)
            except OSError:
                pass
        if proc.returncode != 0:
            raise WorktreeError(f"git apply failed: {proc.stderr.strip()}")

    def remove(self, path: Path, repo: Path | None = None) -> None:
        """Remove a worktree. Safe to call more than once for the same path."""
        path = Path(path)
        repo = Path(repo) if repo is not None else self._repos.get(path)
        if repo is not None and repo.exists():
            if path.exists():
                _git(["worktree", "remove", "--force", str(path)], repo)
            _git(["worktree", "prune"], repo)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        if path.exists():
            # Retry for read-only files (Windows).
            def _onerror(func, p, _exc):
                try:
                    os.chmod(p, 0o700)
                    func(p)
                except OSError:
                    pass

            shutil.rmtree(path, onerror=_onerror)
        self._active.discard(path)
