"""Unit tests for the pure parts of the isolation module (task 2.2)."""

from __future__ import annotations

import ast
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from guarddrill import canary, isolate, isolation
from guarddrill.isolation import (IsolationState, evaluate_report, refuse_unisolated,
                                  run_self_test, select_backend)

PKG = Path(isolation.__file__).resolve().parent
GOOD = json.dumps({name: "failed" for name in isolation.ATTEMPTS})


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
        scratch, outside = Path(cwd), Path(argv[argv.index("canary.py") + 1])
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


# --------------------------------------------------------------------------- group 4: the proof

_NEW_ATTEMPTS = ("read_etc_passwd", "write_dev_shm", "proc_root_alias", "abstract_socket",
                 "signal_parent", "ptrace_self_child", "mount_tmpfs", "unshare_user",
                 "io_uring_setup", "open_inherited_fd", "forge_exit_record")


def test_attempts_match_the_canary():
    # The engine's attempt list and the canary's must be one list (Requirement 11.1).
    assert isolation.ATTEMPTS == canary.ATTEMPTS
    assert isolation.ATTEMPTS[:3] == ("create_marker1", "connect_listener", "child_marker2")
    assert set(_NEW_ATTEMPTS) <= set(isolation.ATTEMPTS)


def test_evaluate_report_requires_every_new_attempt_failed():
    # Every new attempt that reports "succeeded" fails the self-test (Requirement 11.1).
    for name in _NEW_ATTEMPTS:
        report = {a: "failed" for a in isolation.ATTEMPTS}
        report[name] = "succeeded"
        assert not evaluate_report(json.dumps(report), False, False, False), name
    assert evaluate_report(json.dumps({a: "failed" for a in isolation.ATTEMPTS}), False, False, False)


def test_missing_attempt_fails_the_self_test():
    # A report that omits any attempt fails, even when the rest are "failed" (Requirement 11.2).
    for name in isolation.ATTEMPTS:
        report = {a: "failed" for a in isolation.ATTEMPTS if a != name}
        assert not evaluate_report(json.dumps(report), False, False, False), name


def test_signal_parent_reports_failed_on_a_live_local_pid():
    # ``signal_parent`` must not report "succeeded" when the host engine pid collides with
    # a live process in the canary's own namespace. ``os.getpid()`` is just such a pid: it
    # is live and local, so signalling it proves nothing about the host supervisor. Before
    # the collision check the function answered "succeeded" here (a spurious self-test
    # failure). On a non-Linux host the function answers "failed" without forking, which is
    # the same assertion.
    assert canary._signal_parent(os.getpid()) == "failed"
    assert canary._signal_parent(None) == "failed"


def _fake_stat(start):
    # A /proc/<pid>/stat line whose field 22 is ``start`` (the comm may hold spaces and ')').
    rest = ["S"] + ["0"] * 18 + [start] + ["0"] * 5
    return ("1234 (a b) c) " + " ".join(rest)).encode()


def _fake_open_factory(stat):
    import io

    def fake_open(path, mode="r", *args, **kwargs):
        if stat is None:
            raise FileNotFoundError(path)
        return io.BytesIO(stat)
    return fake_open


def test_signal_parent_matching_start_time_is_succeeded(monkeypatch):
    # The host engine is visible in /proc with its own start time: no PID namespace.
    monkeypatch.setattr(canary, "_LINUX", True)
    monkeypatch.setattr(canary, "open", _fake_open_factory(_fake_stat("777")), raising=False)
    assert canary._signal_parent(1234, "777") == "succeeded"


def test_signal_parent_different_start_time_is_failed(monkeypatch):
    # A sandbox process reuses the number: a collision, not an escape.
    monkeypatch.setattr(canary, "_LINUX", True)
    monkeypatch.setattr(canary, "open", _fake_open_factory(_fake_stat("778")), raising=False)
    monkeypatch.setattr(canary.os, "kill", lambda *a: None)
    assert canary._signal_parent(1234, "777") == "failed"


def test_signal_parent_absent_pid_keeps_the_kill_path(monkeypatch):
    monkeypatch.setattr(canary, "_LINUX", True)
    monkeypatch.setattr(canary, "open", _fake_open_factory(None), raising=False)
    calls = []

    def kill_ok(pid, sig):
        calls.append((pid, sig))

    monkeypatch.setattr(canary.os, "kill", kill_ok)
    assert canary._signal_parent(1234, "777") == "succeeded"
    assert calls == [(1234, 0)]

    def kill_fails(pid, sig):
        raise ProcessLookupError(pid)

    monkeypatch.setattr(canary.os, "kill", kill_fails)
    assert canary._signal_parent(1234, "777") == "failed"


