"""Landlock through ``ctypes``: find the ABI, build the rule list, restrict the thread once.

Only the standard library is used. The file runs inside the sandbox (bound with
``--ro-bind-data``) and in tests, so it imports nothing from ``guarddrill`` or ``redrabbit`` and
nothing at module level that exists only on Linux.

Where each kernel constant comes from. The reference host is the WSL Ubuntu 24.04 image; line
numbers are lines of its header files, checked again for this rewrite.

    linux/landlock.h
        LANDLOCK_CREATE_RULESET_VERSION (1 << 0)         line 50
        LANDLOCK_RULE_PATH_BENEATH = 1                   line 64
        struct landlock_ruleset_attr: u64 fs, u64 net    lines 20 to 39 (no ``scoped`` field)
        struct landlock_path_beneath_attr, packed        lines 77 to 93 (u64 access, s32 fd)
        LANDLOCK_ACCESS_FS_EXECUTE (bit 0) to _MAKE_SYM (bit 12)   lines 214 to 226
        LANDLOCK_ACCESS_FS_REFER (bit 13)                line 227
        LANDLOCK_ACCESS_FS_TRUNCATE (bit 14)             line 228
        LANDLOCK_ACCESS_NET_BIND_TCP (bit 0), _CONNECT_TCP (bit 1)   lines 247, 248
    asm/unistd_64.h (x86_64)        lines 359 to 361: create 444, add_rule 445, restrict_self 446
    asm-generic/unistd.h (aarch64)  lines 801 to 806: the same three numbers

NOT in the header of that host (taken from the kernel's ABI table, so unverified here):
    LANDLOCK_ACCESS_FS_IOCTL_DEV (bit 15, ABI 5), LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET (bit 0)
    and LANDLOCK_SCOPE_SIGNAL (bit 1) (ABI 6), and the 24-byte ``landlock_ruleset_attr`` that
    ends in ``scoped``.
A wrong value among these cannot pass silently: the kernel answers ``EINVAL`` to an unknown
bit, ``apply`` raises ``LandlockError``, and the launch is refused before the guard starts.
"""

from __future__ import annotations

import ctypes
import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

# ------------------------------------------------------------------ constants

SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446
CREATE_RULESET_VERSION = 1
RULE_PATH_BENEATH = 1
MAX_ABI = 6  # the newest ABI this module knows; a newer kernel is treated as this one

# Linux errno numbers, written out so that the module also imports on Windows.
ENOSYS, EOPNOTSUPP, EINVAL = 38, 95, 22
_UNAVAILABLE_ERRORS = (ENOSYS, EOPNOTSUPP, EINVAL)

FS_BITS: dict[str, int] = {
    name: 1 << bit for bit, name in enumerate((
        "EXECUTE", "WRITE_FILE", "READ_FILE", "READ_DIR", "REMOVE_DIR", "REMOVE_FILE",
        "MAKE_CHAR", "MAKE_DIR", "MAKE_REG", "MAKE_SOCK", "MAKE_FIFO", "MAKE_BLOCK",
        "MAKE_SYM", "REFER", "TRUNCATE", "IOCTL_DEV"))
}
NET_BITS: dict[str, int] = {"NET_BIND_TCP": 1, "NET_CONNECT_TCP": 2}
SCOPE_BITS: dict[str, int] = {"ABSTRACT_UNIX_SOCKET": 1, "SIGNAL": 2}

# Which ABI first handles each name; the order of this table is the canonical order.
_FIRST_ABI: tuple[tuple[str, int], ...] = (
    *((name, 1) for name in list(FS_BITS)[:13]),
    ("REFER", 2), ("TRUNCATE", 3),
    ("NET_BIND_TCP", 4), ("NET_CONNECT_TCP", 4),
    ("IOCTL_DEV", 5),
    ("ABSTRACT_UNIX_SOCKET", 6), ("SIGNAL", 6),
)

NEVER_GRANTED = frozenset({"MAKE_CHAR", "MAKE_BLOCK", "IOCTL_DEV"})
READ_EXEC = frozenset({"EXECUTE", "READ_FILE", "READ_DIR"})
# A rule on a plain file is refused with EINVAL when it names a right only a directory has.
FILE_RIGHTS = frozenset({"EXECUTE", "WRITE_FILE", "READ_FILE", "TRUNCATE", "IOCTL_DEV"})

