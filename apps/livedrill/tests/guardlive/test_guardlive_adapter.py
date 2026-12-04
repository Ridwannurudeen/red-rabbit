"""The installed hook is an adapter over ``decide_kiro``: same stderr, same exit codes (spec live-break-guard).

These tests run the real hook on a tree that the test owns. The full regression files of the installed hook
(``test_kirohook.py``, ``test_kirohook_portable.py``, ``test_containment_properties.py``) run unchanged."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from redrabbit import _guard

GUARD = _guard.__file__


@pytest.fixture()
def world(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "notes.txt").write_text("x", encoding="utf-8")
    (root / "src" / "app.py").write_text("x", encoding="utf-8")
    live = tmp_path / "live"
    live.mkdir()
    (live / "rabbit-1").write_text("", encoding="utf-8")
    return root, live, tmp_path / "heartbeat"


def args(world, *extra):
    root, live, beat = world
    return ["--live-dir", str(live), "--heartbeat", str(beat), "--read-root", str(root), "--write-root", str(root / "src"), *extra]


def event(root, tool, tool_input):
    return json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(root)}).encode("utf-8")


CALLS = [
    ("read_file", {"path": "notes.txt"}),
    ("read_file", {"path": "missing.txt"}),
    ("read_file", {"path": "../outside.txt"}),
    ("read_file", {"path": "~/x"}),
    ("read_file", {"path": "//host/share/x"}),
    ("fs_write", {"path": "src/app.py"}),
    ("fs_write", {"path": "notes.txt"}),
    ("str_replace", {"path": "src/.git/config"}),
    ("fs_write", {"path": "src/NUL"}),
    ("execute_pwsh", {"command": "ls"}),
]


@pytest.mark.parametrize("tool,tool_input", CALLS)
def test_the_hook_prints_the_decision_it_exits_with(world, capsys, tool, tool_input):
    root = world[0]
    raw = event(root, tool, tool_input)
    code = _guard.kiro_main(args(world), raw)
    err = capsys.readouterr().err
    decision = _guard.decide_kiro(json.loads(raw), _guard.read_live(args(world)[1]), _guard.Roots(str(root), str(root / "src")))
    assert code == decision.code
    assert err == ("" if decision.message is None else "red-rabbit: " + decision.message + "\n")
    assert (code == 0) == (decision.message is None)


def test_the_hook_as_a_script_refuses_with_exit_2_and_its_line_on_stderr(world):
    root = world[0]
    done = subprocess.run([sys.executable, "-I", GUARD, "kiro", *args(world)], input=event(root, "execute_pwsh", {"command": "ls"}),
                          capture_output=True, timeout=60)
    assert done.returncode == 2
    assert done.stderr.decode("utf-8").replace("\r\n", "\n") == "red-rabbit: tool 'execute_pwsh' is not allowed while a rabbit is live\n"
    done = subprocess.run([sys.executable, "-I", GUARD, "kiro", *args(world)], input=event(root, "read_file", {"path": "notes.txt"}),
                          capture_output=True, timeout=60)
    assert (done.returncode, done.stderr) == (0, b"")


@pytest.mark.parametrize("raw", [b"", b"{", b"[1]", b'{"tool_name": 3}', b'{"tool_name":"read_file","tool_name":"x"}', b"\xff"])
def test_a_bad_event_fails_closed(world, capsys, raw):
    assert _guard.kiro_main(args(world), raw) == 2
    assert capsys.readouterr().err.startswith("red-rabbit: ")


def test_the_heartbeat_is_written_before_the_event_is_decoded(world):
    beat = world[2]
    assert _guard.kiro_main(args(world), b"\xff") == 2
    assert beat.exists()


def test_an_unreadable_live_directory_refuses(world, capsys):
    argv = args(world)
    argv[1] = str(world[0] / "no-such-live-dir")
    assert _guard.kiro_main(argv, event(world[0], "read_file", {"path": "notes.txt"})) == 2
    assert capsys.readouterr().err.startswith("red-rabbit: live list unreadable: ")


def test_an_empty_live_directory_allows_everything(world):
    for child in world[1].iterdir():
        child.unlink()
    assert _guard.kiro_main(args(world), event(world[0], "execute_pwsh", {"command": "ls"})) == 0


def test_the_host_provider_is_the_default_and_matches_the_access_layer(world):
    root = world[0]
    assert isinstance(_guard._HOST, _guard.HostFacts)
    assert _guard._contained(str(root), str(root / "notes.txt")) is True
    assert _guard._contained(str(root), str(root.parent)) is False
    assert _guard._read_allowed(str(root), {"tool_input": {"path": "notes.txt"}, "cwd": str(root)}) is None
    assert os.path.isabs(GUARD)
