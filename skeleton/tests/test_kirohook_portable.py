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
from redrabbit import _guard, containment, kirohook

GUARD = Path(_guard.__file__).resolve()
IS_WIN = sys.platform == "win32"
HOOK = ".kiro/hooks/red-rabbit-guard.json"
GUARD_REL = "skeleton/redrabbit/_guard.py"


@pytest.fixture
def repo():
    folder, _sha = make_repo({"README.md": "x\n"})
    target = folder / GUARD_REL
    target.parent.mkdir(parents=True)
    shutil.copyfile(GUARD, target)
    yield folder
    remove_tree(folder)


def command_of(repo: Path) -> str:
    with open(repo / HOOK, encoding="utf-8") as fh:
        return json.load(fh)["hooks"][0]["action"]["command"]


def run_hook(repo: Path, tool: str, cwd: Path | None = None, **tool_input) -> subprocess.CompletedProcess:
    """Run the written command with the workspace root as working directory, as Kiro does."""
    command = command_of(repo)
    payload = json.dumps({"hook_event_name": "PreToolUse", "cwd": str(repo),
                          "tool_name": tool, "tool_input": tool_input})
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    argv = command if IS_WIN else shlex.split(command)
    return subprocess.run(argv, cwd=str(cwd or repo), input=payload, capture_output=True,
                          encoding="utf-8", errors="replace", shell=False, env=env, timeout=120)


# ---------------------------------------------------------------- the command text


def test_windows_form_is_relative_and_fails_closed():
    command = kirohook.build_portable_command(
        "python", "skeleton/redrabbit/_guard.py", ".git/red-rabbit/live",
        ".git/red-rabbit/heartbeat", windows=True)
    assert command == (
        'cmd /d /c "python -I skeleton/redrabbit/_guard.py kiro --live-dir .git/red-rabbit/live '
        '--heartbeat .git/red-rabbit/heartbeat && exit /b 0 || exit /b 2"')


def test_posix_form_is_relative_and_fails_closed():
    command = kirohook.build_portable_command(
        "python3", "skeleton/redrabbit/_guard.py", ".git/red-rabbit/live",
        ".git/red-rabbit/heartbeat", windows=False)
    assert shlex.split(command) == [
        "sh", "-c",
        "python3 -I skeleton/redrabbit/_guard.py kiro --live-dir .git/red-rabbit/live "
        "--heartbeat .git/red-rabbit/heartbeat && exit 0; exit 2"]


def test_a_relative_interpreter_path_gets_backslashes_on_windows():
    command = kirohook.build_portable_command(
        ".venv/Scripts/python.exe", "g.py", "l", "h", windows=True)
    assert command.startswith('cmd /d /c ".venv\\Scripts\\python.exe -I g.py')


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
    assert not re.search(r"[A-Za-z]:[\\/]", command)
    switches = {"/d", "/c", "/b"}
    for word in re.split(r"[\s\x27\"]+", command.replace("\\", "/")):
        assert not word.startswith("/") or word in switches


def test_live_dir_and_heartbeat_sit_inside_the_git_dir(repo):
    kirohook.write_portable(repo)
    command = command_of(repo)
    assert "--live-dir .git/red-rabbit/live " in command
    assert "--heartbeat .git/red-rabbit/heartbeat" in command
    assert "--write-root" not in command


def test_default_interpreter_is_a_bare_name(repo):
    kirohook.write_portable(repo, windows=True)
    assert command_of(repo).startswith('cmd /d /c "python -I ')
    kirohook.write_portable(repo, windows=False)
    assert shlex.split(command_of(repo))[2].startswith("python3 -I ")


def test_interpreter_inside_the_repo_is_written_relative(repo):
    inside = repo / ".venv" / "bin" / "python"
    kirohook.write_portable(repo, python=inside, windows=False)
    assert shlex.split(command_of(repo))[2].startswith(".venv/bin/python -I ")


def test_interpreter_outside_the_repo_is_refused(repo):
    with pytest.raises(ValueError, match="interpreter"):
        kirohook.write_portable(repo, python=sys.executable)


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
        with pytest.raises(ValueError, match="live folder"):
            kirohook.write_portable(wt)
    finally:
        git(repo, "worktree", "remove", "--force", str(wt), check=False)
        remove_tree(wt)


def test_cli_flag_writes_the_portable_hook(repo, capsys):
    assert containment.main(["install", str(repo), "--portable-hook"]) == 0
    assert (repo / HOOK).is_file()
    assert (repo / ".git" / "red-rabbit" / "live").is_dir()
    assert not re.search(r"[A-Za-z]:[\\/]", command_of(repo))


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
