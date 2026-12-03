"""Linux half of the proof isolation (Requirement 22; design "Mechanism", Linux).

Standard library only, and nothing of ``redrabbit``: ``isolate_launcher.py`` loads this file by
path before any test code is imported, and ``OsBoundary`` imports it on Linux to probe the
kernel. The file imports on every platform; only the functions that make system calls need Linux.

What it applies, in this order, in the launcher's own process (the restriction is inherited by every
thread and every child, and cannot be lifted). No root right and no set-uid binary is used; the one
privilege is the one every unprivileged user has: creating a user namespace of their own.

1. ``setsid()``: a new session and process group, so a group signal of the gate never reaches the
   sandbox by accident and the sandbox has no group of its own with the gate in it.
2. **Private user, mount, network, PID and IPC namespaces** (``unshare(CLONE_NEWUSER | CLONE_NEWNS |
   CLONE_NEWNET | CLONE_NEWPID | CLONE_NEWIPC)`` with the identity uid/gid map). The launcher then forks:
   the child is process 1 of the new PID namespace, becomes the sandbox, and (after the steps below)
   replaces itself with the command; the parent only waits and relays the exit status (a signal death is
   repeated as the same signal; SIGTERM and SIGINT kill the child; SIGHUP is ignored, because the kernel sends it to an orphaned
   process group that holds a stopped member and it is not a request to end the run). A SIGKILL of the whole process
   group (what ``procguard`` sends) reaches both processes; a SIGKILL of the parent alone would leave the
   child running, because the kernel does not deliver a parent-death signal to process 1 of a PID
   namespace. The child pivots with ``pivot_root`` into a fresh ``tmpfs`` root that holds **only** an allowlist:
   the interpreter roots and the fixed system list (read only), ``tree`` and the judge folder (read only),
   ``scratch`` (read and write), the four character devices (``/dev/null``, ``/dev/zero``,
   ``/dev/urandom``, ``/dev/random``) and a **fresh** ``/proc`` that shows only the processes of the new
   PID namespace. Nothing of the host is bound in: no ``/run``, no ``/run/user/<uid>`` (no D-Bus socket,
   no ``XDG_RUNTIME_DIR``), no ``/var/run``, no host ``/tmp``. What each namespace closes:

   - mount: no pathname unix socket of the host exists in the child's file system (the user's systemd
     private socket, the session bus and the docker socket).
   - network: the namespace starts with a down loopback; abstract unix sockets of the host and every TCP
     route do not exist.
   - PID: the gate and its threads have no process or thread id in the child's view, so ``kill`` of a
     thread id of the gate, ``fcntl(F_SETOWN)`` plus ``F_SETSIG`` naming the gate, ``SIGSTOP`` of the
     gate and every ``/proc/<gate>`` path all fail with ``ESRCH``.
   - IPC: SysV shared memory, message queues and semaphores of the host do not exist (a new IPC
     namespace is empty), and POSIX message queues are separate too.

   All of this is independent of the Landlock ABI: it is the same on ABI 3, 4, 5 and 6. The Landlock
   TCP rights (ABI 4) and the signal and abstract-socket scopes (ABI 6) are handled where the kernel
   has them (``handled_masks``) as an extra layer; nothing relies on them.
3. ``prctl(PR_SET_NO_NEW_PRIVS, 1)``: no set-user-id or capability gain through ``execve``.
4. **Landlock** (ABI 3 or higher), a ruleset that handles every file-system right of its ABI (execute,
   read file, read dir, write file, remove, make-*, refer, truncate, and on ABI 5 the device ioctl),
   then grants: read and execute on the interpreter roots and the fixed system list, read on ``tree``
   and on the judge folder, read and write on ``scratch``, the three device files, ``/proc/<own pid>``.
   Nothing else is granted, so ``/home``, ``/root``, ``/mnt``, ``/var``, ``/opt`` and the rest of
   ``/proc`` are denied even though the namespace already hides most of them. Landlock stays the
   primary read/write boundary; the mount namespace is its allowlist for what exists at all.
5. **seccomp** (a filter that ``no_new_privs`` lets an unprivileged process install): ``ptrace``,
   ``tkill``, ``pidfd_getfd``, ``io_uring_setup``/``io_uring_enter``/``io_uring_register`` and the three
   kernel keyring calls ``add_key``, ``request_key`` and ``keyctl`` are refused outright with ``EPERM``
   (``io_uring`` so that no kernel-side socket or file operation can run outside the view of this
   filter; the keyring calls because the session keyring of the gate is inherited by the child, and
   no namespace scopes it). ``socket`` and ``socketpair`` are allowed **only** for ``AF_UNIX``,
   ``AF_INET``, ``AF_INET6`` and ``AF_NETLINK``; every other domain, ``AF_VSOCK`` (a channel to the VM
   host that network namespaces do not scope) included, fails with ``EAFNOSUPPORT``. ``kill`` of ``0`` (the group of process 1, which holds the launcher parent outside the namespace) and
   of ``-1``, and
   the other targeted calls (``tgkill``, ``rt_sigqueueinfo``, ``rt_tgsigqueueinfo``,
   ``process_vm_readv``, ``process_vm_writev``, ``pidfd_open``) are refused for the pids the plan lists
   (none now: the PID namespace hides the gate, and a host pid number would collide with a
   namespace-local pid). A foreign architecture or the x32 system-call range ends the process.

That is how Requirement 22.12 holds on Linux, on every supported Landlock ABI (3 and higher). The
sandboxed process cannot open the gate (it is not in its ``/proc``), cannot signal, stop or kill it
(it has no id for it, by process id, thread id or ``F_SETOWN``), cannot trace it or read its memory
(no id, and seccomp refuses ``ptrace`` and ``process_vm_readv``; the gate also clears its own
dumpable flag, ``protect_supervisor``), cannot reach a host unix socket, a host TCP service, a host
SysV IPC object or the VM host over vsock, and cannot read a key of the gate's keyring. It can still
create a unix, TCP or netlink socket inside its own namespaces (there is nothing outside to reach), and
it can signal and trace its own children. Not closed: the in-process judge-memory reach (task 1.9) and
the origin check. Landlock constants were checked against the kernel headers in
``apps/guarddrill/guarddrill/linuxiso`` (not imported here).
"""
from __future__ import annotations

