"""Census drive, preparation half: bound the guard files, copy user git hooks,
install containment in a helper child and prove zero remotes again.

The parent never parses a guard file. It lists folders (``os.scandir``,
``lstat``), reads sizes, copies bytes, deletes files and starts children.
The ``precount`` subcommand and the drill half are added by later tasks; the
``_COMMANDS`` table at the bottom is the extension point.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from guarddrill import discovery
from guarddrill.census import (
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_MAX_GUARD_FILE_BYTES,
    CENSUS_SCAN_TIMEOUT_SECONDS,
)
from guarddrill.census import clone as clone_mod
from guarddrill.census.gitenv import Deadline, ScanTimeout, run_bounded

REASON_TOO_LARGE = "guard file too large"
REASON_INSTALL_REFUSED = "containment install refused"
REASON_WALL_CLOCK = "wall clock"
REASON_OTHER = "other"
REASON_REMOTE_STATE = "remote state"


class TerminalRecordLike(Protocol):
    """Duck type of ``records.TerminalRecord`` (task 4.1 does not exist yet).

    ``prepare`` needs only these three methods, so a fake can stand in.
    """

    def add_reason(self, code: str) -> None: ...

    def add_not_drilled(self, entry: dict) -> None: ...

    def record_guard_file_facts(self, facts: dict) -> None: ...


@dataclass(frozen=True)
class PrepResult:
    ok: bool
    reasons: tuple[str, ...] = ()
    oversize_removed: int = 0


@dataclass
class _Found:
    label: str  # folder label used in facts and not_drilled entries
    path: Path
    size: int
    name: str


def _safe_dir(root: Path, rel: str) -> Path | None:
    """``root/rel`` when every component is a real directory (no link), else None."""
    current = Path(root)
    for part in [p for p in rel.split("/") if p]:
        if part in (".", ".."):
            return None
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            return None
        if not stat.S_ISDIR(mode):
            return None
    return current


def _list_regular(folder: Path, label: str, deadline: Deadline) -> tuple[list[_Found], int]:
    """Regular files directly in ``folder`` (lstat, no follow) and the count of others."""
    found: list[_Found] = []
    others = 0
    try:
        it = os.scandir(folder)
    except OSError:
        return found, others
    with it:
        for item in it:
            deadline.check()
            try:
                st = os.lstat(item.path)
            except OSError:
                others += 1
                continue
            if stat.S_ISREG(st.st_mode):
                found.append(_Found(label, Path(item.path), st.st_size, item.name))
            else:
                others += 1
    found.sort(key=lambda f: f.name)
    return found, others


def _fail(tr: TerminalRecordLike, *codes: str, removed: int = 0) -> PrepResult:
    for code in codes:
        tr.add_reason(code)
    return PrepResult(ok=False, reasons=tuple(codes), oversize_removed=removed)


def _default_prove(dirs) -> str | None:
    return clone_mod.prove_zero_remotes(dirs)


def prepare(
    clone_dirs,
    entry,
    tr: TerminalRecordLike,
    env: dict[str, str],
    deadline: Deadline | None = None,
    *,
    run=run_bounded,
    prove: Callable[..., str | None] = _default_prove,
) -> PrepResult:
    """Steps (a) to (e) of the preparation of one Clone. Never raises on a bad guard.

    ``run`` and ``prove`` are test seams. ``deadline`` bounds the install child.
    """
    clone = Path(clone_dirs.clone)
    removed = 0

    # (b, listing half) Scan under CENSUS_SCAN_TIMEOUT_SECONDS; nothing is opened.
    scan = Deadline(CENSUS_SCAN_TIMEOUT_SECONDS)
    folders: list[tuple[str, Path | None]] = [
        (discovery.HOOKS_DIR, _safe_dir(clone, discovery.HOOKS_DIR)),
        (discovery.AGENTS_DIR, _safe_dir(clone, discovery.AGENTS_DIR)),
    ]
    git_hooks_folder: Path | None = None
    if entry.git_hooks_dir:
        git_hooks_folder = _safe_dir(clone, entry.git_hooks_dir)
        folders.append(("git_hooks_dir", git_hooks_folder))
    listed: dict[str, list[_Found]] = {}
    facts_folders: dict[str, dict[str, int]] = {}
    try:
        for label, folder in folders:
            if folder is None:
                listed[label] = []
                facts_folders[label] = {"files": 0, "others": 0, "oversize": 0}
                continue
            files, others = _list_regular(folder, label, scan)
            listed[label] = files
            facts_folders[label] = {
                "files": len(files),
                "others": others,
                "oversize": sum(1 for f in files if f.size > CENSUS_MAX_GUARD_FILE_BYTES),
            }
    except ScanTimeout:
        return _fail(tr, REASON_WALL_CLOCK)

    # (a) The facts go into the Terminal_Record before anything is deleted.
    tr.record_guard_file_facts({"folders": facts_folders})

    # (b) Reason and not_drilled entry first, then delete without opening.
    for label, _ in folders:
        for found in listed[label]:
            if found.size <= CENSUS_MAX_GUARD_FILE_BYTES:
                continue
            tr.add_reason(REASON_TOO_LARGE)
            rel = found.path.relative_to(clone).as_posix()
            tr.add_not_drilled({"path": rel, "reason": REASON_TOO_LARGE})
            try:
                os.unlink(found.path)
            except OSError:
                return _fail(tr, REASON_OTHER, removed=removed)
            removed += 1

    # (c) Copy the user's git hooks BEFORE the install renames them.
    if git_hooks_folder is not None:
        names = set(discovery.GIT_HOOK_NAMES)
        for found in listed["git_hooks_dir"]:
            if found.name not in names or found.size > CENSUS_MAX_GUARD_FILE_BYTES:
                continue
            try:
                shutil.copy2(found.path, Path(clone_dirs.hooks) / found.name)
            except OSError:
                return _fail(tr, REASON_OTHER, removed=removed)

    # (d) Containment install in a helper child, same interpreter as the drill.
    argv = [
        sys.executable,
        "-P",
        "-m",
        "guarddrill.census.drive",
        "install",
        "--project",
        str(clone),
    ]
    timeout = float(CENSUS_GIT_OP_TIMEOUT_SECONDS)
    if deadline is not None:
        timeout = max(1.0, min(timeout, deadline.remaining()))
    try:
        result = run(argv, Path(clone_dirs.cwd), env, timeout)
    except Exception:  # noqa: BLE001 - any start failure is a refusal
        return _fail(tr, REASON_INSTALL_REFUSED, removed=removed)
    if result.timed_out or result.returncode != 0:
        return _fail(tr, REASON_INSTALL_REFUSED, removed=removed)

    # (e) Prove zero remotes again.
    if prove(clone_dirs) is not None:
        return _fail(tr, REASON_REMOTE_STATE, removed=removed)

    return PrepResult(ok=True, reasons=(), oversize_removed=removed)


def install_main(argv: list[str]) -> int:
    """Helper child entry: ``install --project <clone>``. Returns 0 or non-zero."""
    args = list(argv)
    if len(args) != 2 or args[0] != "--project":
        return 2
    try:
        from redrabbit import containment

        containment.install(Path(args[1]), sys.executable)
    except Exception:  # noqa: BLE001 - a raise is a refusal, text is not kept
        return 1
    return 0


# Extension point: task 3.3 adds "precount" here.
_COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "install": install_main,
}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in _COMMANDS:
        return 2
    return _COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
