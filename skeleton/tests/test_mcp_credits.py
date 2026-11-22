"""Credits example tests against the real Line_Server (task 2.18).

Every test handshakes first. A Credit_Tool_Call without ``confirm_credits`` true is
refused with ``NOT STARTED:``; the Stand_In ``kiro-cli`` (alone on PATH) is never
launched, so its marker stays absent, and no ``out`` folder is created. ``kiro-cli``
missing from PATH is a case too. ``plant`` is covered only when it is registered.

Validates: Requirements 4.1, 4.2, 4.3, 14.7
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: F401  (fixture)
from _mcp_standins import kiro_standin_dir, path_with_only

HERE = Path(__file__).resolve().parent
SKELETON = HERE.parent
LINE_SERVER = [sys.executable, "-m", "redrabbit.mcpserver"]


def _start(tmp: Path, *, with_standin: bool) -> McpClient:
    work = tmp / "work"
    work.mkdir()
    marker = tmp / "kiro-marker.txt"
    bin_dir = kiro_standin_dir(tmp / "bin", marker) if with_standin else (tmp / "bin")
    bin_dir.mkdir(exist_ok=True)
    env = dict(os.environ)
    env["PATH"] = path_with_only(bin_dir)
    env["PYTHONPATH"] = str(SKELETON) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    client = McpClient(LINE_SERVER, env=env, cwd=work)
    client.handshake()
    client.work = work
    client.marker = marker
    client.absent = tmp / "absent"
    return client


@pytest.fixture(params=[True, False], ids=["standin-on-path", "kiro-cli-missing"])
def client(request, tmp_no_onedrive):
    c = _start(tmp_no_onedrive, with_standin=request.param)
    try:
        yield c
    finally:
        assert c.close() == 0


def _tool_names(c: McpClient) -> list[str]:
    rid = c.request("tools/list")
    answer = c.read_json()
    assert answer["id"] == rid
    return [t["name"] for t in answer["result"]["tools"]]


def _call(c: McpClient, name: str, arguments: dict) -> dict:
    rid = c.request("tools/call", {"name": name, "arguments": arguments})
    answer = c.read_json()
    assert answer["id"] == rid
    return answer


def _assert_not_started(c: McpClient, answer: dict) -> None:
    assert "error" not in answer
    result = answer["result"]
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert text.startswith("NOT STARTED:"), text
    assert not c.marker.exists()
    assert list(c.work.iterdir()) == []
    assert not (c.work / "out").exists()
    assert not c.absent.exists()


def _base(c: McpClient) -> dict:
    d = str(c.absent)
    return {"repo": d, "spec": d, "rabbits": d}


def test_drill_default_gates_without_flag_is_not_started(client):
    answer = _call(client, "drill", _base(client))
    _assert_not_started(client, answer)


def test_drill_flag_false_is_not_started(client):
    answer = _call(client, "drill", dict(_base(client), confirm_credits=False))
    _assert_not_started(client, answer)


def test_drill_flag_as_string_true_is_not_started(client):
    answer = _call(client, "drill", dict(_base(client), confirm_credits="true"))
    _assert_not_started(client, answer)


def test_drill_explicit_reviewer_gate_without_flag_is_not_started(client):
    answer = _call(client, "drill", dict(_base(client), gates=["reviewer"]))
    _assert_not_started(client, answer)


def test_plant_flag_false_is_not_started(client):
    if "plant" not in _tool_names(client):
        pytest.skip("plant is not registered in this checkout")
    d = str(client.absent)
    answer = _call(client, "plant", {"repo": d, "spec": d, "out": d, "confirm_credits": False})
    _assert_not_started(client, answer)
