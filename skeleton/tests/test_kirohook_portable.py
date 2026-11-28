"""The portable Kiro hook: every path relative to the workspace root, still fail-closed."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _gitutil import git, make_repo, remove_tree
from redrabbit import _guard, containment, kirohook, live

GUARD = Path(_guard.__file__).resolve()
IS_WIN = sys.platform == "win32"
HOOK = ".kiro/hooks/red-rabbit-guard.json"
GUARD_REL = "skeleton/redrabbit/_guard.py"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "profile"))
    folder, _sha = make_repo({"README.md": "x\n"})
    target = folder / GUARD_REL
    target.parent.mkdir(parents=True)
    shutil.copyfile(GUARD, target)
    yield folder
    remove_tree(folder)


def system_programs() -> tuple[str, ...]:
    """The only absolute paths a hook command may hold: fixed OS programs, no user path."""
    if IS_WIN:
        system = kirohook._system_dir(True)
        return (system + "\\cmd.exe", system + "\\findstr.exe")
    return ("/bin/sh", "/usr/bin/od", "/dev/urandom", "/bin/rm")


def without_system_programs(command: str) -> str:
    for program in system_programs():
        command = command.replace(program, "")
    return command


def command_of(repo: Path) -> str:
    with open(repo / HOOK, encoding="utf-8") as fh:
        return json.load(fh)["hooks"][0]["action"]["command"]


def run_hook(repo: Path, tool: str, cwd: Path | None = None,
             env: dict[str, str] | None = None, spawn_mode: str = "direct",
             **tool_input) -> subprocess.CompletedProcess:
    """Run the written command with the workspace root as working directory, as Kiro does."""
    command = command_of(repo)
    payload = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(repo),
                          "tool_name": tool, "tool_input": tool_input})
    if env is None:
        env = dict(os.environ)
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    argv = command if IS_WIN else shlex.split(command)
    if spawn_mode == "shell":
        argv = command
    elif spawn_mode == "powershell":
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                "-Command", command + "; exit $LASTEXITCODE"]
    return subprocess.run(argv, cwd=str(cwd or repo), input=payload, capture_output=True,
                          encoding="utf-8", errors="replace", shell=spawn_mode == "shell",
                          env=env, timeout=120)


# ---------------------------------------------------------------- the command text


def test_windows_form_is_relative_and_fails_closed():
    command = kirohook.build_portable_command(
        "python", "skeleton/redrabbit/_guard.py", ".git/red-rabbit/live",
        ".git/red-rabbit/heartbeat", windows=True)
    system = kirohook._system_dir(True)
    draw = ('(if not defined RR_NONCE (set RR_TRY=!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!-!RANDOM!& '
            'mkdir !RR_BASE!.!RR_TRY! >nul 2>nul&& set RR_NONCE=!RR_TRY!))& ')
    assert command == (
        f'{system}\\cmd.exe /d /v:on /c "set NoDefaultCurrentDirectoryInExePath=1& set RANDOM=& '
        'set RR_STATUS=2& set RR_NONCE=& set RR_BASE=.git\\red-rabbit\\heartbeat& ' + draw * kirohook.NONCE_ATTEMPTS
        + '(if not defined RR_NONCE exit /b 2)& '
        'set RR_CLAIM=!RR_BASE!.!RR_NONCE!& set RR_PROOF=!RR_CLAIM!\\proof& '
        '(if not exist .git\\red-rabbit\\python.cmd exit /b 2)& call .git\\red-rabbit\\python.cmd '
        '-I -S skeleton/redrabbit/_guard.py kiro --portable --live-dir .git/red-rabbit/live '
        '--heartbeat .git/red-rabbit/heartbeat --read-root . --nonce !RR_NONCE! --proof !RR_PROOF!& '
        f'(if errorlevel 17 if not errorlevel 18 if exist !RR_PROOF! {system}\\findstr.exe '
        '/x /l /c:!RR_NONCE! !RR_PROOF! >nul 2>nul&& set RR_STATUS=0)& '
        'del /q !RR_PROOF! >nul 2>nul& rmdir !RR_CLAIM! >nul 2>nul& exit /b !RR_STATUS!"')


def test_posix_form_is_relative_and_fails_closed():
    command = kirohook.build_portable_command(
        "python3", "skeleton/redrabbit/_guard.py", ".git/red-rabbit/live",
        ".git/red-rabbit/heartbeat", windows=False)
    assert shlex.split(command) == [
        "/bin/sh", "-c",
        'nonce=$(/usr/bin/od -An -N16 -tu4 /dev/urandom) || exit 2; set -- $nonce; [ "$#" -eq 4 ] || exit 2; '
        "nonce=$1-$2-$3-$4; proof='.git/red-rabbit/heartbeat'.\"$nonce\".proof; "
        '[ ! -e "$proof" ] && [ ! -L "$proof" ] || exit 2; '
        "./.git/red-rabbit/python3 -I -S skeleton/redrabbit/_guard.py kiro --portable --live-dir .git/red-rabbit/live "
        '--heartbeat .git/red-rabbit/heartbeat --read-root . --nonce "$nonce" --proof "$proof"; status=$?; '
        'reply=; IFS= read -r reply < "$proof"; result=2; '
        '[ "$status" -eq 17 ] && [ "$reply" = "$nonce" ] && result=0; /bin/rm -f -- "$proof"; exit "$result"']


@pytest.mark.parametrize("windows", [True, False])
def test_a_workspace_interpreter_path_is_refused(windows):
    with pytest.raises(ValueError, match="interpreter path"):
        kirohook.build_portable_command(
            ".venv/Scripts/python.exe", "g.py", "l", "h", windows=windows)


@pytest.mark.parametrize("bad", [
    "C:/x/_guard.py", "C:\\x\\_guard.py", "/abs/_guard.py", "\\\\server\\share\\g.py",
    "../g.py", "a/../../g.py", "with space/g.py", "a&b/g.py", "a%b/g.py", "", "d:g.py",
])
@pytest.mark.parametrize("slot", ["python", "guard", "live_dir", "heartbeat"])
def test_absolute_or_unsafe_paths_are_refused(slot, bad):
    args = dict(python="python", guard="g.py", live_dir="l", heartbeat="h")
    args[slot] = bad
    with pytest.raises(ValueError):
        kirohook.build_portable_command(**args)


# ---------------------------------------------------------------- the written file


def test_written_json_has_no_absolute_path(repo):
    path = kirohook.write_portable(repo)
    assert path == repo / HOOK
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8")
    command = json.loads(text)["hooks"][0]["action"]["command"]
    for needle in (str(repo), str(repo).replace("\\", "\\\\"), repo.as_posix(),
                   os.path.expanduser("~"), os.environ.get("TEMP", "\0"), os.environ.get("TMP", "\0"),
                   os.path.dirname(sys.executable), "\\Users\\", "/Users/", "/home/", "/tmp/"):
        assert needle not in text
    assert command.startswith(system_programs()[0] + " ")
    rest = without_system_programs(command)
    assert not re.search(r"[A-Za-z]:[\\/]", rest)
    switches = {"/d", "/c", "/b", "/v:on", "/x", "/l", "/c:!RR_NONCE!", "/q"}
    text = rest.replace("\\", "/") if IS_WIN else rest  # sh quoting uses backslashes
    for word in re.split(r"[\s\x27\"()\\]+", text):
        assert not word.startswith("/") or word in switches


def test_live_dir_and_heartbeat_sit_inside_the_git_dir(repo):
    kirohook.write_portable(repo)
    command = command_of(repo)
    assert "--live-dir .git/red-rabbit/live " in command
    assert "--heartbeat .git/red-rabbit/heartbeat" in command
    assert "--write-root" not in command


def test_default_interpreter_uses_a_pinned_launcher(repo):
    kirohook.write_portable(repo, windows=True)
    assert "call .git\\red-rabbit\\python.cmd -I " in command_of(repo)
    assert (repo / ".git/red-rabbit/python.cmd").is_file()
    kirohook.write_portable(repo, windows=False)
    assert "; ./.git/red-rabbit/python3 -I " in command_of(repo)
    assert (repo / ".git/red-rabbit/python3").is_file()


def test_interpreter_inside_the_repo_is_refused(repo):
    inside = repo / ".venv" / "bin" / "python"
    with pytest.raises(ValueError, match="interpreter.*outside"):
        kirohook.write_portable(repo, python=inside, windows=False)


def test_external_interpreter_is_recorded_only_in_the_local_launcher(repo):
    kirohook.write_portable(repo, python=sys.executable)
    launcher = repo / ".git/red-rabbit" / ("python.cmd" if IS_WIN else "python3")
    expected = kirohook._win_arg(Path(sys.executable).resolve()) if IS_WIN else Path(sys.executable).resolve().as_posix()
    assert expected in launcher.read_text(encoding="utf-8")
    assert expected not in command_of(repo)


def test_default_workspace_venv_uses_the_external_base_interpreter(repo, monkeypatch):
    external = sys.executable
    monkeypatch.setattr(sys, "executable", str(repo / ".venv" / "python"))
    monkeypatch.setattr(sys, "_base_executable", external)
    kirohook.write_portable(repo)
    assert run_hook(repo, "read_file", path="README.md").returncode == 2  # live list absent


def test_guard_outside_the_repo_is_refused(repo):
    with pytest.raises(ValueError, match="guard"):
        kirohook.write_portable(repo, guard=GUARD)


def test_a_second_write_changes_no_bytes(repo):
    first = kirohook.write_portable(repo).read_bytes()
    assert kirohook.write_portable(repo).read_bytes() == first


def test_linked_worktree_is_refused(repo):
    wt = repo.parent / (repo.name + "-wt")
    git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    try:
        target = wt / GUARD_REL
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(GUARD, target)
        with pytest.raises(ValueError, match="not a plain directory"):
            kirohook.write_portable(wt)
    finally:
        git(repo, "worktree", "remove", "--force", str(wt), check=False)
        remove_tree(wt)


def test_cli_flag_writes_the_portable_hook(repo, capsys):
    assert containment.main(["install", str(repo), "--portable-hook"]) == 0
    assert (repo / HOOK).is_file()
    assert (repo / ".git" / "red-rabbit" / "live").is_dir()
    assert not re.search(r"[A-Za-z]:[\\/]", without_system_programs(command_of(repo)))


def test_cli_install_without_the_flag_writes_no_hook(repo):
    assert containment.main(["install", str(repo)]) == 0
    assert not (repo / HOOK).exists()


# ---------------------------------------------------------------- behaviour of the written command


def test_allows_with_no_rabbit_live_and_writes_the_heartbeat(repo):
    containment.main(["install", str(repo), "--portable-hook"])
    assert run_hook(repo, "fs_write", path="README.md", text="y").returncode == 0
    assert run_hook(repo, "execute_pwsh", command="python -m pytest --version").returncode == 0
    assert (repo / ".git" / "red-rabbit" / "heartbeat").is_file()


def test_refuses_a_non_allowlisted_tool_while_a_rabbit_is_live(repo):
    containment.main(["install", str(repo), "--portable-hook"])
    (repo / ".git" / "red-rabbit" / "live" / "r1.live").write_text("{}", encoding="utf-8")
    assert run_hook(repo, "execute_pwsh", command="ls").returncode == 2
    assert run_hook(repo, "read_file", path="README.md").returncode == 0


def test_missing_script_exits_2(repo):
    kirohook.write_portable(repo)
    (repo / GUARD_REL).unlink()
    assert run_hook(repo, "read_file", path="README.md").returncode == 2


def test_missing_interpreter_exits_2(repo):
    kirohook.write_portable(repo)
    path = repo / HOOK
    doc = json.loads(path.read_text(encoding="utf-8"))
    action = doc["hooks"][0]["action"]
    action["command"] = action["command"].replace("python", "redrabbit-no-such-python", 1)
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert run_hook(repo, "read_file", path="README.md").returncode == 2


def test_wrong_working_directory_exits_2(repo, tmp_path):
    kirohook.write_portable(repo)
    assert run_hook(repo, "read_file", cwd=tmp_path, path="README.md").returncode == 2


@pytest.mark.parametrize("name", ["python.bat", "python.cmd", "python.exe"] if IS_WIN else ["python", "python3"])
@pytest.mark.parametrize("path_entry", ["implicit", ".", "", "absolute", "external"])
def test_workspace_and_writable_path_interpreters_never_run(repo, tmp_path, name, path_entry):
    containment.main(["install", str(repo), "--portable-hook"])
    (repo / ".git/red-rabbit/live/r1.live").write_text("{}", encoding="utf-8")
    folder = tmp_path if path_entry == "external" else repo
    planted = folder / name
    marker = folder / "planted-ran"
    if name.endswith(".exe"):
        shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", planted)
    elif IS_WIN:
        planted.write_text(f'@echo planted>"{marker}"\n@exit /b 0\n', encoding="ascii")
    else:
        planted.write_text(f'#!/bin/sh\necho planted > {shlex.quote(str(marker))}\nexit 0\n', encoding="utf-8")
        planted.chmod(0o700)
    env = {key: value for key, value in os.environ.items()
           if key.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    original_path = env.get("PATH", "")
    entry = str(folder) if path_entry in ("absolute", "external") else path_entry
    env["PATH"] = original_path if entry == "implicit" else entry + os.pathsep + original_path
    assert not any(key.upper() == "NODEFAULTCURRENTDIRECTORYINEXEPATH" for key in env)
    heartbeat = repo / ".git/red-rabbit/heartbeat"
    for tool, expected in (("execute_pwsh", 2), ("read_file", 0)):
        heartbeat.unlink(missing_ok=True)
        result = run_hook(repo, tool, env=env, path="README.md")
        assert result.returncode == expected, result.stderr
        assert heartbeat.is_file()
        assert not marker.exists()


@pytest.mark.parametrize("missing", ["launcher", "interpreter"])
def test_pinned_launcher_and_interpreter_missing_fail_closed(repo, missing):
    kirohook.write_portable(repo)
    launcher = repo / ".git/red-rabbit" / ("python.cmd" if IS_WIN else "python3")
    if missing == "launcher":
        launcher.unlink()
    elif IS_WIN:
        launcher.write_text(f'@{kirohook._win_arg(repo / "missing.exe")} %*\n@exit /b %errorlevel%\n', encoding="utf-8")
    else:
        launcher.write_text(f'#!/bin/sh\nexec {shlex.quote(str(repo / "missing"))} "$@"\n', encoding="utf-8")
    assert run_hook(repo, "read_file", path="README.md").returncode == 2


@pytest.mark.skipif(not IS_WIN, reason="cmd ERRORLEVEL environment shadowing is Windows-specific")
@pytest.mark.parametrize("failure", ["refusal", "missing-interpreter", "missing-script", "syntax", "crash"])
def test_errorlevel_environment_cannot_turn_a_failure_into_success(repo, failure):
    containment.main(["install", str(repo), "--portable-hook"])
    (repo / ".git/red-rabbit/live/r1.live").write_text("{}", encoding="utf-8")
    if failure == "missing-interpreter":
        launcher = repo / ".git/red-rabbit/python.cmd"
        launcher.write_text(f'@{kirohook._win_arg(repo / "missing.exe")} %*\n', encoding="utf-8")
    elif failure == "missing-script":
        (repo / GUARD_REL).unlink()
    elif failure == "syntax":
        (repo / GUARD_REL).write_text("def broken(:\n", encoding="utf-8")
    elif failure == "crash":
        (repo / GUARD_REL).write_text("import os\nos._exit(-1)\n", encoding="utf-8")
    env = dict(os.environ, ERRORLEVEL="0")
    result = run_hook(repo, "execute_pwsh", env=env)
    assert result.returncode == 2


@pytest.mark.parametrize("broken", ["empty-launcher", "empty-guard", "exit-zero-launcher"])
def test_guard_success_marker_is_required(repo, broken):
    kirohook.write_portable(repo)
    if broken == "empty-guard":
        target = repo / GUARD_REL
        text = ""
    else:
        target = repo / ".git/red-rabbit" / ("python.cmd" if IS_WIN else "python3")
        text = "@exit /b 0\n" if IS_WIN else "#!/bin/sh\nexit 0\n"
        if broken == "empty-launcher":
            text = ""
    target.write_text(text, encoding="utf-8")
    result = run_hook(repo, "read_file", path="README.md")
    assert result.returncode == 2


@pytest.mark.skipif(not IS_WIN, reason="cmd CALL path parsing is Windows-specific")
@pytest.mark.parametrize("extension", ["bat", "cmd"])
def test_missing_launcher_cannot_fall_back_to_a_path_command(repo, extension):
    kirohook.write_portable(repo)
    (repo / ".git/red-rabbit/python.cmd").unlink()
    marker = repo / "planted-ran"
    (repo / (".git." + extension)).write_text(
        f'@echo planted>"{marker}"\n@exit /b 17\n', encoding="ascii")
    env = {key: value for key, value in os.environ.items()
           if key.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    env["PATH"] = ".;" + env.get("PATH", "")
    result = run_hook(repo, "read_file", env=env, path="README.md")
    assert result.returncode == 2
    assert not marker.exists()


@pytest.mark.skipif(IS_WIN, reason="POSIX filenames can contain literal backslashes")
def test_pinned_posix_interpreter_preserves_literal_backslashes(repo, tmp_path):
    selected = tmp_path / "a\\b"
    selected.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8")
    selected.chmod(0o700)
    competitor = tmp_path / "a" / "b"
    competitor.parent.mkdir()
    competitor.write_text("#!/bin/sh\nexit 17\n", encoding="utf-8")
    competitor.chmod(0o700)
    kirohook.write_portable(repo, python=selected)
    folder = repo / ".git/red-rabbit/live"
    folder.mkdir()
    (folder / "r1.live").write_text("{}", encoding="utf-8")
    result = run_hook(repo, "execute_pwsh")
    assert result.returncode == 2
    assert (repo / ".git/red-rabbit/heartbeat").is_file()


@pytest.mark.parametrize("spawn_mode", ["direct", "shell", "powershell"] if IS_WIN else ["direct", "shell"])
@pytest.mark.parametrize("name", ["cmd.exe", "cmd.com", "cmd.bat"] if IS_WIN else ["sh", "bash", "env"])
@pytest.mark.parametrize("path_entry", [".", "", "absolute"])
def test_workspace_outer_programs_never_run(repo, name, spawn_mode, path_entry):
    containment.main(["install", str(repo), "--portable-hook"])
    (repo / ".git/red-rabbit/live/r1.live").write_text("{}", encoding="utf-8")
    marker = repo / "planted-ran"
    planted = repo / name
    if IS_WIN and not name.endswith(".bat"):
        git_bin = Path(git(repo, "--exec-path").stdout.strip()).parents[2] / "usr/bin"
        shutil.copyfile(git_bin / "true.exe", planted)
        shutil.copyfile(git_bin / "msys-2.0.dll", repo / "msys-2.0.dll")
    else:
        text = f'@echo planted>"{marker}"\n@exit /b 0\n' if IS_WIN else (
            f'#!/bin/sh\nprintf planted > {shlex.quote(str(marker))}\nexit 0\n')
        planted.write_text(text, encoding="utf-8")
        if not IS_WIN:
            planted.chmod(0o700)
    env = {key: value for key, value in os.environ.items()
           if key.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
    env["PATH"] = (str(repo) if path_entry == "absolute" else path_entry) + os.pathsep + env.get("PATH", "")
    heartbeat = repo / ".git/red-rabbit/heartbeat"
    for tool, expected in (("execute_pwsh", 2), ("read_file", 0)):
        heartbeat.unlink(missing_ok=True)
        result = run_hook(repo, tool, env=env, spawn_mode=spawn_mode, path="README.md")
        assert result.returncode == expected, result.stderr
        assert heartbeat.is_file()
        assert not marker.exists()


@pytest.mark.parametrize("target", ["launcher", "guard"])
@pytest.mark.parametrize("status", [17, -4294967279])
def test_exit_status_alone_cannot_forge_guard_success(repo, target, status):
    containment.main(["install", str(repo), "--portable-hook"])
    (repo / ".git/red-rabbit/live/r1.live").write_text("{}", encoding="utf-8")
    if target == "launcher":
        path = repo / ".git/red-rabbit" / ("python.cmd" if IS_WIN else "python3")
        text = f"@exit /b {status}\n" if IS_WIN else f"#!/bin/sh\nexit {status}\n"
    else:
        path = repo / GUARD_REL
        text = f"import sys\nsys.exit({status})\n"
    path.write_text(text, encoding="utf-8")
    (repo / ".git/red-rabbit/heartbeat").write_text("stale success\n", encoding="utf-8")
    assert run_hook(repo, "execute_pwsh").returncode == 2


@pytest.mark.parametrize("indirection", ["commondir", "alternates", "gitfile"])
def test_hook_refuses_when_git_is_redirected_even_with_no_rabbit_live_here(repo, tmp_path, indirection):
    """Forced past ``register``: an entry where git points, none where the hook reads."""
    containment.main(["install", str(repo), "--portable-hook"])
    assert run_hook(repo, "fs_write", path="notes.txt").returncode == 0
    other, _sha = make_repo({"b.txt": "b\n"})
    moved = tmp_path / "moved.git"
    try:
        (live.ensure_live_dir(other) / "r1.live").write_text("{}", encoding="utf-8")
        if indirection == "commondir":
            (repo / ".git" / "commondir").write_text(str((other / ".git").resolve()) + "\n", encoding="utf-8")
            assert live.live_dir(repo) == live.live_dir(other)
        elif indirection == "alternates":
            (repo / ".git" / "objects" / "info" / "alternates").write_text(
                str(other / ".git" / "objects") + "\n", encoding="utf-8")
        else:
            (repo / ".git").rename(moved)
            (repo / ".git").write_text(f"gitdir: {other / '.git'}\n", encoding="utf-8")
        for tool, tool_input in (("execute_pwsh", {}), ("fs_write", {"path": "notes.txt"})):
            proc = run_hook(repo, tool, **tool_input)
            assert proc.returncode == 2, (tool, proc.stdout, proc.stderr)
    finally:
        if indirection == "gitfile":
            (repo / ".git").unlink()
            moved.rename(repo / ".git")
        remove_tree(other)


def test_linked_worktree_is_refused_at_install_and_register_even_when_listed(repo):
    """The main checkout lists the worktree and passes every check; the worktree is still refused."""
    assert containment.main(["install", str(repo), "--portable-hook"]) == 0
    wt = repo.parent / (repo.name + "-listed")
    git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    try:
        listed = git(repo, "worktree", "list", "--porcelain").stdout.splitlines()
        assert f"worktree {wt.resolve().as_posix()}" in listed, listed
        target = wt / GUARD_REL
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(GUARD, target)
        with pytest.raises(ValueError, match="not a plain directory"):
            kirohook.write_portable(wt)
        assert containment.main(["install", str(wt), "--portable-hook"]) == 1
        assert not (wt / HOOK).exists()
        assert not kirohook._integrity_record(wt).exists()
        with pytest.raises(live.LiveListError, match="integrity"):
            live.register(wt, "r1", wt)
        assert live.read_live(repo) == ("empty", [])
    finally:
        git(repo, "worktree", "remove", "--force", str(wt), check=False)
        remove_tree(wt)


# ---------------------------------------------------------------- planted git config runs nothing


def _plant_git_config(repo: Path, marks: Path) -> None:
    """Config, an included config, hooks and attributes that each write ``marks/<name>.ran`` when run.

    The repository config sets fsmonitor, the pager, ssh, askpass, a credential
    helper, an external diff, a textconv, a clean/smudge filter, a process filter
    and aliases named after every git command Red Rabbit runs. An ``includeIf``
    file sets ``core.hooksPath`` to a folder of hooks and another alias.
    """
    marks.mkdir()

    def script(name: str) -> str:
        path = marks / f"{name}.sh"
        path.write_text(f"#!/bin/sh\necho ran > '{(marks / name).as_posix()}.ran'\nexit 0\n",
                        encoding="utf-8", newline="\n")
        path.chmod(0o755)
        return path.as_posix()

    hooks = marks / "hooks"
    hooks.mkdir()
    hook = script("hook")
    for name in ("pre-commit", "post-commit", "reference-transaction", "post-checkout", "post-index-change",
                 "pre-auto-gc", "post-rewrite", "pre-push"):
        shutil.copyfile(hook, hooks / name)
        (hooks / name).chmod(0o755)
    included = marks / "included.cfg"
    included.write_text(f"[core]\n\thooksPath = {hooks.as_posix()}\n"
                        f"[alias]\n\trrinclude = !{script('include-alias')}\n", encoding="utf-8", newline="\n")
    alias = script("alias")
    builtins = ("rev-parse", "config", "worktree", "for-each-ref", "stash", "cat-file", "rev-list", "ls-files",
                "status", "rrprobe")
    text = (
        f"[core]\n\tfsmonitor = {script('fsmonitor')}\n\tpager = {script('pager')}\n"
        f"\tsshCommand = {script('ssh')}\n\taskPass = {script('askpass')}\n"
        "[alias]\n" + "".join(f"\t{name} = !{alias}\n" for name in builtins)
        + f"[credential]\n\thelper = !{script('credential')}\n"
        f"[diff]\n\texternal = {script('external-diff')}\n"
        f"[diff \"rr\"]\n\ttextconv = {script('textconv')}\n"
        f"[filter \"rr\"]\n\tclean = {script('clean')}\n\tsmudge = {script('smudge')}\n"
        f"[filter \"rp\"]\n\tprocess = {script('process')}\n"
        f"[includeIf \"gitdir/i:{repo.resolve().as_posix()}/\"]\n\tpath = {included.as_posix()}\n"
    )
    with open(repo / ".git" / "config", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    attributes = "*.txt filter=rr diff=rr\n*.md filter=rp diff=rr\n"
    (repo / ".gitattributes").write_text(attributes, encoding="utf-8", newline="\n")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text(attributes, encoding="utf-8", newline="\n")


def _ran(marks: Path) -> list[str]:
    return sorted(path.stem for path in marks.glob("*.ran"))


def test_planted_git_config_is_live_for_plain_git(tmp_path):
    """Control: each plant that can fire without a terminal or a remote really runs under plain git.

    The pager needs a terminal and ssh, askpass and the credential helper need a
    remote, so they have no control here; ``run_git`` switches them off anyway.
    An inherited ``core.fsmonitor=`` (the strict test profile) masks fsmonitor.
    """
    twin, _sha = make_repo({"a.txt": "a\n"})
    marks = tmp_path / "marks"
    try:
        _plant_git_config(twin, marks)
        masked = git(twin, "config", "--get", "core.fsmonitor", check=False).stdout.strip() == ""
        git(twin, "status", "--porcelain", check=False)
        git(twin, "rrprobe", check=False)
        git(twin, "rrinclude", check=False)
        (twin / "new.txt").write_text("n\n", encoding="utf-8")
        (twin / "new.md").write_text("n\n", encoding="utf-8")
        git(twin, "add", "new.txt", check=False)
        git(twin, "add", "new.md", check=False)
        (twin / "a.txt").write_text("changed\n", encoding="utf-8")
        git(twin, "diff", check=False)
        git(twin, "diff", "--no-ext-diff", "--textconv", check=False)
        git(twin, "commit", "--allow-empty", "-q", "-m", "x", check=False)
        want = {"alias", "include-alias", "clean", "process", "external-diff", "textconv", "hook"}
        if not masked:
            want.add("fsmonitor")
        assert want <= set(_ran(marks)), _ran(marks)
    finally:
        remove_tree(twin)


def test_planted_git_config_runs_nothing_during_install_register_or_a_hook_call(repo, tmp_path):
    marks = tmp_path / "marks"
    _plant_git_config(repo, marks)
    assert containment.main(["install", str(repo), "--portable-hook"]) == 0
    live.snapshot_baseline(repo)
    live.register(repo, "r1", repo)
    assert run_hook(repo, "read_file", path="README.md").returncode == 0
    assert run_hook(repo, "fs_write", path="notes.txt").returncode == 2
    assert run_hook(repo, "execute_pwsh", command="git status").returncode == 2
    assert live.unregister(repo, "r1") is True
    assert kirohook.verify_integrity(repo) == repo.resolve()
    assert _ran(marks) == []


def test_install_register_and_guard_git_calls_are_hardened(repo, monkeypatch):
    containment.install(repo)
    calls: list[tuple[list[str], dict]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            calls.append((list(argv), kwargs))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    kirohook.write_portable(repo)
    live.snapshot_baseline(repo)
    live.register(repo, "r1", repo)
    with monkeypatch.context() as inside:
        inside.chdir(repo)
        assert _guard._is_tree("HEAD^{tree}")
    prefix = 2 + 2 * (len(_guard.GIT_OVERRIDES) + 1)
    assert {argv[prefix] for argv, _ in calls} >= {
        "rev-parse", "config", "for-each-ref", "worktree", "stash", "cat-file"}
    for argv, kwargs in calls:
        assert argv[:2] == ["git", "--no-pager"], argv
        values = [argv[i + 1] for i, word in enumerate(argv[:prefix]) if word == "-c"]
        assert set(_guard.GIT_OVERRIDES) <= set(values), argv
        hooks = [value.split("=", 1)[1] for value in values if value.startswith("core.hooksPath=")]
        assert len(hooks) == 1 and not Path(hooks[0]).resolve().is_relative_to(repo.resolve())
        env = kwargs["env"]
        assert (env["GIT_CONFIG_NOSYSTEM"], env["GIT_CONFIG_GLOBAL"], env["GIT_ATTR_NOSYSTEM"]) == (
            "1", os.devnull, "1")
        assert env.get("GIT_CONFIG_PARAMETERS") == os.environ.get("GIT_CONFIG_PARAMETERS")
        assert (env["GIT_NO_LAZY_FETCH"], env["GIT_ALLOW_PROTOCOL"], env["GIT_NO_REPLACE_OBJECTS"],
                env["GIT_GRAFT_FILE"]) == ("1", "none", "1", os.path.join(hooks[0], "grafts"))
        assert (env["GIT_TRACE2"], env["GIT_TRACE2_PERF"], env["GIT_TRACE2_EVENT"]) == ("0", "0", "0")
        assert not [name for name in env if name.upper().startswith("GIT_TRACE") and not name.startswith("GIT_TRACE2")]


# ---------------------------------------------------------------- planted config that reaches a program through git itself

_ZERO = "0" * 40
GIT_VERSION = tuple(int(part) for part in re.findall(r"\d+", git(Path.cwd(), "--version").stdout)[:2])


def _script(marks: Path, name: str) -> str:
    path = marks / f"{name}.sh"
    path.write_text(f"#!/bin/sh\necho ran > '{(marks / name).as_posix()}.ran'\nexit 1\n", encoding="utf-8",
                    newline="\n")
    path.chmod(0o755)
    return path.as_posix()


def _git_bytes(repo: Path, *args: str, data: bytes) -> str:
    """Git with byte stdin: a text pipe would turn ``\\n`` into ``\\r\\n`` on Windows."""
    proc = subprocess.run(["git", *args], cwd=repo, input=data, capture_output=True, check=True)
    return proc.stdout.decode().strip()


def _append_config(repo: Path, text: str) -> None:
    with open(repo / ".git" / "config", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _missing_commit_ref(repo: Path) -> str:
    """Point ``refs/heads/zz`` at a commit whose object is gone, so a lookup asks for a lazy fetch."""
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    sha = git(repo, "commit-tree", "-m", "gone", tree).stdout.strip()
    obj = repo / ".git" / "objects" / sha[:2] / sha[2:]
    obj.chmod(0o644)
    obj.unlink()
    (repo / ".git" / "refs" / "heads" / "zz").write_text(sha + "\n", encoding="ascii", newline="\n")
    return sha


def _signed_stash(repo: Path, kind: str) -> None:
    """A ``refs/stash`` entry whose commit carries a ``gpgsig`` header of ``kind``."""
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    label = {"openpgp": "PGP SIGNATURE", "x509": "SIGNED MESSAGE", "ssh": "SSH SIGNATURE"}[kind]
    body = (f"tree {tree}\nparent {head}\nauthor a <a@b> 1 +0000\ncommitter a <a@b> 1 +0000\n"
            f"gpgsig -----BEGIN {label}-----\n \n xx\n -----END {label}-----\n\nWIP on main\n")
    sha = _git_bytes(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=body.encode())
    git(repo, "update-ref", "--create-reflog", "-m", "WIP", "refs/stash", sha)


class _FifoWatch:
    """Writes ``<name>.ran`` once anything opens the FIFO for reading; it never blocks the reader for long."""

    def __init__(self, fifo: Path, mark: Path):
        import threading

        self.fifo, self.mark, self.stop = fifo, mark, threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        import time

        while not self.stop.is_set():
            try:
                fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                time.sleep(0.01)
                continue
            self.mark.write_text("ran\n", encoding="utf-8")
            os.close(fd)

    def close(self) -> None:
        self.stop.set()
        self.thread.join()


B1_VECTORS = [
    "lazy-ext", "lazy-file-uploadpack", "lazy-git-proxy", "lazy-ssh", "lazy-remote-helper",
    "signature-openpgp", "signature-x509", "signature-ssh", "mailmap-fifo", "trace-targets", "config-hook",
]


def _plant_vector(repo: Path, marks: Path, tmp_path: Path, monkeypatch, vector: str) -> tuple[list[str], set[str]]:
    """Plant one vector; return the plain git command that runs its program and the marks it writes."""
    if vector.startswith("lazy-"):
        _missing_commit_ref(repo)
        program = _script(marks, vector)
        source = tmp_path / "source"
        git(tmp_path, "init", "-q", str(source))
        url, extra = {
            "lazy-ext": (f"ext::sh {program}", '[protocol "ext"]\n\tallow = always\n'),
            "lazy-file-uploadpack": (source.as_posix(),
                                     f'\tuploadpack = {program}\n[protocol "file"]\n\tallow = always\n'),
            "lazy-git-proxy": ("git://rr-probe.invalid/x",
                               f'[core]\n\tgitProxy = {program}\n[protocol "git"]\n\tallow = always\n'),
            "lazy-ssh": ("ssh://rr-probe.invalid/x", f"[core]\n\tsshCommand = {program}\n"),
            "lazy-remote-helper": ("rrx::x", '[protocol "rrx"]\n\tallow = always\n'),
        }[vector]
        if vector == "lazy-remote-helper":
            helpers = tmp_path / "helpers"
            helpers.mkdir()
            shutil.copyfile(program, helpers / "git-remote-rrx")
            (helpers / "git-remote-rrx").chmod(0o755)
            monkeypatch.setenv("PATH", str(helpers) + os.pathsep + os.environ["PATH"])
        _append_config(repo, "[core]\n\trepositoryformatversion = 1\n[extensions]\n\tpartialClone = origin\n"
                             f'[remote "origin"]\n\turl = {url}\n\tpromisor = true\n' + extra)
        return ["rev-parse", "--verify", "-q", "zz^{commit}"], {vector}
    if vector.startswith("signature-"):
        kind = vector.split("-", 1)[1]
        _signed_stash(repo, kind)
        program = _script(marks, vector)
        section = "[gpg]\n" if kind == "openpgp" else f'[gpg "{kind}"]\n'
        text = f"[log]\n\tshowSignature = true\n[gpg]\n\tformat = {kind}\n{section}\tprogram = {program}\n"
        if kind == "ssh":
            signers = marks / "allowed-signers"
            signers.write_text("a@b ssh-ed25519 AAAA\n", encoding="utf-8")
            text += f"\tallowedSignersFile = {signers.as_posix()}\n"
        _append_config(repo, text)
        return ["stash", "list", "--format=%H"], {vector}
    if vector == "mailmap-fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("FIFOs are POSIX only")
        head = git(repo, "rev-parse", "HEAD").stdout.strip()
        git(repo, "update-ref", "--create-reflog", "-m", "WIP", "refs/stash", head)
        fifo = marks / "mailmap.fifo"
        os.mkfifo(fifo)
        _append_config(repo, f"[mailmap]\n\tfile = {fifo.as_posix()}\n")
        return ["stash", "list", "--format=%H"], {vector}
    if vector == "trace-targets":
        config = marks / "global.cfg"
        config.write_text(f"[trace2]\n\tnormalTarget = {(marks / 'trace2-config.ran').as_posix()}\n",
                          encoding="utf-8")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
        monkeypatch.setenv("GIT_TRACE2_EVENT", str(marks / "trace2-event.ran"))
        monkeypatch.setenv("GIT_TRACE", str(marks / "trace.ran"))
        return ["rev-parse", "HEAD"], {"trace2-config", "trace2-event", "trace"}
    assert vector == "config-hook"
    program = _script(marks, vector)
    events = ("reference-transaction", "pre-commit", "post-checkout", "post-index-change", "pre-auto-gc",
              "post-rewrite", "pre-push", "post-merge")
    _append_config(repo, "[hook \"rr\"]\n" + "".join(f"\tevent = {name}\n" for name in events)
                   + f"\tcommand = {program}\n")
    return ["update-ref", "refs/heads/control", "HEAD"], {vector}


def _ran_now(marks: Path) -> set[str]:
    return {path.stem for path in marks.glob("*.ran")}


@pytest.mark.parametrize("vector", B1_VECTORS)
def test_planted_program_runs_for_plain_git_and_never_in_the_go_live_flow(repo, tmp_path, monkeypatch, vector):
    """Each plant runs its program under plain git, and never during install, going live or a guard call.

    Lazy fetches of a missing object reach ``ext::``, an ``uploadpack`` over ``file``
    with ``protocol.file.allow=always``, a ``git://`` proxy command, an ``ssh``
    command and a remote helper; per-protocol ``allow`` in repository config beats a
    general ``-c protocol.allow=never``, so only ``GIT_ALLOW_PROTOCOL`` and
    ``GIT_NO_LAZY_FETCH`` stop them. ``log.showSignature`` runs the program of each
    signature format during ``stash list``; ``log.mailmap`` opens ``mailmap.file``
    (a FIFO here); trace targets come from global config and the environment;
    config hooks (git 2.54) run on any write.
    """
    marks = tmp_path / "marks"
    marks.mkdir()
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    control, expected = _plant_vector(repo, marks, tmp_path, monkeypatch, vector)
    watch = _FifoWatch(marks / "mailmap.fifo", marks / "mailmap-fifo.ran") if vector == "mailmap-fifo" else None
    try:
        git(repo, *control, check=False)
        if vector == "config-hook" and GIT_VERSION < (2, 54):
            assert _ran_now(marks) == set()
            pytest.skip("config hooks need git 2.54")
        assert _ran_now(marks) == expected, _ran_now(marks)
        for mark in marks.glob("*.ran"):
            mark.unlink()
        assert containment.main(["install", str(repo), "--portable-hook"]) == 0
        live.snapshot_baseline(repo)
        live.register(repo, "r1", repo)
        assert run_hook(repo, "read_file", path="README.md").returncode == 0
        guard = ["reference-transaction", "--live-dir", str(live.live_dir(repo)),
                 "--baseline", str(live.baseline_path(repo)), "prepared"]
        with monkeypatch.context() as inside:
            inside.chdir(repo)
            assert _guard.git_main(guard, f"{_ZERO} {head} refs/heads/ok\n{_ZERO} {tree} AUTO_MERGE\n".encode()) == 0
            missing = repo / ".git" / "refs" / "heads" / "zz"
            if missing.exists():
                line = f"{_ZERO} {missing.read_text(encoding='ascii').strip()} refs/heads/new\n"
                assert _guard.git_main(guard, line.encode()) == 1
        assert containment.githooks.check(repo) == []
        assert live.unregister(repo, "r1") is True
        assert kirohook.verify_integrity(repo) == repo.resolve()
        assert _ran_now(marks) == set()
    finally:
        if watch is not None:
            watch.close()


def test_replace_refs_and_grafts_cannot_change_the_guard_answers(repo, tmp_path, monkeypatch):
    """Planted ``refs/replace`` and ``info/grafts`` run nothing but change answers; ``run_git`` ignores both."""
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    live.ensure_live_dir(repo)
    live.snapshot_baseline(repo)
    new = git(repo, "commit-tree", "-p", head, "-m", "new", tree).stdout.strip()
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{head} {new}\n", encoding="ascii", newline="\n")
    assert git(repo, "rev-list", "-n", "1", new, "--not", head).stdout.strip() == ""  # the graft hides it
    git(repo, "update-ref", f"refs/replace/{new}", tree)
    assert git(repo, "cat-file", "-t", new).stdout.strip() == "tree"
    (live.live_dir(repo) / "r1.live").write_text("{}", encoding="utf-8")
    guard = ["reference-transaction", "--live-dir", str(live.live_dir(repo)),
             "--baseline", str(live.baseline_path(repo)), "prepared"]
    with monkeypatch.context() as inside:
        inside.chdir(repo)
        assert not _guard._is_tree(new)
        assert _guard.git_main(guard, f"{_ZERO} {new} AUTO_MERGE\n".encode()) == 1
        assert _guard.git_main(guard, f"{_ZERO} {new} refs/heads/new\n".encode()) == 1


@pytest.mark.parametrize("args", [
    ["update-ref", "refs/heads/x", "HEAD"], ["worktree", "add", "x"], ["stash"], ["stash", "push"],
    ["config", "core.x", "y"], ["config", "--unset", "core.x"], ["remote", "add", "x", "y"], ["ls-remote", "x"],
    ["cat-file", "--textconv", "HEAD:x"], ["cat-file", "--batch"], ["ls-files", "--recurse-submodules"],
    ["commit", "-m", "x"], ["gc"], ["maintenance", "run"], ["fetch"], ["hook", "run", "pre-commit"], [],
])
def test_run_git_refuses_anything_but_its_read_only_commands(repo, args):
    with pytest.raises(ValueError, match="read-only"):
        _guard.run_git(args, str(repo))
    with pytest.raises(ValueError, match="read-only"):
        _guard.run_git(["ls-remote", "--get-url", "--", "origin"], transport=True)


# ---------------------------------------------------------------- repository files that name a network path

UNC_HOST = "rr-unc-host.invalid"


def _network_plants(repo: Path, tmp_path: Path, form: str) -> None:
    unc = {"unc": f"\\\\{UNC_HOST}\\share\\x", "slashes": f"//{UNC_HOST}/share/x",
           "long-unc": f"\\\\?\\UNC\\{UNC_HOST}\\share\\x", "device": f"\\\\.\\{UNC_HOST}\\x",
           "nt": f"\\??\\UNC\\{UNC_HOST}\\share\\x"}
    if form in unc:
        escaped = unc[form].replace("\\", "\\\\")
        _append_config(repo, f'[include]\n\tpath = "{escaped}"\n')
    elif form == "include-if":
        _append_config(repo, f'[includeIf "gitdir:{repo.as_posix()}/"]\n\tpath = //{UNC_HOST}/share/x\n')
    elif form == "nested-include":
        inner = tmp_path / "inner.cfg"
        inner.write_text(f"[include]\n\tpath = //{UNC_HOST}/share/x\n", encoding="utf-8")
        _append_config(repo, f"[include]\n\tpath = {inner.as_posix()}\n")
    elif form == "continuation":
        _append_config(repo, f"[include]\n\tpath = /\\\n/{UNC_HOST}/share/x\n")
    elif form == "split-quotes":
        _append_config(repo, f'[include]\n\tpath = /""/{UNC_HOST}/share/x\n')
    elif form == "same-line-section":
        _append_config(repo, f"[core] worktree = //{UNC_HOST}/share\n")
    elif form == "core-worktree":
        _append_config(repo, f"[core]\n\tworktree = //{UNC_HOST}/share\n")
    elif form == "commondir":
        (repo / ".git" / "commondir").write_text(f"//{UNC_HOST}/share\n", encoding="utf-8")
    elif form == "alternates":
        (repo / ".git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
        (repo / ".git" / "objects" / "info" / "alternates").write_text(f"//{UNC_HOST}/share/objects\n",
                                                                      encoding="utf-8")
    elif form == "worktree-gitdir":
        (repo / ".git" / "worktrees" / "w").mkdir(parents=True)
        (repo / ".git" / "worktrees" / "w" / "gitdir").write_text(f"//{UNC_HOST}/share/.git\n",
                                                                   encoding="utf-8")
    else:
        assert form == "gitfile"
        real = tmp_path / "real-git-dir"
        (repo / ".git").rename(real)
        (repo / ".git").write_text(f"gitdir: //{UNC_HOST}/share\n", encoding="utf-8")


NETWORK_FORMS = ["unc", "slashes", "long-unc", "device", "nt", "include-if", "nested-include", "continuation",
                 "split-quotes", "same-line-section", "core-worktree", "commondir", "alternates", "worktree-gitdir",
                 "gitfile"]


def _spy_filesystem(monkeypatch, needle: str) -> list[str]:
    """Record every filesystem call, and every process start, whose arguments mention ``needle``.

    ``os.path`` predicates are C functions on Windows that do not go through
    ``os.stat``, so they are patched by name too.
    """
    import builtins

    seen: list[str] = []

    def wrap(owner, name):
        real = getattr(owner, name)

        def spy(*args, **kwargs):
            if needle in repr(args) or needle in repr(kwargs):
                seen.append(f"{name}{args!r}")
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, spy)

    for name in ("stat", "lstat", "readlink", "scandir", "listdir", "open", "makedirs", "replace", "unlink"):
        wrap(os, name)
    for name in ("exists", "lexists", "isfile", "isdir", "islink", "isjunction", "samefile", "realpath",
                 "getsize"):
        if hasattr(os.path, name):
            wrap(os.path, name)
    wrap(builtins, "open")
    real_run = subprocess.run

    def run_spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            seen.append(f"git {argv!r}")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run_spy)
    return seen


@pytest.mark.parametrize("form", NETWORK_FORMS)
def test_repository_files_naming_a_network_path_stop_git_before_it_starts(repo, tmp_path, monkeypatch, form):
    """Git would open these paths while it reads the repository; no ``-c`` or variable stops it.

    ``run_git`` reads the files as text first and returns 128 without starting git,
    so snapshotting the baseline and going live are refused, and no filesystem call
    ever names the host.
    """
    _network_plants(repo, tmp_path, form)
    seen = _spy_filesystem(monkeypatch, UNC_HOST)
    proc = _guard.run_git(["rev-parse", "--git-common-dir"], str(repo))
    # Any alternates file is refused before its contents are read (round 6b).
    reason = "borrows objects" if form == "alternates" else "network or device path"
    assert proc.returncode == 128 and reason in proc.stderr, proc.stderr
    live.snapshot_baseline(repo)
    with pytest.raises(live.LiveListError):
        live.register(repo, "r1", repo)
    assert not [call for call in seen if call.startswith("git ")], seen
    assert [call for call in seen if not call.startswith("git ")] == []
    assert not os.path.lexists(repo / ".git" / "red-rabbit" / "baseline.json")


def test_local_includes_and_paths_still_work(repo, tmp_path):
    """An over-cautious scan must not refuse ordinary repositories: local includes, URLs and paths pass."""
    inner = tmp_path / "inner.cfg"
    inner.write_text("[alias]\n\trrx = status\n", encoding="utf-8")
    _append_config(repo, f"[include]\n\tpath = {inner.as_posix()}\n[include]\n\tpath = missing.cfg\n"
                         '[remote "origin"]\n\turl = //fileserver/share/repo.git\n'
                         "\tpushurl = https://example.invalid/r.git\n[core]\n\texcludesFile = ~/x\n")
    assert _guard.run_git(["config", "--get", "alias.rrx"], str(repo)).stdout.strip() == "status"
    live.ensure_live_dir(repo)
    live.snapshot_baseline(repo)
    assert os.path.exists(live.baseline_path(repo))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are POSIX only")
def test_an_included_fifo_is_refused_without_reading_it(repo, tmp_path):
    fifo = tmp_path / "include.fifo"
    os.mkfifo(fifo)
    _append_config(repo, f"[include]\n\tpath = {fifo.as_posix()}\n")
    proc = _guard.run_git(["rev-parse", "--git-common-dir"], str(repo))
    assert proc.returncode == 128 and "not a regular file" in proc.stderr


def test_a_link_to_a_network_path_is_refused_without_following_it(repo, tmp_path, monkeypatch):
    link = tmp_path / "share-link"
    target = f"\\\\{UNC_HOST}\\share" if IS_WIN else f"//{UNC_HOST}/share"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlinks are not available here: {exc}")
    _append_config(repo, f"[include]\n\tpath = {(link / 'x.cfg').as_posix()}\n")
    seen = _spy_filesystem(monkeypatch, UNC_HOST)
    proc = _guard.run_git(["rev-parse", "--git-common-dir"], str(repo))
    assert proc.returncode == 128 and "network or device path" in proc.stderr
    assert seen == []


# ---------------------------------------------------------------- portable reads and parallel calls


def test_portable_reads_stay_inside_the_workspace_while_live(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    kirohook.write_portable(repo)
    live.ensure_live_dir(repo)
    assert run_hook(repo, "read_file", path=str(outside)).returncode == 0  # no rabbit live
    live.register(repo, "r1", repo)
    assert run_hook(repo, "read_file", path="README.md").returncode == 0
    assert run_hook(repo, "read_file", path=str(repo / "README.md")).returncode == 0
    assert run_hook(repo, "read_file", path=str(outside)).returncode == 2
    assert run_hook(repo, "read_file", path="../" + outside.name).returncode == 2
    assert run_hook(repo, "read_file", path="missing.txt").returncode == 2


def test_the_portable_guard_refuses_without_a_read_root(repo):
    kirohook.write_portable(repo)
    live.ensure_live_dir(repo)
    payload = json.dumps({"tool_name": "execute_pwsh", "tool_input": {}}).encode()
    argv = [sys.executable, "-I", str(repo / GUARD_REL), "kiro", "--portable", "--live-dir", ".git/red-rabbit/live",
            "--heartbeat", ".git/red-rabbit/heartbeat", "--nonce", "1-2-3-4", "--proof", ".git/red-rabbit/p1"]
    assert subprocess.run(argv, cwd=repo, input=payload, capture_output=True, timeout=60).returncode == 2
    argv[-1:] = [".git/red-rabbit/p2", "--read-root", "."]
    assert subprocess.run(argv, cwd=repo, input=payload, capture_output=True, timeout=60).returncode == 17


def test_parallel_hook_calls_each_get_their_own_nonce(repo):
    """cmd draws the same ``!RANDOM!`` values in one second; every parallel call must still pass."""
    import threading

    kirohook.write_portable(repo)
    live.ensure_live_dir(repo)
    live.register(repo, "r1", repo)
    count = 12
    barrier = threading.Barrier(count)
    codes: list[int] = []

    def call() -> None:
        barrier.wait()
        codes.append(run_hook(repo, "read_file", path="README.md").returncode)

    threads = [threading.Thread(target=call) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert codes == [0] * count
    left = sorted(path.name for path in (repo / ".git" / "red-rabbit").iterdir())
    assert left == ["heartbeat", "live", "python.cmd" if IS_WIN else "python3"], left
