"""Break the guard: ``POST /api/guard/decide``.

The handler validates a JSON body ``{"tool_name": "...", "tool_input": {...}}`` and asks the production hook's
own decision function, ``redrabbit._guard.decide_kiro``, what it would do with that call. The path facts come
from the immutable Linux fixture of ``redrabbit.guardfixture``, never from this machine: while a call is
decided there is no file, socket or process access. The answer holds the verdict, the id of the deciding
rule, the hook's own wording and the facts the rule consulted. A call that the hook refuses is a successful
answer (HTTP 200, verdict ``REFUSE``); only a body that is not a valid request gets an error status.

It returns no command text, file content, host path or exception message, and it logs and stores nothing
that was submitted. No Kiro or LLM call is made.

``handle(raw_body)`` is the function the integration pass registers; it never raises.

Limits (the design brief): body 8 KiB, tool name 64 bytes, nesting depth four, 32 argument values, 512 bytes
in a path, 2 KiB in any other text value. The depth is checked on the raw bytes before anything is decoded.
The work of one decision is bounded by the fixture's step budget and deadline, whatever the input.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from redrabbit import _guard, guardfixture

MAX_BODY_BYTES = 8 * 1024
MAX_TOOL_BYTES = 64
MAX_DEPTH = 4
MAX_VALUES = 32
MAX_PATH_BYTES = 512
MAX_TEXT_BYTES = 2 * 1024
MAX_EVIDENCE = 64

KEYS = frozenset({"tool_name", "tool_input"})

# Fixed error codes. A body never holds more than one of these.
ERRORS = {
    400: ("bad_request", "The request body is not a JSON object with a tool name and an optional tool input."),
    413: ("too_large", "The request body is too large."),
    422: ("over_limit", "The call is over a limit of this page, or outside what the fixture can show."),
    502: ("internal", "The guard page could not answer."),
}

# The fixed names of the facts a decision may show. Anything else a provider records is dropped.
FACTS = frozenset({
    "tool_name", "live_state", "tool_allowed", "network_shaped_string", "read_root", "cwd", "target",
    "inside_read_root", "target_exists", "write_root", "inside_write_root", "control_directory", "control_file",
    "same_file_as_guard", "hard_link_count", "same_path_as_guard", "error", "lstat", "stat", "readlink",
    "realpath", "samefile",
})
# What an allow means, in words, per deciding rule. A refusal keeps the hook's own wording.
ALLOW_TEXT = {
    "read.allowed": "The path is plain, needs no expansion, exists and resolves inside the read root.",
    "write.allowed": "The path resolves inside the write root and is not a protected path.",
    "tool.allowed": "The tool is on the allowlist and has no path policy.",
    "live.empty": "No rabbit is live, so the hook allows everything.",
}
GUARD_ERROR_TEXT = "The hook failed while looking at the call, so it refuses."
# Exception names the fixture can raise; the message of an exception is never returned.
ERROR_CLASSES = frozenset({"PermissionError", "OSError", "FileNotFoundError", "NotADirectoryError", "ValueError"})


class GuardLiveError(Exception):
    """A refusal of the request with a fixed HTTP status. It carries no submitted text."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes
    headers: tuple[tuple[str, str], ...] = (
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    )


# ------------------------------------------------------------------ validation


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("duplicate key")
        seen[key] = value
    return seen


def _no_constant(_name):
    raise ValueError("non-finite number")


def nesting_depth(raw: bytes, limit: int = MAX_DEPTH) -> int:
    """The deepest nesting of ``[`` and ``{`` outside strings, counted on the raw bytes and stopping at
    ``limit + 1``. UTF-8 never holds an ASCII byte inside a multi-byte character, so no decoding is needed."""
    depth = deepest = 0
    in_string = escaped = False
    for byte in raw:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:
                escaped = True
            elif byte == 0x22:
                in_string = False
        elif byte == 0x22:
            in_string = True
        elif byte in (0x5B, 0x7B):
            depth += 1
            if depth > deepest:
                deepest = depth
                if deepest > limit:
                    return deepest
        elif byte in (0x5D, 0x7D):
            depth -= 1
    return deepest


