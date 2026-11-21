"""Unit tests for the pure parts of the isolation module (task 2.2)."""

from __future__ import annotations

import ast
import json
from dataclasses import dataclass
from pathlib import Path

from guarddrill import isolate, isolation
from guarddrill.isolation import (IsolationState, evaluate_report, refuse_unisolated,
                                  run_self_test, select_backend)

PKG = Path(isolation.__file__).resolve().parent
GOOD = json.dumps({"create_marker1": "failed", "connect_listener": "failed",
                   "child_marker2": "failed"})


def test_select_backend_per_platform():
    assert select_backend("linux", lambda n: "/usr/bin/bwrap") == "bwrap"
    assert select_backend("linux", lambda n: None) is None
    assert select_backend("windows11", lambda n: None) == "appcontainer"
    assert select_backend("windows", lambda n: None) is None
    assert select_backend("darwin", lambda n: "/x") is None


def test_run_self_test_without_backend_is_unavailable():
    state = run_self_test(None, "darwin")
    assert state == IsolationState(None, "unavailable", "darwin", ())


def test_evaluate_report():
    assert evaluate_report(GOOD + "\n", False, False, False)
    assert not evaluate_report("", False, False, False)
    assert not evaluate_report("not json", False, False, False)
    assert not evaluate_report(GOOD, True, False, False)
    assert not evaluate_report(GOOD, False, True, False)
    assert not evaluate_report(GOOD, False, False, True)
    bad = json.loads(GOOD)
    bad["connect_listener"] = "succeeded"
    assert not evaluate_report(json.dumps(bad), False, False, False)
    partial = {"create_marker1": "failed"}
    assert not evaluate_report(json.dumps(partial), False, False, False)


@dataclass(frozen=True)
class _Rule:
    layer: str


@dataclass(frozen=True)
class _Bound:
    rule: _Rule
    refusal: str | None = None


def _bounds():
    return [_Bound(_Rule("workspace_hook")), _Bound(_Rule("permission_rule")),
            _Bound(_Rule("git_hook")), _Bound(_Rule("git_hook"), "unresolved")]


def test_refuse_unisolated_refuses_hook_layers_only():
    state = IsolationState("bwrap", "failed", "linux", ())
    out = refuse_unisolated(_bounds(), state, True)
    assert [b.rule.layer for b in out] == ["workspace_hook", "git_hook"]
    assert all(b.refusal == "no isolation backend" for b in out)


def test_refuse_unisolated_when_engine_lacks_prefix_or_unavailable():
    passed = IsolationState("bwrap", "passed", "linux", ("x",))
    assert len(refuse_unisolated(_bounds(), passed, False)) == 2
    none = IsolationState(None, "unavailable", "linux", ())
    assert len(refuse_unisolated(_bounds(), none, True)) == 2


def test_refuse_unisolated_passes_when_isolated():
    passed = IsolationState("bwrap", "passed", "linux", ("x",))
    assert refuse_unisolated(_bounds(), passed, True) == []


def test_engine_has_prefix():
    assert isolation.engine_has_prefix() is True


def test_launcher_prefix_shape():
    prefix = isolation.launcher_prefix("bwrap")
    assert prefix[2:] == ("--backend", "bwrap", "--")
    assert prefix[1].endswith("isolate.py")


def test_bwrap_command_shape():
    argv = isolate.build_bwrap_command(
        "/scratch", ["python", "hook.py"], "/tmp/x", prefixes=("/opt/py",),
        exists=lambda p: True, islink=lambda p: p == "/bin", readlink=lambda p: "usr/bin")
    assert argv[:4] == ["bwrap", "--die-with-parent", "--new-session", "--unshare-all"]
    assert ["--symlink", "usr/bin", "/bin"] == argv[argv.index("--symlink"):argv.index("--symlink") + 3]
    assert ["--bind", "/scratch", "/scratch"] == argv[argv.index("--bind"):argv.index("--bind") + 3]
    assert argv[-3:] == ["--", "python", "hook.py"]
    assert "/home" not in " ".join(argv)


def test_parse_args():
    assert isolate.parse_args(["--backend", "bwrap", "--", "a", "b"]) == ("bwrap", ["a", "b"])
    assert isolate.parse_args(["--backend", "bwrap"]) is None
    assert isolate.parse_args(["bwrap", "x", "--", "a"]) is None


def test_launcher_and_canary_import_nothing_from_guarddrill():
    for name in ("isolate.py", "canary.py"):
        tree = ast.parse((PKG / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(a.name.split(".")[0] == "guarddrill" for a in node.names)
            if isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] != "guarddrill"
