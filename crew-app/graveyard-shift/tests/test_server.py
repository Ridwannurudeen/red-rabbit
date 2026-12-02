"""R8: the MCP server (P12, P13)."""

from __future__ import annotations

import io
import json

import pytest
from hypothesis import given, settings, strategies as st

from graveyard_shift import mcp_server
from graveyard_shift.config import ConfigError
from graveyard_shift.mcp_server import TOOLS, handle, handle_line, serve


def rpc(method, params=None, id_=1):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def test_initialize_and_list_tools(world):
    cfg, _, _ = world
    out = handle(rpc("initialize", {"protocolVersion": "2025-03-26"}), lambda: cfg)
    assert out["result"]["protocolVersion"] == "2025-03-26"
    assert out["result"]["serverInfo"]["name"] == "graveyard-shift"
    assert handle(rpc("initialize", {"protocolVersion": "1999"}), lambda: cfg)["result"]["protocolVersion"] == "2024-11-05"
    names = [t["name"] for t in handle(rpc("tools/list"), lambda: cfg)["result"]["tools"]]
    assert names == ["run_nightly", "latest_report", "list_nights", "get_night", "check_config"]
    assert handle(rpc("ping"), lambda: cfg)["result"] == {}


def test_notifications_get_no_answer():
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert handle_line('{"jsonrpc":"2.0","method":"notifications/initialized"}') is None
    assert handle_line("   ") is None


@pytest.mark.parametrize(
    "line,code",
    [
        ("{nope", -32700), ("[]", -32600), ("3", -32600), ('{"jsonrpc":"1.0","id":1,"method":"x"}', -32600),
        ('{"jsonrpc":"2.0","id":1}', -32600), ('{"jsonrpc":"2.0","id":true,"method":"ping"}', -32600),
        ('{"jsonrpc":"2.0","id":[1],"method":"ping"}', -32600),
        ('{"jsonrpc":"2.0","id":1,"method":"nope"}', -32601),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}', -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{}}', -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rm"}}', -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"latest_report","arguments":[]}}', -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_nightly","arguments":{"gates":["reviewer"]}}}', -32602),
        ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run_nightly","arguments":{"confirm_credits":true}}}', -32602),
    ],
)
def test_malformed_requests_get_errors(line, code):
    out = json.loads(handle_line(line))
    assert out["error"]["code"] == code


def test_tools_read_and_validate(world, fake_rr):
    cfg, _, _ = world
    loader = lambda: cfg  # noqa: E731

    def call(name, args=None):
        return handle(rpc("tools/call", {"name": name, "arguments": args or {}}), loader)["result"]

    assert call("latest_report")["content"][0]["text"] == "No night has run yet."
    fake_rr.record("night-a")
    ran = call("run_nightly")
    assert ran["isError"] is False and "# Graveyard Shift: repo" in ran["content"][0]["text"]
    assert call("latest_report")["content"][0]["text"] == ran["content"][0]["text"]
    rows = json.loads(call("list_nights")["content"][0]["text"])
    assert len(rows) == 1 and rows[0]["status"] == "ok"
    assert call("get_night", {"night": rows[0]["night"]})["content"][0]["text"] == ran["content"][0]["text"]
    assert call("get_night", {"night": "../x"})["isError"] is True
    summary = json.loads(call("check_config")["content"][0]["text"])
    assert summary["gates"] == ["examples", "full"] and "repo" not in summary
    assert str(cfg.repo) not in json.dumps(summary)


def test_a_bad_config_is_a_tool_error_and_starts_nothing(fake_rr):
    def loader():
        raise ConfigError("gates: not an allowed gate")

    out = handle(rpc("tools/call", {"name": "run_nightly", "arguments": {}}), loader)["result"]
    assert out["isError"] is True and "config rejected" in out["content"][0]["text"]
    assert fake_rr.calls() == []


def test_unexpected_errors_become_internal_errors(monkeypatch, world):
    cfg, _, _ = world

    def boom(*a, **k):
        raise RuntimeError("secret C:\\Users\\bob")

    monkeypatch.setattr(mcp_server, "latest_report_text", boom)
    out = handle(rpc("tools/call", {"name": "latest_report", "arguments": {}}), lambda: cfg)
    assert out["error"]["code"] == -32603 and "bob" not in json.dumps(out)


def test_run_nightly_is_not_read_only_and_others_are():
    by = {t["name"]: t for t in TOOLS}
    assert by["run_nightly"]["annotations"]["readOnlyHint"] is False
    assert all(by[n]["annotations"]["readOnlyHint"] for n in by if n != "run_nightly")
    assert by["run_nightly"]["inputSchema"]["additionalProperties"] is False
    assert by["run_nightly"]["inputSchema"]["properties"] == {}


def test_serve_keeps_running_after_bad_lines(world):
    cfg, _, _ = world
    stdin = io.StringIO("{bad\n" + json.dumps(rpc("ping")) + "\n\n" + json.dumps(rpc("nope", id_=2)) + "\n" + json.dumps(rpc("ping", id_=3)) + "\n")
    stdout = io.StringIO()
    serve(stdin, stdout, lambda: cfg)
    replies = [json.loads(x) for x in stdout.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [None, 1, 2, 3]
    assert "error" in replies[0] and "error" in replies[2]


def test_oversized_line_is_refused_and_the_next_line_still_works(monkeypatch, world):
    cfg, _, _ = world
    monkeypatch.setattr(mcp_server, "MAX_LINE", 50)
    stdin = io.StringIO("x" * 200 + "\n" + json.dumps(rpc("ping")) + "\n")
    stdout = io.StringIO()
    serve(stdin, stdout, lambda: cfg)
    replies = [json.loads(x) for x in stdout.getvalue().splitlines()]
    assert replies[0]["error"]["code"] == -32600 and replies[-1]["result"] == {}


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=200))
def test_property_any_line_gets_valid_json_or_nothing(line):
    out = handle_line(line.replace("\n", " "), lambda: (_ for _ in ()).throw(ConfigError("x")))
    if out is not None:
        assert json.loads(out)["jsonrpc"] == "2.0"


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=10),
    lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=8), c, max_size=4),
    max_leaves=12,
)


@settings(max_examples=200, deadline=None)
@given(json_values)
def test_property_any_json_value_is_handled(value):
    out = handle(value, lambda: (_ for _ in ()).throw(ConfigError("x")))
    assert out is None or out["jsonrpc"] == "2.0"
