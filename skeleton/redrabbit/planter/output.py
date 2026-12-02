"""Write the Out_Folder of a plant run, in a fixed order.

Order: every ``<Rabbit_Id>.diff``, then ``witnesses/``, ``rejected/``,
``controls/``, then ``planter-record.json``, then ``rabbits.json`` last. A crash
before the last write leaves no ``rabbits.json``, so the drill refuses the folder
instead of reading half of it. The Out_Folder is created at the first write.

Diffs, witnesses and rejected files are written byte for byte through
``outfiles.write_bytes_file``. The two JSON files go through
``outfiles.write_text_file``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Sequence

from redrabbit import outfiles
from redrabbit.manifest import MANIFEST_NAME, ManifestEntry
from redrabbit.planter import plantrecord
from redrabbit.planter.plan import PlantOutcome

DESCRIPTION_LIMIT = 300
WITNESS_DIR = "witnesses"
REJECTED_DIR = "rejected"
CONTROLS_DIR = "controls"

_ORDER_RE = re.compile(r"p([0-9]+)-.*-r([0-9]+)\Z")
_LINE_BREAKS_RE = re.compile(r"\r\n|\r|\n|\u2028|\u2029|\x0b|\x0c|\x1c|\x1d|\x1e|\x85")


def write_diff(path: Path, text: str) -> None:
    """Write ``text`` as UTF-8, with no newline translation and no byte order mark."""
    outfiles.write_bytes_file(Path(path), text.encode("utf-8"))


def manifest_text(entries: Sequence[ManifestEntry]) -> str:
    """The slice-format manifest text for ``entries``."""
    items = [
        {"criterion": e.criterion, "description": e.description, "diff": e.diff}
        for e in entries
    ]
    return json.dumps({"rabbits": items}, indent=2, ensure_ascii=False) + "\n"


def description_of(bug_shape: str, situation: str) -> str:
    """``<bug_shape>: <situation>`` on one line, cut at 300 characters."""
    text = _LINE_BREAKS_RE.sub(" ", f"{bug_shape}: {situation}")
    return text[:DESCRIPTION_LIMIT]


def _order_key(index: int, rabbit_id: str) -> tuple[int, int, int]:
    m = _ORDER_RE.match(rabbit_id)
    if m is None:
        return (10**9, 10**9, index)
    return (int(m.group(1)), int(m.group(2)), index)


def _ordered(items: Sequence[Any]) -> list[Any]:
    keyed = sorted(
        ((_order_key(i, r.rabbit_id), r) for i, r in enumerate(items)), key=lambda p: p[0]
    )
    return [r for _, r in keyed]


def _safe_rel(rel: str) -> PurePosixPath:
    """Check that ``rel`` is a plain relative path with no ``..`` part."""
    if not isinstance(rel, str) or not rel or "\\" in rel or "\x00" in rel:
        raise ValueError(f"unsafe output path: {rel!r}")
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts) or ":" in p.parts[0]:
        raise ValueError(f"unsafe output path: {rel!r}")
    return p


def _put_bytes(out: Path, rel: str, data: bytes, written: list[str]) -> None:
    target = out.joinpath(*_safe_rel(rel).parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    outfiles.write_bytes_file(target, data)
    written.append(str(target))


def _put_diff(out: Path, rel: str, text: str, written: list[str]) -> None:
    _put_bytes(out, rel, text.encode("utf-8"), written)


def _rabbit_description(r: Any) -> str:
    """The manifest description; a rabbit whose slice was not verified context-free says so."""
    text = description_of(r.bug_shape, r.situation)
    reason = _LINE_BREAKS_RE.sub(" ", getattr(r, "semantics_reason", "") or "").strip()
    if getattr(r, "semantics", "context-free") == "unverified" and reason:
        suffix = f" [semantics unverified: {reason[:80]}]"
        return text[: DESCRIPTION_LIMIT - len(suffix)] + suffix
    return text


def _entries(rabbits: Sequence[Any]) -> list[ManifestEntry]:
    return [
        ManifestEntry(
            diff=f"{r.rabbit_id}.diff",
            criterion=r.promise_id,
            description=_rabbit_description(r),
        )
        for r in rabbits
    ]


def _control_entries(outcome: PlantOutcome) -> list[ManifestEntry]:
    entries: list[ManifestEntry] = []
    for c in outcome.controls:
        retained_clean = c.mode == "clean" and c.path is not None  # observed, or caught (a finding)
        if not (getattr(c, "valid", False) or retained_clean) or c.rabbit_id not in outcome.control_diffs:
            continue
        reason = _LINE_BREAKS_RE.sub(" ", getattr(c, "reason", "") or "").strip()
        if c.mode == "clean" and c.situation:
            situation = _LINE_BREAKS_RE.sub(" ", c.situation).strip()
            reason = situation + (f"; {reason}" if reason else "")
        label = f"control {c.mode}" + (f" ({c.semantic_status})" if c.mode == "clean" else "")
        text = f"{label}: {reason}" if reason else label
        entries.append(
            ManifestEntry(
                diff=f"{c.rabbit_id}.diff",
                criterion=c.promise_id,
                description=text[:DESCRIPTION_LIMIT],
            )
        )
    return entries


def _witness_rel(key: str) -> str:
    key = key.replace("\\", "/")
    if key.startswith(WITNESS_DIR + "/"):
        return key
    return f"{WITNESS_DIR}/{key}"


def write_record_only(out: Path, record: Any) -> Path:
    """Write only ``planter-record.json`` (a run that proved nothing to keep)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / plantrecord.RECORD_FILE
    outfiles.write_text_file(target, plantrecord.dumps(record))
    return target


