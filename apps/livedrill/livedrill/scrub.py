"""Scrubbing and shaping the container's answer (requirement 8, 7.6).

The container's output is data from a process that ran a stranger's code. ``shape_result`` takes
it as bytes and builds the answer from scratch: only known keys, only known types, every text
cleaned and capped. Whatever else the output holds is dropped. A reason is one of the fixed reasons and
the only diagnostic is the fixed text ``config.FAILED_TEST_TEXT``; no assertion text, exception message
or worker string reaches an answer.
"""

from __future__ import annotations

import json

from livedrill import config


_FIXED_REASONS = ("", *config.REASONS.values())


class BadResult(Exception):
    """The output is not one valid result line."""


def scrub_text(text: object, limit: int = config.MAX_TEXT_CHARS) -> str:
    """``text`` with control characters (other than newline) turned to spaces, the container's tree
    prefixes and host path prefixes replaced by fixed tokens, and at most ``limit`` characters."""
    if not isinstance(text, str):
        return ""
    out = text
    for prefix in config.TREE_PREFIXES:
        out = out.replace(prefix, "<tree>")
    for prefix in config.HOST_PREFIXES:
        out = out.replace(prefix, "<path>/")
    out = "".join(ch if ch == "\n" or (ord(ch) >= 32 and ord(ch) != 127 and not 0x80 <= ord(ch) <= 0x9F) else " "
                  for ch in out)
    return out[:limit]


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100000:
        raise BadResult("count")
    return value


def _seconds(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 3600:
        raise BadResult("seconds")
    return round(float(value), 2)


def _gate(raw: object, expected_id: str, expected_name: str) -> dict:
    if not isinstance(raw, dict) or raw.get("id") != expected_id or raw.get("name") != expected_name:
        raise BadResult("gate")
    verdict = raw.get("verdict")
    if verdict not in config.VERDICTS:
        raise BadResult("verdict")
    failing = raw.get("failing")
    if not isinstance(failing, list) or not all(isinstance(i, str) for i in failing):
        raise BadResult("failing")
    exit_code = raw.get("exit_code")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)
                                  or not -300 <= exit_code <= 300):
        raise BadResult("exit")
    return {
        "id": expected_id,
        "name": expected_name,
        "verdict": verdict,
        "reason": raw.get("reason") if raw.get("reason") in _FIXED_REASONS else config.REASONS["noreport"],
        "failing": [scrub_text(i, config.MAX_TEST_ID_CHARS).replace("\n", " ")
                    for i in failing[:config.MAX_FAILING_TESTS]],
        "first_error": config.FAILED_TEST_TEXT if failing and verdict == "CAUGHT" else "",
        "selected": _count(raw.get("selected")),
        "executed": _count(raw.get("executed")),
        "exit_code": exit_code,
        "seconds": _seconds(raw.get("seconds")),
    }


def shape_result(data: bytes) -> dict:
    """The gates and layers of one run from the container's output, or ``BadResult``."""
    if not data.endswith(b"\n") or data.count(b"\n") != 1:
        raise BadResult("not one line")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BadResult("json") from None
    if not isinstance(raw, dict) or raw.get("ok") is not True:
        raise BadResult("not ok")
    gates = raw.get("gates")
    layers = raw.get("layers")
    if not isinstance(gates, list) or len(gates) != len(config.GATES) or not isinstance(layers, dict):
        raise BadResult("shape")
    return {
        "layers": {key: scrub_text(layers.get(key), 160) for key in ("landlock", "seccomp")},
        "gates": [_gate(g, gid, name) for g, (gid, name) in zip(gates, config.GATES)],
    }


def timeout_result(reason: str) -> dict:
    """Both gates DID NOT RUN, with the Runner's fixed reason (requirements 4.5 and 4.6)."""
    return {
        "layers": {"landlock": "", "seccomp": ""},
        "gates": [{"id": gid, "name": name, "verdict": "DID_NOT_RUN", "reason": scrub_text(reason, 200),
                   "failing": [], "first_error": "", "selected": 0, "executed": 0, "exit_code": None,
                   "seconds": 0.0} for gid, name in config.GATES],
    }