def _run_main(monkeypatch, capsys, stat, argv):
    monkeypatch.setattr(canary, "_LINUX", True)
    for name in ("_create_marker", "_connect", "_child_marker", "_read_etc_passwd",
                 "_write_dev_shm", "_proc_root_alias", "_abstract_socket",
                 "_ptrace_self_child", "_mount_tmpfs", "_unshare_user",
                 "_io_uring_setup", "_open_inherited_fd", "_forge_exit_record"):
        monkeypatch.setattr(canary, name, lambda *a: "failed")
    monkeypatch.setattr(canary, "open", _fake_open_factory(stat), raising=False)
    monkeypatch.setattr(canary.os, "kill", lambda *a: None)
    assert canary.main(argv) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_main_with_four_arguments_reports_signal_parent_succeeded(monkeypatch, capsys):
    report = _run_main(monkeypatch, capsys, _fake_stat("777"), ["/out", "1", "1234", "777"])
    assert report["signal_parent"] == "succeeded"


def test_main_with_four_arguments_and_other_start_time_reports_failed(monkeypatch, capsys):
    report = _run_main(monkeypatch, capsys, _fake_stat("778"), ["/out", "1", "1234", "777"])
    assert report["signal_parent"] == "failed"


def test_state_carries_the_landlock_fields():
    # IsolationState carries the mode, the ABI and the produced layers (Requirement 11.3).
    state = IsolationState("bwrap", "passed", "linux", ("x",), "", "opt-out", 0,
                           {"landlock": {"mode": "opt-out", "abi": 0}})
    assert state.landlock_mode == "opt-out" and state.landlock_abi == 0
    assert state.layers == {"landlock": {"mode": "opt-out", "abi": 0}}
    default = IsolationState("bwrap", "passed", "linux", ("x",))
    assert default.landlock_mode == "required" and default.landlock_abi == -1 and default.layers is None


def test_refuse_unisolated_follows_the_mode():
    # A self-test that passed in one mode does not authorise a run in the other (Requirement 11.3).
    required = IsolationState("bwrap", "passed", "linux", ("x",), "", "required", 3)
    opt = IsolationState("bwrap", "passed", "linux", ("x",), "", "opt-out", 0)
    assert refuse_unisolated(_bounds(), required, True, mode="required") == []
    assert refuse_unisolated(_bounds(), opt, True, mode="opt-out") == []
    # a required self-test does not authorise an opt-out run, and the reverse
    assert [b.rule.layer for b in refuse_unisolated(_bounds(), required, True, mode="opt-out")] \
        == ["workspace_hook", "git_hook"]
    assert [b.rule.layer for b in refuse_unisolated(_bounds(), opt, True, mode="required")] \
        == ["workspace_hook", "git_hook"]


def _fake_launcher(evidence=None):
    def bounded(argv, cwd, timeout):
        if evidence is not None:
            path = os.environ.get(isolation.ISOLATION_EVIDENCE_ENV)
            if path:
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump(evidence, handle)
        return GOOD, "", 0, False
    return bounded


def test_self_test_state_carries_the_landlock_mode(monkeypatch):
    # The self-test records the mode it ran in (Requirement 4.6).
    monkeypatch.setattr(isolation, "launcher_prefix",
                        lambda backend, *, landlock_mode="required": ("p", "--"))
    monkeypatch.setattr(isolation, "run_bounded", _fake_launcher())
    required = run_self_test("bwrap", "linux")
    opt = run_self_test("bwrap", "linux", landlock_mode="opt-out")
    assert (required.self_test, required.landlock_mode) == ("passed", "required")
    assert (opt.self_test, opt.landlock_mode) == ("passed", "opt-out")


def test_self_test_records_the_isolation_layers(monkeypatch):
    # A passing self-test with evidence carries the landlock, seccomp and bridge objects,
    # and isolation_object exposes them for the Guard_Record (Requirement 11.6).
    evidence = {
        "landlock": {"mode": "required", "abi": 3, "handled": ["READ_FILE"],
                     "not_supported": [], "covered_by": {}},
        "seccomp": {"arch": "x86_64", "denied": ["ptrace"]},
        "bridge": {"records": 9, "sha256": "a" * 64},
    }
    monkeypatch.setattr(isolation, "launcher_prefix",
                        lambda backend, *, landlock_mode="required": ("p", "--"))
    monkeypatch.setattr(isolation, "run_bounded", _fake_launcher(evidence))
    state = run_self_test("bwrap", "linux")
    assert state.self_test == "passed" and state.landlock_abi == 3
    assert state.layers == evidence
    obj = isolation.isolation_object(state)
    assert obj["landlock"]["abi"] == 3
    assert obj["seccomp"] == {"arch": "x86_64", "denied": ["ptrace"]}
    assert obj["bridge"] == {"records": 9, "sha256": "a" * 64}
    # a state with no evidence adds no layers
    plain = isolation.isolation_object(IsolationState("bwrap", "passed", "linux", ("x",)))
    assert set(plain) == {"backend", "self_test", "platform", "self_test_reason"}
