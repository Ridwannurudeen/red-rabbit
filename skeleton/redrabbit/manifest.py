"""The rabbit manifest: maps each stored ``*.diff`` to the criterion it breaks.

``parse_manifest`` is pure. ``load_rabbits`` reads the folder and builds one
``CodeRabbit`` per manifest entry. Every fault raises ``InputError`` (exit 2).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Collection, Sequence

from redrabbit.inputs import InputError
from redrabbit.records import RABBIT_ID_RE, CodeRabbit, Promise
from redrabbit.replay import _patch_id

MANIFEST_NAME = "rabbits.json"
_KEYS = ("criterion", "description", "diff")


@dataclass(frozen=True)
class ManifestEntry:
    diff: str
    criterion: str
    description: str


def _rabbit_id(diff_name: str) -> str:
    return diff_name[: -len(".diff")]


def parse_manifest(
    text: str,
    diff_names: Collection[str],
    criterion_ids: Sequence[str],
) -> tuple[ManifestEntry, ...]:
    """Validate manifest text against the folder listing and the criterion ids."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"{MANIFEST_NAME}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("rabbits"), list):
        raise InputError(f"{MANIFEST_NAME}: must be an object with a 'rabbits' list")
    raw_entries = data["rabbits"]

    names = set(diff_names)
    ids = list(criterion_ids)
    entries: list[ManifestEntry] = []
    seen_diffs: set[str] = set()

    for pos, raw in enumerate(raw_entries, start=1):
        where = f"{MANIFEST_NAME}: entry {pos}"
        if not isinstance(raw, dict):
            raise InputError(f"{where} is not an object")
        keys = set(raw.keys())
        missing = [k for k in _KEYS if k not in keys]
        extra = sorted(keys - set(_KEYS))
        if missing:
            raise InputError(f"{where} is missing key(s): {', '.join(missing)}")
        if extra:
            raise InputError(f"{where} has extra key(s): {', '.join(extra)}")
        for key in _KEYS:
            if not isinstance(raw[key], str):
                raise InputError(f"{where}: key {key!r} must be a string")
        diff, criterion, description = raw["diff"], raw["criterion"], raw["description"]

        if (
            not diff.endswith(".diff")
            or diff not in names
            or "/" in diff
            or "\\" in diff
        ):
            raise InputError(
                f"{where}: diff {diff!r} is not a plain file name of an existing *.diff "
                f"file in the rabbit folder"
            )
        if diff in seen_diffs:
            raise InputError(f"{where}: diff {diff!r} is named by another entry")
        seen_diffs.add(diff)

        if criterion not in ids:
            raise InputError(
                f"{where}: diff {diff!r} names unknown criterion {criterion!r}; "
                f"criteria that exist: {', '.join(ids)}"
            )
        if description == "" or "\r" in description or "\n" in description:
            raise InputError(
                f"{where}: description for {diff!r} must be non-empty and on a single line"
            )
        if RABBIT_ID_RE.fullmatch(_rabbit_id(diff)) is None:
            raise InputError(
                f"{where}: file name {diff!r} gives a rabbit id that does not match "
                f"[A-Za-z0-9][A-Za-z0-9._-]{{0,127}}"
            )
        entries.append(ManifestEntry(diff=diff, criterion=criterion, description=description))

    for name in sorted(names):
        if name not in seen_diffs:
            raise InputError(f"{MANIFEST_NAME}: no entry for diff file {name!r}")
    return tuple(entries)


def load_rabbits(
    folder: Path, repo: Path, criteria: Sequence[Promise]
) -> list[tuple[CodeRabbit, str]]:
    """Read the rabbit folder and return ``(CodeRabbit, diff_text)`` pairs in manifest order."""
    folder = Path(folder)
    if not folder.is_dir():
        raise InputError(f"rabbit folder {str(folder)!r} does not exist")
    diff_names = sorted(p.name for p in folder.glob("*.diff") if p.is_file())
    if not diff_names:
        raise InputError(f"rabbit folder {str(folder)!r} holds no *.diff file")
    manifest_path = folder / MANIFEST_NAME
    if not manifest_path.is_file():
        raise InputError(f"rabbit folder {str(folder)!r} has no {MANIFEST_NAME}")
    try:
        with open(manifest_path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"{manifest_path}: cannot read as UTF-8: {exc}") from exc

    entries = parse_manifest(text, diff_names, [c.id for c in criteria])

    out: list[tuple[CodeRabbit, str]] = []
    for entry in entries:
        diff_path = folder / entry.diff
        try:
            with open(diff_path, encoding="utf-8", newline="") as fh:
                diff_text = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise InputError(f"{diff_path}: cannot read as UTF-8: {exc}") from exc
        try:
            pid = _patch_id(Path(repo), diff_text, entry.diff)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        out.append(
            (
                CodeRabbit(
                    rabbit_id=_rabbit_id(entry.diff),
                    promise_id=entry.criterion,
                    patch=diff_text,
                    patch_id=pid,
                    claim=entry.description,
                    situation="",
                    status="planted",
                ),
                diff_text,
            )
        )
    return out
