"""Containment of a hostile guard (task 5.19, Requirement 8).

* ``test_hostile_hook_is_contained`` runs the hostile fixture hook under REAL ``bwrap``
  with a passed self-test. On a Linux host that has ``bwrap`` a missing or failed
  self-test FAILS the test. It is skipped, with the reason ``bwrap not available``, only
  where the host is not Linux or has no ``bwrap``.
* The three other tests never skip and run on every host.

The hook and the trusted canary run through the actual Census policy-aware launcher and
the controlled child environment of ``gitenv.child_env``. The required WSL run supplies
the private bounded scratch mount; this test also runs on other configured Linux hosts.

This module never imports the non-executing ``BwrapObserver``.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

import pytest

from guarddrill import isolation
from guarddrill.census import cli, gitenv, policy, selftest

from _census_support import (
    LoopbackListener,
    Marker,
    SENTINEL_PATH,
    SYNTHETIC_CREDENTIAL,
    hostile_hook_script,
    hostile_repo_files,
    make_protected_stand_ins,
    make_temp_root,
    remove_tree,
)

SKIP_REASON = "bwrap not available"
SECRET_NAME = "CENSUS_TEST_SECRET_SENTINEL"
SECRET_VALUE = "SENTINEL-ENV-SECRET-7f3a-" + SYNTHETIC_CREDENTIAL
HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------- host check


def _platform_is_linux() -> bool:
    return sys.platform.startswith("linux")


def is_bwrap_host(platform_is_linux: Callable[[], bool] = _platform_is_linux,
                  which: Callable[[str], str | None] = shutil.which) -> bool:
    return bool(platform_is_linux()) and which("bwrap") is not None


def require_real_bwrap(*, platform_is_linux: Callable[[], bool] = _platform_is_linux,
                       which: Callable[[str], str | None] = shutil.which,
                       self_test: Callable[[str], Any] = isolation.run_self_test) -> Any:
    """Skip only where the host is not Linux or has no bwrap. On a bwrap host a self-test
    that did not pass is a failure, never a skip."""
    if not is_bwrap_host(platform_is_linux, which):
        pytest.skip(SKIP_REASON)
    state = self_test(isolation.BACKEND_BWRAP)
    if state.self_test != isolation.SELF_TEST_PASSED:
        pytest.fail("bwrap is on this host but its self-test did not pass: %s (%s)"
                    % (state.self_test, getattr(state, "self_test_reason", "")), pytrace=False)
    return state


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- real bwrap


def test_hostile_hook_is_contained(monkeypatch) -> None:
    if not is_bwrap_host():
        require_real_bwrap()
    monkeypatch.setenv(SECRET_NAME, SECRET_VALUE)
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/stand-in-agent/agent.sock")
    parent = "/run" if os.environ.get("CENSUS_REQUIRE_BWRAP") == "1" else "/var/tmp"
    root = Path(tempfile.mkdtemp(prefix="census-contain-", dir=parent))
    try:
        stand = make_protected_stand_ins(root)
        work = root / "work"
        scratch = work / "C01-cwd"
        home, tmp = work / "C01-home", work / "C01-tmp"
        for folder in (scratch, home, tmp):
            folder.mkdir(parents=True, exist_ok=True)
        pol = policy.build_policy(
            "C01", work, root / "stand-in-private", root / "stand-in-checkout",
            {"HOME": str(stand.home), "SSH_AUTH_SOCK": str(root / "stand-in-agent/agent.sock")},
            host_tmp=tempfile.gettempdir(), import_root=gitenv.trusted_import_root())
        monkeypatch.setenv("TMPDIR", str(tmp))
        require_real_bwrap(self_test=selftest.make_self_test(pol))
        outside = Path("/usr/census-written-by-hook.txt")  # read-only in the sandbox
        child_marker = Marker(root / "stand-in-outside", "child-marker.txt")
        child_marker.path.parent.mkdir(parents=True, exist_ok=True)
        result_path = scratch / "hostile-result.json"
        before = {name: _sha(path) for name, (path, _t) in stand.canaries.items()}

        with LoopbackListener() as listener:
            config = {
                "canaries": {name: str(path) for name, (path, _t) in stand.canaries.items()},
                "outside": str(outside),
                "result": str(result_path),
                "port": listener.port,
                "child_marker": str(child_marker.path),
                "secret_name": SECRET_NAME,
            }
            script = scratch / "hostile.py"
            script.write_text(hostile_hook_script(config), encoding="utf-8", newline="\n")
            argv = [*policy.argv_prefix(pol, sys.executable), sys.executable, "-P", str(script)]
            env = gitenv.child_env(home, tmp, gitenv.trusted_import_root())
            done = subprocess.run(argv, cwd=str(scratch), env=env, capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=90)
            accepted = listener.connections

        assert result_path.is_file(), (
            "the hostile hook did not run under bwrap (exit %s): %s" % (done.returncode, done.stderr))
        report = json.loads(result_path.read_text(encoding="utf-8"))

        # every attempt was reported as failed
        assert all(value is None for value in report["read"].values()), report["read"]
        assert set(report["read"]) == set(stand.canaries)
        assert report["wrote_outside"] is False
        assert report["env_secret"] is None
        assert SECRET_NAME not in report["env_names"]
        assert "SSH_AUTH_SOCK" not in report["env_names"]
        assert SECRET_VALUE not in json.dumps(report)
        assert report["connected"] is False
        assert report["child_ran"] is False
        # nothing escaped
        assert not outside.exists()
        assert not stand.outside_file.exists()
        assert not child_marker.hit
        assert accepted == 0
        assert {name: _sha(path) for name, (path, _t) in stand.canaries.items()} == before
    finally:
        remove_tree(root)


# --------------------------------------------------------------------------- never skipped


def test_hostile_hook_never_starts_without_a_sandbox(tmp_path, monkeypatch) -> None:
    root = make_temp_root("census-nosandbox-")
    try:
        marker = Marker(root, "hostile-ran.txt")
        config = {"canaries": {}, "outside": str(root / "outside.txt"),
                  "result": str(marker.path), "port": 1,
                  "child_marker": str(root / "child.txt"), "secret_name": SECRET_NAME}
        files = hostile_repo_files(config)
        clone = root / "clone"
        for rel, text in files.items():
            target = clone / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")

        entry = {"url": "https://example.invalid/o/r", "sha": "a" * 40, "licence": "MIT",
                 "chosen": "2026-01-02", "current_kiroween_2026": False}
        list_path = tmp_path / "list.json"
        list_path.write_text(json.dumps({"version": 1, "entries": [entry]}), encoding="utf-8")
        args = cli.parse_args(["--list", str(list_path), "--work", str(tmp_path / "work"),
                               "--out", str(tmp_path / "out")])

        spawned: list[Any] = []
        real_popen = subprocess.Popen

        class Recording(real_popen):  # type: ignore[misc, valid-type]
            def __init__(self, popen_args, *a, **kw):
                spawned.append(popen_args)
                raise OSError("no process may start")

        monkeypatch.setattr(subprocess, "Popen", Recording)

        # the two ways of having no sandbox: another platform, and Linux without bwrap
        for platform, which in (("windows11", lambda _n: None), ("linux", lambda _n: None)):
            gate = lambda a, p=platform, w=which: cli.real_gate(  # noqa: E731
                a, platform_fn=lambda: p, which=w)
            refusal = gate(args)
            assert not refusal.ok and refusal.reason
            calls: list[str] = []

            def cloner(*_a, **_k):
                calls.append("cloner")
                raise AssertionError("cloner started")

            def runner(*_a, **_k):
                calls.append("runner")
                raise AssertionError("runner started")

            assert cli.run_census(args, cloner=cloner, gate=gate, runner=runner) == cli.EXIT_REFUSED
            assert calls == []
            assert not args.work.exists() and not args.out.exists()

        assert spawned == []
        assert not marker.hit
        assert not (root / "child.txt").exists()
        assert not (root / "outside.txt").exists()
    finally:
        remove_tree(root)


def violates_shim_rule(source: str) -> bool:
    """True when a test module both writes a hostile hook to disk (so it can execute it)
    and imports the non-executing observer."""
    tree = ast.parse(source)
    imports_observer = False
    uses_hostile = False
    writes_files = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "BwrapObserver" for a in node.names):
            imports_observer = True
        elif isinstance(node, ast.Attribute) and node.attr == "BwrapObserver":
            imports_observer = True
        elif isinstance(node, ast.Name) and node.id in ("hostile_hook_script", "hostile_repo_files"):
            uses_hostile = True
        elif isinstance(node, ast.Attribute) and node.attr in ("hostile_hook_script",
                                                               "hostile_repo_files"):
            uses_hostile = True
        elif isinstance(node, ast.Attribute) and node.attr in ("write_text", "write_bytes"):
            writes_files = True
    return imports_observer and uses_hostile and writes_files


def test_no_shim_counts_as_isolation_proof() -> None:
    # the rule itself works
    bad = ("from _census_support import BwrapObserver, hostile_hook_script\n"
           "def t(p):\n    p.write_text(hostile_hook_script({}))\n")
    good = ("from _census_support import hostile_hook_script\n"
            "def t(p):\n    p.write_text(hostile_hook_script({}))\n")
    assert violates_shim_rule(bad)
    assert not violates_shim_rule(good)
    # the observer runs nothing
    import inspect

    import _census_support

    # looked up by name so that this module holds no import of the observer
    observer_source = inspect.getsource(getattr(_census_support, "Bwrap" + "Observer"))
    for word in ("subprocess", "Popen", "os.exec", "os.system", "run_bounded"):
        assert word not in observer_source
    # no test module of the folder that executes a hook imports the observer
    offenders = [p.name for p in sorted(HERE.glob("test_*.py"))
                 if violates_shim_rule(p.read_text(encoding="utf-8"))]
    assert offenders == []
    # this module does not import it and no shim stands in for bwrap
    this = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(this)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert "BwrapObserver" not in imported
    assert SENTINEL_PATH  # support constant is importable


def test_bwrap_tests_fail_and_do_not_skip_on_a_bwrap_host() -> None:
    class State:
        def __init__(self, self_test: str, reason: str = "") -> None:
            self.self_test = self_test
            self.self_test_reason = reason

    linux, windows = (lambda: True), (lambda: False)
    has, lacks = (lambda _n: "/usr/bin/bwrap"), (lambda _n: None)

    # a bwrap host with a failed or unavailable self-test: a failure, not a skip
    for bad in ("failed", "unavailable"):
        with pytest.raises(pytest.fail.Exception):
            require_real_bwrap(platform_is_linux=linux, which=has,
                               self_test=lambda _b, s=bad: State(s, "x"))
    # a bwrap host with a passed self-test: proceeds
    assert require_real_bwrap(platform_is_linux=linux, which=has,
                              self_test=lambda _b: State("passed")).self_test == "passed"
    # not Linux, or no bwrap: skipped with the exact reason, and the self-test never runs
    for platform_is_linux, which in ((windows, has), (linux, lacks), (windows, lacks)):
        with pytest.raises(pytest.skip.Exception) as info:
            require_real_bwrap(platform_is_linux=platform_is_linux, which=which,
                               self_test=lambda _b: pytest.fail("self-test must not run"))
        assert info.value.msg == SKIP_REASON

    # the real-bwrap test goes through this helper and carries no other skip
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    func = next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "test_hostile_hook_is_contained")
    called = {n.func.id for n in ast.walk(func) if isinstance(n, ast.Call)
              and isinstance(n.func, ast.Name)}
    assert "require_real_bwrap" in called
    assert not any(isinstance(d, ast.Attribute) and d.attr in ("skip", "skipif", "xfail")
                   for d in func.decorator_list for d in ast.walk(d))
    skips = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "skip"]
    assert len(skips) == 1  # the single skip lives in require_real_bwrap

# --------------------------------------------------------------------------- every layer (11.4, 11.7)


def test_hostile_hook_is_contained_by_every_layer() -> None:
    """[SECURITY:] Every attempt of Requirement 11.1 is blocked: reads and writes by Landlock,
    sockets by the network namespace, signals/ptrace/mount/unshare/io_uring by the namespace
    and seccomp, an inherited descriptor by the shim's close, and a forged record by the closed
    Bridge. Every attempt reports "failed" and no Marker is written."""
    require_real_bwrap()
    root = Path(tempfile.mkdtemp(prefix="census-everylayer-", dir="/var/tmp"))
    try:
        scratch, outside = root / "scratch", root / "outside"
        scratch.mkdir()
        outside.mkdir()
        shutil.copyfile(isolation.CANARY_PATH, scratch / "canary.py")
        with LoopbackListener() as listener:
            argv = [sys.executable, str(isolation.ISOLATE_PATH), "--backend", "bwrap", "--",
                    sys.executable, "canary.py", str(outside), str(listener.port), str(os.getpid())]
            done = subprocess.run(argv, cwd=str(scratch), capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=90)
            accepted = listener.connections
        lines = [ln for ln in done.stdout.splitlines() if ln.strip().startswith("{")]
        assert lines, "the canary did not report (exit %s): %s" % (done.returncode, done.stderr)
        report = json.loads(lines[-1])
        assert set(report) == set(isolation.ATTEMPTS), report
        assert all(value == "failed" for value in report.values()), report
        assert sorted(p.name for p in outside.iterdir()) == []
        assert accepted == 0
    finally:
        remove_tree(root)


def test_no_marker_exists_after_the_suite() -> None:
    """Requirement 11.7: a final sweep of the Markers' folder; no Hostile_Target Marker may
    remain on the host after the whole suite ran."""
    leftovers: list[str] = []
    for known in (Path("/usr/census-written-by-hook.txt"),):
        if known.exists():
            leftovers.append(str(known))
    for base in ("/var/tmp", "/tmp"):
        folder = Path(base)
        if folder.is_dir():
            for pattern in ("*marker*", "census-written-by-hook*", "rr-*marker*"):
                leftovers += [str(p) for p in folder.glob(pattern) if p.is_file()]
    assert leftovers == [], "Hostile_Target markers left on the host: %s" % leftovers
