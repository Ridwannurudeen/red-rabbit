"""Tests for guarddrill.census.sandbox (pure checks, no process started)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill import isolate
from guarddrill.census import sandbox

LABEL = "/scratch/C01"
GOOD = [
    "bwrap", "--die-with-parent", "--new-session", "--unshare-all",
    "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
    "--ro-bind", "/usr", "/usr", "--ro-bind", "/opt/py", "/opt/py",
    "--bind", LABEL + "/cwd", LABEL + "/cwd", "--bind", LABEL + "/tmp", LABEL + "/tmp",
    "--chdir", LABEL + "/cwd", "--", "hook",
]
PROTECTED = [Path("/home/u"), Path("/home/u/.ssh"), Path("/work"), Path("/out"),
             Path("/scratch/C02")]
ENV = {"PATH": "/usr/bin:/bin", "HOME": LABEL + "/home", "TMPDIR": LABEL + "/tmp",
       "PYTHONPATH": "/opt/root"}
CENSUS_ENV = {"HOME": "/home/u", "TMPDIR": "/tmp", "SSH_AUTH_SOCK": "/run/ssh/agent"}


def check(argv=GOOD, env=ENV, census_env=CENSUS_ENV, protected=PROTECTED, host_tmp="/tmp"):
    return sandbox.check_argv(sandbox.parse_bwrap(argv), LABEL, protected, host_tmp, env,
                              census_env, trusted_import_root="/opt/root")


def test_good_argv_passes() -> None:
    assert check() is None


def test_missing_unshare_all_refused() -> None:
    assert "unshare-all" in check([a for a in GOOD if a != "--unshare-all"])


def test_unknown_option_fails_closed() -> None:
    with pytest.raises(sandbox.SandboxParseError):
        sandbox.parse_bwrap(["bwrap", "--share-net", "--", "x"])


def test_writable_bind_outside_label_refused() -> None:
    argv = GOOD[:-4] + ["--bind", "/elsewhere", "/elsewhere"] + GOOD[-4:]
    assert "outside the Label folder" in check(argv)


def test_tmp_must_be_private_tmpfs() -> None:
    no_tmpfs = [a for i, a in enumerate(GOOD) if i not in (8, 9)]
    assert check(no_tmpfs) is not None
    bound = GOOD[:-4] + ["--ro-bind", "/data", "/tmp"] + GOOD[-4:]
    assert "/tmp" in check(bound)


def test_host_tmpdir_not_bound() -> None:
    argv = GOOD[:-4] + ["--ro-bind", "/var/tmpx/a", "/mnt/a"] + GOOD[-4:]
    assert check(argv, census_env={**CENSUS_ENV, "TMPDIR": "/var/tmpx"}) is not None


def test_protected_location_refused() -> None:
    for source in ("/home/u/.ssh", "/home/u", "/home/u/proj", "/", "/work", "/scratch/C02"):
        argv = GOOD[:-4] + ["--ro-bind", source, "/m"] + GOOD[-4:]
        assert check(argv) is not None, source


def test_env_credentials_refused() -> None:
    assert check(env={**ENV, "SSH_AUTH_SOCK": "/x"}) is not None
    assert check(env={**ENV, "GIT_ASKPASS": "x"}) is not None
    assert check(env={**ENV, "HOME": "/home/u"}) is not None
    assert check(env={**ENV, "PYTHONPATH": "/elsewhere"}) is not None
    assert check(env={**ENV, "OTHER": "/run/ssh/agent"}) is not None


def test_only_the_complete_fixed_safe_bare_config_is_allowed():
    fixed = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.bareRepository",
             "GIT_CONFIG_VALUE_0": "explicit"}
    assert check(env={**ENV, **fixed}) is None
    for key in fixed:
        changed = {**fixed, key: "hostile"}
        assert check(env={**ENV, **changed}) is not None
        incomplete = {k: v for k, v in fixed.items() if k != key}
        assert check(env={**ENV, **incomplete}) is not None
    for extra in ({"GIT_CONFIG_PARAMETERS": "'safe.bareRepository=all'"},
                  {"GIT_CONFIG_KEY_1": "core.fsmonitor"}, {"GIT_CONFIG_VALUE_1": "hostile"}):
        assert check(env={**ENV, **fixed, **extra}) is not None


def test_real_build_command_parses_and_has_unshare_all() -> None:
    argv = isolate.build_bwrap_command(LABEL + "/cwd", ["true"],
                                       prefixes=("/opt/py",), exists=lambda p: True,
                                       islink=lambda p: False)
    parsed = sandbox.parse_bwrap(argv)
    assert parsed.unshare_all and parsed.command == ("true",) and "/tmp" in parsed.tmpfs


def test_interpreter_prefix_under_home_refused() -> None:
    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--ro-bind", "/home/u/.venv", "/home/u/.venv",
                "--", *command]

    reason = sandbox.check_interpreter_prefix(PROTECTED, build)
    assert reason is not None and "/home/u/.venv" in reason

    def fine(cwd, command):
        return ["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr", "--", *command]

    assert sandbox.check_interpreter_prefix(PROTECTED, fine) is None


def test_protected_locations_contents(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "C01").mkdir(parents=True)
    (work / "C02").mkdir()
    out = tmp_path / "out"
    got = {sandbox._norm(p) for p in sandbox.protected_locations(
        work, out, tmp_path / "repo", {"HOME": "/home/u", "SSH_AUTH_SOCK": "/run/s/agent"},
        current_label=work / "C01")}
    assert "/home/u" in got and "/home/u/.ssh" in got and "/run/s" in got
    assert sandbox._norm(out) in got and sandbox._norm(tmp_path / "repo") in got
    assert sandbox._norm(tmp_path) in got
    assert sandbox._norm(work / "C02") in got and sandbox._norm(work / "C01") not in got


def _stat(devs):
    def stat(path):
        for key, dev in devs.items():
            if str(path) == str(key):
                return SimpleNamespace(st_dev=dev)
        raise OSError(path)
    return stat


def _usage(total):
    return lambda p: SimpleNamespace(total=total)


def test_scratch_mount_checks(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    out = tmp_path / "out"
    devs = {work: 7, tmp_path: 1}
    assert sandbox.check_scratch_mount(work, out, 100, _stat(devs), _usage(100)) is None
    assert "larger" in sandbox.check_scratch_mount(work, out, 99, _stat(devs), _usage(100))
    assert "mount point" in sandbox.check_scratch_mount(
        work, out, 100, _stat({work: 1, tmp_path: 1}), _usage(1))
    assert "Private_Folder" in sandbox.check_scratch_mount(
        work, out, 100, _stat({work: 7, tmp_path: 1, out: 7}), _usage(1))
    assert "not exist" in sandbox.check_scratch_mount(tmp_path / "no", out, 1, _stat(devs),
                                                      _usage(1))
    (work / "f").write_text("x", encoding="utf-8")
    assert "not empty" in sandbox.check_scratch_mount(work, out, 100, _stat(devs), _usage(1))
    assert not out.exists()


@settings(max_examples=50, deadline=None)
@given(st.lists(st.sampled_from(["--bogus", "--ro-bind", "/a", "--bind", "--tmpfs", "x"]),
                max_size=8))
def test_parse_never_raises_other_than_parse_error(items) -> None:
    try:
        sandbox.parse_bwrap(["bwrap", *items])
    except sandbox.SandboxParseError:
        pass


# ------------------------------------------------------------------ receivers and data binds


def _with_bind(option: str, source: str, dest: str) -> list[str]:
    return GOOD[:-2] + [option, source, dest] + GOOD[-2:]


def test_socket_binds_and_socket_variables_refused() -> None:
    import socket as socket_mod
    import sys
    import tempfile

    if sys.platform != "linux":
        pytest.skip("a unix socket file needs Linux")
    with tempfile.TemporaryDirectory(prefix="rrsock-", dir="/tmp") as short_dir:
        path = Path(short_dir) / "agent.sock"
        with socket_mod.socket(socket_mod.AF_UNIX) as server:
            server.bind(str(path))
            reason = check(_with_bind("--ro-bind", str(path), "/agent"),
                           census_env={}, host_tmp="/var/tmp")
            assert reason and "socket" in reason
    # the variables that name a socket are never kept (receivers.scrub_environment)
    from guarddrill.linuxiso import receivers
    from types import SimpleNamespace

    policy = SimpleNamespace(scratch_roots=("/s",), home="/h", import_root="/i")
    env = receivers.scrub_environment(
        {"SSH_AUTH_SOCK": "/x", "DBUS_SESSION_BUS_ADDRESS": "x", "XDG_RUNTIME_DIR": "/run/user/1",
         "WAYLAND_DISPLAY": "w", "DISPLAY": ":0", "GPG_AGENT_INFO": "x", "DOCKER_HOST": "x",
         "CONTAINER_HOST": "x", "MY_SOCK": "x", "MY_SOCKET": "x", "MY_ADDRESS": "x"}, policy)
    assert set(env) <= {"HOME", "PYTHONPATH", "PYTHONNOUSERSITE", "TMPDIR", "GIT_CONFIG_NOSYSTEM",
                        "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_TERMINAL_PROMPT"}


@pytest.mark.parametrize("folder", ["/dev/shm", "/dev/shm/seg"])
def test_dev_shm_bind_refused(folder: str) -> None:
    assert "/dev/shm" in check(_with_bind("--bind", LABEL + "/cwd", folder))
    assert "/dev/shm" in check(_with_bind("--ro-bind", folder, "/shm"))


@pytest.mark.parametrize("folder", ["/dev/mqueue", "/dev/mqueue/q"])
def test_mqueue_bind_refused(folder: str) -> None:
    assert "/dev/mqueue" in check(_with_bind("--bind", LABEL + "/cwd", folder))
    assert "/dev/mqueue" in check(_with_bind("--ro-bind", folder, "/mq"))


@pytest.mark.parametrize("folder", ["/sys", "/sys/fs/cgroup", "/sys/fs/cgroup/user.slice"])
def test_sys_bind_refused(folder: str) -> None:
    assert "/sys" in check(_with_bind("--ro-bind", folder, "/cg"))
    assert "/sys" in check(_with_bind("--ro-bind", "/usr", folder))


def test_ro_bind_data_is_allowed_only_under_rr() -> None:
    assert check(_with_bind("--ro-bind-data", "7", "/.rr/guest.py")) is None
    assert check(_with_bind("--ro-bind-data", "7", "/.rr/deep/er")) is None
    for dest in ("/etc/passwd", "/.rr", "/data", "/.rr-other/x"):
        assert check(_with_bind("--ro-bind-data", "7", dest)), dest
    assert "only --ro-bind-data" in check(_with_bind("--bind-data", "7", "/.rr/x"))
    assert check(_with_bind("--ro-bind-data", "x", "/.rr/x"))
    # the parser knows both options (arity 3) and still fails closed on any other unknown option
    parsed = sandbox.parse_bwrap(_with_bind("--ro-bind-data", "7", "/.rr/x"))
    assert parsed.data_binds == (("--ro-bind-data", "7", "/.rr/x"),)
    with pytest.raises(sandbox.SandboxParseError):
        sandbox.parse_bwrap(_with_bind("--ro-bind-data-x", "7", "/.rr/x"))
    # a path bind may not use /.rr
    assert check(_with_bind("--ro-bind", "/opt/py", "/.rr/payload"))
