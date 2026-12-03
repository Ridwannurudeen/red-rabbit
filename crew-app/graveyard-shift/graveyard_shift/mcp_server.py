"""A small MCP server over stdio: newline-delimited JSON-RPC 2.0, standard library only."""

from __future__ import annotations

import json
import sys
from typing import Callable, IO

from . import __version__
from .config import Config, ConfigError, load_config
from .runner import RunnerError, allow_for, get_night, latest_report_text, list_nights, run_nightly

SUPPORTED_PROTOCOLS = ("2024-11-05", "2025-03-26", "2025-06-18")
MAX_LINE = 1_000_000
_NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}

TOOLS = [
    {
        "name": "run_nightly",
        "description": (
            "Run the drill now with the gates in the config, then store and return the night report. "
            "Spends no Kiro credits unless the config enables the reviewer gate. Takes no arguments: "
            "the repository, gates and credit use cannot be changed from here."
        ),
        "inputSchema": _NO_ARGS,
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    },
    {
        "name": "latest_report",
        "description": "Return the most recent stored night report. Starts no drill.",
        "inputSchema": _NO_ARGS,
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_nights",
        "description": "List stored nights, newest first, with status and counts. Starts no drill.",
        "inputSchema": _NO_ARGS,
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_night",
        "description": "Return the stored report of one night. Starts no drill.",
        "inputSchema": {
            "type": "object",
            "properties": {"night": {"type": "string", "pattern": "^[0-9]{8}T[0-9]{6}Z$"}},
            "required": ["night"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "check_config",
        "description": "Validate the config and describe it without paths. Starts no drill.",
        "inputSchema": _NO_ARGS,
        "annotations": {"readOnlyHint": True},
    },
]


class ToolError(Exception):
    """A tool failed in a way the caller should see. The message holds no path."""


def _text(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def call_tool(name: str, arguments: object, loader: Callable[[], Config] = load_config) -> dict:
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    known = {t["name"] for t in TOOLS}
    if name not in known:
        raise ToolError("unknown tool")
    allowed = {"night"} if name == "get_night" else set()
    if set(arguments) - allowed:
        raise ToolError("this tool takes no such argument")
    try:
        cfg = loader()
    except ConfigError as exc:
        return _text(f"config rejected: {exc}", True)
    try:
        return _run_tool(name, arguments, cfg)
    except RunnerError as exc:  # a refusal or a store failure; the message holds no path
        return _text(str(exc), True)


def _run_tool(name: str, arguments: dict, cfg: Config) -> dict:
    if name == "run_nightly":
        result = run_nightly(cfg)
        return _text(result.report.text, not result.ok)
    if name == "latest_report":
        return _text(latest_report_text(cfg.out_dir, allow_for(cfg)))
    if name == "list_nights":
        return _text(json.dumps(list_nights(cfg.out_dir), indent=2))
    if name == "get_night":
        try:
            return _text(get_night(cfg.out_dir, arguments.get("night"), allow_for(cfg)))
        except ValueError as exc:
            return _text(str(exc), True)
    return _text(json.dumps(cfg.summary(), indent=2))


def _error(req_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle(message: object, loader: Callable[[], Config] = load_config) -> dict | None:
    """Answer one decoded JSON-RPC message. Returns None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "invalid request")
    has_id = "id" in message
    req_id = message.get("id")
    if has_id and (isinstance(req_id, bool) or not (req_id is None or isinstance(req_id, (int, str)))):
        return _error(None, -32600, "invalid request id")
    method = message.get("method")
    if not isinstance(method, str):
        return _error(req_id if has_id else None, -32600, "invalid request")
    params = message.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return None if not has_id else _error(req_id, -32602, "params must be an object")

    if not has_id:
        return None  # notifications, such as notifications/initialized, get no answer
    if method == "initialize":
        asked = params.get("protocolVersion")
        version = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
        return {
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "graveyard-shift", "version": __version__},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str):
            return _error(req_id, -32602, "tool name missing")
        try:
            result = call_tool(name, params.get("arguments", {}), loader)
        except ToolError as exc:
            return _error(req_id, -32602, str(exc))
        except Exception:  # noqa: BLE001 - the server must keep running
            return _error(req_id, -32603, "internal error")
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    return _error(req_id, -32601, "method not found")


def handle_line(line: str, loader: Callable[[], Config] = load_config) -> str | None:
    """One input line to one output line (or None)."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        message = json.loads(stripped)
    except RecursionError:
        return json.dumps(_error(None, -32700, "parse error: JSON nested too deeply"))
    except ValueError:
        return json.dumps(_error(None, -32700, "parse error"))
    response = handle(message, loader)
    return None if response is None else json.dumps(response)


def serve(stdin: IO[str], stdout: IO[str], loader: Callable[[], Config] = load_config) -> None:
    """Answer lines until end of input. No input line can end the loop."""
    while True:
        line = stdin.readline(MAX_LINE)
        if line == "":
            return
        if len(line) >= MAX_LINE and not line.endswith("\n"):
            # drop the rest of an oversized line
            while True:
                rest = stdin.readline(MAX_LINE)
                if rest == "" or rest.endswith("\n"):
                    break
            reply = json.dumps(_error(None, -32600, "request too large"))
        else:
            try:
                reply = handle_line(line, loader)
            except Exception:  # noqa: BLE001 - one bad line must not stop the server
                reply = json.dumps(_error(None, -32603, "internal error"))
        if reply is not None:
            stdout.write(reply + "\n")
            stdout.flush()


def main() -> int:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    serve(sys.stdin, sys.stdout)
    return 0
