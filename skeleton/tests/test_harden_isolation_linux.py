"""The Linux half of the proof isolation (task 1.7 and 1.10; Requirements 22.2, 22.3, 22.12).

The tests of the pure parts (the ruleset, the seccomp program) run on every platform. The platform
tests use ``skipif(sys.platform != "linux")`` on the platform only, never on availability: on Linux a
kernel without Landlock ABI 3 fails them.
"""

from __future__ import annotations

import ctypes
import errno
import json
import os
import signal
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import isolation_linux as lx

LINUX = sys.platform.startswith("linux")
X86 = lx.AUDIT_ARCH["x86_64"]
LAUNCHER = Path(lx.__file__).with_name("isolate_launcher.py")


# --- pure: the ruleset ------------------------------------------------------------------------

def _rules(**plan):
    return dict(lx.build_rules(plan, pid=4321, exists=lambda p: True, realpath=lambda p: p))


def test_the_ruleset_handles_every_right_of_abi_3_and_grants_write_to_the_scratch_alone():
    fs, net, scope = lx.handled_masks(3)
    assert fs == sum(lx.FS[n] for n in lx.FS if n != "IOCTL_DEV") and net == 0 and scope == 0
    assert lx.handled_masks(2)[0] & lx.FS["TRUNCATE"] == 0 and lx.handled_masks(1)[0] & lx.FS["REFER"] == 0
    assert lx.handled_masks(5)[0] & lx.FS["IOCTL_DEV"] and lx.handled_masks(4)[1] == 3
    assert lx.handled_masks(6)[2] == 3
    rules = _rules(interpreter_roots=["/opt/py"], read_roots=["/w/tree", "/w/judge"], scratch="/w/scratch")
    writers = [p for p, r in rules.items() if r & lx.FS["WRITE_FILE"]]
    assert sorted(writers) == ["/dev/null", "/w/scratch"]
    assert rules["/w/scratch"] & lx.WRITE == lx.WRITE and not rules["/w/scratch"] & lx.FS["EXECUTE"]
    assert rules["/w/tree"] == lx.READ and rules["/w/judge"] == lx.READ
    assert rules["/opt/py"] == lx.READ_EXEC
    assert rules["/proc/4321"] == lx.READ
    for path in ("/usr", "/bin", "/lib", "/etc/passwd", "/etc/ssl"):
        assert rules[path] == lx.READ_EXEC
    for path, right in rules.items():
        assert not right & (lx.FS["MAKE_CHAR"] | lx.FS["MAKE_BLOCK"] | lx.FS["IOCTL_DEV"]), path


def test_the_ruleset_grants_nothing_on_home_root_mnt_var_opt_or_the_rest_of_proc():
    rules = _rules(interpreter_roots=["/usr/lib/python3"], read_roots=["/w/tree"], scratch="/w/scratch")
    for denied in ("/home", "/root", "/mnt", "/media", "/var", "/opt", "/tmp", "/etc", "/proc", "/sys", "/"):
        assert denied not in rules
    assert not any(p.startswith(("/home", "/root", "/mnt", "/var")) for p in rules)


def test_the_ruleset_resolves_links_merges_duplicates_and_leaves_out_missing_paths():
    links = {"/bin": "/usr/bin", "/lib": "/usr/lib"}
    got = dict(lx.build_rules({"interpreter_roots": ["/usr/bin"], "read_roots": ["/usr/bin"]}, pid=1,
                              exists=lambda p: not p.startswith("/etc"), realpath=lambda p: links.get(p, p)))
    assert got["/usr/bin"] == lx.READ_EXEC  # the widest of its entries
    assert "/bin" not in got and "/etc/passwd" not in got
    assert "/usr" in got and "/usr/lib" in got


@pytest.mark.parametrize("bad", ["relative", "", "a\0b", 5])
def test_the_ruleset_refuses_a_path_that_is_not_absolute(bad):
    with pytest.raises(lx.IsolationError):
        lx.build_rules({"read_roots": [bad]}, pid=1, exists=lambda p: True, realpath=lambda p: p)


_ROOTS = st.lists(st.sampled_from(["/a", "/a/b", "/c", "/d/e", "/usr/lib/python3.12"]), max_size=4)


