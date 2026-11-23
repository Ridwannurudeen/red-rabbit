"""Pre-checkout tree validation and object-store checks.

``validate`` is a pure function over parsed ``git ls-tree`` entries.
``validate_tree`` is the one Git call. Everything fails closed: the caller
records ``tree rejected`` and starts no checkout.

``dirs`` (clone, home, tmp attributes) and ``run`` (a callable shaped like
``gitenv.run_bounded``) are duck typed so this module imports nothing from
``clone.py``.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from guarddrill.census import (
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_MAX_COMPONENT_BYTES,
    CENSUS_MAX_PATH_BYTES,
    CENSUS_MAX_TREE_BYTES,
    CENSUS_MAX_TREE_DEPTH,
    CENSUS_MAX_TREE_ENTRIES,
)
from guarddrill.census.gitenv import Deadline, ScanTimeout, git_env

ALLOWED_MODES = frozenset({"100644", "100755", "040000"})

_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
    | {"COM\u00b9", "COM\u00b2", "COM\u00b3", "LPT\u00b9", "LPT\u00b2", "LPT\u00b3"}
)


@dataclass(frozen=True)
class TreeEntry:
    mode: str
    kind: str
    size: int  # logical blob size; -1 when git prints "-" (not a blob)
    path_bytes: bytes


def parse_ls_tree(raw: bytes) -> list[TreeEntry]:
    """Parse ``git ls-tree -r -z -l --full-tree`` output. Raises ValueError."""
    entries: list[TreeEntry] = []
    if not raw:
        return entries
    records = raw.split(b"\0")
    if records and records[-1] == b"":
        records.pop()
    for rec in records:
        meta, tab, path = rec.partition(b"\t")
        if not tab:
            raise ValueError("missing tab")
        parts = meta.split()
        if len(parts) != 4:
            raise ValueError("bad meta")
        try:
            mode, kind, _sha, size_s = (p.decode("ascii") for p in parts)
        except UnicodeDecodeError as exc:
            raise ValueError("bad meta") from exc
        if size_s == "-":
            size = -1
        elif size_s.isascii() and size_s.isdigit():
            size = int(size_s)
        else:
            raise ValueError("bad size")
        entries.append(TreeEntry(mode, kind, size, path))
    return entries


def _bad_component(comp: bytes) -> str | None:
    if not comp:
        return "empty component"
    if len(comp) > CENSUS_MAX_COMPONENT_BYTES:
        return "component too long"
    try:
        name = comp.decode("utf-8")
    except UnicodeDecodeError:
        return "name not utf-8"
    if "\ufffd" in name:
        return "name not utf-8"
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        return "control character"
    if "\\" in name:
        return "backslash"
    if ":" in name:
        return "colon"
    if name in (".", ".."):
        return "traversal segment"
    if name.lower() == ".git":
        return "git folder name"
    if name.endswith(".") or name.endswith(" "):
        return "trailing dot or space"
    stem = name.split(".", 1)[0].upper()
    if stem in _RESERVED:
        return "reserved device name"
    return None


def validate(entries: Sequence[TreeEntry]) -> str | None:
    """Return None when the tree is acceptable, else a short internal cause."""
    if len(entries) > CENSUS_MAX_TREE_ENTRIES:
        return "too many entries"
    total = 0
    for e in entries:
        if e.mode not in ALLOWED_MODES:
            return "mode not allowed"
        path = e.path_bytes
        if not path:
            return "empty path"
        if len(path) > CENSUS_MAX_PATH_BYTES:
            return "path too long"
        comps = path.split(b"/")
        if len(comps) > CENSUS_MAX_TREE_DEPTH:
            return "path too deep"
        for comp in comps:
            cause = _bad_component(comp)
            if cause:
                return cause
        if e.size > 0:
            total += e.size
            if total > CENSUS_MAX_TREE_BYTES:
                return "tree too large"
    return None


def check_object_store(clone: Path, deadline: Deadline) -> str | None:
    """No alternates and no file with a link count above 1. Fail closed."""
    clone = Path(clone)
    objects = clone / ".git" / "objects"
    try:
        deadline.check()
        for name in ("alternates", "http-alternates"):
            try:
                os.lstat(objects / "info" / name)
            except FileNotFoundError:
                continue
            return f"{name} present"
        stack = [str(clone / ".git")]
        while stack:
            current = stack.pop()
            with os.scandir(current) as it:
                for de in it:
                    deadline.check()
                    st = os.lstat(de.path)  # DirEntry.stat lacks st_nlink on Windows
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(de.path)
                    elif stat.S_ISREG(st.st_mode):
                        if st.st_nlink > 1:
                            return "hardlinked file"
    except ScanTimeout:
        return "scan timed out"
    except OSError:
        return "object store unreadable"
    return None


def validate_tree(entry, dirs, run, deadline: Deadline) -> bool:
    """List the fetched commit's tree and validate it. True only when accepted."""
    try:
        deadline.check()
        env = git_env(Path(dirs.home), Path(dirs.tmp))
        result = run(
            ["git", "ls-tree", "-r", "-z", "-l", "--full-tree", entry.sha],
            Path(dirs.clone),
            env,
            CENSUS_GIT_OP_TIMEOUT_SECONDS,
        )
        if result.timed_out or result.returncode != 0 or result.truncated:
            return False
        out = result.stdout
        raw = out if isinstance(out, bytes) else out.encode("utf-8", errors="replace")
        return validate(parse_ls_tree(raw)) is None
    except Exception:
        return False
