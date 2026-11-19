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

from redrabbit.gate import SeededPytestGate
from redrabbit.gateenv import build_gate_env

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
    # An existing count is kept and the helper is appended after it.
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_2"] == "credential.helper"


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
