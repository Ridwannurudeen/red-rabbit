"""Tests for guarddrill.census.gitenv."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from guarddrill.census import CENSUS_TRUSTED_PATH
from guarddrill.census import gitenv

FORBIDDEN = (
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_ASKPASS",
    "SSH_ASKPASS",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_EXEC_PATH",
    "GIT_TEMPLATE_DIR",
    "EDITOR",
    "VISUAL",
    "PAGER",
    "HTTPS_PROXY",
    "PYTHONHOME",
    "LD_PRELOAD",
)


def test_git_env_is_exact_allowlist_and_ignores_os_environ(monkeypatch, tmp_path):
    for name in FORBIDDEN:
        monkeypatch.setenv(name, "leak")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "leak")
    monkeypatch.setenv("PATH", "/evil")
    home, tmp = tmp_path / "h", tmp_path / "t"
    env = gitenv.git_env(home, tmp)
    assert set(env) == gitenv.GIT_ENV_KEYS
    assert env["PATH"] == CENSUS_TRUSTED_PATH
    assert env["HOME"] == str(home) and env["TMPDIR"] == str(tmp)
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_CONFIG_SYSTEM"] == os.devnull
    assert env["LANG"] == env["LC_ALL"] == "C.UTF-8"
    assert not any(v == "leak" for v in env.values())


def test_child_env_adds_only_python_vars(tmp_path):
    root = gitenv.trusted_import_root()
    env = gitenv.child_env(tmp_path / "h", tmp_path / "t", root)
    assert set(env) == gitenv.CHILD_ENV_KEYS
    assert env["PYTHONPATH"] == str(root)
    assert env["PYTHONNOUSERSITE"] == "1"
    assert (root / "guarddrill" / "census" / "gitenv.py").is_file()


def test_deadline():
    gitenv.Deadline(60).check()
    d = gitenv.Deadline(0)
    with pytest.raises(gitenv.ScanTimeout):
        d.check()


def _env() -> dict[str, str]:
    env = {"PATH": CENSUS_TRUSTED_PATH}
    if sys.platform == "win32":
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return env


def test_run_bounded_captures_output(tmp_path):
    r = gitenv.run_bounded(
        [sys.executable, "-c", "print('hi')"], tmp_path, _env(), 30
    )
    assert r.returncode == 0 and r.stdout.strip() == "hi"
    assert not r.timed_out and not r.truncated


def test_run_bounded_truncates(tmp_path):
    r = gitenv.run_bounded(
        [sys.executable, "-c", "print('x' * 500)"], tmp_path, _env(), 30,
        max_output=100,
    )
    assert r.truncated and len(r.stdout) == 100


def test_run_bounded_timeout_kills_tree(tmp_path):
    marker = tmp_path / "grandchild.txt"
    grandchild = (
        "import time; time.sleep(3); "
        f"open({str(marker)!r}, 'w', encoding='utf-8').write('x')"
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        "time.sleep(60)\n"
    )
    start = time.monotonic()
    r = gitenv.run_bounded([sys.executable, "-c", code], tmp_path, _env(), 1.5)
    assert r.timed_out and r.returncode is None
    assert time.monotonic() - start < 20
    time.sleep(4)
    assert not marker.exists()
