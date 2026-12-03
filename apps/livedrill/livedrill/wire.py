"""The wire format between the candidate worker and the trusted grader.

A frame is a 4-byte big-endian length and that many bytes of UTF-8 JSON. One request is outstanding
at a time, and the reply echoes the request number. Every frame is checked strictly: no duplicate
keys, only the listed keys, only the listed types, bounded collections. A frame length over
``MAX_FRAME`` is refused before anything is allocated, and one gate may move ``MAX_TOTAL`` bytes in
both directions together.

    worker -> grader   {"status": {"landlock": str, "seccomp": str}}        once, before any source
    supervisor -> worker {"source": str}                                     once
    grader -> worker   {"n": int, "text": str}
    worker -> grader   {"n": int, "ok": true, "promises": [...], "warnings": [...]}
                       {"n": int, "ok": false, "error": "parser_exception"}

Standard library only. The file is copied next to ``entry.py`` in the image.
"""

from __future__ import annotations

import json
import struct

MAX_FRAME = 1 << 20
MAX_TOTAL = 16 << 20
MAX_ITEMS = 20000
MAX_LINES = 10000
MAX_STATUS = 200
ERROR_TAG = "parser_exception"
_INT_LIMIT = 10**9


class WireError(Exception):
    """A frame is malformed, too large, out of order or missing."""


class Budget:
    """The bytes that one gate may move in both directions together."""

    def __init__(self, limit: int = MAX_TOTAL) -> None:
        self.limit, self.used = limit, 0

    def charge(self, count: int) -> None:
        self.used += count
        if self.used > self.limit:
            raise WireError("traffic cap")


def encode(obj: object) -> bytes:
    try:
        data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, ValueError, TypeError, RecursionError) as exc:
        raise WireError("not encodable") from exc
    if len(data) > MAX_FRAME:
        raise WireError("frame too large")
    return struct.pack(">I", len(data)) + data


def write_frame(stream, obj: object, budget: Budget | None = None) -> None:
    data = encode(obj)
    if budget is not None:
        budget.charge(len(data))
    try:
        stream.write(data)
        stream.flush()
    except (OSError, ValueError) as exc:
        raise WireError("write failed") from exc


def _read_exact(stream, count: int) -> bytes:
    parts: list[bytes] = []
    left = count
    while left:
        try:
            block = stream.read(left)
        except (OSError, ValueError) as exc:
            raise WireError("read failed") from exc
        if not block:
            raise WireError("eof")
        parts.append(block)
        left -= len(block)
    return b"".join(parts)


def read_frame(stream, budget: Budget | None = None) -> object:
    """One strictly parsed JSON value. ``WireError`` for anything else, including EOF."""
    (length,) = struct.unpack(">I", _read_exact(stream, 4))
    if length > MAX_FRAME:
        raise WireError("frame too large")
    if budget is not None:
        budget.charge(4 + length)
    return loads_strict(_read_exact(stream, length))


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _refuse_constant(_name: str) -> object:
    raise ValueError("not a JSON number")


def loads_strict(data: bytes) -> object:
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_refuse_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise WireError("not strict JSON") from exc


def _int(value: object, low: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= _INT_LIMIT:
        raise WireError("bad integer")
    return value


def _keys(obj: object, keys: set[str]) -> dict:
    if not isinstance(obj, dict) or set(obj) != keys:
        raise WireError("bad keys")
    return obj


def check_status(obj: object) -> dict[str, str]:
    status = _keys(_keys(obj, {"status"})["status"], {"landlock", "seccomp"})
    for value in status.values():
        if not isinstance(value, str) or len(value) > MAX_STATUS:
            raise WireError("bad status")
    return dict(status)


def check_source(obj: object) -> str:
    source = _keys(obj, {"source"})["source"]
    if not isinstance(source, str):
        raise WireError("bad source")
    return source


def check_request(obj: object) -> tuple[int, str]:
    body = _keys(obj, {"n", "text"})
    if not isinstance(body["text"], str):
        raise WireError("bad text")
    return _int(body["n"]), body["text"]


def check_reply(obj: object, number: int) -> dict | None:
    """The checked ``{"promises", "warnings"}`` of a reply, or None for the declared parser exception."""
    if not isinstance(obj, dict) or obj.get("n") != number or isinstance(obj.get("n"), bool):
        raise WireError("wrong request number")
    if obj.get("ok") is False:
        body = _keys(obj, {"n", "ok", "error"})
        if body["error"] != ERROR_TAG:
            raise WireError("unknown error tag")
        return None
    body = _keys(obj, {"n", "ok", "promises", "warnings"})
    if body["ok"] is not True:
        raise WireError("bad ok")
    promises, warnings = body["promises"], body["warnings"]
    if not isinstance(promises, list) or not isinstance(warnings, list) or max(len(promises), len(warnings)) > MAX_ITEMS:
        raise WireError("bad collections")
    for item in promises:
        entry = _keys(item, {"id", "text", "source_line"})
        if not isinstance(entry["id"], str) or not isinstance(entry["text"], str):
            raise WireError("bad promise")
        _int(entry["source_line"], -_INT_LIMIT)
    for item in warnings:
        entry = _keys(item, {"message", "lines"})
        if not isinstance(entry["message"], str) or not isinstance(entry["lines"], list) or len(entry["lines"]) > MAX_LINES:
            raise WireError("bad warning")
        for line in entry["lines"]:
            _int(line, -_INT_LIMIT)
    return {"promises": promises, "warnings": warnings}
