"""Agent specs, configs, launch arguments, AGENT: parsing and guarded_run."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import agents, kirohook, live
from redrabbit.githooks import GUARD_PATH
from redrabbit.worktree import WorktreeManager

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SHELL_NAMES = {"shell", "execute_pwsh", "execute_bash", "bash", "sh", "pwsh", "powershell", "cmd"}

SPECS = {
    "planter": lambda: agents.PLANTER("pkg"),
    "reviewer": agents.REVIEWER,
    "hardener": lambda: agents.HARDENER("tests"),
}


@pytest.fixture
def repo():
    r, sha = make_repo({"pkg/mod.py": "VALUE = 1\n", "tests/test_mod.py": "def test_x():\n    pass\n"})
    yield r, sha
    remove_tree(r)


@pytest.fixture
def worktree(repo):
    r, sha = repo
    mgr = WorktreeManager()
    path = mgr.create(r, sha)
    yield path
    mgr.remove(path)


def load_shape() -> dict:
    with open(FIXTURES / "agent_config_shape.json", encoding="utf-8") as fh:
        return json.load(fh)


def read_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def fs_write_rules(config: dict) -> list[dict]:
    return [r for r in config["permissions"]["rules"] if r["capability"] == "fs_write"]


# ---------------------------------------------------------------------------
# Configs
# ---------------------------------------------------------------------------


def test_write_config_creates_file_matching_the_shape_fixture(worktree):
    path = agents.write_config(worktree, agents.PLANTER("pkg"))
    assert path == worktree / ".kiro" / "agents" / "red-rabbit-planter.json"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    config = json.loads(raw.decode("utf-8"))
    shape = load_shape()
    assert set(config) == set(shape)
    assert isinstance(config["description"], str) and config["description"]
    assert isinstance(config["prompt"], str) and config["prompt"]
    expected = json.loads(json.dumps(shape).replace("<write root>", "pkg"))
    for key in shape:
        if key not in ("description", "prompt"):
            assert config[key] == expected[key], key


def test_write_config_refuses_a_path_that_is_not_an_agent_worktree(repo, tmp_path):
    r, _ = repo
    with pytest.raises(ValueError, match="agent worktree"):
        agents.write_config(r, agents.REVIEWER())
    with pytest.raises(ValueError, match="agent worktree"):
        agents.write_config(tmp_path, agents.REVIEWER())
    assert not (r / ".kiro").exists()


@pytest.mark.parametrize("kind,root", [("planter", "pkg"), ("hardener", "tests")])
def test_writers_have_one_allow_only_fs_write_rule(worktree, kind, root):
    config = read_json(agents.write_config(worktree, SPECS[kind]()))
    assert config["tools"] == ["read", "write"]
    rules = fs_write_rules(config)
    assert rules == [{"capability": "fs_write", "match": [f"{root}/**"], "effect": "allow"}]
    assert not [r for r in rules if r["effect"] == "deny"]


def test_reviewer_is_read_only_with_no_fs_write_rule(worktree):
    config = read_json(agents.write_config(worktree, agents.REVIEWER()))
    assert config["tools"] == ["read"]
    assert fs_write_rules(config) == []


@pytest.mark.parametrize("kind", sorted(SPECS))
def test_no_agent_has_a_shell(worktree, kind):
    config = read_json(agents.write_config(worktree, SPECS[kind]()))
    for banned in ("shell", "web", "*", "@builtin"):
        assert banned not in config["tools"]
    assert not SHELL_NAMES & set(config["tools"])
    assert "shell" in config["excludedTools"]
    assert {"capability": "shell", "match": ["*"], "effect": "deny"} in config["permissions"]["rules"]


@pytest.mark.parametrize("kind", sorted(SPECS))
def test_prompt_asks_for_the_agent_line_last(kind):
    spec = SPECS[kind]()
    assert f"AGENT: {spec.name}" in spec.prompt


@pytest.mark.parametrize("bad", ["", "/abs", "C:/x", "../up", "a/../b", "pkg/*", "a\nb"])
def test_write_root_must_be_a_plain_relative_path(bad):
    with pytest.raises(ValueError):
        agents.PLANTER(bad)


# ---------------------------------------------------------------------------
# Launch arguments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(SPECS))
def test_launch_args_trust_read_file_only(kind):
    spec = SPECS[kind]()
    args = agents.launch_args(spec, "do the task")
    assert isinstance(args, list) and all(isinstance(a, str) for a in args)
    assert args[:6] == ["kiro-cli", "chat", "--v3", "--no-interactive", "--agent", spec.name]
    assert args[6] == "--trust-tools=read_file"
    assert args[-1] == "do the task"
    assert args.count("--trust-tools=read_file") == 1
    assert [a for a in args if a.startswith("--trust-tools")] == ["--trust-tools=read_file"]
    for arg in args:
        assert "fs_write" not in arg
        assert arg not in ("--trust-all-tools", "-a")
        assert not arg.startswith("--trust-all")
        assert arg not in SHELL_NAMES


def test_launch_args_accept_a_stand_in_prefix():
    args = agents.launch_args(agents.REVIEWER(), "p", [sys.executable, "standin.py"])
    assert args[:3] == [sys.executable, "standin.py", "chat"]


# ---------------------------------------------------------------------------
# AGENT: line
# ---------------------------------------------------------------------------


def test_parse_agent_line_finds_the_last_line():
    out = "hello\nAGENT: red-rabbit-planter first\nmore\nAGENT: red-rabbit-planter done\ntail\n"
    assert agents.parse_agent_line(out) == "AGENT: red-rabbit-planter done"


@pytest.mark.parametrize(
    "out",
    ["", "no line here\n", "agent: red-rabbit-planter done\n", "SUBAGENT: x done\n", "the AGENT: x\n"],
)
def test_parse_agent_line_none(out):
    assert agents.parse_agent_line(out) is None


def test_parse_agent_line_handles_none():
    assert agents.parse_agent_line(None) is None


# ---------------------------------------------------------------------------
# Patches never carry .kiro files
# ---------------------------------------------------------------------------


def test_rabbit_patch_built_from_the_worktree_has_no_kiro_files(repo, worktree):
    r, _ = repo
    spec = agents.PLANTER("pkg")
    agents.write_config(worktree, spec)
    kirohook.write(
        worktree, sys.executable, GUARD_PATH, live.live_dir(r), worktree / "hb", worktree / "pkg"
    )
    kirohook.exclude(worktree)
    (worktree / "pkg" / "mod.py").write_text("VALUE = 2\n", encoding="utf-8")
    # The engine's way: stage everything git sees, then take the staged diff.
    git(worktree, "add", "-A")
    patch = git(worktree, "diff", "--cached", "--binary", "HEAD").stdout
    assert "pkg/mod.py" in patch
    assert ".kiro" not in patch
    git(worktree, "reset", "-q")


# ---------------------------------------------------------------------------
# guarded_run lifecycle (task 6.3). A stand-in replaces kiro-cli.
# ---------------------------------------------------------------------------

from _gitutil import install_containment  # noqa: E402
from redrabbit import containment, githooks  # noqa: E402

STANDIN = r'''
import json, os, shlex, subprocess, sys, time
from pathlib import Path

mode = os.environ.get("RR_STANDIN_MODE", "ok")
out = Path(os.environ["RR_STANDIN_OUT"])
name = sys.argv[sys.argv.index("--agent") + 1]
cwd = os.getcwd()
common = subprocess.run(
    ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
    capture_output=True, encoding="utf-8", errors="replace",
).stdout.strip()
live_dir = Path(common) / "red-rabbit" / "live"

def read_worktree(path):
    # The runner rewrites its live entry (os.replace) while this agent starts, and Windows
    # refuses an open during the replace: retry for a moment, as the runner's writer does.
    deadline = time.monotonic() + 5
    while True:
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)["worktree"]
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)

entries = {}
for p in sorted(live_dir.iterdir()):
    entries[p.name] = read_worktree(p)
record = {"pid": os.getpid(), "cwd": cwd, "entries": entries, "argv": sys.argv[1:]}

def call_hook():
    with open(Path(cwd) / ".kiro" / "hooks" / "red-rabbit-guard.json", encoding="utf-8") as fh:
        command = json.load(fh)["hooks"][0]["action"]["command"]
    payload = json.dumps({
        "hook_event_name": "PreToolUse", "cwd": cwd,
        "tool_name": "read_file", "tool_input": {"path": "pkg/mod.py"},
    })
    argv = command if sys.platform == "win32" else shlex.split(command)
    proc = subprocess.run(argv, input=payload, capture_output=True,
                          encoding="utf-8", errors="replace", cwd=cwd)
    record["hook_exit"] = proc.returncode

def save():
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(record, fh)

if mode != "no-hook":
    call_hook()
save()
if mode == "sleep":
    time.sleep(120)
if mode == "raise":
    raise RuntimeError("stand-in crashed")
if mode != "no-line":
    print("working...")
    print(f"AGENT: {name} ok")
'''


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _same_path(a: str | Path, b: str | Path) -> bool:
    import os

    return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))


class Rig:
    """An installed repository, an agent worktree at the base commit and a stand-in."""

    def __init__(self, tmp: Path, monkeypatch):
        self.repo, self.sha = make_repo(
            {"pkg/mod.py": "VALUE = 1\n", "tests/test_mod.py": "def test_x():\n    pass\n"}
        )
        install_containment(self.repo)
        self.mgr = WorktreeManager()
        self.worktree = self.mgr.create(self.repo, self.sha)
        self.standin = tmp / "standin.py"
        self.standin.write_text(STANDIN, encoding="utf-8")
        self.out = tmp / "standin-out.json"
        self.monkeypatch = monkeypatch
        monkeypatch.setenv("RR_STANDIN_OUT", str(self.out))
        self.calls: list[tuple[tuple, dict]] = []
        real_popen = subprocess.Popen
        calls = self.calls

        class SpyPopen(real_popen):  # subprocess.run goes through Popen too
            def __init__(self, *args, **kwargs):
                calls.append((args, kwargs))
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(subprocess, "Popen", SpyPopen)

    @property
    def prefix(self) -> list[str]:
        return [sys.executable, str(self.standin)]

    def run(self, spec, mode="ok", timeout=60.0, **kw):
        self.monkeypatch.setenv("RR_STANDIN_MODE", mode)
        if self.out.exists():
            self.out.unlink()
        return agents.guarded_run(
            self.repo, self.worktree, spec, "task", timeout,
            kiro_cli=self.prefix, base_commit=self.sha, **kw,
        )

    def agent_calls(self) -> list[tuple[tuple, dict]]:
        return [
            (a, k) for a, k in self.calls
            if isinstance(a[0] if a else k.get("args"), list)
            and (a[0] if a else k["args"])[:2] == self.prefix
        ]

    def standin_record(self) -> dict | None:
        if not self.out.exists():
            return None
        with open(self.out, encoding="utf-8") as fh:
            return json.load(fh)

    def status(self) -> str:
        return git(self.worktree, "status", "--porcelain").stdout

    def close(self) -> None:
        self.monkeypatch.undo()
        self.mgr.remove(self.worktree)
        remove_tree(self.repo)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


KINDS = sorted(SPECS)


@pytest.mark.parametrize("kind", KINDS)
def test_guarded_run_registers_one_entry_with_the_worktree_path(rig, kind):
    spec = SPECS[kind]()
    result = rig.run(spec)
    assert result.verdict == agents.RAN, result.reason
    assert result.agent_line == f"AGENT: {spec.name} ok"
    seen = rig.standin_record()
    assert seen is not None
    assert seen["hook_exit"] == 0
    assert list(seen["entries"]) == [f"{result.entry}.live"]
    assert result.entry.startswith(f"agent-{spec.name}-")
    assert _same_path(seen["entries"][f"{result.entry}.live"], rig.worktree)
    assert _same_path(seen["cwd"], rig.worktree)
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


def test_guarded_run_is_contained_by_default(rig, monkeypatch):
    contained = []
    real = agents._run_agent_contained
    monkeypatch.setattr(agents, "_run_agent_contained", lambda *args: contained.append(args) or real(*args))
    result = rig.run(SPECS[KINDS[0]]())
    assert result.verdict == agents.RAN, result.reason
    assert len(contained) == 1


@pytest.mark.parametrize("kind", KINDS)
def test_guarded_run_launch_call_is_a_list_with_utf8(rig, kind):
    spec = SPECS[kind]()
    rig.run(spec, contained=False)  # the direct launch; run_contained decodes its own output
    calls = rig.agent_calls()
    assert len(calls) == 1
    args, kwargs = calls[0]
    argv = args[0]
    assert argv == agents.launch_args(spec, "task", rig.prefix)
    assert kwargs.get("shell", False) is False
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"
    assert "--trust-tools=read_file" in argv and "--trust-all-tools" not in argv
    for a, k in rig.calls:
        assert k.get("shell", False) is False


@pytest.mark.parametrize("kind", KINDS)
def test_two_runs_get_different_entry_names(rig, kind):
    spec = SPECS[kind]()
    first = rig.run(spec)
    second = rig.run(spec)
    assert first.verdict == second.verdict == agents.RAN
    assert first.entry != second.entry
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_failed_preflight_never_starts_the_agent(rig, kind, tmp_path):
    missing = Path(tempfile.gettempdir()) / "rr-no-such-dir" / "python.exe"
    result = rig.run(SPECS[kind](), hook_python=missing)
    assert result.verdict == agents.DID_NOT_RUN
    assert "preflight" in result.reason
    assert rig.agent_calls() == []
    assert rig.standin_record() is None
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_agent_that_never_triggers_the_hook_did_not_run(rig, kind):
    result = rig.run(SPECS[kind](), mode="no-hook")
    assert result.verdict == agents.DID_NOT_RUN
    assert "heartbeat" in result.reason
    assert result.agent_line is not None  # it printed the line, but the hook never fired
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_exit_zero_without_agent_line_did_not_run(rig, kind):
    result = rig.run(SPECS[kind](), mode="no-line")
    assert result.exit_code == 0
    assert result.verdict == agents.DID_NOT_RUN
    assert "AGENT:" in result.reason
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_timeout_did_not_run_and_entry_removed_after_the_process_ended(rig, kind):
    seen: list[tuple[str, bool | None]] = []
    real_unregister = live.unregister

    def spy(repo, rabbit_id):
        record = rig.standin_record()
        # On Linux the stand-in runs inside a bwrap PID namespace (procguard._pidns_argv), so the
        # pid it records is namespace-local and means a different process on the host: its
        # liveness cannot be observed from here. Only Windows runs the stand-in directly.
        alive = record is not None and _alive(record["pid"]) if sys.platform == "win32" else None
        seen.append((rabbit_id, alive))
        return real_unregister(repo, rabbit_id)

    rig.monkeypatch.setattr(live, "unregister", spy)
    result = rig.run(SPECS[kind](), mode="sleep", timeout=5.0)
    assert result.verdict == agents.DID_NOT_RUN
    assert "timed out" in result.reason
    assert seen == [(result.entry, False if sys.platform == "win32" else None)]
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_agent_that_raises_leaves_nothing_behind(rig, kind):
    result = rig.run(SPECS[kind](), mode="raise")
    assert result.verdict == agents.DID_NOT_RUN
    assert result.exit_code not in (0, None)
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_engine_error_while_starting_removes_the_entry_in_finally(rig, kind):
    real_popen = subprocess.Popen

    class Boom(real_popen):
        def __init__(self, *args, **kwargs):
            argv = args[0] if args else kwargs.get("args")
            # Windows launches the stand-in directly; Linux puts a bwrap PID-namespace wrapper
            # in front of it, so match the stand-in's argv anywhere in the list.
            n = len(rig.prefix)
            if isinstance(argv, list) and any(argv[i:i + n] == rig.prefix for i in range(len(argv))):
                raise OSError("cannot start the agent")
            super().__init__(*args, **kwargs)

    rig.monkeypatch.setattr(subprocess, "Popen", Boom)
    with pytest.raises(OSError, match="cannot start"):
        rig.run(SPECS[kind]())
    assert live.read_live(rig.repo) == ("empty", [])
    assert rig.status() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_guarded_run_refuses_before_registering_when_verify_fails(rig, kind):
    hook = githooks.hooks_dir(rig.repo) / "pre-commit"
    hook.unlink()
    registered: list[str] = []
    real_register = live.register

    def spy(repo, rabbit_id, worktree):
        registered.append(rabbit_id)
        return real_register(repo, rabbit_id, worktree)

    rig.monkeypatch.setattr(live, "register", spy)
    with pytest.raises(containment.ContainmentError):
        rig.run(SPECS[kind]())
    assert registered == []
    assert rig.agent_calls() == []
    assert live.read_live(rig.repo) == ("empty", [])
    install_containment(rig.repo)


def test_hardener_refuses_a_worktree_with_a_patch_applied(rig):
    patch = "--- a/pkg/mod.py\n+++ b/pkg/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
    WorktreeManager.apply(rig.worktree, patch)
    with pytest.raises(ValueError, match="clean"):
        rig.run(agents.HARDENER("tests"))
    assert rig.agent_calls() == []
    assert live.read_live(rig.repo) == ("empty", [])


def test_hardener_refuses_a_worktree_not_at_the_base_commit(rig):
    empty_hooks = Path(tempfile.mkdtemp(prefix="rr-test-nohooks-"))
    try:
        (rig.worktree / "pkg" / "mod.py").write_text("VALUE = 3\n", encoding="utf-8")
        git(rig.worktree, "-c", f"core.hooksPath={empty_hooks}", "commit", "-q", "-am", "moved")
    finally:
        remove_tree(empty_hooks)
    with pytest.raises(ValueError, match="base commit"):
        rig.run(agents.HARDENER("tests"))
    assert rig.agent_calls() == []
