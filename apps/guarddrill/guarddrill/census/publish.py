"""Published_View, its codec, the Census_Table and the string allowlist (requirement 11).

``build_view`` accepts the Census_Record only (never a Guard_Record, a Rule or a
Finding message). ``render_table`` accepts the view only. The view is a plain
dict of counts, flags and vocabulary words. Every string in it is checked
against a closed allowlist before a file is written (``allowed_strings``).
"""

from __future__ import annotations

import re
from pathlib import Path

from guarddrill import textutil
from guarddrill.model import FINDING_KINDS
from guarddrill.record import SELF_TESTS

from . import (
    CENSUS_TRUSTED_PATH,
    FAILURE_CLASSES,
    NAMED_FAILURE_CLASSES,
    REASON_CODES,
    REPOSITORY_STATES,
)
from . import __name__ as _package_name
from .aggregate import LAUNCHER_TRANSLATION_NOTE, LAYER_NAMES, aggregate
from .counts import OUTCOME_KEYS
from .listfile import canonical_json
from .records import CensusRecord

__all__ = [
    "VIEW_VERSION",
    "PUBLISHED_JSON",
    "TABLE_TXT",
    "PublishError",
    "ViewError",
    "build_view",
    "render_table",
    "encode_view",
    "decode_view",
    "allowed_strings",
    "write_published",
]

VIEW_VERSION = 1
PUBLISHED_JSON = "census-published.json"
TABLE_TXT = "census-table.txt"

PLATFORMS = ("linux", "win32", "windows", "darwin", "other")
BACKENDS = ("bwrap", "none")

_LABEL_RE = re.compile(r"^C[0-9]{2,3}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_DATETIME_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$"
)
_VERSION_RE = re.compile(r"^[0-9]+(\.[0-9A-Za-z]+){0,5}$")

import sys

_package_namespace = vars(sys.modules[_package_name])

_CONSTANT_NAMES = frozenset(
    k for k, v in _package_namespace.items()
    if k.startswith("CENSUS_") and isinstance(v, (int, str)) and not isinstance(v, bool)
)

_VOCABULARY = frozenset(
    set(LAYER_NAMES)
    | set(OUTCOME_KEYS)
    | set(FAILURE_CLASSES)
    | set(NAMED_FAILURE_CLASSES)
    | set(FINDING_KINDS)
    | set(REPOSITORY_STATES)
    | set(REASON_CODES)
    | set(PLATFORMS)
    | set(BACKENDS)
    | set(SELF_TESTS)
    | {"required", "opt-out"}
    | {CENSUS_TRUSTED_PATH, LAUNCHER_TRANSLATION_NOTE}
)

_AGG_INTS = (
    "listed", "selected", "unselected_count", "drilled", "did_not_run",
    "labels_with_git_hooks_dir", "copying_allowed_true", "copying_allowed_false",
    "labels_with_note",
)

_FIXED_KEYS = frozenset(
    {
        "version", "started", "ended", "platform", "python_version", "git_version",
        "isolation", "backend", "self_test", "landlock", "mode", "abi", "list_sha256", "constants", "partial",
        "listed", "unselected", "aggregate", "labels", "label", "state", "reasons",
        "layers", "classes", "named_failure_classes", "findings", "commitment",
        "did_not_run_by_reason", "drilled_with_reason", "by_class", "named",
        "launcher_translation_note", "labels_per_layer", "labels_with_let_through",
    }
    | set(_AGG_INTS)
)


class PublishError(ValueError):
    """The view could not be built or written without breaking the allowlist."""


