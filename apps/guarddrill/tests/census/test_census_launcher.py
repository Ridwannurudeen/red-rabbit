"""Unit tests for the Census launch policy and the policy-aware launcher (pure part).

These run on any host: they exercise the policy schema, the argument-list rewrite, the
shared allowlist validation against a frozen policy, the sandbox environment rebuild and
the launcher's fail-closed entry. They start no process and need no ``bwrap``; the real
containment proof lives in ``test_census_launch_real.py`` (Linux only) and in the driver's
WSL run. ``Path.home`` is pinned to a POSIX path so the policy, which targets Linux, is
built from POSIX roots on Windows too (the existing boundary tests do the same).
"""

from __future__ import annotations

import io
import os
import stat as stat_mod
import sys
import types
from pathlib import Path, PurePosixPath

import pytest

from guarddrill import isolate
from guarddrill.census import launcher, policy, receipt, sandbox
from guarddrill.linuxiso import bridge, landlock, seccomp, supervisor

WORK = PurePosixPath("/var/tmp/cwork")
OUT = PurePosixPath("/var/tmp/cprivate")
REPO = PurePosixPath("/srv/red-rabbit")
IMPORT_ROOT = "/srv/red-rabbit/apps/guarddrill"
ENVIRON = {"HOME": "/home/drill", "TMPDIR": "/hosttmp"}
HOST_TMP = "/hosttmp"


