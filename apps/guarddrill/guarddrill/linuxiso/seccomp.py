"""A seccomp filter built as classic BPF and installed through ``ctypes``.

Standard library only. This file runs inside the sandbox (bound with ``--ro-bind-data``) and
in tests, so it imports nothing from ``guarddrill`` or ``redrabbit``, and the encoder and the
interpreter work on any host (Windows included). Only ``install`` needs Linux.

Constants and what they were checked against (host headers of the WSL Ubuntu 24.04 image,
task 1.1 of the linux-isolation spec; line numbers are lines of those files):

    linux/bpf_common.h   BPF_LD 0x00 (7)  BPF_JMP 0x05 (12)  BPF_RET 0x06 (13)  BPF_W 0x00 (18)
                         BPF_ABS 0x20 (24)  BPF_JEQ 0x10 (45)  BPF_JGE 0x30 (47)
                         BPF_JSET 0x40 (48)  BPF_K 0x00 (50)  BPF_MAXINSNS 4096 (54)
    linux/filter.h       sock_filter {u16 code; u8 jt; u8 jf; u32 k}  (lines 24 to 28)
                         sock_fprog {u16 len; sock_filter *filter}    (line 31 and 33)
    linux/seccomp.h      SECCOMP_MODE_FILTER 2 (12)  SECCOMP_RET_KILL_PROCESS 0x80000000 (38)
                         SECCOMP_RET_ERRNO 0x00050000 (42)  SECCOMP_RET_ALLOW 0x7fff0000 (46)
                         seccomp_data {int nr; u32 arch; u64 ip; u64 args[6]} (62 to 67):
                         nr at 0, arch at 4, args from 16
    linux/audit.h        AUDIT_ARCH_X86_64 (442) = EM_X86_64 62 | 0x80000000 | 0x40000000
                         AUDIT_ARCH_AARCH64 (390) = EM_AARCH64 183 | 0x80000000 | 0x40000000
                         (``__AUDIT_ARCH_64BIT`` 387, ``__AUDIT_ARCH_LE`` 388;
                         ``EM_X86_64`` and ``EM_AARCH64`` from linux/elf-em.h 31 and 46)
    linux/prctl.h        PR_SET_DUMPABLE 4 (14)  PR_SET_SECCOMP 22 (68)  PR_SET_NO_NEW_PRIVS 38 (175)
    linux/sched.h        CLONE_NEWNS 0x00020000 (20)  CLONE_NEWCGROUP 0x02000000 (28)
                         CLONE_NEWUTS 0x04000000 (29)  CLONE_NEWIPC 0x08000000 (30)
                         CLONE_NEWUSER 0x10000000 (31)  CLONE_NEWPID 0x20000000 (32)
                         CLONE_NEWNET 0x40000000 (33)
    asm/unistd.h (x86_64) __X32_SYSCALL_BIT 0x40000000 (13)
    asm/unistd_64.h      every x86_64 number of ``X86_64`` below (one header line each)
    asm-generic/unistd.h every aarch64 number of ``AARCH64`` below (one header line each)
                         iopl and ioperm are absent from the generic header
    linux/personality.h  PER_LINUX 0 (43)
    bits/socket.h       AF_UNIX 1, AF_INET 2, AF_INET6 10, AF_NETLINK 16
    linux/netlink.h      NETLINK_ROUTE 0

Each number in the two tables was read from the header line that defines it; the same
check is repeated by ``tests/census/test_census_seccomp.py`` against the header text when the
host has the headers.
"""

from __future__ import annotations

import ctypes
import platform
import struct
from collections.abc import Callable, Mapping, Sequence

BPF_LD, BPF_JMP, BPF_RET = 0x00, 0x05, 0x06
BPF_W, BPF_ABS = 0x00, 0x20
BPF_JEQ, BPF_JGE, BPF_JSET = 0x10, 0x30, 0x40
BPF_K = 0x00
LD_ABS = BPF_LD | BPF_W | BPF_ABS
JEQ_K, JGE_K, JSET_K = BPF_JMP | BPF_JEQ | BPF_K, BPF_JMP | BPF_JGE | BPF_K, BPF_JMP | BPF_JSET | BPF_K
RET_K = BPF_RET | BPF_K
BPF_MAXINSNS = 4096

