"""The service with a fake runner (task 2.4; requirements 3.4, 7 and 8): limits, 503, timeouts,
the shape of the answer and the content of the log. The server runs on a free loopback port."""

from __future__ import annotations

import http.client
import json
import logging
import threading
import time

import pytest

from livedrill import config
from livedrill.runner import Outcome
from livedrill.service import Gate, Service, check_host, make_server

GOOD_LINE = json.dumps({
    "ok": True, "layers": {"landlock": "applied, ABI 3, 12 rules", "seccomp": "applied, x86_64"},
    "gates": [
        {"id": "before", "name": "Tests before", "verdict": "ESCAPED", "reason": "", "failing": [], "first_error": "",
         "selected": 28, "executed": 28, "exit_code": 0, "seconds": 0.7},
        {"id": "after", "name": "Tests after", "verdict": "CAUGHT", "reason": "",
         "failing": ["skeleton/tests/test_parser.py::test_x"], "first_error": "assert 1 == 2\n/tmp/w/after/skeleton/x.py:3",
         "selected": 42, "executed": 42, "exit_code": 1, "seconds": 0.9},
    ],
}).encode("utf-8") + b"\n"


class FakeRunner:
    def __init__(self, outcome: Outcome | None = None, delay: threading.Event | None = None, boom: bool = False) -> None:
        self.outcome = outcome or Outcome(data=GOOD_LINE)
        self.delay = delay
        self.boom = boom
        self.calls: list[bytes] = []
        self.started = threading.Semaphore(0)
        self._lock = threading.Lock()

    def run(self, parser_bytes: bytes) -> Outcome:
        with self._lock:
            self.calls.append(parser_bytes)
        self.started.release()
        if self.delay is not None:
            self.delay.wait(30)
        if self.boom:
            raise RuntimeError("secret detail /home/someone/x")
        return self.outcome


@pytest.fixture
def start(pin):
    servers = []

    def make(runner, gate: Gate | None = None):
        service = Service(pin, runner, gate, fatal=lambda: None)  # never the real os._exit
        server = make_server(service, 0)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
        thread.start()
        servers.append((server, thread))
        return server.server_address[1], service

    yield make
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(5)


def call(port: int, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    hdrs = {"Content-Type": "application/json"} if method == "POST" else {}
    hdrs.update(headers or {})
    conn.request(method, path, body=body, headers=hdrs)
    response = conn.getresponse()
    raw = response.read()
    out = (response.status, dict(response.getheaders()), json.loads(raw) if raw else None)
    conn.close()
    return out


def drill_body(pin, promise: str = "AC-2", edit: bool = True) -> bytes:
    text = pin.function_texts[pin.functions[promise]]
    if edit and promise == "AC-2":
        text = text.replace("label or number", "number")
    return json.dumps({"promise": promise, "source": text}).encode("utf-8")


# --- routes and headers -----------------------------------------------------------------------

def test_health(start) -> None:
    port, _ = start(FakeRunner())
    status, headers, data = call(port, "GET", "/api/health")
    assert (status, data) == (200, {"ok": True})
    assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"


def test_the_other_paths_and_methods(start) -> None:
    port, _ = start(FakeRunner())
    assert call(port, "GET", "/")[0] == 404
    assert call(port, "GET", "/api/other")[0] == 404
    assert call(port, "POST", "/api/other", b"{}")[0] == 404
    assert call(port, "GET", "/api/drill")[0] == 405
    assert call(port, "POST", "/api/health", b"{}")[0] == 405
    for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
        status, headers, data = call(port, method, "/api/drill", b"{}")
        assert status == 405 and data["error"] == config.MESSAGES["bad_method"]
        assert not any(k.lower().startswith("access-control") for k in headers)


def test_no_cors_header_and_fixed_security_headers_everywhere(start, pin) -> None:
    port, _ = start(FakeRunner())
    for status, headers, _ in (call(port, "GET", "/api/health"), call(port, "POST", "/api/drill", drill_body(pin)),
                               call(port, "GET", "/nope"), call(port, "POST", "/api/drill", b"{}")):
        assert headers["Cache-Control"] == "no-store" and headers["X-Content-Type-Options"] == "nosniff"
        assert not any(k.lower().startswith("access-control") for k in headers)
        assert headers["Content-Type"].startswith("application/json")
        assert "Python" not in headers.get("Server", "")


def test_a_cross_origin_post_gets_no_permission(start, pin) -> None:
    port, _ = start(FakeRunner())
    status, headers, _ = call(port, "OPTIONS", "/api/drill", None, {"Origin": "https://evil.example",
                                                                  "Access-Control-Request-Method": "POST"})
    assert status == 405 and "Access-Control-Allow-Origin" not in headers


def test_the_content_type_must_be_json(start, pin) -> None:
    port, _ = start(FakeRunner())
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "application/jsonx", "multipart/form-data"):
        assert call(port, "POST", "/api/drill", drill_body(pin), {"Content-Type": ctype})[0] == 415
    assert call(port, "POST", "/api/drill", drill_body(pin), {"Content-Type": "application/json; charset=utf-8"})[0] == 200
    assert call(port, "POST", "/api/drill", drill_body(pin), {"Content-Type": "Application/JSON"})[0] == 200