@pytest.fixture(autouse=True)
def posix_home(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/drill")))


@pytest.fixture(autouse=True)
def posix_bwrap_paths(monkeypatch):
    """Resolve the synthetic POSIX paths of ``build_bwrap_command`` as Linux would.

    On Windows ``os.path.realpath('/usr')`` becomes ``C:\\usr``; only ``realpath`` inside
    the ``isolate`` module is replaced, so the real ``build_bwrap_command`` runs unchanged.
    """
    import posixpath
    shim = types.SimpleNamespace(
        path=types.SimpleNamespace(realpath=lambda p: posixpath.normpath(str(p).replace("\\", "/"))))
    monkeypatch.setattr(isolate, "os", shim)


def make_policy(label="C01", work=WORK, out=OUT, repo=REPO, environ=None):
    return policy.build_policy(
        label, work, out, repo, dict(ENVIRON if environ is None else environ),
        host_tmp=HOST_TMP, import_root=IMPORT_ROOT)


def good_argv(label="C01", work=WORK, prefixes=("/usr",)):
    """A real ``build_bwrap_command`` list for the Label's runtime scratch, options only."""
    tmp = "%s/%s-tmp" % (work, label)
    cwd = "%s/redrabbit-wt-abc" % tmp
    argv = isolate.build_bwrap_command(
        cwd, ["true"], prefixes=tuple(str(p) for p in prefixes),
        exists=lambda p: True, islink=lambda p: False, readlink=lambda p: p)
    return launcher._split_program(argv)[1]


def with_bind(argv, option, source, dest="/m"):
    index = argv.index("--")
    return argv[:index] + [option, source, dest] + argv[index:]


# ------------------------------------------------------------------ policy schema


def test_policy_roundtrips_and_lists_the_right_roots():
    p = make_policy("C01")
    assert policy.LaunchPolicy.from_json(p.to_json()) == p
    assert set(p.scratch_roots) == {"/var/tmp/cwork/C01-tmp", "/var/tmp/cwork/C01-cwd"}
    assert p.home == "/var/tmp/cwork/C01-home"
    assert "/home/drill" in p.protected and str(REPO) in p.protected and str(OUT) in p.protected
    # ancestor-only holds the Work ancestors that carry no other role.
    assert "/var/tmp" in p.ancestor_only and "/var" in p.ancestor_only
    # the current Label's own folders are not protected (the scratch rule covers them).
    assert not any(r.endswith(("-tmp", "-cwd", "-home", "-clone", "-hooks")) for r in p.protected)


def test_policy_supports_later_labels():
    p = make_policy("C12")
    assert set(p.scratch_roots) == {"/var/tmp/cwork/C12-tmp", "/var/tmp/cwork/C12-cwd"}
    assert p.home.endswith("/C12-home")


def test_build_policy_rejects_a_non_label():
    with pytest.raises(policy.PolicyError):
        make_policy("nope")


@pytest.mark.parametrize("mutate", [
    lambda d: d.pop("label"),
    lambda d: d.update(label="D1"),
    lambda d: d.update(version=1),                                   # version 1 is refused (policy v2)
    lambda d: d.update(landlock="maybe"),
    lambda d: d.pop("landlock"),
    lambda d: d.update(extra="x"),
    lambda d: d.update(scratch_roots=[]),
    lambda d: d.update(scratch_roots=["/var/tmp/cwork"]),            # equals the Label folder
    lambda d: d.update(scratch_roots=["/elsewhere/x"]),              # outside the Label folder
    lambda d: d.update(work="relative/work"),
    lambda d: d.update(protected=["relative"]),
    lambda d: d.update(home=123),
    lambda d: d.update(protected="not-a-list"),
])
def test_from_json_fails_closed_on_a_bad_schema(mutate):
    import json
    data = json.loads(make_policy().to_json())
    mutate(data)
    with pytest.raises(policy.PolicyError):
        policy.LaunchPolicy.from_json(json.dumps(data))


@pytest.mark.parametrize("text", ["", "not json", "[]", "123", '{"version":1}'])
def test_from_json_fails_closed_on_bad_text(text):
    with pytest.raises(policy.PolicyError):
        policy.LaunchPolicy.from_json(text)


def test_from_json_rejects_oversize():
    import json
    data = json.loads(make_policy().to_json())
    data["protected"] = ["/x" + "a" * 100 for _ in range(policy.MAX_LIST_ITEMS + 5)]
    with pytest.raises(policy.PolicyError):
        policy.LaunchPolicy.from_json(json.dumps(data))


def test_argv_prefix_shape():
    p = make_policy()
    prefix = policy.argv_prefix(p, "/py")
    assert prefix[0] == "/py" and prefix[1] == "-P" and prefix[2] == "-m"
    assert prefix[3] == "guarddrill.census.launcher" and prefix[4] == "--policy-json"
    assert prefix[-1] == "--"
    assert policy.command_after(list(prefix[4:]) + ["hook", "a"]) == ["hook", "a"]
    assert policy.policy_json_of(list(prefix[4:])) == p.to_json()


@pytest.mark.parametrize("argv,expected", [
    ([], None),
    (["--policy-json"], None),
    (["--policy-json", "{}", "--"], []),
    (["x", "{}", "--"], None),
    (["--policy-json", "{}", "xx", "cmd"], None),
    (["--policy-json", "{}", "--", "hook"], ["hook"]),
])
def test_command_after_parses_the_launcher_argv(argv, expected):
    assert policy.command_after(argv) == expected


# ------------------------------------------------------------------ argv rewrite


def test_rewrite_keeps_structure_and_passes_symlinks_through():
    argv = ["--unshare-all", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--symlink", "/usr/bin", "/bin", "--ro-bind", "/usr", "/usr",
            "--bind", "/var/tmp/cwork/C01-tmp/wt", "/var/tmp/cwork/C01-tmp/wt",
            "--chdir", "/var/tmp/cwork/C01-tmp/wt", "--", "true"]
    out = launcher._rewrite_sources_to_real(argv)
    assert out[out.index("--symlink"):out.index("--symlink") + 3] == ["--symlink", "/usr/bin", "/bin"]
    assert out[-2:] == ["--", "true"]


def test_rewrite_rejects_an_unknown_option():
    with pytest.raises(launcher.LaunchRefused):
        launcher._rewrite_sources_to_real(["--boom", "x"])


# ------------------------------------------------------------------ validate


def test_validate_accepts_the_real_runtime_layout():
    assert launcher._validate(launcher._rewrite_sources_to_real(good_argv()), make_policy()) is None


@pytest.mark.parametrize("source,needle", [
    ("/", "exposes every protected location"),
    ("/var/tmp/cwork", None),                           # the whole Work_Folder
    ("/var/tmp/cwork/C01-clone", None),                 # a non-scratch Label folder
    ("/var/tmp/cwork/C02-tmp", None),                   # another Label's folder
    ("/home/drill", "protected location"),          # a home
    ("/srv/red-rabbit", "protected location"),          # the checkout
    ("/var/tmp/cprivate", "protected location"),        # the Private_Folder
])
def test_validate_refuses_binds_outside_the_scratch_roots(source, needle):
    argv = launcher._rewrite_sources_to_real(with_bind(good_argv(), "--ro-bind", source))
    with pytest.raises(launcher.LaunchRefused) as exc:
        launcher._validate(argv, make_policy())
    if needle is not None:
        assert needle in str(exc.value)


def test_top_level_work_refusal_names_the_label_folder():
    # A top-level Work_Folder (no ancestor) refuses non-scratch content by the Label rule.
    # (/data, not /run: a bind under /run is refused as a runtime folder before the Label rule.)
    work = PurePosixPath("/data")
    pol = policy.build_policy("C01", work, OUT, REPO, dict(ENVIRON),
                              host_tmp=HOST_TMP, import_root=IMPORT_ROOT)
    for source in ("/data", "/data/C01-clone", "/data/C02-tmp"):
        argv = launcher._rewrite_sources_to_real(with_bind(good_argv(work=work), "--ro-bind", source))
        with pytest.raises(launcher.LaunchRefused) as exc:
            launcher._validate(argv, pol)
        assert "Label folder" in str(exc.value), source


def test_validate_refuses_a_bind_onto_the_private_tmpfs():
    argv = launcher._rewrite_sources_to_real(
        with_bind(good_argv(), "--ro-bind", "/var/tmp/cwork/C01-tmp", "/tmp/x"))
    with pytest.raises(launcher.LaunchRefused) as exc:
        launcher._validate(argv, make_policy())
    assert "/tmp" in str(exc.value)


def test_validate_refuses_a_host_temporary_bind():
    # A probe whose prefix is under the census host temporary folder.
    argv = launcher._rewrite_sources_to_real(good_argv(prefixes=("/hosttmp/lib",)))
    with pytest.raises(launcher.LaunchRefused) as exc:
        launcher._validate(argv, make_policy())
    assert "host temporary" in str(exc.value)


def test_validate_refuses_a_work_ancestor_that_is_also_a_hard_root():
    # Work_Folder under the home: /home/drill is an ancestor AND a home (dual role).
    work = PurePosixPath("/home/drill/w")
    pol = make_policy("C01", work=work, environ={"HOME": "/home/drill"})
    argv = launcher._rewrite_sources_to_real(
        with_bind(good_argv(work=work), "--ro-bind", "/home/drill"))
    with pytest.raises(launcher.LaunchRefused) as exc:
        launcher._validate(argv, pol)
    assert "protected location /home/drill" in str(exc.value)
    assert "/home/drill" not in pol.ancestor_only


def test_validate_accepts_a_scratch_descendant_under_an_ancestor_only_root():
    # The probe's own cwd lies under /var/tmp (an ancestor-only root); it must be accepted.
    assert launcher._validate(launcher._rewrite_sources_to_real(good_argv()), make_policy()) is None


# ------------------------------------------------------------------ environment


def test_sandbox_env_is_rebuilt_from_the_allowlist():
    base = {"TMPDIR": "/var/tmp/cwork/C01-tmp", "LANG": "C.UTF-8", "GIT_ALLOW_PROTOCOL": "none",
            "GIT_ASKPASS": "/a", "GIT_CONFIG_COUNT": "9", "GIT_CONFIG_KEY_0": "x",
            "GIT_CONFIG_VALUE_0": "", "SSH_AUTH_SOCK": "/agent", "SECRET_TOKEN": "s",
            "HOME": "/leak", "PYTHONPATH": "/leak"}
    env = launcher.build_sandbox_env(base, make_policy())
    assert env["HOME"] == "/var/tmp/cwork/C01-home"
    assert env["PYTHONPATH"] == IMPORT_ROOT and env["PYTHONNOUSERSITE"] == "1"
    assert env["PATH"] == "/usr/bin:/bin"
    # GIT_ASKPASS names a path outside Scratch, so it is dropped (Requirement 8.6).
    assert env["TMPDIR"] == "/tmp" and "GIT_ASKPASS" not in env
    # The fixed safe.bareRepository policy replaces any inherited GIT_CONFIG_* entirely.
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "safe.bareRepository"
    assert env["GIT_CONFIG_VALUE_0"] == "explicit"
    for dropped in ("SSH_AUTH_SOCK", "SECRET_TOKEN"):
        assert dropped not in env


# ------------------------------------------------------------------ bind ordering


def test_order_binds_puts_ancestor_destination_before_descendant():
    # Overlapping binds must mount the parent first so it cannot hide the pinned child.
    opts = ["--unshare-all", "--ro-bind-fd", "3", "/usr",
            "--bind-fd", "4", "/w/t/wt", "--bind-fd", "5", "/w/t",
            "--chdir", "/w/t/wt", "--", "true"]
    out = launcher._order_binds(opts)
    assert out.index("5") < out.index("4")  # the /w/t (parent) triple precedes /w/t/wt
    assert out.index("3") < out.index("5")  # /usr (depth 1) stays first among binds
    assert out[-2:] == ["--", "true"]
    # non-bind tokens are untouched and the chdir stays at the deep scratch
    assert out[:2] == ["--unshare-all", "--ro-bind-fd"]
    assert out[out.index("--chdir") + 1] == "/w/t/wt"


# ------------------------------------------------------------------ launcher argv parse


_R = ["--receipt-dir", "D", "--receipt-nonce", "N", "--receipt-identity", "I"]


@pytest.mark.parametrize("argv,expected", [
    (["--policy-json", "J", "--", "c"], ("J", {}, ["c"])),
    (["--policy-json", "J", *_R, "--", "c", "a"],
     ("J", {"--receipt-dir": "D", "--receipt-nonce": "N", "--receipt-identity": "I"}, ["c", "a"])),
    (["--policy-json", "J", "--receipt-dir", "D", "--", "c"], None),          # partial receipt
    (["--policy-json", "J", "--receipt-dir", "D", "--receipt-nonce", "N", "--", "c"], None),
    (["--policy-json", "J", *_R, "--receipt-nonce", "X", "--", "c"], None),    # repeated option
    (["--policy-json", "J", "--policy-json", "K", "--", "c"], None),          # repeated policy
    (["--", "c"], None),                                                      # no policy
    (["--policy-json", "J"], None),                                           # no separator
    (["--bogus", "x", "--policy-json", "J", "--", "c"], None),                # unknown token
])
def test_launcher_parse(argv, expected):
    assert launcher._parse(argv) == expected


def test_guard_command_cannot_add_launcher_options():
    # Everything after the first "--" is the guard command, even launcher-like tokens.
    got = launcher._parse(["--policy-json", "J", "--", "--receipt-dir", "/evil", "--", "x"])
    assert got == ("J", {}, ["--receipt-dir", "/evil", "--", "x"])


def test_receipt_dir_inside_a_bind_source_is_refused():
    opts = launcher._rewrite_sources_to_real(good_argv())
    with pytest.raises(launcher.LaunchRefused):
        launcher.check_receipt_dir("/var/tmp/cwork/C01-tmp/redrabbit-wt-abc/rr-receipt-x", opts)
    with pytest.raises(launcher.LaunchRefused):
        launcher.check_receipt_dir("/usr/rr-receipt-x", opts)                   # under /usr
    assert launcher.check_receipt_dir("/var/tmp/cwork/C01-home/rr-receipts/x", opts) is None
    assert launcher.check_receipt_dir("/var/tmp/cwork/C01-tmp/rr-receipt-x", opts) is None


# ------------------------------------------------------------------ status-stream parse


def test_parse_status_requires_startup_and_one_terminal():
    raw = b'{ "child-pid": 7, "mnt-namespace": 1 }\n{ "exit-code": 125 }\n'
    assert launcher._parse_status(raw) == (True, 125)


def test_parse_status_accepts_multiline_json_documents():
    raw = b'\n{\n "child-pid": 7,\n "mnt-namespace": 4026532459\n}\n{\n "exit-code": 125\n}\n'
    assert launcher._parse_status(raw) == (True, 125)


@pytest.mark.parametrize("raw", [
    b'{"exit-code": 0}\n{"child-pid": 7}\n',
    b'{"child-pid": 7, "exit-code": 0}\n',
    b'{"child-pid": 7, "unknown": 1}\n{"exit-code": 0}\n',
    b'{"child-pid": 7}\n{"exit-code": 0, "unknown": 1}\n',
    b'{"child-pid": 7}\n{}\n{"exit-code": 0}\n',
    b'{"child-pid": 7}\n{"exit-code": 0}\n{}\n',
    b'{"child-pid": 7, "child-pid": 8}\n{"exit-code": 0}\n',
    b'{"child-pid": 7}\n{"exit-code": 1, "exit-code": 0}\n',
    b'{"child-pid": true}\n{"exit-code": 0}\n',
    b'{"child-pid": "7"}\n{"exit-code": 0}\n',
    b'{"child-pid": 0}\n{"exit-code": 0}\n',
    b'{"child-pid": -1}\n{"exit-code": 0}\n',
    b'{"child-pid": 2147483648}\n{"exit-code": 0}\n',
    b'{"child-pid": 7, "mnt-namespace": false}\n{"exit-code": 0}\n',
    b'{"child-pid": 7, "mnt-namespace": 0}\n{"exit-code": 0}\n',
    b'{"child-pid": 7}\n{"exit-code": -1}\n',
    b'{"child-pid": 7}\n{"exit-code": 256}\n',
    b'{"child-pid": 7}\n{"exit-code": 0}\ntrailing',
    b'{"child-pid": 7}\n{"exit-code": 0}\n\xff',
])
def test_parse_status_rejects_untrusted_schema_and_order(raw):
    with pytest.raises(launcher._StatusError):
        launcher._parse_status(raw)


@pytest.mark.parametrize("raw", [
    b'{"child-pid": 7}\n',                                       # missing terminal (bad exec)
    b'{"exit-code": 0}\n',                                       # no startup
    b'{"child-pid": 7}\n{"exit-code": 0}\n{"exit-code": 1}\n',   # two terminals
    b'{"child-pid": 7}\n{"child-pid": 8}\n{"exit-code": 0}\n',   # two startups
    b'{"child-pid": 7}\n{"exit-code": "x"}\n',                   # non-integer exit
    b'not json\n',                                              # malformed line
    b'[]\n',                                                    # not an object
    b'',                                                        # empty stream
])
def test_parse_status_rejects_bad_streams(raw):
    with pytest.raises(launcher._StatusError):
        launcher._parse_status(raw)


@pytest.mark.parametrize("fault", ["read-error", "malformed", "overflow"])
def test_status_channel_failure_never_confirms_execution(tmp_path, monkeypatch, fault):
    raw = b'{"child-pid": 7}\n{"exit-code": 0}\n'
    if fault == "malformed":
        raw += b'garbage'
    elif fault == "overflow":
        raw += b' ' * launcher._STATUS_LIMIT
    blocks = iter([raw, OSError("status pipe failed") if fault == "read-error" else b''])

    def read(fd, size):
        block = next(blocks)
        if isinstance(block, OSError):
            raise block
        return block

    directory = receipt.new_receipt_dir(tmp_path / "receipts")
    rec = launcher._Receipt(str(directory), "nonce", "digest", "call")
    with monkeypatch.context() as mp:
        mp.setattr(launcher.subprocess, "Popen", lambda *a, **kw: types.SimpleNamespace(wait=lambda: 0))
        mp.setattr(launcher.os, "read", read)
        rc = launcher.supervise("bwrap", ["bwrap", "--", "true"], [], {}, rec)
    assert rc == launcher.LAUNCHER_FAILURE
    assert receipt.read_completed(directory, "nonce", "digest", "call") is None


# ------------------------------------------------------------------ fail-closed entry


def test_fd_option_map_has_no_fallback_for_unsupported_binds():
    # Only --bind and --ro-bind have a file-descriptor form; anything else fails closed.
    assert set(launcher._FD_OPTION) == {"--bind", "--ro-bind"}
    with pytest.raises(launcher.LaunchRefused):
        launcher._to_fd_binds(["--dev-bind", "/dev/x", "/dev/x", "--", "true"], {})


@pytest.mark.parametrize("argv", [
    [],                                        # no args
    ["--policy-json", "{}"],                   # no command separator
    ["--policy-json", "{}", "--"],             # empty command
    ["--policy-json", "not-json", "--", "true"],   # unparseable policy
])
def test_main_fails_closed(argv):
    assert launcher.main(argv) == launcher.LAUNCHER_FAILURE


def test_main_refuses_off_linux(monkeypatch):
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    p = make_policy()
    assert launcher.main(["--policy-json", p.to_json(), "--", "true"]) == launcher.LAUNCHER_FAILURE


# ------------------------------------------------------------------ environment (Requirement 8.6)


def test_path_valued_environment_is_confined():
    pol = make_policy()
    inside = pol.scratch_roots[0] + "/pip.conf"
    base = {"GIT_DIR": "/home/drill/secret/.git", "GIT_CEILING_DIRECTORIES": "/home/drill",
            "PWD": "/home/drill/x", "GIT_CONFIG_GLOBAL": "/home/drill/.gitconfig",
            "GIT_CONFIG_SYSTEM": inside, "GIT_ASKPASS": "/usr/bin/askpass", "LANG": "C.UTF-8"}
    env = launcher.build_sandbox_env(base, pol)
    for name in ("GIT_DIR", "GIT_CEILING_DIRECTORIES", "PWD", "GIT_ASKPASS"):
        assert name not in env, name
    assert env["GIT_CONFIG_GLOBAL"] in (os.devnull, "/dev/null")
    assert env["LANG"] == "C.UTF-8"
    assert launcher.build_sandbox_env({"GIT_DIR": inside}, pol)["GIT_DIR"] == inside
    assert launcher.build_sandbox_env({"GIT_DIR": "/dev/null"}, pol)["GIT_DIR"] == "/dev/null"


def test_startup_file_variables_are_dropped():
    base = {"BASH_ENV": "x", "ENV": "x", "PYTHONSTARTUP": "x", "LD_PRELOAD": "x",
            "LD_LIBRARY_PATH": "x", "LD_AUDIT": "x", "PERL5OPT": "x", "RUBYOPT": "x",
            "NODE_OPTIONS": "x", "SSH_AUTH_SOCK": "x", "DBUS_SESSION_BUS_ADDRESS": "x",
            "XDG_RUNTIME_DIR": "x", "WAYLAND_DISPLAY": "x", "DISPLAY": ":0", "GPG_AGENT_INFO": "x",
            "DOCKER_HOST": "x", "CONTAINER_HOST": "x", "A_SOCK": "x", "A_SOCKET": "x",
            "A_ADDRESS": "x", "A_FILE": "x", "A_FILE_PATH": "x", "SECRET_TOKEN": "x"}
    env = launcher.build_sandbox_env(base, make_policy())
    assert not set(base) & set(env)
    assert launcher.GUARD_ENV_KEEP == launcher.receivers.GUARD_ENV_KEEP


def test_special_file_binds_refused(tmp_path):
    if sys.platform != "linux":
        pytest.skip("a FIFO and a socket need Linux")
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    import socket as socket_mod
    import tempfile
    with tempfile.TemporaryDirectory(prefix="rrsock-", dir="/tmp") as short_dir:
        sock_path = Path(short_dir) / "sock"
        with socket_mod.socket(socket_mod.AF_UNIX) as server:
            server.bind(str(sock_path))
            for path, word in ((fifo, "FIFO"), (sock_path, "socket")):
                reason = sandbox.check_argv(
                    sandbox.parse_bwrap(["--unshare-all", "--tmpfs", "/tmp", "--ro-bind", str(path),
                                         "/x", "--", "true"]), "/w/lab", [], "/var/tmp", {}, {})
                assert reason and word in reason
            with pytest.raises(launcher.LaunchRefused):
                info = os.stat(fifo)
                launcher._pin_fd(str(fifo), (info.st_dev, info.st_ino))


def test_pin_identity_mismatch_refuses(tmp_path):
    if sys.platform != "linux":
        pytest.skip("the pin walk needs Linux")
    target = tmp_path / "dir"
    target.mkdir()
    real = os.stat(target)
    with pytest.raises(launcher.LaunchRefused, match="not the object that was checked"):
        launcher._pin_fd(str(target), (real.st_dev, real.st_ino + 1))
    fd = launcher._pin_fd(str(target), (real.st_dev, real.st_ino))
    os.close(fd)


def test_bind_swap_between_validation_and_pin_is_refused(tmp_path, monkeypatch):
    if sys.platform != "linux":
        pytest.skip("the pin walk needs Linux")
    work = tmp_path / "work"
    target = work / "scratch"
    target.mkdir(parents=True)
    replacement = work / "replacement"
    replacement.mkdir()
    original = work / "original"
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(work), scratch_roots=(str(target),),
        protected=(), ancestor_only=(), host_tmp="/other-host-tmp", home=str(work / "home"),
        import_root=str(work / "imports"))
    validate = launcher._validate

    def validate_then_swap(options, current_policy, **kwargs):
        validate(options, current_policy, **kwargs)
        target.rename(original)
        replacement.rename(target)

    monkeypatch.setattr(launcher, "_validate", validate_then_swap)
    def build(cwd, command):
        return ["bwrap", "--unshare-all", "--tmpfs", "/tmp", "--bind", str(target),
                "/scratch", "--", *command]

    try:
        _, fds, _ = launcher.build_launch(pol, ["true"], str(target), build=build)
    except launcher.LaunchRefused as error:
        assert "not the object that was checked" in str(error)
    else:
        for fd in fds:
            os.close(fd)
        pytest.fail("a bind source replaced after validation was pinned")


