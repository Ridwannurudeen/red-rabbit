"""The Windows hook shell lookup uses the hardened, repository-optional Git runner."""

from __future__ import annotations

import subprocess

import pytest

from redrabbit import _guard, githooks


def test_exec_path_uses_hardened_git_without_a_repository(tmp_path, monkeypatch):
    root = tmp_path / "git"
    exec_path = root / "mingw64" / "libexec" / "git-core"
    shell = root / "usr" / "bin" / "sh.exe"
    shell.parent.mkdir(parents=True)
    shell.write_bytes(b"shell")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_TRACE", str(tmp_path / "trace"))
    inherited_profile = "'safe.bareRepository=explicit' 'core.fsmonitor='"
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", inherited_profile)
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, str(exec_path) + "\n", "")

    monkeypatch.setattr(subprocess, "run", run)
    assert githooks._hook_shell() == str(shell)
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv[-1] == "--exec-path"
    assert argv[:2] == ["git", "--no-pager"]
    assert "safe.bareRepository=explicit" in argv
    assert "core.fsmonitor=" in argv
    assert kwargs.get("cwd") is None
    assert kwargs["shell"] is False
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert 0 < kwargs["timeout"] <= _guard.GIT_TIMEOUT_SECONDS
    env = kwargs["env"]
    assert "GIT_TRACE" not in env
    assert env["GIT_CONFIG_PARAMETERS"] == inherited_profile
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_ALLOW_PROTOCOL"] == "none"


def test_exec_path_preserves_the_hardened_refusal_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", "unused")

    def forbidden(*args, **kwargs):
        pytest.fail("a hardened Git refusal started a process")

    monkeypatch.setattr(subprocess, "run", forbidden)
    with pytest.raises(ValueError, match="GIT_ALTERNATE_OBJECT_DIRECTORIES is set"):
        githooks._hook_shell()