def test_oversize_bodies_are_413_without_reading_them(start) -> None:
    port, _ = start(FakeRunner())
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", "/api/drill")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Content-Length", "20000")
    conn.endheaders()
    conn.send(b"{" * 10)  # the rest is never sent: the answer must not wait for it
    response = conn.getresponse()
    assert response.status == 413 and json.loads(response.read())["error"] == config.MESSAGES["too_large"]
    conn.close()


def test_length_rules(start) -> None:
    port, _ = start(FakeRunner())
    status, _, data = call(port, "POST", "/api/drill", b"", {"Content-Length": "0"})
    assert status == 400 and data["error"] == config.MESSAGES["bad_json"]
    for value in ("-1", "abc", "1e3", "99999999999"):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.putrequest("POST", "/api/drill")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", value)
        conn.endheaders()
        assert conn.getresponse().status in (400, 413)
        conn.close()


def test_a_non_ascii_digit_length_is_refused(start) -> None:
    import socket

    port, _ = start(FakeRunner())
    conn = socket.create_connection(("127.0.0.1", port), timeout=10)
    conn.sendall("POST /api/drill HTTP/1.0\r\nContent-Type: application/json\r\nContent-Length: \u0661\u0662\r\n\r\n{}".encode("utf-8"))
    assert conn.recv(100).startswith(b"HTTP/1.0 400")
    conn.close()


def test_a_chunked_body_is_refused(start) -> None:
    port, _ = start(FakeRunner())
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", "/api/drill")
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Transfer-Encoding", "chunked")
    conn.endheaders()
    conn.send(b"2\r\n{}\r\n0\r\n\r\n")
    assert conn.getresponse().status == 400
    conn.close()


def test_a_missing_length_is_411(start) -> None:
    port, _ = start(FakeRunner())
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.putrequest("POST", "/api/drill")
    conn.putheader("Content-Type", "application/json")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()


def test_a_rejection_starts_no_container(start, pin) -> None:
    runner = FakeRunner()
    port, _ = start(runner)
    for raw in (b"{}", b"nope", json.dumps({"promise": "AC-9", "source": "x"}).encode(),
                json.dumps({"promise": "AC-2", "source": "import os\n"}).encode()):
        assert call(port, "POST", "/api/drill", raw)[0] == 400
    assert runner.calls == []


# --- the answer ---------------------------------------------------------------------------------