def test_policy_paths_must_be_canonical_on_the_host(tmp_path):
    if sys.platform != "linux":
        pytest.skip("realpath resolution is judged on Linux")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    os.symlink(real, link)
    pol = policy.LaunchPolicy(
        version=2, label="C01", work=str(tmp_path / "work"),
        scratch_roots=(str(tmp_path / "work" / "C01-tmp"),), protected=(str(link),),
        ancestor_only=(), host_tmp=str(real), home=str(real), import_root=str(real))
    with pytest.raises(launcher.LaunchRefused, match="not canonical"):
        launcher.check_policy_canonical(pol)
    ok = policy.LaunchPolicy(
        version=2, label="C01", work=str(real / "work"), scratch_roots=(str(real / "work" / "a"),),
        protected=(str(real),), ancestor_only=(), host_tmp=str(real), home=str(real),
        import_root=str(real))
    launcher.check_policy_canonical(ok)


def test_print_policy_prints_the_policy_and_starts_nothing(capsys):
    assert launcher.main(["--print-policy"]) == 0
    printed = capsys.readouterr().out
    assert printed == launcher.landlock.policy_text() and "required" in printed
    assert launcher.main(["--print-policy", "extra"]) == launcher.LAUNCHER_FAILURE


# ------------------------------------------------------------------ the supervisor (fake spawn)

