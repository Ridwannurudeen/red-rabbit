"""Delete test paths and repository hooks from a worktree on the disk.

File-system only: no git state is read. Links are never followed.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from redrabbit.planter.rules import is_test_path
from redrabbit.worktree import WorktreeRemoveError, _remove_tree, _retry_readonly

_HOOKS_DIR = (".kiro", "hooks")


class StripError(OSError):
    """Raised when a test path survives the deletion."""


@dataclass(frozen=True)
class StripReport:
    deleted_files: tuple[str, ...] = ()
    deleted_dirs: tuple[str, ...] = ()
    deleted_hooks: tuple[str, ...] = ()

    @property
    def deleted_count(self) -> int:
        return len(self.deleted_files) + len(self.deleted_dirs)

    def first(self, n: int = 200) -> tuple[str, ...]:
        return (self.deleted_files + self.deleted_dirs)[: max(n, 0)]


def _entries(folder: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as it:
            return sorted(it, key=lambda e: e.name)
    except OSError:
        return []


def _is_real_dir(entry: os.DirEntry) -> bool:
    try:
        info = entry.stat(follow_symlinks=False)
        return (stat.S_ISDIR(info.st_mode)
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def _files_below(folder: Path, rel: str) -> list[str]:
    """Every file or link below ``folder``, as sorted POSIX paths (links not followed)."""
    found: list[str] = []
    for entry in _entries(folder):
        child = f"{rel}/{entry.name}"
        if _is_real_dir(entry):
            found.extend(_files_below(Path(entry.path), child))
        else:
            found.append(child)
    return found


def _walk_test_paths(folder: Path, rel: str, top: bool) -> list[tuple[str, bool]]:
    """(relative path, is_dir) of the outermost test paths; a test folder is not entered."""
    found: list[tuple[str, bool]] = []
    for entry in _entries(folder):
        if top and entry.name == ".git":
            continue
        child = f"{rel}/{entry.name}" if rel else entry.name
        if _is_real_dir(entry):
            if is_test_path(child + "/"):
                found.append((child + "/", True))
            else:
                found.extend(_walk_test_paths(Path(entry.path), child, False))
        elif is_test_path(child):
            found.append((child, False))
    return found


def find_test_paths(root: Path) -> list[str]:
    """Outermost test paths under ``root`` (folders end with "/"), skipping the top ``.git``."""
    return sorted(p for p, _ in _walk_test_paths(Path(root), "", True))


def _unlink(path: Path, root: Path) -> None:
    try:
        try:
            os.unlink(path)
        except OSError as exc:
            info = path.lstat()
            if (stat.S_ISDIR(info.st_mode)
                    and getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                os.rmdir(path)  # a Windows directory link
            else:
                _retry_readonly(os.unlink, path, exc, root)
    except OSError as exc:
        raise WorktreeRemoveError(f"could not remove {path}: {exc}") from exc


def strip_tree(root: Path) -> StripReport:
    """Delete every test path under ``root``, then re-walk and raise on any survivor."""
    root = Path(root)
    files: list[str] = []
    dirs: list[str] = []
    for rel, is_dir in _walk_test_paths(root, "", True):
        target = root / rel.rstrip("/")
        if is_dir:
            dirs.append(rel)
            files.extend(_files_below(target, rel.rstrip("/")))
            _remove_tree(target, root=root)
        else:
            files.append(rel)
            _unlink(target, root)
    left = find_test_paths(root)
    if left:
        raise StripError(f"test path survived the strip: {left[0]}")
    return StripReport(
        deleted_files=tuple(sorted(files)),
        deleted_dirs=tuple(sorted(dirs)),
        deleted_hooks=(),
    )


def delete_repo_hooks(root: Path) -> tuple[str, ...]:
    """Delete every entry under ``.kiro/hooks/``; return the deleted POSIX paths."""
    root = Path(root)
    hooks = root.joinpath(*_HOOKS_DIR)
    prefix = "/".join(_HOOKS_DIR)
    deleted: list[str] = []
    for folder in (root, root / ".kiro", hooks):
        try:
            info = folder.lstat()
        except FileNotFoundError:
            return ()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return ()
    for entry in _entries(hooks):
        rel = f"{prefix}/{entry.name}"
        if _is_real_dir(entry):
            deleted.extend(_files_below(Path(entry.path), rel))
            _remove_tree(Path(entry.path), root=root)
        else:
            deleted.append(rel)
            _unlink(Path(entry.path), root)
    return tuple(sorted(deleted))
