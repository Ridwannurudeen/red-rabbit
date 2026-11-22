"""The MCP server framework: envelope, lifecycle, dispatch and the serve loop.

Design D13 (envelope, id and lifecycle rules) and D12 (shutdown). ``Server.handle``
is pure dispatch: it does no I/O, runs no tool and registers no Job, so a message
that fails a rule can have no side effect. Standard output carries Protocol_Lines
only; ``serve`` moves everything else to standard error.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from typing import BinaryIO, Callable, Optional, Sequence

from redrabbit.mcpserver import protocol
from redrabbit.mcpserver.consts import FALLBACK_PROTOCOL_VERSION, PROTOCOL_VERSIONS
from redrabbit.mcpserver.jobs import JobTable, Ticket, ToolFault

LOG_PREFIX = "red-rabbit-mcp:"


class ShutdownRequested(BaseException):
    """Raised in the main thread by SIGTERM, SIGINT or SIGBREAK."""


class Lifecycle(str, Enum):
    NEW = "new"
    INITIALIZED_PENDING = "initialized-pending"
    READY = "ready"


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False
    job_id: Optional[str] = None


@dataclass
class ToolContext:
    jobs: JobTable
    ticket: Optional[Ticket] = None


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict
    required: tuple = ()
    handler: Callable[[ToolContext, dict], ToolResult] = lambda ctx, args: ToolResult("")
    credit: Callable[[dict], bool] = lambda args: False
    read_only: bool = False
    starts_job: bool = False

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
            "additionalProperties": False,
        }


@dataclass(frozen=True)
class ToolCall:
    request_id: object
    spec: ToolSpec
    arguments: object
    ticket: Optional[Ticket] = None


@dataclass(frozen=True)
class Outcome:
    response: Optional[dict]
    after_write: Optional[Callable[[], None]] = None
    call: Optional[ToolCall] = None


_JSON_TYPES: dict = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _basic_check(spec: ToolSpec, arguments: object) -> dict:
    """Minimal schema check (the full checker is argcheck.py, a later task)."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolFault("arguments must be a JSON object")
    for name in spec.required:
        if name not in arguments:
            raise ToolFault(f"missing required argument: {name}")
    for name, value in arguments.items():
        schema = spec.properties.get(name)
        if schema is None:
            raise ToolFault(f"undeclared argument: {name}")
        kind = schema.get("type")
        if name == "confirm_credits":
            continue  # judged by argcheck check 6 (non-boolean = not confirmed)
        if kind in _JSON_TYPES and not _JSON_TYPES[kind](value):
            raise ToolFault(f"argument {name} must be of type {kind}")
    return arguments


