"""Kiro hook: guard kiro mode, command wrapper, hook file, exclude and preflight."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import _guard, containment, kirohook

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "kiro_payloads"
GUARD = Path(_guard.__file__).resolve()
IS_WIN = sys.platform == "win32"

# Shells the wrapper command must work from, per platform.
SHELLS = ["powershell", "cmd"] if IS_WIN else ["sh"]


def fixture_payload(tool: str) -> dict:
    with open(FIXTURES / f"{tool}.json", encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture
def spaced(tmp_path_factory):
    """A scratch folder whose path contains a space, under the system temp dir."""
    base = Path(tempfile.mkdtemp(prefix="rr-kiro-"))
    folder = base / "with space"
    folder.mkdir()
    yield folder
    remove_tree(base)


class Env:
    """Live folder, heartbeat and write root in a scratch folder."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.live = folder / "live dir"
        self.live.mkdir()
        self.heartbeat = folder / "state" / "heartbeat"
        self.root = folder / "root"
        self.root.mkdir()
        self.guard = folder / "_guard.py"
        shutil.copyfile(GUARD, self.guard)

    def make_live(self, name: str = "r1.live") -> None:
        (self.live / name).write_text("{}", encoding="utf-8")

    def clear(self) -> None:
        for entry in self.live.iterdir():
            entry.unlink()

    def argv(self, write_root: bool = True, live: Path | None = None) -> list[str]:
        args = [
            "--live-dir", str(live if live is not None else self.live),
            "--heartbeat", str(self.heartbeat),
        ]
        if write_root:
            args += ["--write-root", str(self.root)]
        return args

    def command(self, **overrides) -> str:
        params = dict(
            python=sys.executable,
            guard=self.guard,
            live_dir=self.live,
            heartbeat=self.heartbeat,
            write_root=self.root,
        )
        params.update(overrides)
        return kirohook.build_command(**params)


@pytest.fixture
def env(spaced):
    return Env(spaced)


def kiro(env: Env, payload, **kw) -> int:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return _guard.kiro_main(env.argv(**kw), data)


def run_wrapper(command: str, payload: bytes, shell: str) -> int:
    """Run the hook command the way a hook runner would, from a spaced working dir."""
    if shell == "powershell":
        # powershell.exe -Command reports 0 or 1 for the last native command, so a
        # faithful runner ends with `exit $LASTEXITCODE` to keep the real status.
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                "-Command", command + "; exit $LASTEXITCODE"]
    elif shell == "cmd":
        argv = command  # a string, handed to CreateProcess as it stands (it starts with cmd /d /c)
    else:
        argv = shlex.split(command)
    proc = subprocess.run(
        argv,
        input=payload,
        capture_output=True,
        cwd=tempfile.gettempdir(),
        shell=False,
        timeout=120,
    )
    return proc.returncode


def tool_payload(tool: str, **tool_input) -> dict:
    return {"hook_event_name": "PreToolUse", "cwd": str(Path.cwd()), "tool_name": tool,
            "tool_input": tool_input}


# ---------------------------------------------------------------- hook file


def make_agent_worktree():
    repo, sha = make_repo({"a.txt": "x\n"})
    wt = Path(tempfile.mkdtemp(prefix="rr-agent-wt-"))
    wt.rmdir()
    git(repo, "worktree", "add", "--detach", str(wt), sha)
    return repo, wt


def cleanup(repo: Path, wt: Path) -> None:
    git(repo, "worktree", "remove", "--force", str(wt), check=False)
    remove_tree(wt)
    remove_tree(repo)


def test_write_produces_valid_hook_file(env):
    repo, wt = make_agent_worktree()
    try:
        path = kirohook.write(wt, sys.executable, env.guard, env.live, env.heartbeat, env.root)
        assert path == wt / ".kiro" / "hooks" / "red-rabbit-guard.json"
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        doc = json.loads(raw.decode("utf-8"))
        assert doc["version"] == "v1"
        assert len(doc["hooks"]) == 1
        hook = doc["hooks"][0]
        assert hook["trigger"] == "PreToolUse"
        assert hook["matcher"] == "*"
        assert hook["action"]["type"] == "command"
        assert hook["action"]["command"] == env.command()
        assert not (wt / ".gitignore").exists()
        assert not (repo / ".gitignore").exists()
        assert not (repo / ".kiro").exists()
    finally:
        cleanup(repo, wt)


