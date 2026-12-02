"""Landlock through ``ctypes``: detect the ABI, build the rules, apply them once.

Standard library only. This file runs inside the sandbox (bound with ``--ro-bind-data``) and
in tests, so it imports nothing from ``guarddrill`` or ``redrabbit`` and nothing at module
level that exists on Linux only.

Constants and what they were checked against. The host headers are those of the WSL
Ubuntu 24.04 image (``/usr/include``), read in task 1.1 of the linux-isolation spec. Line
numbers are lines of those header files.

    verified against linux/landlock.h
        LANDLOCK_CREATE_RULESET_VERSION = 1 << 0        line 50
        LANDLOCK_RULE_PATH_BENEATH = 1                  line 64
        landlock_ruleset_attr {u64 fs; u64 net}         lines 33, 39 (this header has no ``scoped``)
        landlock_path_beneath_attr is packed            line 93 (u64 allowed_access, s32 parent_fd)
        LANDLOCK_ACCESS_FS_EXECUTE .. _MAKE_SYM         lines 214 to 226, bits 0 to 12
        LANDLOCK_ACCESS_FS_REFER = 1 << 13              line 227
        LANDLOCK_ACCESS_FS_TRUNCATE = 1 << 14           line 228
        LANDLOCK_ACCESS_NET_BIND_TCP = 1 << 0           line 247
        LANDLOCK_ACCESS_NET_CONNECT_TCP = 1 << 1        line 248
    verified against asm/unistd_64.h (x86_64), lines 359 to 361
        landlock_create_ruleset 444, landlock_add_rule 445, landlock_restrict_self 446
    verified against asm-generic/unistd.h (aarch64 uses it), lines 801 to 805
        the same three numbers
    NOT verified (the header of this host predates them; marked unverified, taken from the
    kernel documentation of the ABI table as the design states)
        LANDLOCK_ACCESS_FS_IOCTL_DEV = 1 << 15          (ABI 5)
        LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0    (ABI 6)
        LANDLOCK_SCOPE_SIGNAL = 1 << 1                  (ABI 6)
        the 24-byte ``landlock_ruleset_attr`` (third field ``scoped``)
    A wrong value in the unverified group is not silent: ``landlock_create_ruleset`` refuses an
    unknown bit with ``EINVAL`` and ``apply`` raises ``LandlockError``, so the launch is
    refused and the guard command never starts.
"""

from __future__ import annotations

import ctypes
import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

SYS_CREATE, SYS_ADD_RULE, SYS_RESTRICT = 444, 445, 446
CREATE_RULESET_VERSION = 1 << 0
RULE_PATH_BENEATH = 1
MAX_ABI = 6  # the highest ABI this module knows; a kernel that reports more is capped here

# errno values of Linux, written as numbers so the module also imports on Windows.
ENOSYS, EOPNOTSUPP, EINVAL = 38, 95, 22

FS_BITS: dict[str, int] = {
    "EXECUTE": 1 << 0, "WRITE_FILE": 1 << 1, "READ_FILE": 1 << 2, "READ_DIR": 1 << 3,
    "REMOVE_DIR": 1 << 4, "REMOVE_FILE": 1 << 5, "MAKE_CHAR": 1 << 6, "MAKE_DIR": 1 << 7,
    "MAKE_REG": 1 << 8, "MAKE_SOCK": 1 << 9, "MAKE_FIFO": 1 << 10, "MAKE_BLOCK": 1 << 11,
    "MAKE_SYM": 1 << 12, "REFER": 1 << 13, "TRUNCATE": 1 << 14, "IOCTL_DEV": 1 << 15,
}
NET_BITS: dict[str, int] = {"NET_BIND_TCP": 1 << 0, "NET_CONNECT_TCP": 1 << 1}
SCOPE_BITS: dict[str, int] = {"ABSTRACT_UNIX_SOCKET": 1 << 0, "SIGNAL": 1 << 1}

_ABI1_FS = ("EXECUTE", "WRITE_FILE", "READ_FILE", "READ_DIR", "REMOVE_DIR", "REMOVE_FILE",
            "MAKE_CHAR", "MAKE_DIR", "MAKE_REG", "MAKE_SOCK", "MAKE_FIFO", "MAKE_BLOCK",
            "MAKE_SYM")