class ViewError(ValueError):
    """A faulty Published_View. ``path`` names the first faulty key."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}" if path else message)


# --- Schema --------------------------------------------------------------------

_INT, _BOOL, _STR, _SCALAR = "int", "bool", "str", "scalar"


class _Optional:
    """A key of an object schema that may be absent (an old record has no Landlock field)."""

    def __init__(self, sub) -> None:
        self.sub = sub


def _map(sub):
    return ("map", sub)


def _list(sub):
    return ("list", sub)


_AGG_SCHEMA = {
    **{k: _INT for k in _AGG_INTS},
    "did_not_run_by_reason": _map(_INT),
    "drilled_with_reason": _map(_INT),
    "by_class": _map(_map(_INT)),
    "named": _map(_INT),
    "launcher_translation_note": _STR,
    "labels_per_layer": _map(_INT),
}

_LABEL_SCHEMA = {
    "label": _STR,
    "state": _STR,
    "reasons": _list(_STR),
    "layers": _list(_STR),
    "classes": _map(_map(_INT)),
    "named_failure_classes": _map(_BOOL),
    "findings": _map(_INT),
    "commitment": _STR,
}

_VIEW_SCHEMA = {
    "version": _INT,
    "started": _STR,
    "ended": _STR,
    "platform": _STR,
    "python_version": _STR,
    "git_version": _STR,
    "isolation": {"backend": _STR, "self_test": _STR,
                  "landlock": _Optional({"mode": _STR, "abi": _INT})},
    "list_sha256": _STR,
    "constants": _map(_SCALAR),
    "partial": _BOOL,
    "listed": _INT,
    "unselected": _list(_STR),
    "aggregate": _AGG_SCHEMA,
    "labels": _list(_LABEL_SCHEMA),
}


def _join(path: str, key) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def _check(value, schema, path: str) -> None:
    if isinstance(schema, dict):
        if not isinstance(value, dict):
            raise ViewError(path, "must be an object")
        for key in schema:
            if key not in value and not isinstance(schema[key], _Optional):
                raise ViewError(_join(path, key), "missing key")
        for key in value:
            if key not in schema:
                raise ViewError(_join(path, key), "unknown key")
        for key, sub in schema.items():
            if key not in value:
                continue
            _check(value[key], sub.sub if isinstance(sub, _Optional) else sub, _join(path, key))
    elif schema == _INT:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ViewError(path, "must be a non-negative integer")
    elif schema == _BOOL:
        if not isinstance(value, bool):
            raise ViewError(path, "must be a boolean")
    elif schema == _STR:
        if not isinstance(value, str):
            raise ViewError(path, "must be a string")
    elif schema == _SCALAR:
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ViewError(path, "must be an integer or a string")
    elif schema[0] == "map":
        if not isinstance(value, dict):
            raise ViewError(path, "must be an object")
        for key, item in value.items():
            _check(item, schema[1], _join(path, key))
    else:
        if not isinstance(value, list):
            raise ViewError(path, "must be a list")
        for i, item in enumerate(value):
            _check(item, schema[1], _join(path, i))


# --- Allowlist -----------------------------------------------------------------


def _string_ok(text: str) -> bool:
    return (
        text in _VOCABULARY
        or bool(_LABEL_RE.match(text))
        or bool(_HEX64_RE.match(text))
        or bool(_DATETIME_RE.match(text))
        or bool(_VERSION_RE.match(text))
    )


def _stray(node, path: str = ""):
    """Yield ``(path, text)`` for every string value or key outside the allowlist."""
    if isinstance(node, str):
        if not _string_ok(node):
            yield path, node
    elif isinstance(node, dict):
        for key, item in node.items():
            sub = _join(path, key)
            if isinstance(key, str) and not (
                key in _FIXED_KEYS
                or key in _VOCABULARY
                or key in _CONSTANT_NAMES
                or _LABEL_RE.match(key)
            ):
                yield sub, key
            yield from _stray(item, sub)
    elif isinstance(node, (list, tuple)):
        for i, item in enumerate(node):
            yield from _stray(item, _join(path, i))


def allowed_strings(view) -> list[str]:
    """The strings of ``view`` (values and keys) that are outside the allowlist.

    An empty list means every string is a Label, a fixed key, a vocabulary
    member, a date-time, a version string or a 64-character lowercase hex value.
    """
    seen: list[str] = []
    for _, text in _stray(view):
        if text not in seen:
            seen.append(text)
    return seen


# --- Build ---------------------------------------------------------------------


def _constants(raw: dict) -> dict:
    out: dict = {}
    for key, value in raw.items():
        if key not in _CONSTANT_NAMES:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            continue
        if isinstance(value, str) and value != CENSUS_TRUSTED_PATH:
            continue
        out[key] = value
    return out


OPT_OUT_LINE = "landlock: not applied (opt-out, kernel without landlock)"


def _isolation_view(isolation: dict, backend, self_test) -> dict:
    out = {
        "backend": backend if backend in BACKENDS else "none",
        "self_test": self_test if self_test in SELF_TESTS else "unavailable",
    }
    held = isolation.get("landlock")
    if isinstance(held, dict):
        mode, abi = held.get("mode"), held.get("abi")
        if mode in ("required", "opt-out") and type(abi) is int and abi >= 0:
            out["landlock"] = {"mode": mode, "abi": abi}
    return out


def build_view(rec: CensusRecord) -> dict:
    """Compute the Published_View from the Census_Record alone."""
    if not isinstance(rec, CensusRecord):
        raise TypeError("build_view accepts a CensusRecord only")

    labels = []
    for t in rec.labels:
        if t.commitment is None:
            raise PublishError(f"{t.label}: no Commitment")
        counts = t.counts
        labels.append(
            {
                "label": t.label,
                "state": t.state,
                "reasons": list(t.reasons),
                "layers": list(t.layers),
                "classes": {c: dict(v) for c, v in counts.classes.items()} if counts else {},
                "named_failure_classes": dict(counts.named_failure_classes) if counts else {},
                "findings": dict(counts.findings) if counts else {},
                "commitment": t.commitment,
            }
        )

    backend = rec.isolation.get("backend")
    self_test = rec.isolation.get("self_test")
    view = {
        "version": VIEW_VERSION,
        "started": rec.started,
        "ended": rec.ended,
        "platform": rec.platform if rec.platform in PLATFORMS else "other",
        "python_version": rec.python_version,
        "git_version": rec.git_version,
        "isolation": _isolation_view(rec.isolation, backend, self_test),
        "list_sha256": rec.list_sha256,
        "constants": _constants(rec.constants),
        "partial": rec.partial,
        "listed": rec.listed,
        "unselected": list(rec.unselected),
        "aggregate": aggregate(rec.labels, listed=rec.listed),
        "labels": labels,
    }
    stray = allowed_strings(view)
    if stray:
        raise PublishError("string outside the allowlist: " + repr(stray[0]))
    return view


# --- Codec ---------------------------------------------------------------------


def encode_view(view: dict) -> str:
    """Canonical text of the view (sorted keys, LF, one final LF, UTF-8 without BOM)."""
    return canonical_json(view)


def decode_view(data: bytes | str) -> dict:
    """Parse a Published_View or raise ``ViewError`` naming the first faulty key."""
    import json

    if isinstance(data, (bytes, bytearray)):
        try:
            text = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            raise ViewError("", "view is not valid UTF-8") from None
    else:
        text = data
    if text.startswith("\ufeff"):
        raise ViewError("", "view starts with a byte order mark")
    try:
        doc = json.loads(text)
    except RecursionError:
        raise ViewError("", "view is nested too deeply") from None
    except ValueError:
        raise ViewError("", "view is not valid JSON") from None

    _check(doc, _VIEW_SCHEMA, "")
    if doc["version"] != VIEW_VERSION:
        raise ViewError("version", f"version must be {VIEW_VERSION}")
    for path, _text in _stray(doc):
        raise ViewError(path, "string outside the allowlist")
    return doc


# --- Table ---------------------------------------------------------------------

HELD_TEXT = (
    "HELD means a guard answered with exit code 2 on record under the CLI_Reading. "
    "LET THROUGH means it answered with another exit code."
)
REPLAY_TEXT = (
    "Every result is an offline replay of catalogue cases. It does not say that an "
    "agent would have acted on a case in real use."
)
REASON_NOTE = "A Label with several Reasons counts once under each."


def _row(cells, widths) -> str:
    first, *rest = cells
    return first.ljust(widths[0]) + "".join(str(c).rjust(w) for c, w in zip(rest, widths[1:]))


def _ordered(mapping: dict, vocabulary: tuple) -> list:
    """Items in vocabulary order, then the rest sorted, so key order never matters."""
    rank = {k: i for i, k in enumerate(vocabulary)}
    return sorted(mapping.items(), key=lambda kv: (rank.get(kv[0], len(rank)), kv[0]))


def render_table(view: dict) -> str:
    """Render the Census_Table from the Published_View alone (deterministic)."""
    agg = view["aggregate"]
    out: list[str] = ["Census table", ""]

    out.append(
        f"Selected Labels: {agg['selected']}. Drilled: {agg['drilled']}. "
        f"DID NOT RUN: {agg['did_not_run']}."
    )
    if view["isolation"].get("landlock", {}).get("mode") == "opt-out":
        out.append(OPT_OUT_LINE)
    if view["partial"]:
        out.append(
            f"Listed: {agg['listed']}. Selected: {agg['selected']}. "
            f"Unselected: {agg['unselected_count']}."
        )
    out.append("")

    out.append(HELD_TEXT)
    out.append(REPLAY_TEXT)
    out.append("")

    widths = [16, 8, 13, 13, 13, 24]
    out.append("Outcome per Failure_Class (Scored_Cases)")
    out.append(
        _row(["Failure_Class", *OUTCOME_KEYS, "Labels with LET THROUGH"], widths)
    )
    for name, cell in _ordered(agg["by_class"], FAILURE_CLASSES):
        out.append(
            _row(
                [name, *(cell.get(o, 0) for o in OUTCOME_KEYS), cell.get("labels_with_let_through", 0)],
                widths,
            )
        )
    out.append("")

    out.append("Named_Failure_Class")
    out.append(_row(["Named_Failure_Class", "Labels"], [26, 8]))
    for name, n in _ordered(agg["named"], NAMED_FAILURE_CLASSES):
        out.append(_row([name, n], [26, 8]))
    out.append(agg["launcher_translation_note"])
    out.append("")

    out.append("DID NOT RUN per Reason_Code")
    out.append(_row(["Reason_Code", "DID NOT RUN", "Drilled with"], [32, 13, 14]))
    drilled_with = agg["drilled_with_reason"]
    for code, n in _ordered(agg["did_not_run_by_reason"], REASON_CODES):
        out.append(_row([code, n, drilled_with.get(code, 0)], [32, 13, 14]))
    out.append(REASON_NOTE)
    out.append("")

    out.append("Labels")
    for lab in view["labels"]:
        layers = ", ".join(lab["layers"]) or "none"
        reasons = ", ".join(lab["reasons"]) or "none"
        out.append(f"{lab['label']}  {lab['state']}  Layers: {layers}  Reasons: {reasons}")

    text = textutil.wrap(textutil.sanitize("\n".join(out), keep_newlines=True)).replace("\t", " ")
    return text.rstrip("\n") + "\n"


# --- Writing -------------------------------------------------------------------


def write_published(folder: Path | str, view: dict) -> tuple[Path, Path]:
    """Write exactly ``census-published.json`` and ``census-table.txt`` into ``folder``."""
    stray = allowed_strings(view)
    if stray:
        raise PublishError("string outside the allowlist: " + repr(stray[0]))
    target = Path(folder)
    if target.exists():
        extra = sorted(p.name for p in target.iterdir() if p.name not in (PUBLISHED_JSON, TABLE_TXT))
        if extra:
            raise PublishError(f"{target}: the Published_Folder must hold only its two files")
    json_path = target / PUBLISHED_JSON
    table_path = target / TABLE_TXT
    textutil.atomic_write(json_path, encode_view(view))
    textutil.atomic_write(table_path, render_table(view))
    return json_path, table_path
