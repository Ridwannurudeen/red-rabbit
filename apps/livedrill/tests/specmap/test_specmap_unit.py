"""Unit tests of ``livedrill.specmap`` and the ``mapview`` criteria projection (spec live-spec-map)."""

from __future__ import annotations

import json
import re
import threading

import pytest

from livedrill import specmap
from redrabbit.mapview import criteria_payload, criteria_view
from redrabbit.parser import parse_requirements

WALL = 30.0  # a loaded machine may start a Python process slowly; the timeout test sets its own

NATIVE = (
    "### Requirement 1\n\n#### Acceptance Criteria\n\n"
    "1. first\n   continued\n\n   after a blank\n2. [X-9] labelled\n"
    "\n### Requirement 2\n\n#### Acceptance Criteria\n\n1. second req\n"
)
LEGACY = "# T\n\n## Acceptance Criteria\n\n1. **[AC-1] one**\n2. two\n   more\n\n## Other\n"


def body(text) -> bytes:
    return json.dumps({"requirements": text}).encode("utf-8")


def call(text, **kw):
    reply = specmap.handle(body(text), wall=kw.pop("wall", WALL), **kw)
    return reply.status, json.loads(reply.body)


def triples(payload):
    return [(p["id"], p["source_line"], p["end_line"]) for p in payload["promises"]]


# ---------------------------------------------------------------- projection (in process)


def test_projection_native_and_legacy_layouts():
    native = criteria_payload(criteria_view(parse_requirements(NATIVE)))
    assert triples(native) == [("1.1", 5, 8), ("X-9", 9, 9), ("2.1", 15, 15)]
    assert [p["ordinal"] for p in native["promises"]] == [1, 2, 3]
    legacy = criteria_payload(criteria_view(parse_requirements(LEGACY)))
    assert triples(legacy) == [("AC-1", 5, 5), ("2", 6, 7)]
    assert legacy["gates"] == [] and legacy["ok"] is True


def test_projection_end_line_counts_cr_crlf_lf():
    text = "## Acceptance Criteria\r\n1. a\r  b\n  c\r\n  d\n## X"
    (promise,) = criteria_payload(criteria_view(parse_requirements(text)))["promises"]
    assert (promise["source_line"], promise["end_line"]) == (2, 5)


def test_projection_has_no_gate_or_text_fields():
    payload = criteria_payload(criteria_view(parse_requirements(NATIVE)))
    assert set(payload) == {"ok", "promises", "warnings", "gates"}
    assert all(set(p) == {"ordinal", "id", "source_line", "end_line"} for p in payload["promises"])


def test_projection_repeated_ids_and_warnings():
    legacy = "## Acceptance Criteria\n1. **[A] x**\n2. **[A] y**\nstray\n  \n"
    p = criteria_payload(criteria_view(parse_requirements(legacy)))
    assert [x["id"] for x in p["promises"]] == ["A", "A"]  # the legacy branch keeps repeats
    assert p["warnings"] and p["warnings"][0]["lines"] == [4]
    native = "### Requirement 1\n#### Acceptance Criteria\n1. a\n1. b\n"
    q = criteria_payload(criteria_view(parse_requirements(native)))
    assert [x["id"] for x in q["promises"]] == ["1.1", "1.1-2"]
    assert any("Duplicate" in w["message"] for w in q["warnings"])


def test_projection_heading_outside_requirement_and_indent_outside_criterion():
    text = "#### Acceptance Criteria\n  indented\n1. a\n"
    p = criteria_payload(criteria_view(parse_requirements(text)))
    assert [x["id"] for x in p["promises"]] == ["1"]
    assert len(p["warnings"]) == 2


# ---------------------------------------------------------------- validation (no process)