def test_write_refuses_anything_but_an_agent_worktree(env, spaced):
    repo, wt = make_agent_worktree()
    try:
        plain = spaced / "plain"
        plain.mkdir()
        for bad in (repo, plain, spaced / "missing"):
            with pytest.raises(ValueError):
                kirohook.write(bad, sys.executable, env.guard, env.live, env.heartbeat)
        assert not (repo / ".kiro").exists()
        assert not (plain / ".kiro").exists()
    finally:
        cleanup(repo, wt)


# ---------------------------------------------------------------- wrapper


@pytest.mark.parametrize("shell", SHELLS)
def test_wrapper_runs_from_spaced_paths(env, shell):
    command = env.command()
    env.make_live()
    assert run_wrapper(command, json.dumps(fixture_payload("execute_pwsh")).encode(), shell) == 2
    assert run_wrapper(command, json.dumps(fixture_payload("read_file")).encode(), shell) == 0
    env.clear()
    for tool in ("execute_pwsh", "read_file", "fs_write", "made_up"):
        assert run_wrapper(command, json.dumps(tool_payload(tool)).encode(), shell) == 0, tool
    assert env.heartbeat.exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_wrapper_fails_closed(env, spaced, shell):
    env.make_live()
    payload = json.dumps(fixture_payload("read_file")).encode()  # would be allowed
    raising = spaced / "raising guard.py"
    raising.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
    exe = "python.exe" if IS_WIN else "python"
    cases = {
        "wrong interpreter": env.command(python=spaced / "nodir" / exe),
        "missing guard": env.command(guard=spaced / "noguard.py"),
        "guard that raises": env.command(guard=raising),
    }
    for name, command in cases.items():
        assert run_wrapper(command, payload, shell) == 2, name
    # Control: the same payload is allowed by a working command.
    assert run_wrapper(env.command(), payload, shell) == 0


def test_build_command_rejects_newlines(env):
    with pytest.raises(ValueError):
        env.command(live_dir=Path("a\nb"))


# ---------------------------------------------------------------- allowlist


def test_allowlist_is_covered_by_fixtures():
    captured = {fixture_payload(p.stem)["tool_name"] for p in FIXTURES.glob("*.json")}
    assert _guard.ALLOWED_TOOLS <= captured
    assert _guard.ALLOWED_TOOLS == {"read_file", "fs_write", "str_replace"}
    assert "execute_pwsh" not in _guard.ALLOWED_TOOLS
    assert _guard.WRITE_TOOLS <= _guard.ALLOWED_TOOLS


def test_non_allowlisted_tools_are_denied_while_live(env):
    env.make_live()
    for tool in ("execute_pwsh", "web_search", "fetch_webpage", "@mcp/some_tool", "unknown", ""):
        assert kiro(env, tool_payload(tool)) == 2, tool
    assert kiro(env, fixture_payload("execute_pwsh")) == 2
    assert kiro(env, fixture_payload("read_file")) == 0


def test_empty_list_allows_every_tool(env):
    for tool in ("execute_pwsh", "web_search", "read_file", "fs_write", "anything"):
        assert kiro(env, tool_payload(tool), write_root=False) == 0, tool


@pytest.mark.parametrize("state", ["missing", "file"])
def test_unreadable_live_list_denies_even_read_file(env, state):
    bad = env.folder / "gone"
    if state == "file":
        bad.write_text("not a folder", encoding="utf-8")
    for tool in ("read_file", "fs_write", "execute_pwsh"):
        assert kiro(env, tool_payload(tool), live=bad) == 2, tool
    # No --live-dir at all is also unreadable.
    assert _guard.kiro_main(["--heartbeat", str(env.heartbeat)],
                            json.dumps(fixture_payload("read_file")).encode()) == 2


# ---------------------------------------------------------------- paths


def write_payload(tool: str, root: Path, target: Path | str, cwd: Path | str | None = None) -> dict:
    payload = fixture_payload(tool)
    payload["tool_input"]["path"] = str(target)
    payload["cwd"] = str(cwd if cwd is not None else root)
    return payload


def test_refusal_text_is_utf8_with_non_ascii_path(env):
    env.make_live()
    target = env.folder / "outside\u00e9" / "f.txt"
    payload = write_payload("fs_write", env.root, target)
    proc = subprocess.run(
        [sys.executable, str(env.guard), "kiro", *env.argv()],
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        cwd=tempfile.gettempdir(),
        shell=False,
        timeout=120,
    )
    assert proc.returncode == 2
    assert "\u00e9" in proc.stderr.decode("utf-8")