import ctypes
import errno
import os
import platform
import signal
import stat
import struct
import sys
import tempfile

# --- system calls and constants (x86-64 and arm64) ----------------------------------------

SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446
CREATE_RULESET_VERSION = 1 << 0
RULE_PATH_BENEATH = 1
MIN_ABI = 3  # below 3 a process can truncate a file that it may not open for writing
MAX_ABI = 6

PR_SET_DUMPABLE = 4
PR_GET_SECCOMP = 21
PR_SET_SECCOMP = 22
PR_SET_NO_NEW_PRIVS = 38
PR_GET_NO_NEW_PRIVS = 39
SECCOMP_MODE_FILTER = 2

# Namespace and mount flags (linux/sched.h, linux/mount.h); the same values on x86-64 and arm64.
CLONE_NEWNS = 0x00020000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
CLONE_NEWNET = 0x40000000
ALL_NAMESPACES = CLONE_NEWUSER | CLONE_NEWNS | CLONE_NEWNET | CLONE_NEWPID | CLONE_NEWIPC
MS_NOSUID_NODEV_NOEXEC = 0x2 | 0x4 | 0x8
MS_RDONLY = 0x1
MS_NOSUID = 0x2
MS_NODEV = 0x4
MS_NOEXEC = 0x8
MS_REMOUNT = 0x20
MS_BIND = 0x1000
MS_REC = 0x4000
MS_PRIVATE = 0x40000
MS_NOATIME = 0x400
MS_NODIRATIME = 0x800
MS_RELATIME = 0x200000
# statvfs f_flag bit -> the mount flag a remount must keep (the kernel locks these on a mount that a
# less privileged user namespace inherited, and refuses a remount that clears one with EPERM).
_KEPT_FLAGS = ((0x2, MS_NOSUID), (0x4, MS_NODEV), (0x8, MS_NOEXEC), (0x400, MS_NOATIME),
               (0x800, MS_NODIRATIME), (0x1000, MS_RELATIME))


def _locked_flags(path: str) -> int:
    """The mount flags of ``path`` that a read-only remount must keep (0 when they cannot be read)."""
    try:
        have = os.statvfs(path).f_flag
    except OSError:
        return 0
    return sum(ms for st_bit, ms in _KEPT_FLAGS if have & st_bit)
MNT_DETACH = 0x2
# pivot_root has no portable glibc wrapper, so it is called through ``syscall``.
SYS_PIVOT_ROOT = {"x86_64": 155, "aarch64": 41}

FS = {
    "EXECUTE": 1 << 0, "WRITE_FILE": 1 << 1, "READ_FILE": 1 << 2, "READ_DIR": 1 << 3,
    "REMOVE_DIR": 1 << 4, "REMOVE_FILE": 1 << 5, "MAKE_CHAR": 1 << 6, "MAKE_DIR": 1 << 7,
    "MAKE_REG": 1 << 8, "MAKE_SOCK": 1 << 9, "MAKE_FIFO": 1 << 10, "MAKE_BLOCK": 1 << 11,
    "MAKE_SYM": 1 << 12, "REFER": 1 << 13, "TRUNCATE": 1 << 14, "IOCTL_DEV": 1 << 15,
}
NET = {"BIND_TCP": 1 << 0, "CONNECT_TCP": 1 << 1}
SCOPE = {"ABSTRACT_UNIX_SOCKET": 1 << 0, "SIGNAL": 1 << 1}

# The ABI that added each right.
_FS_ABI = {name: 1 for name in FS}
_FS_ABI.update({"REFER": 2, "TRUNCATE": 3, "IOCTL_DEV": 5})

READ = FS["READ_FILE"] | FS["READ_DIR"]
READ_EXEC = READ | FS["EXECUTE"]
FILE_ONLY = FS["EXECUTE"] | FS["WRITE_FILE"] | FS["READ_FILE"] | FS["TRUNCATE"] | FS["IOCTL_DEV"]
WRITE = (READ | FS["WRITE_FILE"] | FS["REMOVE_DIR"] | FS["REMOVE_FILE"] | FS["MAKE_DIR"] | FS["MAKE_REG"]
         | FS["MAKE_SOCK"] | FS["MAKE_FIFO"] | FS["MAKE_SYM"] | FS["REFER"] | FS["TRUNCATE"])

# The fixed system list (design "Linux fixed system list"): a constant, read and execute. Nothing
# else of ``/etc``, and no ``/home``, ``/root``, ``/mnt``, ``/media``, ``/var`` or ``/opt``.
SYSTEM_PATHS = (
    "/usr", "/bin", "/sbin", "/lib", "/lib64",
    "/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/localtime",
    "/etc/nsswitch.conf", "/etc/passwd", "/etc/group", "/etc/ssl", "/etc/alternatives",
)
DEVICE_RIGHTS = {
    "/dev/null": FS["READ_FILE"] | FS["WRITE_FILE"] | FS["TRUNCATE"],
    "/dev/zero": FS["READ_FILE"],
    "/dev/urandom": FS["READ_FILE"],
    "/dev/random": FS["READ_FILE"],
}

AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
X32_SYSCALL_BIT = 0x40000000

# name -> number, per architecture (asm/unistd_64.h for x86-64, asm-generic/unistd.h for arm64)
SYSCALLS = {
    "x86_64": {"kill": 62, "tkill": 200, "tgkill": 234, "rt_sigqueueinfo": 129, "rt_tgsigqueueinfo": 297,
               "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311,
               "pidfd_send_signal": 424, "pidfd_open": 434, "pidfd_getfd": 438, "socket": 41,
               "socketpair": 53, "add_key": 248, "request_key": 249, "keyctl": 250,
               "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427},
    "aarch64": {"kill": 129, "tkill": 130, "tgkill": 131, "rt_sigqueueinfo": 138, "rt_tgsigqueueinfo": 240,
                "ptrace": 117, "process_vm_readv": 270, "process_vm_writev": 271,
                "pidfd_send_signal": 424, "pidfd_open": 434, "pidfd_getfd": 438, "socket": 198,
                "socketpair": 199, "add_key": 217, "request_key": 218, "keyctl": 219,
                "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427},
}
# Socket domains (same values on x86-64 and arm64). Only these four may be created (RECHECK-2 item 4).
AF_UNIX, AF_INET, AF_INET6, AF_NETLINK, AF_VSOCK = 1, 2, 10, 16, 40
ALLOWED_SOCKET_DOMAINS = (AF_UNIX, AF_INET, AF_INET6, AF_NETLINK)
# ``socket`` and ``socketpair`` take the domain as their first argument; any other domain gets EAFNOSUPPORT.
DOMAIN_FILTERED = ("socket", "socketpair")
# Always refused. ``io_uring_*`` is here so that a ring cannot run a socket, open or connect operation
# in the kernel where this seccomp filter would never see it (RECHECK N1). The keyring calls are here
# because the session keyring is inherited and no namespace scopes it (RECHECK-2 item 3).
REFUSED_ALWAYS = ("ptrace", "tkill", "pidfd_getfd", "io_uring_setup", "io_uring_enter", "io_uring_register",
                  "add_key", "request_key", "keyctl")
# first argument is the target pid or thread-group id
REFUSED_FOR_TARGETS = ("kill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo", "process_vm_readv",
                       "process_vm_writev", "pidfd_open")

# BPF encoding
_LD_W_ABS, _JEQ_K, _JSET_K, _RET_K = 0x20, 0x15, 0x45, 0x06
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_ALLOW = 0x7FFF0000
_OFF_NR, _OFF_ARCH, _OFF_ARG0 = 0, 4, 16
_MAX_INSNS = 4096


class IsolationError(Exception):
    """The Linux sandbox could not be built or applied. The launch is refused."""


# --- the probe ----------------------------------------------------------------------------

def machine() -> str:
    m = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    libc.prctl.restype = ctypes.c_int
    return libc


def _sys(libc, number: int, *args) -> int:
    """Result of a system call, or ``-errno``."""
    conv = []
    for a in args:
        if a is None:
            conv.append(ctypes.c_void_p(None))
        elif isinstance(a, ctypes.Structure):
            conv.append(ctypes.byref(a))
        else:
            conv.append(ctypes.c_long(int(a)))
    result = libc.syscall(ctypes.c_long(number), *conv)
    return -ctypes.get_errno() if result < 0 else int(result)


def _landlock_probe() -> tuple[int, str]:
    """``(abi, "")`` when Landlock and seccomp can enforce the file boundary, else ``(0, why)``.

    Reads the Landlock ABI (``landlock_create_ruleset(NULL, 0, VERSION)``) and asks whether seccomp
    filters are supported (``prctl(PR_GET_SECCOMP)``). It applies nothing to this process.
    """
    if not sys.platform.startswith("linux"):
        return 0, f"not Linux: {sys.platform}"
    if machine() not in AUDIT_ARCH:
        return 0, f"unsupported machine: {machine()}"
    try:
        libc = _libc()
        abi = _sys(libc, SYS_CREATE, None, 0, CREATE_RULESET_VERSION)
    except (OSError, AttributeError) as exc:
        return 0, f"cannot call the kernel: {type(exc).__name__}"
    if abi < 0:
        code = -abi
        name = errno.errorcode.get(code, str(code))
        if code in (errno.ENOSYS, errno.EOPNOTSUPP):
            return 0, f"Landlock is not available in this kernel ({name})"
        return 0, f"landlock_create_ruleset failed ({name})"
    if abi < MIN_ABI:
        return 0, f"Landlock ABI {abi} is below the required ABI {MIN_ABI}"
    if libc.prctl(PR_GET_SECCOMP, 0, 0, 0, 0) < 0:
        return 0, "seccomp filters are not supported by this kernel"
    return min(abi, MAX_ABI), ""


def probe() -> tuple[int, str]:
    """``(abi, "")`` when the kernel can enforce the whole boundary, else ``(0, why)``.

    Landlock and seccomp first (``_landlock_probe``), then the namespaces: a child is forked that
    tries ``unshare`` of the user, mount, network, PID and IPC namespaces, writes the identity maps,
    forks into the new PID namespace and mounts a fresh ``/proc`` there. If
    that fails (unprivileged user namespaces off, ``max_user_namespaces`` zero, a seccomp or
    container policy in the way), the boundary is ``unavailable`` with a reason — never available.
    """
    abi, why = _landlock_probe()
    if abi < MIN_ABI:
        return 0, why
    ns_why = _probe_namespaces()
    if ns_why:
        return 0, ns_why
    return abi, ""


PROBE_DEADLINE = 10.0  # seconds a namespace probe child may take before it is killed


def _read_probe_child(pid: int, read_fd: int, deadline: float | None = None) -> str:
    """Read the reason a probe child writes, with a deadline, and reap the child. ``""`` means it worked.

    A stuck child (it was forked from a multi-threaded process) is killed with SIGKILL, reaped and
    reported as unavailable. A non-zero exit status without a reason is unavailable too. ``deadline``
    (seconds) defaults to ``PROBE_DEADLINE``; the inner probe passes half of it, so a stuck grandchild
    is killed before the outer read gives up and cannot be orphaned past the outer deadline.
    ``poll`` is used instead of ``select`` because ``select`` raises ValueError for a descriptor of 1024
    or more; any OSError or ValueError of the wait counts as stuck.
    """
    import select
    import time
    data = b""
    stuck = False
    end = time.monotonic() + (PROBE_DEADLINE if deadline is None else deadline)
    try:
        poller = select.poll()
        poller.register(read_fd, select.POLLIN)
        while True:
            left = end - time.monotonic()
            if left <= 0:
                stuck = True
                break
            ready = poller.poll(max(int(left * 1000) + 1, 1))
            if not ready:
                stuck = True
                break
            chunk = os.read(read_fd, 256)
            if not chunk:
                break
            data += chunk
    except (OSError, ValueError):
        stuck = True
    finally:
        os.close(read_fd)
    status = -1
    if stuck:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        status = os.waitpid(pid, 0)[1]
    except OSError:
        pass
    if stuck:
        return "the PID namespace probe timed out"
    if data:
        return data.decode("utf-8", "replace")
    if status != 0:
        return "the PID namespace probe did not finish"
    return ""


def _probe_namespaces() -> str:
    """``""`` when the private namespaces of ``enter_namespaces`` can be created, else the reason.

    A child is forked so this process is never moved into a namespace. The child uses a fresh
    ``ctypes`` handle (never the monkeypatchable ``_libc``) and ends with ``os._exit``.
    """
    if not sys.platform.startswith("linux"):
        return "namespaces need Linux"
    try:
        read_fd, write_fd = os.pipe()
        pid = os.fork()
    except OSError as exc:
        return f"cannot fork to probe namespaces: {type(exc).__name__}"
    if pid == 0:  # child
        os.close(read_fd)
        reason = _namespace_child()
        try:
            os.write(write_fd, reason.encode("utf-8", "replace")[:200])
        except OSError:
            pass
        os._exit(0 if not reason else 1)
    os.close(write_fd)
    return _read_probe_child(pid, read_fd)


def _namespace_child() -> str:
    """Run in the forked child: attempt the unshare and the maps. ``""`` on success, else a reason."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError as exc:
        return f"cannot load libc: {type(exc).__name__}"
    uid, gid = os.getuid(), os.getgid()  # before the unshare: afterwards getuid() is the overflow uid
    ctypes.set_errno(0)
    if libc.unshare(ctypes.c_int(ALL_NAMESPACES)) != 0:
        code = ctypes.get_errno()
        name = errno.errorcode.get(code, str(code))
        return f"a user, mount, network, PID or IPC namespace cannot be created (unshare {name}); " \
               "unprivileged user namespaces are off"
    try:
        with open("/proc/self/setgroups", "w", encoding="utf-8") as fh:
            fh.write("deny")
    except OSError:
        pass  # a kernel without setgroups still lets the gid map below decide
    try:
        with open("/proc/self/uid_map", "w", encoding="utf-8") as fh:
            fh.write(f"0 {uid} 1")
        with open("/proc/self/gid_map", "w", encoding="utf-8") as fh:
            fh.write(f"0 {gid} 1")
    except OSError as exc:
        return f"cannot write the uid/gid map in a new user namespace: {type(exc).__name__}"
    # The PID namespace holds only for children: fork one and mount a fresh /proc in it.
    try:
        read_fd, write_fd = os.pipe()
        pid = os.fork()
    except OSError as exc:
        return f"cannot fork into the new PID namespace: {type(exc).__name__}"
    if pid == 0:  # grandchild: process 1 of the new PID namespace
        os.close(read_fd)
        reason = ""
        try:
            _mount(libc, None, "/", None, MS_REC | MS_PRIVATE)
            _mount(libc, "proc", "/proc", "proc", MS_NOSUID_NODEV_NOEXEC)
        except IsolationError as exc:
            reason = f"a fresh /proc cannot be mounted in a PID namespace: {exc}"[:180]
        try:
            os.write(write_fd, reason.encode("utf-8", "replace"))
        except OSError:
            pass
        os._exit(1 if reason else 0)  # a reason that could not be written still fails the probe
    os.close(write_fd)
    return _read_probe_child(pid, read_fd, PROBE_DEADLINE / 2)


# --- rules --------------------------------------------------------------------------------

def handled_masks(abi: int) -> tuple[int, int, int]:
    """``(fs, net, scope)`` bits that a ruleset of ``abi`` handles: every right the ABI knows."""
    fs = 0
    for name, bit in FS.items():
        if _FS_ABI[name] <= abi:
            fs |= bit
    net = (NET["BIND_TCP"] | NET["CONNECT_TCP"]) if abi >= 4 else 0
    scope = (SCOPE["ABSTRACT_UNIX_SOCKET"] | SCOPE["SIGNAL"]) if abi >= 6 else 0
    return fs, net, scope


def attr_size(abi: int) -> int:
    return 24 if abi >= 6 else 16 if abi >= 4 else 8


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64), ("handled_access_net", ctypes.c_uint64),
                ("scoped", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def build_rules(plan: dict, pid: int | None = None, exists=os.path.exists,
                realpath=os.path.realpath) -> list[tuple[str, int]]:
    """``[(path, rights)]`` of the ruleset. Pure apart from the two path functions it is given.

    ``plan`` holds ``interpreter_roots`` and ``system_roots`` (read and execute), ``read_roots`` (read:
    the tree and the judge folder) and ``scratch`` (read and write). The fixed ``SYSTEM_PATHS`` are
    added to the system roots. A path that does not exist is left out; a path that does is resolved
    first (``/bin`` is usually a link to ``/usr/bin``) and listed once, with the widest rights
    of the entries that resolve to it.
    """
    wanted: list[tuple[str, int]] = []
    for path in [*plan.get("interpreter_roots", ()), *plan.get("system_roots", ()), *SYSTEM_PATHS]:
        wanted.append((path, READ_EXEC))
    for path in plan.get("read_roots", ()):
        wanted.append((path, READ))
    scratch = plan.get("scratch")
    if scratch:
        wanted.append((scratch, WRITE))
    for path, rights in DEVICE_RIGHTS.items():
        wanted.append((path, rights))
    wanted.append((f"/proc/{os.getpid() if pid is None else pid}", READ))
    merged: dict[str, int] = {}
    order: list[str] = []
    for path, rights in wanted:
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
            raise IsolationError(f"bad rule path: {path!r}")
        if not exists(path):
            continue
        real = realpath(path)
        if real not in merged:
            order.append(real)
        merged[real] = merged.get(real, 0) | rights
    return [(path, merged[path]) for path in order]


def apply_landlock(rules: list[tuple[str, int]], abi: int) -> None:
    """Create the ruleset, add one rule per path and restrict this process. Never retries with less."""
    libc = _libc()
    fs, net, scope = handled_masks(abi)
    attr = _RulesetAttr(fs, net, scope)
    fd = _sys(libc, SYS_CREATE, attr, attr_size(abi), 0)
    if fd < 0:
        raise IsolationError(f"landlock_create_ruleset failed with errno {-fd}")
    try:
        for path, rights in rules:
            flags = getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
            try:
                parent = os.open(path, flags)
            except OSError as exc:
                raise IsolationError(f"cannot open rule path {path}: {type(exc).__name__}") from None
            try:
                is_dir = stat.S_ISDIR(os.fstat(parent).st_mode)
                access = (rights if is_dir else rights & FILE_ONLY) & fs
                rule = _PathBeneath(access, parent)
                result = _sys(libc, SYS_ADD_RULE, fd, RULE_PATH_BENEATH, rule, 0)
            finally:
                os.close(parent)
            if result < 0:
                raise IsolationError(f"landlock_add_rule failed for {path} with errno {-result}")
        result = _sys(libc, SYS_RESTRICT, fd, 0)
        if result < 0:
            raise IsolationError(f"landlock_restrict_self failed with errno {-result}")
    finally:
        os.close(fd)


# --- the private namespace and the pivoted root (RECHECK N1, N3; RECHECK-2 items 1, 2) ------

def _relay_child(child: int) -> None:
    """Parent side of the PID-namespace fork: wait for ``child`` and end this process like it ended.

    SIGTERM and SIGINT kill the child (process 1 of a PID namespace ignores a signal that has
    no handler, so a polite signal would be lost; SIGKILL and SIGSTOP are the ones it cannot ignore).
    SIGHUP is ignored: when a process group becomes orphaned and holds a stopped member, the kernel
    sends that group SIGHUP and SIGCONT, and a command that moves into a group of its own can trigger
    that, so relaying it would kill a run that did nothing wrong. The launcher runs ``setsid()`` first,
    so it has no controlling terminal and gets no terminal hangup; ``procguard`` ends a run with SIGKILL
    of the group.
    A child that died of a signal is answered with the same signal; a child that exited is answered with
    its status. Never returns.
    """
    def _kill_child(signum, frame):  # noqa: ARG001
        try:
            os.kill(child, signal.SIGKILL)
        except OSError:
            pass

    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    except (OSError, ValueError):
        pass
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _kill_child)
        except (OSError, ValueError):
            pass
    status = None
    while status is None:
        try:
            status = os.waitpid(child, 0)[1]
        except ChildProcessError:
            os._exit(125)
        except InterruptedError:
            continue
    if os.WIFSIGNALED(status):
        sig = os.WTERMSIG(status)
        try:
            signal.signal(sig, signal.SIG_DFL)  # SIGKILL and SIGSTOP refuse a handler: that is fine
        except (OSError, ValueError):
            pass
        try:
            os.kill(os.getpid(), sig)  # always tried, so a SIGKILL death is repeated too
        except OSError:
            pass
        os._exit(128 + sig)
    os._exit(os.WEXITSTATUS(status) if os.WIFEXITED(status) else 125)


def _mount(libc, source: str | None, target: str, fstype: str | None, flags: int,
           data: str | None = None) -> None:
    """One ``mount(2)`` call. Raises ``IsolationError`` with the target and errno on failure."""
    args = (source.encode() if source else None, target.encode(),
            fstype.encode() if fstype else None, ctypes.c_ulong(flags),
            data.encode() if data else None)
    ctypes.set_errno(0)
    if libc.mount(*args) != 0:
        code = ctypes.get_errno()
        raise IsolationError(f"mount of {target} failed (errno {code} {errno.errorcode.get(code, code)})")


def _bind_into(libc, newroot: str, source: str, *, read_only: bool, recursive: bool = True) -> None:
    """Bind ``source`` at the same path under ``newroot``. A symlink source is recreated as a symlink.

    A read-only bind is a bind followed by a remount with ``MS_RDONLY`` (the kernel needs two calls).
    The remount is tried recursively first and then for the top mount only, because a recursive
    read-only remount of a tree with locked submounts (``/dev``) is refused; Landlock enforces the
    read-only policy regardless, so a bind that is only non-recursively read-only is still safe.
    The remount keeps the ``nosuid``, ``nodev``, ``noexec`` and atime flags the bind already has: when
    the gate runs inside ``bwrap`` (``procguard``), every mount is ``nosuid`` and locked, and a remount
    that would clear it is refused with EPERM.
    """
    if not os.path.lexists(source):
        return
    target = newroot + os.path.abspath(source)
    if os.path.islink(source):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            os.symlink(os.readlink(source), target)
        except FileExistsError:
            pass
        return
    if os.path.isdir(source):
        os.makedirs(target, exist_ok=True)
    else:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not os.path.lexists(target):
            open(target, "a", encoding="utf-8").close()
    _mount(libc, source, target, None, MS_BIND | (MS_REC if recursive else 0))
    if read_only:
        base = MS_BIND | MS_REMOUNT | MS_RDONLY | _locked_flags(target)
        try:
            _mount(libc, None, target, None, base | MS_REC)
        except IsolationError:
            _mount(libc, None, target, None, base)


def _mask(libc, newroot: str, path: str) -> None:
    """Cover ``path`` (a copy of a held name) in the new root: an empty read-only folder over a folder,
    ``/dev/null`` over a file. Raises ``IsolationError`` when it cannot, so nothing runs without the mask.

    The cover is a mount of this mount namespace, made before Landlock is applied; Landlock then
    forbids the sandboxed process every mount operation, so the test cannot uncover it. A file
    that is the character device ``/dev/null`` is not a regular file, so no finder lists it as a module.
    """
    if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
        raise IsolationError(f"bad mask path: {path!r}")
    target = newroot + os.path.abspath(path)
    if os.path.islink(target) or not os.path.lexists(target):
        raise IsolationError(f"cannot mask {path}: it is not in the new root")
    if os.path.isdir(target):
        _mount(libc, "tmpfs", target, "tmpfs", MS_RDONLY | MS_NOSUID_NODEV_NOEXEC, "size=4k,mode=0555")
    else:
        _mount(libc, "/dev/null", target, None, MS_BIND)


def _dedupe(paths) -> list[str]:
    """Absolute, de-duplicated paths with any path contained in an earlier one dropped."""
    kept: list[str] = []
    for path in sorted({os.path.abspath(p) for p in paths if isinstance(p, str) and p}, key=len):
        if not any(path == k or path.startswith(k.rstrip("/") + "/") for k in kept):
            kept.append(path)
    return kept


def enter_namespaces(plan: dict) -> dict:
    """Enter private user, mount, network, PID and IPC namespaces and ``pivot_root`` into the allowlisted root.

    Called by ``apply_all`` before Landlock and seccomp. The unshare is followed by a ``fork``: only
    the child is inside the new PID namespace (as its process 1), so **this function returns in the
    child only**. The parent never returns: it waits for the child and ends the process with the
    child's status (``_relay_child``). Everything the brief names is left out of the new root, so no
    host unix socket (pathname or abstract), no network, no SysV IPC object and no process of the host
    (the gate) exists for the child; ``/proc`` is a fresh mount of the new PID namespace. The open
    launcher descriptors (the marker) survive ``pivot_root``: a descriptor is not a path.
    Raises ``IsolationError`` on any failure, so the launcher refuses and runs nothing.
    """
    arch = machine()
    if arch not in SYS_PIVOT_ROOT:
        raise IsolationError(f"unsupported machine for pivot_root: {arch}")
    libc = _libc()
    uid, gid = os.getuid(), os.getgid()
    ctypes.set_errno(0)
    if libc.unshare(ctypes.c_int(ALL_NAMESPACES)) != 0:
        code = ctypes.get_errno()
        raise IsolationError(f"unshare(user+mount+net+pid+ipc) failed (errno {code} "
                             f"{errno.errorcode.get(code, code)})")
    try:
        with open("/proc/self/setgroups", "w", encoding="utf-8") as fh:
            fh.write("deny")
    except OSError:
        pass
    try:
        with open("/proc/self/uid_map", "w", encoding="utf-8") as fh:
            fh.write(f"0 {uid} 1")
        with open("/proc/self/gid_map", "w", encoding="utf-8") as fh:
            fh.write(f"0 {gid} 1")
    except OSError as exc:
        raise IsolationError(f"cannot write the uid/gid map: {type(exc).__name__}") from None

    # CLONE_NEWPID applies to children only: fork. The parent stays outside, relays the exit status and
    # never returns; the child is process 1 of the new PID namespace and carries on to build the sandbox.
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        child = os.fork()
    except OSError as exc:
        raise IsolationError(f"cannot fork into the new PID namespace: {type(exc).__name__}") from None
    if child != 0:
        _relay_child(child)  # never returns

    parent = plan.get("newroot_parent")
    if not isinstance(parent, str) or not os.path.isdir(parent):
        parent = tempfile.gettempdir()
    try:
        newroot = tempfile.mkdtemp(prefix="rr-root-", dir=parent)
    except OSError as exc:
        raise IsolationError(f"cannot make the new root: {type(exc).__name__}") from None

    # Do not let our mount changes propagate back to the host, then lay the fresh root.
    _mount(libc, None, "/", None, MS_REC | MS_PRIVATE)
    _mount(libc, "tmpfs", newroot, "tmpfs", 0)

    ro_sources = _dedupe([*plan.get("interpreter_roots", ()), *plan.get("system_roots", ()),
                          *SYSTEM_PATHS, *plan.get("read_roots", ())])
    for source in ro_sources:
        _bind_into(libc, newroot, source, read_only=True)
    for device in DEVICE_RIGHTS:
        _bind_into(libc, newroot, device, read_only=False, recursive=False)
    for masked in plan.get("masked", ()):  # the copies of held names outside the tree (Requirement 22.13)
        _mask(libc, newroot, masked)
    # A fresh proc of the new PID namespace (never a bind of the host /proc, which would show the gate).
    os.makedirs(newroot + "/proc", exist_ok=True)
    _mount(libc, "proc", newroot + "/proc", "proc", MS_NOSUID_NODEV_NOEXEC)
    scratch = plan.get("scratch")
    if isinstance(scratch, str) and os.path.isdir(scratch):
        target = newroot + os.path.abspath(scratch)
        os.makedirs(target, exist_ok=True)
        _mount(libc, scratch, target, None, MS_BIND | MS_REC)

    old = os.path.join(newroot, "oldroot")
    os.makedirs(old, exist_ok=True)
    ctypes.set_errno(0)
    if libc.syscall(ctypes.c_long(SYS_PIVOT_ROOT[arch]), ctypes.c_char_p(newroot.encode()),
                    ctypes.c_char_p(old.encode())) != 0:
        code = ctypes.get_errno()
        raise IsolationError(f"pivot_root failed (errno {code} {errno.errorcode.get(code, code)})")
    os.chdir("/")
    ctypes.set_errno(0)
    if libc.umount2(b"/oldroot", ctypes.c_int(MNT_DETACH)) != 0:
        code = ctypes.get_errno()
        raise IsolationError(f"detaching the old root failed (errno {code})")
    try:
        os.rmdir("/oldroot")
    except OSError:
        pass
    cwd = plan.get("cwd")
    try:
        os.chdir(cwd if isinstance(cwd, str) and cwd else "/")
    except OSError as exc:
        raise IsolationError(f"cannot enter the working directory after pivot: {type(exc).__name__}") from None
    return {"namespaces": "user+mount+net+pid+ipc", "root": "pivot_root"}


# --- seccomp ------------------------------------------------------------------------------

def _ins(code: int, jt: int, jf: int, k: int) -> bytes:
    return struct.pack("=HBBI", code, jt, jf, k & 0xFFFFFFFF)


def build_seccomp(arch_name: str, deny_pids: list[int], deny_pgids: list[int]) -> bytes:
    """The BPF program (a bytes string of 8-byte instructions).

    Allows everything except: a foreign architecture and, on x86-64, the x32 range (the process is
    ended); ``REFUSED_ALWAYS`` (``ptrace``, ``tkill``, ``pidfd_getfd``, the three ``io_uring`` calls and
    ``add_key``, ``request_key``, ``keyctl``: ``EPERM``); ``socket`` and ``socketpair`` for any domain
    outside ``ALLOWED_SOCKET_DOMAINS`` (``EAFNOSUPPORT``); and ``REFUSED_FOR_TARGETS`` when the first
    argument is one of ``deny_pids``, ``0`` (the group of process 1, which holds the launcher parent
    outside the namespace), ``-1`` or ``-pgid`` of ``deny_pgids`` (``EPERM``). The namespaces,
    not a syscall rule, close the routes a permitted socket could open (RECHECK N1, N3); the domain
    list closes the ones no namespace scopes (``AF_VSOCK``). A scalar argument is compared by its low 32
    bits, the way the kernel reads it.
    """
    if arch_name not in AUDIT_ARCH:
        raise IsolationError(f"unsupported machine: {arch_name}")
    numbers = SYSCALLS[arch_name]
    values = sorted({p & 0xFFFFFFFF for p in deny_pids if p > 0}
                    | {(-g) & 0xFFFFFFFF for g in deny_pgids if g > 0} | {0, 0xFFFFFFFF})
    prog: list[list] = []

    def emit(code, k, jt=0, jf=0):
        prog.append([code, jt, jf, k])
        return len(prog) - 1

    emit(_LD_W_ABS, _OFF_ARCH)
    j_arch = emit(_JEQ_K, AUDIT_ARCH[arch_name])
    emit(_RET_K, SECCOMP_RET_KILL_PROCESS)
    prog[j_arch][1] = 1  # equal: skip the kill
    prog[j_arch][2] = 0
    emit(_LD_W_ABS, _OFF_NR)
    if arch_name == "x86_64":
        j = emit(_JSET_K, X32_SYSCALL_BIT)
        emit(_RET_K, SECCOMP_RET_KILL_PROCESS)
        prog[j][1] = 0
        prog[j][2] = 1  # not set: skip the kill
    for name in REFUSED_ALWAYS:
        j = emit(_JEQ_K, numbers[name])
        prog[j][1] = 0
        prog[j][2] = 1
        emit(_RET_K, SECCOMP_RET_ERRNO | errno.EPERM)
    # The accumulator still holds the syscall number here. A targeted syscall -> the pid check;
    # anything else -> allow. The pid tail loads arg0 for itself.
    targeted = [numbers[n] for n in REFUSED_FOR_TARGETS]
    check_jumps = [emit(_JEQ_K, nr) for nr in targeted]
    domain_jumps = [emit(_JEQ_K, numbers[n]) for n in DOMAIN_FILTERED]
    emit(_RET_K, SECCOMP_RET_ALLOW)
    domain_at = len(prog)
    emit(_LD_W_ABS, _OFF_ARG0)
    allow_jumps = [emit(_JEQ_K, d) for d in ALLOWED_SOCKET_DOMAINS]
    emit(_RET_K, SECCOMP_RET_ERRNO | errno.EAFNOSUPPORT)
    allow_at = len(prog)
    emit(_RET_K, SECCOMP_RET_ALLOW)
    for pos in allow_jumps:
        prog[pos][1] = allow_at - pos - 1  # an allowed domain
        prog[pos][2] = 0
    for pos in domain_jumps:
        prog[pos][1] = domain_at - pos - 1  # socket / socketpair: the domain check
        prog[pos][2] = 0
    check_at = len(prog)
    emit(_LD_W_ABS, _OFF_ARG0)
    for v in values:
        j = emit(_JEQ_K, v)
        prog[j][1] = 0
        prog[j][2] = 1
        emit(_RET_K, SECCOMP_RET_ERRNO | errno.EPERM)
    emit(_RET_K, SECCOMP_RET_ALLOW)
    for pos in check_jumps:
        prog[pos][1] = check_at - pos - 1  # a targeted syscall: jump to the pid check
        prog[pos][2] = 0
    if len(prog) > _MAX_INSNS:
        raise IsolationError("seccomp program is too long")
    return b"".join(_ins(c, jt, jf, k) for c, jt, jf, k in prog)


def run_filter(program: bytes, nr: int, arch: int, args=(0, 0, 0, 0, 0, 0)) -> int:
    """Interpret ``program`` over one system call and return the action value. For tests and review."""
    data = struct.pack("=iI", nr, arch) + struct.pack("=Q", 0) + b"".join(
        struct.pack("=Q", a & 0xFFFFFFFFFFFFFFFF) for a in args)
    insns = [struct.unpack_from("=HBBI", program, off) for off in range(0, len(program), 8)]
    acc, pc = 0, 0
    for _ in range(_MAX_INSNS + 1):
        code, jt, jf, k = insns[pc]
        if code == _LD_W_ABS:
            acc = struct.unpack_from("=I", data, k)[0]
            pc += 1
        elif code == _JEQ_K:
            pc += 1 + (jt if acc == k else jf)
        elif code == _JSET_K:
            pc += 1 + (jt if acc & k else jf)
        elif code == _RET_K:
            return k
        else:
            raise IsolationError(f"unknown opcode {code:#x}")
    raise IsolationError("filter does not end")


class _SockFilter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte),
                ("k", ctypes.c_uint32)]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def apply_seccomp(program: bytes) -> None:
    """Install the filter in this process (``no_new_privs`` must be set first)."""
    count = len(program) // 8
    filters = (_SockFilter * count).from_buffer_copy(program)
    prog = _SockFprog(count, ctypes.cast(filters, ctypes.POINTER(_SockFilter)))
    libc = _libc()
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(prog), 0, 0) != 0:
        raise IsolationError(f"seccomp filter refused (errno {ctypes.get_errno()})")


# --- the gate's side ----------------------------------------------------------------------

def ancestors(pid: int | None = None, limit: int = 32) -> tuple[list[int], list[int]]:
    """``(pids, pgids)`` of ``pid`` (default this process) and each ancestor up to pid 1."""
    pids: list[int] = []
    pgids: list[int] = []
    cur = os.getpid() if pid is None else pid
    for _ in range(limit):
        if cur <= 0 or cur in pids:
            break
        pids.append(cur)
        try:
            pgids.append(os.getpgid(cur))
        except OSError:
            pass
        try:
            with open(f"/proc/{cur}/stat", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            cur = int(text.rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return pids, sorted(set(pgids))


def protect_supervisor() -> str:
    """Clear this process's dumpable flag so that no other process of the user can attach to it or
    read ``/proc/<pid>/mem``. Called once by ``OsBoundary.start`` in the gate's own process.
    Returns ``""`` or the reason it could not."""
    try:
        if _libc().prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            return f"prctl(PR_SET_DUMPABLE) failed (errno {ctypes.get_errno()})"
    except (OSError, AttributeError) as exc:
        return f"prctl(PR_SET_DUMPABLE) failed: {type(exc).__name__}"
    return ""


def apply_all(plan: dict) -> dict:
    """Apply the whole sandbox to this process and return what was applied (for the launch marker).

    Raises ``IsolationError`` for anything that is not applied; the launcher then refuses to run the
    command. The order is: setsid, build the seccomp program, enter the namespaces (fork into the PID
    namespace; the parent relays the exit status and never returns) and pivot, then Landlock and seccomp
    on top, in the child.
    """
    abi, why = _landlock_probe()
    if abi < MIN_ABI:
        raise IsolationError(why or "Landlock is not available")
    arch = machine()
    try:
        os.setsid()
    except OSError as exc:
        if os.getpgrp() != os.getpid():  # not already the leader of a group of its own
            raise IsolationError(f"setsid failed: {type(exc).__name__}") from None
    # The gate and every ancestor are outside the new PID namespace, so the child has no id for them and
    # a host pid number in the filter could only collide with a namespace-local pid: the list is empty.
    pids: list[int] = []
    pgids: list[int] = []
    program = build_seccomp(arch, pids, pgids)
    ns = enter_namespaces(plan)  # returns in the child (process 1 of the new PID namespace) only
    rules = build_rules(plan)
    libc = _libc()
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise IsolationError(f"PR_SET_NO_NEW_PRIVS failed (errno {ctypes.get_errno()})")
    apply_landlock(rules, abi)
    apply_seccomp(program)
    if libc.prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) != 1:
        raise IsolationError("no_new_privs is not set after the sandbox was applied")
    return {"mechanism": f"userns+mountns+netns+pidns+ipcns+landlock-abi{abi}+seccomp+no_new_privs+setsid",
            "abi": abi, "namespaces": ns["namespaces"], "rules": len(rules), "masks": len(plan.get("masked", ())),
            "protected_pids": len(pids), "protected_groups": len(pgids)}
