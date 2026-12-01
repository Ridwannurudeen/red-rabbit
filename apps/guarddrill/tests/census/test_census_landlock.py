"""Landlock: detection, feature table, rules, record, opt-out decision (pure parts).

A fake ``syscall`` stands in for the kernel in every test here, and each says so. The effects
of the rules on a real kernel are tested in ``test_census_landlock_real.py``. These tests run
on any host.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

import _linuxiso_support as ls
from guarddrill.linuxiso import guest, landlock, supervisor

SOURCE = Path(landlock.__file__)
ABIS = list(range(1, 8))
STDLIB = {"ctypes", "os", "stat", "collections", "dataclasses", "__future__", "sys"}


# ---------------------------------------------------------------- module and constants


def test_module_imports_standard_library_only() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import would need the package"
            names.add((node.module or "").split(".")[0])
    assert names <= STDLIB, names - STDLIB


def test_syscall_numbers_and_struct_sizes() -> None:
    assert (landlock.SYS_CREATE, landlock.SYS_ADD_RULE, landlock.SYS_RESTRICT) == (444, 445, 446)
    import ctypes

    assert ctypes.sizeof(landlock.PathBeneathAttr) == 12  # packed u64 + s32
    assert ctypes.sizeof(landlock.RulesetAttr) == 24
    assert landlock.CREATE_RULESET_VERSION == 1 and landlock.RULE_PATH_BENEATH == 1


# ---------------------------------------------------------------- detection (fake syscall)


def test_detect_abi_reads_the_version() -> None:
    fake = ls.FakeSyscall(abi=4)
    assert landlock.detect_abi(fake) == 4
    assert fake.calls == [(444, (None, 0, 1))]


@pytest.mark.parametrize("error", [38, 95, 22])
def test_detect_abi_unavailable_errors(error: int) -> None:
    assert landlock.detect_abi(lambda number, *args: -error) == 0


def test_detect_abi_other_error_is_a_failure() -> None:
    with pytest.raises(landlock.DetectionFailure):
        landlock.detect_abi(lambda number, *args: -13)


# ---------------------------------------------------------------- feature table


def test_features_table() -> None:
    assert len(landlock.features(1).fs) == 13 and not landlock.features(1).net
    assert landlock.features(2).fs - landlock.features(1).fs == {"REFER"}
    assert landlock.features(3).fs - landlock.features(2).fs == {"TRUNCATE"}
    assert landlock.features(4).net == {"NET_BIND_TCP", "NET_CONNECT_TCP"}
    assert landlock.features(5).fs - landlock.features(4).fs == {"IOCTL_DEV"}
    assert landlock.features(6).scope == {"ABSTRACT_UNIX_SOCKET", "SIGNAL"}
    assert landlock.features(0).all == frozenset()
    assert landlock.features(9) == landlock.features(landlock.MAX_ABI)


@given(a=st.integers(0, 8), b=st.integers(0, 8))
def test_features_are_monotone_in_the_abi(a: int, b: int) -> None:
    low, high = sorted((a, b))
    assert landlock.features(low).all <= landlock.features(high).all
    assert landlock.attr_size(low) <= landlock.attr_size(high)


@pytest.mark.parametrize("abi,size", [(1, 8), (2, 8), (3, 8), (4, 16), (5, 16), (6, 24)])
def test_ruleset_attr_size_follows_the_abi(abi: int, size: int) -> None:
    fake = ls.FakeSyscall(abi)
    landlock.apply([], abi, fake, opener=lambda p: 7, closer=lambda fd: None)
    assert fake.attrs[0][3] == size


# ---------------------------------------------------------------- the rules


READ = ["/usr", "/bin", "/etc/ld.so.cache", "/venv"]
WRITE = ["/work/cwd"]


def _rules(abi: int, **kw):
    return landlock.build_rules(READ, WRITE, landlock.DEVICE_FILES, abi, **kw)


@pytest.mark.parametrize("abi", ABIS)
def test_policy_handles_every_right_of_the_abi(abi: int) -> None:
    fake = ls.FakeSyscall(abi)
    landlock.apply(_rules(abi), abi, fake, opener=lambda p: 7, closer=lambda fd: None,
                   is_dir=lambda fd: True)
    fs, net, scope, _size = fake.attrs[0]
    have = landlock.features(abi)
    assert fs == sum(landlock.FS_BITS[n] for n in have.fs)
    assert net == sum(landlock.NET_BITS[n] for n in have.net)
    assert scope == sum(landlock.SCOPE_BITS[n] for n in have.scope)


@pytest.mark.parametrize("abi", ABIS)
def test_policy_never_grants_device_rights(abi: int) -> None:
    for rule in _rules(abi):
        assert not rule.access & landlock.NEVER_GRANTED, rule


def test_read_rules_equal_the_read_only_binds() -> None:
    rules = {r.path: r.access for r in _rules(6)}
    for path in READ:
        assert rules[path] == {"EXECUTE", "READ_FILE", "READ_DIR"}


@pytest.mark.parametrize("abi,extra", [(1, set()), (2, {"REFER"}), (3, {"REFER", "TRUNCATE"})])
def test_write_rules_are_scratch_only(abi: int, extra: set) -> None:
    rules = {r.path: r.access for r in _rules(abi)}
    writers = [p for p, a in rules.items() if "WRITE_FILE" in a and p not in landlock.DEVICE_FILES]
    assert sorted(writers) == ["/tmp", "/work/cwd"]
    expected = (set(landlock.features(abi).fs) - landlock.NEVER_GRANTED)
    assert rules["/work/cwd"] == expected and extra <= rules["/work/cwd"]


def test_device_rules_are_per_file() -> None:
    rules = {r.path: r.access for r in _rules(3)}
    assert rules["/dev/null"] == {"READ_FILE", "WRITE_FILE", "TRUNCATE"}
    for path in ("/dev/zero", "/dev/urandom", "/dev/random"):
        assert rules[path] == {"READ_FILE"}
    assert "/dev" not in rules and "/dev/shm" not in rules
    at_abi1 = {r.path: r.access for r in _rules(1)}
    assert at_abi1["/dev/null"] == {"READ_FILE", "WRITE_FILE"}  # TRUNCATE is not handled at 1


def test_no_other_path_is_granted() -> None:
    granted = {r.path for r in _rules(6)}
    assert granted == {*READ, *WRITE, "/tmp", *landlock.DEVICE_FILES}
    for denied in ("/", "/dev", "/dev/shm", "/proc", "/sys", "/run", "/var", "/home", "/.rr"):
        assert denied not in granted


@settings(max_examples=50)
@given(abi=st.integers(1, 7),
       read=st.lists(st.sampled_from(["/usr", "/lib", "/opt/x", "/etc/localtime"]), unique=True),
       write=st.lists(st.sampled_from(["/w/a", "/w/b"]), unique=True, min_size=1))
def test_policy_grants_no_device_right_and_no_unlisted_path(abi, read, write) -> None:
    """Property 4."""
    rules = landlock.build_rules(read, write, landlock.DEVICE_FILES, abi,
                                 validated=[*read, *write])
    allowed = {*read, *write, "/tmp", *landlock.DEVICE_FILES}
    assert {r.path for r in rules} <= allowed
    assert all(not r.access & landlock.NEVER_GRANTED for r in rules)
    writers = [r for r in rules if r.path in write or r.path == "/tmp"]
    assert len(writers) == len(write) + 1


def test_rules_come_from_the_validated_argv() -> None:
    argv = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--proc", "/proc",
            "--dev", "/dev", "--tmpfs", "/tmp", "--setenv", "TMPDIR", "/tmp",
            "--symlink", "usr/bin", "/bin", "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache", "--ro-bind", "/venv", "/venv",
            "--bind", "/work/cwd", "/work/cwd", "--chdir", "/work/cwd", "--", "true"]
    derived = supervisor.rules_from_options(argv[1:])
    assert "/work/cwd" in derived["scratch"] and "/usr" in derived["read_exec"]
    assert set(derived["validated"]) >= set(derived["read_exec"]) | set(derived["scratch"])
    rules = landlock.build_rules(derived["read_exec"], derived["scratch"], landlock.DEVICE_FILES,
                                 6, validated=derived["validated"])
    assert {r.path for r in rules if r.path not in landlock.DEVICE_FILES} == {
        *derived["read_exec"], *derived["scratch"], "/tmp"}


@pytest.mark.parametrize("options,granted", [
    (["--unshare-all", "--proc", "/proc", "--cap-drop", "ALL"], True),
    (["--cap-drop", "ALL", "--proc", "/proc", "--unshare-all"], True),
    (["--unshare-all", "--cap-drop", "ALL", "--tmpfs", "/proc", "--proc", "/proc"], True),
    (["--unshare-all", "--cap-drop", "ALL", "--proc", "/proc", "--tmpfs", "/process"], True),
    (["--unshare-all", "--cap-drop", "ALL", "--proc", "/proc", "--setenv", "VALUE", "/proc"], True),
    (["--unshare-all", "--proc", "/proc"], False),
    (["--unshare-all", "--proc", "/proc", "--cap-drop", "CAP_SYS_PTRACE"], False),
    (["--unshare-all", "--proc", "/proc", "--", "--cap-drop", "ALL"], False),
    (["--unshare-all", "--proc", "/proc", "--setenv", "VALUE", "--cap-drop"], False),
    (["--proc", "/proc"], False),
    (["--unshare-all"], False),
    (["--unshare-all", "--", "--proc", "/proc"], False),
    (["--proc", "/proc", "--", "--unshare-all"], False),
    (["--proc", "/proc", "--setenv", "VALUE", "--unshare-all"], False),
])
def test_proc_read_rule_requires_a_fresh_mount_and_private_pid_namespace(options, granted) -> None:
    derived = supervisor.rules_from_options(options)
    assert ("/proc" in derived["read_exec"]) is granted
    assert ("/proc" in derived["validated"]) is granted
    assert "/proc" not in derived["scratch"]
    if granted:
        rules = landlock.build_rules(derived["read_exec"], derived["scratch"], {}, 6,
                                     validated=derived["validated"])
        assert next(r.access for r in rules if r.path == "/proc") == {"READ_FILE", "READ_DIR"}


@pytest.mark.parametrize("replacement", [
    ["--tmpfs", "/proc"],
    ["--tmpfs", "/proc/child"],
    ["--dev", "/proc"],
    ["--proc", "/proc/child"],
    ["--bind", "/source", "/proc"],
    ["--bind", "/source", "/proc/child"],
    ["--ro-bind", "/source", "/proc/child"],
    ["--symlink", "/source", "/proc"],
    ["--symlink", "/source", "/proc/child"],
    ["--bind-fd", "7", "/proc"],
    ["--ro-bind-fd", "7", "/proc/child"],
])
def test_later_proc_destination_drops_the_fresh_proc_read_rule(replacement) -> None:
    prefix = ["--unshare-all", "--cap-drop", "ALL"]
    derived = supervisor.rules_from_options([*prefix, "--proc", "/proc", *replacement])
    assert derived == supervisor.rules_from_options([*prefix, *replacement])
    assert "/proc" not in derived["read_exec"]


def test_bwrap_builder_drops_all_capabilities() -> None:
    from guarddrill import isolate
    from guarddrill.census import sandbox

    argv = isolate.build_bwrap_command("/work", ["true"], prefixes=(),
                                       exists=lambda p: False, islink=lambda p: False)
    index = argv.index("--cap-drop")
    assert argv[index:index + 2] == ["--cap-drop", "ALL"]
    assert sandbox.parse_bwrap(argv).unshare_all
    assert "/proc" in supervisor.rules_from_options(argv[1:])["read_exec"]


def test_unvalidated_rule_path_refuses() -> None:
    with pytest.raises(landlock.LandlockError):
        landlock.build_rules(["/usr", "/home/x"], ["/w"], landlock.DEVICE_FILES, 3,
                             validated=["/usr", "/w"])
    with pytest.raises(landlock.LandlockError):
        landlock.build_rules(["/usr"], ["/w"], {"/dev/shm": frozenset({"READ_FILE"})}, 3)
    with pytest.raises(landlock.LandlockError):
        landlock.build_rules(["usr"], ["/w"], {}, 3)


def test_unopenable_rule_refuses(tmp_path) -> None:
    missing = str(tmp_path / "does-not-exist")
    fake = ls.FakeSyscall(3)
    with pytest.raises(landlock.LandlockError):
        landlock.apply([landlock.Rule(missing, frozenset({"READ_FILE"}))], 3, fake,
                       closer=lambda fd: None)
    assert landlock.SYS_RESTRICT not in fake.numbers()  # the rule was not dropped and applied


# ---------------------------------------------------------------- record, missing features


@pytest.mark.parametrize("abi", ABIS)
def test_missing_features_are_recorded_not_silent(abi: int) -> None:
    """Property 5 (a fake syscall for ABI 1 to 7)."""
    done = landlock.apply(_rules(abi), abi, ls.FakeSyscall(abi), opener=lambda p: 7,
                          closer=lambda fd: None, is_dir=lambda fd: True)
    top = landlock.features(landlock.MAX_ABI).all
    assert set(done.not_supported) == top - landlock.features(abi).all
    for name in done.not_supported:
        assert done.covered_by[name]
    if abi < 4:
        assert done.covered_by["NET_BIND_TCP"] == "network namespace"
    if abi < 6:
        assert done.covered_by["SIGNAL"] == landlock.COVERED_BY["SIGNAL"]
        assert done.covered_by["ABSTRACT_UNIX_SOCKET"] == "network namespace"


def test_net_rights_are_handled_without_rules_at_abi4() -> None:
    fake = ls.FakeSyscall(4)
    landlock.apply(_rules(4), 4, fake, opener=lambda p: 7, closer=lambda fd: None,
                   is_dir=lambda fd: True)
    assert fake.attrs[0][1] == 3 and fake.attrs[0][2] == 0
    for number, args in fake.calls:
        if number == landlock.SYS_ADD_RULE:
            assert args[1] == landlock.RULE_PATH_BENEATH  # never a NET_PORT rule (type 2)


def test_scopes_are_handled_at_abi6() -> None:
    fake = ls.FakeSyscall(6)
    landlock.apply(_rules(6), 6, fake, opener=lambda p: 7, closer=lambda fd: None,
                   is_dir=lambda fd: True)
    assert fake.attrs[0][2] == 3


def test_withheld_features_are_recorded_as_not_supported() -> None:
    done = landlock.apply(_rules(6), 6, ls.FakeSyscall(6), withhold=frozenset({"SIGNAL"}),
                          opener=lambda p: 7, closer=lambda fd: None, is_dir=lambda fd: True)
    assert done.not_supported == ("SIGNAL",) and done.covered_by["SIGNAL"] == landlock.COVERED_BY["SIGNAL"]


def test_no_retry_with_fewer_rights() -> None:
    fake = ls.FakeSyscall(6, fail_on={landlock.SYS_RESTRICT: 22})
    with pytest.raises(landlock.LandlockError):
        landlock.apply(_rules(6), 6, fake, opener=lambda p: 7, closer=lambda fd: None,
                       is_dir=lambda fd: True)
    creates = [a for n, a in fake.calls if n == landlock.SYS_CREATE]
    assert len(creates) == 1 and fake.numbers().count(landlock.SYS_RESTRICT) == 1
    refused = ls.FakeSyscall(6, fail_on={landlock.SYS_CREATE: 22})
    with pytest.raises(landlock.LandlockError):
        landlock.apply(_rules(6), 6, refused, opener=lambda p: 7, closer=lambda fd: None)
    assert refused.numbers() == [landlock.SYS_CREATE]


def test_file_rules_drop_directory_rights() -> None:
    seen = []

    class Spy(ls.FakeSyscall):
        def __call__(self, number, *args):
            if number == landlock.SYS_ADD_RULE:
                seen.append(int(args[2].allowed_access))
            return super().__call__(number, *args)

    landlock.apply([landlock.Rule("/etc/ld.so.cache", landlock.READ_EXEC)], 3, Spy(3),
                   opener=lambda p: 7, closer=lambda fd: None, is_dir=lambda fd: False)
    assert seen == [landlock.FS_BITS["EXECUTE"] | landlock.FS_BITS["READ_FILE"]]


# ---------------------------------------------------------------- fail closed and opt-out


@pytest.mark.parametrize("abi", [0, 1, 3, 6, 9])
@pytest.mark.parametrize("mode", ["required", "opt-out"])
def test_opt_out_decision(abi: int, mode: str) -> None:
    """Property 6: refuse, opt-out, apply."""
    got = landlock.decide(abi, mode)
    if abi >= 1:
        assert got == "apply"
    else:
        assert got == ("refuse" if mode == "required" else "opt-out")
    assert landlock.decide(abi, "other") == "refuse"


def _context(abi: int, mode: str) -> guest.Context:
    ctx = guest.Context(["--bridge-fd", "9", "--mode", mode, "--", "true"])
    ctx.syscall = ls.FakeSyscall(abi)
    ctx.rules = {"v": 1, "read_exec": [], "scratch": [], "validated": []}
    return ctx


def test_required_landlock_unavailable_refuses() -> None:
    with pytest.raises(guest.Refuse) as caught:
        guest.step_landlock(_context(0, "required"))
    assert caught.value.reason == "landlock required but unavailable"


def test_opt_out_is_honoured_only_without_landlock() -> None:
    ctx = _context(0, "opt-out")
    guest.step_landlock(ctx)
    rec = ctx.landlock_record
    assert rec["mode"] == "opt-out" and rec["abi"] == 0 and rec["applied"] == []
    assert rec["not_supported"] and rec["covered_by"]


def test_opt_out_is_ignored_when_landlock_exists(monkeypatch) -> None:
    ctx = _context(3, "opt-out")
    monkeypatch.setattr(landlock, "apply", lambda rules, abi, syscall=None, **kw: landlock.Applied(
        abi, ("EXECUTE",), (), ("NET_BIND_TCP",), {}))
    guest.step_landlock(ctx)
    assert ctx.landlock_record["mode"] == "required" and ctx.landlock_record["abi"] == 3


def test_landlock_record_names_applied_and_unsupported(monkeypatch) -> None:
    ctx = _context(3, "required")
    ctx.syscall = ls.FakeSyscall(3)
    monkeypatch.setattr(landlock, "_open_path", lambda p: 7)
    monkeypatch.setattr(os, "close", lambda fd: None)
    monkeypatch.setattr(landlock, "_is_dir", lambda fd: True)
    guest.step_landlock(ctx)
    rec = ctx.landlock_record
    assert rec["abi"] == 3 and "TRUNCATE" in rec["handled"]
    assert set(rec["not_supported"]) == {"NET_BIND_TCP", "NET_CONNECT_TCP", "IOCTL_DEV",
                                         "ABSTRACT_UNIX_SOCKET", "SIGNAL"}
    assert rec["covered_by"]["SIGNAL"] == landlock.COVERED_BY["SIGNAL"]
    assert "/tmp" in rec["applied"]


def test_opt_out_is_recorded_everywhere() -> None:
    from guarddrill import record
    from guarddrill.census import publish

    ctx = _context(0, "opt-out")
    guest.step_landlock(ctx)
    held = {"mode": ctx.landlock_record["mode"], "abi": ctx.landlock_record["abi"]}
    isolation = {"backend": "bwrap", "self_test": "passed", "platform": "linux", "landlock": held}
    assert record._ISOLATION(isolation, "isolation")["landlock"] == {"mode": "opt-out", "abi": 0}
    view = publish._isolation_view(isolation, "bwrap", "passed")
    assert view["landlock"] == {"mode": "opt-out", "abi": 0}
    assert publish.OPT_OUT_LINE == "landlock: not applied (opt-out, kernel without landlock)"


def test_policy_text_names_the_default_and_the_one_opt_out() -> None:
    text = landlock.policy_text()
    assert "mode: required (the default)" in text and "--allow-no-landlock" in text
    assert "/dev/null" in text and "NET_BIND_TCP" in text and "ABSTRACT_UNIX_SOCKET" in text
    assert text.endswith("\n") and text == landlock.policy_text()