# Device files are opened one by one; ``/dev`` itself never is.
DEVICE_FILES: dict[str, frozenset[str]] = {
    "/dev/null": frozenset({"READ_FILE", "WRITE_FILE", "TRUNCATE"}),
    "/dev/zero": frozenset({"READ_FILE"}),
    "/dev/urandom": frozenset({"READ_FILE"}),
    "/dev/random": frozenset({"READ_FILE"}),
}
PRIVATE_TMP = "/tmp"

# The layer that still covers a feature the running kernel lacks (Requirement 3.5).
COVERED_BY: dict[str, str] = {
    "NET_BIND_TCP": "network namespace",
    "NET_CONNECT_TCP": "network namespace",
    "ABSTRACT_UNIX_SOCKET": "network namespace",
    "SIGNAL": "pid namespace for host processes; shim interference refuses by exit or deadline",
    "REFER": "kernel (a cross-directory link or rename is refused below ABI 2)",
    "TRUNCATE": "read-only bind mounts",
    "IOCTL_DEV": "private /dev with four device files",
}


class LandlockError(Exception):
    """Landlock could not be created, filled or applied, so the launch is refused."""


class DetectionFailure(LandlockError):
    """The version query failed with an error that does not simply mean "unavailable"."""


# ------------------------------------------------------------------ feature table


@dataclass(frozen=True)
class Features:
    fs: frozenset[str]
    net: frozenset[str]
    scope: frozenset[str]

    @property
    def all(self) -> frozenset[str]:
        return self.fs | self.net | self.scope

    def __le__(self, other: "Features") -> bool:
        return self.all <= other.all


def features(abi: int) -> Features:
    """What Landlock handles at ``abi``: ABI 0 handles nothing, a newer ABI is capped."""
    ceiling = max(0, min(int(abi), MAX_ABI))
    known = {name for name, first in _FIRST_ABI if first <= ceiling}
    return Features(fs=frozenset(known & FS_BITS.keys()),
                    net=frozenset(known & NET_BITS.keys()),
                    scope=frozenset(known & SCOPE_BITS.keys()))


def attr_size(abi: int) -> int:
    """Bytes of ``landlock_ruleset_attr`` to pass: 8 below ABI 4, 16 for ABI 4 and 5, else 24."""
    return 24 if abi >= 6 else 16 if abi >= 4 else 8


def ordered(names) -> list[str]:
    """The given feature names, in the order in which the ABIs added them."""
    wanted = set(names)
    return [name for name, _first in _FIRST_ABI if name in wanted]


class RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64),
                ("handled_access_net", ctypes.c_uint64),
                ("scoped", ctypes.c_uint64)]


class PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


# ------------------------------------------------------------------ the kernel boundary

Syscall = Callable[..., int]


