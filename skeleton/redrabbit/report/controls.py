"""The clean control rounds of the site: read from the committed controls folder, checked twice.

``load_controls`` reads ``rabbits.json`` with ``manifest.parse_manifest``, the ``*.diff`` files and
``evidence.json`` of one controls folder, and checks each control against the controls drill record
(Requirement 23.9). A control is admitted only when

* its diff is byte-identical to the patch of the same id in the record,
* ``evidence.json`` holds an entry for the id whose ``criterion`` is the promise id of the record,
* the entry's ``semantic_status`` is ``verified``, and
* the entry's ``checks.documents_different`` is the number 0.

Nothing else of ``evidence.json`` is read. Any failure is an ``InputError`` that names the id.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from redrabbit.inputs import InputError
from redrabbit.manifest import MANIFEST_NAME, parse_manifest
from redrabbit.records import CodeRabbit, DrillRecord

EVIDENCE_NAME = "evidence.json"
MAX_FILE_BYTES = 2_000_000
VERIFIED = "verified"


@dataclass(frozen=True)
class ControlRound:
    """One clean change: its id, the promise it sits under, and its diff as the record holds it."""

    rabbit_id: str
    promise_id: str
    patch: str


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise InputError(f"--controls {path.name}: larger than {MAX_FILE_BYTES} bytes")
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"--controls {path.name}: cannot read as UTF-8: {exc}") from exc


def _evidence(folder: Path) -> dict:
    try:
        document = json.loads(_read(folder / EVIDENCE_NAME))
    except (ValueError, RecursionError) as exc:
        raise InputError(f"--controls {EVIDENCE_NAME}: not valid JSON: {exc}") from exc
    controls = document.get("controls") if isinstance(document, dict) else None
    if not isinstance(controls, dict):
        raise InputError(f"--controls {EVIDENCE_NAME}: no `controls` object")
    return controls


def load_controls(folder: Path, record: DrillRecord) -> tuple[ControlRound, ...]:
    """The controls of ``folder`` in manifest order, each checked against ``record`` and the evidence."""
    if not folder.is_dir():
        raise InputError(f"--controls {folder.name}: not a folder")
    by_id = {r.rabbit_id: r for r in record.rabbits if isinstance(r, CodeRabbit)}
    diff_names = sorted(p.name for p in folder.glob("*.diff") if p.is_file())
    if not diff_names:
        raise InputError(f"--controls {folder.name}: holds no *.diff file")
    criteria = sorted({r.promise_id for r in by_id.values()})
    try:
        entries = parse_manifest(_read(folder / MANIFEST_NAME), diff_names, criteria)
    except RecursionError as exc:
        raise InputError(f"--controls {folder.name}: {MANIFEST_NAME}: invalid JSON: {exc}") from exc
    except InputError as exc:
        raise InputError(f"--controls {folder.name}: {exc}") from exc
    evidence = _evidence(folder)
    listed = [entry.diff[: -len(".diff")] for entry in entries]
    if set(listed) != set(by_id):
        missing = sorted(set(by_id) ^ set(listed))
        raise InputError(f"--controls: the folder and the controls record disagree about {missing[0]!r}")
    out: list[ControlRound] = []
    for entry, rabbit_id in zip(entries, listed):
        rabbit = by_id[rabbit_id]
        if _read(folder / entry.diff) != rabbit.patch:
            raise InputError(f"--controls: the diff of control {rabbit_id!r} differs from the controls record")
        item = evidence.get(rabbit_id)
        if not isinstance(item, dict):
            raise InputError(f"--controls: {EVIDENCE_NAME} has no entry for control {rabbit_id!r}")
        if item.get("criterion") != rabbit.promise_id or entry.criterion != rabbit.promise_id:
            raise InputError(f"--controls: the criterion of control {rabbit_id!r} differs between the record and the evidence")
        if item.get("semantic_status") != VERIFIED:
            raise InputError(f"--controls: control {rabbit_id!r} is not `{VERIFIED}` in {EVIDENCE_NAME}")
        checks = item.get("checks")
        different = checks.get("documents_different") if isinstance(checks, dict) else None
        if isinstance(different, bool) or different != 0:
            raise InputError(f"--controls: control {rabbit_id!r} does not show 0 documents that differ in {EVIDENCE_NAME}")
        out.append(ControlRound(rabbit_id, rabbit.promise_id, rabbit.patch))
    return tuple(out)
