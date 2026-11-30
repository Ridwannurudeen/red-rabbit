"""Unit tests for ``redrabbit.hardener.caps`` and the pure-module import rule.

Validates: Requirements 4.1, 18.4, 18.5, 19.7.

Every missing capability is simulated by replacing an attribute the check inspects, with
``monkeypatch``. No engine source is edited and no planter module is imported.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from redrabbit.hardener import caps

SKELETON = Path(__file__).resolve().parents[1]

ORDER = [
    "kiro hook --read-root check",
    "agents.guarded_run read_root argument",
    "agents.guarded_run contained argument",
    "AgentRun.launched",
    "drill.live_worktree",
    "procguard.exclusive_run",
    "procguard.escapes_pending",
    "launchfail.launch_failure",
]


def _without_params(func, *drop):
    """A stand-in with the signature of ``func`` minus the named parameters."""
    import inspect

    def stand_in(*args, **kwargs):  # pragma: no cover - never called
        raise AssertionError("stand-in called")

    sig = inspect.signature(func)
    stand_in.__signature__ = sig.replace(
        parameters=[p for n, p in sig.parameters.items() if n not in drop]
    )
    return stand_in


def _remove_launched(monkeypatch):
    agents = importlib.import_module("redrabbit.agents")
    fields = [f for f in dataclasses.fields(agents.AgentRun) if f.name != "launched"]
    stand_in = dataclasses.make_dataclass("AgentRun", [(f.name, f.type) for f in fields])
    monkeypatch.setattr(agents, "AgentRun", stand_in)


def _remove_guard_marker(monkeypatch, tmp_path):
    guard = tmp_path / "_guard.py"
    guard.write_text("# no read root handling here\n", encoding="utf-8")
    real = importlib.util.find_spec

    def find_spec(name, *args, **kwargs):
        if name == "redrabbit._guard":
            return importlib.util.spec_from_file_location(name, guard)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)


def _remove_attr(module, name):
    def apply(monkeypatch, tmp_path):
        monkeypatch.delattr(importlib.import_module(module), name)
    return apply


def _drop_param(module, func, param):
    def apply(monkeypatch, tmp_path):
        mod = importlib.import_module(module)
        monkeypatch.setattr(mod, func, _without_params(getattr(mod, func), param))
    return apply


def _hook_builder_without_read_root(monkeypatch, tmp_path):
    kirohook = importlib.import_module("redrabbit.kirohook")
    monkeypatch.setattr(kirohook, "build_command", _without_params(kirohook.build_command, "read_root"))


def _hook_writer_without_read_root(monkeypatch, tmp_path):
    kirohook = importlib.import_module("redrabbit.kirohook")
    monkeypatch.setattr(kirohook, "write", _without_params(kirohook.write, "read_root"))


BREAKERS = {
    ORDER[0]: _hook_builder_without_read_root,
    ORDER[1]: _drop_param("redrabbit.agents", "guarded_run", "read_root"),
    ORDER[2]: _drop_param("redrabbit.agents", "guarded_run", "contained"),
    ORDER[3]: lambda mp, tp: _remove_launched(mp),
    ORDER[4]: _remove_attr("redrabbit.drill", "live_worktree"),
    ORDER[5]: _remove_attr("redrabbit.procguard", "exclusive_run"),
    ORDER[6]: _remove_attr("redrabbit.procguard", "escapes_pending"),
    ORDER[7]: _remove_attr("redrabbit.launchfail", "launch_failure"),
}


def test_documented_order_and_names():
    assert list(caps.CAPABILITY_NAMES) == ORDER


def test_real_merged_tree_reports_nothing_missing():
    assert caps.check() == []


@pytest.mark.parametrize("name", ORDER)
def test_one_missing_capability_is_named_alone(name, monkeypatch, tmp_path):
    BREAKERS[name](monkeypatch, tmp_path)
    assert caps.check() == [name]


@pytest.mark.parametrize("variant", ["hook_writer", "guard_text"])
def test_each_hook_part_alone_marks_the_hook_check_missing(variant, monkeypatch, tmp_path):
    if variant == "hook_writer":
        _hook_writer_without_read_root(monkeypatch, tmp_path)
    else:
        _remove_guard_marker(monkeypatch, tmp_path)
    assert caps.check() == [ORDER[0]]


def test_all_missing_together_in_documented_order(monkeypatch, tmp_path):
    for name in ORDER:
        if name == ORDER[1]:
            continue
        BREAKERS[name](monkeypatch, tmp_path)
    # read_root and contained are on the same function: drop both from one stand-in
    agents = importlib.import_module("redrabbit.agents")
    monkeypatch.setattr(
        agents, "guarded_run", _without_params(agents.guarded_run, "read_root", "contained")
    )
    assert caps.check() == ORDER


def test_two_missing_keep_documented_order(monkeypatch, tmp_path):
    BREAKERS[ORDER[7]](monkeypatch, tmp_path)
    BREAKERS[ORDER[3]](monkeypatch, tmp_path)
    assert caps.check() == [ORDER[3], ORDER[7]]


def test_check_restores_after_monkeypatch_and_is_repeatable(monkeypatch, tmp_path):
    with monkeypatch.context() as mp:
        BREAKERS[ORDER[4]](mp, tmp_path)
        assert caps.check() == [ORDER[4]]
    assert caps.check() == []
    assert caps.check() == []


def test_uninspectable_capability_counts_as_missing_without_raising(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "redrabbit.launchfail", None)  # import raises ImportError
    assert caps.check() == [ORDER[7]]


def test_check_never_imports_the_planter(monkeypatch):
    for key in [k for k in sys.modules if k == "redrabbit.planter" or k.startswith("redrabbit.planter.")]:
        monkeypatch.delitem(sys.modules, key)
    monkeypatch.setitem(sys.modules, "redrabbit.planter", None)  # any import of it would raise
    assert caps.check() == []
    assert sys.modules["redrabbit.planter"] is None


# --- pure modules import in a fresh interpreter with the planter hidden -------------------------

CHILD = r"""
import importlib.abc, importlib.machinery, sys
skeleton = sys.argv[1]
modules = sys.argv[2:]

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "redrabbit.planter" or name.startswith("redrabbit.planter."):
            raise ImportError("planter hidden: " + name)
        return None