def _size(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise GuardLiveError(400) from None


def _check_strings(value, is_path: bool, counter: list[int]) -> None:
    """Count the values and size every string of ``tool_input`` (400 for a NUL or a lone surrogate)."""
    counter[0] += 1
    if counter[0] > MAX_VALUES:
        raise GuardLiveError(422)
    if isinstance(value, str):
        size = _size(value)
        if "\x00" in value:
            raise GuardLiveError(400)
        if size > (MAX_PATH_BYTES if is_path else MAX_TEXT_BYTES):
            raise GuardLiveError(422)
    elif isinstance(value, list):
        for item in value:
            _check_strings(item, False, counter)
    elif isinstance(value, dict):
        for key, item in value.items():
            if _size(key) > MAX_TOOL_BYTES or "\x00" in key:
                raise GuardLiveError(422)
            _check_strings(item, False, counter)


def validate_body(raw: bytes) -> tuple[object, object]:
    """``(tool_name, tool_input)`` of a request body, or ``GuardLiveError`` with the status to answer.

    ``tool_name`` may be any JSON value: a name that is not a string is something the hook refuses, which
    is a decision and not an invalid request."""
    if not isinstance(raw, (bytes, bytearray)):
        raise GuardLiveError(400)
    if len(raw) > MAX_BODY_BYTES:
        raise GuardLiveError(413)
    if nesting_depth(bytes(raw)) > MAX_DEPTH:
        raise GuardLiveError(422)
    try:
        document = json.loads(bytes(raw).decode("utf-8"), object_pairs_hook=_no_duplicates,
                              parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise GuardLiveError(400) from None
    if not isinstance(document, dict) or "tool_name" not in document or not set(document) <= KEYS:
        raise GuardLiveError(400)
    tool, tool_input = document["tool_name"], document.get("tool_input")
    if isinstance(tool, str):
        if _size(tool) > MAX_TOOL_BYTES:
            raise GuardLiveError(422)
        if "\x00" in tool:
            raise GuardLiveError(400)
    counter = [0]
    if isinstance(tool_input, dict):
        counter[0] += 1
        for key, item in tool_input.items():
            if _size(key) > MAX_TOOL_BYTES or "\x00" in key:
                raise GuardLiveError(422)
            _check_strings(item, key == "path", counter)
    elif tool_input is not None:
        _check_strings(tool_input, False, counter)
    return tool, tool_input


def check_vocabulary(tool_input: object) -> None:
    """``GuardLiveError(422)`` for a text path that the fixture does not publish. Such a path is never decided,
    so it is never echoed in a rule text or in the evidence."""
    if isinstance(tool_input, dict):
        path = tool_input.get("path")
        if isinstance(path, str) and path not in guardfixture.PUBLISHED_PATHS:
            raise GuardLiveError(422)


# ------------------------------------------------------------------ the decision


def _evidence(facts: tuple) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    out: list[dict] = []
    dropped = 0
    for name, value in facts:
        if name not in FACTS:
            continue
        shown = value if value is None or isinstance(value, (bool, int)) else str(value)
        key = (name, repr(shown))
        if key in seen:
            continue
        seen.add(key)
        if len(out) < MAX_EVIDENCE - 1:
            out.append({"fact": name, "value": shown})
        else:
            dropped += 1
    if dropped:
        out.append({"fact": "more_facts", "value": dropped})
    return out


def _rule_text(decision, tool_input) -> str:
    if decision.message is None:
        return ALLOW_TEXT.get(decision.rule_id, "The hook allows the call.")
    if decision.rule_id == "guard.error":
        name = next((v for n, v in decision.facts if n == "error"), "")
        return GUARD_ERROR_TEXT + (" (" + name + ")" if name in ERROR_CLASSES else "")
    if decision.rule_id == "read.network":
        path = tool_input.get("path") if isinstance(tool_input, dict) else None
        if decision.message != "read of a network or device path: " + str(path):
            return "read of a network or device path: (a value of the call other than its path)"
    return decision.message


def decide(tool_name: object, tool_input: object, *, wall: float = guardfixture.WALL_SECONDS,
           max_steps: int = guardfixture.MAX_STEPS, clock=time.monotonic) -> dict:
    """The success body for an already validated call. Raises ``GuardLiveError(422)`` when the budget runs out."""
    facts = guardfixture.FixtureFacts(max_steps=max_steps, wall=wall, clock=clock)
    event = {"tool_name": tool_name, "tool_input": tool_input, "cwd": guardfixture.CWD}
    decision = _guard.decide_kiro(
        event, ("live", list(guardfixture.LIVE_NAMES)),
        _guard.Roots(guardfixture.READ_ROOT, guardfixture.WRITE_ROOT), facts,
    )
    if facts.exhausted:
        raise GuardLiveError(422)
    return {
        "ok": True,
        "fixture": {
            "version": guardfixture.FIXTURE_VERSION,
            "digest": guardfixture.FIXTURE_DIGEST,
            "cwd": guardfixture.CWD,
            "read_root": guardfixture.READ_ROOT,
            "write_root": guardfixture.WRITE_ROOT,
        },
        "verdict": "ALLOW" if decision.code == 0 else "REFUSE",
        "rule_id": decision.rule_id,
        "rule_text": _rule_text(decision, tool_input),
        "evidence": _evidence(decision.facts),
    }


# ------------------------------------------------------------------ the handler


def _json(status: int, obj: dict, extra: tuple[tuple[str, str], ...] = ()) -> Reply:
    body = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return Reply(status, body, Reply.__dataclass_fields__["headers"].default + extra)


def _error(status: int) -> Reply:
    code, message = ERRORS[status]
    return _json(status, {"ok": False, "error": code, "message": message})


def handle(raw_body: bytes, *, wall: float = guardfixture.WALL_SECONDS, max_steps: int = guardfixture.MAX_STEPS,
           clock=time.monotonic) -> Reply:
    """Answer one ``POST /api/guard/decide`` body. Never raises; no submitted text is kept or returned."""
    try:
        tool, tool_input = validate_body(raw_body)
        check_vocabulary(tool_input)
        return _json(200, decide(tool, tool_input, wall=wall, max_steps=max_steps, clock=clock))
    except GuardLiveError as exc:
        return _error(exc.status)
    except Exception:  # noqa: BLE001 - a fixed answer; the cause may hold submitted text
        return _error(502)