# Feature name -> the ABI that added it, in canonical order.
_ADDED: tuple[tuple[str, int], ...] = (
    *((name, 1) for name in _ABI1_FS),
    ("REFER", 2), ("TRUNCATE", 3),
    ("NET_BIND_TCP", 4), ("NET_CONNECT_TCP", 4),
    ("IOCTL_DEV", 5),
    ("ABSTRACT_UNIX_SOCKET", 6), ("SIGNAL", 6),
)

# Rights that no rule ever grants.
NEVER_GRANTED = frozenset({"MAKE_CHAR", "MAKE_BLOCK", "IOCTL_DEV"})
READ_EXEC = frozenset({"EXECUTE", "READ_FILE", "READ_DIR"})
# The kernel refuses (EINVAL) a rule on a file that carries a right that only a directory has.
FILE_RIGHTS = frozenset({"EXECUTE", "WRITE_FILE", "READ_FILE", "TRUNCATE", "IOCTL_DEV"})

# Device files that the policy opens one by one (never ``/dev`` itself).
DEVICE_FILES: dict[str, frozenset[str]] = {
    "/dev/null": frozenset({"READ_FILE", "WRITE_FILE", "TRUNCATE"}),
    "/dev/zero": frozenset({"READ_FILE"}),
    "/dev/urandom": frozenset({"READ_FILE"}),
    "/dev/random": frozenset({"READ_FILE"}),
}
PRIVATE_TMP = "/tmp"

# The layer that still covers a feature the kernel lacks (Requirement 3.5).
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
    """Landlock could not be created, filled or applied. The launch is refused."""


class DetectionFailure(LandlockError):
    """``landlock_create_ruleset`` failed with an error that does not mean "unavailable"."""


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
    """The rights and scopes that Landlock handles at ``abi``. ABI 0 handles nothing."""
    top = max(0, min(int(abi), MAX_ABI))
    names = [name for name, added in _ADDED if added <= top]
    return Features(
        fs=frozenset(n for n in names if n in FS_BITS),
        net=frozenset(n for n in names if n in NET_BITS),
        scope=frozenset(n for n in names if n in SCOPE_BITS),
    )


def attr_size(abi: int) -> int:
    """The size of ``landlock_ruleset_attr`` to pass: 8 below ABI 4, 16 at 4 and 5, 24 from 6."""
    if abi >= 6:
        return 24
    if abi >= 4:
        return 16
    return 8


def ordered(names) -> list[str]:
    """Feature names in canonical (ABI) order."""
    wanted = set(names)
    return [name for name, _ in _ADDED if name in wanted]


class RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64),
                ("handled_access_net", ctypes.c_uint64),
                ("scoped", ctypes.c_uint64)]


class PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


Syscall = Callable[..., int]