def _libc_syscall() -> Syscall:
    """A ``syscall(number, *args)`` over libc: the result, or ``-errno`` on failure."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    def call(number: int, *args) -> int:
        wrapped = []
        for arg in args:
            if arg is None:
                wrapped.append(ctypes.c_void_p(None))
            elif isinstance(arg, ctypes.Structure):
                wrapped.append(ctypes.byref(arg))
            else:
                wrapped.append(ctypes.c_long(int(arg)))
        result = libc.syscall(ctypes.c_long(number), *wrapped)
        return -ctypes.get_errno() if result < 0 else int(result)

    return call


def _open_path(path: str) -> int:
    flags = getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    return os.open(path, flags)


def _is_dir(fd: int) -> bool:
    return stat.S_ISDIR(os.fstat(fd).st_mode)


def detect_abi(syscall: Syscall | None = None) -> int:
    """Ask the kernel for its Landlock ABI. 0 means unavailable.

    The three errors "no such call", "not supported" and "invalid argument" mean unavailable;
    any other error raises ``DetectionFailure``.
    """
    call = syscall if syscall is not None else _libc_syscall()
    result = call(SYS_CREATE, None, 0, CREATE_RULESET_VERSION)
    if result >= 0:
        return int(result)
    if -result in _UNAVAILABLE_ERRORS:
        return 0
    raise DetectionFailure("landlock_create_ruleset(VERSION) failed with errno %d" % -result)


def decide(abi: int, mode: str) -> str:
    """``apply``, ``opt-out`` or ``refuse``. The opt-out holds only where Landlock is absent."""
    if mode not in ("required", "opt-out"):
        return "refuse"
    if abi >= 1:
        return "apply"
    return "opt-out" if mode == "opt-out" else "refuse"


# ------------------------------------------------------------------ rules


@dataclass(frozen=True)
class Rule:
    path: str
    access: frozenset[str]


def _is_clean_path(path) -> bool:
    return (isinstance(path, str) and path.startswith("/") and "\x00" not in path
            and (path == "/" or not path.endswith("/")) and "//" not in path
            and "/./" not in path and "/../" not in path)


def build_rules(read_exec: Sequence[str], scratch: Sequence[str],
                devices: Mapping[str, frozenset[str]], abi: int,
                *, validated: Sequence[str] | None = None) -> list[Rule]:
    """The rule list of the policy: read paths, scratch paths, the private ``/tmp``, devices.

    ``read_exec`` and ``scratch`` are mount destinations the launcher already validated. The
    private ``/proc`` in ``read_exec`` gets read rights only. When ``validated`` is given, a
    read or scratch path outside it (and outside ``/tmp``) raises ``LandlockError``, and a
    device path must always be one of ``DEVICE_FILES``. A right the ABI does not handle is
    dropped from a rule and ``NEVER_GRANTED`` rights are never given.
    """
    handled = features(abi).fs
    permitted = None if validated is None else {*validated, PRIVATE_TMP}
    rules: list[Rule] = []
    taken: set[str] = set()

    def add(path: str, access) -> None:
        if not _is_clean_path(path):
            raise LandlockError("rule path %r is not a clean absolute path" % (path,))
        if path in taken:
            raise LandlockError("rule path %s is listed twice" % path)
        taken.add(path)
        rules.append(Rule(path, frozenset(r for r in access if r in handled
                                          and r not in NEVER_GRANTED)))

    def check(path: str) -> None:
        if permitted is not None and path not in permitted:
            raise LandlockError("rule path %s is not a validated bind destination" % path)

    for path in read_exec:
        check(path)
        add(path, READ_EXEC - {"EXECUTE"} if path == "/proc" else READ_EXEC)
    for path in (*scratch, PRIVATE_TMP):
        if path in taken:
            continue  # the caller may list /tmp itself
        check(path)
        add(path, handled)
    for path, access in devices.items():
        if path not in DEVICE_FILES:
            raise LandlockError("rule path %s is not a granted device file" % path)
        add(path, access)
    return rules


@dataclass(frozen=True)
class Applied:
    abi: int
    handled: tuple[str, ...]
    applied: tuple[str, ...]  # the paths that got a rule
    not_supported: tuple[str, ...]
    covered_by: Mapping[str, str] = field(default_factory=dict)


def _mask(names, table: Mapping[str, int]) -> int:
    mask = 0
    for name in names:
        mask |= table[name]
    return mask


def apply(rules: Sequence[Rule], abi: int, syscall: Syscall | None = None, *,
          withhold: frozenset[str] = frozenset(),
          opener: Callable[[str], int] | None = None,
          closer: Callable[[int], None] | None = None,
          is_dir: Callable[[int], bool] | None = None) -> Applied:
    """Make one ruleset, add a rule per path and restrict the calling thread, once.

    Rights are never traded away to make a call succeed: any failing call raises. ``withhold``
    removes features from the handled set (a test switch that stands in for an older kernel);
    they are then reported as ``not_supported``. A path that cannot be opened is an error,
    never a skipped rule.
    """
    if abi < 1:
        raise LandlockError("landlock is unavailable (ABI %d)" % abi)
    call = syscall if syscall is not None else _libc_syscall()
    open_path = opener if opener is not None else _open_path
    close = closer if closer is not None else os.close
    directory = is_dir if is_dir is not None else _is_dir

    have = features(abi)
    handled = Features(have.fs - withhold, have.net - withhold, have.scope - withhold)
    missing = ordered(features(MAX_ABI).all - handled.all)
    covered = {name: COVERED_BY[name] for name in missing if name in COVERED_BY}
    # A right that is not handled cannot be granted either.
    final = [Rule(rule.path, frozenset(r for r in rule.access if r in handled.fs))
             for rule in rules]

    attr = RulesetAttr(_mask(handled.fs, FS_BITS), _mask(handled.net, NET_BITS),
                       _mask(handled.scope, SCOPE_BITS))
    ruleset = call(SYS_CREATE, attr, min(attr_size(abi), ctypes.sizeof(RulesetAttr)), 0)
    if ruleset < 0:
        raise LandlockError("landlock_create_ruleset failed with errno %d" % -ruleset)
    try:
        for rule in final:
            try:
                target = open_path(rule.path)
            except OSError as error:
                raise LandlockError("cannot open the rule path %s: %s" % (rule.path, error)) \
                    from None
            try:
                access = rule.access if directory(target) else rule.access & FILE_RIGHTS
                answer = call(SYS_ADD_RULE, ruleset, RULE_PATH_BENEATH,
                              PathBeneathAttr(_mask(access, FS_BITS), target), 0)
            finally:
                close(target)
            if answer < 0:
                raise LandlockError("landlock_add_rule failed for %s with errno %d"
                                    % (rule.path, -answer))
        answer = call(SYS_RESTRICT, ruleset, 0)
        if answer < 0:
            raise LandlockError("landlock_restrict_self failed with errno %d" % -answer)
    finally:
        close(ruleset)
    return Applied(abi=abi, handled=tuple(ordered(handled.all)),
                   applied=tuple(sorted({rule.path for rule in final})),
                   not_supported=tuple(missing), covered_by=covered)


# ------------------------------------------------------------------ the policy statement


def policy_text() -> str:
    """The exact policy of the census sandbox (Requirement 4.7).

    ``--print-policy`` prints it, and the READMEs of ``linuxiso`` and ``census`` hold the same
    block word for word.
    """
    rights = ", ".join(ordered(features(1).fs))
    return "\n".join((
        "Landlock policy of the census sandbox",
        "mode: required (the default). A launch on a kernel without Landlock is DID NOT RUN "
        "with the reason `landlock required but unavailable`.",
        "opt-out: --allow-no-landlock, honoured only when the kernel has no Landlock (ABI 0). "
        "It is recorded in the Guard_Record, the Census_Record and the published table. On a "
        "kernel with Landlock the option is ignored and the layer is applied.",
        "handled file system rights: every right of the detected ABI (ABI 1: " + rights + "; "
        "ABI 2 adds REFER; ABI 3 adds TRUNCATE; ABI 5 adds IOCTL_DEV). A right with no rule is "
        "denied.",
        "read rules (EXECUTE, READ_FILE, READ_DIR): each read-only bind of the sandbox: /usr, "
        "/bin, /sbin, /lib, /lib64 (where present), the /etc entries ld.so.cache, ld.so.conf, "
        "ld.so.conf.d, alternatives and localtime, and the interpreter prefixes sys.prefix and "
        "sys.base_prefix. A fresh --proc /proc with --unshare-all and --cap-drop ALL also gets "
        "READ_FILE and READ_DIR only; its process entries belong to the private PID namespace. "
        "PID 1 and shim cmdline/status are readable, exposing host bind and home paths and the "
        "guard command. /proc/self/mountinfo is readable, including bind source roots and the "
        "/etc/localtime target; /proc/cmdline and /proc/sys/* reads are also readable. PID 1's "
        "environ, maps, mem and fd/root/cwd targets are denied by Landlock ptrace scoping; the "
        "shim's are denied by non-dumpable plus no capabilities.",
        "write rules (every handled right except MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV): the "
        "run's working folder and the private /tmp. Nothing else is writable.",
        "device files, one rule per file and none on /dev: /dev/null READ_FILE, WRITE_FILE and "
        "TRUNCATE; /dev/zero, /dev/urandom and /dev/random READ_FILE.",
        "no right on /sys, /run, /dev/shm, /dev/mqueue, /dev/tty, /.rr, the home folder or any "
        "other path. MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV are never granted.",
        "TCP (ABI 4 and later): NET_BIND_TCP and NET_CONNECT_TCP are handled and no port rule "
        "is added, so every TCP bind and connect is denied.",
        "scopes (ABI 6 and later): ABSTRACT_UNIX_SOCKET and SIGNAL are handled, so the command "
        "cannot reach an abstract socket or signal a process outside its domain.",
        "below ABI 4 and ABI 6 the missing feature is recorded as not_supported with the layer "
        "that still covers it: the network namespace for TCP and abstract sockets, the pid "
        "namespace for host signals. The shim shares the command's namespace and domain; a "
        "signalled shim or a shim stopped past the supervisor deadline refuses the run.",
    )) + "\n"


if __name__ == "__main__":  # python landlock.py --abi (Driver task 9.1)
    import sys

    if sys.argv[1:] == ["--abi"]:
        try:
            print(detect_abi())
        except LandlockError as error:
            print("error: %s" % error, file=sys.stderr)
            raise SystemExit(1)
    else:
        print("usage: landlock.py --abi", file=sys.stderr)
        raise SystemExit(2)
