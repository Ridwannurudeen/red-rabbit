"""Slice task 7.5: the drill command needs ``--confirm-credits`` for a gate that starts kiro-cli.

Real temporary repositories under the system temp directory; ``kiro-cli`` is the
``VERDICT_STANDIN`` script given with ``--kiro-cli``, which appends one line per launch to
its log (the launch marker). No test starts the real ``kiro-cli``.

Validates: slice Requirements 17.1 to 17.10.
"""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import itertools
import os
import shutil
import sys
import uuid
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _slice_world import World
from redrabbit import containment, drillcmd, gate, inputs, live
from redrabbit.inputs import CREDIT_GATES, GATE_NAMES, gates_spend_credits
from redrabbit.mcpserver import linetools
from redrabbit.replay import main as redrabbit_main

CREDITS_LINE = (
    "drill starts kiro-cli and costs credits. Nothing was started. "
    "Run it again with --confirm-credits to confirm."
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")


def _run(argv, capsys):
    code = redrabbit_main(argv)
    cap = capsys.readouterr()
    return code, cap.out, cap.err


@pytest.fixture()
def world(monkeypatch):
    w = World()
    w.env(monkeypatch)
    yield w
    w.close()


def _assert_refused(w: World, code: int, out: str, gates: list[str]) -> None:
    """The Credits_Refusal: exit 2, the Credit_Plan, nothing started, nothing written."""
    assert code == 2, out
    lines = out.splitlines()
    assert lines[-1] == CREDITS_LINE
    assert f"gates: {' '.join(gates)}" in lines
    credit = [g for g in gates if g in CREDIT_GATES]
    assert f"credit gates: {' '.join(credit)}" in lines
    assert "reviewer" in credit
    assert any(line.startswith("repo: ") for line in lines)
    assert f"spec folder: {w.repo / 'specs' / 's'}" in lines or any(
        line.startswith("spec folder: ") and line.rstrip("/\\").endswith("s") for line in lines)
    assert f"base commit: {w.sha[:12]}" in lines
    assert "rabbits: 2" in lines
    assert any(line.startswith("kiro-cli: ") for line in lines)
    assert not w.log.exists(), "the Stand_In kiro-cli was launched"
    assert w.launches() == []
    assert w.worktrees() == 1
    assert live.read_live(w.repo).state == "empty"
    assert not w.out.exists()


# ------------------------------------------------------------------ the shared predicate


def test_credit_gates_is_reviewer_only():
    assert CREDIT_GATES == ("reviewer",)
    assert drillcmd.CREDITS_LINE == CREDITS_LINE


def test_every_subset_of_gate_names():
    for size in range(len(GATE_NAMES) + 1):
        for combo in itertools.permutations(GATE_NAMES, size):
            names = list(combo)
            assert gates_spend_credits(names) is ("reviewer" in names)
            assert linetools._drill_is_credit({"gates": names}) is gates_spend_credits(names)
    assert linetools._drill_is_credit({}) is gates_spend_credits(drillcmd.DEFAULT_GATES) is True


def test_gates_outside_credit_gates_are_pytest_gates():
    """A gate that is not a Credit_Gate must be one that starts no kiro-cli (17.10)."""
    for name in GATE_NAMES:
        if name not in CREDIT_GATES:
            assert name in gate.PYTEST_GATES, name


def test_predicate_reads_no_environment(monkeypatch):
    for key in ("RR_CONFIRM_CREDITS", "REDRABBIT_CONFIRM_CREDITS", "CONFIRM_CREDITS"):
        monkeypatch.setenv(key, "1")
    assert gates_spend_credits(["reviewer"]) is True
    assert gates_spend_credits(["examples", "full"]) is False


def _calls_in(func) -> set[str]:
    tree = ast.parse(inspect.getsource(func).lstrip())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                names.add(f.id)
            elif isinstance(f, ast.Attribute):
                names.add(f.attr)
        if isinstance(node, ast.Attribute) and node.attr in ("environ", "getenv"):
            names.add(node.attr)
    return names


def test_credits_path_has_no_prompt_and_no_environment_read():
    for func in (drillcmd.run_drill, drillcmd.plan_text, drillcmd.prepare,
                 inputs.gates_spend_credits):
        found = _calls_in(func)
        assert "input" not in found, func.__name__
        assert "environ" not in found and "getenv" not in found, func.__name__
    source = inspect.getsource(drillcmd)
    assert "input(" not in source


def test_only_inputs_names_reviewer_as_the_credit_gate():
    """No second rule: linetools and drillcmd ask the shared predicate."""
    assert "gates_spend_credits" in inspect.getsource(linetools._drill_is_credit)
    assert '"reviewer" in' not in inspect.getsource(linetools._drill_is_credit)
    assert "gates_spend_credits(plan.gates)" in inspect.getsource(drillcmd.run_drill)


# Feature: slice, Property 17: An unconfirmed credit spend starts nothing and writes nothing
@settings(max_examples=100, deadline=None)
@given(names=st.lists(st.sampled_from(GATE_NAMES), unique=True, max_size=len(GATE_NAMES)))
def test_property_17_predicate_and_tool_agree(names):
    """**Validates: Requirements 17.1, 17.2**"""
    assert gates_spend_credits(names) is ("reviewer" in names)
    assert linetools._drill_is_credit({"gates": names}) is gates_spend_credits(names)
    assert gates_spend_credits(tuple(names)) is gates_spend_credits(list(names))


# ------------------------------------------------------------------ the parser and plan


def test_flag_takes_no_value_and_defaults_to_false():
    import argparse

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    drillcmd.add_subparsers(sub)
    base = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
    assert parser.parse_args(base).confirm_credits is False
    assert parser.parse_args(base + ["--confirm-credits"]).confirm_credits is True
    with pytest.raises(SystemExit):
        parser.parse_args(base + ["--confirm-credits=yes"])


# ------------------------------------------------------------------ refusal examples


def test_default_gates_without_flag_is_refused(world, capsys):
    code, out, err = _run(world.argv(agent=False, confirm=False), capsys)
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))
    assert err == ""


