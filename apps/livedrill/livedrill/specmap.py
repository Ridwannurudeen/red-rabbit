"""Map your own spec: ``POST /api/spec/map``.

The handler validates a JSON body ``{"requirements": "..."}``, runs the real ``parse_requirements`` in a
limited subprocess and returns the criteria-only projection of ``redrabbit.mapview``: ids, source lines,
inclusive end lines and the parser's warnings. It returns no criterion text and no gate, and it logs,
stores and echoes nothing that was submitted. No Kiro or LLM call is made.

``handle(raw_body)`` is the function the integration pass registers; it never raises.

Limits (the design brief): body 64 KiB, text 32 KiB of UTF-8, 1,000 lines, 2,048 bytes a line, 256
promises, 256 warnings, 128 KiB of output; the worker gets 1 CPU-second, 2 s of wall time and 128 MiB of
address space. Windows has no ``resource`` module, so there the wall-time kill is the only limit that the
operating system lets this module enforce.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

MAX_BODY_BYTES = 64 * 1024
MAX_TEXT_BYTES = 32 * 1024
MAX_LINES = 1000
MAX_LINE_BYTES = 2048
MAX_PROMISES = 256
MAX_WARNINGS = 256
MAX_OUTPUT_BYTES = 128 * 1024
CPU_SECONDS = 1
WALL_SECONDS = 2.0
ADDRESS_SPACE_BYTES = 128 * 1024 * 1024
SLOT_COUNT = 2

KEY = "requirements"
_BREAK_RE = re.compile(r"\r\n|\r|\n")

# Fixed error codes. A body never holds more than one of these.
ERRORS = {
    400: ("bad_request", "The request body is not a JSON object with one text field."),
    413: ("too_large", "The request body is too large."),
    422: ("over_limit", "The spec or its result is over a limit of this page."),
    502: ("bad_worker_reply", "The parser worker gave an invalid reply."),
    503: ("busy", "The mapper is busy. Try again in a moment."),
    504: ("timeout", "The parser did not finish in time."),
}

# The slots that the map and the privacy check share (no waiting queue). The integration pass may pass
# one shared semaphore to ``handle``.
SLOTS = threading.BoundedSemaphore(SLOT_COUNT)


class SpecMapError(Exception):
    """A refusal with a fixed HTTP status. It carries no submitted text."""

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


def validate_body(raw: bytes) -> str:
    """The submitted text of a request body, or ``SpecMapError`` with the status to answer."""
    if not isinstance(raw, (bytes, bytearray)):
        raise SpecMapError(400)
    if len(raw) > MAX_BODY_BYTES:
        raise SpecMapError(413)
    try:
        document = json.loads(
            bytes(raw).decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise SpecMapError(400) from None
    if not isinstance(document, dict) or set(document) != {KEY} or not isinstance(document[KEY], str):
        raise SpecMapError(400)
    return validate_text(document[KEY])


def validate_text(text: str) -> str:
    """Check the structural budgets of the text itself (400 for invalid Unicode, 422 for a budget)."""
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        raise SpecMapError(400) from None
    if len(encoded) > MAX_TEXT_BYTES:
        raise SpecMapError(422)
    lines = _BREAK_RE.split(text)
    if len(lines) > MAX_LINES:
        raise SpecMapError(422)
    for line in lines:
        if len(line) > MAX_LINE_BYTES or len(line.encode("utf-8")) > MAX_LINE_BYTES:
            raise SpecMapError(422)
    return text


# ------------------------------------------------------------------ the worker

# Runs as ``python -I -S -c WORKER <skeleton dir>``. It sets its limits before it reads the text, reads one
# ASCII JSON line, parses, projects, checks the output budgets and writes one ASCII JSON line.
WORKER = r'''
import sys, json
def main():
    try:
        import resource
        for name, value in (("RLIMIT_CPU", %(cpu)d), ("RLIMIT_AS", %(mem)d), ("RLIMIT_CORE", 0), ("RLIMIT_FSIZE", 0)):
            resource.setrlimit(getattr(resource, name), (value, value))
    except ImportError:
        pass
    raw = sys.stdin.buffer.read(%(cap)d)
    sys.path.insert(0, sys.argv[1])
    text = json.loads(raw.decode("ascii"))["text"]
    from redrabbit.parser import parse_requirements
    from redrabbit.mapview import criteria_view, criteria_payload
    view = criteria_view(parse_requirements(text))
    if len(view.criteria) > %(maxp)d:
        out = {"ok": False, "over": "promises"}
    elif len(view.warnings) > %(maxw)d:
        out = {"ok": False, "over": "warnings"}
    else:
        out = criteria_payload(view)
    data = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    if len(data) > %(maxo)d:
        data = json.dumps({"ok": False, "over": "output"}, separators=(",", ":"))
    sys.stdout.write(data)
    sys.stdout.flush()
main()
''' % {
    "cpu": CPU_SECONDS,
    "mem": ADDRESS_SPACE_BYTES,
    "cap": 4 * MAX_BODY_BYTES,
    "maxp": MAX_PROMISES,
    "maxw": MAX_WARNINGS,
    "maxo": MAX_OUTPUT_BYTES,
}


def _skeleton_dir() -> str:
    import redrabbit

    return str(Path(redrabbit.__file__).resolve().parent.parent)


def _interpreter() -> str:
    # A Windows venv's python.exe is a launcher that starts the real interpreter as a child; killing the
    # launcher would leave the child running. The base interpreter has no such child.
    base = getattr(sys, "_base_executable", None)
    return base if base and os.path.exists(base) else sys.executable


def _environment() -> dict[str, str]:
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    for name in ("SYSTEMROOT", "SystemRoot"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def _check_reply(obj) -> dict:
    """The worker's reply, shape-checked strictly; ``SpecMapError(502)`` when it is anything else."""

    def integer(value, low=1) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= low

    try:
        if not isinstance(obj, dict):
            raise ValueError
        if obj.get("ok") is False:
            if set(obj) != {"ok", "over"} or obj["over"] not in ("promises", "warnings", "output"):
                raise ValueError
            return obj
        if set(obj) != {"ok", "promises", "warnings", "gates"} or obj["ok"] is not True or obj["gates"] != []:
            raise ValueError
        if not isinstance(obj["promises"], list) or not isinstance(obj["warnings"], list):
            raise ValueError
        if len(obj["promises"]) > MAX_PROMISES or len(obj["warnings"]) > MAX_WARNINGS:
            raise ValueError
        for n, p in enumerate(obj["promises"], start=1):
            if not isinstance(p, dict) or set(p) != {"ordinal", "id", "source_line", "end_line"}:
                raise ValueError
            if p["ordinal"] != n or not isinstance(p["id"], str):
                raise ValueError
            if not integer(p["source_line"]) or not integer(p["end_line"]) or p["end_line"] < p["source_line"]:
                raise ValueError
        for w in obj["warnings"]:
            if not isinstance(w, dict) or set(w) != {"message", "lines"} or not isinstance(w["message"], str):
                raise ValueError
            if not isinstance(w["lines"], list) or not all(integer(x) for x in w["lines"]):
                raise ValueError
    except ValueError:
        raise SpecMapError(502) from None
    return obj