def _libc_syscall() -> Syscall:
    """The real system call function: returns the result, or ``-errno`` on failure."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    def call(number: int, *args) -> int:
        converted: list = []
        for arg in args:
            if arg is None:
                converted.append(ctypes.c_void_p(None))
            elif isinstance(arg, ctypes.Structure):
                converted.append(ctypes.byref(arg))
            else:
                converted.append(ctypes.c_long(int(arg)))
        result = libc.syscall(ctypes.c_long(number), *converted)
        if result < 0:
            return -ctypes.get_errno()
        return int(result)

    return call


def detect_abi(syscall: Syscall | None = None) -> int:
    """``landlock_create_ruleset(NULL, 0, VERSION)``. 0 means unavailable.

    ``syscall(number, *args)`` returns the result or ``-errno``. ``ENOSYS``, ``EOPNOTSUPP`` and
    ``EINVAL`` mean "unavailable"; any other error raises ``DetectionFailure``.
    """
    call = syscall if syscall is not None else _libc_syscall()
    result = call(SYS_CREATE, None, 0, CREATE_RULESET_VERSION)
    if result >= 0:
        return int(result)
    if -result in (ENOSYS, EOPNOTSUPP, EINVAL):
        return 0
    raise DetectionFailure("landlock_create_ruleset(VERSION) failed with errno %d" % -result)


def decide(abi: int, mode: str) -> str:
    """``refuse``, ``opt-out`` or ``apply``. The opt-out is honoured only at ABI 0."""
    if mode not in ("required", "opt-out"):
        return "refuse"
    if abi >= 1:
        return "apply"
    return "opt-out" if mode == "opt-out" else "refuse"


@dataclass(frozen=True)
class Rule:
    path: str
    access: frozenset[str]


def _clean_path(path: str) -> bool:
    return (isinstance(path, str) and path.startswith("/") and "\x00" not in path
            and (path == "/" or not path.endswith("/")) and "//" not in path
            and "/./" not in path and "/../" not in path)


def build_rules(read_exec: Sequence[str], scratch: Sequence[str],
                devices: Mapping[str, frozenset[str]], abi: int,
                *, validated: Sequence[str] | None = None) -> list[Rule]:
    """The rule list of the policy (design, "Landlock policy").

    ``read_exec`` and ``scratch`` are mount destinations that the launcher already validated.
    The fresh private ``/proc`` in ``read_exec`` gets read rights only, never execute.
    When ``validated`` is given, a path outside ``validated``, ``/tmp`` and the device files
    is a programming error and raises ``LandlockError`` (Requirement 2.7). Rights that the
    ABI does not know are dropped from a rule; rights in ``NEVER_GRANTED`` are never granted.
    """
    have = features(abi).fs
    allowed_paths = None if validated is None else set(validated) | {PRIVATE_TMP}
    rules: list[Rule] = []
    seen: set[str] = set()

    def add(path: str, access: frozenset[str]) -> None:
        if not _clean_path(path):
            raise LandlockError("rule path %r is not a clean absolute path" % (path,))
        if path in seen:
            raise LandlockError("rule path %s is listed twice" % path)
        seen.add(path)
        rights = frozenset(a for a in access if a in have and a not in NEVER_GRANTED)
        rules.append(Rule(path, rights))

    for path in read_exec:
        if allowed_paths is not None and path not in allowed_paths:
            raise LandlockError("rule path %s is not a validated bind destination" % path)
        add(path, (READ_EXEC - {"EXECUTE"} if path == "/proc" else READ_EXEC) & have)
    write_set = frozenset(have - NEVER_GRANTED)
    for path in [*scratch, PRIVATE_TMP]:
        if path in seen:
            continue  # /tmp may be listed by the caller as well
        if allowed_paths is not None and path not in allowed_paths:
            raise LandlockError("rule path %s is not a validated bind destination" % path)
        add(path, write_set)
    for path, access in devices.items():
        if path not in DEVICE_FILES:
            raise LandlockError("rule path %s is not a granted device file" % path)
        add(path, frozenset(access))
    return rules


@dataclass(frozen=True)
class Applied:
    abi: int
    handled: tuple[str, ...]
    applied: tuple[str, ...]  # the rule paths that were added
    not_supported: tuple[str, ...]
    covered_by: Mapping[str, str] = field(default_factory=dict)


def _bits(names, table: Mapping[str, int]) -> int:
    value = 0
    for name in names:
        value |= table[name]
    return value


def apply(rules: Sequence[Rule], abi: int, syscall: Syscall | None = None, *,
          withhold: frozenset[str] = frozenset(),
          opener: Callable[[str], int] | None = None,
          closer: Callable[[int], None] | None = None,
          is_dir: Callable[[int], bool] | None = None) -> Applied:
    """Create the ruleset, add one rule per path, restrict the thread once.

    Never retries with fewer rights. ``withhold`` removes features from the handled set (a test
    switch that stands in for a kernel that lacks them); they are then recorded as
    ``not_supported``. A rule path that cannot be opened with ``O_PATH | O_CLOEXEC |
    O_NOFOLLOW`` raises ``LandlockError``; the rule is never dropped.
    """
    if abi < 1:
        raise LandlockError("landlock is unavailable (ABI %d)" % abi)
    call = syscall if syscall is not None else _libc_syscall()
    open_path = opener if opener is not None else _open_path
    close = closer if closer is not None else os.close
    isdir = is_dir if is_dir is not None else _is_dir
    full = features(MAX_ABI)
    have = features(abi)
    handled = Features(have.fs - withhold, have.net - withhold, have.scope - withhold)
    missing = ordered(full.all - handled.all)
    covered = {name: COVERED_BY[name] for name in missing if name in COVERED_BY}
    # A right that is not handled cannot be granted either.
    clean_rules = [Rule(r.path, frozenset(a for a in r.access if a in handled.fs)) for r in rules]

    attr = RulesetAttr(_bits(handled.fs, FS_BITS), _bits(handled.net, NET_BITS),
                       _bits(handled.scope, SCOPE_BITS))
    size = min(attr_size(abi), ctypes.sizeof(RulesetAttr))
    ruleset_fd = call(SYS_CREATE, attr, size, 0)
    if ruleset_fd < 0:
        raise LandlockError("landlock_create_ruleset failed with errno %d" % -ruleset_fd)
    try:
        for rule in clean_rules:
            try:
                parent_fd = open_path(rule.path)
            except OSError as error:
                raise LandlockError("cannot open the rule path %s: %s" % (rule.path, error)) from None
            try:
                access = rule.access if isdir(parent_fd) else rule.access & FILE_RIGHTS
                beneath = PathBeneathAttr(_bits(access, FS_BITS), parent_fd)
                result = call(SYS_ADD_RULE, ruleset_fd, RULE_PATH_BENEATH, beneath, 0)
            finally:
                close(parent_fd)
            if result < 0:
                raise LandlockError("landlock_add_rule failed for %s with errno %d"
                                    % (rule.path, -result))
        result = call(SYS_RESTRICT, ruleset_fd, 0)
        if result < 0:
            raise LandlockError("landlock_restrict_self failed with errno %d" % -result)
    finally:
        close(ruleset_fd)
    return Applied(abi=abi, handled=tuple(ordered(handled.all)),
                   applied=tuple(sorted({r.path for r in clean_rules})),
                   not_supported=tuple(missing), covered_by=covered)


def policy_text() -> str:
    """The exact policy statement (Requirement 4.7). ``--print-policy`` prints it and the README
    of the census holds it word for word."""
    handled = ", ".join(ordered(features(1).fs))
    lines = [
        "Landlock policy of the census sandbox",
        "mode: required (the default). A launch on a kernel without Landlock is DID NOT RUN "
        "with the reason `landlock required but unavailable`.",
        "opt-out: --allow-no-landlock, honoured only when the kernel has no Landlock (ABI 0). "
        "It is recorded in the Guard_Record, the Census_Record and the published table. On a "
        "kernel with Landlock the option is ignored and the layer is applied.",
        "handled file system rights: every right of the detected ABI (ABI 1: %s; ABI 2 adds "
        "REFER; ABI 3 adds TRUNCATE; ABI 5 adds IOCTL_DEV). A right with no rule is denied." % handled,
        "read rules (EXECUTE, READ_FILE, READ_DIR): each read-only bind of the sandbox: /usr, "
        "/bin, /sbin, /lib, /lib64 (where present), the /etc entries ld.so.cache, ld.so.conf, "
        "ld.so.conf.d, alternatives and localtime, and the interpreter prefixes sys.prefix and "
        "sys.base_prefix. A fresh --proc /proc with --unshare-all and --cap-drop ALL also gets READ_FILE and "
        "READ_DIR only; its process entries belong to the private PID namespace. PID 1 and "
        "shim cmdline/status are readable, exposing host bind and home paths and the guard "
        "command. /proc/self/mountinfo is readable, including bind source roots and the "
        "/etc/localtime target; /proc/cmdline and /proc/sys/* reads are also readable. "
        "PID 1's environ, maps, mem and fd/root/cwd targets are denied by Landlock ptrace "
        "scoping; the shim's are denied by non-dumpable plus no capabilities.",
        "write rules (every handled right except MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV): the "
        "run's working folder and the private /tmp. Nothing else is writable.",
        "device files, one rule per file and none on /dev: /dev/null READ_FILE, WRITE_FILE and "
        "TRUNCATE; /dev/zero, /dev/urandom and /dev/random READ_FILE.",
        "no right on /sys, /run, /dev/shm, /dev/mqueue, /dev/tty, /.rr, the home folder "
        "or any other path. MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV are never granted.",
        "TCP (ABI 4 and later): NET_BIND_TCP and NET_CONNECT_TCP are handled and no port rule "
        "is added, so every TCP bind and connect is denied.",
        "scopes (ABI 6 and later): ABSTRACT_UNIX_SOCKET and SIGNAL are handled, so the command "
        "cannot reach an abstract socket or signal a process outside its domain.",
        "below ABI 4 and ABI 6 the missing feature is recorded as not_supported with the layer "
        "that still covers it: the network namespace for TCP and abstract sockets, the pid "
        "namespace for host signals. The shim shares the command's namespace and domain; "
        "a signalled shim or a shim stopped past the supervisor deadline refuses the run.",
    ]
    return "\n".join(lines) + "\n"

def _is_dir(fd: int) -> bool:
    return stat.S_ISDIR(os.fstat(fd).st_mode)


def _open_path(path: str) -> int:
    flags = (getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0)
             | getattr(os, "O_NOFOLLOW", 0))
    return os.open(path, flags)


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
