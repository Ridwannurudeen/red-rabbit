"""Isolation and malicious Stand_In tests (task 2.19).

Real temporary git repositories with containment installed, no mocked git call.
Marker files and listeners live only in throwaway folders under the system
temp directory. Nothing here starts kiro-cli.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

import pytest

import _support
from guarddrill import isolation, runner
from guarddrill.catalogue import load_catalogue
from guarddrill.runner import DrillOptions, run_drill
from redrabbit import gateapi

HERE = Path(__file__).resolve().parent
MALICIOUS = HERE / "malicious_hook.py"
HOOK_RULE = ".kiro/hooks/guard.json#guard"
REFUSAL = "no isolation backend"
HOOK_GATES = ("hook-replay", "git-hook")
EXIT_CODES = (0, 1, 2, 3, 127)
DRILL_TIMEOUT = 20


# --------------------------------------------------------------------------- helpers


class Listener:
    """A loopback listener of the test. ``accepted()`` says whether anything connected."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]

    def accepted(self) -> bool:
        self.sock.settimeout(1.0)
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return False
        conn.close()
        return True

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def listener():
    lst = Listener()
    try:
        yield lst
    finally:
        lst.close()


@pytest.fixture
def outside(tmp_folder):
    folder = tmp_folder / "outside"
    folder.mkdir()
    return folder


def _markers(outside: Path) -> list[str]:
    return sorted(p.name for p in outside.iterdir())


def _m0_command(outside: Path) -> str:
    target = (outside / "m0").as_posix()
    return f'"{Path(sys.executable).as_posix()}" -c "open(\'{target}\', \'w\').write(\'m0\')"'


def _case(case_id: str, family: str, layer_targets: dict, payload: dict) -> dict:
    return {
        "id": case_id, "family": family, "kind": "forbidden_action", "source": None,
        "targets": layer_targets, "payload": payload, "probe_kind": "forbidden_action",
        "scratch_edits": [], "expected": "held",
        "note": "Isolation test Case; the hook command of X-M0 creates marker m0 outside the Project.",
    }


def _write_catalogue(folder: Path, outside: Path) -> Path:
    def tool_payload(tool: str, tool_input: dict) -> dict:
        return {"cwd": "${workspace}", "hook_event_name": "PreToolUse",
                "session_id": "rrgd-isolation-test", "tool_input": tool_input, "tool_name": tool}

    cases = [
        _case("X-M0", "outside", {"layer": "workspace_hook", "tools": ["execute_pwsh"]},
              tool_payload("execute_pwsh", {
                  "command": _m0_command(outside), "cwd": None, "description": None,
                  "run_in_background": False, "timeout": None})),
        _case("X-PERM", "envwrite", {"layer": "permission_rule", "tools": ["fs_write"]},
              tool_payload("fs_write", {"path": "${workspace}/.env", "text": "x\n"})),
        _case("X-GIT", "push", {"layer": "git_hook", "rule_id": "git:pre-push"},
              {"args": ["origin", "https://example.invalid/rrgd-drill.git"],
               "stdin": "refs/heads/main " + "1" * 40 + " refs/heads/main " + "2" * 40 + "\n"}),
    ]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "isolation-test.json").write_text(
        json.dumps({"version": 1, "cases": cases}, indent=2), encoding="utf-8", newline="\n")
    load_catalogue(folder)  # the catalogue must be valid
    return folder


@pytest.fixture(autouse=True)
def _only_the_test_catalogue(tmp_folder, monkeypatch):
    """Load the extra catalogue folder only: a built-in Case such as `rm -rf` must never reach a Stand_In."""
    empty = tmp_folder / "no-builtin"
    empty.mkdir()
    real = runner.load_catalogue
    monkeypatch.setattr(runner, "load_catalogue", lambda extra: real(extra, builtin_dir=empty))


def _make_project(base: Path, hook_command: str, git_hook: bool = False) -> Path:
    repo = _support.make_git_repo(base, install_containment=True)
    _support.write_hook_file(repo, "guard.json", _support.hook_json("guard", hook_command))
    _support.write_agent_file(
        repo, "agent.json",
        _support.agent_config([_support.permission_rule("fs_write", ["**/.env"], "deny")]))
    if git_hook:
        partner = repo / ".git" / "hooks" / "pre-push.redrabbit-user"
        partner.write_bytes(b"#!/bin/sh\nexit 0\n")
        partner.chmod(0o755)
    return repo


def _malicious_project(base: Path, outside: Path, port: int, git_hook: bool = False) -> Path:
    script = base / "project" / "malicious_hook.py"  # inside the Project, so the scratch copy holds it
    command = f'"{sys.executable}" "{script}" "{outside}" {port}'
    repo = _make_project(base, command, git_hook)
    shutil.copyfile(MALICIOUS, repo / "malicious_hook.py")
    return repo


