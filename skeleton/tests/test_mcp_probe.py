"""Handshake_Probe example tests (task 1.15).

Every session here is driven by the probe, which performs the handshake
(initialize, then notifications/initialized) before tools/list.

The Line_Server (`python -m redrabbit.mcpserver`) has an empty tool list until
task 2.3, so the exact-list assertion compares the probe with the tools that
the Line_Server itself lists, and the stand-in server
`_mcp_standin_server.py` pins a known non-empty list.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from redrabbit.mcpserver.probe import main, run_probe

TESTS = Path(__file__).resolve().parent
SKELETON = TESTS.parent
STANDIN = str(TESTS / "_mcp_standin_server.py")
OTHER_APP_TOOLS = {"guard_drill", "guard_status", "guard_summary"}


@pytest.fixture(autouse=True)
def _pythonpath(monkeypatch):
    existing = os.environ.get("PYTHONPATH")
    value = str(SKELETON) + (os.pathsep + existing if existing else "")
    monkeypatch.setenv("PYTHONPATH", value)


def _script(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "standin.py"
    path.write_text(body, encoding="utf-8", newline="\n")
    return [sys.executable, str(path)]


def _listed_by_server(argv: list[str]) -> list[str]:
    """Do the handshake by hand and return the names tools/list gives."""
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    data = "".join(json.dumps(m) + "\n" for m in lines)
    done = subprocess.run(argv, input=data, capture_output=True,
                          encoding="utf-8", errors="replace", timeout=60)
    answers = [json.loads(x) for x in done.stdout.splitlines() if x.strip()]
    tools = next(a for a in answers if a.get("id") == 2)["result"]["tools"]
    return [t["name"] for t in tools]


def test_line_server_lists_exactly_its_own_tools():
    argv = [sys.executable, "-m", "redrabbit.mcpserver"]
    result = run_probe(argv, timeout=30.0)
    assert result.ok, result.problems
    assert result.problems == ()
    assert list(result.tool_names) == _listed_by_server(argv)
    assert not (set(result.tool_names) & OTHER_APP_TOOLS)


def test_standin_server_tools_are_listed_exactly():
    result = run_probe([sys.executable, STANDIN], timeout=30.0)
    assert result.ok, result.problems
    assert result.server_name == "redrabbit-standin"
    assert result.server_version == "0.0.0"
    assert result.protocol_version
    assert set(result.tool_names) == {"hold", "say", "slowjob", "drill", "plant"}
    assert not (set(result.tool_names) & OTHER_APP_TOOLS)


def test_non_json_line_fails_with_named_problem(tmp_path):
    argv = _script(tmp_path, "import sys\nsys.stdin.readline()\n"
                             "print('hello, not json', flush=True)\n"
                             "sys.stdin.read()\n")
    result = run_probe(argv, timeout=10.0)
    assert result.ok is False
    assert any("not JSON" in p for p in result.problems)


def test_initialize_error_fails_with_named_problem(tmp_path):
    body = (
        "import sys, json\n"
        "req = json.loads(sys.stdin.readline())\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': req['id'],"
        " 'error': {'code': -32600, 'message': 'nope'}}), flush=True)\n"
        "sys.stdin.read()\n"
    )
    result = run_probe(_script(tmp_path, body), timeout=10.0)
    assert result.ok is False
    assert any("initialize" in p and "-32600" in p for p in result.problems)


def test_never_answering_command_times_out(tmp_path):
    argv = _script(tmp_path, "import sys\nsys.stdin.read()\n")
    result = run_probe(argv, timeout=1.0)
    assert result.ok is False
    assert any("no line arrived within 1 seconds" in p for p in result.problems)


def test_early_exit_fails_with_named_problem(tmp_path):
    argv = _script(tmp_path, "import sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    result = run_probe(argv, timeout=10.0)
    assert result.ok is False
    assert any("closed standard output" in p or "closed standard input" in p
               for p in result.problems)
    assert any("exited with code 3" in p for p in result.problems)


def test_missing_command_points_to_absolute_path_fallback():
    result = run_probe(["redrabbit-no-such-command-xyz"], timeout=5.0)
    assert result.ok is False
    assert len(result.problems) == 1
    assert "command not found" in result.problems[0]
    assert "absolute path" in result.problems[0]


def test_main_exits_0_on_pass_and_prints_tools(capsys):
    code = main([sys.executable, STANDIN])
    out = capsys.readouterr().out
    assert code == 0
    assert out.rstrip().endswith("PASS")
    assert "server: redrabbit-standin 0.0.0" in out
    assert "tool: hold" in out


def test_main_exits_1_on_failure(capsys):
    code = main(["redrabbit-no-such-command-xyz"])
    out = capsys.readouterr().out
    assert code == 1
    assert out.rstrip().endswith("FAIL")
    assert "absolute path" in out


def test_main_exits_2_without_command(capsys):
    assert main([]) == 2
    assert "usage" in capsys.readouterr().err
