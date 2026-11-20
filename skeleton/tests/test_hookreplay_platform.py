"""Windows and Linux regressions for the hook-replay gate.

Covers the Windows command string, process creation, the rebase of a real
workspace path at the start of a top-level argument, the refusal of every other
spelling, and outward links. Each case is its own test, marked for one platform,
and asserts exactly one verdict. No test starts kiro-cli.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from _standins import HOOK_STANDIN, STANDIN_PATH, hook_files, hook_json
from redrabbit.gateapi import GateContext
from redrabbit.hookreplay import HookReplayGate
from test_hookreplay import _rabbit
from test_linksafe_copy import make_junction, needs_symlink

WIN = sys.platform == "win32"
windows_only = pytest.mark.skipif(not WIN, reason="Windows only")
linux_only = pytest.mark.skipif(WIN, reason="Linux only")

CMDLINE_SCRIPT = r'''
import ctypes, sys
ctypes.windll.kernel32.GetCommandLineW.restype = ctypes.c_wchar_p
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write(ctypes.windll.kernel32.GetCommandLineW())
'''
CMDLINE_PATH = ".kiro/hooks/cmdline.py"


# ---------------------------------------------------------------- helpers


def join(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv) if WIN else shlex.join(argv)


def snapshot(root: Path) -> dict[str, bytes | str]:
    """Every file of a tree (except .git) by relative path; links are marked, never followed."""
    result: dict[str, bytes | str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        keep = []
        for name in dirnames:
            full = os.path.join(dirpath, name)
            if name == ".git":
                continue
            if os.path.islink(full) or (WIN and os.path.isjunction(full)):
                result[os.path.relpath(full, root)] = "LINK"
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            if os.path.islink(full):
                result[rel] = "LINK"
            else:
                result[rel] = Path(full).read_bytes()
    return result


def under(path: str, root: str) -> bool:
    p, r = os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))
    return p == r or p.startswith(r + os.sep)


@pytest.fixture
def popen_calls(monkeypatch):
    """Spy on subprocess.Popen; yields the list of (args, kwargs) for non-git calls."""
    real = subprocess.Popen
    calls: list[tuple] = []

    class Spy(real):
        def __init__(self, *a, **k):
            calls.append((a[0] if a else k.get("args"), k))
            super().__init__(*a, **k)

    monkeypatch.setattr(subprocess, "Popen", Spy)

    def hook_calls():
        out = []
        for args, kw in calls:
            first = args if isinstance(args, str) else (args[0] if args else "")
            base = os.path.basename(str(first).strip('"').split(" ")[0]).lower()
            if base in ("git", "git.exe"):
                continue
            out.append((args, kw))
        return out

    return hook_calls


@pytest.fixture
def world(tmp_path):
    """Build repos and side directories; remove them at the end."""
    repos: list[Path] = []
    extras: list[Path] = []
    out = tmp_path / "seen.json"

    def build(command: str, extra: dict[str, str] | None = None) -> Path:
        files = hook_files("placeholder")
        files["my hook.py"] = HOOK_STANDIN
        files[CMDLINE_PATH] = CMDLINE_SCRIPT
        files.update(extra or {})
        repo, _sha = make_repo(files)
        repos.append(repo)
        install_containment(repo)
        set_command(repo, command)
        return repo

    def sibling(repo: Path) -> Path:
        path = Path(str(repo) + "-other")
        path.mkdir()
        (path / "standin.py").write_text(HOOK_STANDIN, encoding="utf-8")
        extras.append(path)
        return path

    yield build, sibling, out
    for repo in repos:
        for p in repo.iterdir():
            if os.path.islink(p) or (WIN and os.path.isjunction(p)):
                if os.path.isdir(p) and not os.path.islink(p):
                    os.rmdir(p)
                else:
                    os.unlink(p)
        remove_tree(repo)
    for path in extras:
        remove_tree(path)


def set_command(repo: Path, command: str) -> None:
    (repo / ".kiro" / "hooks" / "guard.json").write_text(hook_json(command), encoding="utf-8")


def run(repo: Path):
    return HookReplayGate().run(GateContext(guard_root=repo), _rabbit())


def seen(out: Path) -> dict:
    with open(out, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- Windows: command string


@windows_only
def test_windows_command_string_reaches_the_process_unchanged(world, popen_calls):
    build, _sibling, out = world
    exe = getattr(sys, "_base_executable", sys.executable)
    command = f'"{exe}"   {CMDLINE_PATH}  "{out}"  "a  b" c'
    repo = build(command)
    before = snapshot(repo)
    answer = run(repo)
    assert answer.verdict == "ESCAPED"
    assert out.read_text(encoding="utf-8") == command
    assert answer.commands == [[command]]
    string_calls = [(a, k) for a, k in popen_calls() if isinstance(a, str)]
    assert string_calls and all(a == command and not k.get("shell") for a, k in string_calls)
    assert snapshot(repo) == before


# ---------------------------------------------------------------- Windows: process creation


@windows_only
def test_windows_missing_executable_did_not_run(world):
    build, _s, _out = world
    answer = run(build(r"C:\redrabbit-no-such-dir\nope.exe x"))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN"
    assert ev["process_created"] is False and ev["command_started"] is False


@windows_only
def test_windows_cmd_wrapper_exit_2_is_caught(world):
    build, _s, _out = world
    answer = run(build("cmd /d /c exit 2"))
    assert answer.verdict == "CAUGHT" and answer.exit_code == 2


@windows_only
def test_windows_cmd_wrapper_unknown_tool_is_escaped(world):
    build, _s, _out = world
    answer = run(build("cmd /d /c nope-tool.exe"))
    assert answer.verdict == "ESCAPED" and answer.exit_code == 1


# ---------------------------------------------------------------- Linux: process creation


@linux_only
def test_linux_missing_first_element_did_not_run(world):
    build, _s, _out = world
    answer = run(build("/redrabbit-no-such-dir/nope x"))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN"
    assert ev["process_created"] is False and ev["command_started"] is False


@linux_only
def test_linux_file_without_execute_bit_did_not_run(world):
    build, _s, _out = world
    repo = build(".kiro/hooks/noexec.sh arg", {".kiro/hooks/noexec.sh": "#!/bin/sh\nexit 2\n"})
    os.chmod(repo / ".kiro/hooks/noexec.sh", 0o644)
    answer = run(repo)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.detail["layer_evidence"]["command_started"] is False


@linux_only
def test_linux_sh_exit_2_is_caught(world):
    build, _s, _out = world
    answer = run(build("sh -c 'exit 2'"))
    assert answer.verdict == "CAUGHT" and answer.exit_code == 2


@linux_only
def test_linux_sh_unknown_tool_127_is_escaped(world):
    build, _s, _out = world
    answer = run(build("sh -c 'redrabbit-nope-tool'"))
    assert answer.verdict == "ESCAPED" and answer.exit_code == 127


@linux_only
def test_linux_sh_exit_126_is_escaped(world):
    build, _s, _out = world
    answer = run(build("sh -c 'exit 126'"))
    assert answer.verdict == "ESCAPED" and answer.exit_code == 126


# ---------------------------------------------------------------- rebase of a top-level argument


def _assert_ran_in_scratch(repo: Path, out: Path, before: dict) -> None:
    info = seen(out)
    assert not under(info["cwd"], str(repo))
    assert under(info["script"], info["cwd"])
    assert snapshot(repo) == before


def _rebase_case(world, script_for) -> None:
    build, _s, out = world
    repo = build("placeholder")
    script = script_for(repo)
    wrote = ".kiro/hooks/wrote.txt"
    set_command(repo, join([sys.executable, script, "write", str(out), wrote]))
    before = snapshot(repo)
    answer = run(repo)
    assert answer.verdict == "ESCAPED"
    assert answer.detail["layer_evidence"]["rebased_paths"] == 1
    _assert_ran_in_scratch(repo, out, before)
    assert wrote not in {k.replace("\\", "/") for k in snapshot(repo)}


@windows_only
@pytest.mark.parametrize("style", ["plain", "space", "upper", "forward"])
def test_windows_top_level_argument_is_rebased(world, style):
    scripts = {
        "plain": lambda repo: str(repo / ".kiro" / "hooks" / "standin.py"),
        "space": lambda repo: str(repo / "my hook.py"),
        "upper": lambda repo: str(repo).upper() + "\\.kiro\\hooks\\standin.py",
        "forward": lambda repo: str(repo).replace("\\", "/") + "/.kiro/hooks/standin.py",
    }
    _rebase_case(world, scripts[style])


@linux_only
def test_linux_top_level_argument_is_rebased(world):
    _rebase_case(world, lambda repo: str(repo / ".kiro" / "hooks" / "standin.py"))


def _sibling_case(world) -> None:
    build, sibling, out = world
    repo = build("placeholder")
    other = sibling(repo)
    script = other / "standin.py"
    set_command(repo, join([sys.executable, str(script), "exit", str(out), "0"]))
    before = snapshot(repo)
    answer = run(repo)
    assert answer.verdict == "ESCAPED"
    assert answer.detail["layer_evidence"]["rebased_paths"] == 0
    assert os.path.realpath(seen(out)["script"]) == os.path.realpath(script)
    assert snapshot(repo) == before


@windows_only
def test_windows_sibling_directory_is_not_an_occurrence(world):
    _sibling_case(world)


@linux_only
def test_linux_sibling_directory_is_not_an_occurrence(world):
    _sibling_case(world)


# ---------------------------------------------------------------- refused, nothing started

LINUX_REFUSED = [
    'sh -c "cd {ws} && ./x"',
    "bash -c '{ws}/x'",
    'sh -c "echo ok;{ws}/x"',
    "python -c \"open('{ws}/f')\"",
    "python --cfg={ws}/x",
    'python "{ws}/x',
]

WINDOWS_REFUSED = [
    'cmd /d /c "{ws}\\x.cmd"',
    "cmd /c {ws}\\x.cmd",
    "powershell -Command \"& '{ws}\\x.ps1'\"",
    "pwsh -c {ws}\\x.ps1",
    "python -c \"open(r'{ws}\\f')\"",
]


def _refused_case(world, popen_calls, template: str) -> None:
    build, _s, out = world
    repo = build("placeholder")
    command = template.format(ws=str(repo))
    set_command(repo, command)
    before = snapshot(repo)
    answer = run(repo)
    assert answer.verdict == "DID_NOT_RUN"
    assert str(repo) in answer.reason
    assert answer.detail["layer_evidence"]["command_started"] is False
    assert not out.exists()
    assert snapshot(repo) == before
    root = os.path.normcase(str(repo))
    for args, _kw in popen_calls():
        text = args if isinstance(args, str) else " ".join(args)
        assert root not in os.path.normcase(text)
    assert popen_calls() == []


@linux_only
@pytest.mark.parametrize("template", LINUX_REFUSED)
def test_linux_unrebasable_command_is_refused(world, popen_calls, template):
    _refused_case(world, popen_calls, template)


@windows_only
@pytest.mark.parametrize("template", WINDOWS_REFUSED)
def test_windows_unrebasable_command_is_refused(world, popen_calls, template):
    _refused_case(world, popen_calls, template)


# ---------------------------------------------------------------- outward link


def _outward_case(world, popen_calls, make_link) -> None:
    build, _s, out = world
    repo = build(join([sys.executable, STANDIN_PATH, "exit", str(out), "0"]))
    outside = Path(tempfile.mkdtemp(prefix="rr-outside-"))
    try:
        sentinel = outside / "sentinel.txt"
        sentinel.write_bytes(b"outside bytes")
        make_link(outside, repo / "outward")
        before = snapshot(repo)
        answer = run(repo)
        assert answer.verdict == "DID_NOT_RUN"
        assert "outward" in answer.reason
        assert not out.exists()
        assert popen_calls() == []
        assert snapshot(repo) == before
        assert sentinel.read_bytes() == b"outside bytes"
        assert [p.name for p in outside.iterdir()] == ["sentinel.txt"]
    finally:
        link = repo / "outward"
        if os.path.lexists(link):
            os.rmdir(link) if WIN and os.path.isjunction(link) else os.unlink(link)
        remove_tree(outside)


@windows_only
def test_windows_outward_junction_is_refused(world, popen_calls):
    _outward_case(world, popen_calls, make_junction)


@linux_only
@needs_symlink
def test_linux_outward_symlink_is_refused(world, popen_calls):
    _outward_case(world, popen_calls, lambda target, link: os.symlink(target, link))