SECCOMP_MODE_FILTER = 2
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_ALLOW = 0x7FFF0000
EPERM, ENOSYS = 1, 38  # Linux values

AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7
X32_SYSCALL_BIT = 0x40000000
PER_LINUX = 0
AF_UNIX, AF_INET, AF_INET6, AF_NETLINK = 1, 2, 10, 16
NETLINK_ROUTE = 0

PR_SET_DUMPABLE, PR_SET_SECCOMP, PR_SET_NO_NEW_PRIVS = 4, 22, 38

OFFSET_NR, OFFSET_ARCH, OFFSET_ARGS = 0, 4, 16

CLONE_NEWNS, CLONE_NEWCGROUP, CLONE_NEWUTS, CLONE_NEWIPC = 0x00020000, 0x02000000, 0x04000000, 0x08000000
CLONE_NEWUSER, CLONE_NEWPID, CLONE_NEWNET = 0x10000000, 0x20000000, 0x40000000
NS_FLAGS = (CLONE_NEWNS | CLONE_NEWCGROUP | CLONE_NEWUTS | CLONE_NEWIPC
            | CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET)

# The one namespace call that is allowed: ``unshare`` with exactly these two flags (a complete
# 64-bit argument), which ``procguard`` uses to give each gate command its own PID namespace
# (``.kiro/specs/containment``, Requirement AC-49). Every other ``unshare`` and every ``clone``
# with a namespace flag stays denied, and so do ``setns``, ``mount``, ``pivot_root`` and
# ``chroot``. The command is started under a second filter that denies even this call.
UNSHARE_PID_USER = CLONE_NEWUSER | CLONE_NEWPID

ARCH_VALUES = {"x86_64": AUDIT_ARCH_X86_64, "aarch64": AUDIT_ARCH_AARCH64}

# Requirement 9.2 followed by the additional privileged and watch calls.
DENIED: tuple[str, ...] = (
    "ptrace", "process_vm_writev", "process_vm_readv", "keyctl", "add_key", "request_key",
    "bpf", "perf_event_open", "userfaultfd", "mount", "umount2", "unshare", "setns",
    "pivot_root", "chroot", "io_uring_setup", "io_uring_enter", "io_uring_register",
    "fsopen", "fsconfig", "fsmount", "fspick", "move_mount", "open_tree", "mount_setattr",
    "syslog", "kexec_load", "kexec_file_load", "init_module", "finit_module", "delete_module",
    "acct", "swapon", "swapoff", "reboot", "iopl", "ioperm", "quotactl", "lookup_dcookie",
    "name_to_handle_at", "open_by_handle_at", "fanotify_init",
)

X86_64: dict[str, int] = {
    "socket": 41, "socketpair": 53,
    "clone": 56, "ptrace": 101, "pivot_root": 155, "chroot": 161, "mount": 165, "umount2": 166,
    "syslog": 103, "personality": 135, "acct": 163, "swapon": 167, "swapoff": 168, "reboot": 169,
    "iopl": 172, "ioperm": 173, "init_module": 175, "delete_module": 176, "quotactl": 179,
    "lookup_dcookie": 212, "kexec_load": 246, "fanotify_init": 300, "name_to_handle_at": 303,
    "open_by_handle_at": 304, "finit_module": 313, "kexec_file_load": 320,
    "add_key": 248, "request_key": 249, "keyctl": 250, "unshare": 272, "perf_event_open": 298,
    "setns": 308, "process_vm_readv": 310, "process_vm_writev": 311, "bpf": 321,
    "userfaultfd": 323, "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432,
    "fspick": 433, "clone3": 435, "mount_setattr": 442,
}
AARCH64: dict[str, int] = {
    "socket": 198, "socketpair": 199,
    "umount2": 39, "mount": 40, "pivot_root": 41, "chroot": 51, "unshare": 97, "ptrace": 117,
    "lookup_dcookie": 18, "quotactl": 60, "acct": 89, "personality": 92, "kexec_load": 104,
    "init_module": 105, "delete_module": 106, "syslog": 116, "reboot": 142, "swapon": 224,
    "swapoff": 225, "fanotify_init": 262, "name_to_handle_at": 264, "open_by_handle_at": 265,
    "finit_module": 273, "kexec_file_load": 294,
    "add_key": 217, "request_key": 218, "keyctl": 219, "clone": 220, "perf_event_open": 241,
    "setns": 268, "process_vm_readv": 270, "process_vm_writev": 271, "bpf": 280,
    "userfaultfd": 282, "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432,
    "fspick": 433, "clone3": 435, "mount_setattr": 442,
}
_TABLES: dict[str, dict[str, int]] = {"x86_64": X86_64, "aarch64": AARCH64}
ABSENT_SYSCALLS = {"x86_64": frozenset(), "aarch64": frozenset({"iopl", "ioperm"})}