def test_default_gates_with_reviewer_agent_without_flag_is_refused(world, capsys):
    code, out, _ = _run(world.argv(confirm=False), capsys)
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))


def test_reviewer_gate_without_flag_is_refused(world, capsys):
    code, out, _ = _run(world.argv("--gates", "reviewer", confirm=False), capsys)
    _assert_refused(world, code, out, ["reviewer"])


def test_refusal_does_not_reach_containment(world, monkeypatch, capsys):
    def boom(*_a, **_k):
        raise AssertionError("containment.verify must not run on the refusal path")

    monkeypatch.setattr(containment, "verify", boom)
    monkeypatch.setattr(containment, "snapshot_remotes", boom)
    code, out, _ = _run(world.argv(confirm=False), capsys)
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))


@pytest.mark.parametrize("confirm", [False, True])
def test_faulty_input_gives_the_input_message_and_no_plan(world, capsys, confirm):
    argv = world.argv(confirm=confirm)
    argv[argv.index("--spec") + 1] = "specs/missing"
    code, out, err = _run(argv, capsys)
    assert code == 2
    assert CREDITS_LINE not in out and "credit gates:" not in out
    assert "error" in err.lower()
    assert not world.log.exists() and not world.out.exists()


@pytest.mark.parametrize("stdin_text", [None, "y\n", "yes\n"])
def test_no_bypass_through_standard_input(world, monkeypatch, capsys, stdin_text):
    if stdin_text is None:
        closed = io.StringIO()
        closed.close()
        monkeypatch.setattr(sys, "stdin", closed)
    else:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    code, out, _ = _run(world.argv(confirm=False), capsys)
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))


@pytest.mark.parametrize("value", ["1", "true", "yes"])
def test_no_bypass_through_environment(world, monkeypatch, capsys, value):
    for key in ("RR_CONFIRM_CREDITS", "REDRABBIT_CONFIRM_CREDITS", "CONFIRM_CREDITS",
                "RED_RABBIT_CONFIRM_CREDITS", "KIRO_CONFIRM_CREDITS"):
        monkeypatch.setenv(key, value)
    code, out, _ = _run(world.argv(confirm=False), capsys)
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))


def test_namespace_without_the_attribute_is_not_confirmed(world, capsys):
    """A caller that builds its own Namespace without confirm_credits is read as unconfirmed."""
    import argparse

    ns = argparse.Namespace(
        repo=world.repo, spec=Path("specs/s"), rabbits=world.rabbits, out=world.out,
        gates=list(drillcmd.DEFAULT_GATES), seeds=[0], reviewer_agent=None,
        kiro_cli=[sys.executable, str(world.standin)],
    )
    code = drillcmd.run_drill(ns)
    out = capsys.readouterr().out
    _assert_refused(world, code, out, list(drillcmd.DEFAULT_GATES))


# ------------------------------------------------------------------ confirmed or not needed


