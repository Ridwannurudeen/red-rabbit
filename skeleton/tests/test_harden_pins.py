"""Pin tests: every planter or Engine name that the hardener imports exists with the shape it uses.

Planter-owned names skip one by one with the reason ``planter capabilities not merged`` when the
name is absent. The Engine names that the hardener relies on and that no other lane owns never skip,
and neither do the ``gate.py`` pins. Nothing here starts ``kiro-cli``.
"""

from __future__ import annotations

import importlib
import inspect
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

SKIP_REASON = "planter capabilities not merged"
_MISSING = object()


def _params(func) -> tuple[str, ...]:
    return tuple(inspect.signature(func).parameters)


def planter_name(module: str, name: str):
    """A name that the planter adds or owns: skips, with the fixed reason, when it is absent."""
    try:
        mod = importlib.import_module(module)
    except ImportError:
        pytest.skip(SKIP_REASON)
    obj = getattr(mod, name, _MISSING)
    if obj is _MISSING:
        pytest.skip(SKIP_REASON)
    return obj


def engine_name(module: str, name: str):
    """An Engine name that must exist: a missing one is a failure."""
    obj = getattr(importlib.import_module(module), name, _MISSING)
    assert obj is not _MISSING, f"{module}.{name} is missing"
    return obj


# --- names that the planter adds to the Engine, or that live in the planter package ---------------

def test_guarded_run_parameters():
    func = planter_name("redrabbit.agents", "guarded_run")
    params = inspect.signature(func).parameters
    for name in ("read_root", "contained"):
        if name not in params:
            pytest.skip(SKIP_REASON)
    # the hardener passes these by position (the first five) and by keyword (the rest)
    assert _params(func)[:5] == ("repo", "worktree", "spec", "task_prompt", "timeout")
    for name in ("kiro_cli", "hook_python", "base_commit", "read_root", "contained"):
        assert params[name].kind is inspect.Parameter.KEYWORD_ONLY, name
    assert params["read_root"].default is None
    assert params["contained"].default is True


def test_agent_run_has_launched():
    import dataclasses

    run = planter_name("redrabbit.agents", "AgentRun")
    names = {f.name for f in dataclasses.fields(run)}
    if "launched" not in names:
        pytest.skip(SKIP_REASON)
    assert {"launched", "stdout", "stderr", "exit_code", "verdict", "reason", "agent_line"} <= names


def test_drill_live_worktree():
    func = planter_name("redrabbit.drill", "live_worktree")
    assert _params(func) == ("repo", "base_commit", "entry_id", "patch", "ledger")


def test_procguard_exclusive_run():
    func = planter_name("redrabbit.procguard", "exclusive_run")
    assert _params(func) == ("env",)


def test_procguard_escapes_pending():
    func = planter_name("redrabbit.procguard", "escapes_pending")
    assert _params(func) == ()
    assert isinstance(func(), list)


def test_launchfail_launch_failure():
    func = planter_name("redrabbit.launchfail", "launch_failure")
    assert _params(func) == ("exit_code", "stdout", "stderr")
    assert func(0, "model output", "") is None


def test_planter_rules_is_test_path():
    func = planter_name("redrabbit.planter.rules", "is_test_path")
    assert _params(func) == ("path",)
    assert func("tests/test_a.py") is True
    assert func("src/a.py") is False


def test_planter_claims_sanitize_promise_id():
    func = planter_name("redrabbit.planter.claims", "sanitize_promise_id")
    assert _params(func) == ("promise_id",)
    assert isinstance(func("p-1"), str)


def test_planterbridge_stage_names():
    bridge = importlib.import_module("redrabbit.hardener.planterbridge")
    assert bridge.PIPELINE_MODULE == "redrabbit.planter.pipeline"
    assert bridge.STAGE_WITNESS_PARAMS == ("ctx", "promise")
    assert bridge.STAGE_COMBINED_PARAMS == ("ctx",)
    assert bridge.STAGE_PLANTER_PARAMS == ("ctx", "promise")
    assert _params(bridge.PlanterBreeder.stage_witness) == ("self", "ctx", "promise")
    assert _params(bridge.PlanterBreeder.stage_combined) == ("self", "ctx")
    assert _params(bridge.PlanterBreeder.stage_planter) == ("self", "ctx", "promise")
    for stage, expected in (("stage_witness", bridge.STAGE_WITNESS_PARAMS),
                            ("stage_combined", bridge.STAGE_COMBINED_PARAMS),
                            ("stage_planter", bridge.STAGE_PLANTER_PARAMS)):
        func = planter_name(bridge.PIPELINE_MODULE, stage)
        assert _params(func) == expected, stage


def test_planterbridge_verify_pins_agree_with_the_planter():
    bridge = importlib.import_module("redrabbit.hardener.planterbridge")
    if not bridge.planter_available():
        pytest.skip(SKIP_REASON)
    assert bridge.verify_pins() == []


# --- Engine names that no other lane owns ------------------------------------------------------