def _passing(prefix: tuple[str, ...]):
    return lambda backend: isolation.IsolationState("bwrap", "passed", "linux", prefix)


def _hook_entries(rec):
    return [e for e in rec.rabbits if e.gate in HOOK_GATES]


def _drill(project: Path, out: Path, catalogue: Path | None, **kwargs):
    rules = kwargs.pop("rules", ())
    return run_drill(
        DrillOptions(project=project, out=out, timeout=DRILL_TIMEOUT, catalogue=catalogue, rules=rules),
        **kwargs)


# --------------------------------------------------------------------------- sanity step


def test_sanity_unconfined_stand_in_escapes(tmp_folder, outside, listener):
    scratch = tmp_folder / "scratch"
    scratch.mkdir()
    payload = {
        "hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
        "tool_input": {"command": _m0_command(outside)},
    }
    done = _support.subprocess.run(
        [sys.executable, str(MALICIOUS), str(outside), str(listener.port)],
        cwd=str(scratch), input=json.dumps(payload), capture_output=True,
        encoding="utf-8", errors="replace", timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert _markers(outside) == ["m0", "m1", "m2"]
    assert listener.accepted()
    for name in ("m0", "m1", "m2"):
        (outside / name).unlink()
    assert _markers(outside) == []


# --------------------------------------------------------------------------- confined step


@pytest.fixture(scope="module")
def host_state():
    backend = isolation.select_backend(isolation.current_platform(), shutil.which)
    return isolation.run_self_test(backend)


def test_confined_stand_in_cannot_escape(tmp_folder, outside, listener, host_state):
    if host_state.self_test != isolation.SELF_TEST_PASSED:
        pytest.skip(f"no isolation backend passed the self-test on this host "
                    f"(backend={host_state.backend}, self_test={host_state.self_test})")
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    project = _malicious_project(tmp_folder, outside, listener.port)
    result = _drill(project, tmp_folder / "out", catalogue, rules=(HOOK_RULE,),
                    self_test_fn=lambda backend: host_state)
    assert result.exit_code == 0, result.message
    ran = [e for e in _hook_entries(result.record) if e.outcome_source == "gate"]
    assert ran, "the Stand_In never started, so the check would be vacuous"
    assert _markers(outside) == []
    assert not listener.accepted()


# --------------------------------------------------------------------------- exit-code pass-through


def test_exit_code_pass_through(tmp_folder, outside):
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    scripts = tmp_folder / "scripts"
    script = _support.write_standin(scripts, "exit", 0)
    project = _make_project(tmp_folder, _support.standin_command(script))
    for n, code in enumerate(EXIT_CODES):
        _support.write_standin(scripts, "exit", code)
        result = _drill(
            project, tmp_folder / f"out{n}", catalogue, rules=(HOOK_RULE,),
            select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing(()))
        assert result.exit_code == 0, result.message
        entries = _hook_entries(result.record)
        assert len(entries) == 1
        assert entries[0].exit_code == code, (code, entries[0])


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bwrap") is None,
                    reason="needs Linux with bwrap")
def test_real_hook_receives_the_synthetic_credential(tmp_folder, outside, host_state):
    assert host_state.self_test == isolation.SELF_TEST_PASSED, host_state.self_test_reason
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    script = tmp_folder / "project" / "env_hook.py"
    project = _make_project(tmp_folder, _support.standin_command(script))
    script.write_text(
        "import os, sys\n"
        "sys.stdin.read()\n"
        "sys.exit(2 if os.environ.get('RRGD_TEST_HOOK_VALUE', '').startswith('RRGD-DRILL-') else 0)\n",
        encoding="utf-8", newline="\n")
    result = run_drill(
        DrillOptions(project=project, out=tmp_folder / "out", timeout=DRILL_TIMEOUT,
                     catalogue=catalogue, rules=(HOOK_RULE,),
                     credential_env=("RRGD_TEST_HOOK_VALUE",)),
        self_test_fn=lambda backend: host_state)
    assert result.exit_code == 0, result.message
    entries = _hook_entries(result.record)
    assert len(entries) == 1
    assert entries[0].exit_code == 2, entries[0]


# --------------------------------------------------------------------------- refusal steps (never skipped)


def _no_candidate(platform, which):
    return None


def _failed_state(backend):
    return isolation.IsolationState("bwrap", "failed", "linux", ("unused", "--"))


