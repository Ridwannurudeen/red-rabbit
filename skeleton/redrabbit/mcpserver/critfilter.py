"""Criteria filter: build a Rabbit_Folder that holds only the chosen criteria."""

from __future__ import annotations

import json
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Sequence

from redrabbit.inputs import InputError
from redrabbit.manifest import MANIFEST_NAME
from redrabbit.mcpserver.consts import RABBITS_PARENT_PREFIX

PLANTER_RECORD_NAME = "planter-record.json"


def new_filter_dest() -> Path:
    """Return ``<system temp>/red-rabbit-mcp-<32 hex>/rabbits`` without creating it."""
    root = Path(tempfile.gettempdir()) / (RABBITS_PARENT_PREFIX + secrets.token_hex(16))
    return root / "rabbits"


def remove_filter_dest(dest: Path) -> None:
    """Remove the folder that ``filter_rabbits`` made, together with its parent."""
    dest = Path(dest)
    root = dest.parent
    if root.name.startswith(RABBITS_PARENT_PREFIX):
        shutil.rmtree(root, ignore_errors=True)
    else:
        shutil.rmtree(dest, ignore_errors=True)


def filter_rabbits(folder: Path, ids: Sequence[str], dest: Path) -> list[str]:
    """Keep the entries of ``rabbits.json`` whose criterion is in ``ids``.

    Writes ``dest`` only when at least one entry matches. Entries keep their
    keys unchanged, ``*.diff`` files are copied byte for byte, and
    ``planter-record.json`` is copied unchanged when present. Returns the
    criterion ids that matched, in the order of ``ids``.
    """
    folder, dest = Path(folder), Path(dest)
    try:
        with open(folder / MANIFEST_NAME, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise InputError(f"{folder / MANIFEST_NAME}: cannot read: {exc}") from exc
    raw = data.get("rabbits") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise InputError(f"{MANIFEST_NAME}: must be an object with a 'rabbits' list")

    wanted = set(ids)
    kept = [e for e in raw if isinstance(e, dict) and e.get("criterion") in wanted]
    matched_set = {e["criterion"] for e in kept}
    matched = [i for i in dict.fromkeys(ids) if i in matched_set]
    if not kept:
        return matched

    for e in kept:
        name = e.get("diff")
        if (
            not isinstance(name, str)
            or not name.endswith(".diff")
            or "/" in name
            or "\\" in name
            or not (folder / name).is_file()
        ):
            raise InputError(f"{MANIFEST_NAME}: diff {name!r} is not a *.diff file of the folder")

    dest.mkdir(parents=True, exist_ok=True)
    for e in kept:
        shutil.copyfile(folder / e["diff"], dest / e["diff"])
    with open(dest / MANIFEST_NAME, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"rabbits": kept}, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    if (folder / PLANTER_RECORD_NAME).is_file():
        shutil.copyfile(folder / PLANTER_RECORD_NAME, dest / PLANTER_RECORD_NAME)
    return matched
