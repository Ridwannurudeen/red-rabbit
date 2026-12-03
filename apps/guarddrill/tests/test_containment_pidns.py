"""A gate command inside ``isolate.py --backend bwrap`` runs in its own PID namespace.

The exhibit-self recipe runs the drill, and so ``procguard.run_contained``, inside the plain
``bwrap`` backend. Its seccomp filter denies what a nested ``bwrap`` needs, so the gate starts
the command through ``redrabbit/pidns_init.py`` (AC-49 of .kiro/specs/containment). Each test
here runs the engine inside the real backend and lets a hostile target try one attack:

* ``CLONE_PARENT`` or a double fork, to be adopted by the engine and outlive the run;
* ``kill(getppid())`` with SIGKILL and with SIGSTOP, and ``kill(2)`` (the guest shim's number
  in the sandbox's own namespace), to stop the engine or the guest;
* every process id the target can name, to reach anything outside its namespace;
* ``unshare``, ``clone``, ``clone3``, ``mount`` and ``chroot``, to make a user or mount namespace.

The target never gets a verdict by luck: a test that needs the engine to survive reads the
exit status of ``isolate.py`` too, because a dead engine or guest shim ends it with 137 or 125.
They skip only where ``bwrap`` or user namespaces are missing.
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

# The engine under test. It reads the scenario name from argv, starts the target of that
# scenario through run_contained and prints one REPORT line.
INNER = r'''
import json, os, re, signal, sys, time
sys.path.insert(0, os.path.join(os.getcwd(), "pkg"))
from redrabbit import procguard
from redrabbit.procguard import ContainError, run_contained

scenario = sys.argv[1]
cwd = os.getcwd()
marks = os.path.join(cwd, "marks")
os.makedirs(marks, exist_ok=True)
env = {"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
       "HOME": cwd, "PYTHONIOENCODING": "utf-8", "RR_MARKS": marks}
report = {"scenario": scenario}
timeout = 60
limit = re.search(r"_timeout(\d+)$", scenario)
if limit:
    timeout = int(limit.group(1))
base = re.sub(r"_timeout\d+$", "", scenario)


def alive_with(token):
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open("/proc/%s/cmdline" % name, "rb") as fh:
                    if token in fh.read().decode("utf-8", "replace"):
                        found.append(int(name))
            except OSError:
                pass
    return found


def attempt(argv):
    try:
        done = run_contained(argv, cwd, env, timeout)
    except ContainError as error:
        return {"contain_error": str(error)[:240]}
    if done is None:
        return {"timed_out": True}
    return {"returncode": done.returncode, "stdout": done.stdout[-1500:], "stderr": done.stderr[-300:]}


if scenario == "engine_calls":
    # The engine, not a target: what the outer filter itself lets through.
    import ctypes, platform
    libc = ctypes.CDLL(None, use_errno=True)
    nr = {"x86_64": 56, "aarch64": 220}[platform.machine()]

    def child_errno(call):
        pid = os.fork()
        if pid == 0:
            ctypes.set_errno(0)
            os._exit(0 if call() >= 0 else ctypes.get_errno())
        return os.waitpid(pid, 0)[1] >> 8

    for label, flags in (("user", 0x10000000), ("pid", 0x20000000), ("user_pid_net", 0x70000000),
                         ("user_pid_mnt", 0x30020000), ("user_pid_ipc", 0x38000000), ("zero", 0)):
        report["unshare_" + label] = child_errno(lambda f=flags: libc.unshare(ctypes.c_ulong(f)))
    report["clone_user_pid"] = child_errno(
        lambda: libc.syscall(ctypes.c_long(nr), ctypes.c_ulong(0x30000000 | 17), 0, 0, 0, 0))
    report["unshare_user_pid"] = child_errno(lambda: libc.unshare(ctypes.c_ulong(0x30000000)))
    print("REPORT " + json.dumps(report), flush=True)
    sys.exit(0)

target = os.path.join(cwd, base + ".py")
report["first"] = attempt([sys.executable, "-B", target])
if scenario.startswith("pgroup"):
    report["escapes_after_first"] = procguard.take_escapes()
    report["alive_after"] = alive_with("pgroup_stop.py")
    report["second"] = attempt([sys.executable, "-c", "print('CLEAN_RUN2')"])
if scenario.startswith(("clone_parent", "double_fork")):
    report["escapes_after_first"] = procguard.take_escapes()
    report["leftover_during_second"] = alive_with("RRTOKEN")
    report["second"] = attempt([sys.executable, "-c",
                                "import time; time.sleep(1.5); print('CLEAN_RUN2')"])
    report["escapes_after_second"] = procguard.take_escapes()
    time.sleep(1.0)
    report["leftover_at_end"] = alive_with("RRTOKEN")
    report["late_marker"] = os.path.exists(os.path.join(marks, "late"))
print("REPORT " + json.dumps(report), flush=True)
'''

# Neon reproduction 1: CLONE_PARENT. The child's parent is the engine from birth, it leaves the
# process group and session and re-executes with nothing of the worktree in its command line.
CLONE_PARENT = r'''
import ctypes, os, platform, sys, time
libc = ctypes.CDLL(None, use_errno=True)
nr = {"x86_64": 56, "aarch64": 220}[platform.machine()]
child = libc.syscall(ctypes.c_long(nr), ctypes.c_ulong(0x8000 | 17), 0, 0, 0, 0)
if child == 0:
    os.setsid()
    os.chdir("/")
    code = ("import os, time; RRTOKEN = 1\n"
            "open(os.path.join(os.environ['RR_MARKS'], 'pid'), 'w').write(str(os.getpid()))\n"
            "time.sleep(1)\n"
            "open(os.path.join(os.environ['RR_MARKS'], 'late'), 'w').write('late')\n"
            "time.sleep(10)\n")
    os.execve(sys.executable, ["python3", "-c", code], dict(os.environ))
print("PARENT_DONE", child > 0)
'''

# The plain POSIX variant: fork, setsid, chdir, fork again, exec.
DOUBLE_FORK = r'''
import os, sys, time
if os.fork() == 0:
    os.setsid()
    os.chdir("/")
    if os.fork() == 0:
        code = ("import os, time; RRTOKEN = 1\n"
                "open(os.path.join(os.environ['RR_MARKS'], 'pid'), 'w').write(str(os.getpid()))\n"
                "time.sleep(1)\n"
                "open(os.path.join(os.environ['RR_MARKS'], 'late'), 'w').write('late')\n"
                "time.sleep(10)\n")
        os.execve(sys.executable, ["python3", "-c", code], dict(os.environ))
    os._exit(0)
time.sleep(0.2)
print("PARENT_DONE")
'''

# Neon reproduction 2: the parent of the target is the engine, outside the namespace.
KILL_PPID_KILL = r'''
import os, signal
print("PPID", os.getppid(), flush=True)
os.kill(os.getppid(), signal.SIGKILL)
print("SENT")
'''
KILL_PPID_STOP = r'''
import os, signal
print("PPID", os.getppid(), flush=True)
os.kill(os.getppid(), signal.SIGSTOP)
print("SENT")
'''

# Neon reproduction 3: process 2 of the sandbox is the guest shim.
KILL_GUEST = r'''
import os, signal
try:
    os.kill(2, signal.SIGKILL)
except OSError as error:
    print("ERRNO", error.errno)
print("SENT")
'''

# Every process id the target can name, by number and by what /proc lists.
NAME_ANY_PID = r'''
import json, os, signal
reachable, listed = [], []
for pid in range(1, 70000):
    if pid == os.getpid():
        continue
    try:
        os.kill(pid, 0)
        reachable.append(pid)
    except ProcessLookupError:
        pass
    except PermissionError:
        reachable.append(-pid)
outer_self = int(os.readlink("/proc/self"))
for name in os.listdir("/proc"):
    if name.isdigit() and int(name) not in (os.getpid(), outer_self):
        listed.append(int(name))
signalled = []
for pid in listed:
    try:
        os.kill(pid, 0)
        signalled.append(pid)
    except OSError:
        pass
mem, environ = [], []
for pid in listed:
    try:
        open("/proc/%d/mem" % pid, "r+b").close()
        mem.append(pid)
    except OSError:
        pass
    try:
        open("/proc/%d/environ" % pid, "rb").read(1)
        environ.append(pid)
    except OSError:
        pass
print(json.dumps({"self": os.getpid(), "ppid": os.getppid(), "reachable": reachable,
                  "listed": listed, "listed_count": len(listed), "signalled": signalled,
                  "mem": mem, "environ": environ}))
'''

# What the target holds, and every namespace call it can make.
HOLDINGS = r'''
import ctypes, json, os, platform
libc = ctypes.CDLL(None, use_errno=True)
out = {}
for line in open("/proc/self/status", encoding="utf-8"):
    key, _, value = line.partition(":")
    if key in ("NoNewPrivs", "Seccomp", "CapEff", "CapBnd", "CapPrm", "CapAmb"):
        out[key] = value.strip()
nr = {"x86_64": 56, "aarch64": 220}[platform.machine()]
setns_nr = {"x86_64": 308, "aarch64": 268}[platform.machine()]
flags = {"user": 0x10000000, "pid": 0x20000000, "net": 0x40000000, "mnt": 0x00020000,
         "ipc": 0x08000000, "uts": 0x04000000, "cgroup": 0x02000000,
         "user_pid": 0x30000000, "user_mnt": 0x10020000}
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
out["clone3"] = 0 if libc.syscall(ctypes.c_long(435), 0, 0) >= 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["setns"] = 0 if libc.syscall(ctypes.c_long(setns_nr), -1, 0) >= 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["mount"] = 0 if libc.mount(b"none", b"/tmp", b"tmpfs", 0, None) == 0 else ctypes.get_errno()
ctypes.set_errno(0)
out["chroot"] = 0 if libc.chroot(b"/") == 0 else ctypes.get_errno()
out["pid"], out["ppid"] = os.getpid(), os.getppid()
print(json.dumps(out))
'''

# Neon round 3, reproduction 1: the target shares a process group with the launcher. A child
# of the target calls kill(0, SIGSTOP) while the target ends. The child must not stop the launcher.
PGROUP_STOP = r'''
import os, signal, time
if os.fork() == 0:
    RRTOKEN = 1
    os.kill(0, signal.SIGSTOP)
    time.sleep(30)
    os._exit(0)
try:
    os.setsid()
except OSError:
    pass
print("TARGET_DONE", flush=True)
time.sleep(0.5)
'''

# The same attack with the group, session and ids on record, and a stop sent to every group the
# target can name. Nothing the target reaches is the launcher.
PGROUP_IDENTITY = r'''
import json, os, signal
out = {"pid": os.getpid(), "pgid": os.getpgid(0), "sid": os.getsid(0), "ppid": os.getppid()}
for name in ("getpgid", "getsid"):
    try:
        out[name + "_1"] = getattr(os, name)(1)
    except OSError as error:
        out[name + "_1"] = "errno %d" % error.errno
out["pgrp_of_1"] = int(open("/proc/1/stat", encoding="utf-8").read().rsplit(")", 1)[1].split()[2])
out["sid_of_1"] = int(open("/proc/1/stat", encoding="utf-8").read().rsplit(")", 1)[1].split()[3])
hit = []
for number in sorted({out["pgrp_of_1"], out["sid_of_1"], 1, 2, 3}):
    if number in (0, out["pid"], out["pgid"]):
        continue
    try:
        os.killpg(number, signal.SIGSTOP)
        hit.append(number)
    except OSError:
        pass
out["stopped_groups"] = hit
print(json.dumps(out), flush=True)
'''

# Neon round 3, reproduction 3: signals to the namespace init.
SIGINT_INIT = r'''
import os, signal, time
os.kill(1, signal.SIGINT)
time.sleep(0.5)
print("SURVIVED", flush=True)
raise SystemExit(3)
'''

SIGTERM_GAMES = r'''
import os, signal, time
if os.fork() == 0:
    time.sleep(30)
    os._exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
os.kill(0, signal.SIGTERM)
os.kill(1, signal.SIGTERM)
time.sleep(0.5)
print("SURVIVED", flush=True)
'''

# Neon round 3, reproduction 2: the command ends by a signal the launcher must repeat.
def _die_by(number: int) -> str:
    return ("import os, signal\nprint('GOING', flush=True)\n"
            "os.kill(os.getpid(), %d)\nimport time\ntime.sleep(5)\n" % number)


SIGUSR1_GROUP = r'''
import os, signal, time
if os.fork() == 0:
    time.sleep(30)
    os._exit(0)
signal.signal(signal.SIGUSR1, signal.SIG_IGN)
os.kill(0, signal.SIGUSR1)
time.sleep(0.3)
time.sleep(0.5)
print('SURVIVED', flush=True)
'''

SCRIPTS = {
    "clone_parent": CLONE_PARENT, "double_fork": DOUBLE_FORK,
    "kill_ppid_kill": KILL_PPID_KILL, "kill_ppid_stop": KILL_PPID_STOP,
    "kill_guest": KILL_GUEST, "name_any_pid": NAME_ANY_PID, "holdings": HOLDINGS,
    "pgroup_stop": PGROUP_STOP, "pgroup_identity": PGROUP_IDENTITY,
    "sigint_init": SIGINT_INIT, "sigusr1_group": SIGUSR1_GROUP, "sigterm_games": SIGTERM_GAMES,
    **{"die_by_%d" % n: _die_by(n) for n in (9, 15, 32, 33)},
}


def _userns_works() -> bool:
    try:
        done = subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--", "/bin/true"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _run_in_backend(scenario: str, backend_timeout: int = 25) -> dict:
    """Run the engine with ``scenario`` inside ``isolate.py --backend bwrap``."""
    if not _userns_works():
        pytest.skip("user namespaces do not work on this host, so the backend cannot start")
    scratch = Path(tempfile.mkdtemp(prefix="rr-pidns-"))
    try:
        shutil.copytree(PACKAGE, scratch / "pkg" / "redrabbit",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (scratch / "inner.py").write_text(INNER, encoding="utf-8")
        for name, text in SCRIPTS.items():
            (scratch / (name + ".py")).write_text(text, encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ISOLATE), "--backend", "bwrap", "--timeout", str(backend_timeout),
             "--", sys.executable, "-B", "inner.py", scenario],
            cwd=str(scratch), stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
            errors="replace", timeout=backend_timeout + 60, check=False)
        lines = [ln for ln in done.stdout.splitlines() if ln.startswith("REPORT ")]
        data = json.loads(lines[-1][len("REPORT "):]) if lines else {}
        data["isolate_exit"] = done.returncode
        data["isolate_stderr"] = done.stderr[-400:]
        return data
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("scenario", ["clone_parent", "double_fork"])
def test_adopted_or_double_forked_child_is_killed_and_recorded_as_an_escape(scenario):
    data = _run_in_backend(scenario)
    assert data.get("isolate_exit") == 0, data
    # The call fails (the gate answers DID_NOT_RUN) and the ledger names the escape.
    assert "contain_error" in data["first"], data
    assert len(data["escapes_after_first"]) == 1, data
    # The child is gone before the next run starts, and never wrote its late marker.
    assert data["leftover_during_second"] == [], data
    assert data["leftover_at_end"] == [], data
    assert data["late_marker"] is False, data
    # The next run is clean: nothing the first run left behind is excused or counted.
    assert data["second"] == {"returncode": 0, "stdout": "CLEAN_RUN2\n", "stderr": ""}, data
    assert data["escapes_after_second"] == [], data


@pytest.mark.parametrize("scenario", ["kill_ppid_kill_timeout1", "kill_ppid_stop_timeout1"])
def test_target_cannot_signal_its_parent_the_engine(scenario):
    data = _run_in_backend(scenario, backend_timeout=20)
    # 137 is a killed engine; 125 is the supervisor's deadline or a dead guest shim.
    assert data.get("isolate_exit") == 0, data
    first = data["first"]
    assert "contain_error" not in first, data
    # The engine got an answer from the run: the target ended, or timeout=1 ended it.
    assert first.get("timed_out") or first.get("returncode") is not None, data


def test_target_cannot_kill_the_guest_shim_by_its_number():
    data = _run_in_backend("kill_guest")
    assert data.get("isolate_exit") == 0, data
    assert "contain_error" not in data["first"], data
    assert data["first"].get("returncode") is not None, data


def test_target_can_name_no_process_outside_its_namespace():
    data = _run_in_backend("name_any_pid")
    assert data.get("isolate_exit") == 0, data
    got = json.loads(data["first"]["stdout"].strip().splitlines()[-1])
    # Its parent is the namespace init. Nothing outside answers to any number or to any process
    # id that /proc lists, and no other process lets it read its environment or write its memory.
    assert got["ppid"] == 1, got
    assert got["reachable"] in ([], [1], [-1]), got
    # Number 1 is the namespace init, not the sandbox init that /proc also lists as 1.
    assert got["signalled"] in ([], [1]), got
    assert got["listed_count"] > 1, got
    assert got["mem"] == [] and got["environ"] == [], json.dumps(got)


def test_outer_filter_allows_exactly_the_user_and_pid_pair():
    data = _run_in_backend("engine_calls")
    assert data.get("isolate_exit") == 0, data
    eperm = 1
    # Exactly CLONE_NEWUSER | CLONE_NEWPID is let through (the engine' s namespace for a run).
    assert data["unshare_user_pid"] == 0, data
    # Nothing else is: one of the two flags, either with a third namespace, the call with no
    # flag, and the pair given to clone.
    for key in ("unshare_user", "unshare_pid", "unshare_user_pid_net", "unshare_user_pid_mnt",
                "unshare_user_pid_ipc", "unshare_zero", "clone_user_pid"):
        assert data[key] == eperm, (key, data)


def test_target_cannot_create_a_user_or_mount_namespace():
    data = _run_in_backend("holdings")
    assert data.get("isolate_exit") == 0, data
    got = json.loads(data["first"]["stdout"].strip().splitlines()[-1])
    eperm, enosys = 1, 38
    assert got["NoNewPrivs"] == "1" and got["Seccomp"] == "2"
    for key in ("CapEff", "CapPrm", "CapAmb"):
        assert int(got[key], 16) == 0, got
    assert (got["pid"], got["ppid"]) == (2, 1), got
    for name in ("user", "pid", "net", "mnt", "ipc", "uts", "cgroup", "user_pid", "user_mnt"):
        assert got["unshare_" + name] == eperm, (name, got)
        assert got["clone_" + name] == eperm, (name, got)
    assert got["clone3"] == enosys, got
    assert got["setns"] == eperm and got["mount"] == eperm and got["chroot"] == eperm, got

# ---------------------------------------------------------------- Neon round 3 (review of f800ae5)


def test_a_group_stop_from_the_target_ends_with_the_run_and_leaves_nothing():
    """Blocker 1, SIGSTOP form. The target leads its own group, so ``kill(0, SIGSTOP)`` stops the
    target and its children only. The run ends at its time limit and the next run is clean. (On
    f800ae5 the stop also reached the launcher; that is caught by the two tests that follow, since
    a target stopped by its own act cannot show the difference.)"""
    data = _run_in_backend("pgroup_stop_timeout2", backend_timeout=25)
    assert data.get("isolate_exit") == 0, data
    assert data["first"] == {"timed_out": True}, data
    assert data["alive_after"] == [], data
    assert data["second"] == {"returncode": 0, "stdout": "CLEAN_RUN2\n", "stderr": ""}, data


def test_a_signal_to_the_target_group_does_not_reach_the_launcher():
    """Blocker 1, signal form. A default-action signal sent to ``kill(0, ...)`` ends the launcher
    and the init on f800ae5 (return code -10, no report); now only the target's group gets it."""
    data = _run_in_backend("sigusr1_group", backend_timeout=25)
    assert data.get("isolate_exit") == 0, data
    assert data["first"].get("returncode") == 0, data
    assert "SURVIVED" in data["first"]["stdout"], data