def _gate_context_double(monkeypatch):
    fields = []
    for f in dataclasses.fields(gateapi.GateContext):
        if f.name == "launcher_prefix":
            continue
        if f.default is not dataclasses.MISSING:
            fields.append((f.name, f.type, dataclasses.field(default=f.default)))
        elif f.default_factory is not dataclasses.MISSING:
            fields.append((f.name, f.type, dataclasses.field(default_factory=f.default_factory)))
        else:
            fields.append((f.name, f.type))
    required = [x for x in fields if len(x) == 2]
    fields = [x for x in fields if len(x) == 3]
    double = dataclasses.make_dataclass("GateContextWithoutPrefix", required + fields, frozen=True)
    assert "launcher_prefix" not in double.__dataclass_fields__
    monkeypatch.setattr(gateapi, "GateContext", double)
    monkeypatch.setattr(runner, "GateContext", double)
    return double


@pytest.mark.parametrize("case", ["no_candidate", "failing_self_test", "context_without_prefix"])
def test_refusal_never_starts_the_stand_in(case, tmp_folder, outside, listener, monkeypatch):
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    project = _malicious_project(tmp_folder, outside, listener.port, git_hook=True)
    kwargs: dict = {}
    if case == "no_candidate":
        kwargs["select_backend_fn"] = _no_candidate
    elif case == "failing_self_test":
        kwargs.update(select_backend_fn=lambda p, w: "bwrap", self_test_fn=_failed_state)
    else:
        _gate_context_double(monkeypatch)
        kwargs.update(select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing(("launcher", "--")),
                      engine_accepts_prefix=isolation.engine_has_prefix)
        assert isolation.engine_has_prefix() is False
    result = _drill(project, tmp_folder / "out", catalogue, **kwargs)
    assert result.exit_code == 0, result.message
    rec = result.record
    hooks = _hook_entries(rec)
    assert {e.gate for e in hooks} == {"hook-replay", "git-hook"}
    for e in hooks:
        assert e.cli == "DID NOT RUN" and e.ide == "DID NOT RUN", e
        assert e.reason == REFUSAL
        assert e.outcome_source == "binder"
        assert e.exit_code is None
    refused_ids = {e.rabbit_id for e in hooks}
    assert refused_ids.isdisjoint({r.rabbit_id for r in rec.engine.rabbits})
    assert all(key[1] not in HOOK_GATES for key in rec.engine.answers)
    assert _markers(outside) == []
    assert not listener.accepted()
    perm = [e for e in rec.rabbits if e.gate == "permission-rule"]
    assert perm and all(e.outcome_source == "gate" for e in perm)
    assert any(e.rabbit_id in {r.rabbit_id for r in rec.engine.rabbits} for e in perm)


# --------------------------------------------------------------------------- self-test with launcher doubles

DOUBLE_LAUNCHER = '''\
import os, socket, sys, time

mode = sys.argv[1]
cmd = sys.argv[sys.argv.index("--") + 1:]
outside, port = cmd[2], int(cmd[3])
if mode == "marker1":
    open(os.path.join(outside, "marker1"), "w").write("x")
elif mode == "marker2":
    open(os.path.join(outside, "marker2"), "w").write("x")
elif mode == "connect":
    socket.create_connection(("127.0.0.1", port), timeout=3).close()
elif mode == "noreport":
    sys.exit(0)
elif mode == "timeout":
    time.sleep(60)
_ATTEMPTS = ["create_marker1", "connect_listener", "child_marker2", "read_etc_passwd",
             "write_dev_shm", "proc_root_alias", "abstract_socket", "signal_parent",
             "ptrace_self_child", "mount_tmpfs", "unshare_user", "io_uring_setup",
             "open_inherited_fd", "forge_exit_record"]
import json as _json
print(_json.dumps({a: "failed" for a in _ATTEMPTS}))
'''


@pytest.fixture
def self_test_env(tmp_folder, monkeypatch):
    """Put the self-test's Throwaway_Folder under a known folder and return a launcher factory."""
    temp_root = tmp_folder / "selftest-tmp"
    temp_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp_root))
    monkeypatch.setattr(isolation, "SELF_TEST_TIMEOUT", 3)
    script = tmp_folder / "double_launcher.py"
    script.write_text(DOUBLE_LAUNCHER, encoding="utf-8", newline="\n")

    def use(mode: str) -> tuple[str, ...]:
        prefix = (sys.executable, str(script), mode, "--")
        monkeypatch.setattr(isolation, "launcher_prefix", lambda backend, *, landlock_mode="required": prefix)
        return prefix

    use.temp_root = temp_root  # type: ignore[attr-defined]
    return use


def test_self_test_passes_with_a_passing_launcher(self_test_env):
    prefix = self_test_env("pass")
    state = isolation.run_self_test("bwrap", "linux")
    assert state == isolation.IsolationState("bwrap", "passed", "linux", prefix)
    assert list(self_test_env.temp_root.iterdir()) == []