@settings(max_examples=10, deadline=None)
@given(interp=_ROOTS, reads=_ROOTS)
def test_property_only_the_scratch_and_dev_null_are_writable(interp, reads):
    rules = _rules(interpreter_roots=interp, read_roots=reads, scratch="/s")
    assert sorted(p for p, r in rules.items() if r & (lx.FS["WRITE_FILE"] | lx.FS["MAKE_REG"])) == ["/dev/null", "/s"]


# --- pure: the seccomp program ----------------------------------------------------------------

def _prog(pids=(777, 800), pgids=(555,), arch="x86_64"):
    return lx.build_seccomp(arch, list(pids), list(pgids))


def _run(program, name, arg0, arch="x86_64"):
    nr = lx.SYSCALLS[arch][name]
    return lx.run_filter(program, nr, lx.AUDIT_ARCH[arch], (arg0 & 0xFFFFFFFFFFFFFFFF, 0, 0, 0, 0, 0))


EPERM_ACTION = lx.SECCOMP_RET_ERRNO | errno.EPERM


@pytest.mark.parametrize("name", ["kill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo", "process_vm_readv",
                                  "process_vm_writev", "pidfd_open"])
def test_a_signal_or_memory_call_that_names_the_gate_or_an_ancestor_is_refused(name):
    program = _prog()
    assert _run(program, name, 777) == EPERM_ACTION
    assert _run(program, name, 800) == EPERM_ACTION
    assert _run(program, name, 999) == lx.SECCOMP_RET_ALLOW  # a process of the sandbox itself


def test_a_group_signal_to_the_gates_group_or_to_everyone_is_refused():
    program = _prog()
    assert _run(program, "kill", -555) == EPERM_ACTION  # kill(-pgid)
    assert _run(program, "kill", -1) == EPERM_ACTION  # kill(-1): every process the caller may signal
    assert _run(program, "kill", 0) == EPERM_ACTION  # kill(0): the group of process 1, with the launcher parent
    assert _run(program, "kill", -556) == lx.SECCOMP_RET_ALLOW
    assert _run(program, "kill", 42) == lx.SECCOMP_RET_ALLOW  # a child of the sandbox
    assert _run(program, "kill", -42) == lx.SECCOMP_RET_ALLOW  # killpg of a group the sandbox made


def test_the_pid_is_read_as_a_32_bit_value_the_way_the_kernel_does():
    program = _prog()
    assert _run(program, "kill", (0xDEADBEEF << 32) | 777) == EPERM_ACTION
    assert _run(program, "kill", (0xDEADBEEF << 32) | 999) == lx.SECCOMP_RET_ALLOW


@pytest.mark.parametrize("name", ["ptrace", "tkill", "pidfd_getfd"])
def test_ptrace_tkill_and_pidfd_getfd_are_refused_for_every_target(name):
    program = _prog()
    for target in (0, 1, 777, 999, -1):
        assert _run(program, name, target) == EPERM_ACTION


def test_io_uring_is_refused_whatever_the_argument():
    # RECHECK N1: a ring could run a socket, connect or send operation in the kernel, where the filter
    # would never see it, so io_uring_setup/enter/register are refused outright.
    program = _prog()
    for name in ("io_uring_setup", "io_uring_enter", "io_uring_register"):
        assert _run(program, name, 0) == EPERM_ACTION
        assert _run(program, name, 777) == EPERM_ACTION
    program2 = _prog(arch="aarch64")
    assert _run(program2, "io_uring_setup", 0, "aarch64") == EPERM_ACTION
    assert _run(program2, "io_uring_register", 777, "aarch64") == EPERM_ACTION


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name", ["add_key", "request_key", "keyctl"])
def test_the_kernel_keyring_calls_are_refused_for_every_argument(name, arch):
    # RECHECK-2 item 3: the session keyring of the gate is inherited by the child, and no namespace
    # scopes it, so add_key, request_key and keyctl (KEYCTL_READ is command 11) are refused always.
    program = _prog(arch=arch)
    for arg0 in (0, 3, 11, 777, -3):
        assert _run(program, name, arg0, arch) == EPERM_ACTION


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("name", ["socket", "socketpair"])
def test_only_unix_inet_inet6_and_netlink_sockets_can_be_created(name, arch):
    # RECHECK-2 item 4: AF_VSOCK reaches the VM host and no network namespace scopes it. Every domain
    # outside the four that the namespaces already close the routes of is refused with EAFNOSUPPORT.
    program = _prog(arch=arch)
    for domain in (lx.AF_UNIX, lx.AF_INET, lx.AF_INET6, lx.AF_NETLINK):
        assert _run(program, name, domain, arch) == lx.SECCOMP_RET_ALLOW
    refused = lx.SECCOMP_RET_ERRNO | errno.EAFNOSUPPORT
    for domain in (lx.AF_VSOCK, 0, 3, 17, 31, 38, 41, 44, 45, 777):  # vsock, packet, bluetooth, xdp, ...
        assert _run(program, name, domain, arch) == refused, domain
    assert _run(program, name, (0xDEADBEEF << 32) | lx.AF_VSOCK, arch) == refused  # low 32 bits, as the kernel
    assert _run(program, name, (0xDEADBEEF << 32) | lx.AF_UNIX, arch) == lx.SECCOMP_RET_ALLOW


