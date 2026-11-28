"""Validate the object actually bound, including changes during validation."""

import os
import sys

import pytest

from guarddrill.census import launcher, policy, sandbox
from guarddrill.linuxiso import aliases


def test_protected_destination_is_refused():
    protected = "/rr-private"
    parsed = sandbox.parse_bwrap([
        "--unshare-all", "--tmpfs", "/tmp", "--ro-bind", "/usr", str(protected), "--", "true"])
    reason = sandbox.check_argv(parsed, "/work", [protected], "/unused-temp", {}, {})
    assert reason is not None and "bind destination" in reason


@pytest.mark.skipif(sys.platform != "linux", reason="the pin walk needs Linux")
@pytest.mark.parametrize("during_identity", [False, True])
def test_validation_cannot_check_a_replacement_then_bind_the_original(tmp_path, monkeypatch, during_identity):
    work = tmp_path / "work"
    scratch = work / "scratch"
    scratch.mkdir(parents=True)
    protected = tmp_path / "protected-file"
    protected.write_text("private canary", encoding="utf-8")
    source = scratch / "source"
    os.link(protected, source)
    saved = scratch / "saved"
    safe = scratch / "safe"
    safe.write_text("safe", encoding="utf-8")
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(work), scratch_roots=(str(scratch),),
        protected=(str(protected),), ancestor_only=(), host_tmp="/unused-host-temp",
        home=str(work / "home"), import_root=str(work / "imports"))
    validate = launcher._validate
    alias = aliases.is_alias_of
    readlink = os.readlink
    validating = False
    swapped = False

    def swap():
        nonlocal swapped
        source.rename(saved)
        safe.rename(source)
        swapped = True

    def after_pinned_path(path, *args, **kwargs):
        result = readlink(path, *args, **kwargs)
        if during_identity and validating and not swapped and result == str(source):
            swap()
        return result

    def check_alias(path, roots, **kwargs):
        if during_identity and path == str(source) and not kwargs.get("pinned") and not swapped:
            swap()
        return alias(path, roots, **kwargs)

    def check_replacement(options, current_policy, **kwargs):
        nonlocal validating
        if not during_identity:
            swap()
        validating = True
        try:
            return validate(options, current_policy, **kwargs)
        finally:
            validating = False
            if swapped:
                source.rename(safe)
                saved.rename(source)

    monkeypatch.setattr(launcher, "_validate", check_replacement)
    monkeypatch.setattr(aliases, "is_alias_of", check_alias)
    monkeypatch.setattr(os, "readlink", after_pinned_path)

    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--ro-bind", str(source),
                "/mapped", "--", *command]

    try:
        _, fds, _ = launcher.build_launch(pol, ["true"], str(scratch), build=build)
    except launcher.LaunchRefused as error:
        if during_identity:
            assert "bind source" in str(error) and "identity" in str(error)
        return
    else:
        for fd in fds:
            os.close(fd)
        pytest.fail("validation checked a replacement and accepted the original protected object")


@pytest.mark.skipif(sys.platform != "linux", reason="the pin walk needs Linux")
def test_failed_bind_conversion_closes_each_pin_exactly_once(tmp_path, monkeypatch):
    work = tmp_path / "work"
    scratch = work / "scratch"
    scratch.mkdir(parents=True)
    source = scratch / "source"
    source.write_text("safe", encoding="utf-8")
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(work), scratch_roots=(str(scratch),), protected=(),
        ancestor_only=(), host_tmp="/unused-host-temp", home=str(work / "home"), import_root=str(work / "imports"))
    pins, closed = [], []
    pin, close = launcher._pin_fd, os.close

    def track(*args, **kwargs):
        fd = pin(*args, **kwargs)
        pins.append(fd)
        return fd

    def record_close(fd):
        if fd in pins:
            closed.append(fd)
        return close(fd)

    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--ro-bind", str(source), "/first",
                "--ro-bind-try", str(source), "/second", "--", *command]

    monkeypatch.setattr(launcher, "_pin_fd", track)
    monkeypatch.setattr(os, "close", record_close)
    with pytest.raises(launcher.LaunchRefused, match="no file-descriptor form"):
        launcher.build_launch(pol, ["true"], str(scratch), build=build)
    assert len(pins) == 2 and len(set(pins)) == 2
    assert sorted(closed) == sorted(pins)


@pytest.mark.skipif(sys.platform != "linux", reason="the pin walk needs Linux")
def test_inheritable_failure_closes_the_leaf(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_text("safe", encoding="utf-8")
    info = source.stat()
    leaves = []

    def fail(fd, value):
        leaves.append(fd)
        raise OSError("inheritable flag failed")

    monkeypatch.setattr(os, "set_inheritable", fail)
    try:
        with pytest.raises((OSError, launcher.LaunchRefused)):
            launcher._pin_fd(str(source), (info.st_dev, info.st_ino))
        assert len(leaves) == 1
        with pytest.raises(OSError):
            os.fstat(leaves[0])
    finally:
        for fd in leaves:
            try:
                os.close(fd)
            except OSError:
                pass
