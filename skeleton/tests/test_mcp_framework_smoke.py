"""Short session tests of the framework against the stand-in server (task 1.3)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: F401  (fixture)

HERE = Path(__file__).resolve().parent
STANDIN = [sys.executable, str(HERE / "_mcp_standin_server.py")]


def test_handshake_ping_list_and_shutdown(tmp_no_onedrive):
    client = McpClient(STANDIN, cwd=tmp_no_onedrive)
    try:
        # before the handshake, on purpose: ping works, tools/list is refused
        client.request("ping")
        assert client.read_json()["result"] == {}
        client.request("tools/list")
        assert client.read_json()["error"]["code"] == -32002

        answer = client.handshake()
        assert answer["result"]["protocolVersion"] == "2025-06-18"
        assert answer["result"]["serverInfo"]["name"] == "redrabbit-standin"

        client.request("ping")
        assert client.read_json()["result"] == {}
        client.request("tools/list")
        names = {t["name"] for t in client.read_json()["result"]["tools"]}
        assert names == {"hold", "say", "slowjob", "drill", "plant"}

        client.request("tools/call", {"name": "say", "arguments": {"text": "stray"}})
        reply = client.read_json()
        assert reply["result"]["isError"] is False
    finally:
        code = client.close()
    assert code == 0
    for line in bytes(client.stdout_bytes).splitlines(keepends=True):
        assert line.endswith(b"\n") and not line.endswith(b"\r\n")
        assert b"stray" not in line


def test_envelope_faults_and_second_initialize(tmp_no_onedrive):
    client = McpClient(STANDIN, cwd=tmp_no_onedrive)
    try:
        client.handshake()
        client.send({"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "drill"}})
        assert client.read_json()["error"]["code"] == -32600
        client.request("initialize", {})
        assert "already initialized" in client.read_json()["error"]["message"]
        client.send_bytes(b"not json\n")
        assert client.read_json()["error"]["code"] == -32700
        client.request("nope")
        assert client.read_json()["error"]["code"] == -32601
    finally:
        assert client.close() == 0


def test_server_with_argument_exits_2():
    done = subprocess.run(
        [sys.executable, "-m", "redrabbit.mcpserver", "--unknown-option"],
        stdin=subprocess.DEVNULL, capture_output=True, shell=False,
    )
    assert done.returncode == 2
    assert done.stdout == b""
    assert done.stderr.strip()