linux_supervisor = pytest.mark.skipif(sys.platform != "linux", reason="the supervisor runs on Linux")
STARTUP = b'{"child-pid": 5}\n'


class _Proc:
    def __init__(self, rc):
        self.returncode = rc
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True


def _frames(run_id, *, kinds=("hello", "fds", "landlock", "seccomp", "started", "output", "exit", "end"),
            exit_code=0, step="seccomp",
            reason="x", payload=b"out"):
    import base64

    out, n = b"", 0
    for kind in kinds:
        if kind == "hello":
            out += bridge.encode(n, "hello", run=run_id, pid=3)
        elif kind == "fds":
            out += bridge.encode(n, "fds", open=[], closed=[])
        elif kind == "landlock":
            have = landlock.features(3).all
            missing = landlock.ordered(landlock.features(landlock.MAX_ABI).all - have)
            out += bridge.encode(n, "landlock", mode="required", abi=3,
                                 handled=landlock.ordered(have), applied=["/tmp", "/usr", "/w"],
                                 not_supported=missing,
                                 covered_by={name: landlock.COVERED_BY[name] for name in missing
                                             if name in landlock.COVERED_BY})
        elif kind == "seccomp":
            arch = seccomp.current_arch()
            out += bridge.encode(n, "seccomp", arch=arch, denied=list(seccomp.denied_for_arch(arch)),
                                 clone3="ENOSYS")
        elif kind == "started":
            out += bridge.encode(n, "started", argv0="guard")
        elif kind == "refused":
            out += bridge.encode(n, "refused", step=step, reason=reason)
        elif kind == "output":
            out += bridge.encode(n, "output", stream="stdout", b64=base64.b64encode(payload).decode(),
                                 truncated=False)
        elif kind == "exit":
            out += bridge.encode(n, "exit", code=exit_code, signal=None)
        elif kind == "end":
            out += bridge.encode(n, "end", records=n)
        n += 1
    return out


