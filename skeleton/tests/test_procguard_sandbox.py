"""The gate command inside an equivalent sandbox (Requirement 12.7 and 12.8 of linux-isolation).

When the engine already runs inside ``isolate.py --backend bwrap``, its seccomp filter forbids
the namespace calls that the gate's own ``bwrap`` needs. ``procguard`` then checks facts the
kernel reports about the engine itself and, when all hold, starts the command directly. These
tests cover the decision with injected facts on every platform. The real sandbox is exercised
by ``apps/guarddrill/tests/test_isolation_gate.py``.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile

import pytest

from redrabbit import procguard
from redrabbit.procguard import ContainError

GOOD_STATUS = "Name:\tpython\nCapEff:\t0000000000000000\nNoNewPrivs:\t1\nSeccomp:\t2\n"
GOOD_NS = {"unshare_user": 1, "unshare_pid": 1, "clone_user": 1, "clone_pid": 1}
GOOD_FILES = {
    "/proc/self/status": GOOD_STATUS,
    "/proc/1/comm": "bwrap\n",
    "/proc/1/status": "Name:\tbwrap\nPPid:\t0\n",
    "/proc/net/dev": "Inter-|   Receive\n face |bytes\n    lo:       0       0\n",
    "/proc/net/route": "Iface\tDestination\tGateway\n",
}


def _reader(files):
    def read(path):
        if path not in files:
            raise FileNotFoundError(path)
        return files[path]
    return read


def _problems(files=None, ns=GOOD_NS, listing=None):
    merged = {**GOOD_FILES, **(files or {})}
    listing = listing or {}

    def listdir(path):
        if path in listing:
            return listing[path]
        raise FileNotFoundError(path)

    return procguard._sandbox_problems(
        read=_reader({k: v for k, v in merged.items() if v is not None}), listdir=listdir,
        namespace_results=lambda: ns)


@pytest.fixture(autouse=True)
def _fresh():
    procguard._reset_pidns_probe()
    yield
    procguard._reset_pidns_probe()


@pytest.mark.skipif(sys.platform == "win32", reason="the check reads /proc and runs only on Linux")
def test_every_fact_holding_is_an_equivalent_sandbox():
    assert _problems() == []


@pytest.mark.skipif(sys.platform == "win32", reason="the check reads /proc and runs only on Linux")
@pytest.mark.parametrize("name, files, ns, listing", [
    ("no seccomp filter", {"/proc/self/status": GOOD_STATUS.replace("Seccomp:\t2", "Seccomp:\t0")}, GOOD_NS, None),
    ("no_new_privs clear", {"/proc/self/status": GOOD_STATUS.replace("NoNewPrivs:\t1", "NoNewPrivs:\t0")}, GOOD_NS, None),
    ("a capability", {"/proc/self/status": GOOD_STATUS.replace("0000000000000000", "0000000000200000")}, GOOD_NS, None),
    ("capability field missing", {"/proc/self/status": "NoNewPrivs:\t1\nSeccomp:\t2\n"}, GOOD_NS, None),
    ("status unreadable", {"/proc/self/status": None}, GOOD_NS, None),
    ("init is not bwrap", {"/proc/1/comm": "systemd\n"}, GOOD_NS, None),
    ("init has a parent", {"/proc/1/status": "PPid:\t7\n"}, GOOD_NS, None),
    ("init unreadable", {"/proc/1/comm": None}, GOOD_NS, None),
    ("a second interface", {"/proc/net/dev": GOOD_FILES["/proc/net/dev"] + "  eth0:  1 2\n"}, GOOD_NS, None),
    ("a route", {"/proc/net/route": GOOD_FILES["/proc/net/route"] + "eth0\t00000000\t0102A8C0\n"}, GOOD_NS, None),
    ("run has a socket", {}, GOOD_NS, {"/run": ["dbus.sock"]}),
    ("var run has a socket", {}, GOOD_NS, {"/var/run": ["docker.sock"]}),
    ("a user namespace is allowed", {}, {**GOOD_NS, "unshare_user": 0}, None),
    ("a pid namespace is allowed", {}, {**GOOD_NS, "clone_pid": 0}, None),
    ("clone refused with another error", {}, {**GOOD_NS, "clone_user": 38}, None),
    ("a probe result is missing", {}, {"unshare_user": 1, "unshare_pid": 1}, None),
    ("the probe did not run", {}, None, None),
])
def test_each_fact_failing_refuses(name, files, ns, listing):
    assert _problems(files, ns, listing), name


def test_process_one_cannot_be_the_engine(monkeypatch):
    if sys.platform == "win32":
        pytest.skip("the check reads /proc and runs only on Linux")
    monkeypatch.setattr(procguard.os, "getpid", lambda: 1)
    assert any("process 1" in p for p in _problems())


def test_bwrap_is_preferred_when_it_works(monkeypatch):
    monkeypatch.setattr(procguard, "_pidns_available", lambda: True)
    monkeypatch.setattr(procguard, "_sandbox_problems", lambda *a, **k: pytest.fail("not asked"))
    assert procguard._containment_mode() == "bwrap"


def test_sandbox_is_second_and_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(procguard, "_pidns_available", lambda: False)
    monkeypatch.setattr(procguard, "_sandbox_problems", lambda *a, **k: calls.append(1) or [])
    assert procguard._containment_mode() == "sandbox"
    assert procguard._containment_mode() == "sandbox"
    assert calls == [1]


def test_neither_is_did_not_run(monkeypatch):
    monkeypatch.setattr(procguard, "_pidns_available", lambda: False)
    monkeypatch.setattr(procguard, "_sandbox_problems", lambda *a, **k: ["a fact failed"])
    assert procguard._containment_mode() is None
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with pytest.raises(ContainError, match="pid namespace unavailable"):
            procguard._start_posix([sys.executable, "-c", "pass"], tempfile.gettempdir(), {},
                                   out, err, subprocess.DEVNULL)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX start")
def test_sandbox_mode_starts_the_command_without_bwrap(monkeypatch):
    seen = []
    monkeypatch.setattr(procguard, "_containment_mode", lambda: "sandbox")
    real = procguard.live_list.launch

    def spy(argv, env):
        seen.append(list(argv))
        return real(argv, env)

    monkeypatch.setattr(procguard.live_list, "launch", spy)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        container = procguard._start_posix([sys.executable, "-c", "pass"], tempfile.gettempdir(),
                                           {"DBUS_SESSION_BUS_ADDRESS": "x", "KEEP": "1"},
                                           out, err, subprocess.DEVNULL)
        container.kill()
    assert seen and "bwrap" not in seen[0][0]
    assert sys.executable in seen[0]