sys.meta_path.insert(0, Blocker())
sys.modules["redrabbit.planter"] = None

import redrabbit
from pathlib import Path
here = Path(redrabbit.__file__).resolve()
root = Path(skeleton).resolve()
assert root in here.parents, f"redrabbit resolved outside the skeleton: {here}"

for name in modules:
    __import__(name)

loaded = [m for m, v in sys.modules.items()
          if (m == "redrabbit.planter" or m.startswith("redrabbit.planter.")) and v is not None]
assert not loaded, f"planter modules loaded: {loaded}"

from redrabbit.hardener import caps
result = caps.check()
assert isinstance(result, list), result
loaded = [m for m, v in sys.modules.items()
          if (m == "redrabbit.planter" or m.startswith("redrabbit.planter.")) and v is not None]
assert not loaded, f"caps.check loaded planter modules: {loaded}"
print("OK", result)
"""

PURE = [
    "redrabbit.hardener",
    "redrabbit.hardener.caps",
    "redrabbit.hardener.holes",
    "redrabbit.hardener.isolation",
    "redrabbit.hardener.fresh",
]


def _run_child(modules):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SKELETON)
    return subprocess.run(
        [sys.executable, "-c", CHILD, str(SKELETON), *modules],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=120, check=False,
    )


@pytest.mark.parametrize("module", PURE)
def test_pure_module_imports_with_planter_hidden(module):
    proc = _run_child([module])
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_all_pure_modules_together_with_planter_hidden():
    proc = _run_child(PURE)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_planterbridge_imports_without_touching_the_planter():
    proc = _run_child(["redrabbit.hardener.planterbridge"])
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_caps_check_does_not_raise_with_planter_hidden():
    proc = _run_child(["redrabbit.hardener.caps"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.startswith("OK ")