class _Harness:
    def __init__(self, tmp_path, frames=None, status_exit=0, rc=0, raw=None, stdin=b""):
        self.seen: dict = {}
        self.frames, self.status_exit, self.rc, self.raw = frames or _frames, status_exit, rc, raw
        self.stdin = io.BytesIO(stdin)
        self.out, self.err = io.BytesIO(), io.BytesIO()
        self.dir = receipt.new_receipt_dir(tmp_path / "rec")
        self.rec = launcher._Receipt(str(self.dir), "nonce", "digest", "ident")
        self.spawned = False

    def builder(self, pol, guest, cwd, data_fds, mode):
        argv = ["bwrap", *supervisor.data_bind_options(data_fds), "--", *guest]
        options = ["--ro-bind", "/usr", "/usr", "--bind", "/w", "/w", "--"]
        return supervisor.Built(argv=argv, options=options, fds=[], env={"PATH": "/usr/bin"})

    def spawn(self, argv, env=None, pass_fds=(), close_fds=True, stdin=None, stdout=None, stderr=None):
        self.spawned = True
        self.seen.update(argv=argv, pass_fds=tuple(pass_fds), stderr=stderr, close_fds=close_fds)
        bridge_fd = int(argv[argv.index("--bridge-fd") + 1])
        status_fd = int(argv[argv.index("--json-status-fd") + 1])
        run_fd = int(argv[argv.index("/.rr/run") - 1])
        run_id = os.pread(run_fd, 32, 0).decode("ascii")
        os.write(bridge_fd, self.raw if self.raw is not None else self.frames(run_id))
        os.write(status_fd, STARTUP + b'{"exit-code": %d}\n' % self.status_exit)
        return _Proc(self.rc)

    def run(self, **kw):
        pol = types.SimpleNamespace(landlock="required")
        return supervisor.run(pol, ["guard"], "/w", self.rec, builder=self.builder, spawn=self.spawn,
                              stdin=self.stdin, stdout=self.out, stderr=self.err, **kw)

    def completed(self):
        return receipt.read_completed(self.dir, "nonce", "digest", "ident", require_bridge=True)

    def failure(self):
        return receipt.read_failed_reason(self.dir, "nonce", "digest", "ident")