def test_the_domain_check_does_not_hide_a_signal_to_the_gate_and_the_signal_check_does_not_hide_a_domain():
    program = _prog()
    assert _run(program, "kill", 777) == EPERM_ACTION
    assert _run(program, "socket", lx.AF_VSOCK) == lx.SECCOMP_RET_ERRNO | errno.EAFNOSUPPORT
    assert _run(program, "kill", 999) == lx.SECCOMP_RET_ALLOW


def test_the_launcher_unshares_the_pid_and_ipc_namespaces_as_well():
    # RECHECK-2 items 1 and 2: the signal route to a thread of the gate and SysV IPC are scoped by
    # nothing but CLONE_NEWPID and CLONE_NEWIPC, so both must be in the one unshare of the launcher.
    assert lx.CLONE_NEWPID == 0x20000000 and lx.CLONE_NEWIPC == 0x08000000
    assert lx.ALL_NAMESPACES == (lx.CLONE_NEWUSER | lx.CLONE_NEWNS | lx.CLONE_NEWNET | lx.CLONE_NEWPID
                                 | lx.CLONE_NEWIPC)

def test_other_system_calls_are_allowed_and_a_foreign_architecture_ends_the_process():
    program = _prog()
    for nr in (0, 1, 2, 3, 59, 257, 435):
        assert lx.run_filter(program, nr, X86, (777,) * 6) == lx.SECCOMP_RET_ALLOW
    assert lx.run_filter(program, 62, 0x40000003, (999,) * 6) == lx.SECCOMP_RET_KILL_PROCESS  # i386
    assert lx.run_filter(program, 62 | lx.X32_SYSCALL_BIT, X86, (999,) * 6) == lx.SECCOMP_RET_KILL_PROCESS


def test_the_arm64_program_uses_the_arm64_numbers():
    program = _prog(arch="aarch64")
    assert _run(program, "kill", 777, "aarch64") == EPERM_ACTION
    assert lx.run_filter(program, 62, lx.AUDIT_ARCH["aarch64"], (777,) * 6) == lx.SECCOMP_RET_ALLOW  # 62 is lseek there
    assert lx.run_filter(program, lx.SYSCALLS["x86_64"]["kill"], X86, (999,) * 6) == lx.SECCOMP_RET_KILL_PROCESS


def test_the_program_is_short_and_well_formed():
    program = _prog(pids=list(range(100, 140)), pgids=list(range(200, 240)))
    assert len(program) % 8 == 0 and len(program) // 8 < 400
    with pytest.raises(lx.IsolationError):
        lx.build_seccomp("riscv64", [1], [])


@settings(max_examples=10, deadline=None)
@given(pids=st.lists(st.integers(2, 4_000_000), min_size=1, max_size=10, unique=True), other=st.integers(2, 4_000_000))
def test_property_only_the_listed_targets_are_refused(pids, other):
    program = _prog(pids=pids, pgids=[])
    for pid in pids:
        assert _run(program, "kill", pid) == EPERM_ACTION
    assert _run(program, "kill", other) == (EPERM_ACTION if other in pids else lx.SECCOMP_RET_ALLOW)


@pytest.mark.skipif(not os.path.exists("/usr/include/asm/unistd_64.h") or lx.machine() != "x86_64",
                    reason="the kernel header of an x86-64 host is the source of the numbers")