def test_the_result_shape(start, pin) -> None:
    runner = FakeRunner()
    port, _ = start(runner)
    status, _, data = call(port, "POST", "/api/drill", drill_body(pin))
    assert status == 200
    assert set(data) == {"ok", "promise", "function", "label", "seconds", "layers", "gates"}  # no diff: the page builds it
    assert data["ok"] is True and data["promise"] == "AC-2" and data["function"] == "_legacy_id"
    assert data["label"] == "Live run, not a committed record"
    assert data["layers"] == {"landlock": "applied, ABI 3, 12 rules", "seccomp": "applied, x86_64"}
    assert [g["id"] for g in data["gates"]] == ["before", "after"]
    assert [g["name"] for g in data["gates"]] == ["Tests before", "Tests after"]
    assert [g["verdict"] for g in data["gates"]] == ["ESCAPED", "CAUGHT"]
    assert set(data["gates"][0]) == {"id", "name", "verdict", "reason", "failing", "first_error", "selected", "executed",
                                     "exit_code", "seconds"}
    assert data["gates"][1]["failing"] == ["skeleton/tests/test_parser.py::test_x"]
    assert data["gates"][1]["first_error"] == "The test failed on this submission."
    # the container got the whole new file, built by the server, on its standard input
    assert len(runner.calls) == 1 and b"return number" in runner.calls[0]
    assert runner.calls[0].decode("utf-8") == validate_text(pin)


def validate_text(pin) -> str:
    from livedrill.validator import validate

    return validate(drill_body(pin), pin).parser_text


def test_a_runner_timeout_is_did_not_run_with_the_reason(start, pin) -> None:
    port, _ = start(FakeRunner(Outcome(reason="timeout")))
    status, _, data = call(port, "POST", "/api/drill", drill_body(pin))
    assert status == 200
    assert [g["verdict"] for g in data["gates"]] == ["DID_NOT_RUN", "DID_NOT_RUN"]
    assert [g["reason"] for g in data["gates"]] == ["timeout", "timeout"]


def test_output_too_large_is_did_not_run(start, pin) -> None:
    port, _ = start(FakeRunner(Outcome(reason="output too large")))
    _, _, data = call(port, "POST", "/api/drill", drill_body(pin))
    assert [g["reason"] for g in data["gates"]] == ["output too large"] * 2


@pytest.mark.parametrize("line", [b"", b"not json\n", b"{}\n", b'{"ok": true}\n', GOOD_LINE + GOOD_LINE,
                                  GOOD_LINE.rstrip(b"\n"), b'{"ok":false,"error":"x"}\n',
                                  GOOD_LINE.replace(b'"CAUGHT"', b'"MAYBE"'),
                                  GOOD_LINE.replace(b'"Tests before"', b'"Other"')])
def test_a_bad_container_line_is_502_with_a_fixed_message(start, pin, line: bytes) -> None:
    port, _ = start(FakeRunner(Outcome(data=line)))
    status, _, data = call(port, "POST", "/api/drill", drill_body(pin))
    assert status == 502 and data == {"ok": False, "error": config.MESSAGES["failed"]}


# --- the queue ------------------------------------------------------------------------------------

def test_the_gate_limits_are_2_running_and_8_waiting() -> None:
    assert (config.MAX_RUNNING, config.MAX_WAITING) == (2, 8)
    gate = Gate()
    assert gate.enter() and gate.enter()
    results: list[bool] = []
    hold = threading.Event()

    def worker() -> None:
        entered = gate.enter()
        results.append(entered)
        if entered:
            hold.wait(30)
            gate.leave()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 5
    while gate.counts()[1] < 8 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert gate.counts() == (2, 8)
    assert gate.enter() is False  # the 11th request: both limits are full
    gate.leave()
    gate.leave()
    hold.set()
    for t in threads:
        t.join(10)
    assert results == [True] * 8
    assert gate.counts() == (0, 0)

def test_the_gate_gives_up_after_the_queue_wait() -> None:
    gate = Gate(running=1, waiting=2, wait_seconds=0.2)
    assert gate.enter()
    started = time.monotonic()
    assert gate.enter() is False
    assert 0.15 <= time.monotonic() - started < 3
    assert gate.counts() == (1, 0)


