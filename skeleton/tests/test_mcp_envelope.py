"""Envelope and id example tests against the stand-in server (task 1.13).

Every test handshakes first. Stand_In marker: the file named by RR_STANDIN_RECORD,
which the stand-in tools ``drill`` and ``plant`` write when they run. It must stay
absent, and the working folder must stay empty (no file, no ``out`` folder).

Validates: Requirements 1.9, 1.10, 1.13, 1.14, 14.22
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: F401  (fixture)

HERE = Path(__file__).resolve().parent
STANDIN = [sys.executable, str(HERE / "_mcp_standin_server.py")]
ERR_REQUEST = -32600
ERR_METHOD = -32601


@pytest.fixture
def session(tmp_no_onedrive):
    """A handshaken client. Its working folder is empty; the marker path is not created."""
    work = tmp_no_onedrive / "work"
    work.mkdir()
    marker = tmp_no_onedrive / "marker.txt"
    env = dict(os.environ, RR_STANDIN_RECORD=str(marker))
    client = McpClient(STANDIN, env=env, cwd=work)
    client.handshake()
    client.work = work
    client.marker = marker
    try:
        yield client
    finally:
        assert client.close() == 0


def _assert_nothing_ran(client: McpClient) -> None:
    assert not client.marker.exists()
    assert list(client.work.iterdir()) == []
    assert not (client.work / "out").exists()


def _assert_next_is_ping(client: McpClient, rid: int) -> None:
    """The next line is the ping answer, so nothing else was written before it."""
    answer = client.read_json()
    assert answer["id"] == rid
    assert answer["result"] == {}


def _call(name: str) -> dict:
    return {"name": name, "arguments": {}}


def test_tools_call_without_id_gives_one_error_and_runs_nothing(session):
    session.send({"jsonrpc": "2.0", "method": "tools/call", "params": _call("drill")})
    answer = session.read_json()
    assert answer["id"] is None
    assert answer["error"]["code"] == ERR_REQUEST
    rid = session.request("ping")
    _assert_next_is_ping(session, rid)  # exactly one line for the bad message
    _assert_nothing_ran(session)


@pytest.mark.parametrize("tool", ["drill", "plant"])
@pytest.mark.parametrize("bad_id", [None, True, 1.0, {"a": 1}], ids=["null", "true", "float", "object"])
def test_tools_call_with_invalid_id_is_refused(session, tool, bad_id):
    session.send({"jsonrpc": "2.0", "id": bad_id, "method": "tools/call", "params": _call(tool)})
    answer = session.read_json()
    assert answer["id"] is None
    assert answer["error"]["code"] == ERR_REQUEST
    rid = session.request("ping")
    _assert_next_is_ping(session, rid)
    _assert_nothing_ran(session)


def test_message_without_jsonrpc_gives_invalid_request(session):
    session.send({"id": 7, "method": "ping"})
    answer = session.read_json()
    assert answer["error"]["code"] == ERR_REQUEST
    _assert_nothing_ran(session)


@pytest.mark.parametrize("version", ["1.0", "2", 2.0, None, ""], ids=["1.0", "2", "float", "null", "empty"])
def test_message_with_wrong_jsonrpc_gives_invalid_request(session, version):
    session.send({"jsonrpc": version, "id": 7, "method": "ping"})
    answer = session.read_json()
    assert answer["error"]["code"] == ERR_REQUEST
    _assert_nothing_ran(session)


@pytest.mark.parametrize("method", ["initialize", "tools/list", "ping", "no/such/method"])
def test_non_notification_method_without_id_gives_invalid_request(session, method):
    session.send({"jsonrpc": "2.0", "method": method})
    answer = session.read_json()
    assert answer["id"] is None
    assert answer["error"]["code"] == ERR_REQUEST
    rid = session.request("ping")
    _assert_next_is_ping(session, rid)  # one line only
    _assert_nothing_ran(session)


def test_notifications_initialized_with_id_is_an_unknown_method(session):
    session.send({"jsonrpc": "2.0", "id": 41, "method": "notifications/initialized"})
    answer = session.read_json()
    assert answer["id"] == 41
    assert answer["error"]["code"] == ERR_METHOD


@pytest.mark.parametrize("method", ["notifications/initialized", "notifications/cancelled",
                                    "notifications/unknown"])
def test_notification_without_id_gets_no_line(session, method):
    session.send({"jsonrpc": "2.0", "method": method})
    rid = session.request("ping")
    _assert_next_is_ping(session, rid)  # no line came between
    _assert_nothing_ran(session)
