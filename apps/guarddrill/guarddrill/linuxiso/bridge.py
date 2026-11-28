"""The Bridge: length-prefixed JSON records from the sandbox to the supervisor.

Standard library only, imports nothing from ``guarddrill`` or ``redrabbit`` (it runs inside the
sandbox, bound with ``--ro-bind-data``), and works on any host. The parser reads data and
never builds code or objects from it: it uses ``json.loads`` with a hook that refuses a
duplicate key and a parse-constant hook that refuses the three non-finite numbers, then a
fixed schema check. The caps below equal the constants of ``guarddrill.linuxiso``; the test
``test_census_bridge.py`` pins the two copies together.

Frame: 4-byte big-endian length ``n`` (1 <= n <= MAX_RECORD_BYTES), then ``n`` bytes of UTF-8
JSON. Record: ``{"v":1, "seq":int, "kind":str, ...the fields of the kind}``.
Before started, exactly one landlock, seccomp and fds record is required. A refusal may
precede those records. Output and exit follow started, then end closes the stream.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import struct
from collections.abc import Callable, Mapping, Sequence

MAX_RECORD_BYTES = 65536
MAX_CHUNK = 32768
GUARD_OUTPUT_CAP = 1_048_576
MAX_OUTPUT_RECORDS = 8192
# Base64 output, bounded frame/padding overhead, and eight maximum-sized control records.
MAX_BRIDGE_BYTES = (2 * 4 * ((GUARD_OUTPUT_CAP + 2) // 3)
                    + MAX_OUTPUT_RECORDS * 256 + 8 * (MAX_RECORD_BYTES + 4))
REASON_LIMIT = 300
MAX_DEPTH = 4
VERSION = 1

# The closed list of reasons a record or stream is refused. A reason never carries content.
CODES = ("frame", "size", "json", "schema", "order", "seq", "total", "eof")

_NONE = type(None)
_RUN = re.compile(r"[0-9a-f]{32}")


class BridgeError(Exception):
    """A frame or record was refused. ``code`` is one of ``CODES``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# kind -> ((field, type or tuple of types), ...). Types are matched with ``type(v) is t``, so a
# boolean is never an integer.
KINDS: Mapping[str, tuple[tuple[str, type | tuple], ...]] = {
    "hello": (("run", str), ("pid", int)),
    "landlock": (("mode", str), ("abi", int), ("handled", list), ("applied", list),
                 ("not_supported", list), ("covered_by", dict)),
    "seccomp": (("arch", str), ("denied", list), ("clone3", str)),
    "fds": (("open", list), ("closed", list)),
    "started": (("argv0", str),),
    "output": (("stream", str), ("b64", str), ("truncated", bool)),
    "exit": (("code", (int, _NONE)), ("signal", (int, _NONE))),
    "refused": (("step", str), ("reason", str)),
    "end": (("records", int),),
}


def _type_ok(value, wanted) -> bool:
    if isinstance(wanted, tuple):
        return type(value) in wanted
    return type(value) is wanted


def _all_str(items) -> bool:
    return all(type(item) is str and len(item) <= 200 for item in items) and len(items) <= 256


def _check_fields(kind: str, rec: Mapping) -> None:
    """Value rules of each kind beyond the type. Raises ``BridgeError("schema")``."""
    bad = BridgeError("schema")
    if kind == "hello":
        if not _RUN.fullmatch(rec["run"]) or rec["pid"] <= 0:
            raise bad
    elif kind == "landlock":
        if rec["mode"] not in ("required", "opt-out") or not 0 <= rec["abi"] <= 16:
            raise bad
        if not (_all_str(rec["handled"])
                and len(rec["applied"]) <= 256
                and all(type(path) is str and len(path) <= 4096 for path in rec["applied"])
                and _all_str(rec["not_supported"])):
            raise bad
        covered = rec["covered_by"]
        if len(covered) > 64 or any(type(k) is not str or type(v) is not str
                                    for k, v in covered.items()):
            raise bad
    elif kind == "seccomp":
        if rec["clone3"] != "ENOSYS" or len(rec["arch"]) > 32 or not _all_str(rec["denied"]):
            raise bad
    elif kind == "fds":
        for key in ("open", "closed"):
            items = rec[key]
            if len(items) > 65536 or any(type(i) is not int or not 0 <= i <= 1_048_576
                                         for i in items):
                raise bad
    elif kind == "started":
        if len(rec["argv0"]) > REASON_LIMIT:
            raise bad
    elif kind == "output":
        if rec["stream"] not in ("stdout", "stderr"):
            raise bad
        try:
            decoded = base64.b64decode(rec["b64"].encode("ascii"), validate=True)
        except (binascii.Error, UnicodeEncodeError, ValueError):
            raise bad from None
        if len(decoded) > MAX_CHUNK:
            raise bad
    elif kind == "exit":
        code, sig = rec["code"], rec["signal"]
        if code is not None and not 0 <= code <= 255:
            raise bad
        if sig is not None and not 1 <= sig <= 64:
            raise bad
        if code is not None and sig is not None:
            raise bad
    elif kind == "refused":
        if len(rec["step"]) > 64 or len(rec["reason"]) > REASON_LIMIT:
            raise bad
    elif kind == "end":
        if rec["records"] < 0:
            raise bad


