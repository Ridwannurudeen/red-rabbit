"""Source_Records as bytes: hash, Run_Id and a location that is never an absolute path.

``work_tree_root`` walks parent folders for a ``.git`` entry and starts no process.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from redrabbit.inputs import InputError
from redrabbit.live import read_regular

KINDS = ("drill", "harden", "guard")
OUTSIDE = "held outside the repository"
MAX_SOURCE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class SourceFile:
    kind: str  # "drill" | "harden" | "guard"
    data: bytes
    sha256: str  # of data
    run_id: str  # sha256[:12]
    location: str  # repo-relative path with "/", or "held outside the repository"
    name: str  # file name only


def run_id(data: bytes) -> str:
    """The first 12 lowercase hex characters of the sha256 of ``data``."""
    return hashlib.sha256(data).hexdigest()[:12]


def work_tree_root(path: Path) -> Path | None:
    """The nearest folder, from ``path`` upward, that holds a ``.git`` entry; else None."""
    start = Path(path).resolve()
    folder = start if start.is_dir() else start.parent
    for candidate in (folder, *folder.parents):
        if os.path.lexists(candidate / ".git"):
            return candidate
    return None


def repo_relative(path: Path) -> str | None:
    """The resolved path within its input working tree, joined with ``/``; else None."""
    absolute = Path(path).absolute()
    folder = absolute if absolute.is_dir() else absolute.parent
    root = None
    crossed_link = False
    for candidate in (folder, *folder.parents):
        if os.path.lexists(candidate / ".git") and (root is None or crossed_link):
            root = candidate
            crossed_link = False
        if candidate.is_symlink() or candidate.is_junction():
            crossed_link = True
    if root is None:
        return None
    try:
        return absolute.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def read_text_file(path: Path, limit: int, label: str) -> str:
    try:
        return read_regular(path, limit).decode("utf-8")
    except (ValueError, OSError) as exc:
        raise InputError(f"{label}: expected a regular file of at most {limit} bytes containing UTF-8") from exc


def read_source(kind: str, path: Path) -> SourceFile:
    """Read ``path`` as bytes. Raises InputError that names the argument and the file."""
    if kind not in KINDS:
        raise ValueError(f"unknown source kind {kind!r}")
    path = Path(path)
    try:
        data = read_regular(path, MAX_SOURCE_BYTES)
    except ValueError as exc:
        raise InputError(f"--{kind} {path.name}: expected a regular file of at most {MAX_SOURCE_BYTES} bytes") from exc
    except OSError as exc:
        raise InputError(f"--{kind} {path.name}: cannot read: {exc.strerror or exc}") from exc
    relative = repo_relative(path)
    return SourceFile(
        kind=kind,
        data=data,
        sha256=hashlib.sha256(data).hexdigest(),
        run_id=run_id(data),
        location=OUTSIDE if relative is None else relative,
        name=path.name,
    )