@linux_supervisor
def test_pass_fds_are_exactly_the_expected_set(tmp_path):
    h = _Harness(tmp_path)
    assert h.run() == 0
    argv = h.seen["argv"]
    data = {int(argv[i + 1]) for i, tok in enumerate(argv) if tok == "--ro-bind-data"}
    bridge_fd = int(argv[argv.index("--bridge-fd") + 1])
    status_fd = int(argv[argv.index("--json-status-fd") + 1])
    assert len(data) == 8  # four modules, the payload, the run id, the rules and the environment
    assert set(h.seen["pass_fds"]) == data | {bridge_fd, status_fd}
    assert h.seen["close_fds"] is True and len(h.seen["pass_fds"]) == len(set(h.seen["pass_fds"]))
    assert h.out.getvalue() == b"out"
    got = h.completed()
    assert got is not None and got.terminal_exit == 0 and len(got.bridge_sha256) == 64


@linux_supervisor
def test_refused_bridge_publishes_no_completion(tmp_path):
    def forged(run_id):  # a second hello is out of order
        return _frames(run_id, kinds=("hello", "hello", "end"))

    h = _Harness(tmp_path, frames=forged)
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert h.completed() is None and h.failure() == "bridge refused: order"
    assert h.out.getvalue() == b""


@linux_supervisor
def test_oversized_payload_refuses(tmp_path):
    h = _Harness(tmp_path, stdin=b"x" * (supervisor.MAX_PAYLOAD_BYTES + 1))
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert not h.spawned and h.failure() == "payload over the size cap"
    ok = _Harness(tmp_path / "ok", stdin=b"x" * supervisor.MAX_PAYLOAD_BYTES)
    assert ok.run() == 0