def validate(rec: object) -> dict:
    """Check one parsed record against the fixed schema. Returns it, or raises ``BridgeError``."""
    if type(rec) is not dict:
        raise BridgeError("schema")
    if rec.get("v") is None or type(rec.get("v")) is not int or rec["v"] != VERSION:
        raise BridgeError("schema")
    if type(rec.get("seq")) is not int or rec["seq"] < 0:
        raise BridgeError("schema")
    kind = rec.get("kind")
    if type(kind) is not str or kind not in KINDS:
        raise BridgeError("schema")
    fields = KINDS[kind]
    if set(rec) != {"v", "seq", "kind", *(name for name, _ in fields)}:
        raise BridgeError("schema")
    for name, wanted in fields:
        if not _type_ok(rec[name], wanted):
            raise BridgeError("schema")
    _check_fields(kind, rec)
    return rec


def encode(seq: int, kind: str, **fields) -> bytes:
    """One framed record. The same schema check as the parser runs first."""
    rec = {"v": VERSION, "seq": seq, "kind": kind, **fields}
    validate(rec)
    payload = json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if not 1 <= len(payload) <= MAX_RECORD_BYTES:
        raise BridgeError("size")
    return struct.pack(">I", len(payload)) + payload


def _depth(value, level: int = 1) -> int:
    if level > MAX_DEPTH:
        return level
    deepest = level
    if type(value) is dict:
        children = list(value.values())
    elif type(value) is list:
        children = value
    else:
        return level
    for child in children:
        deepest = max(deepest, _depth(child, level + 1) if type(child) in (dict, list) else level)
        if deepest > MAX_DEPTH:
            return deepest
    return deepest


def _pairs(pairs: list) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise BridgeError("json")
        out[key] = value
    return out


def _constant(_name: str):
    raise BridgeError("json")


def parse_payload(raw: bytes) -> dict:
    """Parse one record body. Raises ``BridgeError`` and nothing else."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise BridgeError("json") from None
    try:
        value = json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except BridgeError:
        raise
    except (ValueError, RecursionError):
        raise BridgeError("json") from None
    if _depth(value) > MAX_DEPTH:
        raise BridgeError("json")
    return validate(value)


class Reader:
    """Incremental parser and state machine for one Bridge stream."""

    def __init__(self, max_total: int = MAX_BRIDGE_BYTES) -> None:
        self._buffer = bytearray()
        self._max_total = max_total
        self._total = 0
        self._state = "start"
        self._seen: set[str] = set()
        self.records: list[dict] = []

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, data: bytes) -> list[dict]:
        """Add bytes and return the records completed by them. Raises ``BridgeError``."""
        if not isinstance(data, (bytes, bytearray)):
            raise BridgeError("frame")
        self._total += len(data)
        if self._total > self._max_total:
            raise BridgeError("total")
        if data and self._state == "done":
            raise BridgeError("order")
        self._buffer += data
        out: list[dict] = []
        while True:
            if len(self._buffer) < 4:
                break
            (length,) = struct.unpack(">I", bytes(self._buffer[:4]))
            if length == 0:
                raise BridgeError("frame")
            if length > MAX_RECORD_BYTES:
                raise BridgeError("size")
            if len(self._buffer) < 4 + length:
                break
            body = bytes(self._buffer[4:4 + length])
            del self._buffer[:4 + length]
            if self._state == "done":
                raise BridgeError("order")
            rec = parse_payload(body)
            self._advance(rec)
            self.records.append(rec)
            out.append(rec)
            if self._state == "done" and self._buffer:
                raise BridgeError("order")
        return out

    def _advance(self, rec: dict) -> None:
        kind = rec["kind"]
        if rec["seq"] != len(self.records):
            raise BridgeError("seq")
        state = self._state
        if state == "start":
            ok = kind == "hello"
            nxt = "pre"
        elif state == "pre":
            if kind in ("landlock", "seccomp", "fds"):
                ok = kind not in self._seen
                self._seen.add(kind)
                nxt = "pre"
            elif kind == "started":
                ok, nxt = self._seen == {"landlock", "seccomp", "fds"}, "running"
            elif kind == "refused":
                ok, nxt = True, "closing"
            else:
                ok, nxt = False, state
        elif state == "running":
            if kind == "output":
                ok, nxt = True, "running"
            elif kind == "exit":
                ok, nxt = True, "closing"
            elif kind == "end":
                ok, nxt = True, "done"
            else:
                ok, nxt = False, state
        elif state == "closing":
            ok, nxt = kind == "end", "done"
        else:
            ok, nxt = False, state
        if not ok:
            raise BridgeError("order")
        if kind == "end" and rec["records"] != len(self.records):
            raise BridgeError("seq")
        self._state = nxt

    def finish(self) -> list[dict]:
        """All records of the stream. Raises ``BridgeError("eof")`` unless ``end`` was seen."""
        if self._buffer or self._state != "done":
            raise BridgeError("eof")
        return list(self.records)


def canonical(rec: Mapping) -> str:
    return json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def stream_digest(records: Sequence[Mapping]) -> str:
    """SHA-256 over the canonical JSON of the records, one per line."""
    digest = hashlib.sha256()
    for rec in records:
        digest.update(canonical(rec).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def write_all(fd: int, data: bytes, write: Callable[[int, bytes], int]) -> None:
    """Write every byte of ``data`` with ``write`` (``os.write``), looping over partial writes."""
    view = memoryview(data)
    while view:
        count = write(fd, bytes(view[:65536]))
        view = view[count:]