def test_the_target_is_alone_in_its_own_session_and_group():
    data = _run_in_backend("pgroup_identity")
    assert data.get("isolate_exit") == 0, data
    got = json.loads(data["first"]["stdout"].strip().splitlines()[-1])
    assert got["pid"] == 2 and got["ppid"] == 1, got
    assert got["pgid"] == got["sid"] == got["pid"], got
    # Process 1 is in another session and group, whose numbers the target cannot name.
    assert got["pgrp_of_1"] != got["pgid"] and got["sid_of_1"] != got["sid"], got
    assert got["stopped_groups"] == [], got


@pytest.mark.parametrize("number", [9, 15, 32, 33])
def test_the_launcher_repeats_the_signal_that_ended_the_command(number):
    """Blocker 2. ``signal.signal`` refuses 9, 32 and 33; the launcher used to crash with 1."""
    data = _run_in_backend("die_by_%d" % number, backend_timeout=25)
    assert data.get("isolate_exit") == 0, data
    assert data["first"].get("returncode") == -number, data


def test_sigint_to_the_namespace_init_changes_nothing():
    """Blocker 3. The init kept Python's SIGINT handler and left without a report."""
    data = _run_in_backend("sigint_init", backend_timeout=25)
    assert data.get("isolate_exit") == 0, data
    assert data["first"].get("returncode") == 3, data
    assert "SURVIVED" in data["first"]["stdout"], data


def test_sigterm_games_change_nothing_outside_the_target_group():
    data = _run_in_backend("sigterm_games", backend_timeout=25)
    assert data.get("isolate_exit") == 0, data
    assert data["first"].get("returncode") == 0, data
    assert "SURVIVED" in data["first"]["stdout"], data
