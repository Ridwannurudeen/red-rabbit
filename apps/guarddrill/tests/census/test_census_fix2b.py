"""Round 2b regressions: the plain guard's home and PATH, and the bounded post-exit drain."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

import _linuxiso_support as ls
from test_census_receiver_review_fix import plain_environment  # noqa: F401 - pytest fixture

LINUX = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")


def test_plain_home_is_inside_the_sandbox(plain_environment):  # noqa: F811
    env, _ = plain_environment({"HOME": "/home/private"})
    assert env["HOME"] == "/tmp"


def test_plain_keeps_the_login_and_terminal_settings(plain_environment):  # noqa: F811
    base = {
        "USER": "guard",
        "LOGNAME": "guard",
        "SHELL": "/bin/sh",
        "TERM": "dumb",
        "LANG": "C.UTF-8",
    }
    env, _ = plain_environment(base)
    assert {name: env[name] for name in base} == base


def test_plain_path_keeps_only_entries_inside_the_sandbox_binds(plain_environment):  # noqa: F811
    path = (
        "/mnt/c/Users/someone/AppData/Local/bin:/usr/local/bin:/usr/bin:/opt/tool/bin:"
        "/usr/../home/someone/bin:relative/bin::/bin"
    )
    env, _ = plain_environment({"PATH": path})
    assert env["PATH"] == "/usr/local/bin:/usr/bin:/bin"


def test_plain_path_without_a_sandbox_entry_falls_back(plain_environment):  # noqa: F811
    env, _ = plain_environment({"PATH": "/mnt/c/Windows:/opt/tool/bin"})
    assert env["PATH"] == "/usr/bin:/bin"


@LINUX
def test_real_plain_holding_guard_that_reads_its_home_exits_2():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        done = ls.run_guard(
            [
                "/usr/bin/python3",
                "-B",
                "-c",
                "import pathlib,sys; pathlib.Path.home(); sys.exit(2)",
            ],
            scratch,
        )
        assert done.rc == 2, done.err
    finally:
        ls.remove(scratch)


@LINUX
def test_real_plain_guard_sees_sandbox_home_login_and_bound_path():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        prefix_bin = os.path.join(os.path.realpath(sys.prefix), "bin")
        extra = {
            "HOME": "/home/host-private-home",
            "USER": "rrguard",
            "LOGNAME": "rrguard",
            "SHELL": "/bin/sh",
            "PATH": "/mnt/c/Users/someone/AppData:%s:/usr/local/bin:/usr/bin:/bin" % prefix_bin,
        }
        probe = (
            "import getpass,json,os,pathlib,subprocess;"
            "print(json.dumps({'home': str(pathlib.Path.home()), 'user': getpass.getuser(),"
            "'shell': os.environ.get('SHELL'), 'path': os.environ['PATH'],"
            "'tilde': subprocess.run(['/bin/sh','-c','echo ~'],capture_output=True,text=True).stdout}))"
        )
        done = ls.run_guard(["/usr/bin/python3", "-B", "-c", probe], scratch, extra_env=extra)
        assert done.rc == 0, done.err
        assert json.loads(done.out) == {
            "home": "/tmp",
            "user": "rrguard",
            "shell": "/bin/sh",
            "path": "%s:/usr/local/bin:/usr/bin:/bin" % prefix_bin,
            "tilde": "/tmp\n",
        }
    finally:
        ls.remove(scratch)


REOPEN_TARGET = r"""
import fcntl, os, sys, time
delay = float(sys.argv[1])
reader = os.open("/proc/self/fd/1", os.O_RDONLY | os.O_NONBLOCK)
death_r, death_w = os.pipe()
if os.fork() == 0:
    os.setsid()
    os.close(death_w)
    for fd in (0, 1, 2):
        os.close(fd)
    os.read(death_r, 1)
    if delay:
        time.sleep(delay)
    writer = os.open("/proc/self/fd/%d" % reader, os.O_WRONLY)
    time.sleep(30)
    os._exit(0)
os.close(death_r)
os.close(reader)
fcntl.fcntl(1, 1031, 1 << 20)  # F_SETPIPE_SZ
view = memoryview(b"x" * (1 << 20))
while view:
    view = view[os.write(1, view):]
os._exit(0)
"""


@LINUX
@pytest.mark.parametrize("delay", ["0.0002", "0.001", "0.002", "0.005", "0.02"])
def test_writer_reopened_after_hangup_cannot_stall_the_drain(delay):
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        (scratch / "target.py").write_text(REOPEN_TARGET, encoding="utf-8")
        began = time.monotonic()
        done = subprocess.run(
            [
                sys.executable,
                "-B",
                ls.ISOLATE,
                "--backend",
                "bwrap",
                "--timeout",
                "10",
                "--",
                "/usr/bin/python3",
                "-B",
                "target.py",
                delay,
            ],
            cwd=scratch,
            capture_output=True,
            timeout=30,
        )
        elapsed = time.monotonic() - began
        assert done.returncode == 0, done.stderr
        assert elapsed < 6, elapsed
        assert set(done.stdout) <= {ord("x")} and len(done.stdout) <= 1 << 20
    finally:
        ls.remove(scratch)


@LINUX
def test_reopened_writer_cutoff_is_reported_as_truncated():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        (scratch / "target.py").write_text(REOPEN_TARGET, encoding="utf-8")
        done = ls.run_supervised(
            ["/usr/bin/python3", "-B", "target.py", "0.001"], scratch, timeout=30
        )
        assert done.rc == 0, done.err
        assert any(r["truncated"] for r in done.records if r["kind"] == "output")
    finally:
        ls.remove(scratch)