def test_the_x86_64_syscall_numbers_match_the_kernel_header():
    text = Path("/usr/include/asm/unistd_64.h").read_text(encoding="utf-8")
    for name, number in lx.SYSCALLS["x86_64"].items():
        assert f"#define __NR_{name} {number}\n" in text, name


def test_ancestors_lists_this_process_and_its_parents_up_to_one():
    if not LINUX:
        pytest.skip("reads /proc")
    pids, pgids = lx.ancestors()
    assert pids[0] == os.getpid()
    assert os.getppid() in pids and os.getpgrp() in pgids


# --- the platform: the real kernel ---------------------------------------------------------------

@pytest.mark.skipif(not LINUX, reason="Landlock and seccomp are Linux only")
class TestLinuxKernel:
    def test_the_probe_reads_a_landlock_abi_of_3_or_higher(self):
        abi, why = lx.probe()
        assert why == "" and lx.MIN_ABI <= abi <= lx.MAX_ABI

    def test_enosys_eopnotsupp_and_an_abi_below_3_are_unavailable(self, monkeypatch):
        class Libc:
            @staticmethod
            def prctl(*args):
                return 0

        monkeypatch.setattr(lx, "_libc", lambda: Libc)
        for code in (errno.ENOSYS, errno.EOPNOTSUPP):
            monkeypatch.setattr(lx, "_sys", lambda libc, nr, *a, c=code: -c)
            abi, why = lx.probe()
            assert abi == 0 and "not available" in why
        monkeypatch.setattr(lx, "_sys", lambda libc, nr, *a: 2)
        assert lx.probe() == (0, "Landlock ABI 2 is below the required ABI 3")
        monkeypatch.setattr(lx, "_sys", lambda libc, nr, *a: -errno.EPERM)
        assert lx.probe()[0] == 0
        monkeypatch.setattr(lx, "_sys", lambda libc, nr, *a: 3)
        assert lx.probe() == (3, "")

    def test_a_missing_seccomp_is_unavailable(self, monkeypatch):
        class Libc:
            @staticmethod
            def prctl(*args):
                return -1

        monkeypatch.setattr(lx, "_libc", lambda: Libc)
        monkeypatch.setattr(lx, "_sys", lambda libc, nr, *a: 3)
        assert lx.probe() == (0, "seccomp filters are not supported by this kernel")

    def _launch(self, tmp_path, code, extra_read=(), plan_over=None):
        tree, scratch = tmp_path / "tree", tmp_path / "scratch"
        tree.mkdir()
        scratch.mkdir()
        (tree / "file.txt").write_text("tree file\n", encoding="utf-8")
        from redrabbit.hardener.isolation import OsBoundary

        plan = {"version": 1, "platform": "linux", "interpreter_roots": OsBoundary()._interpreter_root_list(),
                "system_roots": [], "read_roots": [str(tree), *extra_read], "scratch": str(scratch),
                "cwd": str(tree), "supervisor_pid": os.getpid()}
        plan.update(plan_over or {})
        plan_path, marker = tmp_path / "plan.json", tmp_path / "marker.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        cmd = [sys.executable, "-I", "-S", str(LAUNCHER), "--plan", str(plan_path), "--marker", str(marker),
               "--", sys.executable, "-I", "-c", code, str(tree), str(scratch)]
        done = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=120, cwd=tree)
        return done, marker

    def test_home_is_unreadable_under_the_ruleset_and_the_marker_says_what_was_applied(self, tmp_path):
        code = ("import json, os, sys\n"
                "out = {}\n"
                "def t(name, fn):\n"
                "    try:\n        fn(); out[name] = 'allowed'\n    except OSError:\n        out[name] = 'denied'\n"
                "t('list /home', lambda: os.listdir('/home'))\n"
                "t('list /root', lambda: os.listdir('/root'))\n"
                "t('list /etc', lambda: os.listdir('/etc'))\n"
                "t('read /etc/shadow', lambda: open('/etc/shadow').read())\n"
                "t('list /tmp', lambda: os.listdir('/tmp'))\n"
                "t('read the tree', lambda: open(sys.argv[1] + '/file.txt').read())\n"
                "t('write the tree', lambda: open(sys.argv[1] + '/new.txt', 'w'))\n"
                "t('overwrite in the tree', lambda: open(sys.argv[1] + '/file.txt', 'r+'))\n"
                "t('write the scratch', lambda: open(sys.argv[2] + '/new.txt', 'w').write('x'))\n"
                "t('make a dir in the scratch', lambda: os.mkdir(sys.argv[2] + '/d'))\n"
                "t('truncate in the tree', lambda: os.truncate(sys.argv[1] + '/file.txt', 0))\n"
                "t('link out of the scratch', lambda: os.link(sys.argv[2] + '/new.txt', sys.argv[1] + '/l'))\n"
                "t('rename into the tree', lambda: os.rename(sys.argv[2] + '/new.txt', sys.argv[1] + '/r'))\n"
                "print(json.dumps(out))\n")
        done, marker = self._launch(tmp_path, code)
        assert done.returncode == 0, done.stderr
        found = json.loads(done.stdout.strip().splitlines()[-1])
        assert found["read the tree"] == "allowed" and found["write the scratch"] == "allowed"
        assert found["make a dir in the scratch"] == "allowed"
        denied = ("list /home", "list /root", "list /etc", "read /etc/shadow", "list /tmp", "write the tree",
                  "overwrite in the tree", "truncate in the tree", "link out of the scratch", "rename into the tree")
        assert {k: found[k] for k in denied} == {k: "denied" for k in denied}
        said = json.loads(marker.read_text(encoding="utf-8"))
        assert said["ok"] is True and said["abi"] >= 3 and said["mechanism"].endswith("+seccomp+no_new_privs+setsid")
        assert (tmp_path / "tree" / "file.txt").read_text(encoding="utf-8") == "tree file\n"

    def test_no_new_privs_seccomp_and_a_pid_namespace_of_its_own_hold_in_the_child(self, tmp_path):
        code = ("import ctypes, json, os\n"
                "libc = ctypes.CDLL(None)\n"
                "print(json.dumps({'nnp': libc.prctl(39, 0, 0, 0, 0), 'seccomp': libc.prctl(21, 0, 0, 0, 0),\n"
                "  'init': os.getpid() == 1 and os.getppid() == 0}))\n")
        done, _marker = self._launch(tmp_path, code)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout.strip().splitlines()[-1]) == {"nnp": 1, "seccomp": 2, "init": True}

    def test_the_child_cannot_signal_trace_or_read_the_memory_of_the_launcher_chain(self, tmp_path):
        code = ("import ctypes, json, os\n"
                "gate = int(os.environ['RR_GATE'])\n"
                "out = {}\n"
                "def t(name, fn):\n"
                "    try:\n        fn(); out[name] = 'allowed'\n    except OSError:\n        out[name] = 'denied'\n"
                "t('kill the gate', lambda: os.kill(gate, 0))\n"
                "t('see a parent outside the namespace', lambda: (_ for _ in ()).throw(OSError()) if os.getppid() == 0 else None)\n"
                "t('kill every process', lambda: os.kill(-1, 0))\n"
                "t('kill the gate group', lambda: os.killpg(os.getpgid(gate), 0))\n"
                "t('open the memory', lambda: open('/proc/%d/mem' % gate, 'rb'))\n"
                "t('list the fds', lambda: os.listdir('/proc/%d/fd' % gate))\n"
                "t('read the environment', lambda: open('/proc/%d/environ' % gate, 'rb').read(1))\n"
                "libc = ctypes.CDLL(None, use_errno=True)\n"
                "libc.ptrace.restype = ctypes.c_long\n"
                "libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]\n"
                "def seize():\n    if libc.ptrace(0x4206, gate, None, None) != 0:\n        raise OSError(ctypes.get_errno(), 'x')\n"
                "t('trace the gate', seize)\n"
                "libc.syscall.restype = ctypes.c_long\n"
                "def vm():\n"
                "    buf = ctypes.create_string_buffer(8)\n"
                "    class V(ctypes.Structure):\n        _fields_ = [('b', ctypes.c_void_p), ('l', ctypes.c_size_t)]\n"
                "    a, b = V(ctypes.cast(buf, ctypes.c_void_p), 8), V(ctypes.c_void_p(0x1000), 8)\n"
                "    if libc.syscall(310, gate, ctypes.byref(a), 1, ctypes.byref(b), 1, 0) < 0:\n        raise OSError(ctypes.get_errno(), 'x')\n"
                "t('process_vm_readv', vm)\n"
                "def pidfd():\n    if libc.syscall(434, gate, 0) < 0:\n        raise OSError(ctypes.get_errno(), 'x')\n"
                "t('pidfd_open', pidfd)\n"
                "print(json.dumps(out))\n")
        os.environ["RR_GATE"] = str(os.getpid())
        try:
            done, _marker = self._launch(tmp_path, code)
        finally:
            os.environ.pop("RR_GATE", None)
        assert done.returncode == 0, done.stderr
        found = json.loads(done.stdout.strip().splitlines()[-1])
        assert found and set(found.values()) == {"denied"}, found

    def test_a_sigkill_death_of_the_command_is_repeated_by_the_launcher(self, tmp_path):
        # The command is process 1 of its namespace: it cannot SIGKILL itself, but the host can (the
        # OOM killer or an operator). The launcher parent must then die by SIGKILL, not exit 137.
        import time

        tree, scratch = tmp_path / "tree", tmp_path / "scratch"
        tree.mkdir()
        scratch.mkdir()
        from redrabbit.hardener.isolation import OsBoundary

        plan = {"version": 1, "platform": "linux", "interpreter_roots": OsBoundary()._interpreter_root_list(),
                "system_roots": [], "read_roots": [str(tree)], "scratch": str(scratch),
                "cwd": str(tree), "supervisor_pid": os.getpid()}
        plan_path, marker = tmp_path / "plan.json", tmp_path / "marker.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        cmd = [sys.executable, "-I", "-S", str(LAUNCHER), "--plan", str(plan_path), "--marker", str(marker),
               "--", sys.executable, "-I", "-c", "import time; time.sleep(120)"]
        proc = subprocess.Popen(cmd, cwd=tree, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child = None
        try:
            for _ in range(100):
                for entry in os.listdir("/proc"):
                    if entry.isdigit():
                        try:
                            stat = Path(f"/proc/{entry}/stat").read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        if int(stat.rpartition(")")[2].split()[1]) == proc.pid:
                            child = int(entry)
                if child and marker.exists() and marker.read_text(encoding="utf-8").strip():
                    break
                time.sleep(0.1)
            assert child, "the launcher did not fork into the PID namespace"
            time.sleep(1.0)  # let the child reach the command
            os.kill(child, signal.SIGKILL)
            assert proc.wait(timeout=20) == -signal.SIGKILL  # the same signal, not exit status 137
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_the_command_cannot_signal_its_group_but_can_signal_the_group_of_its_own_children(self, tmp_path):
        code = ("import json, os, signal, subprocess, sys\n"
                "out = {}\n"
                "try:\n    os.kill(0, signal.SIGUSR1)\n    out['kill 0'] = 'allowed'\n"
                "except OSError as exc:\n    out['kill 0'] = exc.errno\n"
                "try:\n    os.killpg(os.getpgrp(), signal.SIGUSR1)\n    out['killpg own'] = 'allowed'\n"
                "except OSError as exc:\n    out['killpg own'] = exc.errno\n"
                "child = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
                "os.killpg(child.pid, signal.SIGTERM)\n"
                "out['child group'] = child.wait(timeout=20)\n"
                "child = subprocess.Popen(['sleep', '60'])\n"
                "child.kill()\n"
                "out['child'] = child.wait(timeout=20)\n"
                "print(json.dumps(out))\n")
        done, _marker = self._launch(tmp_path, code)
        assert done.returncode == 0, (done.returncode, done.stderr)  # SIGUSR1 never reached either process
        found = json.loads(done.stdout.strip().splitlines()[-1])
        assert found == {"kill 0": errno.EPERM, "killpg own": errno.EPERM, "child group": -signal.SIGTERM,
                         "child": -signal.SIGKILL}, found

    def test_a_probe_child_that_never_answers_is_killed_reaped_and_unavailable(self, monkeypatch):
        monkeypatch.setattr(lx, "PROBE_DEADLINE", 0.5)
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:  # a stuck child: holds the write end and never writes
            os.close(read_fd)
            import time
            time.sleep(60)
            os._exit(0)
        os.close(write_fd)
        import time
        started = time.monotonic()
        why = lx._read_probe_child(pid, read_fd)
        assert time.monotonic() - started < 10 and "timed out" in why
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)  # already reaped

    def test_a_probe_child_that_exits_non_zero_without_a_reason_is_unavailable(self):
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            os.close(write_fd)
            os._exit(1)
        os.close(write_fd)
        assert lx._read_probe_child(pid, read_fd) == "the PID namespace probe did not finish"
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            os.close(write_fd)
            os._exit(0)
        os.close(write_fd)
        assert lx._read_probe_child(pid, read_fd) == ""
    def test_an_orphaned_group_sighup_from_the_kernel_does_not_kill_the_launcher(self, tmp_path):
        # Real-kernel repro (RECHECK-4): process 1 stops child D, B forks C, B calls setpgid(0, 0) and C
        # exits. The group of the launcher is then orphaned with a stopped member, and the kernel sends it
        # SIGHUP and SIGCONT. The launcher parent used to relay that SIGHUP as a kill of the child (-9).
        code = ("import os, signal, sys\n"
                "signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"  # process 1 and its children survive it
                "d = os.fork()\n"
                "if d == 0:\n    os.kill(os.getpid(), signal.SIGSTOP)\n    os._exit(0)\n"
                "os.waitpid(d, os.WUNTRACED)\n"  # D is stopped
                "r, w = os.pipe()\n"
                "b = os.fork()\n"
                "if b == 0:\n"
                "    c = os.fork()\n"
                "    if c == 0:\n        os.close(w)\n        os.read(r, 1)\n        os._exit(0)\n"  # C ends after setpgid
                "    os.setpgid(0, 0)\n"
                "    os.write(w, b'x')\n"
                "    os.waitpid(c, 0)\n"
                "    os._exit(0)\n"
                "os.waitpid(b, 0)\n"
                "import time\n"
                "time.sleep(1.0)\n"  # time for the kernel to deliver the group signal
                "os.kill(d, signal.SIGKILL)\n"
                "os.waitpid(d, 0)\n"
                "print('done')\n")
        done, _marker = self._launch(tmp_path, code)
        assert done.returncode == 0, (done.returncode, done.stderr)  # not -SIGKILL
        assert done.stdout.strip().splitlines()[-1] == "done"

    def test_the_relay_ignores_sighup_and_relays_sigterm_and_sigint_only(self, monkeypatch):
        seen = {}
        monkeypatch.setattr(lx.signal, "signal", lambda sig, handler: seen.__setitem__(sig, handler))
        monkeypatch.setattr(lx.os, "waitpid", lambda pid, flags: (pid, 0))
        monkeypatch.setattr(lx.os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
        with pytest.raises(SystemExit):
            lx._relay_child(12345)
        assert seen[signal.SIGHUP] == signal.SIG_IGN
        assert callable(seen[signal.SIGTERM]) and callable(seen[signal.SIGINT])

    def test_a_probe_pipe_with_a_descriptor_of_1024_or_more_is_read_without_a_crash(self):
        import fcntl
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 1100
        if hard != resource.RLIM_INFINITY and hard <= want:
            pytest.skip("the hard descriptor limit is too low to reach fd 1024")
        resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, want + 10), hard))
        try:
            read_fd, write_fd = os.pipe()
            high = fcntl.fcntl(read_fd, fcntl.F_DUPFD, want)
            os.close(read_fd)
            assert high >= 1024
            pid = os.fork()
            if pid == 0:
                os.close(high)
                os.write(write_fd, b"a reason")
                os._exit(1)
            os.close(write_fd)
            assert lx._read_probe_child(pid, high) == "a reason"  # select() raised ValueError here
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))

    def test_a_wait_that_raises_value_error_counts_as_stuck_and_the_child_is_reaped(self, monkeypatch):
        import select as sel

        def broken():
            raise ValueError("filedescriptor out of range")

        monkeypatch.setattr(sel, "poll", broken)
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            import time
            time.sleep(60)
            os._exit(0)
        os.close(write_fd)
        assert "timed out" in lx._read_probe_child(pid, read_fd)
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)

    def test_the_inner_probe_gets_half_the_deadline_of_the_outer_one(self, monkeypatch):
        import inspect
        assert "_read_probe_child(pid, read_fd, PROBE_DEADLINE / 2)" in inspect.getsource(lx._namespace_child)
        assert "_read_probe_child(pid, read_fd)" in inspect.getsource(lx._probe_namespaces)
        monkeypatch.setattr(lx, "PROBE_DEADLINE", 60.0)
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            os.close(read_fd)
            import time
            time.sleep(60)
            os._exit(0)
        os.close(write_fd)
        import time
        started = time.monotonic()
        assert "timed out" in lx._read_probe_child(pid, read_fd, 0.5)
        assert time.monotonic() - started < 10
    def test_the_launcher_runs_inside_the_bwrap_namespace_of_procguard(self, tmp_path):
        # After the trunk merge procguard runs every gate command inside bwrap, whose binds are nosuid
        # and locked in the nested user namespace. A read-only remount that dropped nosuid got EPERM.
        from redrabbit import procguard
        assert procguard._pidns_available(), "procguard cannot create its bwrap namespace here"
        tree, scratch = tmp_path / "tree", tmp_path / "scratch"
        tree.mkdir()
        scratch.mkdir()
        from redrabbit.hardener.isolation import OsBoundary

        plan = {"version": 1, "platform": "linux", "interpreter_roots": OsBoundary()._interpreter_root_list(),
                "system_roots": [], "read_roots": [str(tree)], "scratch": str(scratch),
                "cwd": str(tree), "supervisor_pid": os.getpid()}
        plan_path, marker = tmp_path / "plan.json", tmp_path / "marker.json"
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        cmd = [sys.executable, "-I", "-S", str(LAUNCHER), "--plan", str(plan_path), "--marker", str(marker),
               "--", sys.executable, "-I", "-c", "print('inside')"]
        done = subprocess.run(procguard._pidns_argv(cmd, tree), capture_output=True, encoding="utf-8",
                              errors="replace", timeout=60, check=False)
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout.strip() == "inside"
        assert json.loads(marker.read_text(encoding="utf-8"))["ok"] is True

    def test_a_read_only_remount_keeps_the_locked_flags_of_the_bind(self, monkeypatch):
        class V:
            f_flag = 0x2 | 0x4 | 0x400 | 0x1  # nosuid, nodev, noatime, read-only
        monkeypatch.setattr(lx.os, "statvfs", lambda path: V())
        assert lx._locked_flags("/x") == lx.MS_NOSUID | lx.MS_NODEV | lx.MS_NOATIME

        def gone(path):
            raise OSError("gone")
        monkeypatch.setattr(lx.os, "statvfs", gone)
        assert lx._locked_flags("/x") == 0
    def test_a_control_child_without_the_launcher_can_do_what_the_sandboxed_one_cannot(self, tmp_path):
        code = ("import os, sys\n"
                "print(os.path.isdir('/home') and bool(os.listdir('/home')) , os.kill(int(sys.argv[1]), 0) is None)\n")
        done = subprocess.run([sys.executable, "-I", "-c", code, str(os.getpid())], capture_output=True,
                              encoding="utf-8", timeout=60)
        assert done.returncode == 0 and done.stdout.split()[1] == "True"  # the same signal works without it

    def test_a_ruleset_that_cannot_be_built_never_starts_the_command(self, tmp_path):
        witness = tmp_path / "ran"
        code = f"open({str(witness)!r}, 'w').write('x')"
        done, marker = self._launch(tmp_path, code, plan_over={"scratch": "relative/path"})
        assert done.returncode == 125 and not witness.exists()
        said = json.loads(marker.read_text(encoding="utf-8"))
        assert said["ok"] is False and "bad rule path" in said["error"]

    def test_protect_supervisor_clears_the_dumpable_flag_of_the_calling_process(self):
        code = ("import ctypes, sys\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from redrabbit.hardener import isolation_linux as lx\n"
                "libc = ctypes.CDLL(None)\n"
                "before = libc.prctl(3, 0, 0, 0, 0)\n"
                "err = lx.protect_supervisor()\n"
                "print(before, libc.prctl(3, 0, 0, 0, 0), repr(err))\n")
        root = str(Path(lx.__file__).resolve().parents[2])
        done = subprocess.run([sys.executable, "-c", code, root], capture_output=True, encoding="utf-8", timeout=60)
        assert done.returncode == 0, done.stderr
        assert done.stdout.split() == ["1", "0", "''"]
        assert "Dumpable" not in done.stdout  # the flag is per process; this one was a child
