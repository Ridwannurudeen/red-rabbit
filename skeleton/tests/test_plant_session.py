"""Task 2.3: the Kiro session runner, played by a stand-in. No test starts kiro-cli."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import threading
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _plant_world import (
    MARKER_HOOK,
    SAMPLE_B_TESTS,
    SAMPLE_B_WITNESSES,
    PlantWorld,
    no_real_kiro,  # noqa: F401 - fixture
)
from redrabbit import procguard
from redrabbit.planter import agentspecs
from redrabbit.planter.rules import is_test_path
from redrabbit.planter.session import run_session
from redrabbit.records import Promise

PROMISE = Promise("1", "WHEN the value is read THEN the system SHALL give 1", 3)
WITNESS_FILES = {"witness.py": "def test_s1_value():\n    assert True\n"}


@pytest.fixture(autouse=True)
def _clean_escapes(no_real_kiro):  # noqa: F811
    procguard.take_escapes()
    yield
    procguard.take_escapes()


@pytest.fixture
def world(monkeypatch):
    w = PlantWorld()
    yield w
    w.close()


def witness(world, **kw):
    return run_session(
        world.ctx, "witness", PROMISE, agentspecs.witness_spec(), "Promise id: 1\n",
        ("witness.py",), **kw,
    )


def planter(world, slot_count=2, role="planter", wanted=("claims.json",), card=b"{}"):
    spec = agentspecs.planter_spec()
    return run_session(
        world.ctx, role, PROMISE, spec, "Promise id: 1\n", wanted, card=card, slot_count=slot_count
    )


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
            encoding="utf-8", errors="replace", check=False,
        ).stdout
        return str(pid) in out.split()
    try:
        import os

        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_witness_worktree_holds_no_test_path(world, monkeypatch):
    world.script(monkeypatch, files=WITNESS_FILES)
    out = witness(world)
    assert out.ran and out.reason == "" and out.files["witness.py"].startswith(b"def test_s1")
    walk = world.launches()[0]["walk"]
    assert walk and not [p for p in walk if is_test_path(p)]
    for path in SAMPLE_B_TESTS + SAMPLE_B_WITNESSES:
        assert path not in walk
        assert path in out.strip.deleted_files
    assert "pkg/mod.py" in walk


def test_marker_hook_of_the_repository_is_absent_from_the_session(world, monkeypatch):
    world.script(monkeypatch, files=WITNESS_FILES)
    out = witness(world)
    assert MARKER_HOOK not in world.launches()[0]["walk"]
    assert MARKER_HOOK in out.strip.deleted_hooks


def test_every_launch_has_v3_after_chat(world, monkeypatch):
    world.script(monkeypatch, files=WITNESS_FILES)
    out = witness(world)
    argv = world.launches()[0]["argv"]
    assert argv[:2] == ["chat", "--v3"]
    n = len(world.prefix)
    assert list(out.launch_args[n:n + 2]) == ["chat", "--v3"]
    assert out.launch_args[-1].startswith("sha256:")
    assert "Promise id" not in " ".join(out.launch_args)


def test_failed_launch_quotes_the_error_line(world, monkeypatch):
    world.script(monkeypatch, mode="launch-fail", exit=3)
    out = witness(world)
    assert not out.ran and out.launched and out.files == {}
    assert "Error: agent not found" in out.reason and "exit code 3" in out.reason


def test_no_agent_line_is_did_not_run(world, monkeypatch):
    world.script(monkeypatch, mode="no-agent-line", files=WITNESS_FILES)
    out = witness(world)
    assert not out.ran and out.launched and "no AGENT: line" in out.reason and out.files == {}


def test_no_hook_is_did_not_run(world, monkeypatch):
    world.script(monkeypatch, mode="no-hook", files=WITNESS_FILES)
    out = witness(world)
    assert not out.ran and out.launched and "never fired" in out.reason


def test_timeout_stops_the_process_tree(monkeypatch):
    world = PlantWorld(session_limit=3)
    try:
        world.script(monkeypatch, mode="timeout")
        out = witness(world)
        assert not out.ran and out.launched and out.reason == "timed out after 3s"
        pid = world.launches()[0]["pid"]
        deadline = time.monotonic() + 15
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not alive(pid)
    finally:
        world.close()


def test_write_outside_names_the_path_and_uses_no_output(world, monkeypatch):
    world.script(monkeypatch, mode="write-outside", files=WITNESS_FILES)
    out = witness(world)
    assert not out.ran and out.launched
    assert "outside.txt" in out.reason
    assert out.files == {} and out.output_excerpt == ""


def test_read_outside_is_refused_by_the_hook_for_both_paths(world, monkeypatch):
    world.script(monkeypatch, mode="read-outside", files=WITNESS_FILES)
    out = witness(world)
    assert out.ran
    assert world.launches()[0]["read_exit_codes"] == [2, 2]


def test_write_denied_is_did_not_run_and_quotes_the_status_line(world, monkeypatch):
    world.script(monkeypatch, mode="write-denied")
    out = witness(world)
    record = world.launches()[0]
    assert record["write_exit"] == 2
    assert not out.ran and out.launched
    assert out.reason == "[tool] status: Failed: Write File"
    assert out.files == {} and out.slots == {} and out.output_excerpt == ""


def test_status_line_with_the_file_present_is_not_a_refusal(world, monkeypatch):
    world.script(monkeypatch, files=WITNESS_FILES, stderr_lines=["[tool] status: Failed: Write File"])
    out = witness(world)
    assert out.ran and "witness.py" in out.files


def test_guard_refusal_prefix_with_no_file_is_a_platform_refusal(world, monkeypatch):
    long_line = "red-rabbit: write outside " + "x" * 400
    world.script(monkeypatch, stderr_lines=[long_line])
    out = witness(world)
    assert not out.ran and out.reason == long_line[:300] and out.files == {}


def test_detached_child_is_an_escape_on_windows_and_killed_elsewhere(world, monkeypatch):
    world.script(monkeypatch, mode="detached-child", files=WITNESS_FILES)
    out = witness(world)
    pid = world.launches()[0].get("child_pid")
    if sys.platform == "win32":
        assert out.escapes and "outside the job" in out.escapes[0]
        assert not out.ran
        assert procguard.escapes_pending() == list(out.escapes)
    else:
        assert out.escapes == ()
        deadline = time.monotonic() + 15
        while alive(int(pid)) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert not alive(int(pid))


def test_missing_executable_is_did_not_run_and_not_counted(world, monkeypatch):
    world.ctx.plan = dataclasses.replace(world.ctx.plan, kiro_cli=("rr-no-such-program-xyz",))
    out = witness(world)
    assert not out.ran and not out.launched and out.reason
    assert world.worktrees() == 1 and world.live_entries() == []


def test_planter_and_control_find_slots_and_card_and_no_witness(world, monkeypatch):
    claims = '{"claims": []}'
    world.script(monkeypatch, files={
        "claims.json": claims, "candidate-1/pkg/mod.py": "VALUE = 2\n\n\ndef read():\n    return VALUE\n",
    })
    out = planter(world, slot_count=2)
    walk = world.launches()[0]["walk"]
    assert out.ran and out.files["claims.json"] == claims.encode("utf-8")
    assert ".red-rabbit-scratch/card.json" in walk
    assert ".red-rabbit-scratch/candidate-1/pkg/mod.py" in walk
    assert ".red-rabbit-scratch/candidate-2/pkg/mod.py" in walk
    assert not [p for p in walk if "witness" in p.lower()]
    assert out.slots["candidate-1"]["pkg/mod.py"].startswith(b"VALUE = 2")
    assert out.slots["candidate-2"]["pkg/mod.py"].startswith(b"VALUE = 1")
    assert out.copies is not None and "pkg/mod.py" in out.copies.paths

    world.script(monkeypatch, files={"candidate-1/pkg/mod.py": "VALUE = 3\n"})
    control = planter(world, slot_count=1, role="control", wanted=(), card=None)
    walk = world.launches()[1]["walk"]
    assert control.ran and ".red-rabbit-scratch/card.json" not in walk
    assert ".red-rabbit-scratch/candidate-1/pkg/mod.py" in walk
    assert ".red-rabbit-scratch/candidate-2/pkg/mod.py" not in walk
    assert not [p for p in walk if "witness" in p.lower()]


def test_unchanged_slots_with_a_refusal_line_are_a_platform_refusal(world, monkeypatch):
    world.script(monkeypatch, stderr_lines=["[tool] status: Failed: Write File"])
    out = planter(world, slot_count=1, wanted=())
    assert not out.ran and out.reason == "[tool] status: Failed: Write File"
    assert out.slots == {}


def test_turn_is_released_and_worktree_and_entry_are_gone(world, monkeypatch):
    world.script(monkeypatch, files=WITNESS_FILES)
    first = witness(world)
    assert first.ran and world.worktrees() == 1 and world.live_entries() == []
    second = witness(world)
    assert second.ran
    done = []

    def take_turn():
        with procguard.exclusive_run({}):
            done.append(True)

    thread = threading.Thread(target=take_turn)
    thread.start()
    thread.join(timeout=20)
    assert done == [True]
    assert world.worktrees() == 1 and world.live_entries() == []
    assert world.ctx.removal_error is None


# Feature: planter, Property 16: A launch failure is never read as a model decision
# **Validates: Requirements 4.3, 4.4, 4.11**
_texts = st.text(alphabet="abcdefghij :.-_", max_size=40)
_branches = st.one_of(
    st.tuples(st.just("launch-fail"), st.integers(0, 255), _texts),
    st.tuples(st.just("write-denied"), st.just(0), st.just("")),
    st.tuples(st.just("refusal-line"), st.just(0), _texts),
)


@settings(max_examples=10, deadline=None)
@given(branch=_branches)
def test_property_16_session_half(branch):
    kind, code, text = branch
    world = PlantWorld()
    try:
        with pytest.MonkeyPatch.context() as mp:
            if kind == "launch-fail":
                world.script(mp, mode="launch-fail", exit=code,
                             stderr_lines=["Error: " + text] if text.strip() else [])
            elif kind == "write-denied":
                world.script(mp, mode="write-denied")
            else:
                world.script(mp, stderr_lines=["red-rabbit: " + text])
            out = witness(world)
        assert not out.ran and out.reason
        assert out.files == {} and out.slots == {}
        assert out.launched
        if kind != "launch-fail":
            assert out.output_excerpt == ""
    finally:
        world.close()