def map_text(text: str, *, worker: str = WORKER, wall: float = WALL_SECONDS) -> dict:
    """Run the limited worker on validated ``text`` and return the checked result payload.

    Raises ``SpecMapError``: 504 on a wall-time overrun (the worker is killed and reaped), 502 on any
    invalid worker reply, 422 when the result is over a budget.
    """
    payload = json.dumps({"text": text}, ensure_ascii=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            [_interpreter(), "-I", "-S", "-c", worker, _skeleton_dir()],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            env=_environment(),
            close_fds=True,
            creationflags=flags,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        raise SpecMapError(502) from None
    try:
        out, _ = proc.communicate(payload, timeout=wall)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise SpecMapError(504) from None
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if proc.returncode != 0 or len(out) > MAX_OUTPUT_BYTES:
        raise SpecMapError(502)
    try:
        reply = _check_reply(json.loads(out))
    except ValueError:
        raise SpecMapError(502) from None
    if reply.get("ok") is False:
        raise SpecMapError(422)
    return reply


# ------------------------------------------------------------------ the handler


def _json(status: int, obj: dict, extra: tuple[tuple[str, str], ...] = ()) -> Reply:
    body = json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return Reply(status, body, Reply.__dataclass_fields__["headers"].default + extra)


def _error(status: int) -> Reply:
    code, message = ERRORS[status]
    extra = (("Retry-After", "2"),) if status == 503 else ()
    return _json(status, {"ok": False, "error": code, "message": message}, extra)


def handle(raw_body: bytes, *, slots: threading.BoundedSemaphore = SLOTS, worker: str = WORKER,
           wall: float = WALL_SECONDS) -> Reply:
    """Answer one ``POST /api/spec/map`` body. Never raises; no submitted text is kept or returned."""
    try:
        text = validate_body(raw_body)
        if not slots.acquire(blocking=False):
            raise SpecMapError(503)
        try:
            payload = map_text(text, worker=worker, wall=wall)
        finally:
            slots.release()
        return _json(200, payload)
    except SpecMapError as exc:
        return _error(exc.status)
    except Exception:  # noqa: BLE001 - a fixed answer; the cause may hold submitted text
        return _error(502)
