"""The seccomp encoder, the denied set, the architectures and the model (pure; any host).

Property 7 compares the encoded BPF program with a model through ``seccomp.interpret``.
A fake ``prctl`` stands in for the kernel where a test installs the filter.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

import _linuxiso_support as ls
from guarddrill.linuxiso import guest, seccomp

SOURCE = Path(seccomp.__file__)
EPERM = seccomp.SECCOMP_RET_ERRNO | 1
ENOSYS = seccomp.SECCOMP_RET_ERRNO | 38
ALLOW = seccomp.SECCOMP_RET_ALLOW
KILL = seccomp.SECCOMP_RET_KILL_PROCESS
ARCHS = ("x86_64", "aarch64")
EXPECTED_DENIED = (
    "ptrace", "process_vm_writev", "process_vm_readv", "keyctl", "add_key", "request_key", "bpf",
    "perf_event_open", "userfaultfd", "mount", "umount2", "unshare", "setns", "pivot_root",
    "chroot", "io_uring_setup", "io_uring_enter", "io_uring_register", "fsopen", "fsconfig",
    "fsmount", "fspick", "move_mount", "open_tree", "mount_setattr", "syslog", "kexec_load",
    "kexec_file_load", "init_module", "finit_module", "delete_module", "acct", "swapon", "swapoff",
    "reboot", "iopl", "ioperm", "quotactl", "lookup_dcookie", "name_to_handle_at",
    "open_by_handle_at", "fanotify_init")

# Independently transcribed from the installed x86-64 and asm-generic headers.
REVIEW_NUMBERS = {
    "x86_64": {"syslog": 103, "kexec_load": 246, "kexec_file_load": 320,
               "init_module": 175, "finit_module": 313, "delete_module": 176,
               "acct": 163, "swapon": 167, "swapoff": 168, "reboot": 169,
               "iopl": 172, "ioperm": 173, "quotactl": 179, "lookup_dcookie": 212,
               "name_to_handle_at": 303, "open_by_handle_at": 304, "fanotify_init": 300},
    "aarch64": {"syslog": 116, "kexec_load": 104, "kexec_file_load": 294,
                "init_module": 105, "finit_module": 273, "delete_module": 106,
                "acct": 89, "swapon": 224, "swapoff": 225, "reboot": 142,
                "quotactl": 60, "lookup_dcookie": 18, "name_to_handle_at": 264,
                "open_by_handle_at": 265, "fanotify_init": 262},
}

SOCKET_NUMBERS = [
    ("x86_64", "socket", 41), ("x86_64", "socketpair", 53),
    ("aarch64", "socket", 198), ("aarch64", "socketpair", 199),
]


@pytest.mark.parametrize("arch,name,number", SOCKET_NUMBERS)
def test_socket_calls_deny_every_other_address_family(arch, name, number) -> None:
    program = seccomp.build_program(arch)
    for domain in (*range(256), 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
        if domain in (1, 2, 10, 16):
            continue
        action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (domain, 1, 0))
        assert action == EPERM, (arch, name, domain, action)
    assert seccomp.syscall_table(arch)[name] == number


@pytest.mark.parametrize("arch,name,number", SOCKET_NUMBERS)
def test_socket_calls_reject_high_word_family_aliases(arch, name, number) -> None:
    program = seccomp.build_program(arch)
    for high in (1, 0x80000000, 0xFFFFFFFF):
        for low in (1, 2, 10, 16, 40):
            domain = high << 32 | low
            action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (domain, 1, 0))
            assert action == EPERM, (arch, name, domain, action)


@pytest.mark.parametrize("arch,name,number", SOCKET_NUMBERS)
def test_netlink_calls_reject_every_nonzero_protocol_word(arch, name, number) -> None:
    program = seccomp.build_program(arch)
    for protocol in (1, 2, 15, 0xFFFFFFFF, 1 << 32, 0x8000000000000000,
                     0xFFFFFFFF00000000, 0xFFFFFFFFFFFFFFFF):
        action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (16, 3, protocol))
        assert action == EPERM, (arch, name, protocol, action)


@pytest.mark.parametrize("arch,name,number", SOCKET_NUMBERS)
def test_socket_standard_families_control(arch, name, number) -> None:
    program = seccomp.build_program(arch)
    for domain in (1, 2, 10, 16):
        for kind in (1, 2, 3, 1 | 0x80000, 2 | 0x800):
            action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (domain, kind, 0))
            assert action == ALLOW, (arch, name, domain, kind, action)


@pytest.mark.parametrize("arch,name,number", [
    (arch, name, number) for arch, numbers in REVIEW_NUMBERS.items()
    for name, number in numbers.items()
])
def test_review_calls_are_denied_on_each_architecture(arch, name, number) -> None:
    program = seccomp.build_program(arch)
    assert seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch]) == EPERM
    assert seccomp.syscall_table(arch)[name] == number


@pytest.mark.parametrize("arch,number", [("x86_64", 135), ("aarch64", 92)])
@pytest.mark.parametrize("value", [0, 1, 0x400000, 0xFFFFFFFF, 1 << 32,
                                   0xFFFFFFFF00000000, 0xFFFFFFFFFFFFFFFF])
def test_personality_only_allows_exactly_zero(arch, number, value) -> None:
    program = seccomp.build_program(arch)
    action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (value,))
    assert action == (ALLOW if value == 0 else EPERM)


@pytest.mark.parametrize("arch,number", [("x86_64", 135), ("aarch64", 92)])
@given(value=st.integers(min_value=0, max_value=2**64 - 1))
def test_personality_matches_a_64_bit_model(arch, number, value) -> None:
    program = seccomp.build_program(arch)
    action = seccomp.interpret(program, number, seccomp.ARCH_VALUES[arch], (value,))
    assert action == (ALLOW if value == 0 else EPERM)


def test_module_imports_standard_library_only() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            names.add((node.module or "").split(".")[0])
    assert names <= {"ctypes", "platform", "struct", "collections", "__future__"}, names


@pytest.mark.parametrize("arch", ARCHS)
def test_program_encoding(arch: str) -> None:
    program = seccomp.build_program(arch)
    assert len(program) % 8 == 0 and 0 < len(program) // 8 < seccomp.BPF_MAXINSNS
    first = seccomp.decode(program)[0]
    assert first == (seccomp.LD_ABS, 0, 0, seccomp.OFFSET_ARCH)
    assert seccomp.decode(program)[-1] == (seccomp.RET_K, 0, 0, ALLOW)
    assert seccomp.build_program(arch) == program


def test_constants_match_the_kernel_headers_in_the_task() -> None:
    assert seccomp.AUDIT_ARCH_X86_64 == (62 | 0x80000000 | 0x40000000)
    assert seccomp.AUDIT_ARCH_AARCH64 == (183 | 0x80000000 | 0x40000000)
    assert (seccomp.SECCOMP_RET_ERRNO, seccomp.SECCOMP_RET_ALLOW) == (0x00050000, 0x7FFF0000)
    assert seccomp.SECCOMP_RET_KILL_PROCESS == 0x80000000 and seccomp.SECCOMP_MODE_FILTER == 2
    assert (seccomp.PR_SET_DUMPABLE, seccomp.PR_SET_SECCOMP, seccomp.PR_SET_NO_NEW_PRIVS) == (4, 22, 38)
    assert seccomp.NS_FLAGS == 0x7E020000 and seccomp.X32_SYSCALL_BIT == 0x40000000


def test_denied_set_is_complete() -> None:
    assert seccomp.DENIED == EXPECTED_DENIED
    for arch in ARCHS:
        table = seccomp.syscall_table(arch)
        absent = seccomp.ABSENT_SYSCALLS[arch]
        assert all(name in table or name in absent for name in (*EXPECTED_DENIED, "clone", "clone3"))
        assert table["clone3"] == 435
        for name in EXPECTED_DENIED:
            if name in absent:
                assert name not in table
                continue
            program = seccomp.build_program(arch)
            assert seccomp.interpret(program, table[name], seccomp_arch(arch)) == EPERM, name


def seccomp_arch(arch: str) -> int:
    return seccomp.ARCH_VALUES[arch]


def _read_header_numbers(path: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"#define\s+__NR(?:3264)?_(\w+)\s+(\d+)\s*$", line)
        if match:
            found[match.group(1)] = int(match.group(2))
    return found


@pytest.mark.parametrize("arch,header", [
    ("x86_64", "/usr/include/x86_64-linux-gnu/asm/unistd_64.h"),
    ("aarch64", "/usr/include/asm-generic/unistd.h"),
])
def test_table_numbers_equal_the_kernel_header(arch: str, header: str) -> None:
    if not os.path.exists(header):
        pytest.skip("kernel headers are not installed on this host")
    numbers = _read_header_numbers(header)
    for name, number in seccomp.syscall_table(arch).items():
        assert numbers.get(name) == number, (arch, name)
    assert all(name not in numbers for name in seccomp.ABSENT_SYSCALLS[arch])


def test_architecture_absences_are_explicit() -> None:
    assert seccomp.ABSENT_SYSCALLS == {
        "x86_64": frozenset(), "aarch64": frozenset({"iopl", "ioperm"})}
    assert not (seccomp.ABSENT_SYSCALLS["aarch64"] & seccomp.AARCH64.keys())


def test_x32_numbers_are_denied() -> None:
    program = seccomp.build_program("x86_64")
    for nr in (seccomp.X32_SYSCALL_BIT, seccomp.X32_SYSCALL_BIT | 1, seccomp.X32_SYSCALL_BIT | 4000):
        assert seccomp.interpret(program, nr, seccomp.AUDIT_ARCH_X86_64) == EPERM
    assert seccomp.interpret(program, 0, seccomp.AUDIT_ARCH_X86_64) == ALLOW
    arm = seccomp.build_program("aarch64")
    assert seccomp.interpret(arm, 0x40000000, seccomp.AUDIT_ARCH_AARCH64) == ALLOW


def test_unknown_architecture_refuses_to_build(monkeypatch) -> None:
    with pytest.raises(seccomp.UnsupportedArch):
        seccomp.build_program("riscv64")
    monkeypatch.setattr(seccomp.platform, "machine", lambda: "riscv64")
    with pytest.raises(seccomp.UnsupportedArch):
        seccomp.current_arch()
    monkeypatch.setattr(seccomp.platform, "machine", lambda: "AMD64")
    assert seccomp.current_arch() == "x86_64"
    monkeypatch.setattr(seccomp.platform, "machine", lambda: "arm64")
    assert seccomp.current_arch() == "aarch64"


def test_unknown_denied_name_is_a_build_error(monkeypatch) -> None:
    monkeypatch.setattr(seccomp, "DENIED", (*seccomp.DENIED, "no_such_call"))
    with pytest.raises(seccomp.SeccompError):
        seccomp.build_program("x86_64")


def test_foreign_arch_is_killed() -> None:
    assert seccomp.interpret(seccomp.build_program("x86_64"), 0, seccomp.AUDIT_ARCH_AARCH64) == KILL
    assert seccomp.interpret(seccomp.build_program("aarch64"), 0, seccomp.AUDIT_ARCH_X86_64) == KILL
    assert seccomp.interpret(seccomp.build_program("x86_64"), 0, 0) == KILL


@pytest.mark.parametrize("arch", ARCHS)
def test_clone_flags_and_clone3(arch: str) -> None:
    program, table, value = seccomp.build_program(arch), seccomp.syscall_table(arch), seccomp_arch(arch)
    for flag in (seccomp.CLONE_NEWNS, seccomp.CLONE_NEWCGROUP, seccomp.CLONE_NEWUTS,
                 seccomp.CLONE_NEWIPC, seccomp.CLONE_NEWUSER, seccomp.CLONE_NEWPID,
                 seccomp.CLONE_NEWNET):
        assert seccomp.interpret(program, table["clone"], value, (flag | 17, 0, 0, 0, 0, 0)) == EPERM
    for flags in (0, 17, 0x00003D0F00, 0x7D0F00):
        assert seccomp.interpret(program, table["clone"], value, (flags, 0, 0, 0, 0, 0)) == ALLOW
    assert seccomp.interpret(program, table["clone3"], value) == ENOSYS


@pytest.mark.parametrize("arch", ARCHS)
@given(nr=st.integers(0, 700), flags=st.integers(0, 2**32 - 1), x32=st.booleans())
def test_bpf_program_matches_a_model(arch: str, nr: int, flags: int, x32: bool) -> None:
    """Property 7."""
    program, table = seccomp.build_program(arch), seccomp.syscall_table(arch)
    number = nr | (seccomp.X32_SYSCALL_BIT if x32 and arch == "x86_64" else 0)
    got = seccomp.interpret(program, number, seccomp_arch(arch), (flags, 0, 0, 0, 0, 0))
    by_number = {v: k for k, v in table.items()}
    name = by_number.get(number)
    if arch == "x86_64" and number >= seccomp.X32_SYSCALL_BIT:
        want = EPERM
    elif name == "unshare":
        want = ALLOW if flags == seccomp.UNSHARE_PID_USER else EPERM
    elif name in seccomp.DENIED:
        want = EPERM
    elif name == "clone3":
        want = ENOSYS
    elif name == "clone":
        want = EPERM if flags & seccomp.NS_FLAGS else ALLOW
    elif name == "personality":
        want = EPERM if flags else ALLOW
    elif name in ("socket", "socketpair"):
        want = ALLOW if flags in (1, 2, 10, 16) else EPERM
    else:
        want = ALLOW
    assert got == want


def test_interpreter_refuses_other_opcodes() -> None:
    with pytest.raises(seccomp.SeccompError):
        seccomp.interpret(seccomp._ins(0x07, 0, 0, 0), 0, 0)
    with pytest.raises(seccomp.SeccompError):
        seccomp.decode(b"\x00" * 7)


# ---------------------------------------------------------------- install and the shim


def test_install_order_and_failure_refuses() -> None:
    program = seccomp.build_program("x86_64")
    fake = ls.FakePrctl()
    seccomp.install(program, fake)
    assert [c[0] for c in fake.calls] == [seccomp.PR_SET_NO_NEW_PRIVS, seccomp.PR_SET_SECCOMP]
    with pytest.raises(seccomp.SeccompError):
        seccomp.install(program, ls.FakePrctl(fail_option=seccomp.PR_SET_SECCOMP))
    with pytest.raises(seccomp.SeccompError):
        seccomp.install(program, ls.FakePrctl(fail_option=seccomp.PR_SET_NO_NEW_PRIVS))
    with pytest.raises(seccomp.SeccompError):
        seccomp.install(b"", fake)


def _context(mode: str) -> guest.Context:
    ctx = guest.Context(["--bridge-fd", "9", "--mode", mode, "--", "true"])
    ctx.program = seccomp.build_program("x86_64")
    ctx.arch = "x86_64"
    return ctx


def test_install_failure_refuses() -> None:
    ctx = _context("required")
    ctx.prctl = ls.FakePrctl(fail_option=seccomp.PR_SET_SECCOMP)
    with pytest.raises(guest.Refuse):
        guest.step_seccomp(ctx)


def test_filter_is_the_same_in_opt_out() -> None:
    seen = []
    for mode in ("required", "opt-out"):
        ctx = _context(mode)
        ctx.prctl = lambda option, a2=0, a3=0, a4=0, a5=0: (seen.append((option, a2)) or 0)
        guest.step_seccomp(ctx)
    assert seen[:2] == seen[2:]
    assert _context("required").program == _context("opt-out").program


def test_seccomp_record_content() -> None:
    ctx = _context("required")
    sent = []
    ctx.send = lambda kind, **fields: sent.append((kind, fields))
    guest.step_report_seccomp(ctx)
    assert sent == [("seccomp", {"arch": "x86_64", "denied": list(seccomp.DENIED),
                                  "clone3": "ENOSYS"})]


def test_aarch64_seccomp_record_omits_absent_syscalls() -> None:
    ctx = _context("required")
    ctx.arch = "aarch64"
    ctx.program = seccomp.build_program(ctx.arch)
    sent = []
    ctx.send = lambda kind, **fields: sent.append((kind, fields))
    guest.step_report_seccomp(ctx)
    expected = [name for name in EXPECTED_DENIED if name not in ("iopl", "ioperm")]
    assert sent == [("seccomp", {"arch": "aarch64", "denied": expected, "clone3": "ENOSYS"})]
