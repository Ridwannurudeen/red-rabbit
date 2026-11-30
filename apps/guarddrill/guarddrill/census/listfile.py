"""Census_List: parse, validate and print (requirements 1.1 to 1.12).

``parse_list`` returns a ``CensusList`` or raises ``ListError`` whose ``path``
names the first faulty key (for example ``entries[2].sha``). ``print_list``
writes the canonical form shared with the Census_Record encoder
(``canonical_json``), so a printed list parses back to an equal list.
"""

from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass

from . import CENSUS_MAX_LIST_BYTES, CENSUS_MAX_LIST_ENTRIES, COPYING_LICENCES

__all__ = [
    "Entry",
    "CensusList",
    "ListError",
    "parse_list",
    "print_list",
    "label_for",
    "copying_allowed",
    "canonical_json",
]

_REQUIRED_KEYS = ("url", "sha", "licence", "chosen", "current_kiroween_2026")
_OPTIONAL_KEYS = ("git_hooks_dir",)
_FORBIDDEN_SCHEMES = ("file", "http", "ssh", "git", "ext")

_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
_URL_RE = re.compile(
    r"^https://"
    r"(?P<host>[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*)"
    r"/(?P<owner>[A-Za-z0-9._-]+)/(?P<repo>[A-Za-z0-9._-]+)$"
)
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_LICENCE_RE = re.compile(r"^(?:[A-Za-z0-9.+-]{1,64})$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_MAX_HOOKS_DIR_CHARS = 200


@dataclass(frozen=True)
class Entry:
    url: str
    sha: str
    licence: str
    chosen: str
    current_kiroween_2026: bool = False
    git_hooks_dir: str | None = None


@dataclass(frozen=True)
class CensusList:
    entries: tuple[Entry, ...]


class ListError(ValueError):
    """A faulty Census_List. ``path`` names the first faulty key."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}" if path else message)


def label_for(position: int) -> str:
    """Label of a 1-based list position: C01, C02, ... C100."""
    if isinstance(position, bool) or not isinstance(position, int) or position < 1:
        raise ValueError("position is 1-based")
    return f"C{position:02d}"


def copying_allowed(licence: str) -> bool:
    return licence in COPYING_LICENCES


def canonical_json(obj: object) -> str:
    """Sorted keys, two-space indent, LF, one final LF. Encode as UTF-8, no BOM."""
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _check_url(value: object, path: str, position: int) -> None:
    if not isinstance(value, str):
        raise ListError(path, "url must be a string")
    m = _SCHEME_RE.match(value)
    if m and m.group(1).lower() in _FORBIDDEN_SCHEMES:
        raise ListError(
            path, f"entry {position} uses the scheme {m.group(1).lower()}; only https is accepted"
        )
    if not _URL_RE.match(value):
        raise ListError(path, "url must be https://<host>/<owner>/<repository>")


def _check_hooks_dir(value: object, path: str) -> None:
    if not isinstance(value, str):
        raise ListError(path, "git_hooks_dir must be a string")
    if len(value) > _MAX_HOOKS_DIR_CHARS:
        raise ListError(path, f"git_hooks_dir is longer than {_MAX_HOOKS_DIR_CHARS} characters")
    if "\\" in value or any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ListError(path, "git_hooks_dir must use / separators and no control character")
    if _DRIVE_RE.match(value):
        raise ListError(path, "git_hooks_dir must not hold a drive letter")
    for segment in value.split("/"):
        if segment in ("", ".", ".."):
            raise ListError(path, "git_hooks_dir must be a safe relative path")


def _parse_entry(raw: object, index: int) -> Entry:
    base = f"entries[{index}]"
    if not isinstance(raw, dict):
        raise ListError(base, "entry must be an object")
    for key in raw:
        if key not in _REQUIRED_KEYS and key not in _OPTIONAL_KEYS:
            raise ListError(f"{base}.{key}", "unknown key")
    for key in _REQUIRED_KEYS:
        if key not in raw:
            raise ListError(f"{base}.{key}", "missing key")

    _check_url(raw["url"], f"{base}.url", index + 1)

    sha = raw["sha"]
    if not isinstance(sha, str) or not _SHA_RE.match(sha):
        raise ListError(f"{base}.sha", "sha must be 40 lowercase hexadecimal characters")

    licence = raw["licence"]
    if not isinstance(licence, str) or not _LICENCE_RE.match(licence):
        raise ListError(f"{base}.licence", "licence must be an SPDX identifier or none")

    chosen = raw["chosen"]
    if not isinstance(chosen, str) or not _DATE_RE.match(chosen):
        raise ListError(f"{base}.chosen", "chosen must be YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(chosen)
    except ValueError:
        raise ListError(f"{base}.chosen", "chosen is not a calendar date") from None

    flag = raw["current_kiroween_2026"]
    if not isinstance(flag, bool):
        raise ListError(f"{base}.current_kiroween_2026", "must be the boolean false")
    if flag:
        raise ListError(
            f"{base}.current_kiroween_2026", "must be false; an excluded candidate is not listed"
        )

    hooks_dir: str | None = None
    if "git_hooks_dir" in raw:
        _check_hooks_dir(raw["git_hooks_dir"], f"{base}.git_hooks_dir")
        hooks_dir = raw["git_hooks_dir"]

    return Entry(
        url=raw["url"],
        sha=sha,
        licence=licence,
        chosen=chosen,
        current_kiroween_2026=False,
        git_hooks_dir=hooks_dir,
    )


def parse_list(data: bytes) -> CensusList:
    if not isinstance(data, (bytes, bytearray)):
        raise ListError("", "list must be bytes")
    if len(data) > CENSUS_MAX_LIST_BYTES:
        raise ListError("", f"list is larger than {CENSUS_MAX_LIST_BYTES} bytes")
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        raise ListError("", "list is not valid UTF-8") from None
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ListError("", "list is nested too deeply") from None
    except ValueError:
        raise ListError("", "list is not valid JSON") from None
    if not isinstance(doc, dict):
        raise ListError("", "list must be a JSON object")
    for key in doc:
        if key not in ("version", "entries"):
            raise ListError(key, "unknown key")
    version = doc.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise ListError("version", "version must be the integer 1")
    entries = doc.get("entries")
    if not isinstance(entries, list):
        raise ListError("entries", "entries must be a list")
    if not 1 <= len(entries) <= CENSUS_MAX_LIST_ENTRIES:
        raise ListError("entries", f"entries must hold 1 to {CENSUS_MAX_LIST_ENTRIES} items")

    # Paths use the 0-based JSON index; messages use the 1-based position (the Label number).
    parsed = tuple(_parse_entry(raw, i) for i, raw in enumerate(entries))

    seen: dict[tuple[str, str], int] = {}
    for i, entry in enumerate(parsed):
        key = (entry.url, entry.sha)
        if key in seen:
            raise ListError(
                f"entries[{i}]",
                f"duplicate url and sha at positions {seen[key] + 1} and {i + 1}",
            )
        seen[key] = i
    return CensusList(entries=parsed)


def print_list(lst: CensusList) -> str:
    items = []
    for e in lst.entries:
        item: dict[str, object] = {
            "url": e.url,
            "sha": e.sha,
            "licence": e.licence,
            "chosen": e.chosen,
            "current_kiroween_2026": False,
        }
        if e.git_hooks_dir is not None:
            item["git_hooks_dir"] = e.git_hooks_dir
        items.append(item)
    return canonical_json({"version": 1, "entries": items})
