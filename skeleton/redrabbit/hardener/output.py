"""The Out_Folder of a hardener run (design "Output (output.py)").

The folder holds ``harden-record.json`` and, for each Selected_Hole whose failing proof is neither
``attempt check`` nor ``hardener session``, one ``p<n>-<id>/proposed-tests.diff``. An
Unselected_Hole never gets a folder. Diff files are written first and the record last, each by an
atomic replace. Nothing is ever written into the Repo, and no diff file is written when a worktree
removal, a headcount or a repository file check failed.

``record`` is a ``HardenRecord`` (``redrabbit.hardener.hardenrecord``) or the plain mapping that
``hardenrecord.dumps`` writes: entries are read by key or by attribute, so this module does not
need the record module to be importable unless an object record has to be serialised.

Imports nothing from the planter at load time. ``claims.sanitize_promise_id`` is imported at call
time (Requirement 18.1 forbids a copy).
"""

from __future__ import annotations

import json
import os
import shlex
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "DIFF_NAME", "NO_DIFF_PROOFS", "RECORD_NAME", "apply_lines", "atomic_write_bytes",
    "promise_folder_name", "write_out_folder",
]

RECORD_NAME = "harden-record.json"
DIFF_NAME = "proposed-tests.diff"
NO_DIFF_PROOFS = ("attempt check", "hardener session")
_NO_DIFF_STOPS = ("worktree removal failed", "repository files changed")


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def promise_folder_name(position: int, promise_id: str) -> str:
    """``p<position>-<sanitized id>``."""
    from redrabbit.planter.claims import sanitize_promise_id

    if isinstance(position, bool) or not isinstance(position, int) or position < 0:
        raise ValueError(f"promise position must be a non-negative integer, got {position!r}")
    return f"p{position}-{sanitize_promise_id(promise_id)}"


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Replace ``path`` with exactly ``data``: temp file in the same folder, then ``os.replace``."""
    target = Path(path)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _record_text(record: Any) -> str:
    if isinstance(record, Mapping):
        return json.dumps(record, indent=2) + "\n"
    from redrabbit.hardener import hardenrecord

    return hardenrecord.dumps(record)


def _run_stopped_for_diffs(record: Any) -> bool:
    stopped = _get(record, "stopped")
    if isinstance(stopped, str) and stopped.startswith(_NO_DIFF_STOPS):
        return True
    headcount = _get(record, "headcount")
    return _get(headcount, "result") == "failed" if headcount is not None else False


def _diff_rel(entry: Any) -> str:
    return f"{promise_folder_name(_get(entry, 'promise_position'), _get(entry, 'promise_id'))}/{DIFF_NAME}"


def _wants_diff(entry: Any) -> bool:
    return bool(_get(entry, "selected")) and _get(entry, "failing_proof") not in NO_DIFF_PROOFS


def write_out_folder(out: Path, record: Any, diffs: Mapping[str, bytes]) -> list[Path]:
    """Write the diff files, then the record. Return the paths in write order.

    ``diffs`` maps a promise id to the bytes of its Proposed_Diff. A diff for a promise that may
    not have a file (unselected, ``attempt check``, ``hardener session``, or an unknown id) is a
    bug and raises ``ValueError`` before anything is written. A stopped run (removal failure,
    repository files changed, headcount failed) writes the record only.
    """
    out = Path(out)
    entries = {_get(e, "promise_id"): e for e in _get(record, "promises", ())}
    text = _record_text(record)
    if "\r" in text:
        raise ValueError("the record text must not contain a carriage return")
    stopped_run = _run_stopped_for_diffs(record)
    plan: list[tuple[Path, bytes]] = []
    for promise_id, data in diffs.items():
        entry = entries.get(promise_id)
        if entry is None or not _wants_diff(entry):
            raise ValueError(f"no diff file is allowed for promise {promise_id!r}")
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError(f"the diff of promise {promise_id!r} is not bytes")
        if stopped_run:
            continue
        rel = _diff_rel(entry)
        stored = _get(entry, "diff_path")
        if stored is not None and stored != rel:
            raise ValueError(f"diff_path {stored!r} of promise {promise_id!r} is not {rel!r}")
        plan.append((out / rel, bytes(data)))
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for path, data in plan:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, data)
        written.append(path)
    record_path = out / RECORD_NAME
    atomic_write_bytes(record_path, text.encode("utf-8"))
    written.append(record_path)
    return written


def apply_lines(record: Any, repo: Path, out: Path | None = None) -> list[str]:
    """One ``git -C <repo> apply <diff>`` line per selected CLOSED entry, and for no other entry.

    The diff path is the entry's ``diff_path``, made absolute under ``out`` when ``out`` is given.
    """
    lines: list[str] = []
    for entry in _get(record, "promises", ()):
        if not (_get(entry, "selected") is True and _get(entry, "state") == "CLOSED"):
            continue
        rel = _get(entry, "diff_path")
        if not rel:
            raise ValueError(f"promise {_get(entry, 'promise_id')!r} is CLOSED without a diff path")
        diff = str(Path(out) / rel) if out is not None else str(rel)
        lines.append(f"git -C {shlex.quote(str(repo))} apply {shlex.quote(diff)}")
    return lines