@pytest.mark.parametrize("tool", ["fs_write", "str_replace"])
def test_fixture_paths_against_their_parent_as_write_root(env, tool):
    env.make_live()
    payload = fixture_payload(tool)
    if IS_WIN:
        root = Path(payload["tool_input"]["path"]).parent
        sibling = root.parent / (root.name + "-sibling")
        assert _guard.kiro_main(["--live-dir", str(env.live), "--heartbeat", str(env.heartbeat),
                                 "--write-root", str(root)], json.dumps(payload).encode()) == 0
        assert _guard.kiro_main(["--live-dir", str(env.live), "--heartbeat", str(env.heartbeat),
                                 "--write-root", str(sibling)], json.dumps(payload).encode()) == 2
    else:  # the captured paths are Windows paths; use the same shape under the scratch root
        payload = write_payload(tool, env.root, env.root / "a.txt")
        assert kiro(env, payload) == 0
        assert kiro(env, payload, write_root=False) == 2


@pytest.mark.parametrize("tool", ["fs_write", "str_replace"])
def test_path_decisions(env, tool):
    env.make_live()
    root = env.root
    (root / "sub").mkdir()
    outside = env.folder / "outside"
    outside.mkdir()

    def code(target, cwd=None, write_root=True):
        return kiro(env, write_payload(tool, root, target, cwd), write_root=write_root)

    assert code(root / "a.txt") == 0
    assert code(root / "sub" / "deeper" / "new.txt") == 0
    assert code(outside / "a.txt") == 2
    assert code(env.folder / "root-sibling" / "a.txt") == 2  # shares a name prefix with the root
    assert code(root / ".." / "outside" / "a.txt") == 2
    assert code(root / "sub" / ".." / ".." / "x.txt") == 2
    assert code(root / "a.txt", write_root=False) == 2
    # Relative paths resolve against the payload cwd.
    assert code("a.txt", cwd=root) == 0
    assert code(os.path.join("..", "outside", "a.txt"), cwd=root) == 2
    assert code("a.txt", cwd=outside) == 2
    assert code("a.txt", cwd="relative-cwd") == 2
    # Missing or wrong-typed path.
    bad = write_payload(tool, root, root / "a.txt")
    bad["tool_input"] = {"text": "x"}
    assert kiro(env, bad) == 2
    bad["tool_input"] = {"path": 5}
    assert kiro(env, bad) == 2
    bad["tool_input"] = "path"
    assert kiro(env, bad) == 2


def test_symlink_out_of_the_root_is_denied(env):
    env.make_live()
    outside = env.folder / "outside"
    outside.mkdir()
    link = env.root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError) as exc:
        pytest.skip(f"symlinks are not available here: {exc}")
    assert kiro(env, write_payload("fs_write", env.root, link / "a.txt")) == 2
    assert kiro(env, write_payload("fs_write", env.root, env.root / "real.txt")) == 0


@pytest.mark.skipif(not IS_WIN, reason="case-insensitive paths are a Windows rule")
def test_different_case_path_inside_root_is_allowed(env):
    env.make_live()
    target = str(env.root / "Sub" / "A.txt").swapcase()
    assert kiro(env, write_payload("fs_write", env.root, target)) == 0
    outside = str(env.folder / "outside" / "a.txt").swapcase()
    assert kiro(env, write_payload("fs_write", env.root, outside)) == 2


# ---------------------------------------------------------------- command text is never read


@pytest.mark.parametrize("live_state", ["live", "empty"])
def test_command_text_never_changes_the_exit(env, live_state):
    if live_state == "live":
        env.make_live()
    variants = [
        "git commit", "git    commit", "git\tcommit", "git commit --no-verify",
        "'git' 'commit'", '"git" "commit"', "", "ls", "echo hi; git  push", "\u00e9\u4e2d",
    ]
    for tool in ("execute_pwsh", "read_file", "web_search"):
        codes = {
            kiro(env, tool_payload(tool, command=v), write_root=False) for v in variants
        }
        assert len(codes) == 1, (tool, codes)
        assert codes == ({0} if live_state == "empty" or tool == "read_file" else {2})


# ---------------------------------------------------------------- malformed input


