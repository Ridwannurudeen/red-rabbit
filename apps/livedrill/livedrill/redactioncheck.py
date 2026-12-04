"""Redaction check: ``POST /api/privacy/check``.

The handler validates a JSON body ``{"profile": "...", "text": "..."}``, runs the real redaction engines in a
limited subprocess and returns the publishable output, the labelled changes and the verifier's result. Three
profiles, each one the output of an actual publishing path, run against the public fixture profile of
``livedrill.redactionfixture``:

* ``site-report``: ``text.h`` (the site's redactor under the fixture ``Privacy``), then ``scan.violations`` on a
  fixed, known-good page that holds the escaped result;
* ``shift-text``: what ``graveyard_shift.runner._clean_read`` does to a stored report: text that the verifier
  accepts passes unchanged, other text goes through ``scrub`` and is verified again;
* ``shift-claim``: ``one_line(text, 160, allow)`` as ``records.parse_record`` calls it.

A refusal of a verifier is an answer (HTTP 200, ``publishable`` false, ``output`` null, one ``refusal`` change and
the verifier's fixed finding kinds). A change holds a fixed kind and two half-open ranges in code points, never a
removed text. No Kiro or LLM call is made, and nothing that was submitted is logged, stored or echoed apart from
the verified output.

``handle(raw_body)`` is the function the integration pass registers; it never raises.

Limits (the design brief): body 32 KiB, text 16 KiB of UTF-8, 256 lines, 2,048 bytes a line, 1,024 changes,
128 KiB of output; the worker gets 1 CPU-second, 2 s of wall time and 128 MiB of address space. Windows has no
``resource`` module, so there the wall-time kill is the only limit that the operating system lets this module enforce. The worker is the same class as the one of ``livedrill.specmap``: ``python -I -S -c`` with the limits set
before the text is read, one ASCII JSON line in, one out. The two slots of the mapper are shared by passing one
semaphore to both handlers; this module holds a pair of its own for use alone.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from livedrill import wire
from livedrill.redactionfixture import VERSION as FIXTURE_VERSION

MAX_BODY_BYTES = 32 * 1024
MAX_TEXT_BYTES = 16 * 1024
MAX_LINES = 256
MAX_LINE_BYTES = 2048
MAX_CHANGES = 1024
MAX_OUTPUT_BYTES = 128 * 1024
CPU_SECONDS = 1
WALL_SECONDS = 2.0
ADDRESS_SPACE_BYTES = 128 * 1024 * 1024
SLOT_COUNT = 2

PROFILES = ("site-report", "shift-text", "shift-claim")
KEYS = {"profile", "text"}
CLAIM_LIMIT = 160
_BREAK_RE = re.compile(r"\r\n|\r|\n")

SITE_KINDS = frozenset({"path", "email", "credits", "redacted", "refusal"})
SHIFT_KINDS = frozenset({"path", "word", "name", "line", "block", "tail", "truncation", "refusal"})
KINDS = {"site-report": SITE_KINDS, "shift-text": SHIFT_KINDS, "shift-claim": SHIFT_KINDS}
SHIFT_FINDINGS = frozenset({"charset", "secret", "path", "email", "word", "private"})
_CONSTRUCT = re.compile(r"[A-Za-z0-9<>=.\- ]{1,40}")
OTHER_FINDING = "scan finding"
# Every construct that ``redrabbit.report.scan.violations`` can emit, plus the fixed name for the rest.
SITE_FINDINGS = frozenset({
    "unlisted text", "private value", "credit figure", "colour literal", "byte order mark", "carriage return",
    "invalid utf-8", "invalid json", "declaration", "processing instruction", "<script", "<link>", "<iframe>", "<object>",
    "<embed>", "<img>", "<form>", "<base>", "meta http-equiv=refresh", "on...= attribute", "style= attribute",
    "data-* attribute", "http://", "https://", "file://", "javascript:", "attr(", "@import", "@font-face", "url(",
    OTHER_FINDING,
})
MAX_FINDINGS = 32

ERRORS = {
    400: ("bad_request", "The request body is not a JSON object with a profile and a text."),
    413: ("too_large", "The request body is too large."),
    422: ("over_limit", "The text or its result is over a limit of this page."),
    502: ("bad_worker_reply", "The redaction worker gave an invalid reply."),
    503: ("busy", "The checker is busy. Try again in a moment."),
    504: ("timeout", "The check did not finish in time."),
}

# The slots that the map and the privacy check share (no waiting queue). The integration pass may pass one
# shared semaphore to ``handle``.
SLOTS = threading.BoundedSemaphore(SLOT_COUNT)


class RedactionCheckError(Exception):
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


def validate_body(raw: bytes) -> tuple[str, str]:
    """The (profile, text) of a request body, or ``RedactionCheckError`` with the status to answer."""
    if not isinstance(raw, (bytes, bytearray)):
        raise RedactionCheckError(400)
    if len(raw) > MAX_BODY_BYTES:
        raise RedactionCheckError(413)
    # `wire.loads_strict` bounds depth and collection sizes before `json.loads` builds anything, and
    # refuses duplicate keys, non-finite numbers and unpaired surrogates.
    try:
        document = wire.loads_strict(bytes(raw))
    except wire.WireError:
        raise RedactionCheckError(400) from None
    if not isinstance(document, dict) or set(document) != KEYS:
        raise RedactionCheckError(400)
    profile, text = document["profile"], document["text"]
    if not isinstance(profile, str) or profile not in PROFILES or not isinstance(text, str):
        raise RedactionCheckError(400)
    return profile, validate_text(text)


def validate_text(text: str) -> str:
    """Check the structural budgets of the text itself (400 for invalid Unicode, 422 for a budget)."""
    try:
        encoded = text.encode("utf-8")
    except UnicodeEncodeError:
        raise RedactionCheckError(400) from None
    if len(encoded) > MAX_TEXT_BYTES:
        raise RedactionCheckError(422)
    # One physical-line split (CR LF, LF or a lone CR) counts the lines and measures each of them.
    lines = _BREAK_RE.split(text)
    if len(lines) > MAX_LINES:
        raise RedactionCheckError(422)
    for line in lines:
        if len(line) > MAX_LINE_BYTES or len(line.encode("utf-8")) > MAX_LINE_BYTES:
            raise RedactionCheckError(422)
    return text


# ------------------------------------------------------------------ the engines (run in the worker)

def _envelope(fragment: str, privacy) -> dict[str, bytes]:
    """A known-good report page set whose one page holds ``fragment`` (already escaped and redacted)."""
    from redrabbit.report import layout, shell
    from redrabbit.report.shell import NavItem, Page
    from redrabbit.report.text import h

    nav = (NavItem("index.html", "Index"), NavItem("map-1.html", "Map"))
    page = "map-1.html"

    def render(name: str, body: str) -> bytes:
        return shell.render(Page(name, h("Title"), body), nav, "").encode("utf-8")

    plain = "<h1>" + h("Promise map") + "</h1>\n<p>" + h("Hello") + "</p>"
    return {
        "index.html": render("index.html", plain),
        page: render(page, "<h1>" + h("Check") + '</h1>\n<pre class="rr-pre">' + fragment + "</pre>"),
        shell.HOW_NAME: render(shell.HOW_NAME, plain),
        shell.STYLESHEET_NAME: layout.stylesheet().encode("utf-8"),
        ".nojekyll": b"",
    }


def _construct(name: str) -> str:
    return name if _CONSTRUCT.fullmatch(name) else OTHER_FINDING


def _change(kind: str, source: tuple[int, int], output: tuple[int, int] | None) -> dict:
    return {"kind": kind, "source_range": list(source), "output_range": None if output is None else list(output)}


def _answer(version: str, output: str | None, changes: list[dict], findings: list[str]) -> dict:
    return {"ok": True, "profile_version": version, "publishable": output is not None, "output": output,
            "findings": findings, "changes": changes}


def _refusal(version: str, text: str, findings: list[str]) -> dict:
    return _answer(version, None, [_change("refusal", (0, len(text)), None)], findings)


def _site(text: str, version: str, fixture) -> dict:
    from redrabbit import maphtml
    from redrabbit.report import allow, scan
    from redrabbit.report.redact import redact_traced
    from redrabbit.report.text import h

    privacy = fixture.site_privacy()
    with allow.using(privacy):
        output, spans = redact_traced(text, privacy)
        fragment = h(text)  # what a page of the site would hold for this text
        if fragment != maphtml.esc(output):
            raise RuntimeError("the traced redaction differs from the publishing call")
        found = scan.violations(_envelope(fragment, privacy), privacy=privacy)
    if found:
        return _refusal(version, text, sorted({_construct(v.construct) for v in found})[:MAX_FINDINGS])
    changes = [_change(s.kind, (s.source_start, s.source_end), (s.output_start, s.output_end)) for s in spans]
    return _answer(version, output, changes, [])


def _shift_changes(traced) -> list[dict]:
    return [_change(c.kind, (c.source_start, c.source_end),
                    None if c.output_start is None else (c.output_start, c.output_end)) for c in traced.changes]


def _universal_newlines(text: str) -> tuple[str, list[tuple[int, int]] | None]:
    """``text`` as a text-mode file read returns it (CR LF and a lone CR become LF), and for each character of
    the result the (start, end) of the characters it came from. The table is None when nothing changes."""
    if "\r" not in text:
        return text, None
    kept: list[str] = []
    table: list[tuple[int, int]] = []
    i, size = 0, len(text)
    while i < size:
        if text[i] == "\r":
            j = i + 2 if text[i + 1:i + 2] == "\n" else i + 1
            kept.append("\n")
        else:
            j = i + 1
            kept.append(text[i])
        table.append((i, j))
        i = j
    return "".join(kept), table


def _original(table: list[tuple[int, int]] | None, size: int, start: int, end: int) -> tuple[int, int]:
    """The range of the submitted text for the range ``start:end`` of its normalised form."""
    if table is None:
        return start, end
    lo = table[start][0] if start < len(table) else size
    hi = table[end - 1][1] if end > start else lo
    return lo, hi


def _shift_text(text: str, version: str, fixture) -> dict:
    from graveyard_shift import scrub
    from graveyard_shift.verify import check_text

    allow = fixture.shift_report_allow()
    # `runner._clean_read` reads the stored file in text mode: CR LF and a lone CR are LF before it verifies.
    read, table = _universal_newlines(text)
    if not check_text(read, allow):
        return _answer(version, read, [], [])  # the stored-report path returns verified text unchanged
    traced = scrub.scrub_traced(read, allow)
    again = check_text(traced.output, allow)
    if traced.refused or again:
        return _refusal(version, text, sorted(set(traced.findings) | set(again)))
    changes = _shift_changes(traced)
    for change in changes:
        change["source_range"] = list(_original(table, len(text), *change["source_range"]))
    return _answer(version, traced.output, changes, [])


def _shift_claim(text: str, version: str, fixture) -> dict:
    from graveyard_shift import scrub

    traced = scrub.one_line_traced(text, CLAIM_LIMIT, fixture.shift_allow())
    if traced.refused:
        return _refusal(version, text, sorted(set(traced.findings)))
    return _answer(version, traced.output, _shift_changes(traced), [])


def run_check(profile: str, text: str) -> dict:
    """The result of one check, run by the worker. Raises when the fixture profile or an engine is unusable."""
    from livedrill import redactionfixture as fixture

    if fixture.verify(profile):
        raise RuntimeError("the fixture profile did not verify")
    version = fixture.VERSION
    if profile == "site-report":
        result = _site(text, version, fixture)
    elif profile == "shift-text":
        result = _shift_text(text, version, fixture)
    elif profile == "shift-claim":
        result = _shift_claim(text, version, fixture)
    else:
        raise RuntimeError("unknown profile")
    if len(result["changes"]) > MAX_CHANGES:
        return {"ok": False, "over": "changes"}
    return result


# ------------------------------------------------------------------ the worker

# Runs as ``python -I -S -c WORKER <app dir> <skeleton dir> <graveyard dir>``. It sets its limits before it reads
# the text, reads one ASCII JSON line, runs the check, checks the output budget and writes one ASCII JSON line.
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
    for folder in reversed(sys.argv[1:4]):
        sys.path.insert(0, folder)
    request = json.loads(raw.decode("ascii"))
    from livedrill.redactioncheck import run_check
    out = run_check(request["profile"], request["text"])
    data = json.dumps(out, ensure_ascii=True, separators=(",", ":"))
    if len(data) > %(maxo)d:
        data = json.dumps({"ok": False, "over": "output"}, separators=(",", ":"))
    sys.stdout.write(data)
    sys.stdout.flush()
main()
''' % {
    "cpu": CPU_SECONDS,
    "mem": ADDRESS_SPACE_BYTES,
    "cap": 8 * MAX_BODY_BYTES,
    "maxo": MAX_OUTPUT_BYTES,
}


def _app_dir() -> str:
    return str(Path(__file__).resolve().parent.parent)


def _skeleton_dir() -> str:
    import redrabbit

    return str(Path(redrabbit.__file__).resolve().parent.parent)


def _graveyard_dir() -> str:
    named = os.environ.get("RR_GRAVEYARD_SHIFT_DIR")
    if named:
        return named
    return str(Path(__file__).resolve().parents[3] / "crew-app" / "graveyard-shift")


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


REPLY_DEPTH = 4  # reply, changes, change, range
REPLY_MEMBERS = 6


def _loads_reply(data: bytes) -> object:
    """The worker's one JSON line, decoded after one quote-aware pass has bounded its depth and the members of
    each object, and refused duplicate keys and non-finite numbers. ``wire.loads_strict`` allows four members
    to an object, which is too few for this reply, so it has a pass of its own."""
    try:
        text = data.decode("ascii")
        stack: list[list] = []
        i, size = 0, len(text)
        scan = json.decoder.scanstring
        while i < size:
            ch = text[i]
            if ch == "\"":
                _, i = scan(text, i + 1, True)
                continue
            if ch in "[{":
                if len(stack) >= REPLY_DEPTH:
                    raise ValueError
                stack.append([ch, 0])
            elif ch in "]}":
                if not stack:
                    raise ValueError
                stack.pop()
            elif ch == "," and stack:
                stack[-1][1] += 1
                if stack[-1][0] == "{" and stack[-1][1] + 1 > REPLY_MEMBERS:
                    raise ValueError
            i += 1

        def pairs(items: list) -> dict:
            found: dict = {}
            for key, value in items:
                if key in found:
                    raise ValueError
                found[key] = value
            return found

        def refuse(_name: str) -> object:
            raise ValueError

        return json.loads(text, object_pairs_hook=pairs, parse_constant=refuse)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise RedactionCheckError(502) from None


def _int_pair(value, low: int, high: int) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(type(v) is int for v in value) and low <= value[0] <= value[1] <= high)


def _check_reply(obj, profile: str, size: int) -> dict:
    """The worker's reply, shape-checked strictly; ``RedactionCheckError(502)`` when it is anything else.

    ``size`` is the length of the submitted text in code points."""
    try:
        if not isinstance(obj, dict):
            raise ValueError
        if obj.get("ok") is False:
            if set(obj) != {"ok", "over"} or obj["over"] not in ("changes", "output"):
                raise ValueError
            return obj
        if set(obj) != {"ok", "profile_version", "publishable", "output", "findings", "changes"} or obj["ok"] is not True:
            raise ValueError
        output, findings, changes = obj["output"], obj["findings"], obj["changes"]
        if obj["profile_version"] != FIXTURE_VERSION or not isinstance(obj["publishable"], bool):
            raise ValueError
        if output is not None and not isinstance(output, str):
            raise ValueError
        if obj["publishable"] != (output is not None):
            raise ValueError
        if not isinstance(findings, list) or len(findings) > MAX_FINDINGS or not isinstance(changes, list):
            raise ValueError
        if len(changes) > MAX_CHANGES:
            raise ValueError
        for finding in findings:
            if not isinstance(finding, str):
                raise ValueError
            if profile == "site-report":
                ok = finding in SITE_FINDINGS
            else:
                ok = finding in SHIFT_FINDINGS
            if not ok:
                raise ValueError
        if output is not None and findings:
            raise ValueError
        if output is None and (len(changes) != 1 or not isinstance(changes[0], dict) or changes[0].get("kind") != "refusal"):
            raise ValueError
        out_size = len(output) if output is not None else 0
        source_edge = output_edge = 0
        for change in changes:
            if not isinstance(change, dict) or set(change) != {"kind", "source_range", "output_range"}:
                raise ValueError
            kind = change["kind"]
            if kind not in KINDS[profile] or not _int_pair(change["source_range"], 0, size):
                raise ValueError
            if kind == "refusal":
                if output is not None or change["output_range"] is not None or len(changes) != 1 or change["source_range"] != [0, size]:
                    raise ValueError
                continue
            if output is None:
                raise ValueError
            start, stop = change["source_range"]
            if kind == "truncation":
                if start < source_edge:
                    raise ValueError
            elif start < source_edge or start == stop:
                raise ValueError
            if not _int_pair(change["output_range"], output_edge, out_size):
                raise ValueError
            source_edge, output_edge = stop, change["output_range"][1]
    except (ValueError, KeyError, TypeError):
        raise RedactionCheckError(502) from None
    return obj


def _read_capped(stream, cap: int) -> bytes:
    """Read ``stream`` to its end, but stop with ``cap + 1`` bytes held at most (one over the cap)."""
    parts: list[bytes] = []
    total = 0
    while total <= cap:
        try:
            block = stream.read(min(65536, cap + 1 - total))
        except (OSError, ValueError):
            break
        if not block:
            break
        parts.append(block)
        total += len(block)
    return b"".join(parts)


def _write_all(stream, payload: bytes) -> None:
    try:
        view = memoryview(payload)
        while view:  # a raw pipe write may take only part of the data
            view = view[stream.write(view) or 0:]
    except (OSError, ValueError):
        pass  # the worker ended or was killed before it read everything
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _supervise(proc, payload: bytes, wall: float) -> bytes:
    """Feed ``payload`` to ``proc`` and return its stdout, within ``wall`` seconds and the output cap.

    The pipes are served by two helper threads, so the deadline is waited on here, not inside pipe I/O: a
    worker that never drains a full stdin pipe, never closes stdout or floods stdout is killed and reaped
    (504 for the deadline, 502 for the cap) and nothing past the cap is held. Always reaps ``proc``.
    """
    result: list[bytes] = []
    started: list[threading.Thread] = []
    status = 0
    try:  # protects the worker from the first line after spawn: building the helpers may raise too
        finished = threading.Event()

        def read() -> None:
            try:
                result.append(_read_capped(proc.stdout, MAX_OUTPUT_BYTES))
            finally:
                finished.set()

        writer = threading.Thread(target=_write_all, args=(proc.stdin, payload), daemon=True)
        reader = threading.Thread(target=read, daemon=True)
        deadline = time.monotonic() + wall
        for helper in (writer, reader):
            helper.start()
            started.append(helper)
        if not finished.wait(wall):
            status = 504
        elif len(result[0]) > MAX_OUTPUT_BYTES:
            status = 502
        else:
            try:
                proc.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                status = 504
    except BaseException:
        status = status or 502
        raise
    finally:
        if status or proc.poll() is None:
            proc.kill()
        proc.wait()
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        for helper in started:
            helper.join(1.0)
    if status:
        raise RedactionCheckError(status)
    return result[0]


def _reap(proc) -> None:
    """Kill ``proc`` if it still runs, wait for it and close its pipes. Never raises (the caller is unwinding)."""
    for step in (proc.kill, proc.wait):
        try:
            step()
        except BaseException:  # noqa: BLE001 - a failing step must not stop the next one
            pass
    for stream in (proc.stdin, proc.stdout):
        try:
            stream.close()
        except BaseException:  # noqa: BLE001
            pass


def run_worker(profile: str, text: str, *, worker: str = WORKER, wall: float = WALL_SECONDS) -> dict:
    """Run the limited worker on a validated request and return the checked result payload.

    Raises ``RedactionCheckError``: 504 on a wall-time overrun (the worker is killed and reaped), 502 on any
    invalid worker reply, 422 when the result is over a budget."""
    payload = json.dumps({"profile": profile, "text": text}, ensure_ascii=True).encode("ascii")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            [_interpreter(), "-I", "-S", "-c", worker, _app_dir(), _skeleton_dir(), _graveyard_dir()],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            env=_environment(),
            close_fds=True,
            creationflags=flags,
            bufsize=0,
        )
    except OSError:
        raise RedactionCheckError(502) from None
    try:  # from the first line after the spawn: nothing may leave the child running
        out = _supervise(proc, payload, wall)
        if proc.returncode != 0:
            raise RedactionCheckError(502)
        reply = _check_reply(_loads_reply(out), profile, len(text))
    except BaseException:
        _reap(proc)
        raise
    if reply.get("ok") is False:
        raise RedactionCheckError(422)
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
    """Answer one ``POST /api/privacy/check`` body. Never raises; no submitted text is kept or returned."""
    try:
        profile, text = validate_body(raw_body)
        if not slots.acquire(blocking=False):
            raise RedactionCheckError(503)
        try:
            payload = run_worker(profile, text, worker=worker, wall=wall)
        finally:
            slots.release()
        return _json(200, payload)
    except RedactionCheckError as exc:
        return _error(exc.status)
    except Exception:  # noqa: BLE001 - a fixed answer; the cause may hold submitted text
        return _error(502)
