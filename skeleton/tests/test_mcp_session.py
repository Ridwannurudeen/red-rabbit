"""Lifecycle and session example tests for the MCP framework (task 1.14).

Every test that is not about the handshake performs the handshake first through
``McpClient.handshake``. Tests that deliberately do not say so in their docstring.
Requirements 1.2, 1.12, 1.15-1.19, 2.5-2.7, 14.4, 14.6, 14.21, 15.4.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: E402,F401
from redrabbit.mcpserver.framework import Lifecycle  # noqa: E402

STANDIN = str(Path(__file__).resolve().parent / "_mcp_standin_server.py")

VALID_INIT = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "t", "version": "0"},
}


@pytest.fixture
def make_client(tmp_no_onedrive):
    clients: list[McpClient] = []
    record = tmp_no_onedrive / "record.txt"

    def make() -> McpClient:
        import os
        env = dict(os.environ)
        env["RR_STANDIN_RECORD"] = str(record)
        c = McpClient([sys.executable, STANDIN], env=env)
        clients.append(c)
        return c

    make.record = record  # type: ignore[attr-defined]
    yield make
    for c in clients:
        c.close()


def _call(c: McpClient, name: str, arguments: dict | None = None) -> int:
    params: dict = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    return c.request("tools/call", params)


def _code(msg: dict) -> int:
    return msg["error"]["code"]


# ---- lifecycle (deliberately no handshake first in the "before" states) ------

def test_before_initialize_list_and_call_give_32002_and_run_nothing(make_client):
    """No handshake on purpose: the state is `new`."""
    c = make_client()
    rid1 = c.request("tools/list")
    rid2 = _call(c, "drill", {})
    for rid in (rid1, rid2):
        msg = c.read_json()
        assert msg["id"] == rid and _code(msg) == -32002
    assert not make_client.record.exists()


def test_after_initialize_before_initialized_gives_32002_and_runs_nothing(make_client):
    """No full handshake on purpose: only `initialize` is sent."""
    c = make_client()
    c.request("initialize", VALID_INIT)
    assert "result" in c.read_json()
    rid1 = c.request("tools/list")
    rid2 = _call(c, "plant", {})
    for rid in (rid1, rid2):
        msg = c.read_json()
        assert msg["id"] == rid and _code(msg) == -32002
    assert not make_client.record.exists()


def test_second_initialize_rejected_in_pending_state(make_client):
    """No full handshake on purpose: state is initialized-pending."""
    c = make_client()
    c.request("initialize", VALID_INIT)
    c.read_json()
    rid = c.request("initialize", VALID_INIT)
    msg = c.read_json()
    assert msg["id"] == rid and _code(msg) == -32600
    assert msg["error"]["message"] == "server is already initialized"


def test_second_initialize_rejected_in_ready_state(make_client):
    c = make_client()
    c.handshake()
    rid = c.request("initialize", VALID_INIT)
    msg = c.read_json()
    assert msg["id"] == rid and _code(msg) == -32600
    assert msg["error"]["message"] == "server is already initialized"


@pytest.mark.parametrize("label,params", [
    ("no params", None),
    ("non-object params", [1, 2]),
    ("non-string protocolVersion", {**VALID_INIT, "protocolVersion": 5}),
    ("non-object capabilities", {**VALID_INIT, "capabilities": []}),
    ("bad clientInfo", {**VALID_INIT, "clientInfo": {"name": "t"}}),
])
def test_invalid_initialize_gives_32602_keeps_state_new_and_valid_one_succeeds(
        make_client, label, params):
    """No handshake first on purpose: this test is about initialize itself."""
    c = make_client()
    if params is None:
        rid = c.request("initialize")
    else:
        c.send({"jsonrpc": "2.0", "id": 77, "method": "initialize", "params": params})
        rid = 77
    msg = c.read_json()
    assert msg["id"] == rid and _code(msg) == -32602, label
    # State is still `new`: tools/list is refused with -32002.
    c.request("tools/list")
    assert _code(c.read_json()) == -32002
    # A later valid initialize succeeds.
    c.request("initialize", VALID_INIT)
    assert "result" in c.read_json()


def test_initialized_before_initialize_is_ignored(make_client):
    """No handshake on purpose: the notification arrives in state `new`."""
    c = make_client()
    c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    rid = c.request("tools/list")
    msg = c.read_json()
    assert msg["id"] == rid and _code(msg) == -32002


def test_ping_answered_in_all_three_states(make_client):
    """No handshake first on purpose: ping is checked in every state."""
    c = make_client()
    rid = c.request("ping")
    assert c.read_json() == {"jsonrpc": "2.0", "id": rid, "result": {}}
    c.request("initialize", VALID_INIT)
    c.read_json()
    rid = c.request("ping")
    assert c.read_json() == {"jsonrpc": "2.0", "id": rid, "result": {}}
    c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    rid = c.request("ping")
    assert c.read_json() == {"jsonrpc": "2.0", "id": rid, "result": {}}


def test_valid_order_works(make_client):
    c = make_client()
    answer = c.handshake()
    assert "result" in answer
    rid = c.request("tools/list")
    msg = c.read_json()
    assert msg["id"] == rid
    names = {t["name"] for t in msg["result"]["tools"]}
    assert {"hold", "say", "slowjob", "drill", "plant"} <= names


def test_state_moves_to_pending_only_after_response_written():
    """In process, no handshake on purpose: after_write is the write confirmation."""
    from _mcp_standin_server import build_standin_server

    server = build_standin_server()
    out = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": VALID_INIT})
    assert "result" in out.response
    assert server.lifecycle is Lifecycle.NEW  # response not written yet
    assert out.after_write is not None
    out.after_write()
    assert server.lifecycle is Lifecycle.INITIALIZED_PENDING
    server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert server.lifecycle is Lifecycle.READY


# ---- standard output hygiene ---------------------------------------------

def test_stdout_is_only_lf_terminated_protocol_lines(make_client, tmp_no_onedrive):
    c = make_client()
    c.handshake()
    _call(c, "say", {"text": "STRAY-OUTPUT-MARKER"})
    c.read_json()
    hb = tmp_no_onedrive / "job" / "hb.txt"
    _call(c, "slowjob", {"heartbeat": str(hb), "seconds": 1})
    c.read_json()
    time.sleep(1.5)  # the child prints on both streams meanwhile
    c.request("tools/list")
    c.read_json()
    c.close()
    data = bytes(c.stdout_bytes)
    assert data.endswith(b"\n")
    assert b"\r" not in data
    assert b"STRAY-OUTPUT-MARKER" not in data
    assert b"slow child out" not in data and b"slow child err" not in data
    lines = data.split(b"\n")[:-1]
    assert len(lines) == 4
    for line in lines:
        assert line, "empty line on standard output"
        obj = json.loads(line.decode("utf-8"))
        assert obj["jsonrpc"] == "2.0"
    assert any("STRAY-OUTPUT-MARKER" in s for s in c.stderr_lines)


# ---- per-call log line ----------------------------------------------------

LOG_RE = re.compile(r"^red-rabbit-mcp: call tool=(\S+) job=(\S+) outcome=(ok|tool_error|protocol_error)$")


def _log_lines(c: McpClient) -> list[str]:
    return [s.rstrip("\r\n") for s in c.stderr_lines if s.startswith("red-rabbit-mcp:")]


def _wait_log(c: McpClient, count: int) -> list[str]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and len(_log_lines(c)) < count:
        time.sleep(0.05)
    return _log_lines(c)


def test_per_call_log_line_shape(make_client, tmp_no_onedrive):
    c = make_client()
    c.handshake()
    secret = "SECRET-ARGUMENT-VALUE"
    _call(c, "say", {"text": secret})
    c.read_json()
    _call(c, "say", {})  # missing argument: tool_error
    c.read_json()
    c.request("bogus/method")  # protocol error
    c.read_json()
    hb = tmp_no_onedrive / "job2" / "hb-SECRET-PATH.txt"
    _call(c, "slowjob", {"heartbeat": str(hb), "seconds": 1})
    c.read_json()
    lines = _wait_log(c, 4)
    assert len(lines) == 4, lines
    for line in lines:
        assert LOG_RE.match(line), line
        assert secret not in line and "SECRET-PATH" not in line
    parsed = [LOG_RE.match(s).groups() for s in lines]
    assert ("say", "-", "ok") in parsed
    assert ("say", "-", "tool_error") in parsed
    assert ("-", "-", "protocol_error") in parsed
    job = [p for p in parsed if p[0] == "slowjob"]
    assert len(job) == 1 and job[0][1] != "-" and job[0][2] == "ok"