@pytest.mark.parametrize("live_state", ["live", "empty"])
@pytest.mark.parametrize(
    "stdin",
    [
        b"",
        b"\xff\xfe\x00",
        b"\xef\xbb\xbf{}",
        b"not json",
        b"null",
        b"[]",
        b'["tool_name", "read_file"]',
        b"{}",
        b'{"tool_input": {}}',
        b'{"tool_name": 5}',
        b'{"tool_name": null}',
        b'{"tool_name": ["read_file"]}',
    ],
)
def test_malformed_payload_exits_2(env, stdin, live_state):
    if live_state == "live":
        env.make_live()
    assert kiro(env, stdin) == 2


# ---------------------------------------------------------------- heartbeat


def test_heartbeat_is_written_on_every_call(env):
    env.make_live()
    cases = [
        json.dumps(fixture_payload("read_file")).encode(),  # allowed
        json.dumps(fixture_payload("execute_pwsh")).encode(),  # refused
        b"garbage",  # malformed
        b"",
    ]
    for stdin in cases:
        if env.heartbeat.exists():
            env.heartbeat.unlink()
        kiro(env, stdin)
        assert env.heartbeat.exists(), stdin
    # Also with an unreadable live list.
    env.heartbeat.unlink()
    kiro(env, fixture_payload("read_file"), live=env.folder / "gone")
    assert env.heartbeat.exists()


def test_unwritable_heartbeat_does_not_change_the_exit(env):
    env.make_live()
    blocker = env.folder / "blocker"
    blocker.write_text("a file, so nothing can be created below it", encoding="utf-8")
    directory = env.folder / "a-directory"
    directory.mkdir()
    for hb in (blocker / "hb", directory):
        for tool, expected in (("read_file", 0), ("execute_pwsh", 2)):
            argv = ["--live-dir", str(env.live), "--heartbeat", str(hb)]
            data = json.dumps(tool_payload(tool)).encode()
            assert _guard.kiro_main(argv, data) == expected
    # Malformed stays 2, empty list stays 0.
    assert _guard.kiro_main(["--live-dir", str(env.live), "--heartbeat", str(directory)], b"x") == 2
    env.clear()
    assert _guard.kiro_main(["--live-dir", str(env.live), "--heartbeat", str(directory)],
                            json.dumps(tool_payload("execute_pwsh")).encode()) == 0


# ---------------------------------------------------------------- exclude


def test_exclude_hides_the_files_and_is_idempotent():
    repo, wt = make_agent_worktree()
    try:
        patterns = list(containment.EXCLUDE_PATTERNS)
        (wt / ".kiro" / "agents").mkdir(parents=True)
        (wt / ".kiro" / "hooks").mkdir(parents=True)
        (wt / ".kiro" / "agents" / "red-rabbit-planter.json").write_text("{}", encoding="utf-8")
        (wt / ".kiro" / "hooks" / "red-rabbit-guard.json").write_text("{}", encoding="utf-8")
        assert git(wt, "status", "--porcelain").stdout.strip() != ""
        kirohook.exclude(wt, patterns)
        assert git(wt, "status", "--porcelain").stdout == ""
        for rel in (".kiro/agents/red-rabbit-planter.json", ".kiro/hooks/red-rabbit-guard.json"):
            out = git(wt, "check-ignore", "-v", rel).stdout
            assert "info/exclude" in out.replace("\\", "/"), out
        shared = Path(git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
        exclude_file = shared / "info" / "exclude"
        first = exclude_file.read_bytes()
        kirohook.exclude(wt, patterns)
        kirohook.exclude(repo, patterns)  # from the main checkout it is the same file
        assert exclude_file.read_bytes() == first
        text = first.decode("utf-8")
        for pattern in patterns:
            assert text.splitlines().count(pattern) == 1
        # Cleaning up: containment.uninstall drops exactly those lines.
        containment.uninstall(repo)
        left = exclude_file.read_text(encoding="utf-8").splitlines()
        assert not [line for line in left if line in patterns]
    finally:
        cleanup(repo, wt)


def test_exclude_from_a_linked_worktree_edits_the_shared_file():
    repo, wt = make_agent_worktree()
    try:
        kirohook.exclude(wt, ["/only-from-worktree"])
        main_exclude = repo / ".git" / "info" / "exclude"
        assert "/only-from-worktree" in main_exclude.read_text(encoding="utf-8").splitlines()
        assert not (wt / ".git").is_dir()  # the worktree has a .git file, not its own folder
    finally:
        cleanup(repo, wt)


# ---------------------------------------------------------------- preflight


def test_preflight_true_for_a_working_command_and_false_for_a_broken_one(env, spaced):
    env.make_live("agent-x.live")  # the probe is refused only while an entry exists
    good = env.command()
    assert kirohook.preflight(good, spaced, env.heartbeat) is True
    assert env.heartbeat.exists()  # the guard really ran
    exe = "python.exe" if IS_WIN else "python"
    wrong = env.command(python=spaced / "nodir" / exe)
    # The wrapper turns a missing interpreter into exit 2 too; the missing heartbeat
    # is what shows the guard never ran, so preflight says False.
    assert run_wrapper(wrong, b"{}", SHELLS[-1]) == 2
    assert kirohook.preflight(wrong, spaced, env.heartbeat) is False
    assert not env.heartbeat.exists()
    missing_guard = env.command(guard=spaced / "noguard.py")
    assert kirohook.preflight(missing_guard, spaced, env.heartbeat) is False


def test_preflight_false_when_the_list_is_empty(env, spaced):
    # With nothing live the probe is allowed (exit 0), so it is not a working block.
    assert kirohook.preflight(env.command(), spaced, env.heartbeat) is False

# ---------------------------------------------------------------------------
# --read-root (planter edit 1.7)
# ---------------------------------------------------------------------------


def _read_payload(path, cwd=None):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "read_file", "tool_input": {}}
    if path is not None:
        payload["tool_input"] = {"path": path}
    if cwd is not None:
        payload["cwd"] = cwd
    return json.dumps(payload).encode("utf-8")


