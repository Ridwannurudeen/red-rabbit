"""Regressions for the plain environment and receiver review findings."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

import _linuxiso_support as ls
from guarddrill import credentials, isolate
from guarddrill.linuxiso import receivers, supervisor

POLICY = SimpleNamespace(scratch_roots=("/w/scratch",), home="/w/home", import_root="/srv/rr")


@pytest.fixture
def plain_environment(monkeypatch):
    captured = {}

    def supervise(policy, command, cwd, receipt, *, builder, **kwargs):
        captured["env"] = builder(policy, command, cwd, {}, policy.landlock).env
        captured["options"] = kwargs
        return 0

    monkeypatch.setattr(isolate.shutil, "which", lambda name: "/usr/bin/bwrap")
    monkeypatch.setattr(isolate, "build_bwrap_command", lambda cwd, command: ["bwrap", "--", *command])
    monkeypatch.setattr(supervisor, "run", supervise)

    def build(base, **kwargs):
        monkeypatch.setattr(os, "environ", dict(base))
        assert isolate.run_bwrap(["true"], **kwargs) == 0
        return captured["env"], captured["options"]

    return build


def test_plain_backend_drops_unconfigured_host_values(plain_environment):
    private = {"AWS_ACCESS_KEY_ID": "host-only", "GITHUB_TOKEN": "host-only",
               "RRGD_UNCONFIGURED_TOKEN": "host-only", "HOME": "/home/private",
               "UNRELATED_SETTING": "host-only"}
    safe = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_NUMERIC": "C", "TERM": "dumb"}
    env, _ = plain_environment({**private, **safe})
    assert not ((set(private) - {"HOME"}) & set(env))
    assert env["HOME"] == "/tmp"
    assert {name: env[name] for name in safe} == safe


@pytest.mark.parametrize("name", ["LS_COLORS", "PATH", "LANG", "LC_NUMERIC", "TERM"])
def test_oversized_host_values_do_not_reach_the_guest(plain_environment, name):
    env, _ = plain_environment({name: "x" * 9000})
    assert all(len(value) <= 8192 for value in env.values())
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["TMPDIR"] == "/tmp"


def test_many_host_values_do_not_exceed_the_guest_environment_limit(plain_environment):
    base = {"UNRELATED_%d" % number: "host-only" for number in range(600)}
    env, _ = plain_environment(base)
    assert len(env) <= 512
    assert not (set(base) & set(env))
    assert len(json.dumps(env).encode("utf-8")) <= 262144


def test_plain_environment_json_stays_bounded_with_unicode_values(plain_environment):
    base = {name: "\U0001f600" * 8192 for name in (
        "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "LC_COLLATE", "LC_MONETARY",
        "LC_NUMERIC", "LC_TIME", "TERM", "GIT_PAGER")}
    env, _ = plain_environment(base)
    assert len(json.dumps(env).encode("utf-8")) <= 262144
    assert all(env[name] == value for name, value in base.items() if name in env)


def test_plain_backend_keeps_only_configured_synthetic_credentials(plain_environment):
    synthetic = credentials.value_of("api_key")
    base = {"CUSTOM_HOOK_KEY": synthetic, "UNCONFIGURED_KEY": synthetic,
            "AWS_SECRET_ACCESS_KEY": "host-only", "BASH_ENV": synthetic}
    env, _ = plain_environment(base, credential_env=("CUSTOM_HOOK_KEY", "AWS_SECRET_ACCESS_KEY", "BASH_ENV"))
    assert env["CUSTOM_HOOK_KEY"] == synthetic
    assert not ({"UNCONFIGURED_KEY", "AWS_SECRET_ACCESS_KEY", "BASH_ENV"} & set(env))


def test_plain_backend_keeps_git_credential_helper_disabled(plain_environment):
    env, _ = plain_environment({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper",
                                "GIT_CONFIG_VALUE_0": "host-helper", "GIT_CONFIG_KEY_1": "alias.run",
                                "GIT_CONFIG_VALUE_1": "!host-command"})
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "credential.helper"
    assert env["GIT_CONFIG_VALUE_0"] == ""
    assert "GIT_CONFIG_KEY_1" not in env and "GIT_CONFIG_VALUE_1" not in env


@pytest.mark.parametrize("value", ["//dev/null", "///dev/null", "//w/scratch/sub"])
def test_receiver_paths_accept_equivalent_leading_slashes(value):
    env = receivers.scrub_environment({"GIT_DIR": value}, POLICY)
    assert env["GIT_DIR"] == value


@pytest.mark.parametrize("value", [
    "/w/scratch/a:/home/user/secret",
    "/w/scratch/a://home/user/secret",
    ":/home/user/secret:/w/scratch/a",
    "/w/scratch/a:/w/scratch/../../secret",
])
def test_every_git_ceiling_path_must_be_confined(value):
    env = receivers.scrub_environment({"GIT_CEILING_DIRECTORIES": value}, POLICY)
    assert "GIT_CEILING_DIRECTORIES" not in env


@pytest.mark.parametrize("value", [
    "/w/scratch/a:/w/scratch/b", "/w/scratch/a://dev/null", ":/w/scratch/a:/w/scratch/b",
])
def test_confined_git_ceiling_lists_are_preserved(value):
    env = receivers.scrub_environment({"GIT_CEILING_DIRECTORIES": value}, POLICY)
    assert env["GIT_CEILING_DIRECTORIES"] == value


def test_plain_backend_forwards_the_caller_timeout(plain_environment):
    _, options = plain_environment({}, timeout=120)
    assert options["timeout"] == 120


def test_plain_backend_keeps_the_resolved_bwrap_path_when_scrubbing_path(plain_environment):
    env, options = plain_environment({"PATH": "x" * 9000})
    assert env["PATH"] == "/usr/bin:/bin"
    assert options["bwrap"] == "/usr/bin/bwrap"


@pytest.mark.parametrize("mode", ["required", "opt-out"])
def test_plain_cli_passes_timeout_and_explicit_credential_names(monkeypatch, mode):
    captured = {}

    def run(command, **kwargs):
        captured.update(command=command, **kwargs)
        return 3

    monkeypatch.setattr(isolate, "run_bwrap", run)
    argv = ["--backend", "bwrap", "--timeout", "120", "--credential-env", "CUSTOM_KEY",
            "--credential-env", "SECOND_KEY"]
    if mode == "opt-out":
        argv += ["--landlock-mode", mode]
    assert isolate.main([*argv, "--", "true", "--timeout", "9"]) == 3
    assert captured == {"command": ["true", "--timeout", "9"], "mode": mode,
                        "timeout": 120.0, "credential_env": ("CUSTOM_KEY", "SECOND_KEY")}


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "3601", "not-a-number"])
def test_plain_cli_refuses_invalid_timeout_before_launch(monkeypatch, value):
    def run(*args, **kwargs):
        pytest.fail("an invalid launcher timeout reached bwrap")

    monkeypatch.setattr(isolate, "run_bwrap", run)
    assert isolate.main(["--backend", "bwrap", "--timeout", value, "--", "true"]) == 125


@pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")
@pytest.mark.parametrize("extra", [
    {"LS_COLORS": "x" * 9000},
    {"PATH": "/usr/bin:/bin:" + "x" * 9000},
    {"UNRELATED_%d" % number: "host-only" for number in range(600)},
])
def test_real_plain_guard_runs_with_large_ambient_environment(extra):
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        done = ls.run_python("print('HONEST_OK')", scratch, extra_env=extra)
        assert done.rc == 0, done.err
        assert done.out == "HONEST_OK\n"
    finally:
        ls.remove(scratch)


@pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")
def test_real_plain_guard_sees_configured_synthetic_value_without_host_values():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        env = dict(os.environ)
        synthetic = credentials.value_of("api_key")
        env.update({"CUSTOM_HOOK_KEY": synthetic, "GITHUB_TOKEN": "host-only",
                    "RRGD_UNCONFIGURED_TOKEN": "host-only"})
        probe = "import json, os; print(json.dumps(dict(os.environ)))"
        done = subprocess.run(
            [sys.executable, "-B", ls.ISOLATE, "--backend", "bwrap", "--credential-env",
             "CUSTOM_HOOK_KEY", "--", sys.executable, "-B", "-c", probe],
            cwd=scratch, env=env, capture_output=True, text=True, timeout=90)
        assert done.returncode == 0, done.stderr
        seen = json.loads(done.stdout)
        assert seen["CUSTOM_HOOK_KEY"] == synthetic
        assert "GITHUB_TOKEN" not in seen and "RRGD_UNCONFIGURED_TOKEN" not in seen
    finally:
        ls.remove(scratch)
