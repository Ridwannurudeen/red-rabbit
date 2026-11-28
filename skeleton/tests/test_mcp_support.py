"""Smoke tests for the MCP codec and the test support files."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time

import pytest
from hypothesis import given, settings, strategies as st

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: F401  (fixture)
from _mcp_standins import kiro_standin_dir, write_slow_child
from redrabbit.mcpserver import protocol
from redrabbit.mcpserver.consts import MAX_LINE_BYTES


def test_is_request_id_refuses_booleans_and_floats():
    assert protocol.is_request_id("a") and protocol.is_request_id(3)
    for bad in (True, False, None, 1.0, {}, []):
        assert not protocol.is_request_id(bad)


def test_encode_line_escapes_separators_and_ends_with_lf_alone():
    raw = protocol.encode_line({"t": "a\u2028b\u2029c\nd\r"})
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1 and b"\r" not in raw
    assert "\u2028" not in raw.decode("utf-8")
    assert json.loads(raw)["t"] == "a\u2028b\u2029c\nd\r"


# Feature: wiring, Property 1: encode_line then decode_line round trips
@settings(max_examples=100, deadline=None)
@given(st.dictionaries(st.text(), st.text(), max_size=5))
def test_round_trip(msg):
    raw = protocol.encode_line(msg)
    assert raw.count(b"\n") == 1
    assert protocol.decode_line(raw[:-1]) == msg


def test_decode_line_errors():
    for raw in (b"{", b"\xff\xfe"):
        with pytest.raises(protocol.LineError) as info:
            protocol.decode_line(raw)
        assert info.value.code == protocol.ERR_PARSE


def test_line_reader_bounds_and_recovers():
    data = b"ok\n" + b"x" * 50 + b"\nnext\nlast"
    rd = protocol.LineReader(io.BytesIO(data), max_bytes=10)
    assert rd.read() == b"ok"
    with pytest.raises(protocol.OverlongLine):
        rd.read()
    assert rd.read() == b"next"
    assert rd.read() == b"last"
    assert rd.read() is None
    assert MAX_LINE_BYTES == 1_048_576


def test_responses_and_codes():
    assert protocol.ERR_NOT_INITIALIZED == -32002
    assert protocol.error_response(None, -32600, "m")["error"]["code"] == -32600
    assert protocol.result_response(1, {})["result"] == {}


def test_tmp_fixture_is_outside_onedrive(tmp_no_onedrive):
    assert tmp_no_onedrive.is_dir()


def test_standins(tmp_no_onedrive):
    marker = tmp_no_onedrive / "launched.txt"
    folder = kiro_standin_dir(tmp_no_onedrive / "bin", marker)
    assert not marker.exists()
    name = "kiro-cli.exe" if os.name == "nt" else "kiro-cli"
    done = subprocess.run([str(folder / name), "hello"], capture_output=True,
                          encoding="utf-8", errors="replace", timeout=30)
    assert done.returncode == 0 and marker.read_text(encoding="utf-8").strip() == "hello"

    beat = tmp_no_onedrive / "beat.txt"
    argv = write_slow_child(tmp_no_onedrive / "slow", beat)
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace",
                            start_new_session=(os.name != "nt"))
    try:
        deadline = time.time() + 15
        while not beat.exists() and time.time() < deadline:
            time.sleep(0.1)
        assert beat.exists()
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        for s in (proc.stdout, proc.stderr):
            s.close()


def test_client_round_trip_with_echo_server(tmp_no_onedrive):
    script = tmp_no_onedrive / "echo.py"
    script.write_text(
        "import sys\nfor line in sys.stdin.buffer:\n"
        "    sys.stdout.buffer.write(line); sys.stdout.buffer.flush()\n",
        encoding="utf-8")
    c = McpClient([sys.executable, str(script)])
    c.send({"a": 1})
    assert c.read_json() == {"a": 1}
    assert c.handshake()["method"] == "initialize"
    assert c.close() == 0
