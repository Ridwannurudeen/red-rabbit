"""Unit tests of ``livedrill.redactioncheck``: wire, limits, the limited worker, refusal (spec live-redaction-check)."""

from __future__ import annotations

import json
import re
import threading
import time

import pytest

import rcsupport  # noqa: F401
from livedrill import redactioncheck as rc

WALL = 30.0  # a loaded machine may start a Python process slowly; the timeout tests set their own
TEXT = "Contact support@fixture.invalid about /home/x/y.py; credits used: 7; see README.md"


def body(text, profile="site-report") -> bytes:
    return json.dumps({"profile": profile, "text": text}).encode("utf-8")


def call(text, profile="site-report", **kw):
    reply = rc.handle(body(text, profile), wall=kw.pop("wall", WALL), **kw)
    return reply.status, json.loads(reply.body)


# ---------------------------------------------------------------- the worker equals the engines (real subprocess)


@pytest.mark.parametrize("profile", rc.PROFILES)
def test_worker_answer_equals_the_in_process_check(profile):
    status, payload = call(TEXT, profile)
    assert status == 200
    assert payload == rc.run_check(profile, TEXT)
    assert set(payload) == {"ok", "profile_version", "publishable", "output", "findings", "changes"}


def test_reply_headers_and_json_shape():
    reply = rc.handle(body(TEXT), wall=WALL)
    headers = dict(reply.headers)
    assert reply.status == 200 and headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["Content-Type"].startswith("application/json")
    assert re.fullmatch(r"[\x20-\x7e]*", reply.body.decode("ascii"))


def test_the_empty_text_is_a_publishable_empty_output_with_no_change():
    for profile in rc.PROFILES:
        status, payload = call("", profile)
        assert status == 200 and payload["publishable"] is True and payload["output"] == "" and payload["changes"] == []


def test_a_verifier_refusal_is_http_200_with_null_output_and_one_refusal_change():
    status, payload = call("the fixture-private-value leaked")
    assert status == 200 and payload["ok"] is True and payload["publishable"] is False and payload["output"] is None
    assert payload["findings"] == ["private value"]
    assert payload["changes"] == [{"kind": "refusal", "source_range": [0, 32], "output_range": None}]
    status, payload = call("Lovelacename:", "shift-claim")
    assert status == 200 and payload["output"] is None and payload["findings"] == ["secret"]


def test_ranges_are_code_points_of_the_submission():
    text = "\U0001F600 \U0001F600 a@b.example"
    status, payload = call(text)
    assert status == 200
    assert [c["kind"] for c in payload["changes"]] == ["redacted", "redacted", "email"]
    change = payload["changes"][-1]
    assert change["source_range"] == [4, 15] and text[4:15] == "a@b.example"
    assert payload["output"][change["output_range"][0]:change["output_range"][1]] == "<email>"


# ---------------------------------------------------------------- validation (no process)


@pytest.mark.parametrize("raw", [
    b"", b"[]", b"{}", b'{"profile":"site-report"}', b'{"text":"a"}', b'{"profile":1,"text":"a"}',
    b'{"profile":"site-report","text":1}', b'{"profile":"nope","text":"a"}', b'{"profile":"site-report","text":"a","x":1}',
    b'{"profile":"site-report","profile":"shift-text","text":"a"}', b"\xff\xfe", b'{"profile":"site-report","text":"\\ud800"}',
    b"[" * 5000, b'{"profile":"site-report","text":NaN}', b'{"profile":"site-report","text":"a"} x',
    b'{"profile":["site-report"],"text":"a"}', b'{"profile":"SITE-REPORT","text":"a"}',
])
def test_malformed_bodies_are_400(raw):
    with pytest.raises(rc.RedactionCheckError) as exc:
        rc.validate_body(raw)
    assert exc.value.status == 400


