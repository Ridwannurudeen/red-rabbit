"""Throwaway git worktrees for planting rabbits.

Worktrees live under the system temp directory, never inside the repository
and never under OneDrive.
"""

from __future__ import annotations

import hashlib
import os
import json
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from redrabbit import _guard
from redrabbit import live

# The ownership ledger: one record per worktree a run created, in the user's home,
# which a live agent cannot write (the Kiro guard refuses every write there).
OWNER_DIR = (".redrabbit", "worktree-owners")


class WorktreeError(OSError):
    """Raised when a worktree cannot be created or the temp location is unsafe."""


class PatchApplyError(WorktreeError):
    """Raised when the worktree was created but the patch does not apply to it."""


class WorktreeRemoveError(WorktreeError):
    """Raised when a worktree could not be fully removed."""


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(path))).replace("\\", "/")


def _retry_readonly(func, path: Path | str, exc: OSError, root: Path) -> None:
    if os.name != "nt" or not isinstance(exc, PermissionError) or func not in (os.unlink, os.rmdir):
        raise exc
    path = Path(os.path.abspath(path))
    root = Path(os.path.abspath(root))
    if root not in path.parents:
        raise exc
    entry = root
    for part in ("", *path.relative_to(root).parts):
        entry = entry / part
        info = entry.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (entry != path and not stat.S_ISDIR(info.st_mode))):
            raise exc
    if ((func is os.unlink and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
            or (func is os.rmdir and not stat.S_ISDIR(info.st_mode))
            or not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY):
        raise exc
    os.chmod(path, info.st_mode | stat.S_IWRITE)
    func(path)


def _remove_tree(path: Path, *, root: Path | None = None) -> None:
    owned_root = path if root is None else root
    try:
        if path.exists():
            shutil.rmtree(path, onexc=lambda func, entry, exc: _retry_readonly(func, entry, exc, owned_root))
    except OSError as exc:
        raise WorktreeRemoveError(f"could not remove {path}: {exc}") from exc


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _guard.run_git_write(args, str(cwd), config=("core.autocrlf=false",))


def owner_record(path: Path | str) -> Path:
    """The ledger record that names the run which created the worktree at ``path``."""
    key = hashlib.sha256(_norm(path).encode("utf-8")).hexdigest()
    return Path.home().joinpath(*OWNER_DIR, key + ".json")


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

    @staticmethod
    def _check_location(folder: Path, repo: Path | None) -> None:
        if _under_onedrive(folder):
            raise WorktreeError(
                f"temp directory {folder} is under OneDrive; refusing to create a worktree"
            )
        if repo is not None and _is_inside(folder, repo.resolve()):
            raise WorktreeError(
                f"temp directory {folder} is the repository {repo.resolve()} or inside it; "
                "refusing to create a worktree"
            )

    @staticmethod
    def allocate_path(repo: Path | None = None) -> Path:
        """A fresh, absent path under the system temp directory for a worktree.

        The folder is reserved with ``tempfile.mkdtemp`` and then removed so
        that ``git worktree add`` can create it. Refuses a temp root under
        OneDrive (and, when ``repo`` is given, one inside the repository).
        """
        temp_root = Path(tempfile.gettempdir()).resolve()
        WorktreeManager._check_location(temp_root, Path(repo) if repo is not None else None)
        path = Path(tempfile.mkdtemp(prefix="redrabbit-wt-", dir=str(temp_root)))
        path.rmdir()
        return path

    def create(self, repo: Path, commit: str, path: Path | None = None, entry: str | None = None) -> Path:
        """Add a detached worktree at ``commit`` (no patch is applied; see :meth:`apply`).

        With ``entry``, the id of this process's live entry, the ownership ledger records
        the worktree, the repository, that id and this runner's exact identity. Only
        ``containment recover`` for that entry, after that runner is gone, removes it.
        """
        repo = Path(repo)
        if path is None:
            path = self.allocate_path(repo)
        else:
            path = Path(path)
            self._check_location(path.resolve().parent, repo)
            if path.exists() and (not path.is_dir() or any(path.iterdir())):
                raise WorktreeError(f"worktree path {path} already exists and is not empty")
        added = False
        try:
            proc = _git(["worktree", "add", "--no-checkout", "--detach", str(path), commit], repo)
            if proc.returncode != 0:
                raise WorktreeError(
                    f"git worktree add failed for commit {commit!r}: {proc.stderr.strip()}"
                )
            added = True
            self._repos[path] = repo
            self._active.add(path)
            # The checkout ``worktree add`` would run, run in the new worktree's own config context.
            checkout = _git(["reset", "--hard", "--no-recurse-submodules", "--quiet"], path)
            if checkout.returncode != 0:
                error = WorktreeError(f"git checkout of commit {commit!r} failed: {checkout.stderr.strip()}")
                try:
                    self.remove(path)
                except WorktreeRemoveError as removal_error:
                    raise removal_error from error
                raise error
            if entry is not None:
                common = _guard.run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], str(repo))
                if common.returncode != 0 or not common.stdout.strip():
                    raise WorktreeError(f"cannot record ownership of worktree {path}: {common.stderr.strip()}")
                record = owner_record(path)
                record.parent.mkdir(parents=True, exist_ok=True)
                with open(record, "x", encoding="utf-8") as fh:
                    json.dump({"worktree": _norm(path), "common": _norm(common.stdout.strip()), "entry": entry,
                               "pid": os.getpid(), "start": live.process_start(os.getpid())}, fh)
        except BaseException as exc:
            if not added:
                try:
                    _remove_tree(path)
                except WorktreeRemoveError as removal_error:
                    raise removal_error from exc
            raise
        return path

    @staticmethod
    def owner(repo: Path, path: Path) -> dict | None:
        """The ledger record of the run that created ``path`` for ``repo``, or None.

        None also when the record is unreadable or names another worktree or repository.
        """
        common = _guard.run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], str(repo))
        if common.returncode != 0 or not common.stdout.strip():
            return None
        try:
            data = live.read_json(owner_record(path))  # bounded, no FIFO or link: any user code can plant it
        except (OSError, ValueError):
            return None
        if (not isinstance(data, dict) or set(data) != {"worktree", "common", "entry", "pid", "start"}
                or data["worktree"] != _norm(path) or data["common"] != _norm(common.stdout.strip())
                or not isinstance(data["entry"], str) or type(data["pid"]) is not int
                or type(data["start"]) is not int):
            return None
        return data

    @staticmethod
    def apply(worktree: Path, patch: str) -> None:
        """Apply ``patch`` to an existing worktree; raises :class:`PatchApplyError`.

        A guard refusal is no answer about the patch: it raises :class:`WorktreeError`.
        """
        # The patch is piped as bytes so no newline translation can touch it
        # (a text-mode pipe would turn "\n" into "\r\n" on Windows).
        proc = _guard.run_git_write(
            ["apply"], str(worktree), patch.encode("utf-8"), config=("core.autocrlf=false",), binary=True
        )
        if isinstance(proc, _guard.GitRefused):
            raise WorktreeError(f"git apply did not run: {proc.stderr.decode('utf-8', errors='replace').strip()}")
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            raise PatchApplyError(f"git apply failed: {stderr}")

    @staticmethod
    def _is_listed(repo: Path, path: Path) -> bool:
        listed = _guard.run_git(["worktree", "list", "--porcelain"], str(repo))
        if listed.returncode != 0:
            return True  # cannot tell, so treat as still registered
        want = _norm(path)
        return any(
            line.startswith("worktree ") and _norm(line[len("worktree "):]) == want
            for line in listed.stdout.splitlines()
        )

    @staticmethod
    def _try_clear(path: Path) -> bool:
        _remove_tree(path)
        return not path.exists()

    def remove(self, path: Path, repo: Path | None = None) -> None:
        """Remove a worktree. Safe to call again for a path that is already gone.

        Raises :class:`WorktreeRemoveError` unless ``git worktree remove --force``
        (when the path exists) and ``git worktree prune`` both succeed, the path
        is absent and ``git worktree list --porcelain`` no longer names it.
        Callers unregister the live entry only after this returns.
        """
        path = Path(path)
        repo = Path(repo) if repo is not None else self._repos.get(path)
        if repo is None or not Path(repo).exists():
            _remove_tree(path)
            if path.exists():
                raise WorktreeRemoveError(f"could not remove {path}: repository unknown")
            self._active.discard(path)
            owner_record(path).unlink(missing_ok=True)
            return
        problems: list[str] = []
        if path.exists():
            proc = _git(["worktree", "remove", "--force", str(path)], repo)
            if proc.returncode != 0 and self._is_listed(repo, path):
                problems.append(f"git worktree remove failed: {proc.stderr.strip()}")
            elif proc.returncode != 0 and not self._try_clear(path):
                # git already dropped its record (an earlier removal failed part-way)
                # but the folder is still held: report it.
                problems.append(f"git worktree remove failed: {proc.stderr.strip()}")
        prune = _git(["worktree", "prune"], repo)
        if prune.returncode != 0:
            problems.append(f"git worktree prune failed: {prune.stderr.strip()}")
        if not problems and path.exists():
            _remove_tree(path)
        if path.exists():
            problems.append(f"path still exists: {path}")
        listed = _guard.run_git(["worktree", "list", "--porcelain"], str(repo))
        if listed.returncode != 0:
            problems.append(f"git worktree list failed: {listed.stderr.strip()}")
        else:
            want = _norm(path)
            for line in listed.stdout.splitlines():
                if line.startswith("worktree ") and _norm(line[len("worktree "):]) == want:
                    problems.append(f"git still lists the worktree {path}")
                    break
        if problems:
            raise WorktreeRemoveError("; ".join(problems))
        self._active.discard(path)
        owner_record(path).unlink(missing_ok=True)