def write_out_folder(out: Path, outcome: PlantOutcome) -> list[str]:
    """Write the whole Out_Folder and return the written paths, in write order."""
    out = Path(out)
    rabbits = _ordered(outcome.rabbits)
    # Check everything that can fail on input before the first write.
    for r in rabbits:
        if r.rabbit_id not in outcome.rabbit_diffs:
            raise ValueError(f"no diff text for rabbit {r.rabbit_id!r}")
        _safe_rel(f"{r.rabbit_id}.diff")
    for key in outcome.witnesses:
        _safe_rel(_witness_rel(key))
    for rid in outcome.rejected_diffs:
        _safe_rel(f"{REJECTED_DIR}/{rid}.diff")
    for key in outcome.rejected_files:
        _safe_rel(f"{REJECTED_DIR}/{key}")
    for rid in outcome.control_diffs:
        _safe_rel(f"{CONTROLS_DIR}/{rid}.diff")

    written: list[str] = []
    for r in rabbits:
        _put_diff(out, f"{r.rabbit_id}.diff", outcome.rabbit_diffs[r.rabbit_id], written)

    for key in sorted(outcome.witnesses):
        _put_bytes(out, _witness_rel(key), outcome.witnesses[key], written)

    for rid in sorted(outcome.rejected_diffs):
        _put_diff(out, f"{REJECTED_DIR}/{rid}.diff", outcome.rejected_diffs[rid], written)
    for key in sorted(outcome.rejected_files):
        _put_bytes(out, f"{REJECTED_DIR}/{key}", outcome.rejected_files[key], written)

    control_entries = _control_entries(outcome)
    if control_entries:
        for e in control_entries:
            rid = e.diff[: -len(".diff")]
            _put_diff(out, f"{CONTROLS_DIR}/{e.diff}", outcome.control_diffs[rid], written)
        target = out / CONTROLS_DIR / MANIFEST_NAME
        outfiles.write_text_file(target, manifest_text(control_entries))
        written.append(str(target))

    if outcome.record is not None:
        out.mkdir(parents=True, exist_ok=True)
        target = out / plantrecord.RECORD_FILE
        outfiles.write_text_file(target, plantrecord.dumps(outcome.record))
        written.append(str(target))

    out.mkdir(parents=True, exist_ok=True)
    target = out / MANIFEST_NAME
    outfiles.write_text_file(target, manifest_text(_entries(rabbits)))
    written.append(str(target))
    return written
