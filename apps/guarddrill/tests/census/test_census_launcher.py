"""Unit tests for the Census launch policy and the policy-aware launcher (pure part).

These run on any host: they exercise the policy schema, the argument-list rewrite, the
shared allowlist validation against a frozen policy, the sandbox environment rebuild and
the launcher's fail-closed entry. They start no process and need no ``bwrap``; the real
containment proof lives in ``test_census_launch_real.py`` (Linux only) and in the driver's
WSL run. ``Path.home`` is pinned to a POSIX path so the policy, which targets Linux, is
built from POSIX roots on Windows too (the existing boundary tests do the same).
"""

from __future__ import annotations

import types
from pathlib import Path, PurePosixPath

import pytest

from guarddrill import isolate
from guarddrill.census import launcher, policy, receipt, sandbox

WORK = PurePosixPath("/var/tmp/cwork")
OUT = PurePosixPath("/var/tmp/cprivate")
REPO = PurePosixPath("/srv/red-rabbit")
IMPORT_ROOT = "/srv/red-rabbit/apps/guarddrill"
ENVIRON = {"HOME": "/home/arsandbox", "TMPDIR": "/hosttmp"}
HOST_TMP = "/hosttmp"


@pytest.fixture(autouse=True)
def posix_home(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("/home/arsandbox")))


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
    assert "/home/arsandbox" in p.protected and str(REPO) in p.protected and str(OUT) in p.protected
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
    lambda d: d.update(version=2),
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
    ("/home/arsandbox", "protected location"),          # a home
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
    work = PurePosixPath("/run")
    pol = policy.build_policy("C01", work, OUT, REPO, dict(ENVIRON),
                              host_tmp=HOST_TMP, import_root=IMPORT_ROOT)
    for source in ("/run", "/run/C01-clone", "/run/C02-tmp"):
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
    # Work_Folder under the home: /home/arsandbox is an ancestor AND a home (dual role).
    work = PurePosixPath("/home/arsandbox/w")
    pol = make_policy("C01", work=work, environ={"HOME": "/home/arsandbox"})
    argv = launcher._rewrite_sources_to_real(
        with_bind(good_argv(work=work), "--ro-bind", "/home/arsandbox"))
    with pytest.raises(launcher.LaunchRefused) as exc:
        launcher._validate(argv, pol)
    assert "protected location /home/arsandbox" in str(exc.value)
    assert "/home/arsandbox" not in pol.ancestor_only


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
    assert env["TMPDIR"] == "/tmp" and env["GIT_ASKPASS"] == "/a"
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
        launcher._to_fd_binds(["--dev-bind", "/dev/x", "/dev/x", "--", "true"])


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