def test_default_gates_with_flag_runs_and_starts_the_standin(world, capsys):
    code, out, err = _run(world.argv(), capsys)
    assert code == 0, err
    assert CREDITS_LINE not in out
    assert world.launches(), "the Stand_In was not started"
    assert (world.out / "drill-record.json").is_file()
    assert world.worktrees() == 1


@pytest.mark.parametrize("confirm", [False, True])
def test_pytest_gates_run_with_or_without_flag(world, capsys, confirm):
    code, out, err = _run(world.argv("--gates", "examples", "full", agent=False,
                                     confirm=confirm), capsys)
    assert code == 0, err
    assert CREDITS_LINE not in out
    assert not world.log.exists(), "kiro-cli must not start for the pytest gates"
    assert (world.out / "drill-record.json").is_file()


# ------------------------------------------------------------------ Property 17 with git


_REVIEWER_LISTS = st.one_of(
    st.none(),
    st.lists(st.sampled_from(GATE_NAMES), unique=True, min_size=1).filter(
        lambda names: "reviewer" in names),
)
_KIRO_CLI = st.sampled_from(["standin", "kiro-cli", "two-part"])


@pytest.fixture(scope="module")
def shared_world():
    """One repository for the Property 17 examples. A refused run writes nothing into it."""
    w = World(scratch_name="rr-test-credits-")
    saved = {k: os.environ.get(k) for k in ("RR_STANDIN_MODE", "RR_STANDIN_OUT")}
    os.environ["RR_STANDIN_MODE"] = "block"
    os.environ["RR_STANDIN_OUT"] = str(w.log)
    try:
        yield w
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        w.close()


def _captured(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = redrabbit_main(argv)
    return code, out.getvalue(), err.getvalue()


def _argv(w: World, gates, agent: bool, kiro: str, out: Path, confirm: bool) -> list[str]:
    argv = ["drill", "--repo", str(w.repo), "--spec", "specs/s",
            "--rabbits", str(w.rabbits), "--out", str(out)]
    if gates is not None:
        argv += ["--gates", *gates]
    if agent:
        argv += ["--reviewer-agent", ".kiro/agents/my-reviewer.json"]
    if kiro == "standin":
        argv += ["--kiro-cli", sys.executable, str(w.standin)]
    elif kiro == "two-part":
        argv += ["--kiro-cli", sys.executable, str(w.standin), "extra"]
    # "kiro-cli": the default prefix. The refusal comes first, so nothing is looked up.
    if confirm:
        argv.append("--confirm-credits")
    return argv


# Feature: slice, Property 17: An unconfirmed credit spend starts nothing and writes nothing
@settings(max_examples=10, deadline=None)
@given(gates=_REVIEWER_LISTS, agent=st.booleans(), kiro=_KIRO_CLI)
def test_property_17_unconfirmed_credit_spend_is_refused(shared_world, gates, agent, kiro):
    """**Validates: Requirements 17.2, 17.3, 17.4, 17.5, 17.7**"""
    w = shared_world
    out = w.scratch / f"out-{uuid.uuid4().hex}"
    code, printed, _ = _captured(_argv(w, gates, agent, kiro, out, confirm=False))
    selected = list(drillcmd.DEFAULT_GATES) if gates is None else list(gates)
    assert code == 2, printed
    lines = printed.splitlines()
    assert lines[-1] == CREDITS_LINE
    assert f"gates: {' '.join(selected)}" in lines
    assert "reviewer" in lines[lines.index(f"gates: {' '.join(selected)}") + 1]
    assert not w.log.exists()
    assert w.worktrees() == 1
    assert live.read_live(w.repo).state == "empty"
    assert not out.exists()


# Feature: slice, Property 17: An unconfirmed credit spend starts nothing and writes nothing
@settings(max_examples=10, deadline=None)
@given(gates=st.lists(st.sampled_from(["examples", "full"]), unique=True, min_size=1),
       confirm=st.booleans())
def test_property_17_pytest_gate_lists_run_as_before(shared_world, gates, confirm):
    """**Validates: Requirements 17.6**"""
    w = shared_world
    out = w.scratch / f"out-{uuid.uuid4().hex}"
    code, printed, err = _captured(_argv(w, gates, False, "standin", out, confirm=confirm))
    assert code == 0, err
    assert CREDITS_LINE not in printed
    assert (out / "drill-record.json").is_file()
    assert not w.log.exists()
    assert w.worktrees() == 1
    assert live.read_live(w.repo).state == "empty"
