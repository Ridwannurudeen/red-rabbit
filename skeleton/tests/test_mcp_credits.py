"""Credits example tests against the real Line_Server (task 2.18).

Every test handshakes first. A Credit_Tool_Call without ``confirm_credits`` true is
refused with ``NOT STARTED:``; the Stand_In ``kiro-cli`` (alone on PATH) is never
launched, so its marker stays absent, and no ``out`` folder is created. ``kiro-cli``
missing from PATH is a case too. ``plant`` is covered only when it is registered.

Validates: Requirements 4.1, 4.2, 4.3, 14.7
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
import time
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


# ---------------------------------------------------------------- the shared predicate


def test_server_credit_decision_equals_the_engine_predicate():
    """wiring Requirement 4.16: for every list of distinct gate names and for an absent
    ``gates``, the drill tool's decision is ``inputs.gates_spend_credits``."""
    from redrabbit import inputs
    from redrabbit.mcpserver import linetools

    for size in range(1, len(inputs.GATE_NAMES) + 1):
        for combo in itertools.permutations(inputs.GATE_NAMES, size):
            names = list(combo)
            assert linetools._drill_is_credit({"gates": names}) is inputs.gates_spend_credits(names)
    assert linetools._drill_is_credit({}) is inputs.gates_spend_credits(linetools.DEFAULT_GATES)


# ---------------------------------------------------------------- a confirmed call


FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
    "specs/s/requirements.md": (
        "# Requirements\n\n## Acceptance Criteria\n\n"
        "1. WHEN the value is read THEN the system SHALL give 1\n"
    ),
}


def _tool_dirs() -> list[Path]:
    """The folders git and its hooks need: on Windows Git's cmd, usr/bin (which holds
    sh.exe) and mingw64/bin where they exist; on POSIX /usr/bin and /bin."""
    if os.name != "nt":
        return [Path("/usr/bin"), Path("/bin")]
    real = Path(shutil.which("git"))
    root = next(p for p in real.parents if (p / "usr" / "bin" / "sh.exe").is_file())
    folders = [root / "cmd", root / "usr" / "bin", root / "mingw64" / "bin"]
    return [folder for folder in folders if folder.is_dir()]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_confirmed_default_gates_drill_starts_the_child_with_the_flag(tmp_no_onedrive):
    """wiring Requirement 14.27: a confirmed call with the default gates starts the child,
    the child does not exit 2 for want of ``--confirm-credits``, and the Stand_In
    ``kiro-cli`` (alone on PATH with git and its hook tools) records its launch."""
    from _gitutil import install_containment, make_repo, remove_tree

    tmp = tmp_no_onedrive
    repo, _ = make_repo(FILES)
    try:
        install_containment(repo)
        rabbits = tmp / "rabbits"
        rabbits.mkdir()
        (repo / "mod.py").write_text("VALUE = 2\n", encoding="utf-8", newline="\n")
        diff = subprocess.run(["git", "diff", "--", "mod.py"], cwd=repo, capture_output=True,
                              encoding="utf-8", errors="replace", check=True).stdout
        subprocess.run(["git", "checkout", "--", "mod.py"], cwd=repo, check=True,
                       capture_output=True, encoding="utf-8", errors="replace")
        with open(rabbits / "rabbit-1.diff", "w", encoding="utf-8", newline="") as fh:
            fh.write(diff)
        with open(rabbits / "rabbits.json", "w", encoding="utf-8") as fh:
            json.dump({"rabbits": [{"diff": "rabbit-1.diff", "criterion": "1",
                                    "description": "value becomes 2"}]}, fh)

        marker = tmp / "kiro-marker.txt"
        bin_dir = kiro_standin_dir(tmp / "bin", marker)
        tool_dirs = _tool_dirs()
        path = os.pathsep.join([str(bin_dir)] + [str(d) for d in tool_dirs])
        found = shutil.which("kiro-cli", path=path)
        assert found is not None and Path(found).parent == bin_dir, found
        assert shutil.which("git", path=path) is not None, path
        for folder in tool_dirs:
            assert "kiro" not in str(folder).lower(), folder
            assert not any(p.name.lower().startswith("kiro") for p in folder.iterdir()), folder
        work = tmp / "work"
        work.mkdir()
        env = dict(os.environ)
        env["PATH"] = path
        env["PYTHONPATH"] = str(SKELETON) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        out = tmp / "out"
        client = McpClient(LINE_SERVER, env=env, cwd=work)
        try:
            client.handshake()
            answer = _call(client, "drill", {
                "repo": str(repo), "spec": "specs/s", "rabbits": str(rabbits),
                "out": str(out), "confirm_credits": True, "wait_seconds": 0,
            })
            result = answer["result"]
            assert result["isError"] is False, result["content"][0]["text"]
            fields = json.loads(result["content"][0]["text"])
            deadline = time.monotonic() + 600
            while fields["state"] == "running":
                assert time.monotonic() < deadline, fields
                answer = _call(client, "drill_status",
                               {"job_id": fields["job_id"], "wait_seconds": 10})
                fields = json.loads(answer["result"]["content"][0]["text"])
            text = json.dumps(fields)
            assert fields.get("exit_code") != 2, text
            assert "--confirm-credits to confirm" not in text, text
            assert fields["state"] == "done", text
            assert (out / "drill-record.json").is_file()
            with open(out / "drill-record.json", encoding="utf-8") as fh:
                record = json.load(fh)
            assert "reviewer" in json.dumps(record)
            assert marker.exists(), "the Stand_In kiro-cli was not launched"
        finally:
            assert client.close() == 0
    finally:
        remove_tree(repo)
