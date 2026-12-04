"""Landlock through ``ctypes``: find the ABI, build the rule list, restrict the thread once.

The module uses the standard library only. It runs inside the sandbox (bound with
``--ro-bind-data``) as well as in tests, so it imports nothing from ``guarddrill`` or
``redrabbit`` and nothing at module level that exists on Linux only.

Where the kernel constants come from. The reference host is the WSL Ubuntu 24.04 image, and
the line numbers are lines of its header files, checked again for this rewrite.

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

import os
import stat
import ctypes
from dataclasses import dataclass, field
from collections.abc import Callable, Mapping, Sequence

# ------------------------------------------------------------------ constants

SYS_CREATE = 444
SYS_ADD_RULE = 445
SYS_RESTRICT = 446
MAX_ABI = 6  # the newest ABI this module knows; a newer kernel counts as this one
RULE_PATH_BENEATH = 1
CREATE_RULESET_VERSION = 1

# Linux errno numbers, written out so that the module also imports on Windows.
ENOSYS, EOPNOTSUPP, EINVAL = 38, 95, 22
_UNAVAILABLE_ERRORS = (ENOSYS, EOPNOTSUPP, EINVAL)
_MODES = ("required", "opt-out")

_FS_NAMES = ("EXECUTE", "WRITE_FILE", "READ_FILE", "READ_DIR", "REMOVE_DIR", "REMOVE_FILE",
             "MAKE_CHAR", "MAKE_DIR", "MAKE_REG", "MAKE_SOCK", "MAKE_FIFO", "MAKE_BLOCK",
             "MAKE_SYM", "REFER", "TRUNCATE", "IOCTL_DEV")
FS_BITS: dict[str, int] = {name: 1 << bit for bit, name in enumerate(_FS_NAMES)}
NET_BITS: dict[str, int] = {"NET_BIND_TCP": 1, "NET_CONNECT_TCP": 2}
SCOPE_BITS: dict[str, int] = {"ABSTRACT_UNIX_SOCKET": 1, "SIGNAL": 2}

# The names each ABI adds. Walking this table in order gives the canonical order of the names.
_ADDED_BY_ABI: dict[int, tuple[str, ...]] = {
    1: _FS_NAMES[:13],
    2: ("REFER",),
    3: ("TRUNCATE",),
    4: tuple(NET_BITS),
    5: ("IOCTL_DEV",),
    6: tuple(SCOPE_BITS),
}
_FIRST_ABI: tuple[tuple[str, int], ...] = tuple(
    (name, abi) for abi, names in _ADDED_BY_ABI.items() for name in names)

NEVER_GRANTED = frozenset({"MAKE_CHAR", "MAKE_BLOCK", "IOCTL_DEV"})
READ_EXEC = frozenset({"EXECUTE", "READ_FILE", "READ_DIR"})
# A rule on a plain file is refused with EINVAL when it names a right only a directory has.
FILE_RIGHTS = frozenset({"EXECUTE", "WRITE_FILE", "READ_FILE", "TRUNCATE", "IOCTL_DEV"})

# Device files are opened one by one, and ``/dev`` itself never is.
DEVICE_FILES: dict[str, frozenset[str]] = {
    "/dev/null": frozenset({"READ_FILE", "WRITE_FILE", "TRUNCATE"}),
    **dict.fromkeys(("/dev/zero", "/dev/urandom", "/dev/random"), frozenset({"READ_FILE"})),
}
PRIVATE_TMP = "/tmp"

# The layer that still covers a feature that the running kernel lacks (Requirement 3.5).
COVERED_BY: dict[str, str] = {
    "IOCTL_DEV": "private /dev with four device files",
    "TRUNCATE": "read-only bind mounts",
    "REFER": "kernel (a cross-directory link or rename is refused below ABI 2)",
    "SIGNAL": "pid namespace for host processes; shim interference refuses by exit or deadline",
    **dict.fromkeys(("NET_BIND_TCP", "NET_CONNECT_TCP", "ABSTRACT_UNIX_SOCKET"),
                    "network namespace"),
}


class LandlockError(Exception):
    """Landlock could not be made, filled or applied, so the launch is refused."""


class DetectionFailure(LandlockError):
    """The version query failed for a reason other than "Landlock is not there"."""


# ------------------------------------------------------------------ feature table


@dataclass(frozen=True)
class Features:
    # what one ABI handles, split by the three kinds of right
    fs: frozenset[str]  # file system rights
    net: frozenset[str]  # network rights
    scope: frozenset[str]  # scopes (what the domain may reach)

    @property
    def all(self) -> frozenset[str]:
        return frozenset().union(self.fs, self.net, self.scope)

    def __le__(self, other: "Features") -> bool:
        return self.all.issubset(other.all)


def features(abi: int) -> Features:
    """What Landlock handles at ``abi``. ABI 0 handles nothing and a newer ABI is capped."""
    top = min(int(abi), MAX_ABI)
    known = frozenset(name for name, first in _FIRST_ABI if first <= top)
    return Features(fs=frozenset(known & FS_BITS.keys()), net=frozenset(known & NET_BITS.keys()),
                    scope=frozenset(known & SCOPE_BITS.keys()))


def attr_size(abi: int) -> int:
    """Bytes of ``landlock_ruleset_attr`` to pass: 8 below ABI 4, 16 for ABI 4 and 5, else 24."""
    for first_abi, size in ((6, 24), (4, 16)):
        if abi >= first_abi:
            return size
    return 8


def ordered(names) -> list[str]:
    """The given feature names, in the order in which the ABIs added them."""
    wanted = set(names)
    return [name for name, _first in _FIRST_ABI if name in wanted]


class RulesetAttr(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64)
                for name in ("handled_access_fs", "handled_access_net", "scoped")]


class PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int32),
    ]


# ------------------------------------------------------------------ the kernel boundary

# ``call(number, *args)`` gives the result of a system call, or ``-errno`` when it failed.
Syscall = Callable[..., int]


def _c_argument(arg):
    """One system call argument as a ctypes value: None is a null pointer, a structure is passed
    by reference and anything else as a long."""
    if isinstance(arg, ctypes.Structure):
        return ctypes.byref(arg)
    return ctypes.c_void_p(None) if arg is None else ctypes.c_long(int(arg))


def _libc_syscall() -> Syscall:
    """A ``syscall(number, *args)`` over libc: the result, or ``-errno`` on failure."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long

    def call(number: int, *args) -> int:
        result = libc.syscall(ctypes.c_long(number), *map(_c_argument, args))
        return -ctypes.get_errno() if result < 0 else int(result)

    return call


