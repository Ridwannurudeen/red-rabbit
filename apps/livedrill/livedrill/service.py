"""The HTTP service (requirement 7): standard library only, on 127.0.0.1 only.

    POST /api/drill    {"promise": "AC-1", "source": "def ...: ..."}
    GET  /api/health   {"ok": true}

The service validates before it queues, so a flood of invalid requests costs no container. It runs
at most ``MAX_RUNNING`` runs at once and holds at most ``MAX_WAITING`` waiting requests; beyond that
it answers 503. It stores nothing, and no response repeats any part of a submission: the page builds
the diff from what it sent. It logs one line for each run: the time, the promise, the
verdicts, the duration and the number of bytes of the source.
"""

from __future__ import annotations

import json
import logging
import os
import socketserver
import threading
import warnings
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Protocol

from livedrill import config
from livedrill.pin import Pin
from livedrill.runner import CleanupUncertain, Outcome
from livedrill.scrub import BadResult, shape_result, timeout_result
from livedrill.validator import Rejected, Request, validate

LOG = logging.getLogger("livedrill")


class Runner(Protocol):
    def run(self, parser_bytes: bytes) -> Outcome: ...


class Gate:
    """At most ``running`` runs at once and ``waiting`` requests in the queue (requirement 7.3)."""

    def __init__(self, running: int = config.MAX_RUNNING, waiting: int = config.MAX_WAITING,
                 wait_seconds: float = config.QUEUE_WAIT_SECONDS) -> None:
        self._max_running, self._max_waiting, self._wait = running, waiting, wait_seconds
        self._running = 0
        self._waiting = 0
        self._cond = threading.Condition()

    def enter(self) -> bool:
        """Take a slot, waiting in the queue if need be. False when the queue is full or the wait ran out."""
        with self._cond:
            if self._running < self._max_running and self._waiting == 0:
                self._running += 1
                return True
            if self._waiting >= self._max_waiting:
                return False
            self._waiting += 1
            deadline = time.monotonic() + self._wait
            try:
                while self._running >= self._max_running:
                    left = deadline - time.monotonic()
                    if left <= 0 or not self._cond.wait(timeout=left):
                        if self._running >= self._max_running:
                            return False
                self._running += 1
                return True
            finally:
                self._waiting -= 1

    def leave(self) -> None:
        with self._cond:
            self._running -= 1
            self._cond.notify()

    def counts(self) -> tuple[int, int]:
        with self._cond:
            return self._running, self._waiting


def check_host(host: str) -> str:
    """The only address the service binds is 127.0.0.1 (requirement 7.1)."""
    if host != config.HOST:
        raise ValueError("the service binds 127.0.0.1 only")
    return host


class Service:
    """What the handler needs: the pin, the runner, the gate and a clock. Holds no request."""

    def __init__(self, pin: Pin, runner: Runner, gate: Gate | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 fatal: Callable[[], None] | None = None) -> None:
        self.pin, self.runner, self.gate, self.clock = pin, runner, gate or Gate(), clock
        self.fatal = fatal or _exit_nonzero
        self.closed = threading.Event()  # set when a cleanup is uncertain: no request is admitted again
        # JSON decoding and AST validation: at most two at once, before the run gate (fix round R1, item 4).
        self.validating = threading.BoundedSemaphore(config.MAX_VALIDATING)

    def drill(self, body: bytes) -> tuple[int, dict, dict[str, str]]:
        """(status, JSON answer, extra headers) for one POST body."""
        if not self.validating.acquire(blocking=False):
            return 503, {"ok": False, "error": config.MESSAGES["busy"]}, {"Retry-After": str(config.RETRY_AFTER_SECONDS)}
        try:
            request = validate(body, self.pin)
        except Rejected as exc:
            return exc.status, {"ok": False, "error": exc.message}, {}
        finally:
            self.validating.release()
        if self.closed.is_set() or not self.gate.enter():
            LOG.info("%s", self._line(request.promise, "busy", 0.0, request.source_bytes))
            return 503, {"ok": False, "error": config.MESSAGES["busy"]}, {"Retry-After": str(config.RETRY_AFTER_SECONDS)}
        started = self.clock()
        if self.closed.is_set():  # closed while this request waited in the queue
            self.gate.leave()
            return 503, {"ok": False, "error": config.MESSAGES["busy"]}, {"Retry-After": str(config.RETRY_AFTER_SECONDS)}
        try:
            outcome = self.runner.run(request.parser_text.encode("utf-8"))
        except Exception as exc:
            # A container may still exist: its slot stays taken, admission closes now, and the
            # service ends nonzero so that systemd restarts it through the start-up recovery.
            self.closed.set()
            LOG.info("%s", self._line(request.promise, "cleanup-uncertain" if isinstance(exc, CleanupUncertain) else "runner-error", 0.0, request.source_bytes))
            self.fatal()
            return 503, {"ok": False, "error": config.MESSAGES["failed"]}, {}
        self.gate.leave()  # the runner confirmed that the slot is empty
        seconds = round(self.clock() - started, 1)
        try:
            if outcome.reason:
                shaped = timeout_result(outcome.reason)
            else:
                shaped = shape_result(outcome.data)
        except BadResult:
            LOG.info("%s", self._line(request.promise, "error", seconds, request.source_bytes))
            return 502, {"ok": False, "error": config.MESSAGES["failed"]}, {}
        verdicts = ",".join(g["verdict"] for g in shaped["gates"])
        LOG.info("%s", self._line(request.promise, verdicts, seconds, request.source_bytes))
        return 200, self._answer(request, shaped, seconds), {}

    @staticmethod
    def _line(promise: str, verdicts: str, seconds: float, size: int) -> str:
        # The one log line of a run: no address, no header, no source (requirement 7.4).
        return f"run promise={promise} verdicts={verdicts} seconds={seconds} bytes={size}"

    @staticmethod
    def _answer(request: Request, shaped: dict, seconds: float) -> dict:
        return {
            "ok": True,
            "promise": request.promise,
            "function": request.function,
            "label": config.LIVE_LABEL,
            "seconds": seconds,
            "layers": shaped["layers"],
            "gates": shaped["gates"],
        }