def _log(text: str) -> None:
    try:
        sys.stderr.write(f"{LOG_PREFIX} {text}\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def _valid_id_or_none(message: dict) -> object:
    value = message.get("id")
    return value if protocol.is_request_id(value) else None


class Server:
    def __init__(self, name: str, version: str, tools: Sequence[ToolSpec], jobs: JobTable) -> None:
        self.name = name
        self.version = version
        self.tools = {t.name: t for t in tools}
        self.tool_list = list(tools)
        self.jobs = jobs
        self.lifecycle = Lifecycle.NEW  # reader thread only
        self._write_lock = threading.Lock()
        self._proto: Optional[BinaryIO] = None

    # ---- pure dispatch -------------------------------------------------
    def handle(self, message: object) -> Outcome:
        err = protocol.error_response
        if not isinstance(message, dict):
            return Outcome(err(None, protocol.ERR_REQUEST, "request must be a JSON object"))
        echo = _valid_id_or_none(message)
        if message.get("jsonrpc") != "2.0":
            return Outcome(err(echo, protocol.ERR_REQUEST, 'jsonrpc must be the string "2.0"'))
        method = message.get("method")
        if not isinstance(method, str):
            return Outcome(err(echo, protocol.ERR_REQUEST, "method must be a string"))
        has_id = "id" in message
        if has_id and not protocol.is_request_id(message["id"]):
            return Outcome(err(None, protocol.ERR_REQUEST, "id must be a string or an integer"))
        if not has_id:
            if method.startswith("notifications/"):
                if method == "notifications/initialized" and (
                    self.lifecycle is Lifecycle.INITIALIZED_PENDING
                ):
                    self.lifecycle = Lifecycle.READY
                return Outcome(None)
            return Outcome(err(None, protocol.ERR_REQUEST, "a request needs an id"))
        rid = message["id"]
        params = message.get("params")
        if "params" in message and not isinstance(params, dict):
            return Outcome(err(rid, protocol.ERR_PARAMS, "params must be an object"))
        return self._dispatch(rid, method, params if isinstance(params, dict) else None)

    def _dispatch(self, rid: object, method: str, params: Optional[dict]) -> Outcome:
        ok, err = protocol.result_response, protocol.error_response
        if method == "ping":
            return Outcome(ok(rid, {}))
        if method == "initialize":
            if self.lifecycle is not Lifecycle.NEW:
                return Outcome(err(rid, protocol.ERR_REQUEST, "server is already initialized"))
            problem = self._initialize_problem(params)
            if problem:
                return Outcome(err(rid, protocol.ERR_PARAMS, problem))
            requested = params["protocolVersion"]
            version = requested if requested in PROTOCOL_VERSIONS else FALLBACK_PROTOCOL_VERSION
            result = {
                "protocolVersion": version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": self.name, "version": self.version},
            }
            return Outcome(ok(rid, result), after_write=self._set_pending)
        if method in ("tools/list", "tools/call"):
            if self.lifecycle is not Lifecycle.READY:
                return Outcome(err(rid, protocol.ERR_NOT_INITIALIZED, "server not initialized"))
            if method == "tools/list":
                tools = [
                    {"name": t.name, "description": t.description, "inputSchema": t.input_schema()}
                    for t in self.tool_list
                ]
                return Outcome(ok(rid, {"tools": tools}))
            name = (params or {}).get("name")
            if not isinstance(name, str):
                return Outcome(err(rid, protocol.ERR_PARAMS, "params.name must be a string"))
            spec = self.tools.get(name)
            if spec is None:
                return Outcome(err(rid, protocol.ERR_PARAMS, f"unknown tool: {name}"))
            return Outcome(None, call=ToolCall(rid, spec, (params or {}).get("arguments")))
        return Outcome(err(rid, protocol.ERR_METHOD, f"method not found: {method}"))

    @staticmethod
    def _initialize_problem(params: Optional[dict]) -> Optional[str]:
        if params is None:
            return "params must be an object"
        if not isinstance(params.get("protocolVersion"), str):
            return "params.protocolVersion must be a string"
        if not isinstance(params.get("capabilities"), dict):
            return "params.capabilities must be an object"
        info = params.get("clientInfo")
        if not (
            isinstance(info, dict)
            and isinstance(info.get("name"), str)
            and isinstance(info.get("version"), str)
        ):
            return "params.clientInfo must be an object with a string name and a string version"
        return None

    def _set_pending(self) -> None:
        self.lifecycle = Lifecycle.INITIALIZED_PENDING

    # ---- worker --------------------------------------------------------
    def run_call(self, call: ToolCall) -> dict:
        """Run one tool call. Never raises. Returns the response dict."""
        outcome, job_id = "ok", "-"
        try:
            args = _basic_check(call.spec, call.arguments)
            result = call.spec.handler(ToolContext(self.jobs, call.ticket), args)
            job_id = result.job_id or "-"
            text, is_error = result.text, result.is_error
            if is_error:
                outcome = "tool_error"
        except ToolFault as fault:
            text, is_error, outcome = fault.message, True, "tool_error"
        except Exception as exc:  # noqa: BLE001 - a worker never raises
            traceback.print_exc(file=sys.stderr)
            text = f"internal error: {type(exc).__name__}"
            is_error, outcome = True, "tool_error"
        finally:
            if call.ticket is not None:
                call.ticket.release()
        _log(f"call tool={call.spec.name} job={job_id} outcome={outcome}")
        return protocol.result_response(
            call.request_id,
            {"content": [{"type": "text", "text": text}], "isError": is_error},
        )

    # ---- output --------------------------------------------------------
    def _write(self, response: Optional[dict]) -> bool:
        if response is None or self._proto is None:
            return True
        data = protocol.encode_line(response)
        with self._write_lock:
            try:
                self._proto.write(data)
                self._proto.flush()
            except (OSError, ValueError):
                return False
        return True

    def _work(self, call: ToolCall) -> None:
        self._write(self.run_call(call))

    # ---- serve ---------------------------------------------------------
    def serve(self, stdin: BinaryIO) -> int:
        self._proto = os.fdopen(os.dup(1), "wb", buffering=0)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        self._install_signals()
        executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mcp-call")
        reader = protocol.LineReader(stdin)
        try:
            while True:
                try:
                    raw = reader.read()
                except protocol.LineError as exc:
                    if not self._write(protocol.error_response(None, exc.code, exc.message)):
                        break
                    _log("call tool=- job=- outcome=protocol_error")
                    continue
                if raw is None:
                    break
                if protocol.is_blank(raw):
                    continue
                try:
                    message = protocol.decode_line(raw)
                except protocol.LineError as exc:
                    if not self._write(protocol.error_response(None, exc.code, exc.message)):
                        break
                    _log("call tool=- job=- outcome=protocol_error")
                    continue
                outcome = self.handle(message)
                if outcome.response is not None:
                    if "error" in outcome.response:
                        _log("call tool=- job=- outcome=protocol_error")
                    if not self._write(outcome.response):
                        break
                if outcome.after_write is not None:
                    outcome.after_write()
                call = outcome.call
                if call is not None:
                    self._submit(executor, call)
        except (ShutdownRequested, KeyboardInterrupt):
            pass
        finally:
            self.jobs.stop_all()
            executor.shutdown(wait=True)
            try:
                if self._proto is not None:
                    self._proto.flush()
            except (OSError, ValueError):
                pass
        return 0 if self.jobs.live_children() == 0 else 1

    def _submit(self, executor: ThreadPoolExecutor, call: ToolCall) -> None:
        ticket = None
        if call.spec.starts_job:
            try:
                ticket = self.jobs.issue_ticket()
            except ToolFault as fault:
                self._write(protocol.result_response(
                    call.request_id,
                    {"content": [{"type": "text", "text": fault.message}], "isError": True},
                ))
                _log(f"call tool={call.spec.name} job=- outcome=tool_error")
                return
        call = ToolCall(call.request_id, call.spec, call.arguments, ticket)
        try:
            executor.submit(self._work, call)
        except RuntimeError:
            if ticket is not None:
                ticket.release()

    def _install_signals(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return

        def on_signal(signum, frame):  # noqa: ARG001
            raise ShutdownRequested()

        for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    signal.signal(sig, on_signal)
                except (ValueError, OSError):
                    pass
        if sys.platform == "win32":
            self._install_console_handler()

    def _install_console_handler(self) -> None:
        try:
            import ctypes

            handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

            def on_ctrl(_event: int) -> int:
                try:
                    self.jobs.stop_all()
                    sys.stderr.flush()
                finally:
                    os._exit(0)

            self._ctrl_handler = handler_type(on_ctrl)  # keep a reference
            ctypes.windll.kernel32.SetConsoleCtrlHandler(self._ctrl_handler, True)
        except (ImportError, AttributeError, OSError):
            pass


__all__ = [
    "Lifecycle", "Outcome", "Server", "ShutdownRequested", "ToolCall", "ToolContext",
    "ToolFault", "ToolResult", "ToolSpec",
]
