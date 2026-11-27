"""The Metadata_Only_Allowance (design D10).

``require_clean`` refuses any change, with one exception: the checkbox line of the
identified task in ``<spec folder>/tasks.md`` going from ``[ ]`` or ``[-]`` to
``[x]``, with every other byte unchanged. Only read-only git commands are run.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .taskpromises import find_task

_BOX = re.compile(r"(\s*[-*+]\s+\[)([ -])(\].*)", re.DOTALL)


@dataclass(frozen=True)
class Allowance:
    path: str
    task: str


def checkbox_transition_only(head: bytes, work: bytes, task_id: str) -> bool:
    """True when ``work`` differs from ``head`` by the task's checkbox going to ``[x]``."""
    try:
        h = head.decode("utf-8").split("\n")
        w = work.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return False
    if len(h) != len(w):
        return False
    diff = [i for i in range(len(h)) if h[i] != w[i]]
    if len(diff) != 1:
        return False
    i = diff[0]
    block = find_task(h, task_id)
    if block is None or block.line_index != i:
        return False
    m = _BOX.fullmatch(h[i])
    return m is not None and w[i] == m.group(1) + "x" + m.group(3)


def _spec_rel(repo: Path, spec_folder: str | Path) -> str | None:
    p = Path(spec_folder)
    if p.is_absolute():
        try:
            p = p.resolve().relative_to(repo.resolve())
        except ValueError:
            return None
    return (PurePosixPath(*p.parts) / "tasks.md").as_posix()


def metadata_allowance(
    repo: str | Path, spec_folder: str | Path, task_id: str
) -> Allowance | None:
    """Return the allowance when the one dirty path is the task's checkbox flip, else None."""
    repo = Path(repo)
    rel = _spec_rel(repo, spec_folder)
    if rel is None or not task_id:
        return None
    try:
        status = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            cwd=str(repo),
            stdin=subprocess.DEVNULL,  # never inherit the MCP protocol pipe
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if status.returncode != 0:
        return None
    entries = [e for e in status.stdout.split("\0") if e]
    if len(entries) != 1:
        return None
    entry = entries[0]
    if entry[:2] != " M" or entry[2:3] != " " or entry[3:] != rel:
        return None
    try:
        # Bytes are needed so line endings are compared exactly; no text decoding here.
        shown = subprocess.run(
            ["git", "show", f"HEAD:{rel}"],
            cwd=str(repo),
            stdin=subprocess.DEVNULL,  # never inherit the MCP protocol pipe
            capture_output=True,
            check=False,
        )
        if shown.returncode != 0:
            return None
        work = (repo / rel).read_bytes()
    except OSError:
        return None
    if checkbox_transition_only(shown.stdout, work, task_id):
        return Allowance(path=rel, task=task_id)
    return None
