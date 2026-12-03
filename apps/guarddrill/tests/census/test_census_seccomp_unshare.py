"""The one namespace call the outer filter allows (pure; any host).

``procguard`` gives each gate command its own PID namespace with
``unshare(CLONE_NEWUSER | CLONE_NEWPID)`` (``.kiro/specs/containment``, AC-49). The filter lets
that exact argument through and nothing else: every other ``unshare``, ``clone`` with any
namespace flag, ``clone3``, ``setns``, ``mount``, ``pivot_root`` and ``chroot`` stays denied.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.linuxiso import seccomp

EPERM = seccomp.SECCOMP_RET_ERRNO | 1
ENOSYS = seccomp.SECCOMP_RET_ERRNO | 38
ALLOW = seccomp.SECCOMP_RET_ALLOW
ARCHS = ("x86_64", "aarch64")
PAIR = seccomp.CLONE_NEWUSER | seccomp.CLONE_NEWPID
NS_BITS = [seccomp.CLONE_NEWNS, seccomp.CLONE_NEWCGROUP, seccomp.CLONE_NEWUTS,
           seccomp.CLONE_NEWIPC, seccomp.CLONE_NEWUSER, seccomp.CLONE_NEWPID, seccomp.CLONE_NEWNET]


def _action(arch: str, name: str, first_arg: int) -> int:
    program = seccomp.build_program(arch)
    return seccomp.interpret(program, seccomp.syscall_table(arch)[name],
                             seccomp.ARCH_VALUES[arch], (first_arg, 0, 0, 0, 0, 0))


def test_the_pair_is_exactly_the_user_and_pid_flags() -> None:
    assert seccomp.UNSHARE_PID_USER == PAIR == 0x30000000


@pytest.mark.parametrize("arch", ARCHS)
def test_unshare_with_exactly_the_pair_is_allowed(arch: str) -> None:
    assert _action(arch, "unshare", PAIR) == ALLOW


@pytest.mark.parametrize("arch", ARCHS)
@pytest.mark.parametrize("flags", [
    0, seccomp.CLONE_NEWUSER, seccomp.CLONE_NEWPID, PAIR | seccomp.CLONE_NEWNS,
    PAIR | seccomp.CLONE_NEWNET, PAIR | seccomp.CLONE_NEWIPC, PAIR | seccomp.CLONE_NEWUTS,
    PAIR | seccomp.CLONE_NEWCGROUP, seccomp.NS_FLAGS, seccomp.CLONE_NEWNS, seccomp.CLONE_NEWNET,
    PAIR | 0x100000000, PAIR | 0x8000000000000000, PAIR | 1,
])
def test_every_other_unshare_is_denied(arch: str, flags: int) -> None:
    assert _action(arch, "unshare", flags) == EPERM


@settings(max_examples=200, deadline=None)
@given(st.integers(min_value=0, max_value=2**64 - 1), st.sampled_from(ARCHS))
def test_unshare_is_allowed_for_the_pair_and_for_no_other_value(flags: int, arch: str) -> None:
    expected = ALLOW if flags == PAIR else EPERM
    assert _action(arch, "unshare", flags) == expected


@pytest.mark.parametrize("arch", ARCHS)
def test_clone_with_the_pair_or_any_namespace_flag_stays_denied(arch: str) -> None:
    for bit in NS_BITS:
        assert _action(arch, "clone", bit | 17) == EPERM, bit
    assert _action(arch, "clone", PAIR | 17) == EPERM
    assert _action(arch, "clone", 17) == ALLOW


@pytest.mark.parametrize("arch", ARCHS)
@pytest.mark.parametrize("name", ["setns", "mount", "umount2", "pivot_root", "chroot"])
def test_the_other_namespace_calls_stay_denied(arch: str, name: str) -> None:
    for first in (0, PAIR, seccomp.CLONE_NEWNS):
        assert _action(arch, name, first) == EPERM, (name, first)


@pytest.mark.parametrize("arch", ARCHS)
def test_clone3_still_answers_enosys(arch: str) -> None:
    assert _action(arch, "clone3", PAIR) == ENOSYS


@pytest.mark.parametrize("arch", ARCHS)
def test_unshare_stays_in_the_denied_set(arch: str) -> None:
    # The listed set is unchanged; the allowance is a conditional rule in front of it.
    assert "unshare" in seccomp.DENIED
    assert "unshare" in seccomp.denied_for_arch(arch)


def test_the_program_still_fits() -> None:
    for arch in ARCHS:
        assert len(seccomp.build_program(arch)) // 8 < seccomp.BPF_MAXINSNS