def _open_path(path: str) -> int:
    flags = sum(getattr(os, name, 0) for name in ("O_PATH", "O_CLOEXEC", "O_NOFOLLOW"))
    return os.open(path, flags)


def _is_dir(fd: int) -> bool:
    return stat.S_IFMT(os.fstat(fd).st_mode) == stat.S_IFDIR


def detect_abi(syscall: Syscall | None = None) -> int:
    """Ask the kernel for its Landlock ABI. 0 means unavailable.

    "No such call", "not supported" and "invalid argument" mean unavailable. Any other error
    raises ``DetectionFailure``.
    """
    call = _libc_syscall() if syscall is None else syscall
    answer = call(SYS_CREATE, None, 0, CREATE_RULESET_VERSION)
    if answer >= 0:
        return int(answer)
    errno_number = -answer
    if errno_number in _UNAVAILABLE_ERRORS:
        return 0
    raise DetectionFailure(
        "landlock_create_ruleset(VERSION) failed with errno %d" % errno_number)


def decide(abi: int, mode: str) -> str:
    """``apply``, ``opt-out`` or ``refuse``. The opt-out holds only where Landlock is absent."""
    if mode not in _MODES:
        return "refuse"
    if abi < 1:
        return "opt-out" if mode == "opt-out" else "refuse"
    return "apply"


# ------------------------------------------------------------------ rules


@dataclass(frozen=True)
class Rule:
    # one path and the rights that it gets
    path: str
    access: frozenset[str]


def _is_clean_path(path) -> bool:
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        return False
    if path != "/" and path.endswith("/"):
        return False
    return not any(piece in path for piece in ("//", "/./", "/../"))


def _kept_rights(access, handled: frozenset[str]) -> frozenset[str]:
    """The rights that the ABI handles and that may ever be granted."""
    return frozenset(name for name in access if name in handled and name not in NEVER_GRANTED)