@pytest.mark.parametrize("raw", [
    b"", b"[]", b"{}", b'{"requirements":1}', b'{"requirements":"a","x":"b"}',
    b'{"requirements":"a","requirements":"b"}', b'{"x":"a"}', b"\xff\xfe", b'{"requirements":"\\ud800"}',
    b"[" * 5000, b'{"requirements":NaN}', b'{"requirements":"a"} x',
])
def test_malformed_bodies_are_400(raw):
    with pytest.raises(specmap.SpecMapError) as exc:
        specmap.validate_body(raw)
    assert exc.value.status == 400


def test_budgets():
    ok = specmap.validate_body
    with pytest.raises(specmap.SpecMapError) as e:
        ok(b" " * (specmap.MAX_BODY_BYTES + 1))
    assert e.value.status == 413
    for text in ("x" * (specmap.MAX_TEXT_BYTES + 1), "\n" * specmap.MAX_LINES, "y" * (specmap.MAX_LINE_BYTES + 1),
                 "\u00e9" * (specmap.MAX_LINE_BYTES // 2 + 1)):
        with pytest.raises(specmap.SpecMapError) as e:
            ok(body(text))
        assert e.value.status == 422, text[:5]
    assert ok(body("\n" * (specmap.MAX_LINES - 1))) == "\n" * (specmap.MAX_LINES - 1)
    assert ok(body("y" * specmap.MAX_LINE_BYTES)) == "y" * specmap.MAX_LINE_BYTES
    assert ok(body("\r\n" * (specmap.MAX_LINES - 1)))  # CRLF is one break


def test_reply_headers_and_fixed_errors_in_process():
    reply = specmap.handle(b"nope")
    assert reply.status == 400
    assert dict(reply.headers)["Cache-Control"] == "no-store"
    assert dict(reply.headers)["X-Content-Type-Options"] == "nosniff"
    assert json.loads(reply.body) == {"ok": False, "error": "bad_request", "message": specmap.ERRORS[400][1]}


def test_busy_is_503_with_retry_after_and_releases():
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    reply = specmap.handle(body("x"), slots=slots)
    assert reply.status == 503 and dict(reply.headers)["Retry-After"] == "2"
    slots.release()
    assert specmap.handle(b"{", slots=slots).status == 400
    assert slots.acquire(blocking=False)  # a refused request did not keep the slot


# ---------------------------------------------------------------- the worker (real subprocess)


def test_worker_equals_in_process_projection_for_both_layouts():
    for text in (NATIVE, LEGACY):
        status, payload = call(text)
        assert status == 200
        assert payload == criteria_payload(criteria_view(parse_requirements(text)))


def test_empty_map_is_200_with_the_engine_warning():
    status, payload = call("")
    assert status == 200 and payload["promises"] == []
    assert payload["warnings"][0]["message"] == parse_requirements("").warnings[0].message


def test_promise_and_warning_budgets_are_422_for_the_whole_result():
    def criteria(n):
        return "## Acceptance Criteria\n" + "".join(f"{i}. c\n" for i in range(1, n + 1))

    status, payload = call(criteria(specmap.MAX_PROMISES))
    assert status == 200 and len(payload["promises"]) == specmap.MAX_PROMISES
    status, payload = call(criteria(specmap.MAX_PROMISES + 1))
    assert status == 422 and "promises" not in payload and payload["error"] == "over_limit"
    status, payload = call("## Acceptance Criteria\n" + "x\n" * (specmap.MAX_WARNINGS + 1))
    assert status == 422


def test_timeout_is_504_and_the_next_request_recovers():
    status, payload = call(NATIVE, worker="while True: pass", wall=0.5)
    assert status == 504 and payload["error"] == "timeout"
    status, payload = call(NATIVE)
    assert status == 200 and len(payload["promises"]) == 3


@pytest.mark.parametrize("code", [
    "print('not json')", "import sys; sys.exit(3)", "print('{\"ok\":true}')", "print('[]')",
    "print('{\"ok\":true,\"promises\":[{\"ordinal\":2,\"id\":\"a\",\"source_line\":1,\"end_line\":1}],"
    "\"warnings\":[],\"gates\":[]}')",
    "print('{\"ok\":true,\"promises\":[],\"warnings\":[],\"gates\":[1]}')",
    "print('x' * 200000)", "raise SystemExit",
])
def test_invalid_worker_replies_are_502(code):
    status, payload = call("x", worker=code)
    assert status == 502 and payload["error"] == "bad_worker_reply"


def test_submitted_text_is_never_returned_or_left_in_error_bodies():
    canary = "CANARY-7f3a91"
    # Engine warnings and ids quote visitor text by design (the page renders them as text nodes); a
    # criterion body and every error body never carry it.
    texts = [f"## Acceptance Criteria\n1. {canary}\n   more {canary}\n", canary * 3000]
    for text in texts:
        status, payload = call(text)
        assert status in (200, 422)
        assert canary not in json.dumps(payload)
    status, payload = call(f"1. {canary}", worker="raise RuntimeError(%r)" % canary)
    assert status == 502 and canary not in json.dumps(payload)
    assert re.fullmatch(r"[\x20-\x7e]*", json.dumps(payload))


# ---------------------------------------------------------------- operating-system limits (POSIX only)

try:
    import resource  # noqa: F401
    HAS_RLIMIT = True
except ImportError:  # Windows: the wall-time kill is the only limit
    HAS_RLIMIT = False


def _with(statement):
    marker = "    raw = sys.stdin"
    assert marker in specmap.WORKER
    return specmap.WORKER.replace(marker, "    " + statement + "\n" + marker, 1)


@pytest.mark.skipif(not HAS_RLIMIT, reason="no resource module on this platform")
def test_address_space_limit_stops_a_big_allocation_before_the_text_is_read():
    status, payload = call("x", worker=_with("bytearray(300 << 20)"))
    assert status == 502 and payload["error"] == "bad_worker_reply"


@pytest.mark.skipif(not HAS_RLIMIT, reason="no resource module on this platform")
def test_cpu_limit_ends_a_busy_worker_before_the_wall_time():
    import time

    start = time.monotonic()
    status, _payload = call("x", worker=_with("while True: pass"), wall=20.0)
    assert status == 502 and time.monotonic() - start < 10


# ---------------------------------------------------------------- deadline, output cap and nesting


def _spy_popen(monkeypatch):
    import subprocess

    made = []
    real = subprocess.Popen

    def spy(*args, **kwargs):
        proc = real(*args, **kwargs)
        made.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", spy)
    return made


def test_a_worker_that_never_drains_a_full_stdin_pipe_is_killed_and_frees_the_slot(monkeypatch):
    import time

    made = _spy_popen(monkeypatch)
    slots = threading.BoundedSemaphore(1)
    # 8,000 astral characters are about 32 KiB of UTF-8 (within the text budget) but 96 KiB once the worker
    # request is ASCII-escaped, which is more than a pipe holds on Windows or Linux.
    big = "\n".join(["\U0001F600" * 500] * 16)  # 8,000 characters in lines of 2,000 bytes
    assert len(json.dumps({"text": big}, ensure_ascii=True)) > 70000
    start = time.monotonic()
    raw = json.dumps({"requirements": big}, ensure_ascii=False).encode("utf-8")  # 32 KiB, raw UTF-8
    reply = specmap.handle(raw, slots=slots, worker="import time\ntime.sleep(60)", wall=0.5)
    assert reply.status == 504 and time.monotonic() - start < 10
    assert made and all(proc.poll() is not None for proc in made)  # killed and reaped
    assert slots.acquire(blocking=False)  # the slot came back: the next request is not refused
    slots.release()
    assert specmap.handle(body(NATIVE), slots=slots, wall=WALL).status == 200


def test_output_over_the_cap_kills_the_worker_and_is_not_buffered_past_the_cap(monkeypatch):
    import time

    made = _spy_popen(monkeypatch)
    flood = "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n    sys.stdout.flush()\n"
    slots = threading.BoundedSemaphore(1)
    start = time.monotonic()
    reply = specmap.handle(body("x"), slots=slots, worker=flood, wall=20.0)
    assert reply.status == 502 and json.loads(reply.body)["error"] == "bad_worker_reply"
    assert time.monotonic() - start < 15  # stopped by the cap, not by the wall time
    assert made and all(proc.poll() is not None for proc in made)
    assert slots.acquire(blocking=False)


def test_the_reader_never_holds_more_than_the_cap_plus_one_byte():
    import subprocess
    import sys

    proc = subprocess.Popen([sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('x' * 65536)"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, bufsize=0)
    try:
        data = specmap._read_capped(proc.stdout, specmap.MAX_OUTPUT_BYTES)
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()
    assert len(data) == specmap.MAX_OUTPUT_BYTES + 1


def test_deep_nesting_is_refused_before_any_json_decoding(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("json.loads was called on a body that was not bounded first")

    deep = b'{"requirements":' + b"[" * 30000 + b"]" * 30000 + b"}"
    assert len(deep) < specmap.MAX_BODY_BYTES
    monkeypatch.setattr(json, "loads", refuse)
    with pytest.raises(specmap.SpecMapError) as exc:
        specmap.validate_body(deep)
    assert exc.value.status == 400
    assert specmap.handle(deep).status == 400

# ---------------------------------------------------------------- round 2


@pytest.mark.parametrize("what", ["event", "thread"])
def test_setup_failure_after_spawn_kills_and_reaps_the_worker_and_frees_the_slot(monkeypatch, what):
    import types

    made = _spy_popen(monkeypatch)

    def boom(*_args, **_kwargs):
        raise RuntimeError("setup failed")

    fake = types.SimpleNamespace(Event=boom if what == "event" else threading.Event,
                                 Thread=boom if what == "thread" else threading.Thread,
                                 BoundedSemaphore=threading.BoundedSemaphore)
    monkeypatch.setattr(specmap, "threading", fake)
    slots = threading.BoundedSemaphore(1)
    reply = specmap.handle(body("x"), slots=slots, worker="import time\ntime.sleep(60)", wall=WALL)
    assert reply.status == 502
    assert made and all(proc.poll() is not None for proc in made)  # killed and reaped
    assert slots.acquire(blocking=False)
    slots.release()


def _reply_worker(reply_json):
    return "print(%r)" % reply_json


def _promise(ordinal="1", start="1", end="1"):
    return ('{"ok":true,"promises":[{"ordinal":%s,"id":"a","source_line":%s,"end_line":%s}],'
            '"warnings":[],"gates":[]}' % (ordinal, start, end))


@pytest.mark.parametrize("reply_json", [
    _promise(ordinal="true"),
    _promise(ordinal="1.0"),
    _promise(start="2", end="2"),
    _promise(end="2"),
    '{"ok":true,"promises":[],"warnings":[{"message":"m","lines":[2]}],"gates":[]}',
])
def test_malformed_worker_replies_with_bad_ordinals_or_lines_are_502(reply_json):
    status, payload = call("x", worker=_reply_worker(reply_json))
    assert status == 502 and payload["error"] == "bad_worker_reply"


def test_a_valid_worker_reply_within_the_document_is_200():
    reply = _promise() [:-len('"warnings":[],"gates":[]}')] + \
        '"warnings":[{"message":"m","lines":[1]}],"gates":[]}'
    status, payload = call("x", worker=_reply_worker(reply))
    assert status == 200 and payload["promises"][0]["ordinal"] == 1


def test_memory_error_right_after_spawn_kills_and_reaps_the_worker_and_frees_the_slot(monkeypatch):
    made = _spy_popen(monkeypatch)

    def boom(*_args, **_kwargs):
        raise MemoryError

    monkeypatch.setattr(specmap, "_supervise", boom)
    slots = threading.BoundedSemaphore(1)
    reply = specmap.handle(body("x"), slots=slots, worker="import time\ntime.sleep(60)", wall=WALL)
    assert reply.status == 502
    assert reply.body == specmap._error(502).body
    assert made and all(proc.poll() is not None for proc in made)  # killed and reaped
    assert slots.acquire(blocking=False)
    slots.release()