class SeccompError(Exception):
    """The filter could not be built or installed. The launch is refused."""


class UnsupportedArch(SeccompError):
    """No table exists for this architecture."""


def syscall_table(arch: str) -> Mapping[str, int]:
    if arch not in _TABLES:
        raise UnsupportedArch("no seccomp table for the architecture %r" % (arch,))
    return _TABLES[arch]


def denied_for_arch(arch: str) -> tuple[str, ...]:
    table = syscall_table(arch)
    return tuple(name for name in DENIED if name in table)


def current_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        return "x86_64"
    if machine in ("arm64", "aarch64"):
        return "aarch64"
    raise UnsupportedArch("the architecture %r has no seccomp table" % machine)


def _ins(code: int, jt: int, jf: int, k: int) -> bytes:
    return struct.pack("=HBBI", code, jt, jf, k & 0xFFFFFFFF)


def build_program(arch: str) -> bytes:
    """The packed ``sock_filter`` array for ``arch``. An unknown denied name is a build error."""
    table = syscall_table(arch)
    for name in (*DENIED, "clone", "clone3", "personality", "socket", "socketpair"):
        if name not in table and name not in ABSENT_SYSCALLS[arch]:
            raise SeccompError("the syscall %s has no number on %s" % (name, arch))
    # Each entry: [code, jt, jf, k]; jt and jf are an int or the name of a label.
    items: list[list] = []
    labels: dict[str, int] = {}

    def emit(code: int, k: int = 0, jt=0, jf=0) -> None:
        items.append([code, jt, jf, k])

    def label(name: str) -> None:
        labels[name] = len(items)

    emit(LD_ABS, OFFSET_ARCH)
    emit(JEQ_K, ARCH_VALUES[arch], 1, 0)
    emit(RET_K, SECCOMP_RET_KILL_PROCESS)
    emit(LD_ABS, OFFSET_NR)
    if arch == "x86_64":
        emit(JGE_K, X32_SYSCALL_BIT, "eperm", 0)
    emit(JEQ_K, table["unshare"], "unshare", 0)
    for name in denied_for_arch(arch):
        emit(JEQ_K, table[name], "eperm", 0)
    emit(JEQ_K, table["socket"], "socket", 0)
    emit(JEQ_K, table["socketpair"], "socket", 0)
    emit(JEQ_K, table["personality"], "personality", 0)
    emit(JEQ_K, table["clone3"], "enosys", 0)
    emit(JEQ_K, table["clone"], "clone", "allow")
    label("socket")
    emit(LD_ABS, OFFSET_ARGS + 4)
    emit(JEQ_K, 0, 0, "eperm")
    emit(LD_ABS, OFFSET_ARGS)
    emit(JEQ_K, AF_UNIX, "allow", 0)
    emit(JEQ_K, AF_INET, "allow", 0)
    emit(JEQ_K, AF_INET6, "allow", 0)
    emit(JEQ_K, AF_NETLINK, 0, "eperm")
    emit(LD_ABS, OFFSET_ARGS + 2 * 8 + 4)
    emit(JEQ_K, 0, 0, "eperm")
    emit(LD_ABS, OFFSET_ARGS + 2 * 8)
    emit(JEQ_K, NETLINK_ROUTE, "allow", "eperm")
    label("personality")
    emit(LD_ABS, OFFSET_ARGS + 4)
    emit(JEQ_K, 0, 0, "eperm")
    emit(LD_ABS, OFFSET_ARGS)
    emit(JEQ_K, PER_LINUX, "allow", "eperm")
    label("unshare")
    emit(LD_ABS, OFFSET_ARGS + 4)
    emit(JEQ_K, 0, 0, "eperm")
    emit(LD_ABS, OFFSET_ARGS)
    emit(JEQ_K, UNSHARE_PID_USER, "allow", "eperm")
    label("clone")
    emit(LD_ABS, OFFSET_ARGS)
    emit(JSET_K, NS_FLAGS, "eperm", "allow")
    label("eperm")
    emit(RET_K, SECCOMP_RET_ERRNO | EPERM)
    label("enosys")
    emit(RET_K, SECCOMP_RET_ERRNO | ENOSYS)
    label("allow")
    emit(RET_K, SECCOMP_RET_ALLOW)
    if len(items) > BPF_MAXINSNS:
        raise SeccompError("the filter has too many instructions")
    out = bytearray()
    for index, (code, jt, jf, k) in enumerate(items):
        offsets = []
        for target in (jt, jf):
            rel = labels[target] - index - 1 if isinstance(target, str) else target
            if not 0 <= rel <= 255:
                raise SeccompError("a jump of the filter is out of range")
            offsets.append(rel)
        out += _ins(code, offsets[0], offsets[1], k)
    return bytes(out)