def test_replay_patch_id():
    func = engine_name("redrabbit.replay", "_patch_id")
    assert _params(func) == ("repo", "diff_text", "name")


def test_drillcmd_check_kiro_cli_and_cleanup_captured():
    check = engine_name("redrabbit.drillcmd", "check_kiro_cli")
    cleanup = engine_name("redrabbit.drillcmd", "cleanup_captured")
    assert _params(check) == ("argv",)
    assert _params(cleanup) == ("ledger", "repo")


def test_agents_closing():
    func = engine_name("redrabbit.agents", "_closing")
    assert _params(func) == ("name",)
    assert "red-rabbit-hardener" in func("red-rabbit-hardener")


def test_worktree_remove_tree():
    func = engine_name("redrabbit.worktree", "_remove_tree")
    params = inspect.signature(func).parameters
    assert tuple(params) == ("path", "root")
    assert params["root"].kind is inspect.Parameter.KEYWORD_ONLY


# --- the stand-in copy of the planter's test-path rule ----------------------------------------

def test_stand_in_is_test_path_agrees_with_the_planter_on_examples():
    from _harden_world import stand_in_is_test_path

    rule = planter_name("redrabbit.planter.rules", "is_test_path")
    paths = ["tests/test_a.py", "test_a.py", "a/b/test_c.py", "tests/conftest.py", "src/a.py", "tests/a.txt",
             "tests/_helper.py", "tests/sub/__init__.py", "a/tests/b/test_c.py", "TESTS/Test_A.py", "", "x/",
             "..", "tests/../src/a.py", "tests\\test_a.py", "tests/test_a.pyc", "test_a.py/b.py"]
    for path in paths:
        assert stand_in_is_test_path(path) == bool(rule(path)), path


@settings(max_examples=10, deadline=None)
@given(st.lists(st.sampled_from(["tests", "test", "src", "test_a.py", "conftest.py", "a.py", "_x.py", ".", ""]),
                max_size=4))
def test_stand_in_is_test_path_agrees_with_the_planter_on_generated_paths(parts):
    from _harden_world import stand_in_is_test_path

    rule = planter_name("redrabbit.planter.rules", "is_test_path")
    path = "/".join(parts)
    assert stand_in_is_test_path(path) == bool(rule(path)), path


# --- gate.py pins: never skip -----------------------------------------------------------------

OLD_DETAIL_KEYS = {"seed", "arm", "tests_selected", "tests_executed", "failing_test_ids", "warnings"}


def test_gate_class_shape():
    from redrabbit.gate import SeededPytestGate

    init = inspect.signature(SeededPytestGate.__init__).parameters
    assert tuple(init) == ("self", "isolation")
    assert init["isolation"].default is None
    run = inspect.signature(SeededPytestGate.run).parameters
    assert tuple(run)[:5] == ("self", "worktree", "arm", "seed", "timeout")
    assert "node_ids" in run and run["node_ids"].kind is inspect.Parameter.KEYWORD_ONLY
    assert callable(getattr(SeededPytestGate, "collect", None))
    assert tuple(inspect.signature(SeededPytestGate.collect).parameters) == (
        "self", "worktree", "arm", "seed", "timeout")


def test_gate_without_isolation_keeps_the_old_detail_keys(tmp_path):
    from redrabbit.gate import SeededPytestGate

    (tmp_path / "test_tiny.py").write_text("def test_tiny():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    answer = SeededPytestGate().run(tmp_path, "full", 0, 120)
    assert answer.verdict == "ESCAPED", answer
    assert set(answer.detail) == OLD_DETAIL_KEYS


def test_gate_with_isolation_adds_executed_test_ids_and_the_judge_record(tmp_path, monkeypatch):
    from redrabbit.gate import SeededPytestGate

    class Isolation:
        scratch = tmp_path / "scratch"
        private = tmp_path / "private"
        judge = tmp_path / "judge"

        def adjust_env(self, env):
            return env

        def wrap_command(self, cmd, phase):
            return [phase, *cmd]

    iso = Isolation()
    iso.scratch.mkdir()
    iso.private.mkdir()

    def invoke(cmd, cwd, env, timeout):
        if cmd[0] == "collect":
            return subprocess.CompletedProcess(cmd, 0, "test_t.py::test_t\n", "")
        junit = Path(next(x.split("=", 1)[1] for x in cmd if x.startswith("--junitxml=")))
        junit.write_text('<testsuite><testcase classname="test_t" name="test_t"/></testsuite>', encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate(iso).run(tmp_path, "full", 0, 5)
    assert "executed_test_ids" in answer.detail
    assert "judge" in answer.detail
    assert OLD_DETAIL_KEYS <= set(answer.detail)


def test_gate_node_ids_and_collect_need_an_isolation(tmp_path):
    from redrabbit.gate import SeededPytestGate

    with pytest.raises(ValueError):
        SeededPytestGate().run(tmp_path, "full", 0, 5, node_ids=("test_t.py::test_t",))
    with pytest.raises(ValueError):
        SeededPytestGate().collect(tmp_path, "full", 0, 5)