@linux_supervisor
def test_module_digest_mismatch_refuses(tmp_path):
    h = _Harness(tmp_path)
    wrong = dict(supervisor.load_digests(), **{"guest.py": "0" * 64})
    assert h.run(digests=wrong) == launcher.LAUNCHER_FAILURE
    assert not h.spawned and h.failure() == "module digest mismatch"
    assert supervisor.module_digests() == supervisor.load_digests()  # digests.json is current


@linux_supervisor
def test_exit_record_must_equal_the_status_exit(tmp_path):
    h = _Harness(tmp_path, frames=lambda r: _frames(r, exit_code=3), status_exit=4, rc=4)
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert h.completed() is None and h.failure() == "exit record differs from the status exit"
    same = _Harness(tmp_path / "same", frames=lambda r: _frames(r, exit_code=4), status_exit=4, rc=4)
    assert same.run() == 4 and same.completed().terminal_exit == 4


@linux_supervisor
def test_status_exit_must_equal_the_return_code(tmp_path):
    h = _Harness(tmp_path, status_exit=0, rc=1)
    assert h.run() == launcher.LAUNCHER_FAILURE and h.completed() is None


@linux_supervisor
def test_refused_record_is_did_not_run(tmp_path):
    h = _Harness(tmp_path, frames=lambda r: _frames(r, kinds=("hello", "refused", "end"), step="seccomp"),
                 status_exit=125, rc=125)
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert h.failure() == "isolation step refused: seccomp" and h.completed() is None
    landlock_refusal = _Harness(
        tmp_path / "l", frames=lambda r: _frames(r, kinds=("hello", "refused", "end"), step="landlock",
                                                 reason="landlock required but unavailable"),
        status_exit=125, rc=125)
    assert landlock_refusal.run() == launcher.LAUNCHER_FAILURE
    assert landlock_refusal.failure() == "landlock required but unavailable"


def _engine_receipt(tmp_path, monkeypatch):
    """The Engine's completion receipt request, as the hook gates set it (Requirement 19.7)."""
    from redrabbit.launchreceipt import LaunchReceipt

    folder = tmp_path / "engine-receipt"
    folder.mkdir(parents=True)
    expected = LaunchReceipt(folder)
    for name, value in expected.env().items():
        monkeypatch.setenv(name, value)
    return expected