def decode(program: bytes) -> list[tuple[int, int, int, int]]:
    if len(program) % 8:
        raise SeccompError("the program is not a whole number of instructions")
    return [struct.unpack("=HBBI", program[i:i + 8]) for i in range(0, len(program), 8)]


def interpret(program: bytes, nr: int, arch: int, args: Sequence[int] = (0, 0, 0, 0, 0, 0)) -> int:
    """Run the program over one ``seccomp_data`` and return the action value.

    A small interpreter for the opcodes that ``build_program`` emits; it is used by the tests
    (Property 7) and refuses any other opcode.
    """
    code = decode(program)
    data = bytearray(64)
    struct.pack_into("=iI", data, 0, nr if nr < 0x80000000 else nr - (1 << 32), arch)
    for i, value in enumerate(list(args)[:6]):
        struct.pack_into("=Q", data, OFFSET_ARGS + 8 * i, value & 0xFFFFFFFFFFFFFFFF)
    acc = 0
    pc = 0
    steps = 0
    while pc < len(code):
        steps += 1
        if steps > BPF_MAXINSNS:
            raise SeccompError("the program does not end")
        op, jt, jf, k = code[pc]
        pc += 1
        if op == LD_ABS:
            if k + 4 > len(data):
                raise SeccompError("a load is out of range")
            acc = struct.unpack_from("=I", data, k)[0]
        elif op == RET_K:
            return k
        elif op in (JEQ_K, JGE_K, JSET_K):
            hit = (acc == k) if op == JEQ_K else (acc >= k) if op == JGE_K else bool(acc & k)
            pc += jt if hit else jf
        else:
            raise SeccompError("the opcode 0x%04x is not one the filter uses" % op)
    raise SeccompError("the program ran off its end")


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


Prctl = Callable[..., int]


def _libc_prctl() -> Prctl:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.restype = ctypes.c_int

    def call(option: int, a2=0, a3=0, a4=0, a5=0) -> int:
        def conv(value):
            return value if isinstance(value, ctypes.c_void_p) else ctypes.c_ulong(int(value))

        result = libc.prctl(ctypes.c_int(option), conv(a2), conv(a3), conv(a4), conv(a5))
        return -ctypes.get_errno() if result < 0 else int(result)

    return call


def install(program: bytes, prctl: Prctl | None = None) -> None:
    """``PR_SET_NO_NEW_PRIVS`` then ``PR_SET_SECCOMP``. Raises ``SeccompError`` on any error.

    ``prctl(option, a2, a3, a4, a5)`` returns the result or ``-errno``; it is the injection
    point of the tests. For ``PR_SET_SECCOMP`` the third argument is the address of a
    ``sock_fprog`` (as a ``ctypes.c_void_p``).
    """
    if not program or len(program) % 8:
        raise SeccompError("the program is empty or not a whole number of instructions")
    call = prctl if prctl is not None else _libc_prctl()
    result = call(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
    if result < 0:
        raise SeccompError("PR_SET_NO_NEW_PRIVS failed with errno %d" % -result)
    count = len(program) // 8
    buffer = ctypes.create_string_buffer(program, len(program))
    prog = _SockFprog(count, ctypes.addressof(buffer))
    result = call(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.c_void_p(ctypes.addressof(prog)), 0, 0)
    if result < 0:
        raise SeccompError("PR_SET_SECCOMP failed with errno %d" % -result)
