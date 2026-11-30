"""The inputs of the privacy rule that come from a record: Login_Names, Known_Private_Values and
the Privacy_Sidecar (Requirement 15.12 to 15.14).

The sidecar ``<record file name>.<Run_Id>.privacy.json`` holds the Tracked_List and the
Identifier_Set of the repository that the drill drilled. It is keyed by the sha256 of the record,
because an edit of a record changes its Run_Id. This module reads a file and parses JSON; it runs
no git command and uses no regular expression.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from redrabbit.inputs import InputError
from redrabbit.report.allow import Privacy, fold, split_atoms

SIDECAR_FORMAT = "rr-privacy/1"
SIDECAR_KEYS = frozenset({"format", "record_sha256", "tracked_paths", "identifiers"})
_ROOT_SEGMENTS = ("users", "home")
_NOT_A_PERSON = frozenset({"public", "shared", "default", "all users"})
MAX_ENTRIES = 1_000_000


def sidecar_path(record_path: Path, run_id: str) -> Path:
    """Where the sidecar of the record at ``record_path`` with the Run_Id ``run_id`` lives."""
    record_path = Path(record_path)
    return record_path.with_name(f"{record_path.name}.{run_id}.privacy.json")


def _login_segments(strings: Iterable[str]) -> Iterable[tuple[list[str], int]]:
    for text in strings:
        if not isinstance(text, str):
            continue
        segments = text.replace("\\", "/").split("/")
        for index in range(len(segments) - 1):
            name = segments[index + 1]
            if segments[index].lower() in _ROOT_SEGMENTS and name and name.lower() not in _NOT_A_PERSON:
                yield segments, index + 1


def login_names(strings: Iterable[str]) -> frozenset[str]:
    """The segments that follow ``Users`` or ``home`` in ``strings`` (any letter case, either separator)."""
    return frozenset(segments[position] for segments, position in _login_segments(strings))


def login_atoms(strings: Iterable[str]) -> frozenset[str]:
    """The lower-case atoms of the Login_Names (a short run of digits is no name, as in ``~1``)."""
    atoms: set[str] = set()
    for name in login_names(strings):
        for atom in split_atoms(name):
            if atom.isdigit() and len(atom) < 3:
                continue
            atoms.add(atom.lower())
    return frozenset(atoms)


def _absolute(text: str) -> bool:
    return (
        text.startswith(("/", "\\\\"))
        or (len(text) > 2 and text[0].isalpha() and text[1] == ":" and text[2] in "/\\")
    )


def known_private_values(strings: Iterable[str]) -> tuple[str, ...]:
    """The absolute paths among ``strings``, and the path up to each Login_Name, folded."""
    strings = [s for s in strings if isinstance(s, str)]
    values: dict[str, None] = {}
    for text in strings:
        if _absolute(text):
            values[fold(text)] = None
    for segments, position in _login_segments(strings):
        head = segments[0].rsplit("=", 1)[-1]
        values[fold("/".join([head, *segments[1 : position + 1]]))] = None
    return tuple(values)


def record_strings(record) -> list[str]:
    """Every string of a Drill_Record that can name a local path: ``worktree_paths`` and each command."""
    strings: list[str] = list(record.worktree_paths)
    groups = [record.commands]
    groups.extend(answer.commands for answer in record.answers.values())
    groups.extend(answer.commands for answer in record.baseline_answers.values())
    for group in groups:
        for command in group:
            strings.extend(command if isinstance(command, (list, tuple)) else [command])
    return [s for s in strings if isinstance(s, str)]


def privacy_of_record(record, tracked: Iterable[str] = (), identifiers: Iterable[str] = ()) -> Privacy:
    """The Privacy_Record of one Drill_Record and its sidecar lists."""
    strings = record_strings(record)
    return Privacy(
        tracked=frozenset(tracked),
        identifiers=frozenset(identifiers),
        logins=login_atoms(strings),
        private_values=known_private_values(strings),
    )


def load_sidecar(record_path: Path, record_sha256: str, run_id: str, *, argument: str = "--drill") -> tuple[list[str], list[str]]:
    """(tracked paths, identifiers) from the sidecar of the record, or two empty lists when there is none.

    Raises InputError for a sidecar that cannot be read, is not of format ``rr-privacy/1``, holds
    other keys or values, or is keyed to another record.
    """
    path = sidecar_path(record_path, run_id)
    label = f"{argument} {Path(record_path).name}: privacy sidecar {path.name}"
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InputError(f"{label}: cannot be read as UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != SIDECAR_KEYS:
        raise InputError(f"{label}: must be an object with exactly the keys {sorted(SIDECAR_KEYS)}")
    if data["format"] != SIDECAR_FORMAT:
        raise InputError(f"{label}: format must be {SIDECAR_FORMAT!r}")
    if data["record_sha256"] != record_sha256:
        raise InputError(f"{label}: belongs to another record (its record_sha256 is not the sha256 of this file)")
    lists = []
    for key in ("tracked_paths", "identifiers"):
        value = data[key]
        if not isinstance(value, list) or len(value) > MAX_ENTRIES or not all(isinstance(x, str) for x in value):
            raise InputError(f"{label}: {key} must be a list of strings")
        lists.append(value)
    return lists[0], lists[1]