@linux_supervisor
@pytest.mark.parametrize("code", [0, 2, 125])
def test_a_judged_run_writes_the_engine_receipt_with_the_guard_exit(tmp_path, monkeypatch, code):
    expected = _engine_receipt(tmp_path, monkeypatch)
    h = _Harness(tmp_path, frames=lambda r: _frames(r, exit_code=code), status_exit=code, rc=code)
    assert h.run() == code
    assert expected.confirms(code) and not expected.confirms(code + 1)
    assert isolate.LAUNCH_RECEIPT_ENV not in os.environ and isolate.LAUNCH_NONCE_ENV not in os.environ


@linux_supervisor
def test_a_refused_run_writes_no_engine_receipt(tmp_path, monkeypatch):
    expected = _engine_receipt(tmp_path, monkeypatch)
    h = _Harness(tmp_path, frames=lambda r: _frames(r, kinds=("hello", "refused", "end"), step="seccomp"),
                 status_exit=125, rc=125)
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert not expected.path.exists() and not expected.confirms(125)
    expected = _engine_receipt(tmp_path / "status", monkeypatch)
    differs = _Harness(tmp_path / "status", status_exit=0, rc=1)
    assert differs.run() == launcher.LAUNCHER_FAILURE and not expected.path.exists()


@linux_supervisor
def test_a_completion_the_receipt_refuses_writes_no_engine_receipt_for_any_exit(tmp_path, monkeypatch):
    """A completion that is not accepted returns ``LAUNCHER_FAILURE`` and never the Engine receipt.

    The Engine reads a receipt as proof that the guard ran to its end. Writing it for the
    launcher's own 125 would make hook replay read ESCAPED and the git-hook gate CAUGHT.
    """
    expected = _engine_receipt(tmp_path, monkeypatch)
    written = []
    real_write = isolate.write_launch_receipt
    monkeypatch.setattr(isolate, "write_launch_receipt",
                        lambda request, code: (written.append(code), real_write(request, code))[1])
    h = _Harness(tmp_path, frames=lambda r: _frames(r, exit_code=0), status_exit=0, rc=0)
    h.rec = types.SimpleNamespace(completed=lambda terminal, digest: False,
                                  failed=lambda *args: None)
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert written == [] and not expected.path.exists()
    assert not any(expected.confirms(code) for code in range(256))
    assert isolate.LAUNCH_RECEIPT_ENV not in os.environ and isolate.LAUNCH_NONCE_ENV not in os.environ


def test_the_launcher_receipt_helpers_match_the_engine_protocol(tmp_path):
    from redrabbit import launchreceipt

    assert (isolate.LAUNCH_RECEIPT_ENV, isolate.LAUNCH_NONCE_ENV) == (
        launchreceipt.RECEIPT_ENV, launchreceipt.NONCE_ENV)
    expected = launchreceipt.LaunchReceipt(tmp_path)
    env = {"KEEP": "1", **expected.env()}
    request = isolate.take_launch_receipt(env)
    assert env == {"KEEP": "1"} and request == (str(expected.path), expected.nonce)
    assert isolate.take_launch_receipt({}) is None
    isolate.write_launch_receipt(None, 0)
    isolate.write_launch_receipt((str(expected.path), "not-hex"), 0)
    isolate.write_launch_receipt(request, -9)
    assert not expected.path.exists()
    isolate.write_launch_receipt(request, 3)
    assert expected.confirms(3) and not expected.confirms(0)


@linux_supervisor
def test_missing_started_is_did_not_run(tmp_path):
    # started but no exit record: a valid stream, but the run cannot be judged
    h = _Harness(tmp_path, frames=lambda r: _frames(
        r, kinds=("hello", "fds", "landlock", "seccomp", "started", "end")))
    assert h.run() == launcher.LAUNCHER_FAILURE and h.failure() == "bridge incomplete"
    # an end straight after hello breaks the order of the records
    early = _Harness(tmp_path / "early", frames=lambda r: _frames(r, kinds=("hello", "end")))
    assert early.run() == launcher.LAUNCHER_FAILURE and early.failure() == "bridge refused: order"
    cut = _Harness(tmp_path / "cut", frames=lambda r: _frames(
        r, kinds=("hello", "fds", "landlock", "seccomp", "started")))
    assert cut.run() == launcher.LAUNCHER_FAILURE and cut.failure() == "bridge incomplete"
    empty = _Harness(tmp_path / "empty", raw=b"")
    assert empty.run() == launcher.LAUNCHER_FAILURE and empty.failure() == "bridge incomplete"


@linux_supervisor
def test_hello_run_id_must_match_in_the_supervisor(tmp_path):
    h = _Harness(tmp_path, frames=lambda r: _frames("f" * 32))
    assert h.run() == launcher.LAUNCHER_FAILURE and h.failure() == "bridge refused: run id"


@linux_supervisor
def test_bridge_over_the_size_cap_kills_the_sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(supervisor, "MAX_BRIDGE_BYTES", 64)
    killed = []

    class Killable(_Proc):
        def kill(self):
            killed.append(True)

    h = _Harness(tmp_path)
    original = h.spawn
    h.spawn = lambda *a, **k: (original(*a, **k), Killable(0))[1]
    assert h.run() == launcher.LAUNCHER_FAILURE
    assert killed and h.failure() == "bridge over the size cap"
