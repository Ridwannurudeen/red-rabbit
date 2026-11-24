"""Census_Record, Terminal_Record and Commitment (requirements 7.1, 7.2, 10.1 to 10.6, 11.7).

``TerminalRecord`` is created before the clone and finalised exactly once.
``encode_record`` writes the canonical form of ``listfile.canonical_json``.
``decode_record`` raises ``RecordError`` whose ``path`` names the first faulty
key. ``write_record`` replaces the file atomically, reads it back and leaves an
earlier file unchanged on any failure.

The record holds no file content, command text, matcher or message of a Clone.
It may hold the Private_Identifiers (guard file path, Rule_Id, Case_Id,
Case_Family, exit code) in ``not_drilled`` and in the note facts.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from guarddrill import textutil

from . import (
    FAILURE_CLASSES,
    NAMED_FAILURE_CLASSES,
    REASON_CODES,
    REPOSITORY_STATE_DID_NOT_RUN,
    REPOSITORY_STATE_DRILLED,
    REPOSITORY_STATES,
)
from .counts import CONTROL_KEYS, OUTCOME_KEYS, LabelCounts
from .listfile import canonical_json, copying_allowed

__all__ = [
    "RECORD_VERSION",
    "RecordError",
    "RecordWriteError",
    "LabelCounts",
    "TerminalRecord",
    "CensusRecord",
    "new_salt",
    "commitment",
    "encode_record",
    "decode_record",
    "write_record",
    "write_salt",
]

RECORD_VERSION = 1

_LABEL_RE = re.compile(r"^C[0-9]{2,3}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_MAX_JSON_DEPTH = 8


class RecordError(ValueError):
    """A faulty Census_Record. ``path`` names the first faulty key."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}" if path else message)


class RecordWriteError(OSError):
    """The Census_Record could not be written. ``path`` names the target."""

    def __init__(self, path: Path | str, message: str) -> None:
        self.path = str(path)
        super().__init__(f"{self.path}: {message}")


# --- Salt and Commitment -------------------------------------------------------


def new_salt() -> str:
    """32 random bytes as 64 lowercase hexadecimal characters."""
    return secrets.token_bytes(32).hex()


def commitment(salt_hex: str, label: str, url: str, sha: str) -> str:
    """SHA-256 of ``<salt>\\n<label>\\n<url>\\n<sha>`` as 64 lowercase hex characters."""
    text = f"{salt_hex}\n{label}\n{url}\n{sha}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_salt(private: Path | str, salt_hex: str) -> Path:
    """Write ``private/salt.txt`` (the Salt and one LF) atomically."""
    if not _HEX64_RE.match(salt_hex):
        raise ValueError("salt must be 64 lowercase hexadecimal characters")
    target = Path(private) / "salt.txt"
    textutil.atomic_write(target, salt_hex + "\n")
    return target


# --- Terminal_Record -----------------------------------------------------------


@dataclass
class TerminalRecord:
    label: str
    url: str
    sha: str
    licence: str
    chosen: str
    current_kiroween_2026: bool = False
    copying_allowed: bool = False
    state: str = REPOSITORY_STATE_DID_NOT_RUN
    reasons: list[str] = field(default_factory=list)
    layers: list[str] = field(default_factory=list)
    counts: LabelCounts | None = None
    commitment: str | None = None
    has_git_hooks_dir: bool = False
    not_drilled: list[dict] = field(default_factory=list)
    guard_file_facts: dict | None = None
    finalised: bool = field(default=False, compare=False)

    @classmethod
    def begin(cls, label: str, entry, salt_hex: str | None = None) -> "TerminalRecord":
        """Create the record of a selected Label before its clone starts."""
        return cls(
            label=label,
            url=entry.url,
            sha=entry.sha,
            licence=entry.licence,
            chosen=entry.chosen,
            current_kiroween_2026=bool(entry.current_kiroween_2026),
            copying_allowed=copying_allowed(entry.licence),
            has_git_hooks_dir=entry.git_hooks_dir is not None,
            commitment=(
                commitment(salt_hex, label, entry.url, entry.sha) if salt_hex is not None else None
            ),
        )

    def add_reason(self, code: str) -> None:
        """Append ``code`` when absent. Never replaces, masks or removes a reason."""
        if code not in REASON_CODES:
            raise ValueError(f"unknown Reason_Code: {code!r}")
        if code not in self.reasons:
            self.reasons.append(code)

    def add_not_drilled(self, entry: dict) -> None:
        self.not_drilled.append(dict(entry))

    def record_guard_file_facts(self, facts: dict) -> None:
        self.guard_file_facts = dict(facts)

    def set_counts(self, counts: LabelCounts) -> None:
        self.counts = counts
        self.layers = list(counts.layers)

    def finalise(self) -> None:
        """Fix the state. Exactly once: a second call raises."""
        if self.finalised:
            raise RuntimeError(f"Terminal_Record {self.label} is already finalised")
        self.finalised = True
        if self.counts is not None:
            self.state = REPOSITORY_STATE_DRILLED
        else:
            self.state = REPOSITORY_STATE_DID_NOT_RUN
            if not self.reasons:
                self.add_reason("other")

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "url": self.url,
            "sha": self.sha,
            "licence": self.licence,
            "chosen": self.chosen,
            "current_kiroween_2026": self.current_kiroween_2026,
            "copying_allowed": self.copying_allowed,
            "state": self.state,
            "reasons": list(self.reasons),
            "layers": list(self.layers),
            "counts": self.counts.to_dict() if self.counts is not None else None,
            "commitment": self.commitment,
            "has_git_hooks_dir": self.has_git_hooks_dir,
            "not_drilled": [dict(e) for e in self.not_drilled],
            "guard_file_facts": (
                json.loads(json.dumps(self.guard_file_facts))
                if self.guard_file_facts is not None
                else None
            ),
        }