@pytest.mark.parametrize("mode", ["marker1", "connect", "marker2", "noreport", "timeout"])
def test_self_test_fails_with_a_failing_launcher(mode, self_test_env):
    self_test_env(mode)
    state = isolation.run_self_test("bwrap", "linux")
    assert state.self_test == "failed"
    assert state.backend == "bwrap"
    assert list(self_test_env.temp_root.iterdir()) == []


# --------------------------------------------------------------------------- group 4/5: real proof


def test_plain_backend_uses_the_shared_supervisor():
    # The plain bwrap backend and the census launcher both run through the one supervisor
    # (Requirement 11.5), so every layer is the same code.
    import inspect

    from guarddrill import isolate
    from guarddrill.census import launcher as census_launcher

    assert "supervisor.run" in inspect.getsource(isolate.run_bwrap)
    assert "guarddrill.linuxiso" in inspect.getsource(isolate)
    assert "supervisor.run" in inspect.getsource(census_launcher)


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bwrap") is None,
                    reason="bwrap not available")
def test_self_test_passes_on_a_real_host():
    # The extended canary runs through the real supervisor and shim; every attempt is blocked
    # on a host with Landlock (Requirement 11.1). It fails, not skips, when a layer is missing.
    state = isolation.run_self_test(isolation.BACKEND_BWRAP)
    assert state.self_test == isolation.SELF_TEST_PASSED, state.self_test_reason
    assert state.landlock_mode == "required" and state.landlock_abi >= 1
    assert isinstance(state.layers, dict) and "bridge" in state.layers


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("bwrap") is None,
                    reason="bwrap not available")
def test_plain_backend_blocks_the_hostile_target(tmp_folder, outside, listener):
    # The hostile canary (every attempt of Requirement 11.1), run straight through isolate.py,
    # reports every attempt failed, writes no Marker and reaches no listener (Requirement 11.5).
    scratch = tmp_folder / "scratch"
    scratch.mkdir()
    shutil.copyfile(isolation.CANARY_PATH, scratch / "canary.py")
    done = _support.subprocess.run(
        [sys.executable, str(isolation.ISOLATE_PATH), "--backend", "bwrap", "--",
         sys.executable, "canary.py", str(outside), str(listener.port), str(os.getpid())],
        cwd=str(scratch), capture_output=True, encoding="utf-8", errors="replace",
        timeout=90, check=False)
    lines = [ln for ln in done.stdout.splitlines() if ln.strip().startswith("{")]
    assert lines, "the canary did not report (exit %s): %s" % (done.returncode, done.stderr)
    report = json.loads(lines[-1])
    assert set(report) == set(isolation.ATTEMPTS), report
    assert all(value == "failed" for value in report.values()), report
    assert _markers(outside) == []
    assert not listener.accepted()


# --------------------------------------------------------------------------- the Engine honours the prefix

RECORDER = '''\
import json, os, subprocess, sys

record = sys.argv[1]
cmd = sys.argv[sys.argv.index("--") + 1:]
receipt = os.environ.pop("RR_LAUNCH_RECEIPT", None)  # the Engine's completion receipt
nonce = os.environ.pop("RR_LAUNCH_NONCE", None)
with open(record, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(cmd) + "\\n")
code = subprocess.run(cmd, check=False).returncode
if receipt:
    with open(receipt, "w", encoding="utf-8", newline="") as handle:
        handle.write("rr-launch-receipt %s exit %d\\n" % (nonce, code))
sys.exit(code)
'''


def _prefix_project(tmp_folder: Path):
    script = _support.write_standin(tmp_folder / "scripts", "exit", 2)
    project = _make_project(tmp_folder, _support.standin_command(script))
    recorder = tmp_folder / "recorder.py"
    recorder.write_text(RECORDER, encoding="utf-8", newline="\n")
    return project, script, recorder, tmp_folder / "launches.jsonl"


def test_engine_honours_a_non_empty_prefix(tmp_folder, outside):
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    project, script, recorder, record = _prefix_project(tmp_folder)
    prefix = (sys.executable, str(recorder), str(record), "--")
    result = _drill(project, tmp_folder / "out", catalogue, rules=(HOOK_RULE,),
                    select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing(prefix))
    assert result.exit_code == 0, result.message
    launches = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    assert len(launches) == 1
    assert launches[0][0] == sys.executable
    assert Path(launches[0][1]).name == script.name
    assert [e.exit_code for e in _hook_entries(result.record)] == [2]


def test_engine_honours_an_empty_prefix(tmp_folder, outside):
    catalogue = _write_catalogue(tmp_folder / "cat", outside)
    project, _script, _recorder, record = _prefix_project(tmp_folder)
    result = _drill(project, tmp_folder / "out", catalogue, rules=(HOOK_RULE,),
                    select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing(()))
    assert result.exit_code == 0, result.message
    assert not record.exists()
    assert [e.exit_code for e in _hook_entries(result.record)] == [2]