def build_rules(read_exec: Sequence[str],
                scratch: Sequence[str],
                devices: Mapping[str, frozenset[str]],
                abi: int,
                *,
                validated: Sequence[str] | None = None) -> list[Rule]:
    """The rule list of the policy: read paths, scratch paths, the private ``/tmp``, devices.

    ``read_exec`` and ``scratch`` are mount destinations that the launcher already validated.
    The private ``/proc`` in ``read_exec`` gets read rights only. When ``validated`` is given,
    a read or scratch path outside it (and outside ``/tmp``) raises ``LandlockError``, and a
    device path must always be one of ``DEVICE_FILES``. A right that the ABI does not handle
    is dropped from a rule, and the ``NEVER_GRANTED`` rights are never given. Every path is
    checked for being a string before it is compared with anything, so a value that cannot
    be hashed is a ``LandlockError`` too.
    """
    handled = features(abi).fs
    bindable = None if validated is None else {
        path for path in (*validated, PRIVATE_TMP) if isinstance(path, str)}
    rules: list[Rule] = []
    seen: set[str] = set()

    def put(path, access, *, bind: bool, quiet_repeat: bool = False) -> None:
        if not isinstance(path, str):
            raise LandlockError("rule path %r is not a clean absolute path" % (path,))
        if quiet_repeat and path in seen:
            return
        if bind and bindable is not None and path not in bindable:
            raise LandlockError("rule path %s is not a validated bind destination" % path)
        if not _is_clean_path(path):
            raise LandlockError("rule path %r is not a clean absolute path" % (path,))
        if path in seen:
            raise LandlockError("rule path %s is listed twice" % path)
        rule = Rule(path, _kept_rights(access, handled))
        rules.append(rule)
        seen.add(path)

    for path in read_exec:
        put(path, READ_EXEC - {"EXECUTE"} if path == "/proc" else READ_EXEC, bind=True)
    for path in (*scratch, PRIVATE_TMP):
        put(path, handled, bind=True, quiet_repeat=True)  # the caller may list /tmp itself
    for path, access in devices.items():
        if not isinstance(path, str) or path not in DEVICE_FILES:
            raise LandlockError("rule path %s is not a granted device file" % (path,))
        put(path, access, bind=False)
    return rules  # in the order: read paths, scratch paths, /tmp, device files


_Names = tuple[str, ...]


@dataclass(frozen=True)
class Applied:
    """What ``apply`` did: the ABI, the handled names and the paths that got a rule."""

    abi: int
    handled: _Names  # in ABI order
    applied: _Names  # the paths that got a rule
    not_supported: _Names
    covered_by: Mapping[str, str] = field(default_factory=dict, repr=True)


def _mask(names, table: Mapping[str, int]) -> int:
    wanted = [table[name] for name in names]
    mask = 0
    for bit in wanted:
        mask |= bit
    return mask


def apply(rules: Sequence[Rule],
          abi: int,
          syscall: Syscall | None = None,
          *,
          opener: Callable[[str], int] | None = None,
          closer: Callable[[int], None] | None = None,
          is_dir: Callable[[int], bool] | None = None,
          withhold: frozenset[str] = frozenset()) -> Applied:
    """Make one ruleset, add a rule per path and restrict the calling thread, once.

    A right is never traded away to make a call succeed: any failing call raises. ``withhold``
    takes features out of the handled set (a test switch that stands in for an older kernel),
    and they are then reported as ``not_supported``. A path that cannot be opened is an error,
    never a skipped rule.
    """
    if abi <= 0:
        raise LandlockError("landlock is unavailable (ABI %d)" % abi)
    call = _libc_syscall() if syscall is None else syscall
    open_path = _open_path if opener is None else opener
    close = os.close if closer is None else closer
    is_directory = _is_dir if is_dir is None else is_dir

    offered = features(abi)
    handled = Features(offered.fs - withhold, offered.net - withhold, offered.scope - withhold)
    missing = ordered(features(MAX_ABI).all - handled.all)
    covered = {name: COVERED_BY[name] for name in missing if name in COVERED_BY}
    # A right that the ruleset does not handle cannot be granted either.
    plan = [(rule.path, rule.access & handled.fs) for rule in rules]

    attr = RulesetAttr(_mask(handled.fs, FS_BITS), _mask(handled.net, NET_BITS),
                       _mask(handled.scope, SCOPE_BITS))
    ruleset = call(SYS_CREATE, attr, min(attr_size(abi), ctypes.sizeof(RulesetAttr)), 0)
    if ruleset < 0:
        raise LandlockError("landlock_create_ruleset failed with errno %d" % -ruleset)
    try:
        for path, access in plan:
            try:
                target = open_path(path)
            except OSError as error:
                raise LandlockError("cannot open the rule path %s: %s" % (path, error)) from None
            try:
                if not is_directory(target):
                    access = access & FILE_RIGHTS
                answer = call(SYS_ADD_RULE, ruleset, RULE_PATH_BENEATH,
                              PathBeneathAttr(_mask(access, FS_BITS), target), 0)
            finally:
                close(target)
            if answer < 0:
                raise LandlockError("landlock_add_rule failed for %s with errno %d"
                                    % (path, -answer))
        answer = call(SYS_RESTRICT, ruleset, 0)
        if answer < 0:
            raise LandlockError("landlock_restrict_self failed with errno %d" % -answer)
    finally:
        close(ruleset)
    return Applied(abi=abi, handled=tuple(ordered(handled.all)),
                   applied=tuple(sorted({path for path, _access in plan})),
                   not_supported=tuple(missing), covered_by=covered)


