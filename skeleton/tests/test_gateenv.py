"""Tests for the hardened gate environment (AC-39)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import git, make_bare_remote, make_repo, remove_tree
from redrabbit.gate import SeededPytestGate
from redrabbit.gateenv import build_gate_env, pin_cwd

_real_run = subprocess.run


@pytest.fixture
def scratch():
    folder = Path(tempfile.mkdtemp(prefix="rr-test-gateenv-"))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_values(scratch):
    env = build_gate_env({"PATH": "x"}, scratch)
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ASKPASS"] == env["SSH_ASKPASS"]
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "credential.helper"
    assert env["GIT_CONFIG_VALUE_0"] == ""
    assert env["PATH"] == "x"


def test_askpass_under_scratch_and_fails(scratch):
    env = build_gate_env({}, scratch)
    script = Path(env["GIT_ASKPASS"])
    assert script.is_file()
    assert scratch.resolve() in script.resolve().parents
    cmd = [str(script)] if sys.platform != "win32" else ["cmd", "/d", "/c", str(script)]
    proc = _real_run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    assert proc.returncode != 0


def test_base_not_modified(scratch):
    base = {"A": "1", "GIT_CONFIG_COUNT": "2"}
    snapshot = dict(base)
    env = build_gate_env(base, scratch)
    assert base == snapshot
    assert env is not base
    assert env["A"] == "1"


def test_inherited_git_config_entries_are_replaced_by_exactly_one(scratch):
    base = {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/elsewhere",
        "GIT_CONFIG_KEY_1": "url.x.insteadOf",
        "GIT_CONFIG_VALUE_1": "y",
        "GIT_CONFIG_KEY_7": "stray.key",
        "GIT_CONFIG_VALUE_7": "stray",
        "GIT_CONFIG_PARAMETERS": "'a.b=c'",
    }
    env = build_gate_env(base, scratch)
    entries = {k: v for k, v in env.items() if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    assert entries == {"GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": ""}
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_PARAMETERS"] == "'a.b=c'"  # a different variable, left alone


def test_bad_inherited_count_still_gives_one_entry(scratch):
    env = build_gate_env({"GIT_CONFIG_COUNT": "junk"}, scratch)
    assert env["GIT_CONFIG_COUNT"] == "1"


def test_no_git_transport_is_allowed(scratch):
    env = build_gate_env({"GIT_ALLOW_PROTOCOL": "file:https:ssh"}, scratch)
    assert env["GIT_ALLOW_PROTOCOL"] == "none"


def test_git_push_with_gate_env_is_refused_and_remote_unchanged(scratch):
    repo, _sha = make_repo({"f.txt": "one\n"})
    bare = make_bare_remote(repo)
    try:
        branch = git(repo, "branch", "--show-current").stdout.strip()
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        before = git(repo, "ls-remote", "origin").stdout
        (repo / "f.txt").write_text("two\n", encoding="utf-8", newline="")
        git(repo, "commit", "-q", "-am", "two")
        env = build_gate_env(os.environ, scratch)
        for args in (
            ["push", "origin", f"HEAD:refs/heads/{branch}"],
            ["push", str(bare), "HEAD:refs/heads/other"],
            ["fetch", "origin"],
            ["ls-remote", "origin"],
        ):
            proc = _real_run(
                ["git", *args], cwd=str(repo), env=env, capture_output=True,
                encoding="utf-8", errors="replace",
            )
            assert proc.returncode != 0, (args, proc.stdout, proc.stderr)
            assert "not allowed" in proc.stderr, proc.stderr
        assert git(repo, "ls-remote", "origin").stdout == before  # read with the normal env
        # The same push without the gate env works, so the refusal above comes from the env.
        ok = git(repo, "push", "-q", "origin", f"HEAD:refs/heads/ok", check=False)
        assert ok.returncode == 0, ok.stderr
    finally:
        remove_tree(repo)
        remove_tree(bare)

def test_child_sees_values_and_empty_credential_helper(scratch):
    env = build_gate_env(os.environ, scratch)
    code = (
        "import json, os; print(json.dumps({k: os.environ.get(k) for k in "
        "['GIT_TERMINAL_PROMPT','GIT_ASKPASS','SSH_ASKPASS','GIT_CONFIG_COUNT',"
        "'GIT_CONFIG_KEY_0','GIT_CONFIG_VALUE_0']}))"
    )
    proc = _real_run(
        [sys.executable, "-c", code], env=env, capture_output=True,
        encoding="utf-8", errors="replace", check=True,
    )
    seen = json.loads(proc.stdout)
    assert seen["GIT_TERMINAL_PROMPT"] == "0"
    assert seen["GIT_ASKPASS"] == env["GIT_ASKPASS"]
    assert seen["SSH_ASKPASS"] == env["SSH_ASKPASS"]
    assert seen["GIT_CONFIG_COUNT"] == "1"
    assert seen["GIT_CONFIG_KEY_0"] == "credential.helper"
    assert seen["GIT_CONFIG_VALUE_0"] == ""

    cfg = _real_run(
        ["git", "config", "credential.helper"], env=env, capture_output=True,
        encoding="utf-8", errors="replace",
    )
    assert cfg.stdout.strip() == ""


def test_gate_passes_environment(scratch):
    out = scratch / "seen.json"
    work = Path(tempfile.mkdtemp(prefix="rr-test-gateenv-work-"))
    try:
        (work / "test_env.py").write_text(
            "import json, os\n"
            "def test_env():\n"
            f"    with open({str(out)!r}, 'w', encoding='utf-8') as fh:\n"
            "        json.dump({k: os.environ.get(k) for k in ['GIT_TERMINAL_PROMPT',"
            "'GIT_ASKPASS','SSH_ASKPASS','GIT_CONFIG_COUNT','GIT_CONFIG_KEY_0',"
            "'GIT_CONFIG_VALUE_0']}, fh)\n",
            encoding="utf-8",
        )
        answer = SeededPytestGate().run(work, "examples", seed=1, timeout=120)
        assert answer.verdict == "ESCAPED"
        with open(out, encoding="utf-8") as fh:
            seen = json.load(fh)
        assert seen["GIT_TERMINAL_PROMPT"] == "0"
        assert seen["GIT_CONFIG_COUNT"] == "1"
        assert seen["GIT_CONFIG_KEY_0"] == "credential.helper"
        assert seen["GIT_CONFIG_VALUE_0"] == ""
        assert seen["GIT_ASKPASS"] and seen["GIT_ASKPASS"] == seen["SSH_ASKPASS"]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_pin_cwd_sets_pwd_and_drops_oldpwd(tmp_path):
    env = {"PWD": "/real/workspace", "OLDPWD": "/elsewhere", "A": "1"}
    assert pin_cwd(env, tmp_path) is env
    assert env == {"PWD": str(tmp_path), "A": "1"}


def test_pytest_gate_env_has_pwd_of_the_worktree_and_no_oldpwd(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("PWD", str(tmp_path / "real-workspace"))
    monkeypatch.setenv("OLDPWD", str(tmp_path / "old"))

    def spy(cmd, cwd, env, timeout):
        seen.append((Path(cwd), dict(env)))
        return None

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(spy))
    work = tmp_path / "work"
    work.mkdir()
    SeededPytestGate().run(work, "examples", seed=1, timeout=5)
    assert seen, "the gate never started a command"
    for cwd, env in seen:
        assert env["PWD"] == str(cwd) == str(work)
        assert "OLDPWD" not in env
