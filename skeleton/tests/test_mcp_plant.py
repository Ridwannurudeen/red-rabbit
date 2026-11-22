"""The conditional ``plant`` tool (task 5.6).

``tools/list`` has ``plant`` exactly when ``redrabbit.planter`` can be found. When it is
registered, a call with ``confirm_credits`` false or missing gives ``NOT STARTED:`` and the
Stand_In ``kiro-cli`` marker stays absent.

Validates: Requirements 4.1, 4.2, 5.1, 5.12, 5.13, 7.11, 14.7
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

from _mcp_client import McpClient, tmp_no_onedrive  # noqa: F401  (fixture)
from _mcp_standins import kiro_standin_dir, path_with_only

SKELETON = Path(__file__).resolve().parent.parent
LINE_SERVER = [sys.executable, "-m", "redrabbit.mcpserver"]
PLANTER = importlib.util.find_spec("redrabbit.planter") is not None


@pytest.fixture
def client(tmp_no_onedrive):
    tmp = tmp_no_onedrive
    work = tmp / "work"
    work.mkdir()
    marker = tmp / "kiro-marker.txt"
    bin_dir = kiro_standin_dir(tmp / "bin", marker)
    env = dict(os.environ)
    env["PATH"] = path_with_only(bin_dir)
    env["PYTHONPATH"] = str(SKELETON) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    c = McpClient(LINE_SERVER, env=env, cwd=work)
    c.handshake()
    c.marker = marker
    c.absent = tmp / "absent"
    try:
        yield c
    finally:
        assert c.close() == 0


def _names(c: McpClient) -> list[str]:
    rid = c.request("tools/list")
    answer = c.read_json()
    assert answer["id"] == rid
    return [t["name"] for t in answer["result"]["tools"]]


def test_plant_listed_exactly_when_planter_present(client):
    assert ("plant" in _names(client)) is PLANTER


@pytest.mark.skipif(not PLANTER, reason="redrabbit.planter is absent: plant is unregistered")
@pytest.mark.parametrize("extra", [{"confirm_credits": False}, {}])
def test_plant_without_confirmation_is_not_started(client, extra):
    d = str(client.absent)
    args = {"repo": d, "spec": d, "out": d, **extra}
    rid = client.request("tools/call", {"name": "plant", "arguments": args})
    answer = client.read_json()
    assert answer["id"] == rid
    result = answer["result"]
    assert result["isError"] is True
    assert result["content"][0]["text"].startswith("NOT STARTED:")
    assert not client.marker.exists()
    assert not client.absent.exists()