# ------------------------------------------------------------------ the policy statement


def policy_text() -> str:
    """The exact policy of the census sandbox (Requirement 4.7).

    ``--print-policy`` prints it, and the READMEs of ``linuxiso`` and ``census`` hold the same
    block word for word.
    """
    rights = ", ".join(ordered(features(1).fs))
    paragraphs = (
        "Landlock policy of the census sandbox",
        "mode: required (the default). A launch on a kernel without Landlock is DID NOT RUN"
        " with the reason `landlock required but unavailable`.",
        "opt-out: --allow-no-landlock, honoured only when the kernel has no Landlock (ABI 0)."
        " It is recorded in the Guard_Record, the Census_Record and the published table."
        " On a kernel with Landlock the option is ignored and the layer is applied.",
        "handled file system rights: every right of the detected ABI (ABI 1: " + rights
        + "; ABI 2 adds REFER; ABI 3 adds TRUNCATE; ABI 5 adds IOCTL_DEV)."
        " A right with no rule is denied.",
        "read rules (EXECUTE, READ_FILE, READ_DIR): each read-only bind of the sandbox:"
        " /usr, /bin, /sbin, /lib, /lib64 (where present), the /etc entries ld.so.cache,"
        " ld.so.conf, ld.so.conf.d, alternatives and localtime, and the interpreter prefixes"
        " sys.prefix and sys.base_prefix. A fresh --proc /proc with --unshare-all and"
        " --cap-drop ALL also gets READ_FILE and READ_DIR only; its process entries belong"
        " to the private PID namespace. PID 1 and shim cmdline/status are readable, exposing"
        " host bind and home paths and the guard command. /proc/self/mountinfo is readable,"
        " including bind source roots and the /etc/localtime target; /proc/cmdline and"
        " /proc/sys/* reads are also readable. PID 1's environ, maps, mem and fd/root/cwd"
        " targets are denied by Landlock ptrace scoping; the shim's are denied by"
        " non-dumpable plus no capabilities.",
        "write rules (every handled right except MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV):"
        " the run's working folder and the private /tmp. Nothing else is writable.",
        "device files, one rule per file and none on /dev: /dev/null READ_FILE, WRITE_FILE"
        " and TRUNCATE; /dev/zero, /dev/urandom and /dev/random READ_FILE.",
        "no right on /sys, /run, /dev/shm, /dev/mqueue, /dev/tty, /.rr, the home folder or"
        " any other path. MAKE_CHAR, MAKE_BLOCK and IOCTL_DEV are never granted.",
        "TCP (ABI 4 and later): NET_BIND_TCP and NET_CONNECT_TCP are handled and no port"
        " rule is added, so every TCP bind and connect is denied.",
        "scopes (ABI 6 and later): ABSTRACT_UNIX_SOCKET and SIGNAL are handled, so the"
        " command cannot reach an abstract socket or signal a process outside its domain.",
        "below ABI 4 and ABI 6 the missing feature is recorded as not_supported with the"
        " layer that still covers it: the network namespace for TCP and abstract sockets,"
        " the pid namespace for host signals. The shim shares the command's namespace and"
        " domain; a signalled shim or a shim stopped past the supervisor deadline refuses"
        " the run.",
    )
    return "\n".join(paragraphs) + "\n"


def _abi_command(args: list[str] | None = None) -> int:
    import sys

    given = sys.argv[1:] if args is None else args
    if given != ["--abi"]:
        print("usage: landlock.py --abi", file=sys.stderr)
        return 2
    try:
        print(detect_abi())
    except LandlockError as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # python landlock.py --abi (Driver task 9.1)
    raise SystemExit(_abi_command())
