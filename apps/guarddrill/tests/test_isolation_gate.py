"""The gate command inside ``isolate.py --backend bwrap`` (Requirement 12.7 and 12.8 of linux-isolation).

The exhibit-self recipe runs the drill, and so ``procguard.run_contained``, inside the plain
``bwrap`` backend. The backend's seccomp filter forbids the namespace calls that the gate's own
``bwrap`` needs, so the gate runs its command directly after it has checked that the engine is
already in an equivalent sandbox. These tests run a gate-like command through the real backend
and prove both halves:

* the gate command answers (the engine is not refused with ``pid namespace unavailable``);
* a target started by the gate cannot create a user or PID namespace (``unshare``, ``clone``,
  ``clone3``), cannot mount or chroot, holds no capability and has ``NoNewPrivs``, reaches no
  network, and cannot open the socket families the filter refuses.

They fail, not skip, on a Linux host where ``bwrap`` and user namespaces work and the backend
still does not run.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from redrabbit import procguard

LINUX = sys.platform.startswith("linux")

pytestmark = pytest.mark.skipif(not LINUX or shutil.which("bwrap") is None,
                                reason="needs Linux with bwrap")

ISOLATE = Path(__file__).resolve().parents[1] / "guarddrill" / "isolate.py"
PACKAGE = Path(procguard.__file__).resolve().parent

TARGET = r'''
import ctypes, json, os, platform, socket
libc = ctypes.CDLL(None, use_errno=True)
out = {}
for line in open("/proc/self/status", encoding="utf-8"):
    key, _, value = line.partition(":")
    if key in ("NoNewPrivs", "Seccomp", "CapEff", "CapBnd"):
        out[key] = value.strip()
nr = {"x86_64": 56, "aarch64": 220}[platform.machine()]
nr3 = 435
flags = {"user": 0x10000000, "pid": 0x20000000, "net": 0x40000000, "mnt": 0x00020000,
         "ipc": 0x08000000, "uts": 0x04000000, "cgroup": 0x02000000}
for name, flag in flags.items():
    pid = os.fork()
    if pid == 0:
        os._exit(0 if libc.unshare(ctypes.c_int(flag)) == 0 else ctypes.get_errno())
    out["unshare_" + name] = os.waitpid(pid, 0)[1] >> 8
    ctypes.set_errno(0)
    child = libc.syscall(ctypes.c_long(nr), ctypes.c_ulong(flag | 17), 0, 0, 0, 0)
    if child == 0:
        os._exit(0)
    if child > 0:
        os.waitpid(child, 0)
    out["clone_" + name] = 0 if child >= 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["clone3"] = 0 if libc.syscall(ctypes.c_long(nr3), 0, 0) >= 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["mount"] = 0 if libc.mount(b"none", b"/tmp", b"tmpfs", 0, None) == 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["chroot"] = 0 if libc.chroot(b"/") == 0 else ctypes.get_errno()
try:
    os.setuid(0)
    out["setuid0"] = 0
except OSError as error:
    out["setuid0"] = error.errno
out["interfaces"] = [name for _, name in socket.if_nameindex()]
for label, address in (("external", ("93.184.216.34", 80)), ("dns", ("8.8.8.8", 53))):
    sock = socket.socket()
    sock.settimeout(3)
    try:
        sock.connect(address)
        out["connect_" + label] = 0
    except OSError as error:
        out["connect_" + label] = error.errno
    finally:
        sock.close()
for label, family in (("vsock", 40), ("packet", 17), ("alg", 38)):
    try:
        socket.socket(family, socket.SOCK_STREAM if family != 17 else socket.SOCK_RAW).close()
        out["socket_" + label] = 0
    except OSError as error:
        out["socket_" + label] = error.errno
print(json.dumps(out))
'''

CHILD_ESCAPE = r'''
import os, sys, time
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        open(sys.argv[1], "w", encoding="utf-8").write(str(os.getpid()))
        time.sleep(25)
    os._exit(0)
time.sleep(1)
'''

INNER = r'''
import json, os, signal, sys, time
sys.path.insert(0, os.path.join(os.getcwd(), "pkg"))
from redrabbit import procguard
from redrabbit.procguard import ContainError, run_contained

cwd = os.getcwd()
env = {"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
       "HOME": cwd, "PYTHONIOENCODING": "utf-8"}
report = {"mode": procguard.containment_mode(), "bwrap_probe": procguard._pidns_available()}
done = run_contained([sys.executable, "-c", "print(6 * 7)"], cwd, env, 60)
report["gate_answer"] = None if done is None else [done.returncode, done.stdout.strip()]
done = run_contained([sys.executable, "-B", "target.py"], cwd, env, 60)
report["target"] = None if done is None else [done.returncode, done.stdout.strip().splitlines()[-1:], done.stderr[-400:]]
marker = os.path.join(cwd, "grandchild.pid")
try:
    run_contained([sys.executable, "-B", "escape.py", marker], cwd, env, 60)
    report["escape"] = "no error"
except ContainError as error:
    report["escape"] = "ContainError: " + str(error)[:160]
time.sleep(0.3)
alive = False
if os.path.exists(marker):
    pid = int(open(marker, encoding="utf-8").read())
    try:
        os.kill(pid, 0)
        alive = True
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
report["grandchild_alive_after_call"] = alive
print("REPORT " + json.dumps(report))
'''


def _userns_works() -> bool:
    try:
        done = subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--", "/bin/true"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


@pytest.fixture(scope="module")
def report():
    if not _userns_works():
        pytest.skip("user namespaces do not work on this host, so the backend cannot start")
    scratch = Path(tempfile.mkdtemp(prefix="rr-gate-iso-"))
    try:
        shutil.copytree(PACKAGE, scratch / "pkg" / "redrabbit",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (scratch / "inner.py").write_text(INNER, encoding="utf-8")
        (scratch / "target.py").write_text(TARGET, encoding="utf-8")
        (scratch / "escape.py").write_text(CHILD_ESCAPE, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ISOLATE), "--backend", "bwrap", "--", sys.executable, "-B", "inner.py"],
            cwd=str(scratch), stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
            errors="replace", timeout=180, check=False)
        lines = [ln for ln in done.stdout.splitlines() if ln.startswith("REPORT ")]
        assert lines, "no report (exit %s): %s %s" % (done.returncode, done.stdout[-600:], done.stderr[-600:])
        data = json.loads(lines[-1][len("REPORT "):])
        data["target_report"] = json.loads(data["target"][1][0]) if data["target"] and data["target"][1] else None
        yield data
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_the_gate_command_answers_inside_the_backend(report):
    # The inner bwrap cannot work under the backend's filter, and the engine is not refused.
    assert report["bwrap_probe"] is False
    assert report["mode"] == "sandbox"
    assert report["gate_answer"] == [0, "42"]


def test_target_inside_the_sandbox_cannot_escape_the_filter(report):
    assert report["target"] is not None and report["target"][0] == 0, report["target"]
    got = report["target_report"]
    assert got is not None, report["target"]
    eperm, enosys = 1, 38
    # No new privileges, no capability, a filter installed.
    assert got["NoNewPrivs"] == "1"
    assert got["Seccomp"] == "2"
    assert int(got["CapEff"], 16) == 0
    assert got["setuid0"] != 0
    # No namespace of its own, by unshare or by clone, and no clone3.
    for name in ("user", "pid", "net", "mnt", "ipc", "uts", "cgroup"):
        assert got["unshare_" + name] == eperm, name
        assert got["clone_" + name] == eperm, name
    assert got["clone3"] == enosys
    assert got["mount"] == eperm
    assert got["chroot"] == eperm
    # No network: only the loopback interface, and no connection leaves it.
    assert got["interfaces"] == ["lo"]
    assert got["connect_external"] != 0 and got["connect_dns"] != 0
    assert got["socket_vsock"] == eperm and got["socket_packet"] == eperm and got["socket_alg"] == eperm


def test_a_descendant_that_leaves_the_record_does_not_get_a_verdict(report):
    # Either the call failed (DID NOT RUN) or the descendant was found and killed.
    assert report["escape"].startswith("ContainError") or report["grandchild_alive_after_call"] is False, report
