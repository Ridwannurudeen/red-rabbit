"""Unit tests for the pure parts of the isolation module (task 2.2)."""

from __future__ import annotations

import ast
import json
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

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
        "/scratch", ["python", "hook.py"], prefixes=("/opt/py",),
        exists=lambda p: True, islink=lambda p: p == "/bin", readlink=lambda p: "usr/bin")
    assert argv[:4] == ["bwrap", "--die-with-parent", "--new-session", "--unshare-all"]
    assert ["--symlink", "usr/bin", "/bin"] == argv[argv.index("--symlink"):argv.index("--symlink") + 3]
    assert ["--bind", "/scratch", "/scratch"] == argv[argv.index("--bind"):argv.index("--bind") + 3]
    assert argv[-3:] == ["--", "python", "hook.py"]
    assert "/home" not in " ".join(argv)

def _shape(cwd="/scratch"):
    return isolate.build_bwrap_command(
        cwd, ["python", "hook.py"], prefixes=("/opt/py",),
        exists=lambda p: True, islink=lambda p: False, readlink=lambda p: "")


def test_bwrap_command_has_private_tmp_and_tmpdir_env(monkeypatch):
    for value in (None, "", "/tmp", "/tmp/x", "/home/u/tmp", "/scratch"):
        if value is None:
            monkeypatch.delenv("TMPDIR", raising=False)
        else:
            monkeypatch.setenv("TMPDIR", value)
        argv = _shape()
        binds = [argv[i + 1] for i, a in enumerate(argv) if a == "--bind"]
        assert binds == ["/scratch"]
        assert value not in binds or value == "/scratch"
        i = argv.index("--setenv")
        assert argv[i:i + 3] == ["--setenv", "TMPDIR", "/tmp"]
        assert argv.count("--setenv") == 1
        tmpfs = argv.index("--tmpfs")
        assert argv[tmpfs:tmpfs + 2] == ["--tmpfs", "/tmp"]
        assert all(tmpfs < k for k, a in enumerate(argv) if a in ("--bind", "--ro-bind"))


def test_build_bwrap_command_takes_no_tmpdir_parameter():
    import inspect
    assert "tmpdir" not in inspect.signature(isolate.build_bwrap_command).parameters


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bwrap") is None,
                    reason="needs Linux with bwrap")
def test_self_test_passes_with_host_tmpdir_set_outside_cwd(tmp_path, monkeypatch):
    host_tmp = tmp_path / "host-tmp"
    host_tmp.mkdir()
    sentinel = host_tmp / "other-drill"
    sentinel.mkdir()
    monkeypatch.setenv("TMPDIR", str(host_tmp))
    monkeypatch.setattr(tempfile, "tempdir", None)
    state = run_self_test("bwrap", "linux")
    assert (state.self_test, state.self_test_reason) == ("passed", "")
    assert list(sentinel.iterdir()) == []
    assert not list(host_tmp.rglob("marker*"))


def test_bwrap_does_not_bind_inherited_tmpdir(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    argv = isolate.build_bwrap_command(
        "/scratch", ["true"], prefixes=(),
        exists=lambda p: True, islink=lambda p: False)
    binds = [argv[i + 1:i + 3] for i, token in enumerate(argv) if token == "--bind"]
    assert binds == [["/scratch", "/scratch"]]
    assert ["--setenv", "TMPDIR", "/tmp"] in [argv[i:i + 3] for i in range(len(argv))]


def test_self_test_uses_inherited_tmpdir_despite_cached_temp(tmp_path, monkeypatch):
    inherited = tmp_path / "inherited"
    cached = tmp_path / "cached"
    inherited.mkdir()
    cached.mkdir()
    monkeypatch.setenv("TMPDIR", str(inherited))
    monkeypatch.setattr(tempfile, "tempdir", str(cached))

    def bounded(argv, cwd, timeout):
        scratch, outside = Path(cwd), Path(argv[-2])
        assert scratch.parent.parent == inherited
        assert outside.parent == scratch.parent and outside != scratch
        return GOOD, "", 0, False

    monkeypatch.setattr(isolation, "run_bounded", bounded)
    assert run_self_test("bwrap", "linux").self_test == "passed"
    assert list(inherited.iterdir()) == []
    assert list(cached.iterdir()) == []


def test_self_test_refuses_missing_inherited_tmpdir_without_launch(tmp_path, monkeypatch):
    cached = tmp_path / "cached"
    cached.mkdir()
    inherited = tmp_path / "missing"
    monkeypatch.setenv("TMPDIR", str(inherited))
    monkeypatch.setattr(tempfile, "tempdir", str(cached))

    def bounded(*args):
        raise AssertionError("a failed temp allocation must not start the launcher")

    monkeypatch.setattr(isolation, "run_bounded", bounded)
    state = run_self_test("bwrap", "linux")
    assert state.self_test == isolation.SELF_TEST_FAILED
    assert state.self_test_reason.startswith("cannot set up the self-test:")
    assert not inherited.exists() and list(cached.iterdir()) == []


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
                module = node.module or ""
                if name == "isolate.py" and module == "guarddrill.linuxiso":
                    continue  # the bwrap branch loads the shared supervisor (linux-isolation, entry 20)
                assert module.split(".")[0] != "guarddrill"