def _exit_nonzero() -> None:
    os._exit(3)


def _content_type_is_json(value: str | None) -> bool:
    if value is None:
        return False
    main = value.split(";", 1)[0].strip().lower()
    return main == "application/json"


class Handler(BaseHTTPRequestHandler):
    server_version = "rrdrill"
    sys_version = ""
    protocol_version = "HTTP/1.0"  # one request for each connection
    timeout = config.CONNECTION_TIMEOUT_SECONDS
    service: Service  # set on the subclass that ``make_server`` builds

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return  # the one log line of a run is written by the Service; nothing of a request is logged here

    def _send(self, status: int, answer: dict, extra: dict[str, str] | None = None) -> None:
        body = json.dumps(answer, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _fail(self, status: int, code: str, extra: dict[str, str] | None = None) -> None:
        self._send(status, {"ok": False, "error": config.MESSAGES[code]}, extra)

    def _route(self) -> str | None:
        path = self.path.split("?", 1)[0]
        if path in ("/api/drill", "/api/health"):
            return path
        return None

    def do_GET(self) -> None:
        path = self._route()
        if path is None:
            return self._fail(404, "not_found")
        if path == "/api/health":
            return self._send(200, {"ok": True})
        return self._fail(405, "bad_method", {"Allow": "POST"})

    def do_POST(self) -> None:
        path = self._route()
        if path is None:
            return self._fail(404, "not_found")
        if path == "/api/health":
            return self._fail(405, "bad_method", {"Allow": "GET"})
        if not _content_type_is_json(self.headers.get("Content-Type")):
            return self._fail(415, "bad_type")
        if self.headers.get("Transfer-Encoding") is not None:
            return self._fail(400, "bad_json")
        length_text = self.headers.get("Content-Length")
        if length_text is None:
            return self._fail(411, "length_required")
        if not length_text.isascii() or not length_text.isdigit() or len(length_text) > 9:
            return self._fail(400, "bad_json")
        length = int(length_text)
        if length > config.MAX_BODY_BYTES:
            return self._fail(413, "too_large")  # nothing of the body is read
        try:
            body = self.rfile.read(length)
        except (OSError, ValueError):
            return
        if len(body) != length:
            return self._fail(400, "bad_json")
        try:
            status, answer, extra = self.service.drill(body)
        except Exception:
            status, answer, extra = 502, {"ok": False, "error": config.MESSAGES["failed"]}, {}
        self._send(status, answer, extra)

    def _other(self) -> None:
        self._fail(405, "bad_method", {"Allow": "GET, POST"} if self._route() else {})

    do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _other


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, address: tuple[str, int], handler: type[Handler]) -> None:
        self._connections = threading.BoundedSemaphore(config.MAX_CONNECTIONS)
        super().__init__(address, handler)

    def process_request(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        if not self._connections.acquire(blocking=False):
            self.close_request(request)  # too many open connections: drop this one
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connections.release()

    def handle_error(self, request, client_address) -> None:  # type: ignore[no-untyped-def]
        return  # an error of one connection is not logged: it could hold an address


def quiet_visitor_ast_warnings() -> None:
    """One process-wide filter: a SyntaxWarning of a parse with the default AST filename ``<unknown>``
    (every visitor parse) is dropped, so no fragment of a submission reaches stderr or the journal."""
    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"<unknown>\Z")


def make_server(service: Service, port: int = config.PORT, host: str = config.HOST) -> Server:
    """A server for ``service`` on 127.0.0.1 (port 0 picks a free port, for the tests)."""
    quiet_visitor_ast_warnings()  # before any HTTP thread starts
    handler = type("BoundHandler", (Handler,), {"service": service})
    return Server((check_host(host), port), handler)


def serve(service: Service, port: int = config.PORT) -> None:
    server = make_server(service, port)
    LOG.info("listening on %s:%d", config.HOST, server.server_address[1])
    try:
        server.serve_forever()
    finally:
        server.server_close()
