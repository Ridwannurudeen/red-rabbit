"""Runtime route checks retain the lookup path until source validation is complete."""

from __future__ import annotations

import errno
import os
import sys

import pytest

from guarddrill.census import launcher, policy, sandbox
from guarddrill.linuxiso import aliases, receivers


@pytest.mark.skipif(sys.platform != "linux", reason="the proc symlink walk needs Linux")
@pytest.mark.parametrize("source", [
    "/tmp/../proc/self/root/usr",
    "/var/../proc/self/cwd",
    "/../proc/self/root/usr",
    "//tmp/../proc/thread-self/root/usr",
])
def test_runtime_route_after_parent_components_is_refused(source):
    route = aliases.is_alias_of(source, [], entries=[])
    assert route is not None and "proc" in route


@pytest.mark.skipif(sys.platform != "linux", reason="the runtime cwd check needs Linux")
def test_relative_source_cannot_leave_a_runtime_working_directory(monkeypatch):
    monkeypatch.chdir("/proc")
    assert os.path.realpath("../usr") == "/usr"
    route = aliases.is_alias_of("../usr", [], entries=[])
    assert route is not None and "proc" in route


@pytest.mark.skipif(sys.platform != "linux", reason="the proc symlink walk needs Linux")
@pytest.mark.parametrize("relative", [False, True])
def test_symlink_target_runtime_route_is_checked_before_following_it(tmp_path, relative):
    work = tmp_path / "work"
    work.mkdir()
    target = "/tmp/../proc/self/root/usr"
    if relative:
        target = os.path.relpath("/proc/self/root/usr", work)
    link = work / "link"
    link.symlink_to(target, target_is_directory=True)
    assert os.path.realpath(link) == "/usr"
    route = aliases.is_alias_of(str(link), [], entries=[])
    assert route is not None and "proc" in route


@pytest.mark.skipif(sys.platform != "linux", reason="the kernel symlink limit needs Linux")
def test_path_walk_accepts_the_kernel_link_limit_and_refuses_only_beyond_it(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    next_path = target
    for number in reversed(range(41)):
        link = tmp_path / ("link%d" % number)
        link.symlink_to(next_path.name, target_is_directory=True)
        next_path = link
    allowed = tmp_path / "link1"
    refused = tmp_path / "link0"
    assert os.stat(allowed).st_ino == os.stat(target).st_ino
    options = ["--ro-bind", str(allowed), "/mapped", "--", "true"]
    assert launcher._rewrite_sources_to_real(options) == [
        "--ro-bind", str(target), "/mapped", "--", "true"]
    with pytest.raises(OSError) as error:
        os.stat(refused)
    assert error.value.errno == errno.ELOOP
    with pytest.raises(aliases.MountInfoError):
        aliases.is_alias_of(str(refused), [], entries=[])


@pytest.mark.skipif(sys.platform != "linux", reason="the pin walk needs Linux")
@pytest.mark.parametrize("source", [
    "/proc/self/root/usr",
    "/tmp/../proc/self/root/usr",
    "/../proc/self/root/usr",
])
def test_launcher_checks_original_source_before_realpath_rewrite(tmp_path, source):
    work = tmp_path / "work"
    scratch = work / "scratch"
    scratch.mkdir(parents=True)
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(work), scratch_roots=(str(scratch),),
        protected=(), ancestor_only=(), host_tmp="/unused-host-temp",
        home=str(work / "home"), import_root=str(work / "imports"))

    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--ro-bind", source,
                "/usr", "--", *command]

    try:
        _, fds, _ = launcher.build_launch(pol, ["true"], str(scratch), build=build)
    except launcher.LaunchRefused as error:
        assert "runtime folder" in str(error) and "proc" in str(error)
    else:
        for fd in fds:
            os.close(fd)
        pytest.fail("the original proc bind route was erased before validation")


@pytest.mark.skipif(sys.platform != "linux", reason="the pin walk needs Linux")
def test_launcher_accepts_symlink_parent_route_that_resolves_away_from_run(tmp_path):
    work = tmp_path / "work"
    scratch = work / "scratch"
    scratch.mkdir(parents=True)
    up_count = len(work.parts)
    target = scratch
    for _ in range(up_count + 2):
        target /= "deep"
    target.mkdir(parents=True)
    link = work / "link"
    link.symlink_to(target, target_is_directory=True)
    resolved = target
    for _ in range(up_count):
        resolved = resolved.parent
    (resolved / "run").mkdir()
    source = str(link) + "/.." * up_count + "/run"
    assert os.path.normpath(source) == "/run"
    assert os.path.realpath(source) == str(resolved / "run")
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(work), scratch_roots=(str(scratch),),
        protected=(), ancestor_only=(), host_tmp="/unused-host-temp",
        home=str(work / "home"), import_root=str(work / "imports"))

    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--ro-bind", source,
                "/mapped", "--", *command]

    argv, fds, _ = launcher.build_launch(pol, ["true"], str(scratch), build=build)
    try:
        assert "--ro-bind-fd" in argv
        assert len(fds) == 1
        assert os.readlink("/proc/self/fd/%d" % fds[0]) == str(resolved / "run")
    finally:
        for fd in fds:
            os.close(fd)


def test_mount_table_error_in_special_bind_is_a_policy_refusal(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    parsed = sandbox.parse_bwrap([
        "--unshare-all", "--tmpfs", "/tmp", "--bind", str(scratch), "/mapped", "--", "true"])

    def unreadable():
        raise aliases.MountInfoError("the mount table became unreadable")

    monkeypatch.setattr(aliases, "read_mountinfo", lambda: [])
    monkeypatch.setattr(receivers, "_host_mount_points", unreadable)
    reason = sandbox.check_argv(parsed, tmp_path, [], "/unused-host-temp", {}, {})
    assert reason == "cannot judge the mount namespace view"


@pytest.mark.parametrize("timeout", ["0.25", "120", "3600"])
def test_launcher_forwards_the_explicit_timeout_to_supervision(monkeypatch, timeout):
    pol = policy.LaunchPolicy(
        version=2, label="C01", work="/work", scratch_roots=("/work/scratch",),
        protected=(), ancestor_only=(), host_tmp="/hosttmp", home="/work/home",
        import_root="/imports")
    seen = {}

    def run(current_policy, command, cwd, rec, **kwargs):
        seen.update(policy=current_policy, command=command, **kwargs)
        return 0

    monkeypatch.setattr(launcher.sys, "platform", "linux")
    monkeypatch.setattr(launcher.shutil, "which", lambda *args, **kwargs: "/usr/bin/bwrap")
    monkeypatch.setattr(launcher.supervisor, "run", run)
    assert launcher.main(["--policy-json", pol.to_json(), "--timeout", timeout,
                          "--", "guard", "--timeout", "1"]) == 0
    assert seen["timeout"] == float(timeout)
    assert seen["policy"] == pol and seen["command"] == ["guard", "--timeout", "1"]


@pytest.mark.parametrize("timeout", ["0", "-1", "3600.1", "nan", "inf", "-inf", "bad", ""])
def test_launcher_rejects_an_unbounded_timeout(timeout):
    assert launcher._parse(["--policy-json", "J", "--timeout", timeout, "--", "guard"]) is None


def test_launcher_rejects_duplicate_timeouts_and_partial_receipts():
    assert launcher._parse([
        "--policy-json", "J", "--timeout", "120", "--timeout", "180", "--", "guard"]) is None
    assert launcher._parse([
        "--policy-json", "J", "--timeout", "120", "--receipt-dir", "D", "--", "guard"]) is None
