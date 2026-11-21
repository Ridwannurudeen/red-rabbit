"""Slice task 5.5: a failed input check starts nothing and writes nothing.

Real temporary git repositories in the system temp dir. No test starts kiro-cli.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import stat
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import git
from _slice_world import AGENT_BYTES, AGENT_REL, NAME, World
from redrabbit import live

replay_module = importlib.import_module("redrabbit.replay")


def _fault_argv(world: World, fault: str) -> list[str]:
    argv = world.argv()
    if fault == "gate-name":
        return argv + ["--gates", "bogus"]
    if fault == "gate-twice":
        return argv + ["--gates", "examples", "examples", "reviewer"]
    if fault == "seed-twice":
        return argv + ["--seeds", "1", "1"]
    if fault == "kiro-empty-string":
        return argv + ["--kiro-cli", ""]
    if fault == "kiro-no-argument":
        return argv + ["--kiro-cli"]
    if fault == "repo-not-git":
        return argv + ["--repo", str(world.scratch)]
    if fault == "spec-missing":
        return argv + ["--spec", "specs/none"]
    if fault == "spec-outside":
        return argv + ["--spec", str(world.scratch)]
    if fault == "rabbits-missing":
        return argv + ["--rabbits", str(world.scratch / "nothing")]
    if fault == "no-manifest":
        (world.rabbits / "rabbits.json").unlink()
        return argv
    if fault == "unknown-criterion":
        path = world.rabbits / "rabbits.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["rabbits"][0]["criterion"] = "99"
        path.write_text(json.dumps(data), encoding="utf-8")
        return argv
    if fault == "agent-without-reviewer":
        return argv + ["--gates", "examples", "full"]
    if fault == "agent-outside-folder":
        return argv + ["--reviewer-agent", "mod.py"]
    if fault == "agent-untracked":
        return argv + ["--reviewer-agent", ".kiro/agents/nope.json"]
    raise AssertionError(fault)


FAULTS = [
    "gate-name", "gate-twice", "seed-twice", "kiro-empty-string", "kiro-no-argument",
    "repo-not-git", "spec-missing", "spec-outside", "rabbits-missing", "no-manifest",
    "unknown-criterion", "agent-without-reviewer", "agent-outside-folder", "agent-untracked",
]


# Feature: slice, Property 12: A failed input check starts nothing and writes nothing
@settings(max_examples=10, deadline=None)
@given(fault=st.sampled_from(FAULTS))
def test_failed_input_check_starts_nothing(fault):
    """**Validates: Requirements 1.7, 1.8, 1.10, 2.1, 2.2, 2.3, 2.4, 2.5, 2.8, 7.3, 7.4, 15.6**"""
    world = World()
    os.environ["RR_STANDIN_MODE"] = "block"
    os.environ["RR_STANDIN_OUT"] = str(world.log)
    try:
        argv = _fault_argv(world, fault)
        agent_file = world.repo / AGENT_REL
        before = agent_file.read_bytes()
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stderr(buffer):
                code = replay_module.main(argv)
        except SystemExit as exc:  # argparse refusal
            code = exc.code
        err = buffer.getvalue()
        assert code == 2
        if fault.startswith("kiro"):
            assert "--kiro-cli" in err
        assert world.worktrees() == 1
        assert live.read_live(world.repo).state == "empty"
        assert not world.out.exists()
        assert world.launches() == []
        assert agent_file.read_bytes() == before == AGENT_BYTES
    finally:
        os.environ.pop("RR_STANDIN_MODE", None)
        os.environ.pop("RR_STANDIN_OUT", None)
        world.close()


def test_write_capable_agent_is_refused(monkeypatch, capsys):
    world = World()
    world.env(monkeypatch)
    try:
        writable = {"name": NAME, "tools": ["read", "write"]}
        rel = ".kiro/agents/writer.json"
        target = world.repo / rel
        target.write_text(json.dumps(writable), encoding="utf-8")
        git(world.repo, "add", rel)
        git(world.repo, "commit", "-q", "-m", "writer")
        mode = stat.S_IMODE(target.stat().st_mode)
        before = target.read_bytes()
        argv = world.argv() + ["--reviewer-agent", rel]
        code = replay_module.main(argv)
        err = capsys.readouterr().err
        assert code == 2
        assert "read-only" in err
        assert world.launches() == []
        assert world.worktrees() == 1
        assert not world.out.exists()
        assert target.read_bytes() == before
        assert stat.S_IMODE(target.stat().st_mode) == mode
    finally:
        world.close()


def test_fixture_paths_are_what_the_tests_assume():
    assert Path(AGENT_REL).name == f"{NAME}.json"