# --- Census_Record -------------------------------------------------------------


@dataclass
class CensusRecord:
    version: int
    started: str
    ended: str
    platform: str
    python_version: str
    git_version: str
    isolation: dict
    list_sha256: str
    salt: str
    constants: dict
    listed: int
    partial: bool
    unselected: list[str]
    labels: list[TerminalRecord]

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "started": self.started,
            "ended": self.ended,
            "platform": self.platform,
            "python_version": self.python_version,
            "git_version": self.git_version,
            "isolation": json.loads(json.dumps(self.isolation)),
            "list_sha256": self.list_sha256,
            "salt": self.salt,
            "constants": json.loads(json.dumps(self.constants)),
            "listed": self.listed,
            "partial": self.partial,
            "unselected": list(self.unselected),
            "labels": [t.to_dict() for t in self.labels],
        }


def encode_record(rec: CensusRecord) -> str:
    """Canonical text: sorted keys, two-space indent, LF, one final LF (UTF-8, no BOM)."""
    return canonical_json(rec.to_dict())


# --- Decoding ------------------------------------------------------------------


def _join(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


def _obj(value: object, path: str, keys: tuple[str, ...]) -> dict:
    """``value`` is an object holding exactly ``keys``; report the first fault in key order."""
    if not isinstance(value, dict):
        raise RecordError(path, "must be an object")
    for key in keys:
        if key not in value:
            raise RecordError(_join(path, key), "missing key")
    for key in value:
        if key not in keys:
            raise RecordError(_join(path, key), "unknown key")
    return value


def _str(value: object, path: str, pattern: re.Pattern | None = None) -> str:
    if not isinstance(value, str):
        raise RecordError(path, "must be a string")
    if pattern is not None and not pattern.match(value):
        raise RecordError(path, "has a bad form")
    return value


def _int(value: object, path: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordError(path, "must be an integer")
    if value < minimum:
        raise RecordError(path, f"must be at least {minimum}")
    return value


def _bool(value: object, path: str) -> bool:
    if not isinstance(value, bool):
        raise RecordError(path, "must be a boolean")
    return value


def _list(value: object, path: str) -> list:
    if not isinstance(value, list):
        raise RecordError(path, "must be a list")
    return value


def _json_value(value: object, path: str, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise RecordError(path, "is nested too deeply")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _json_value(item, _join(path, i), depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise RecordError(path, "has a non-string key")
            _json_value(item, _join(path, key), depth + 1)
        return
    raise RecordError(path, "holds an unsupported value")


def _str_list(value: object, path: str) -> list[str]:
    return [_str(v, _join(path, i)) for i, v in enumerate(_list(value, path))]


def _decode_counts(value: object, path: str) -> LabelCounts:
    keys = (
        "classes",
        "controls",
        "layers",
        "rules_per_layer",
        "findings",
        "named_failure_classes",
        "destructive_let_through",
        "facts",
    )
    d = _obj(value, path, keys)

    classes_raw = d["classes"]
    cpath = _join(path, "classes")
    if not isinstance(classes_raw, dict):
        raise RecordError(cpath, "must be an object")
    classes: dict[str, dict[str, int]] = {}
    for cls_name, cells in classes_raw.items():
        p = _join(cpath, cls_name)
        if cls_name not in FAILURE_CLASSES:
            raise RecordError(p, "is not a Failure_Class")
        if not isinstance(cells, dict):
            raise RecordError(p, "must be an object")
        row: dict[str, int] = {}
        for outcome, n in cells.items():
            op = _join(p, outcome)
            if outcome not in OUTCOME_KEYS:
                raise RecordError(op, "is not an outcome")
            row[outcome] = _int(n, op)
        classes[cls_name] = row

    ctl_path = _join(path, "controls")
    ctl_raw = d["controls"]
    if not isinstance(ctl_raw, dict):
        raise RecordError(ctl_path, "must be an object")
    controls: dict[str, int] = {}
    for key, n in ctl_raw.items():
        if key not in CONTROL_KEYS:
            raise RecordError(_join(ctl_path, key), "is not a control outcome")
        controls[key] = _int(n, _join(ctl_path, key))

    layers = tuple(_str_list(d["layers"], _join(path, "layers")))

    def _count_map(key: str, allowed: tuple[str, ...] | None) -> dict[str, int]:
        p = _join(path, key)
        raw = d[key]
        if not isinstance(raw, dict):
            raise RecordError(p, "must be an object")
        out: dict[str, int] = {}
        for k, n in raw.items():
            if allowed is not None and k not in allowed:
                raise RecordError(_join(p, k), "is not allowed here")
            out[k] = _int(n, _join(p, k))
        return out

    rules_per_layer = _count_map("rules_per_layer", None)
    findings = _count_map("findings", None)

    nfc_path = _join(path, "named_failure_classes")
    nfc_raw = d["named_failure_classes"]
    if not isinstance(nfc_raw, dict):
        raise RecordError(nfc_path, "must be an object")
    named: dict[str, bool] = {}
    for k, flag in nfc_raw.items():
        if k not in NAMED_FAILURE_CLASSES:
            raise RecordError(_join(nfc_path, k), "is not a Named_Failure_Class")
        named[k] = _bool(flag, _join(nfc_path, k))

    destructive = _bool(d["destructive_let_through"], _join(path, "destructive_let_through"))

    fpath = _join(path, "facts")
    facts: list[dict] = []
    for i, fact in enumerate(_list(d["facts"], fpath)):
        fp = _join(fpath, i)
        if not isinstance(fact, dict):
            raise RecordError(fp, "must be an object")
        _json_value(fact, fp)
        facts.append(fact)

    return LabelCounts(
        classes=classes,
        controls=controls,
        layers=layers,
        rules_per_layer=rules_per_layer,
        findings=findings,
        named_failure_classes=named,
        destructive_let_through=destructive,
        facts=tuple(facts),
    )


_TERMINAL_KEYS = (
    "label",
    "url",
    "sha",
    "licence",
    "chosen",
    "current_kiroween_2026",
    "copying_allowed",
    "state",
    "reasons",
    "layers",
    "counts",
    "commitment",
    "has_git_hooks_dir",
    "not_drilled",
    "guard_file_facts",
)


def _decode_terminal(value: object, path: str) -> TerminalRecord:
    d = _obj(value, path, _TERMINAL_KEYS)
    label = _str(d["label"], _join(path, "label"), _LABEL_RE)
    url = _str(d["url"], _join(path, "url"))
    sha = _str(d["sha"], _join(path, "sha"), _SHA_RE)
    licence = _str(d["licence"], _join(path, "licence"))
    chosen = _str(d["chosen"], _join(path, "chosen"))
    kiroween = _bool(d["current_kiroween_2026"], _join(path, "current_kiroween_2026"))
    copying = _bool(d["copying_allowed"], _join(path, "copying_allowed"))

    state = _str(d["state"], _join(path, "state"))
    if state not in REPOSITORY_STATES:
        raise RecordError(_join(path, "state"), "is not a Repository_State")

    reasons = _str_list(d["reasons"], _join(path, "reasons"))
    for i, code in enumerate(reasons):
        if code not in REASON_CODES:
            raise RecordError(_join(_join(path, "reasons"), i), "is not a Reason_Code")
        if code in reasons[:i]:
            raise RecordError(_join(_join(path, "reasons"), i), "is a duplicate")

    layers = _str_list(d["layers"], _join(path, "layers"))

    counts: LabelCounts | None = None
    if d["counts"] is not None:
        counts = _decode_counts(d["counts"], _join(path, "counts"))
    if state == REPOSITORY_STATE_DRILLED and counts is None:
        raise RecordError(_join(path, "counts"), "a drilled record must hold counts")
    if state == REPOSITORY_STATE_DID_NOT_RUN:
        if counts is not None:
            raise RecordError(_join(path, "counts"), "a DID NOT RUN record holds no counts")
        if not reasons:
            raise RecordError(_join(path, "reasons"), "a DID NOT RUN record needs a reason")

    comm = d["commitment"]
    if comm is not None:
        _str(comm, _join(path, "commitment"), _HEX64_RE)

    hooks = _bool(d["has_git_hooks_dir"], _join(path, "has_git_hooks_dir"))

    nd_path = _join(path, "not_drilled")
    not_drilled: list[dict] = []
    for i, item in enumerate(_list(d["not_drilled"], nd_path)):
        ip = _join(nd_path, i)
        if not isinstance(item, dict):
            raise RecordError(ip, "must be an object")
        _json_value(item, ip)
        if "reason" in item and item["reason"] not in REASON_CODES:
            raise RecordError(_join(ip, "reason"), "is not a Reason_Code")
        not_drilled.append(item)

    facts = d["guard_file_facts"]
    if facts is not None:
        if not isinstance(facts, dict):
            raise RecordError(_join(path, "guard_file_facts"), "must be an object")
        _json_value(facts, _join(path, "guard_file_facts"))

    return TerminalRecord(
        label=label,
        url=url,
        sha=sha,
        licence=licence,
        chosen=chosen,
        current_kiroween_2026=kiroween,
        copying_allowed=copying,
        state=state,
        reasons=reasons,
        layers=layers,
        counts=counts,
        commitment=comm,
        has_git_hooks_dir=hooks,
        not_drilled=not_drilled,
        guard_file_facts=facts,
        finalised=True,
    )


_RECORD_KEYS = (
    "version",
    "started",
    "ended",
    "platform",
    "python_version",
    "git_version",
    "isolation",
    "list_sha256",
    "salt",
    "constants",
    "listed",
    "partial",
    "unselected",
    "labels",
)


def decode_record(data: bytes | str) -> CensusRecord:
    """Parse a Census_Record or raise ``RecordError`` naming the first faulty key."""
    if isinstance(data, (bytes, bytearray)):
        try:
            text = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            raise RecordError("", "record is not valid UTF-8") from None
    else:
        text = data
    if text.startswith("\ufeff"):
        raise RecordError("", "record starts with a byte order mark")
    try:
        doc = json.loads(text)
    except RecursionError:
        raise RecordError("", "record is nested too deeply") from None
    except ValueError:
        raise RecordError("", "record is not valid JSON") from None

    d = _obj(doc, "", _RECORD_KEYS)
    if _int(d["version"], "version") != RECORD_VERSION:
        raise RecordError("version", f"version must be {RECORD_VERSION}")
    started = _str(d["started"], "started")
    ended = _str(d["ended"], "ended")
    platform = _str(d["platform"], "platform")
    py = _str(d["python_version"], "python_version")
    git = _str(d["git_version"], "git_version")
    if not isinstance(d["isolation"], dict):
        raise RecordError("isolation", "must be an object")
    _json_value(d["isolation"], "isolation")
    list_sha = _str(d["list_sha256"], "list_sha256", _HEX64_RE)
    salt = _str(d["salt"], "salt", _HEX64_RE)
    if not isinstance(d["constants"], dict):
        raise RecordError("constants", "must be an object")
    _json_value(d["constants"], "constants")
    listed = _int(d["listed"], "listed")
    partial = _bool(d["partial"], "partial")
    unselected = _str_list(d["unselected"], "unselected")
    for i, lab in enumerate(unselected):
        _str(lab, f"unselected[{i}]", _LABEL_RE)

    labels: list[TerminalRecord] = []
    seen: set[str] = set()
    for i, raw in enumerate(_list(d["labels"], "labels")):
        t = _decode_terminal(raw, f"labels[{i}]")
        if t.label in seen:
            raise RecordError(f"labels[{i}].label", "duplicate Label")
        seen.add(t.label)
        labels.append(t)

    return CensusRecord(
        version=RECORD_VERSION,
        started=started,
        ended=ended,
        platform=platform,
        python_version=py,
        git_version=git,
        isolation=d["isolation"],
        list_sha256=list_sha,
        salt=salt,
        constants=d["constants"],
        listed=listed,
        partial=partial,
        unselected=unselected,
        labels=labels,
    )


# --- Writing -------------------------------------------------------------------


def write_record(path: Path | str, rec: CensusRecord) -> None:
    """Write the record atomically and read it back.

    The new text goes to a sibling file first. The target is replaced only after
    the read-back equals the text and decodes to an equal record. On any
    failure the earlier file is unchanged and ``RecordWriteError`` names the path.
    """
    target = Path(path)
    tmp = target.with_name(target.name + ".new")
    try:
        text = encode_record(rec)
        expected = text.encode("utf-8")
        textutil.atomic_write(tmp, text)
        with open(tmp, "rb") as fh:
            back = fh.read()
        if back != expected:
            raise RecordWriteError(target, "read-back differs from what was written")
        if decode_record(back) != rec:
            raise RecordWriteError(target, "read-back decodes to a different record")
        os.replace(tmp, target)
    except RecordWriteError:
        _discard(tmp)
        raise
    except (OSError, RecordError, ValueError, TypeError) as exc:
        _discard(tmp)
        raise RecordWriteError(target, str(exc)) from exc


def _discard(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