def _read_rig(tmp_path):
    live_dir = tmp_path / "live"
    live_dir.mkdir()
    (live_dir / "agent-x").write_text("x", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("o", encoding="utf-8")
    argv = ["--live-dir", str(live_dir), "--heartbeat", str(tmp_path / "hb"), "--read-root", str(root)]
    return argv, root, outside


@pytest.mark.parametrize(
    "path",
    ["~/x", "~user/x", "$HOME/x", "%USERPROFILE%/x", " a.txt", "a.txt ", "missing.txt", None, ""],
)
def test_read_root_refuses_unsafe_paths(tmp_path, path):
    argv, root, _ = _read_rig(tmp_path)
    raw = path if path in (None, "") or not path.startswith(" ") else path
    if raw == "missing.txt":
        raw = str(root / "missing.txt")
    assert _guard.kiro_main(argv, _read_payload(raw)) == 2


def test_read_root_refuses_outside_and_relative_without_cwd(tmp_path):
    argv, root, outside = _read_rig(tmp_path)
    assert _guard.kiro_main(argv, _read_payload(str(outside))) == 2
    assert _guard.kiro_main(argv, _read_payload("a.txt")) == 2
    assert _guard.kiro_main(argv, _read_payload("a.txt", cwd="relative")) == 2


def test_read_root_allows_existing_inside_and_relative_with_cwd(tmp_path):
    argv, root, _ = _read_rig(tmp_path)
    assert _guard.kiro_main(argv, _read_payload(str(root / "a.txt"))) == 0
    assert _guard.kiro_main(argv, _read_payload("a.txt", cwd=str(root))) == 0


def test_no_read_root_flag_leaves_reads_unchanged(tmp_path):
    argv, root, outside = _read_rig(tmp_path)
    argv = argv[:-2]
    assert _guard.kiro_main(argv, _read_payload(str(outside))) == 0
    assert _guard.kiro_main(argv, _read_payload("~/x")) == 0


def test_build_command_unchanged_without_read_root_and_literal_with_it(tmp_path):
    base = kirohook.build_command("python", "g.py", "live", "hb", "wr")
    assert kirohook.build_command("python", "g.py", "live", "hb", "wr", None) == base
    with_read = kirohook.build_command("python", "g.py", "live", "hb", "wr", "rr")
    if os.name == "nt":
        assert "--write-root wr --read-root rr" in with_read
    else:
        outer = shlex.split(with_read)
        assert outer[:2] == ["sh", "-c"]
        args = shlex.split(outer[2])
        i = args.index("--write-root")
        assert args[i:i + 4] == ["--write-root", "wr", "--read-root", "rr"]
    assert with_read.count("--read-root") == 1
    assert "--read-root" not in base
