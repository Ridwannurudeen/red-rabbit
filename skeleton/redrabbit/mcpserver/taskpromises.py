"""Find a task in ``tasks.md`` and split its ``_Requirements:`` line. Pure."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

REQUIREMENTS_SOURCE = "working tree"

_CHECKBOX = re.compile(r"(\s*[-*+]\s+\[)([ x-])(\]\s*)(\S+)?.*")
_HEADING = re.compile(r"\s{0,3}#{1,6}\s")
_REQ_LINE = re.compile(r"\s*(?:[-*+]\s+)?_Requirements:\s*(.*?)\s*")


@dataclass(frozen=True)
class TaskBlock:
    task_id: str
    line_index: int
    state: str  # " ", "-" or "x"
    requirements_line: str | None  # the text after "_Requirements:", without the closing "_"


@dataclass(frozen=True)
class TaskPromises:
    task: str
    matched: tuple[str, ...]
    unmatched: tuple[str, ...]
    requirements_source: str = REQUIREMENTS_SOURCE


class TaskNotFound(ValueError):
    """The task id is not in ``tasks.md`` or the task has no ``_Requirements:`` line."""


def _lines(text: str | Sequence[str]) -> list[str]:
    return text.split("\n") if isinstance(text, str) else list(text)


def find_task(text: str | Sequence[str], task_id: str) -> TaskBlock | None:
    """Return the first checkbox task whose first token after the checkbox is ``task_id``."""
    lines = _lines(text)
    for i, line in enumerate(lines):
        m = _CHECKBOX.fullmatch(line.rstrip("\r"))
        if m is None or m.group(4) != task_id:
            continue
        req: str | None = None
        for later in lines[i + 1 :]:
            bare = later.rstrip("\r")
            if _CHECKBOX.fullmatch(bare) or _HEADING.match(bare):
                break
            r = _REQ_LINE.fullmatch(bare)
            if r is not None:
                body = r.group(1)
                if body.endswith("_"):
                    body = body[:-1]
                req = body.strip()
                break
        return TaskBlock(task_id=task_id, line_index=i, state=m.group(2), requirements_line=req)
    return None


def split_requirements(line: str) -> list[str]:
    """Split a requirements line on commas; blank tokens are dropped."""
    return [t.strip() for t in line.split(",") if t.strip()]


def build_task_promises(
    tasks_text: str, criterion_ids: Sequence[str], task_id: str
) -> TaskPromises:
    """Split the task's requirement tokens into criterion ids and the rest."""
    block = find_task(tasks_text, task_id)
    if block is None:
        raise TaskNotFound(f"task {task_id!r} is not in tasks.md")
    if block.requirements_line is None:
        raise TaskNotFound(f"task {task_id!r} has no _Requirements: line")
    ids = set(criterion_ids)
    tokens = split_requirements(block.requirements_line)
    return TaskPromises(
        task=task_id,
        matched=tuple(t for t in tokens if t in ids),
        unmatched=tuple(t for t in tokens if t not in ids),
    )