def test_the_eleventh_request_is_503_with_a_retry_after(start, pin) -> None:
    release = threading.Event()
    runner = FakeRunner(delay=release)
    port, service = start(runner, Gate(running=2, waiting=8, wait_seconds=30))
    results: list[tuple[int, dict, dict]] = []

    def one() -> None:
        results.append(call(port, "POST", "/api/drill", drill_body(pin)))

    threads = [threading.Thread(target=one) for _ in range(10)]
    deadline = time.monotonic() + 15
    for n, t in enumerate(threads, 1):  # one at a time: never two in validation at once
        t.start()
        while time.monotonic() < deadline and sum(service.gate.counts()) != n:
            time.sleep(0.01)
    while time.monotonic() < deadline and service.gate.counts() != (2, 8):
        time.sleep(0.02)
    assert service.gate.counts() == (2, 8)
    status, headers, data = call(port, "POST", "/api/drill", drill_body(pin))
    assert status == 503 and data == {"ok": False, "error": config.MESSAGES["busy"]}
    assert headers["Retry-After"] == str(config.RETRY_AFTER_SECONDS)
    release.set()
    for t in threads:
        t.join(30)
    assert [r[0] for r in results].count(200) == 10
    assert len(runner.calls) == 10  # the 503 started no container


def test_at_most_two_runs_at_once(start, pin) -> None:
    state = {"now": 0, "peak": 0}
    lock = threading.Lock()

    class Counting(FakeRunner):
        def run(self, parser_bytes: bytes) -> Outcome:
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
            try:
                time.sleep(0.15)
                return self.outcome
            finally:
                with lock:
                    state["now"] -= 1

    port, _ = start(Counting(), Gate(2, 8, 30))
    threads = [threading.Thread(target=lambda: call(port, "POST", "/api/drill", drill_body(pin))) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert state["peak"] == 2


# --- the log and storage --------------------------------------------------------------------------

def test_the_log_line_holds_only_time_promise_verdicts_duration_and_bytes(start, pin, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "SECRETMARK_" + "x" * 12
    text = pin.function_texts["_legacy_id"].replace("label or number", f"number  # {secret}")
    raw = json.dumps({"promise": "AC-2", "source": text}).encode("utf-8")
    port, _ = start(FakeRunner())
    status, *_ = call(port, "POST", "/api/drill", raw, {"X-Forwarded-For": "203.0.113.77", "User-Agent": "UA-MARK"})
    assert status == 200
    records = [r for r in caplog.records if r.name == "livedrill"]
    assert len(records) == 1
    line = records[0].getMessage()
    assert line == f"run promise=AC-2 verdicts=ESCAPED,CAUGHT seconds={line.split('seconds=')[1].split(' ')[0]} bytes={len(text.encode())}"
    everything = " ".join(r.getMessage() for r in caplog.records) + caplog.text
    for forbidden in (secret, "127.0.0.1", "203.0.113.77", "UA-MARK", "label or number", "def _legacy_id", "return"):
        assert forbidden not in everything
    assert len(caplog.records) == 1  # nothing else (access log, errors) is written


def test_a_rejected_request_logs_nothing(start, pin, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    port, _ = start(FakeRunner())
    call(port, "POST", "/api/drill", b'{"promise": "AC-2", "source": "SECRETMARK_zzz"}')
    assert "SECRETMARK" not in caplog.text and "SECRETMARK" not in " ".join(r.getMessage() for r in caplog.records)


def test_a_503_and_a_502_log_one_line_without_the_source(start, pin, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    port, _ = start(FakeRunner(Outcome(data=b"garbage\n")))
    assert call(port, "POST", "/api/drill", drill_body(pin))[0] == 502
    lines = [r.getMessage() for r in caplog.records if r.name == "livedrill"]
    assert len(lines) == 1 and lines[0].startswith("run promise=AC-2 verdicts=error seconds=")
    assert "return" not in lines[0]


def test_the_service_keeps_no_state_of_a_request() -> None:
    import inspect

    from livedrill import service

    text = inspect.getsource(service)
    for banned in ("open(", "sqlite", "pickle", "shelve", "write_text", "write_bytes", "os.environ"):
        assert banned not in text, banned


# --- binding ----------------------------------------------------------------------------------------

def test_only_loopback_can_be_bound(pin) -> None:
    for host in ("0.0.0.0", "", "::", "localhost", "192.168.1.5", "::1", "127.0.0.2"):
        with pytest.raises(ValueError):
            check_host(host)
        with pytest.raises(ValueError):
            make_server(Service(pin, FakeRunner()), 0, host)
    assert check_host("127.0.0.1") == "127.0.0.1"
    assert (config.HOST, config.PORT) == ("127.0.0.1", 8787)


def test_the_main_module_has_no_host_option() -> None:
    import inspect

    from livedrill import __main__ as entry

    assert "--host" not in inspect.getsource(entry).replace("There is no ``--host`` option", "")


def test_the_server_really_listens_on_loopback(start) -> None:
    port, _ = start(FakeRunner())
    import socket

    conn = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn.close()


# --- no visitor content leaves (fix round R1, item 2) ------------------------------------------

CANARY = "SRCCANARY9e41"


def _canary_body(pin) -> bytes:
    text = pin.function_texts["_legacy_id"].replace("return label or number", "return label or number  # " + CANARY)
    return json.dumps({"promise": "AC-2", "source": text}).encode("utf-8")


def _raw(port: int, method: str, path: str, body: bytes | None, headers: dict) -> bytes:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    raw = "".join(f"{k}: {v}\n" for k, v in response.getheaders()).encode("utf-8") + response.read()
    conn.close()
    return raw


@pytest.mark.parametrize("case", ["success", "rejection", "too_large", "busy", "upstream"])
def test_no_canary_in_any_response_or_log(start, pin, caplog, case: str) -> None:
    caplog.set_level(logging.DEBUG)
    headers = {"Content-Type": "application/json", "X-Canary": "HDR" + CANARY, "User-Agent": "UA" + CANARY}
    hostile_line = json.dumps({"ok": True, "layers": {"landlock": "a", "seccomp": "b"}, "gates": [
        {"id": gid, "name": name, "verdict": "CAUGHT", "reason": CANARY + " /home/someone/p.py rrdrill-" + "d" * 32,
         "failing": ["skeleton/tests/test_parser.py::test_x"], "first_error": "assert '" + CANARY + "'",
         "selected": 28, "executed": 28, "exit_code": 1, "seconds": 1.0} for gid, name in config.GATES]}).encode() + b"\n"
    runner = FakeRunner(Outcome(data=hostile_line))
    gate = Gate(running=0, waiting=0) if case == "busy" else None
    if case == "upstream":
        runner = FakeRunner(boom=True)
    port, _ = start(runner, gate)
    body = _canary_body(pin)
    if case == "rejection":
        body = json.dumps({"promise": "AC-2", "source": "import os  # " + CANARY + "\n"}).encode()
    if case == "too_large":
        body = (CANARY * 2000).encode()
    raw = _raw(port, "POST", "/api/drill?q=" + CANARY, body, headers)
    assert CANARY.encode() not in raw
    assert b"/home/" not in raw and b"rrdrill-dddd" not in raw and b"127.0.0.1" not in raw
    assert CANARY not in caplog.text and "127.0.0.1" not in caplog.text

# --- an uncertain cleanup (fix round R1, item 3) ----------------------------------------------

def test_an_uncertain_cleanup_closes_admission_and_ends_the_service(start, pin) -> None:
    from livedrill.runner import CleanupUncertain

    class Uncertain(FakeRunner):
        def run(self, parser_bytes: bytes) -> Outcome:
            super().run(parser_bytes)
            raise CleanupUncertain("x")

    ended: list[bool] = []
    runner = Uncertain()
    gate = Gate()
    service = Service(pin, runner, gate, fatal=lambda: ended.append(True))
    status, answer, _ = service.drill(drill_body(pin))
    assert status == 503 and ended == [True] and service.closed.is_set()
    assert gate.counts() == (1, 0)  # the slot stays taken
    for _ in range(3):
        assert service.drill(drill_body(pin))[0] == 503
    assert len(runner.calls) == 1  # no other worker starts


def test_main_refuses_to_bind_when_recovery_is_not_confirmed(monkeypatch, tmp_path, ctx_dir) -> None:
    from livedrill import __main__ as entry
    from livedrill import runner as runner_module

    monkeypatch.setattr(runner_module.DockerRunner, "recover", lambda self: False)
    monkeypatch.setattr(entry, "on_tmpfs", lambda path: True)
    monkeypatch.setattr(entry, "serve", lambda *a, **k: pytest.fail("must not bind"))
    code = entry.main(["--context", str(ctx_dir), "--slots", str(tmp_path / "slots.json"), "--scratch", str(tmp_path)])
    assert code == 3


def test_main_needs_a_tmpfs_scratch_before_binding(monkeypatch, tmp_path, ctx_dir) -> None:
    from livedrill import __main__ as entry

    monkeypatch.setattr(entry, "serve", lambda *a, **k: pytest.fail("must not bind"))
    base = ["--context", str(ctx_dir), "--slots", str(tmp_path / "slots.json")]
    with pytest.raises(SystemExit):
        entry.main(base)  # --scratch is required
    assert entry.main(base + ["--scratch", str(tmp_path)]) == 2  # a disk-backed or unverifiable folder
    assert entry.main(base + ["--scratch", str(tmp_path / "missing")]) == 2

# --- bounded validation (fix round R1, item 4) ------------------------------------------------

def test_at_most_two_validations_at_once_and_the_permits_recover(pin, monkeypatch) -> None:
    from livedrill import service as service_module
    from livedrill.validator import Rejected

    real = service_module.validate
    entered: list[int] = []
    hold = threading.Event()
    inside = threading.Semaphore(0)

    def slow(body, p):
        entered.append(1)
        inside.release()
        hold.wait(30)
        raise Rejected(400, "bad_json")

    monkeypatch.setattr(service_module, "validate", slow)
    service = Service(pin, FakeRunner())
    threads = [threading.Thread(target=service.drill, args=(b"{}",), daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    assert inside.acquire(timeout=10) and inside.acquire(timeout=10)
    status, _, extra = service.drill(b"{}")
    assert status == 503 and extra == {"Retry-After": str(config.RETRY_AFTER_SECONDS)}
    assert len(entered) == 2  # the third request never entered validate
    hold.set()
    for thread in threads:
        thread.join(10)
    monkeypatch.setattr(service_module, "validate", real)
    for _ in range(3):  # the permits came back after the rejections
        assert service.drill(b"{}")[0] == 400
    assert service.drill(drill_body(pin))[0] == 200

def test_an_unexpected_runner_exception_closes_admission_and_ends_the_service(pin) -> None:
    ended: list[bool] = []
    gate = Gate()
    runner = FakeRunner(boom=True)
    service = Service(pin, runner, gate, fatal=lambda: ended.append(True))
    assert service.drill(drill_body(pin))[0] == 503
    assert ended == [True] and service.closed.is_set() and gate.counts() == (1, 0)
    assert service.drill(drill_body(pin))[0] == 503 and len(runner.calls) == 1


# --- AST warnings stay out of stderr (fix round R2, item 4) -----------------------------------

_CHILD = r"""
import http.client, json, sys, threading
from livedrill.pin import load_pin
from livedrill.runner import Outcome
from livedrill.service import Service, make_server

class Quick:
    def run(self, parser_bytes):
        return Outcome(reason="timeout")

pin = load_pin(sys.argv[1])
text = pin.function_texts[pin.functions["AC-2"]].replace("label or number", "'\\777' and number")
body = json.dumps({"promise": "AC-2", "source": text}).encode("utf-8")
server = make_server(Service(pin, Quick(), fatal=lambda: None), 0)
threading.Thread(target=server.serve_forever, daemon=True).start()
conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
conn.request("POST", "/api/drill", body=body, headers={"Content-Type": "application/json"})
answer = conn.getresponse()
sys.stdout.write(str(answer.status) + " " + answer.read().decode("utf-8"))
server.shutdown()
"""


def test_a_visitor_ast_warning_never_reaches_raw_stderr(ctx_dir) -> None:
    import os
    import subprocess
    import sys

    token = "\\777"
    control = subprocess.run([sys.executable, "-c", "import ast; ast.parse(\"x = '\\\\777'\")"], capture_output=True,
                             encoding="utf-8", errors="replace", check=False)
    assert token in control.stderr  # the control parse emits the exact token
    env = {**os.environ, "PYTHONWARNINGS": "default"}
    done = subprocess.run([sys.executable, "-c", _CHILD, str(ctx_dir)], capture_output=True, encoding="utf-8",
                          errors="replace", check=False, env=env, timeout=120)
    assert done.stdout.startswith("200 "), (done.stdout, done.stderr[-500:])
    assert token not in done.stderr and token not in done.stdout