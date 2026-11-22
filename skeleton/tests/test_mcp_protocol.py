"""Protocol example tests for the MCP framework (task 1.12).

Every test handshakes first (initialize, answer, notifications/initialized) except
those that say they do not. Requirements 1.2, 1.3, 1.5, 1.6, 1.7, 1.8, 1.9, 1.11,
1.12, 2.1, 2.2, 2.3, 2.4, 2.11, 14.4, 14.5.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: E402,F401

HERE = Path(__file__).resolve().parent
SKELETON = HERE.parent
STANDIN = HERE / "_mcp_standin_server.py"
MAX_LINE = 1_048_576


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SKELETON) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


@pytest.fixture
def client():
    c = McpClient([sys.executable, str(STANDIN)], env=_env())
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def ready(client):
    answer = client.handshake()
    assert "result" in answer
    return client


def _ping_ok(c: McpClient) -> None:
    """The server still answers: one ping gets one empty result with the same id."""
    rid = c.request("ping")
    answer = c.read_json()
    assert answer["id"] == rid
    assert answer["result"] == {}


def _error(answer: dict, code: int, rid=None) -> None:
    assert answer["error"]["code"] == code
    assert answer["id"] == rid


# ---- initialize ---------------------------------------------------------
@pytest.mark.parametrize("version", ["2025-06-18", "2025-03-26", "2024-11-05"])
def test_initialize_known_version_is_echoed(client, version):
    # Deliberately no separate handshake: this test is the initialize.
    answer = client.handshake(version)
    result = answer["result"]
    assert result["protocolVersion"] == version
    assert "tools" in result["capabilities"]
    assert result["serverInfo"]["name"]
    assert "version" in result["serverInfo"]


def test_initialize_unknown_version_falls_back(client):
    # Deliberately no separate handshake: this test is the initialize.
    answer = client.handshake("1999-01-01")
    assert answer["result"]["protocolVersion"] == "2025-06-18"


# ---- tools/list, ping, notification --------------------------------------
def test_tools_list_shape(ready):
    rid = ready.request("tools/list")
    answer = ready.read_json()
    assert answer["id"] == rid
    tools = answer["result"]["tools"]
    assert {t["name"] for t in tools} == {"hold", "say", "slowjob", "drill", "plant"}
    for tool in tools:
        schema = tool["inputSchema"]
        assert tool["description"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)
        assert isinstance(schema["required"], list)
        assert schema["additionalProperties"] is False


def test_ping_answers_empty_result(ready):
    _ping_ok(ready)


def test_ping_answers_before_handshake(client):
    # Deliberately no handshake: ping works in every lifecycle state.
    _ping_ok(client)


def test_notification_gets_no_response(ready):
    ready.send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                "params": {"requestId": 99}})
    ready.send({"jsonrpc": "2.0", "method": "notifications/whatever"})
    # If either had been answered, that line would arrive before the ping answer.
    rid = ready.request("ping")
    answer = ready.read_json()
    assert answer["id"] == rid and answer["result"] == {}


# ---- unknown method, unknown tool ----------------------------------------
def test_unknown_method(ready):
    rid = ready.request("no/such/method")
    _error(ready.read_json(), -32601, rid)


def test_unknown_method_before_handshake(client):
    # Deliberately no handshake: -32601 holds in every lifecycle state.
    rid = client.request("no/such/method")
    _error(client.read_json(), -32601, rid)


def test_unknown_tool_names_the_tool_and_runs_nothing(client, tmp_no_onedrive):
    record = tmp_no_onedrive / "record.txt"
    client.close()
    env = _env()
    env["RR_STANDIN_RECORD"] = str(record)
    c = McpClient([sys.executable, str(STANDIN)], env=env)
    try:
        c.handshake()
        rid = c.request("tools/call", {"name": "nosuchtool", "arguments": {}})
        answer = c.read_json()
        _error(answer, -32602, rid)
        assert "nosuchtool" in answer["error"]["message"]
        _ping_ok(c)
    finally:
        c.close()
    assert not record.exists()


def test_tools_call_runs_a_tool(ready):
    rid = ready.request("tools/call", {"name": "hold", "arguments": {"seconds": 0}})
    answer = ready.read_json()
    assert answer["id"] == rid
    result = answer["result"]
    assert result["isError"] is False
    assert len(result["content"]) == 1 and result["content"][0]["type"] == "text"


# ---- end of file and arguments --------------------------------------------
def test_end_of_file_exits_zero(ready):
    _ping_ok(ready)
    assert ready.close() == 0
    assert ready.read_line(5) is None


def test_real_server_version_matches_pyproject():
    c = McpClient([sys.executable, "-m", "redrabbit.mcpserver"], env=_env(), cwd=SKELETON)
    try:
        answer = c.handshake()
        reported = answer["result"]["serverInfo"]["version"]
    finally:
        assert c.close() == 0
    text = (SKELETON / "pyproject.toml").read_text(encoding="utf-8")
    expected = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE).group(1)
    assert reported == expected


def test_real_server_with_argument_exits_two_and_prints_nothing():
    # Deliberately no handshake: the server must refuse to start.
    c = McpClient([sys.executable, "-m", "redrabbit.mcpserver", "--unknown-option"],
                  env=_env(), cwd=SKELETON)
    code = c.close()
    assert code == 2
    assert bytes(c.stdout_bytes) == b""


# ---- bad lines: the server answers and keeps reading ----------------------
def test_line_that_is_not_json(ready):
    ready.send_bytes(b"this is not json\n")
    _error(ready.read_json(), -32700, None)
    _ping_ok(ready)


def test_empty_and_blank_lines_get_no_response(ready):
    ready.send_bytes(b"\n")
    ready.send_bytes(b"   \t \n")
    ready.send_bytes(b"\r\n")
    _ping_ok(ready)  # the first line read back is the ping answer


def test_line_over_the_limit(ready):
    body = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"pad":"'
    filler = b"a" * (MAX_LINE + 1 - len(body))
    line = body + filler + b'"}}'
    assert len(line) > MAX_LINE
    ready.send_bytes(line + b"\n")
    _error(ready.read_json(), -32600, None)
    _ping_ok(ready)


def test_invalid_utf8_line(ready):
    ready.send_bytes(b'{"jsonrpc":"2.0","id":7,"method":"ping","x":"\xff\xfe"}\n')
    _error(ready.read_json(), -32700, None)
    _ping_ok(ready)


def test_json_array_is_invalid_request(ready):
    ready.send_bytes(b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]\n')
    _error(ready.read_json(), -32600, None)
    _ping_ok(ready)


@pytest.mark.parametrize("params", [[], "text", 5, None, True])
def test_non_object_params(ready, params):
    ready.send({"jsonrpc": "2.0", "id": 41, "method": "tools/list", "params": params})
    _error(ready.read_json(), -32602, 41)
    _ping_ok(ready)