def test_budgets_are_refused_whole_before_any_process():
    ok = rc.validate_body
    with pytest.raises(rc.RedactionCheckError) as e:
        ok(b" " * (rc.MAX_BODY_BYTES + 1))
    assert e.value.status == 413
    for text in ("x" * (rc.MAX_TEXT_BYTES + 1), "\n" * rc.MAX_LINES, "y" * (rc.MAX_LINE_BYTES + 1),
                 "\u00e9" * (rc.MAX_LINE_BYTES // 2 + 1), "\r" * rc.MAX_LINES, "a\n" * rc.MAX_LINES):
        with pytest.raises(rc.RedactionCheckError) as e:
            ok(body(text))
        assert e.value.status == 422, text[:5]
    assert ok(body("\n" * (rc.MAX_LINES - 1))) == ("site-report", "\n" * (rc.MAX_LINES - 1))
    assert ok(body("y" * rc.MAX_LINE_BYTES))[1] == "y" * rc.MAX_LINE_BYTES
    assert ok(body("\r\n" * (rc.MAX_LINES - 1)))  # CR LF is one break
    assert ok(body("x\n" * (rc.MAX_LINES - 1)))  # a text inside every budget is accepted


def test_reply_headers_and_fixed_errors_in_process():
    reply = rc.handle(b"nope")
    assert reply.status == 400
    assert dict(reply.headers)["Cache-Control"] == "no-store"
    assert dict(reply.headers)["X-Content-Type-Options"] == "nosniff"
    assert json.loads(reply.body) == {"ok": False, "error": "bad_request", "message": rc.ERRORS[400][1]}


def test_busy_is_503_with_retry_after_and_releases():
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    reply = rc.handle(body("x"), slots=slots)
    assert reply.status == 503 and dict(reply.headers)["Retry-After"] == "2"
    slots.release()
    assert rc.handle(b"{", slots=slots).status == 400
    assert slots.acquire(blocking=False)  # a refused request did not keep the slot


def test_the_slots_can_be_shared_with_another_handler():
    slots = threading.BoundedSemaphore(rc.SLOT_COUNT)
    for _ in range(rc.SLOT_COUNT):
        assert slots.acquire(blocking=False)
    assert rc.handle(body("x"), slots=slots).status == 503  # no waiting queue
    for _ in range(rc.SLOT_COUNT):
        slots.release()
    assert rc.handle(body("x"), slots=slots, wall=WALL).status == 200


def test_the_default_slots_are_two_and_nonwaiting():
    assert rc.SLOT_COUNT == 2 and rc.SLOTS._value == 2


# ---------------------------------------------------------------- result budgets


def test_more_than_1024_changes_are_422_for_the_whole_result_and_1024_are_200():
    def words(n):
        return "\n".join(" ".join(["zq"] * 128) for _ in range(n // 128)) + "\n" + " ".join(["zq"] * (n % 128))

    status, payload = call(words(rc.MAX_CHANGES))
    assert status == 200 and len(payload["changes"]) == rc.MAX_CHANGES
    status, payload = call(words(rc.MAX_CHANGES + 1))
    assert status == 422 and payload["error"] == "over_limit" and "changes" not in payload and "output" not in payload


def test_a_worker_that_reports_an_output_over_the_budget_is_422():
    status, payload = call("x", worker='print(\'{"ok":false,"over":"output"}\')')
    assert status == 422 and payload["error"] == "over_limit"


# ---------------------------------------------------------------- faults of the worker


def test_timeout_is_504_and_the_next_request_recovers():
    status, payload = call(TEXT, worker="while True: pass", wall=0.5)
    assert status == 504 and payload["error"] == "timeout"
    status, payload = call(TEXT, "shift-claim")
    assert status == 200


@pytest.mark.parametrize("code", [
    "print('not json')", "import sys; sys.exit(3)", "print('{\"ok\":true}')", "print('[]')", "print('x' * 200000)",
    "raise SystemExit", "print('{\"ok\":false,\"over\":\"x\"}')", "print('{\"ok\":true,\"ok\":true}')",
    "print('[' * 5000)", "print('NaN')",
])
def test_invalid_worker_replies_are_502(code):
    status, payload = call("x", worker=code)
    assert status == 502 and payload["error"] == "bad_worker_reply"


def _reply(**fields):
    base = {"ok": True, "profile_version": rc.FIXTURE_VERSION, "publishable": True, "output": "abc", "findings": [], "changes": []}
    base.update(fields)
    return "import json;print(json.dumps(%r))" % base


def _change(kind="path", source=(0, 1), output=(0, 1)):
    return {"kind": kind, "source_range": list(source), "output_range": None if output is None else list(output)}


@pytest.mark.parametrize("fields", [
    {"publishable": False},  # output present
    {"output": None},  # publishable without output
    {"output": None, "publishable": False, "changes": []},  # a withheld output needs its refusal
    {"output": 5}, {"findings": "x"}, {"findings": ["a" * 41]}, {"findings": ["Secret!"]},
    {"findings": ["secret"]},  # a publishable answer has no finding
    {"changes": [_change(source=(0, 9))]},  # past the submitted text
    {"changes": [_change(source=(1, 1))]},  # an empty source range
    {"changes": [_change(output=(0, 9))]},  # past the output
    {"changes": [_change(), _change()]},  # overlapping
    {"changes": [_change(kind="nope")]}, {"changes": [_change(kind="word")]},  # not a kind of the profile
    {"changes": [_change(source=(True, 1))]}, {"changes": [_change(source=(0.0, 1))]},
    {"changes": [dict(_change(), extra=1)]}, {"changes": [{"kind": "path"}]},
    {"changes": [_change(output=None)]},
    {"changes": [_change(kind="refusal", output=None)]},  # a refusal with a publishable output
    {"extra": 1},
])
def test_malformed_worker_replies_are_502(fields):
    status, payload = call("x", worker=_reply(**fields))
    assert status == 502 and payload["error"] == "bad_worker_reply"


def test_a_well_formed_worker_reply_within_the_document_is_200():
    status, payload = call("x", worker=_reply(changes=[_change()]))
    assert status == 200 and payload["output"] == "abc"


def test_a_refusal_reply_must_be_exactly_one_refusal_without_output():
    reply = _reply(publishable=False, output=None, findings=["secret"], changes=[_change(kind="refusal", output=None)])
    status, payload = call("x", "shift-text", worker=reply)
    assert status == 200 and payload["publishable"] is False
    status, _ = call("x", "shift-text", worker=_reply(publishable=False, output=None, findings=["secret"],
                                                       changes=[_change(kind="refusal", output=None)] * 2))
    assert status == 502


def test_submitted_text_is_never_returned_or_left_in_error_bodies_and_changes_hold_no_text():
    canary = "CANARYzqx7f3a91"
    for profile in rc.PROFILES:
        status, payload = call(f"{canary} /tmp/{canary} {canary}@x.example\n{canary}", profile)
        assert status == 200
        assert canary not in json.dumps(payload["changes"]) and canary not in json.dumps(payload["findings"])
        assert payload["output"] is None or canary not in payload["output"]
    status, payload = call(f"1 {canary}", worker="raise RuntimeError(%r)" % canary)
    assert status == 502 and canary not in json.dumps(payload)
    assert re.fullmatch(r"[\x20-\x7e]*", json.dumps(payload))
    reply = rc.handle(body("\n".join([canary * 5] * 10)), wall=WALL)
    assert reply.status == 200 and canary.encode() not in reply.body


def test_no_request_leaves_a_trace_in_the_log(caplog):
    caplog.set_level(0)
    call("secret-ish zqxvjkwp", "shift-text")
    call("x", worker="raise SystemExit")
    assert [r for r in caplog.records if "zqxvjkwp" in r.getMessage()] == []


def test_the_worker_environment_holds_no_inherited_variable(monkeypatch):
    monkeypatch.setenv("RR_CANARY_ENV", "leak")
    assert "RR_CANARY_ENV" not in rc._environment()
    status, payload = call("x", worker="import os\nprint(os.environ.get('RR_CANARY_ENV', 'none'))")
    assert status == 502 and "leak" not in json.dumps(payload)


# ---------------------------------------------------------------- operating-system limits (POSIX only)

try:
    import resource  # noqa: F401
    HAS_RLIMIT = True
except ImportError:  # Windows: the wall-time kill is the only limit
    HAS_RLIMIT = False


def _with(statement):
    marker = "    raw = sys.stdin"
    assert marker in rc.WORKER
    return rc.WORKER.replace(marker, "    " + statement + "\n" + marker, 1)


@pytest.mark.skipif(not HAS_RLIMIT, reason="no resource module on this platform")
def test_address_space_limit_stops_a_big_allocation_before_the_text_is_read():
    status, payload = call("x", worker=_with("bytearray(300 << 20)"))
    assert status == 502 and payload["error"] == "bad_worker_reply"


@pytest.mark.skipif(not HAS_RLIMIT, reason="no resource module on this platform")
def test_cpu_limit_ends_a_busy_worker_before_the_wall_time():
    start = time.monotonic()
    status, _payload = call("x", worker=_with("while True: pass"), wall=20.0)
    assert status == 502 and time.monotonic() - start < 10


@pytest.mark.skipif(not HAS_RLIMIT, reason="no resource module on this platform")
@pytest.mark.parametrize("profile", rc.PROFILES)
def test_the_real_engines_fit_inside_the_limits_for_a_text_at_every_budget(profile):
    lines = ["Grace Hopper wrote /etc/hosts, a@b.example and 12 credits zqxvjkwp. " * 20 for _ in range(10)]
    text = "\n".join(lines)
    assert len(text.encode("utf-8")) <= rc.MAX_TEXT_BYTES
    status, payload = call(text, profile, wall=rc.WALL_SECONDS * 10)
    assert status in (200, 422), payload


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
    made = _spy_popen(monkeypatch)
    slots = threading.BoundedSemaphore(1)
    # 4,000 astral characters in lines of 1,000 bytes: 16 KiB of UTF-8 (within the text budget) but 48 KiB once
    # the worker request is ASCII-escaped, which is more than a pipe holds on Windows or Linux.
    big = "\n".join(["\U0001F600" * 250] * 16)
    assert len(big.encode("utf-8")) <= rc.MAX_TEXT_BYTES and len(json.dumps({"text": big}, ensure_ascii=True)) > 40000
    start = time.monotonic()
    raw = json.dumps({"profile": "site-report", "text": big}, ensure_ascii=False).encode("utf-8")  # 16 KiB on the wire
    reply = rc.handle(raw, slots=slots, worker="import time\ntime.sleep(60)", wall=0.5)
    assert reply.status == 504 and time.monotonic() - start < 10
    assert made and all(proc.poll() is not None for proc in made)  # killed and reaped
    assert slots.acquire(blocking=False)  # the slot came back: the next request is not refused
    slots.release()
    assert rc.handle(body(TEXT), slots=slots, wall=WALL).status == 200


def test_output_over_the_cap_kills_the_worker_and_is_not_buffered_past_the_cap(monkeypatch):
    made = _spy_popen(monkeypatch)
    flood = "import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n    sys.stdout.flush()\n"
    slots = threading.BoundedSemaphore(1)
    start = time.monotonic()
    reply = rc.handle(body("x"), slots=slots, worker=flood, wall=20.0)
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
        data = rc._read_capped(proc.stdout, rc.MAX_OUTPUT_BYTES)
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()
    assert len(data) == rc.MAX_OUTPUT_BYTES + 1


def test_deep_nesting_is_refused_before_any_json_decoding(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("json.loads was called on a body that was not bounded first")

    deep = b'{"profile":"site-report","text":' + b"[" * 12000 + b"]" * 12000 + b"}"
    assert len(deep) < rc.MAX_BODY_BYTES
    monkeypatch.setattr(json, "loads", refuse)
    with pytest.raises(rc.RedactionCheckError) as exc:
        rc.validate_body(deep)
    assert exc.value.status == 400
    assert rc.handle(deep).status == 400


def test_a_worker_reply_nested_deeper_than_the_schema_is_502_before_decoding(monkeypatch):
    real = json.loads
    decoded = []

    def watch(text, *args, **kwargs):
        decoded.append(text)
        return real(text, *args, **kwargs)

    monkeypatch.setattr(json, "loads", watch)
    status, _payload = call("x", worker="print('[' * 5000 + ']' * 5000)")
    assert status == 502
    assert all(str(text).count("[") < 100 for text in decoded), "the reply was decoded before its depth was bounded"


@pytest.mark.parametrize("what", ["event", "thread"])
def test_setup_failure_after_spawn_kills_and_reaps_the_worker_and_frees_the_slot(monkeypatch, what):
    import types

    made = _spy_popen(monkeypatch)

    def boom(*_args, **_kwargs):
        raise RuntimeError("setup failed")

    fake = types.SimpleNamespace(Event=boom if what == "event" else threading.Event,
                                 Thread=boom if what == "thread" else threading.Thread,
                                 BoundedSemaphore=threading.BoundedSemaphore)
    monkeypatch.setattr(rc, "threading", fake)
    slots = threading.BoundedSemaphore(1)
    reply = rc.handle(body("x"), slots=slots, worker="import time\ntime.sleep(60)", wall=WALL)
    assert reply.status == 502
    assert made and all(proc.poll() is not None for proc in made)  # killed and reaped
    assert slots.acquire(blocking=False)
    slots.release()


def test_a_missing_interpreter_or_graveyard_folder_is_502_not_an_exception(monkeypatch):
    monkeypatch.setattr(rc, "_interpreter", lambda: "no-such-interpreter-here")
    assert rc.handle(body("x")).status == 502
    monkeypatch.undo()
    monkeypatch.setenv("RR_GRAVEYARD_SHIFT_DIR", "no-such-folder-here")
    status, payload = call("x", "shift-claim")
    assert status == 502 and payload["error"] == "bad_worker_reply"


def test_an_unusable_fixture_profile_is_refused_not_answered(monkeypatch):
    from livedrill import redactionfixture

    monkeypatch.setattr(redactionfixture, "FINGERPRINT", "0" * 64)
    with pytest.raises(RuntimeError):
        rc.run_check("shift-claim", "x")
