"""Standalone guard script run by the git hooks and the Kiro hook.

Stdlib only and no import from ``redrabbit``, so a broken or moved package
cannot make the guard fail open. Run it as::

    python -I _guard.py git <hook-name> --live-dir <abs> [--baseline <abs>] [hook args...]
    python -I _guard.py kiro --live-dir <abs> --heartbeat <abs> [--write-root <abs>] [--read-root <abs>]

Git mode exits 0 to allow and 1 to refuse. Kiro mode exits 0 to allow and 2 to refuse.
``kiro --portable`` (or ``--nonce``/``--proof``) allows with exit 17 after writing the
nonce to the proof file; its wrapper maps that pair, and only that pair, to 0.
Every unexpected error refuses.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from typing import NamedTuple

GIT_HOOKS = frozenset(
    {"pre-commit", "pre-push", "pre-merge-commit", "pre-applypatch", "reference-transaction"}
)
_OBJECT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ZERO_RE = re.compile(r"0{40}|0{64}")
_REF_COMPONENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+=@,-]*")


AUTO_MERGE_REF = "AUTO_MERGE"
GIT_OVERRIDES = (
    "core.fsmonitor=", "core.pager=cat", "core.sshCommand=", "core.askPass=", "credential.helper=",
    "diff.external=", "protocol.allow=never", "safe.bareRepository=explicit", "log.showSignature=false",
    "log.mailmap=false", "gc.auto=0", "maintenance.auto=false", "submodule.recurse=false",
    "format.pretty=medium", "gpg.program=", "gpg.openpgp.program=", "gpg.x509.program=", "gpg.ssh.program=",
    "gpg.ssh.defaultKeyCommand=", "status.submoduleSummary=false", "core.alternateRefsCommand=",
    "log.diffMerges=separate", "core.multiPackIndex=false", "core.commitGraph=false",
)

_TRANSPORT_FROM_PROTECTED = ("core.sshCommand=", "core.askPass=", "credential.helper=", "protocol.allow=never")
TRANSPORT_PROTOCOLS = "file:ssh:http:https"
GIT_LOCATION_ENV = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE", "GIT_NAMESPACE")
# The read-only builtins ``run_git`` runs, each with the verbs it may take (``None``: any
# arguments; ``()``: none; ``""``: none, or one of the others). None of them writes, so no
# hook, auto gc or maintenance runs.
READ_ONLY_GIT = {
    "cat-file": ("-t", "-s", "blob"), "rev-parse": None, "rev-list": None, "for-each-ref": None, "worktree": ("list",),
    "stash": ("list",), "config": ("--get", "--get-regexp"), "ls-files": ("--error-unmatch", "-s"),
    "remote": ("", "-v"), "ls-remote": ("--get-url",), "ls-tree": None, "show": None, "diff": None,
    "status": None, "patch-id": None, "reflog": ("show",), "--version": (), "--exec-path": (),
}
# The writes ``run_git_write`` runs, with the verbs each may take (``None``: any arguments).
WRITE_GIT = {"worktree": ("add", "remove", "prune"), "reset": ("--hard",), "apply": None, "read-tree": None}
# Commands that can print a diff, each with the index its forced options go at: no
# external diff, no textconv, and no git child inside a submodule.
_DIFF_GIT = {"diff": 1, "show": 1, "reflog": 2, "stash": 2, "status": 1}
_DIFF_OPTIONS = ("--no-ext-diff", "--no-textconv", "--ignore-submodules=dirty", "--submodule=short")
_FORCED_OPTIONS = ("--ext-diff", "--textconv", "--output", "--submodule", "--ignore-submodules")
# Real options whose names are prefixes of a forced one: git takes them as themselves.
_EXACT_OPTIONS = ("--text",)
# Options ``run_git`` refuses before ``--``: ``--alternate-refs`` runs
# ``core.alternateRefsCommand`` for each repository ``objects/info/alternates`` names;
# a remerge diff (``--remerge-diff``, ``--diff-merges=remerge``) redoes each merge and
# runs its merge drivers; ``--output`` writes a file.
_REFUSED_OPTIONS = ("--alternate-refs", "--remerge-diff", "--diff-merges", "--output")
# Commands that read work-tree files, so a clean filter could run: they get the
# treatment of a write (every filter driver and config hook neutralised).
_FILTERING_GIT = frozenset({"status", "diff"})
# The config files one check may read, includes and all; a repository whose config
# includes more is refused.
MAX_CONFIG_FILES = 100
# The includes git may follow from one config file, every repeat and nested include
# counted as git opens it; a config that makes git follow more is refused.
MAX_GIT_INCLUDES = 100
# How deep git follows includes (its MAX_INCLUDE_DEPTH): past it git stops with an error.
GIT_INCLUDE_DEPTH = 10
# How deep ``submodule_changes`` follows submodules inside submodules.
MAX_SUBMODULE_DEPTH = 8
# The entries ``submodule_changes`` lists.
MAX_SUBMODULE_ENTRIES = 10_000
# The folder entries, files, config values and gitlinks the checks before one git call
# visit, every scan together.
MAX_SCAN_ENTRIES = 100_000
# The path components the walks of those checks visit, every walk together.
MAX_WALK_COMPONENTS = 100_000
# The largest file those checks read as text: a config, a gitfile, ``commondir``, ``alternates``.
MAX_TEXT_BYTES = 4_194_304
# The largest blob ``read_blob`` reads.
MAX_BLOB_BYTES = 16_777_216
# The seconds a tamper or clean-tree check gives its status reads.
STATUS_TIMEOUT_SECONDS = 300
# The seconds a hardened call takes, its checks and git together, when its caller sets no timeout.
GIT_TIMEOUT_SECONDS = 600


# ---------------------------------------------------------------------------
# The filesystem access layer. Every filesystem operation in this module goes
# through one of these functions, so the length rule (refuse a Windows path too
# long to check) and the fail-closed rule (an error that is not a confirmed
# absence is a refusal, never "absent") apply in one place. No other code in
# this module may call os.stat / os.lstat / os.listdir / os.scandir /
# os.readlink / open / os.path.exists / os.path.isfile / os.path.isdir /
# os.path.realpath (or any other filesystem primitive) directly; the test
# test_no_direct_filesystem_calls_outside_the_access_layer enforces this.
# ---------------------------------------------------------------------------

# Python on Windows with LongPathsEnabled=0 cannot stat, lstat, open, readlink or
# otherwise inspect a path of 260 characters or more, and cannot list a directory
# whose own path reaches 256 characters (FindFirstFile reserves room for ``\\*``
# and the 8.3 short name); both fail with FileNotFoundError (WinError 3), which a
# check would otherwise read as "absent, so safe". The guard therefore refuses
# such a path outright. See REPORT.md, "Fix round 3", the probe table.
_WIN_LIMIT = 260
_WIN_LIST_LIMIT = 256


def _length_problem(path: str, *, listing: bool = False) -> str | None:
    """A refusal reason when ``path`` is too long to check safely, else ``None``.

    On Windows both the raw spelling and the normalized spelling are measured in
    absolute form, so a raw spelling whose ``..`` collapse would keep the
    normalized form under the limit still refuses: the guard only checks what it
    can prove to exist, and a path it cannot prove safe is refused, never read
    through. On POSIX this returns ``None`` always: the refactor changes nothing
    there.
    """
    if os.name != "nt":
        return None
    raw = path if os.path.isabs(path) else os.path.join(os.getcwd(), path)
    norm = os.path.abspath(raw)
    limit = _WIN_LIST_LIMIT if listing else _WIN_LIMIT
    if len(raw) >= limit or len(norm) >= limit:
        return f"path too long to check safely: {path}"
    return None


def _checked(path: str, op, *args, listing: bool = False):
    """Run ``op(*args)`` (a filesystem call on ``path``) under the length rule.

    A too-long path is a ``ValueError`` refusal. The call's own exceptions
    propagate untouched: ``FileNotFoundError``/``NotADirectoryError`` mean an
    absence the caller may read as "absent", and any other ``OSError`` (permission,
    device, invalid name) propagates to the caller, which refuses it, never
    "absent".
    """
    problem = _length_problem(path, listing=listing)
    if problem is not None:
        raise ValueError(problem)
    return op(*args)


def _fs_stat(path: str) -> os.stat_result:
    """``os.stat`` under the length rule; absence propagates, other errors refuse."""
    return _checked(path, os.stat, path)


def _fs_lstat(path: str) -> os.stat_result:
    """``os.lstat`` under the length rule; absence propagates, other errors refuse."""
    return _checked(path, os.lstat, path)


def _fs_listdir(path: str) -> list[str]:
    """``os.listdir`` under the lower directory-list limit; a listing error refuses."""
    return _checked(path, os.listdir, path, listing=True)


def _fs_scandir(path: str):
    """An iterable of ``os.scandir`` entries under the lower directory-list limit."""
    return _checked(path, os.scandir, path, listing=True)


def _fs_readlink(path: str) -> str:
    """``os.readlink`` under the length rule; absence propagates, other errors refuse."""
    return _checked(path, os.readlink, path)


def _fs_realpath(path: str) -> str:
    """``os.path.realpath`` under the length rule (the input spelling is checked)."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return os.path.realpath(path)


def _fs_exists(path: str) -> bool:
    """``os.path.exists`` under the length rule; only absence returns False, an error refuses."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    try:
        os.stat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False


def _fs_lexists(path: str) -> bool:
    """``os.path.lexists`` under the length rule; only absence returns False, an error refuses."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    try:
        os.lstat(path)
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False


def _fs_isfile(path: str) -> bool:
    """``os.path.isfile`` via ``os.stat``; only absence returns False, an error refuses."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _fs_isdir(path: str) -> bool:
    """``os.path.isdir`` via ``os.stat``; only absence returns False, an error refuses."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def _fs_isjunction(path: str) -> bool:
    """``os.path.isjunction`` (the reparse-tag read) under the length rule; Windows only."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return os.path.isjunction(path) if os.name == "nt" else False


def _fs_islink(path: str) -> bool:
    """``os.path.islink`` under the length rule; an error propagates as a refusal."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return os.path.islink(path)


def _fs_samefile(a: str, b: str) -> bool:
    """``os.path.samefile`` under the length rule; an error propagates as a refusal."""
    for path in (a, b):
        problem = _length_problem(path)
        if problem is not None:
            raise ValueError(problem)
    return os.path.samefile(a, b)


def _fs_open_read(path: str):
    """``open(path, 'rb')`` under the length rule, for reading repository text."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return open(path, "rb")


def _fs_open_text(path: str, *args, **kwargs):
    """``open(path, ...)`` under the length rule (the guard's own reads and writes)."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return open(path, *args, **kwargs)


def _fs_open_nofollow(path: str):
    """Open ``path`` read-only with O_NOFOLLOW/O_NONBLOCK, for a swap-safe single read."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    return os.fdopen(os.open(path, flags), "r", encoding="utf-8", newline="")


def _fs_fstat(fd) -> os.stat_result:
    """``os.fstat`` on an already-open descriptor (no length rule needed)."""
    return os.fstat(fd)


def _fs_makedirs(path: str, exist_ok: bool = False) -> None:
    """``os.makedirs`` under the length rule (the guard's own scratch folders)."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    os.makedirs(path, exist_ok=exist_ok)


def _fs_replace(src: str, dst: str) -> None:
    """``os.replace`` under the length rule (the heartbeat's atomic rename)."""
    problem = _length_problem(src) or _length_problem(dst)
    if problem is not None:
        raise ValueError(problem)
    os.replace(src, dst)


def _fs_unlink(path: str) -> None:
    """``os.unlink`` under the length rule."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    os.unlink(path)


def _fs_walk(path: str, onerror=None):
    """``os.walk`` under the length rule; the caller collects ``onerror`` as before."""
    problem = _length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    return os.walk(path, onerror=onerror)


class HostFacts:
    """The path facts of the machine the guard runs on: the production provider of ``decide_kiro``.

    Every fact about the filesystem goes through the access layer above, so the length rule and the
    fail-closed rule apply here as they do everywhere else. A provider is the only thing the decision
    functions ask about paths, links, identity and the working directory; the live "Break the guard"
    page supplies a fixture provider with the same methods (``redrabbit.guardfixture``).
    ``note`` and ``consulted`` let a provider record the facts a decision consulted; this one keeps none.
    """

    @property
    def is_nt(self) -> bool:
        return os.name == "nt"

    @property
    def sep(self) -> str:
        return os.sep

    def length_problem(self, path: str, listing: bool = False) -> str | None:
        return _length_problem(path, listing=listing)

    def getcwd(self) -> str:
        return os.getcwd()

    def isabs(self, path: str) -> bool:
        return os.path.isabs(path)

    def join(self, base: str, path: str) -> str:
        return os.path.join(base, path)

    def abspath(self, path: str) -> str:
        return os.path.abspath(path)

    def normcase(self, path: str) -> str:
        return os.path.normcase(path)

    def splitdrive(self, path: str) -> tuple[str, str]:
        return os.path.splitdrive(path)

    def dirname(self, path: str) -> str:
        return os.path.dirname(path)

    def commonpath(self, paths: list[str]) -> str:
        return os.path.commonpath(paths)

    def lstat(self, path: str):
        return _fs_lstat(path)

    def stat(self, path: str):
        return _fs_stat(path)

    def readlink(self, path: str) -> str:
        return _fs_readlink(path)

    def realpath(self, path: str) -> str:
        return _fs_realpath(path)

    def exists(self, path: str) -> bool:
        return _fs_exists(path)

    def isfile(self, path: str) -> bool:
        return _fs_isfile(path)

    def samefile(self, a: str, b: str) -> bool:
        return _fs_samefile(a, b)

    def guard_path(self) -> str:
        return __file__

    def note(self, name: str, value: object) -> None:
        return None

    def consulted(self) -> tuple:
        return ()


_HOST = HostFacts()


def _reaches(path: str, facts: HostFacts) -> bool:
    # The host call keeps its one-argument form: tests replace ``reaches_network`` with one-argument stand-ins.
    return reaches_network(path) if facts is _HOST else reaches_network(path, facts)


def network_path(path: str) -> bool:
    """True unless ``path`` is local in shape: relative, a drive path, or rooted at a single ``/``.

    UNC paths (``\\\\server\\share``, ``//server/share``), the ``\\\\?\\`` and ``\\\\.\\``
    device forms (``\\\\?\\UNC\\`` too) and the NT ``\\??\\`` namespace all start with two
    separators or with ``\\??\\``, whichever separator is used. A pure string test.
    """
    text = path.replace("\\", "/")
    return text.startswith("//") or text.startswith("/??/")


def _link_target(target: str) -> str | None:
    """A link target in plain form; ``None`` for a network, device or volume target."""
    if target.replace("\\", "/").startswith(("//?/", "/??/")):
        rest = target[4:]
        if not re.match(r"[A-Za-z]:[\\/]", rest):
            return None  # UNC\server, a volume GUID or a device
        target = rest
    return None if network_path(target) else target


def reaches_network(path: str, facts: HostFacts | None = None) -> bool:
    """True when ``path``, or any link met on the way to it, names a network or device path.

    The walk resolves the path one component at a time, as ``realpath`` would, but it
    only calls ``lstat`` and ``readlink`` on components already known to be local, so
    it never opens a share. A path the guard cannot inspect at all because it is too
    long on Windows is a ``ValueError`` refusal (``path too long to check safely``),
    never "no link". A missing component, or a name no file can have, is not a link.
    A component that cannot be inspected otherwise, or too many links, counts as
    reaching the network. ``facts`` is the path-fact provider; the default is the host.
    """
    from collections import deque

    facts = _HOST if facts is None else facts
    if network_path(path):
        return True
    problem = facts.length_problem(path)
    if problem is not None:
        raise ValueError(problem)
    full = facts.abspath(path) if facts.is_nt else facts.join(facts.getcwd(), path)
    drive, rest = facts.splitdrive(full)
    parts = deque(re.split(r"[\\/]+", rest))
    current = drive + facts.sep
    hops = 0
    while parts:
        part = parts.popleft()
        if part in ("", "."):
            continue
        if part == "..":
            current = facts.dirname(current)
            continue
        candidate = facts.join(current, part)
        try:
            info = facts.lstat(candidate)
        except (FileNotFoundError, NotADirectoryError):
            current = candidate
            continue
        except OSError as exc:
            import errno
            # A name no file can have (EINVAL: a component with a reserved
            # character) or one too long for one NTFS component (ENAMETOOLONG)
            # can never be a link, so it is safe to walk past it; any other
            # error is a refusal the caller reports.
            if exc.errno in (errno.EINVAL, errno.ENAMETOOLONG):
                current = candidate
                continue
            raise
        if stat.S_ISLNK(info.st_mode) or (
            facts.is_nt and getattr(info, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT
        ):
            hops += 1
            target = _link_target(facts.readlink(candidate))
            if target is None or hops > 40:
                return True
            target_drive, target_rest = facts.splitdrive(target)
            if target_drive or facts.isabs(target):
                current = (target_drive or facts.splitdrive(current)[0]) + facts.sep
            parts.extendleft(reversed(re.split(r"[\\/]+", target_rest)))
            continue
        current = candidate
    return False


def _local_text(path: str, newline: str | None = None, scan: _Scan | None = None) -> str | None:
    """Text of the file at ``path``; ``None`` when it is absent or a directory.

    Line endings read as ``open`` reads text: with ``newline=''`` as written, and
    otherwise CRLF and a lone CR as LF.

    ``ValueError`` when the path leads to the network, is too long to check safely,
    or is a FIFO, socket or device, whose read would leak or hang, or holds more
    than ``MAX_TEXT_BYTES``. The walk to the file is charged to ``scan`` when one is
    given (``_Scan.reach``); ``reaches_network`` also refuses a Windows path at or
    past the limit.
    """
    if reaches_network(path) if scan is None else scan.reach(path):
        raise ValueError(f"{path} leads to a network or device path")
    try:
        info = _fs_stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISDIR(info.st_mode):
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path} is not a regular file")
    if info.st_size > MAX_TEXT_BYTES:
        raise ValueError(f"{path} is larger than {MAX_TEXT_BYTES} bytes")
    with _fs_open_read(path) as fh:
        data = fh.read(info.st_size + 1)  # a byte past its size shows a file that grew since
    if len(data) > info.st_size:
        raise ValueError(f"{path} grew while it was read")
    text = data.decode("utf-8", errors="replace")
    return text if newline == "" else text.replace("\r\n", "\n").replace("\r", "\n")


class _Scan:
    """What the checks before one git call share: one work budget, one deadline, the work done.

    Each folder entry listed, file read, config value checked and gitlink looked at
    costs one of ``MAX_SCAN_ENTRIES`` units, and the clock is read at each, so the checks end
    however the repository is laid out: ``ValueError`` once the budget or the
    ``timeout`` (``GIT_TIMEOUT_SECONDS`` when ``None``) runs out. ``done`` marks the
    git dirs, common dirs and ``modules`` trees already checked, so many gitfiles
    that name one git dir cost one check.
    """

    def __init__(self, timeout: float | None) -> None:
        import time

        self.timeout = GIT_TIMEOUT_SECONDS if timeout is None else timeout
        self.deadline = time.monotonic() + self.timeout
        self.budget = self.left = MAX_SCAN_ENTRIES
        self.components = MAX_WALK_COMPONENTS
        self.done: set[tuple[str, str]] = set()
        self.includes: dict[tuple[str, int], int] = {}
        self.include_edges: dict[str, dict[str, int]] = {}

    def spend(self) -> None:
        """Charge one unit; ``ValueError`` past the budget or the deadline."""
        self.left -= 1
        if self.left < 0:
            raise ValueError(f"the checks before git passed {self.budget} folder entries, files, config values "
                             "and gitlinks")
        self.remaining()

    def remaining(self) -> float:
        """The seconds left before the deadline; ``ValueError`` once none are."""
        import time

        left = self.deadline - time.monotonic()
        if left <= 0:
            raise ValueError(f"the checks before git ran past the {self.timeout} s timeout")
        return min(left, self.timeout)

    def charge_path(self, path: str) -> None:
        """Charge a walk of ``path`` one component at a time; ``ValueError`` past ``MAX_WALK_COMPONENTS`` or the deadline."""
        self.components -= len(re.split(r"[\\/]+", path))
        if self.components < 0:
            raise ValueError(f"the checks before git walked more than {MAX_WALK_COMPONENTS} path components")
        self.remaining()

    def reach(self, path: str) -> bool:
        """``reaches_network(path)``, its walk charged first (``charge_path``)."""
        self.charge_path(path)
        return reaches_network(path)

    def first(self, kind: str, path: str) -> bool:
        """True the first time the ``kind`` of work at ``path`` is met; it is then marked done."""
        key = (kind, os.path.normcase(os.path.abspath(path)))
        if key in self.done:
            return False
        self.done.add(key)
        return True

    def names(self, folder: str) -> list[str]:
        """The names in ``folder``, sorted, each charged as it is listed."""
        found: list[str] = []
        with _fs_scandir(folder) as entries:
            for entry in entries:
                self.spend()
                found.append(entry.name)
        return sorted(found)


class GitRefused(subprocess.CompletedProcess):
    """A hardened call whose git never ran, or ran past the default timeout: the guard's refusal.

    Exit 128 and ``red-rabbit: refused: <reason>`` on stderr, as before, so a caller
    that only needs an answer fails as for any git error. It is never git's own
    answer, though: a caller that reads an exit code as "no", "absent" or "does not
    apply" checks ``isinstance(proc, GitRefused)`` first and fails closed.
    """


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "b": "\b"}.get(m.group(1), m.group(1)), value)


def _config_text(path: str, seen: dict[str, bool], scan: _Scan, include: bool = False) -> str | None:
    """Text of the config file at ``path`` as written, a leading BOM dropped; ``None`` when absent or already tried.

    ``seen`` maps every file this check has tried, read or missing, to whether an
    include named it, so an include loop reads each file once. ``ValueError`` once
    the check has tried more than ``MAX_CONFIG_FILES`` includes (a missing one counts
    too: each costs a lookup), or as ``_local_text`` or ``scan`` raises. Line endings
    stay as written: git reads a lone CR as space, not as the end of a line.
    """
    key = os.path.normcase(os.path.abspath(path))
    if key in seen:
        return None
    seen[key] = include
    if include and sum(seen.values()) > MAX_CONFIG_FILES:
        raise ValueError(f"the repository config includes more than {MAX_CONFIG_FILES} files")
    scan.spend()
    text = _local_text(path, newline="", scan=scan)
    if text is None:
        return None
    return text[1:] if text.startswith("\ufeff") else text


def _config_entries(text: str, verbatim: bool = True) -> list[tuple[str, str | None]]:
    """``(name, value)`` of every variable in config ``text``, read the way git's config parser reads it.

    Git turns CRLF into LF but keeps a lone CR, which is space to it; a section
    header may share its line with variables and hold ``=``; a name is ASCII
    letters, digits and ``-``, lowercased, while a ``"subsection"`` keeps its case. A
    value has its quotes, escapes, continuation lines and comment undone; space
    inside it stays as written, and space at its end is dropped unless an escape
    or a quote follows it. With ``verbatim=False`` each unquoted space character
    inside a value is read as a plain space instead, as older git (2.43) reads it.
    ``None`` stands for a bare name. Git stops at a parse
    error, after the variables before it, and so does this. Linear in the text.
    """
    data = text.replace("\r\n", "\n")
    at = 0

    def char() -> str:
        nonlocal at
        if at >= len(data):
            return "\n"  # git reads the end of the file as a newline
        at += 1
        return data[at - 1]

    def name_char(c: str) -> bool:
        return c.isascii() and (c.isalnum() or c == "-")

    def header() -> str | None:
        name: list[str] = []
        while True:
            if at >= len(data):
                return None
            c = char()
            if c == "]":
                return "".join(name)
            if c in " \t\n\r":
                break
            if not (name_char(c) or c == "."):
                return None
            name.append(c.lower())
        while c in " \t\n\r":
            if c == "\n":
                return None
            c = char()
        if c != '"':
            return None
        name.append(".")
        while True:
            c = char()
            if c == "\n":
                return None
            if c == '"':
                break
            if c == "\\":
                c = char()
                if c == "\n":
                    return None
            name.append(c)
        return "".join(name) if char() == "]" else None

    def value() -> str | None:
        found: list[str] = []
        trailing: int | None = None  # where the space at the end began
        quoted = comment = False
        while True:
            c = char()
            if c == "\n":
                if quoted:
                    return None
                return "".join(found if trailing is None else found[:trailing])
            if comment:
                continue
            if c in " \t\r" and not quoted:
                if found:
                    trailing = len(found) if trailing is None else trailing
                    found.append(c if verbatim else " ")
                continue
            if c in "#;" and not quoted:
                comment = True
                continue
            trailing = None
            if c == "\\":
                c = char()
                if c == "\n":
                    continue
                if c not in 'tbn\\"':
                    return None
                found.append({"t": "\t", "b": "\b", "n": "\n"}.get(c, c))
            elif c == '"':
                quoted = not quoted
            else:
                found.append(c)

    entries: list[tuple[str, str | None]] = []
    stem, comment = "", False
    while at < len(data):
        c = char()
        if c == "\n":
            comment = False
            continue
        if comment or c in " \t\r":
            continue
        if c in "#;":
            comment = True
            continue
        if c == "[":
            name = header()
            if name is None:
                return entries
            stem = name + "."
            continue
        if not (c.isascii() and c.isalpha()):
            return entries
        key = [c.lower()]
        while True:
            c = char()
            if not name_char(c):
                break
            key.append(c.lower())
        while c in " \t":
            c = char()
        if c == "\n":
            entries.append((stem + "".join(key), None))
            continue
        found = value() if c == "=" else None
        if found is None:
            return entries
        entries.append((stem + "".join(key), found))
    return entries


def _section_headers(text: str) -> list[tuple[str, str | None]]:
    """``(section, subsection)`` of every ``[section]`` or ``[section "sub"]`` in ``text``, wherever it stands.

    Over-approximate on purpose: a header inside any line counts. Space or tab may
    stand around the name, which is ASCII letters, digits, ``.`` and ``-``; a
    subsection holds no newline, and a backslash in it escapes any other
    character (left in, as written). Hand-written so it reads any text in linear
    time: each scan stops at the next ``[``, quote or newline.
    """
    found: list[tuple[str, str | None]] = []
    size = len(text)
    start = text.find("[")
    while start != -1:
        at = start + 1
        while at < size and text[at] in " \t":
            at += 1
        first = at
        while at < size and text[at].isascii() and (text[at].isalnum() or text[at] in ".-"):
            at += 1
        name = text[first:at]
        while at < size and text[at] in " \t":
            at += 1
        sub = None
        if name and at < size and text[at] == '"':
            close = at + 1
            while close < size and text[close] not in '"\n':
                if text[close] == "\\":
                    if close + 1 >= size or text[close + 1] == "\n":
                        break
                    close += 1
                close += 1
            if close < size and text[close] == '"':
                sub, at = text[at + 1:close], close + 1
                while at < size and text[at] in " \t":
                    at += 1
        if name and at < size and text[at] == "]":
            found.append((name, sub))
        start = text.find("[", start + 1)
    return found


def _git_absolute(path: str) -> bool:
    """True when git takes ``path`` as absolute: a leading separator, or on Windows a drive letter."""
    if os.name == "nt":
        return path[:1] in ("/", "\\") or re.match(r"[A-Za-z]:", path) is not None
    return path.startswith("/")


def _placeless(path: str) -> bool:
    """True on Windows for a local path whose file depends on the current drive or folder: ``C:x``, ``/x``, ``\\x``.

    Git, started in the repository, opens such a path from there; the checks, run
    from wherever Python runs, would read another file.
    """
    if os.name != "nt" or network_path(path):
        return False
    return path[:1] in ("/", "\\") or re.match(r"[A-Za-z]:(?![\\/])", path) is not None


def _config_target(path: str, value: str) -> str | None:
    """The file git opens for the include ``value`` in the config file at ``path``; ``None`` when it opens none.

    As git's ``interpolate_path``: ``~`` or ``~/...`` is under ``HOME`` (with no
    ``HOME`` git opens nothing), and ``%(prefix)/`` followed by an absolute path is
    that path. Any other relative path is relative to the including file.
    ``ValueError`` for a form whose file cannot be named here: ``~user``, ``~`` on
    Windows with no ``HOME`` (Git for Windows then picks a home itself), and
    ``%(prefix)/`` with a relative path (under git's own install folder), and on
    Windows a file that depends on the current drive or folder (``_placeless``).
    """
    target = _interpolated(path, value)
    if target is not None and _placeless(target):
        raise ValueError(f"{path}: the include {value!r} depends on the current drive or folder")
    return target


def _interpolated(path: str, value: str) -> str | None:
    """``_config_target`` before its check of the current drive or folder."""
    if value.startswith("%(prefix)/"):
        rest = value[len("%(prefix)/"):]
        if not _git_absolute(rest):
            raise ValueError(f"{path}: the include {value!r} lies under git's install prefix")
        return rest
    if value.startswith("~"):
        user, slash, rest = value[1:].partition("/")
        if user:
            raise ValueError(f"{path}: the include {value!r} names the home of a user")
        home = os.environ.get("HOME")
        if home is None and os.name == "nt":
            raise ValueError(f"{path}: the include {value!r} needs HOME, which is not set")
        return None if home is None else home + slash + rest
    return value if _git_absolute(value) else os.path.join(os.path.dirname(path), value)


def _config_values(value: str) -> set[str]:
    """The value of a ``key = value`` line, read two ways, both over-approximately.

    As written, with escapes undone and quotes dropped; and as git reads it, where
    an unquoted ``#`` or ``;`` starts a comment. Empty readings are left out.
    """
    kept: list[str] = []
    quoted = False
    i = 0
    while i < len(value):
        char = value[i]
        if char == "\\" and i + 1 < len(value):
            kept.append(value[i:i + 2])
            i += 2
            continue
        if char == '"':
            quoted = not quoted
        elif char in "#;" and not quoted:
            break
        kept.append(char)
        i += 1
    readings = {_unescape(value).replace('"', "").strip(), _unescape("".join(kept)).replace('"', "").strip()}
    return {reading for reading in readings if reading}


def _include_name(full: str) -> bool:
    """True for ``include.path`` and ``includeIf.<condition>.path``, the variables git follows as includes."""
    section, _, rest = full.partition(".")
    return full == "include.path" or (section == "includeif" and "." in rest and rest.rpartition(".")[2] == "path")


def _config_pairs(text: str) -> list[tuple[str, str, str]]:
    """``(name, value, kind)`` for the config ``text``: the last part of a variable's name, a value, and how it is followed.

    The text is read two ways and both count. As git reads it (``_config_entries``,
    as git 2.54 and as older git reads the space inside a value),
    where ``include.path`` and ``includeIf.*.path`` are includes (kind
    ``"include"``). And over-approximately, line by line: every ``key = value`` line
    in any section, also with continuation lines joined, its value both as written
    and without a trailing comment (``_config_values``), every ``path`` followed as
    an include too (kind ``"path"``). Other values have kind ``""``. Empty values
    are left out. ``ValueError`` when an include or ``worktree`` value as git reads
    it is not valid UTF-8, since the file git would open cannot be named here.
    """
    pairs: set[tuple[str, str, str]] = set()
    joined = re.sub(r"\\\r?\n", "", text)
    for line in (text + "\n" + joined).splitlines():
        before, sep, raw = line.partition("=")
        if not sep or before.lstrip().startswith(("#", ";")):
            continue
        name = (re.findall(r"[A-Za-z0-9-]+", before) or [""])[-1].lower()
        pairs |= {(name, value, "path" if name == "path" else "") for value in _config_values(raw)}
    for full, value in {*_config_entries(text), *_config_entries(text, False)}:
        name = full.rpartition(".")[2]
        include = _include_name(full)
        if value and (include or name == "worktree") and "\ufffd" in value:
            raise ValueError(f"the config value {full} is not valid UTF-8")
        if value:
            pairs.add((name, value, "include" if include else ""))
    return sorted(pairs)


def _include_edges(path: str, text: str) -> dict[str, int]:
    """The files the includes in config ``text`` read from ``path`` name, each with how many times git includes it.

    Each include as git reads it (``_config_entries``, both ways; the larger count
    of the two readings for each file), with its condition taken as true.
    """
    found: dict[str, int] = {}
    for verbatim in (True, False):
        counts: dict[str, int] = {}
        for full, value in _config_entries(text, verbatim):
            if value and _include_name(full):
                target = _config_target(path, value)
                if target is not None:
                    key = os.path.normcase(os.path.abspath(target))
                    counts[key] = counts.get(key, 0) + 1
        for key, count in counts.items():
            found[key] = max(found.get(key, 0), count)
    return found


def _git_includes(key: str, scan: _Scan, depth: int = 0) -> int:
    """How many files git may open for the includes of the config file ``key``, read at include ``depth``.

    Counted over the include edges of every file this ``scan`` read
    (``scan.include_edges``), whatever order the checks read them in: one open per
    include of a file plus that file's own count one level deeper, down to
    ``GIT_INCLUDE_DEPTH``, where git stops, so a loop counts as git unrolls it.
    Each file and depth is counted once (``scan.includes``). ``ValueError`` once
    the count passes ``MAX_GIT_INCLUDES``.
    """
    if depth >= GIT_INCLUDE_DEPTH:
        return 0
    if (key, depth) in scan.includes:
        return scan.includes[key, depth]
    total = 0
    for target, times in scan.include_edges.get(key, {}).items():
        total += times * (1 + _git_includes(target, scan, depth + 1))
        if total > MAX_GIT_INCLUDES:
            raise ValueError(f"{key}: git would follow more than {MAX_GIT_INCLUDES} includes from it")
    scan.includes[key, depth] = total
    return total


def _include_targets(path: str, pairs: list[tuple[str, str, str]]) -> list[str]:
    """The files git may open for the includes among ``pairs``, read from the config file at ``path`` (``_config_pairs``).

    An include as git reads it whose file cannot be named raises ``ValueError``
    (``_config_target``); a ``path`` value of the over-approximate reading that
    cannot be one is skipped. Each file is listed once: on Windows every spelling
    with the same ``normcase(abspath)``, which names one walk (``reaches_network``).
    """
    targets: dict[str, str] = {}
    for _name, value, kind in pairs:
        if not kind:
            continue
        try:
            target = _config_target(path, value)
        except ValueError:
            if kind == "include":
                raise
            continue
        if target is not None:
            targets.setdefault(os.path.normcase(os.path.abspath(target)) if os.name == "nt" else target, target)
    return list(targets.values())


def _config_problem(path: str, seen: dict[str, bool] | None = None, include: bool = False,
                    scan: _Scan | None = None) -> str | None:
    """A reason when the config file at ``path``, or a file it includes, names a network path.

    Git never reads the file for this: it is read here as text, both ways
    ``_config_pairs`` reads it, and every value in any section counts. ``url`` and
    ``pushurl`` are skipped: no command ``run_git`` runs opens them. A ``worktree``
    value must not lead to the network through a link either, nor may any file an
    include names, resolved as git resolves it (``_config_target``). A ``worktree``
    that depends on the current drive or folder (``_placeless``) is a reason itself:
    git resolves a relative one under the git dir, which holds every config whose
    ``worktree`` git uses. An include is
    followed at any depth, each file tried once per check (``seen``; past
    ``MAX_CONFIG_FILES`` includes it raises ``ValueError``, see ``_config_text``),
    and past ``MAX_GIT_INCLUDES`` includes git would follow from a file it is
    called for with ``include`` false (``_git_includes``), it raises ``ValueError``
    too, even when an include already read that file: git reads it from the top as well.
    Every walk is charged to ``scan``.
    """
    seen = {} if seen is None else seen
    scan = _Scan(None) if scan is None else scan
    text = _config_text(path, seen, scan, include)
    key = os.path.normcase(os.path.abspath(path))
    if text is None:
        if not include:
            _git_includes(key, scan)
        return None
    scan.include_edges[key] = _include_edges(path, text)
    pairs = _config_pairs(text)
    for name, value, _kind in pairs:
        scan.spend()
        if name in ("url", "pushurl"):
            continue
        if network_path(value):
            return f"{path} names a network or device path: {name} = {value}"
        if name == "worktree":
            if _placeless(value):
                return f"{path}: {name} = {value} depends on the current drive or folder"
            if scan.reach(os.path.join(os.path.dirname(path), value)):
                return f"{path}: {name} = {value} leads to a network or device path"
    for target in _include_targets(path, pairs):
        scan.spend()
        if scan.reach(target):
            return f"{path}: the include {target} leads to a network or device path"
        problem = _config_problem(target, seen, True, scan)
        if problem is not None:
            return problem
    if not include:
        _git_includes(key, scan)
    return None


def _linked(info: os.stat_result) -> bool:
    """True for the ``lstat`` of a symbolic link, a junction or any other reparse point."""
    import stat

    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _symlink_or_junction(info: os.stat_result) -> bool:
    """True for the ``lstat`` of a symbolic link or a junction, but not an unrelated reparse point.

    Unlike ``_linked``, a cloud placeholder is not a link here. ``st_reparse_tag`` is
    filled by the plain ``lstat`` (see ``_fs_lstat``) for a junction at any length the
    guard still inspects: past the limit the guard refuses instead of reading.
    """
    return stat.S_ISLNK(info.st_mode) or (os.name == "nt"
                                          and getattr(info, "st_reparse_tag", 0) == stat.IO_REPARSE_TAG_MOUNT_POINT)


def repo_network_problem(cwd: str | None, scan: _Scan | None = None) -> str | None:
    """A reason when the repository at ``cwd`` makes git open a network or device path.

    Git opens such a path while it finds the repository (a gitfile, ``commondir``),
    while it reads config (``include.path``, ``includeIf.*.path``, ``core.worktree``)
    and while it reads objects and worktrees (``objects/info/alternates``,
    ``worktrees/*/gitdir``). A status, diff or write in the repository also reads
    the config of its submodules, so every submodule git dir under ``modules`` is
    checked the same way. No ``-c`` value or variable stops that, so these files are
    read here first, as text, without following any link to a share. ``None`` when
    ``cwd`` is in no repository. ``ValueError`` for a FIFO or similar file, a link
    under ``modules``, or past a cap, the work budget or the deadline of ``scan``.
    """
    scan = _Scan(None) if scan is None else scan
    start = os.path.abspath(cwd or os.curdir)
    if scan.reach(start):
        return f"the repository folder leads to a network or device path: {start}"
    if os.environ.get("GIT_DIR"):
        if _placeless(os.environ["GIT_DIR"]):
            return f"GIT_DIR {os.environ['GIT_DIR']} depends on the current drive or folder"
        git_dir = os.path.join(start, os.environ["GIT_DIR"])
    else:
        folder = start
        while not _fs_lexists(os.path.join(folder, ".git")):
            if os.path.dirname(folder) == folder:
                return None
            folder = os.path.dirname(folder)
        git_dir = os.path.join(folder, ".git")
    return _git_dir_problem(git_dir, {}, scan)


def _remote_problem(url: str, scan: _Scan | None = None) -> str | None:
    """A reason when ``ls-remote`` of ``url`` would make git open a network or device path.

    Git reads a URL with a scheme (``scheme://``) as one, ``host:path`` with no
    ``/`` before the colon (and no drive letter) as ssh, and anything else as a
    local path. ``ssh``, ``http`` and ``https`` name a host on purpose and are left
    to the transport rules. A file URL or a local path makes git run
    ``upload-pack`` in that repository, which reads its config, includes and all:
    so the path must be local, and the repository at it (each place git looks:
    ``<path>/.git``, ``<path>``, ``<path>.git/.git``, ``<path>.git``) must pass the
    checks of ``repo_network_problem``. A leading ``~`` is resolved as git resolves
    it (``_config_target``). A file URL with a host or with ``%`` escapes is
    refused outright.
    """
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", url):
        scheme, rest = url.split("://", 1)
        if scheme.lower() != "file":
            return None
        if "%" in rest or not rest.startswith("/"):
            return f"the file URL is not a plain local path: {url}"
        path = rest[1:] if os.name == "nt" and re.match(r"/[A-Za-z]:", rest) else rest
    else:
        colon, slash = url.find(":"), url.find("/")
        if colon >= 0 and not 0 <= slash < colon and not (os.name == "nt" and re.match(r"[A-Za-z]:", url)):
            return None  # host:path, which git reaches over ssh
        path = _config_target(url, url) if url.startswith("~") else url  # git expands ~ as for an include
        if path is None:
            return None
    scan = _Scan(None) if scan is None else scan
    if network_path(path) or scan.reach(path):
        return f"the remote leads to a network or device path: {url}"
    if _placeless(path):
        return f"the remote {url} depends on the current drive or folder"
    if not _git_absolute(path):
        return f"the remote {url} is not an absolute path: git would resolve it in its own empty folder"
    seen: dict[str, bool] = {}
    for candidate in (os.path.join(path, ".git"), path, path + ".git/.git", path + ".git"):
        if scan.reach(candidate):
            return f"the remote leads to a network or device path: {candidate}"
        if _fs_lexists(candidate):
            problem = _git_dir_problem(candidate, seen, scan)
            if problem is not None:
                return f"the remote {url}: {problem}"
    return None


def _git_dir_problem(git_dir: str, seen: dict[str, bool], scan: _Scan) -> str | None:
    """A reason when the git dir or gitfile at ``git_dir`` makes git open a network or device path.

    The checks of ``repo_network_problem``, which every config file read shares
    through ``seen``, and every check before the same git call through ``scan``.
    """
    if scan.reach(git_dir):
        return f"the git dir leads to a network or device path: {git_dir}"
    if _fs_isfile(git_dir):
        scan.spend()
        gitfile = _local_text(git_dir, scan=scan) or ""
        line = gitfile.split("\n", 1)[0].strip()
        target = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
        if _placeless(target):
            return f"the gitfile names {target}, which depends on the current drive or folder"
        git_dir = os.path.join(os.path.dirname(git_dir), target)
        if network_path(target) or scan.reach(git_dir):
            return f"the gitfile names a network or device path: {target}"
    common = git_dir
    scan.spend()
    named = _local_text(os.path.join(git_dir, "commondir"), scan=scan) or ""
    named = named.strip()
    if named:
        if _placeless(named):
            return f"commondir names {named}, which depends on the current drive or folder"
        common = os.path.join(git_dir, named)
        if network_path(named) or scan.reach(common):
            return f"commondir names a network or device path: {named}"
    problem = _store_problem(common, git_dir, seen, scan)
    return problem if problem is not None else _modules_problem(common, seen, scan)


def _link_problem(folder: str, name: str, scan: _Scan) -> str | None:
    """A reason when ``<folder>/<name>`` is a symbolic link or junction to the network or out of ``folder``.

    Git follows it to read refs, worktrees or objects, and git never makes one. Another
    reparse point (a cloud placeholder) is no link and is left alone. Every walk is
    charged to ``scan``.
    """
    import stat

    path = os.path.join(folder, name)
    try:
        info = _fs_lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not _symlink_or_junction(info):
        return None
    if scan.reach(path):
        return f"{name} leads to a network or device path: {path}"
    scan.charge_path(folder)
    scan.charge_path(path)
    root = os.path.normcase(_fs_realpath(folder))
    if not os.path.normcase(_fs_realpath(path)).startswith(root + os.sep):
        return f"{name} is a link out of the git dir: {path}"
    return None


def _alternates_problem(git_dir: str) -> str | None:
    """A reason when ``git_dir`` has an ``objects/info/alternates`` or ``http-alternates`` file, whatever it holds.

    Git would read objects of another repository through it; a clone made with
    ``--shared`` or ``--reference`` has one.
    """
    for name in ("alternates", "http-alternates"):
        path = os.path.join(git_dir, "objects", "info", name)
        if _fs_lexists(path):
            return (f"objects/info/{name} borrows objects from another repository: {path}; "
                    "re-clone it without --shared or --reference")
    return None


def _reftable_problem(git_dir: str, scan: _Scan) -> str | None:
    """A reason when ``<git_dir>/reftable/tables.list`` names a table that is not a plain file of that folder.

    Git joins each line onto the reftable folder and follows ``..`` and links, so any
    other line would read the refs of another repository. A named table that is a
    link out of the git dir is a reason too (``_link_problem``).
    """
    folder = os.path.join(git_dir, "reftable")
    scan.spend()
    listed = _local_text(os.path.join(folder, "tables.list"), scan=scan)
    for line in (listed or "").splitlines():
        scan.spend()
        if not line:
            continue
        if line in (".", "..") or any(c in line for c in "/\\:"):
            return f"reftable/tables.list names a table outside the reftable folder: {line}"
        problem = _link_problem(folder, line, scan)
        if problem is not None:
            return problem
    return None


def _store_problem(common: str, git_dir: str, seen: dict[str, bool], scan: _Scan) -> str | None:
    """A reason when the config, refs, objects or worktrees of a git dir name a network or device path.

    Any alternates file, in the git dir or the common dir, is a reason too
    (``_alternates_problem``), and so is a link out of the git dir at ``objects`` or
    at any entry of ``objects``, ``objects/pack`` and ``objects/info`` (loose object
    folders, packs, indexes, graphs). Links are checked before anything is read
    through them. The part of ``git_dir`` and the part of ``common`` are each checked once per ``scan``.
    """
    if scan.first("git dir", git_dir):
        problem = (_link_problem(git_dir, "refs", scan) or _link_problem(git_dir, "reftable", scan)
                   or _reftable_problem(git_dir, scan) or _link_problem(git_dir, "objects", scan)
                   or _link_problem(git_dir, os.path.join("objects", "info"), scan)
                   or _alternates_problem(git_dir)
                   or _config_problem(os.path.join(git_dir, "config.worktree"), seen, scan=scan))
        if problem is not None:
            return problem
    if not scan.first("common dir", common):
        return None
    problem = (_link_problem(common, "refs", scan) or _link_problem(common, "reftable", scan)
               or _reftable_problem(common, scan) or _link_problem(common, "worktrees", scan) or _link_problem(common, "objects", scan)
               or _config_problem(os.path.join(common, "config"), seen, scan=scan))
    if problem is not None:
        return problem
    for folder in ("objects", os.path.join("objects", "pack"), os.path.join("objects", "info")):
        if _fs_isdir(os.path.join(common, folder)):
            for entry in scan.names(os.path.join(common, folder)):
                problem = _link_problem(common, os.path.join(folder, entry), scan)
                if problem is not None:
                    return problem
    problem = _alternates_problem(common)
    if problem is not None:
        return problem
    worktrees = os.path.join(common, "worktrees")
    if _fs_isdir(worktrees):
        for entry in scan.names(worktrees):
            for name in ("gitdir", "commondir"):
                scan.spend()
                line = _local_text(os.path.join(worktrees, entry, name), scan=scan) or ""
                line = line.strip()
                if _placeless(line):
                    return f"worktrees/{entry}/{name} names {line}, which depends on the current drive or folder"
                if line and network_path(line):
                    return f"worktrees/{entry}/{name} names a network or device path: {line}"
                if line and scan.reach(os.path.join(worktrees, entry, line)):
                    return f"worktrees/{entry}/{name} names a network or device path: {line}"
    return None


def _modules_problem(common: str, seen: dict[str, bool], scan: _Scan) -> str | None:
    """A reason when a submodule git dir under ``<common>/modules`` makes git open a network or device path.

    Every folder there that holds a ``config`` is a git dir, checked like the
    repository's own (``_store_problem``), and so are the git dirs in its own
    ``modules``. Git never puts a link in that tree, so a link, junction or other
    reparse point there raises ``ValueError``. Each ``modules`` tree is walked once
    per ``scan``, and every entry listed is charged to it.
    """
    import stat

    if not scan.first("modules", common):
        return None
    pending = [os.path.join(common, "modules")]
    while pending:
        folder = pending.pop()
        try:
            info = _fs_lstat(folder)
        except (FileNotFoundError, NotADirectoryError):
            continue
        if _linked(info):
            raise ValueError(f"{folder} is a link")
        if not stat.S_ISDIR(info.st_mode):
            continue
        names = scan.names(folder)
        if "config" in names:
            problem = _store_problem(folder, folder, seen, scan)
            if problem is not None:
                return problem
            names = ["modules"] if "modules" in names and scan.first("modules", folder) else []
        pending += [os.path.join(folder, name) for name in names]
    return None


def _read_only(args: list[str], transport: bool) -> bool:
    if transport:
        return len(args) == 3 and args[:2] == ["ls-remote", "--"]
    if not args or args[0] not in READ_ONLY_GIT:
        return False
    verbs = READ_ONLY_GIT[args[0]]
    if verbs is None:
        return True
    if len(args) == 1:
        return not verbs or "" in verbs
    return bool(args[1]) and args[1] in verbs


def _spells(arg: str, options: tuple[str, ...]) -> bool:
    """True when ``arg`` is a long option in ``options`` or a prefix of one, with or without ``=value``.

    Git takes a unique prefix wherever parse-options reads the options (``status``,
    ``apply``, ``diff --no-index``...). A real option that is itself a prefix of
    one, such as ``--text`` of ``--textconv``, is taken as itself (``_EXACT_OPTIONS``).
    """
    name = arg.split("=", 1)[0]
    if not name.startswith("--") or len(name) <= 2 or name in _EXACT_OPTIONS:
        return False
    return any(full.startswith(name) for full in options)


def _shorts(arg: str, valued: str) -> str:
    """The short options bundled in ``arg`` up to the first that takes the rest as its value."""
    if arg[:1] != "-" or arg[1:2] in ("", "-"):
        return ""
    found = ""
    for char in arg[1:]:
        found += char
        if char in valued:
            break
    return found


def _porcelain_status(args: list[str]) -> bool:
    """True when ``status`` prints a porcelain form: no long, short or verbose form (textconv, a summary child)."""
    options = args[1:args.index("--")] if "--" in args else args[1:]
    porcelain = any(arg == "--porcelain" or arg.startswith("--porcelain=") for arg in options)
    other = any(_spells(arg, ("--long", "--short", "--verbose", "--no-porcelain")) or
                set(_shorts(arg, "u")) & {"s", "v"} for arg in options)
    return porcelain and not other


def _forced(args: list[str]) -> list[str]:
    """``args`` with the forced options of a diff command; ``ValueError`` for an option that undoes one."""
    at = _DIFF_GIT.get(args[0])
    if at is None:
        return args
    if args[0] == "status" and not _porcelain_status(args):
        raise ValueError("run_git runs status in porcelain form only (--porcelain, no -s, --long or -v)")
    for arg in args[at:]:
        if arg == "--":
            break
        if _spells(arg, _FORCED_OPTIONS):
            raise ValueError(f"run_git sets {arg.split('=', 1)[0]!r} itself")
    forced = ("--ignore-submodules=dirty",) if args[0] == "status" else _DIFF_OPTIONS
    return [*args[:at], *forced, *args[at:]]


def _writes(args: list[str]) -> bool:
    if not args or args[0] not in WRITE_GIT:
        return False
    verbs = WRITE_GIT[args[0]]
    if verbs is not None and (len(args) < 2 or args[1] not in verbs):
        return False
    if args[:2] == ["worktree", "add"] and "--no-checkout" not in args:
        return False  # the checkout runs as its own call, in the new worktree's config context
    three_way = args[0] == "apply" and any(_spells(arg, ("--3way",)) or "3" in _shorts(arg, "pC") for arg in args)
    return not three_way and not any(_spells(arg, ("--recurse-submodules",)) for arg in args)


def _config_drivers(path: str, seen: dict[str, bool] | None = None, include: bool = False,
                    scan: _Scan | None = None) -> set[str]:
    """``filter.<name>`` and ``hook.<name>`` of every section in the config file at ``path`` and the files it includes.

    Read as text, like ``_config_problem``: every section header
    (``_section_headers``), wherever it stands on its line, every variable as git reads it
    (``_config_entries``), and every include of either reading of
    ``_config_pairs`` followed, conditional or not, at any depth. Each file is tried
    once per check (``seen``); past ``MAX_CONFIG_FILES`` includes it raises
    ``ValueError``.
    """
    seen = {} if seen is None else seen
    scan = _Scan(None) if scan is None else scan
    text = _config_text(path, seen, scan, include)
    if text is None:
        return set()
    found: set[str] = set()
    for section, sub in _section_headers(text):
        if sub is None:
            section, _, sub = section.partition(".")
            sub = sub.lower()  # the old [section.name] form folds the name
        else:
            sub = re.sub(r"\\(.)", r"\1", sub)
        if sub and section.lower() in ("filter", "hook"):
            found.add(f"{section.lower()}.{sub}")
    for full, _value in _config_entries(text):
        section, _, rest = full.partition(".")
        sub = rest.rpartition(".")[0]
        if sub and section in ("filter", "hook"):
            found.add(f"{section}.{sub}")
    for target in _include_targets(path, _config_pairs(text)):
        scan.spend()
        found |= _config_drivers(target, seen, True, scan)
    return found


def _drivers(argv: list[str], cwd: str | None, env: dict[str, str], scan: _Scan) -> set[str] | None:
    """Every ``filter.<name>`` and ``hook.<name>`` that git sees with ``argv`` and ``env`` from ``cwd``.

    Git lists them in this very config context (scopes, includes and conditions as
    the command will see them). The repository's own config files are also read as
    text, every include followed, so a name that only another context sees (a linked
    worktree, a ``config.worktree``) is caught too. ``None`` when either read fails
    or runs out of the budget of ``scan``; past its deadline, ``ValueError`` or
    ``TimeoutExpired``.
    """
    common = {"cwd": cwd, "env": env, "shell": False, "stdin": subprocess.DEVNULL, "capture_output": True,
              "encoding": "utf-8", "errors": "replace"}
    listed = subprocess.run([*argv, "config", "--null", "--name-only", "--get-regexp", r"^(filter|hook)\."],
                            timeout=scan.remaining(), **common)
    if listed.returncode not in (0, 1) or "\ufffd" in listed.stdout:
        return None
    names = {key.rpartition(".")[0] for key in listed.stdout.split("\0") if key.count(".") >= 2}
    dirs = subprocess.run([*argv, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
                          timeout=scan.remaining(), **common)
    lines = dirs.stdout.splitlines()
    if dirs.returncode != 0 or len(lines) != 2:
        return names  # not in a repository: no repository config exists
    git_dir, common_dir = lines
    files = [os.path.join(common_dir, "config"), os.path.join(common_dir, "config.worktree"),
             os.path.join(git_dir, "config.worktree")]
    worktrees = os.path.join(common_dir, "worktrees")
    try:
        if _link_problem(common_dir, "worktrees", scan) is not None:
            return None
        if _fs_isdir(worktrees):
            files += [os.path.join(worktrees, entry, "config.worktree") for entry in scan.names(worktrees)]
        seen: dict[str, bool] = {}
        for config in files:
            names |= _config_drivers(config, seen, scan=scan)
    except (OSError, ValueError):
        return None
    return names


def _neutralisers(names: set[str]) -> list[tuple[str, str]]:
    """Config values that switch off each filter driver and config hook in ``names``."""
    pairs: list[tuple[str, str]] = []
    for prefix in sorted(names):
        if prefix.startswith("filter."):
            pairs += [(f"{prefix}.clean", ""), (f"{prefix}.smudge", ""), (f"{prefix}.process", ""),
                      (f"{prefix}.required", "false")]
        else:
            pairs += [(f"{prefix}.enabled", "false"), (f"{prefix}.event", "")]
    return pairs


def run_git(args: list[str], cwd: str | None = None, input: str | bytes | None = None, *, protected: bool = False,
            transport: bool = False, timeout: float | None = None, config: tuple[str, ...] = (),
            max_output_bytes: int | None = None, deadline: float | None = None,
            binary: bool = False) -> subprocess.CompletedProcess:
    """Run a read-only builtin ``git`` command that no repository config can make start a program.

    Only the commands and verbs in ``READ_ONLY_GIT`` run (``ValueError`` otherwise).
    None of them writes (``GIT_OPTIONAL_LOCKS=0`` keeps ``status`` and ``diff`` from
    rewriting the index), so no hook (``core.hooksPath`` or ``hook.<name>.command``),
    auto gc or maintenance runs, and no alias runs (builtins win). ``status`` and
    ``diff`` read work-tree files, so a clean filter could run: they neutralise every
    filter driver and config hook as ``run_git_write`` does, and point hooks at an
    empty folder even when protected. Every diff command runs with ``--no-ext-diff
    --no-textconv --ignore-submodules=dirty --submodule=short`` (``status`` with the
    last but one), so no external diff, textconv or git child inside a submodule
    runs; an option that would undo one of them raises ``ValueError``. ``status`` runs in porcelain form only (no ``-v`` textconv, no
    submodule summary child); changes inside submodules are read separately, by
    ``submodule_changes``. ``--alternate-refs`` (runs ``core.alternateRefsCommand``),
    ``--remerge-diff`` and ``--diff-merges`` (a remerge runs merge drivers) and
    ``--output`` (writes a file), or a prefix of one, raise ``ValueError``. System
    and global config are skipped (the global file is the empty null device) and so
    are system attributes. ``-c`` values win over every config file and include, and
    switch off fsmonitor, the pager, ssh, askpass, credential helpers, external diff,
    signature checks and every signature program (a pretty format's ``%G?`` too, as
    ``format.pretty`` is the default one), the submodule summary, the alternate refs
    command, the mailmap, auto gc, maintenance, submodule recursion, a remerge
    diff by default (``log.diffMerges``), and the multi-pack-index and commit-graph
    files (a multi-pack-index can name a pack of another repository, and a
    commit-graph can give a commit another tree; git reads the packs and
    objects themselves instead);
    hooks point at a fresh empty folder outside the repository. The environment
    allows no transport at all (``GIT_ALLOW_PROTOCOL``, which beats every
    ``protocol.<name>.allow``), turns off lazy fetches of missing objects, replace
    refs, grafts and every trace target. A repository whose files name a network or
    device path (``repo_network_problem``) gets exit 128 and git never starts, since
    git would open that path while reading them; before ``status``, ``diff`` or a
    write, the git dir of every gitlink folder in the work tree is checked the same
    way (``_gitlinks_problem``). These checks share one work budget
    (``MAX_SCAN_ENTRIES``) and visit each git dir once; past the budget, or past
    ``timeout``, the call gets exit 128 and git never starts. ``timeout`` bounds
    the whole call, checks and git together; with ``None`` it is
    ``GIT_TIMEOUT_SECONDS``, and git running past it gets exit 128 instead of
    ``TimeoutExpired``. A repository that borrows objects (any ``objects/info/alternates``
    or ``http-alternates`` file, or ``GIT_ALTERNATE_OBJECT_DIRECTORIES`` set) gets
    exit 128 too. Every such refusal is a ``GitRefused``, never git's answer. ``GIT_CONFIG_PARAMETERS`` and the
    git location variables pass through. ``config`` values go before every override
    above, so they can never undo one. With ``input=None`` stdin is closed;
    ``binary=True`` passes bytes both ways, untranslated.

    ``protected=True`` also reads system and global config, which only the user
    and the administrator can write, and leaves ``core.hooksPath`` alone: the
    reads that locate the hooks folder must see the folder real git runs. Every
    other ``-c`` value and variable stays.

    ``transport=True`` is for ``ls-remote -- <url>`` of an already resolved URL. It
    runs in the fresh empty folder with the location variables removed and
    discovery stopped at that folder, so no repository config is read at all. It
    reads protected config, so the user's ssh, askpass and credential helper work,
    and allows only the ``file``, ``ssh``, ``http`` and ``https`` transports: no
    ``ext::``, no ``git://`` proxy command, no remote helper. A local remote makes
    git read that repository's files, so it gets the checks of a repository first
    (``_remote_problem``).

    ``max_output_bytes`` opts into isolated object reads only: inherited ``GIT_*``
    values are scrubbed, the working tree owns its ``.git`` entry, stdout is read
    as at most the limit plus one byte before decoding, and stderr is discarded.
    Git runs in a git dir written for the call, in an empty folder, with the
    validated object store of the working tree as ``GIT_OBJECT_DIRECTORY``: no
    config, ref, HEAD or worktree file of the repository reaches it, and the object
    format is the one of the queried id. Its checks before git share one ``_Scan``
    with git itself, as in ``_run``: past its budget or its deadline, or past the byte limit, the call is
    a ``GitRefused`` with exit 128. Git past an explicit ``timeout`` is killed and
    reaped before ``TimeoutExpired`` is raised; with ``None``, ``GIT_TIMEOUT_SECONDS``
    applies and git past it is refused. A ``deadline`` (a ``time.monotonic`` value)
    ends the call earlier when it comes first, so several calls can share one. This
    mode takes no input, protected config, transport or extra config values, and
    only this mode takes a ``deadline``.
    """
    if not _read_only(args, transport):
        raise ValueError(f"run_git runs read-only commands only, not {args[:2]!r}")
    options = args[:args.index("--")] if "--" in args else args
    refused = [arg.split("=", 1)[0] for arg in options if _spells(arg, _REFUSED_OPTIONS)]
    if refused:
        raise ValueError(f"run_git never runs {refused[0]!r}")
    if max_output_bytes is not None:
        if protected or transport or input is not None or config:
            raise ValueError("bounded object capture takes no input, protected config, transport or config")
        return _capture_git(args, cwd, timeout, binary, max_output_bytes, deadline)
    if deadline is not None:
        raise ValueError("only a bounded object capture takes a deadline")
    return _run(_forced(args), cwd, input, protected=protected, transport=transport, timeout=timeout,
                config=config, binary=binary, neutral=args[0] in _FILTERING_GIT)


def _capture_git(args: list[str], cwd: str | None, timeout: float | None,
                 binary: bool, limit: int, deadline: float | None = None) -> subprocess.CompletedProcess:
    """Isolated, bounded capture for the exact local object queries used by reports."""
    import concurrent.futures
    import stat
    import tempfile
    import time

    object_query = (len(args) == 3 and args[:2] in (["cat-file", "-t"], ["cat-file", "-s"], ["cat-file", "blob"])
                    and _OBJECT_RE.fullmatch(args[2]) is not None)
    tree_query = (len(args) == 6 and args[:3] == ["ls-tree", "-z", "--full-tree"]
                  and _OBJECT_RE.fullmatch(args[3]) is not None and args[4] == "--"
                  and args[5].startswith(":(literal)") and len(args[5]) > len(":(literal)"))
    if type(limit) is not int or limit < 0 or not (object_query or tree_query):
        raise ValueError("bounded capture runs full-id object queries only, with a nonnegative byte limit")
    object_format = "sha256" if len(args[2] if object_query else args[3]) == 64 else "sha1"

    def refused(problem: str) -> GitRefused:
        message = f"red-rabbit: refused: {problem}\n"
        return GitRefused(["git", *args], 128, b"" if binary else "", message.encode() if binary else message)

    if not cwd:
        return refused("bounded object capture needs a working-tree root")
    root = os.path.abspath(cwd)
    marker = os.path.join(root, ".git")
    scan = _Scan(timeout)
    if deadline is not None:
        scan.deadline = min(scan.deadline, deadline)

    def plain(path: str, directory: bool) -> os.stat_result:
        target = current = os.path.abspath(path)
        paths = [current]
        while os.path.dirname(current) != current:
            current = os.path.dirname(current)
            paths.append(current)
        scan.charge_path(target)
        for current in reversed(paths):
            info = _fs_lstat(current)
            kind = stat.S_ISDIR if current != target or directory else stat.S_ISREG
            if _linked(info) or not kind(info.st_mode):
                raise ValueError(f"{current} is not a plain {'directory' if kind is stat.S_ISDIR else 'file'}")
        return info

    def path_text(path: str) -> str:
        before = plain(path, False)
        with _fs_open_nofollow(path) as handle:
            opened = _fs_fstat(handle.fileno())
            if _linked(opened) or not stat.S_ISREG(opened.st_mode) or (before.st_dev, before.st_ino) != (
                    opened.st_dev, opened.st_ino):
                raise ValueError(f"{path} changed while opening it")
            value = handle.read(65537)
        if len(value) > 65536:
            raise ValueError(f"{path} is too long")
        value = value.rstrip("\r\n")
        if not value or any(c in value for c in "\0\r\n"):
            raise ValueError(f"{path} does not hold one plain path")
        return value

    try:
        if network_path(root):
            return refused("the working tree leads to a network or device path")
        plain(root, True)
        seen = _fs_lstat(marker)
        if _linked(seen):
            return refused("the .git entry is a link or reparse point")
        git_dir = common = marker
        if stat.S_ISREG(seen.st_mode):
            line = path_text(marker)
            if not line.startswith("gitdir: ") or not line[len("gitdir: "):].strip():
                return refused("the .git file does not name a linked worktree")
            named = line[len("gitdir: "):].strip()
            if network_path(named):
                return refused("the gitfile names a network or device path")
            if _placeless(named):
                return refused(f"the gitfile names {named}, which depends on the current drive or folder")
            git_dir = os.path.abspath(os.path.join(root, named))
            plain(git_dir, True)
            worktrees = os.path.dirname(git_dir)
            common = os.path.dirname(worktrees)
            if (os.path.normcase(os.path.basename(worktrees)) != os.path.normcase("worktrees")
                    or os.path.normcase(os.path.basename(common)) != os.path.normcase(".git")):
                return refused("the gitfile is not inside a common .git/worktrees directory")
            for name, expected in (("gitdir", marker), ("commondir", common)):
                named = path_text(os.path.join(git_dir, name))
                if network_path(named) or _placeless(named) or os.path.normcase(os.path.abspath(os.path.join(git_dir, named))) != \
                        os.path.normcase(expected):
                    return refused(f"the linked worktree {name} does not resolve back exactly")
        elif not stat.S_ISDIR(seen.st_mode):
            return refused("the .git entry is not a plain directory or linked-worktree file")
        plain(common, True)
        objects = os.path.join(common, "objects")
        plain(objects, True)
        pending = [objects]
        while pending:
            folder = pending.pop()
            with _fs_scandir(folder) as entries:
                for entry in entries:
                    scan.spend()
                    info = _fs_lstat(entry.path)
                    if _linked(info) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                        return refused(f"{entry.path} is not a plain object-store entry")
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(entry.path)
        problem = portable_layout_problem(os.path.dirname(common), PORTABLE_LIVE_DIR) or _alternates_problem(common)
    except (OSError, ValueError) as exc:
        return refused(f"cannot check the repository files: {exc}")
    if problem is not None:
        return refused(problem)
    with tempfile.TemporaryDirectory(prefix="redrabbit-git-") as empty:
        # Git reads no file of the target but its objects: this git dir, written here, holds
        # the config, HEAD and refs, and the object format is the one of the queried id.
        trusted = os.path.join(empty, "git")
        for folder in ("refs", "objects"):
            _fs_makedirs(os.path.join(trusted, folder))
        with _fs_open_text(os.path.join(trusted, "HEAD"), "w", encoding="ascii", newline="\n") as handle:
            handle.write("ref: refs/heads/none\n")
        with _fs_open_text(os.path.join(trusted, "config"), "w", encoding="ascii", newline="\n") as handle:
            handle.write("[core]\n\trepositoryformatversion = 1\n\tbare = true\n"
                         f"[extensions]\n\tobjectFormat = {object_format}\n")
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                   GIT_ATTR_NOSYSTEM="1", GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0",
                   GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="none",
                   GIT_GRAFT_FILE=os.path.join(empty, "grafts"), GIT_OPTIONAL_LOCKS="0",
                   GIT_DIR=trusted, GIT_OBJECT_DIRECTORY=objects,
                   GIT_TRACE2="0", GIT_TRACE2_PERF="0", GIT_TRACE2_EVENT="0")
        argv = ["git", "--no-pager"]
        for value in (*GIT_OVERRIDES, "core.warnAmbiguousRefs=false", f"core.hooksPath={empty}"):
            argv += ["-c", value]
        argv += args
        try:
            scan.remaining()
        except ValueError as exc:
            return refused(str(exc))

        def left() -> float:
            return max(0, scan.deadline - time.monotonic())

        with subprocess.Popen(argv, cwd=empty, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False) as child:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                read = pool.submit(child.stdout.read, limit + 1)
                try:
                    raw = read.result(timeout=left())
                    if len(raw) > limit:
                        child.kill()
                        child.wait()
                        return refused(f"object capture exceeds {limit} bytes")
                    code = child.wait(timeout=left())
                except (TimeoutError, subprocess.TimeoutExpired):
                    child.kill()
                    child.wait()
                    if timeout is None:
                        return refused(f"git ran past the {scan.timeout} s timeout")
                    raise subprocess.TimeoutExpired(argv, timeout) from None
                except BaseException:
                    child.kill()
                    child.wait()
                    raise
        return subprocess.CompletedProcess(argv, code, raw if binary else raw.decode("utf-8", "replace"),
                                           b"" if binary else "")


def _porcelain_entries(output: str) -> list[tuple[str, str]]:
    """``(status, path)`` pairs of ``status --porcelain=v1 -z`` output; a rename's original path is skipped."""
    fields = output.split("\0")
    found: list[tuple[str, str]] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        if entry[0] in "RC" or entry[1] in "RC":
            i += 1
        found.append((entry[:2], entry[3:]))
    return found


def read_blob(spec: str, cwd: str | None = None, *, timeout: float | None = None) -> subprocess.CompletedProcess:
    """The bytes of the blob ``spec`` names, as ``cat-file blob`` gives them, through ``run_git``.

    The name is resolved to an object id first, so the size checked is the size
    read: a blob larger than ``MAX_BLOB_BYTES`` is never read and gets exit 128 and
    a ``larger than`` message, a ``GitRefused`` like every refusal of the calls it
    makes. stdout and stderr are bytes.
    """
    named = run_git(["rev-parse", "--verify", "--quiet", spec], cwd, timeout=timeout, binary=True)
    oid = named.stdout.decode("ascii", "replace").strip()
    if isinstance(named, GitRefused):
        return named
    if named.returncode != 0 or not _OBJECT_RE.fullmatch(oid):
        return subprocess.CompletedProcess(named.args, named.returncode or 128, b"", named.stderr)
    sized = run_git(["cat-file", "-s", oid], cwd, timeout=timeout, binary=True)
    size = sized.stdout.strip()
    if isinstance(sized, GitRefused):
        return sized
    if sized.returncode != 0 or not size.isdigit():
        return subprocess.CompletedProcess(sized.args, sized.returncode or 128, b"", sized.stderr)
    if int(size) > MAX_BLOB_BYTES:
        message = f"red-rabbit: refused: {spec} is larger than {MAX_BLOB_BYTES} bytes\n"
        return GitRefused(sized.args, 128, b"", message.encode())
    return run_git(["cat-file", "blob", oid], cwd, timeout=timeout, binary=True)


def submodule_changes(cwd: str, *, timeout: float | None = None,
                      ignored: bool = False) -> list[tuple[str, str]] | None:
    """``(status, path)`` pairs for every change inside a gitlink folder of the repository at ``cwd``.

    ``status`` runs with ``--ignore-submodules=dirty`` (no git child inside a
    submodule), so it reports a submodule whose HEAD moved but nothing changed
    inside one. This reads that part with hardened calls only: for every gitlink in
    the index (``ls-files -s``) whose folder is a repository of its own, a
    porcelain ``status`` there, which lists its own drivers and runs every guard of
    ``run_git``, and the same for its submodules, ``MAX_SUBMODULE_DEPTH`` deep. Only
    a submodule git manages counts as one: its ``.git`` is a gitfile into this
    repository's ``modules`` folder and its work tree is the folder. Any other folder
    (not checked out, or a repository started in it, whose own excludes could hide
    what it holds) is walked: every entry in it, ``.git`` too, counts as untracked,
    since plain git would not look there at all. A link, junction or other reparse
    point at the folder or at any folder above it (up to ``cwd``) is a change
    (`` T``) and is never followed. ``ignored=True`` lists ignored files too
    (``--ignored=traditional``, ``core.excludesFile`` empty), for a check that
    compares a before with an after. Paths are relative to ``cwd`` with ``/``
    separators. ``None`` when any read fails, past the depth, past
    ``MAX_SUBMODULE_ENTRIES`` entries, or once ``timeout`` seconds have passed.
    """
    import time

    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        return _submodule_changes(cwd, deadline, ignored, 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _submodule_changes(cwd: str, deadline: float | None, ignored: bool,
                       depth: int) -> list[tuple[str, str]] | None:
    import stat
    import time

    def left() -> float | None:
        if deadline is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("git", 0)
        return remaining

    if depth > MAX_SUBMODULE_DEPTH:
        return None
    listed = run_git(["ls-files", "-s", "-z"], cwd, protected=True, timeout=left())
    if listed.returncode != 0:
        return None
    gitlinks = sorted({entry.split("\t", 1)[1] for entry in listed.stdout.split("\0")
                       if entry.startswith("160000 ") and "\t" in entry})
    if not gitlinks:
        return []
    common = run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd, protected=True,
                     timeout=left())
    if common.returncode != 0:
        return None
    modules = os.path.normcase(_fs_realpath(os.path.join(common.stdout.strip(), "modules")))
    base = _fs_realpath(cwd)
    found: list[tuple[str, str]] = []
    for gitlink in gitlinks:
        parts = gitlink.split("/")
        folder = os.path.join(cwd, *parts)
        kind = "folder"
        for count in range(1, len(parts) + 1):
            try:
                info = _fs_lstat(os.path.join(cwd, *parts[:count]))
            except (FileNotFoundError, NotADirectoryError):
                kind = "missing"
                break
            if _linked(info):
                kind = "link"
                break
            if not stat.S_ISDIR(info.st_mode):
                kind = "missing"
                break
        if kind == "folder" and os.path.normcase(_fs_realpath(folder)) != os.path.normcase(
                os.path.join(base, *parts)):
            kind = "link"
        if kind == "link":
            found.append((" T", gitlink))  # never followed: what it leads to is not this folder
            continue
        if kind == "missing":
            continue  # missing, or a file: the parent status reports it
        top = None
        gitfile = os.path.join(folder, ".git")
        try:
            line = "" if _fs_islink(gitfile) else (_local_text(gitfile) or "").split("\n", 1)[0].strip()
        except ValueError:
            return None
        named = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
        if named:
            if network_path(named) or reaches_network(os.path.join(folder, named)):
                return None
            target = os.path.normcase(_fs_realpath(os.path.join(folder, named)))
        if named and target.startswith(modules + os.sep):
            shown = run_git(["rev-parse", "--show-toplevel"], folder, protected=True, timeout=left())
            if shown.returncode == 0 and os.path.normcase(_fs_realpath(shown.stdout.strip())) == \
                    os.path.normcase(_fs_realpath(folder)):
                top = folder
        if top is None:
            problems: list[OSError] = []
            for root, dirs, files in _fs_walk(folder, onerror=problems.append):
                left()
                rel = os.path.relpath(root, cwd).replace(os.sep, "/")
                found += [("??", f"{rel}/{name}") for name in sorted(dirs + files)]
                if len(found) > MAX_SUBMODULE_ENTRIES:
                    return None
                # A link or junction is an entry, never followed (os.walk enters a junction).
                dirs[:] = [name for name in dirs if not _linked(_fs_lstat(os.path.join(root, name)))]
            if problems:
                return None
            continue
        args = ["status", "--porcelain=v1", "-z", "--untracked-files=all", *(["--ignored=traditional"] * ignored)]
        status = run_git(args, top, protected=True, timeout=left(),
                         config=("core.excludesFile=",) if ignored else ())
        inner = _submodule_changes(top, deadline, ignored, depth + 1)
        if status.returncode != 0 or inner is None:
            return None
        found += [(code, f"{gitlink}/{name}") for code, name in [*_porcelain_entries(status.stdout), *inner]]
        if len(found) > MAX_SUBMODULE_ENTRIES:
            return None
    return found


def run_git_write(args: list[str], cwd: str | None = None, input: str | bytes | None = None, *,
                  timeout: float | None = None, config: tuple[str, ...] = (), binary: bool = False,
                  index_file: str | None = None) -> subprocess.CompletedProcess:
    """Run one of the writes in ``WRITE_GIT`` so that no repository content can start a program.

    A write can run hooks (``post-checkout``, ``reference-transaction``,
    ``post-index-change``) and filters (``clean``, ``smudge``, ``process``). It runs
    with every override and variable of ``run_git``, hooks pointing at a fresh
    empty folder, and every filter driver and config hook that git would see from
    ``cwd`` (``_drivers``) switched off: no command, no ``process``, not
    ``required``, and each config hook disabled with no event. So a filtered file
    is written as stored, and a promisor repository's missing object fails instead
    of being fetched. ``worktree add`` must take ``--no-checkout``: its own
    checkout runs in a child git whose config context (``includeIf gitdir``,
    ``config.worktree``) is the new worktree's, so the caller fills the new worktree
    with ``reset --hard --no-recurse-submodules`` run there. ``apply --3way`` (merge
    drivers) and any ``--recurse-submodules`` raise ``ValueError``.

    It reads system and global config, as plain git does, so a checkout or an apply
    keeps the user's line endings, long paths and ``safe.directory``: only the user
    and the administrator write those files, and every program they could name is
    switched off the same way. ``index_file`` sets ``GIT_INDEX_FILE``.

    Git lists the drivers and then runs the write as two processes, so a process
    that rewrites the config between the two could add a driver; only a program
    already running can do that.
    """
    if not _writes(args):
        raise ValueError(f"run_git_write runs its listed writes only, not {args[:2]!r}")
    return _run(args, cwd, input, protected=True, transport=False, timeout=timeout, config=config, binary=binary,
                neutral=True, index_file=index_file)


def _gitlinks_problem(argv: list[str], cwd: str | None, env: dict[str, str], scan: _Scan) -> str | None:
    """A reason when the git dir of a gitlink folder in the work tree makes git open a network or device path.

    A status, diff or write reads the config of every submodule checked out in the
    work tree, wherever its gitfile points, so each gitlink folder that holds a
    ``.git`` is checked as ``repo_network_problem`` checks a repository, before git
    starts on it, sharing ``scan``: a git dir that many gitfiles name is checked
    once, and each gitlink is charged to it. ``ls-files`` itself reads no
    submodule. ``None`` outside a work tree. Past the deadline of ``scan``,
    ``ValueError`` or ``TimeoutExpired``.
    """
    common = {"env": env, "shell": False, "stdin": subprocess.DEVNULL, "capture_output": True,
              "encoding": "utf-8", "errors": "replace"}
    shown = subprocess.run([*argv, "rev-parse", "--show-toplevel"], cwd=cwd, timeout=scan.remaining(), **common)
    top = shown.stdout.strip()
    if shown.returncode != 0 or not top:
        return None
    listed = subprocess.run([*argv, "ls-files", "-s", "-z"], cwd=top, timeout=scan.remaining(), **common)
    if listed.returncode != 0:
        return "cannot list the gitlinks"
    seen: dict[str, bool] = {}
    try:
        for entry in listed.stdout.split("\0"):
            if not (entry.startswith("160000 ") and "\t" in entry):
                continue
            scan.spend()
            gitlink = entry.split("\t", 1)[1]
            if "\ufffd" in gitlink:
                return f"a gitlink path is not valid UTF-8: {gitlink!r}"
            dot_git = os.path.join(top, *gitlink.split("/"), ".git")
            if scan.reach(dot_git):
                return f"{gitlink}: the gitlink folder leads to a network or device path"
            if _fs_lexists(dot_git):
                problem = _git_dir_problem(dot_git, seen, scan)
                if problem is not None:
                    return f"{gitlink}: {problem}"
    except (OSError, ValueError) as exc:
        return f"cannot check the gitlink folders: {exc}"
    return None


def _run(args: list[str], cwd: str | None, input: str | bytes | None, *, protected: bool, transport: bool,
         timeout: float | None, config: tuple[str, ...], binary: bool, neutral: bool,
         index_file: str | None = None) -> subprocess.CompletedProcess:
    import tempfile

    def refused(problem: str) -> GitRefused:
        message = f"red-rabbit: refused: {problem}\n"
        return GitRefused(["git", *args], 128, b"" if binary else "", message.encode() if binary else message)

    if "GIT_ALTERNATE_OBJECT_DIRECTORIES" in os.environ:
        return refused("GIT_ALTERNATE_OBJECT_DIRECTORIES is set, so git would read objects of other "
                       "repositories; unset it")
    scan = _Scan(timeout)
    try:
        problem = _remote_problem(args[-1], scan) if transport else repo_network_problem(cwd, scan)
    except (OSError, ValueError) as exc:
        problem = f"cannot check the repository files: {exc}"
    if problem is not None:
        return refused(problem)
    with tempfile.TemporaryDirectory(prefix="redrabbit-git-") as empty:
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_TRACE")}
        env.update(GIT_ATTR_NOSYSTEM="1", GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0",
                   GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
                   GIT_GRAFT_FILE=os.path.join(empty, "grafts"),
                   GIT_ALLOW_PROTOCOL=TRANSPORT_PROTOCOLS if transport else "none", GIT_OPTIONAL_LOCKS="0",
                   GIT_TRACE2="0", GIT_TRACE2_PERF="0", GIT_TRACE2_EVENT="0")
        if index_file is not None:
            env["GIT_INDEX_FILE"] = index_file
        overrides = [*config, *GIT_OVERRIDES]
        if not (protected or transport):
            env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        if not protected or neutral:
            overrides.append(f"core.hooksPath={empty}")
        if transport:
            for name in GIT_LOCATION_ENV:
                env.pop(name, None)
            env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(empty)
            overrides = [value for value in overrides if value not in _TRANSPORT_FROM_PROTECTED]
            overrides.append("protocol.ext.allow=never")
            cwd = empty
        argv = ["git", "--no-pager"]
        for value in overrides:
            argv += ["-c", value]
        if neutral:
            try:
                problem = _gitlinks_problem(argv, cwd, env, scan)
                names = None if problem is not None else _drivers(argv, cwd, env, scan)
            except ValueError as exc:
                return refused(str(exc))
            except subprocess.TimeoutExpired:
                return refused(f"the checks before git ran past the {scan.timeout} s timeout")
            if problem is not None:
                return refused(problem)
            if names is None:
                return refused("cannot list the filter drivers and config hooks")
            count = env.get("GIT_CONFIG_COUNT", "0")
            if not count.isdigit():
                return refused(f"GIT_CONFIG_COUNT is not a number: {count!r}")
            number = int(count)
            for key, value in _neutralisers(names):
                if "=" in key or "\n" in key:  # ``-c`` would split such a name
                    env[f"GIT_CONFIG_KEY_{number}"], env[f"GIT_CONFIG_VALUE_{number}"] = key, value
                    number += 1
                else:
                    argv += ["-c", f"{key}={value}"]
            if number != int(count):
                env["GIT_CONFIG_COUNT"] = str(number)
        streams = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
        coding = {"text": False} if binary else {"encoding": "utf-8", "errors": "replace"}
        try:
            left = scan.remaining()
        except ValueError as exc:
            return refused(str(exc))
        try:
            return subprocess.run(
                [*argv, *args],
                cwd=cwd,
                env=env,
                capture_output=True,
                shell=False,
                timeout=left,
                **streams,
                **coding,
            )
        except subprocess.TimeoutExpired:
            if timeout is not None:
                raise
            return refused(f"git ran past the {scan.timeout} s timeout")
        except OSError as exc:
            # Python cannot chdir a process into a path past MAX_PATH (LongPathsEnabled
            # does not cover subprocess), so git cannot start there; fail closed with a
            # clear reason rather than an unhandled error.
            return refused(f"cannot start git in this repository: {exc}")


def _is_tree(obj: str) -> bool:
    """True when ``obj`` is a tree object. ``git stash branch`` and merges write one to AUTO_MERGE."""
    proc = run_git(["cat-file", "-t", obj])
    return proc.returncode == 0 and proc.stdout.strip() == "tree"

def _symref_target(value: str) -> str | None:
    """The full refname of a strictly valid ``ref:<refname>`` value, else ``None``.

    Git reports a symbolic-ref update (``git checkout -b``, ``git stash branch``,
    ``git symbolic-ref``) as ``<old> ref:refs/heads/x HEAD``. The refname must start
    with ``refs/`` and every component must be plain: no empty component, no
    leading dot, no ``..``, no ``@{``, no ``.lock`` suffix, no characters git bans.
    """
    if not value.startswith("ref:"):
        return None
    name = value[len("ref:"):]
    if not name.startswith("refs/") or name.endswith(("/", ".")) or "@{" in name or ".." in name:
        return None
    parts = name.split("/")
    if len(parts) < 3:
        return None
    for part in parts:
        if not _REF_COMPONENT_RE.fullmatch(part) or part.endswith(".lock") or part.endswith("."):
            return None
    return name



def read_live(live_dir: str | None) -> tuple[str, list[str]]:
    """``("empty", [])``, ``("live", [names])`` or ``("unreadable", [reason])``. Never raises."""
    try:
        if not live_dir:
            return ("unreadable", ["no live dir given"])
        with _fs_scandir(live_dir) as it:
            names = sorted(entry.name for entry in it)
    except (OSError, ValueError) as exc:
        return ("unreadable", [f"{type(exc).__name__}: {exc}"])
    return ("live", names) if names else ("empty", [])


def _split_args(argv: list[str]) -> tuple[str | None, str | None, list[str]]:
    """Take ``--live-dir`` and ``--baseline`` from the front; the rest are hook arguments."""
    live_dir: str | None = None
    baseline: str | None = None
    i = 0
    while i + 1 < len(argv) and argv[i] in ("--live-dir", "--baseline"):
        if argv[i] == "--live-dir":
            live_dir = argv[i + 1]
        else:
            baseline = argv[i + 1]
        i += 2
    return live_dir, baseline, argv[i:]


def _baseline_tips(path: str | None) -> list[str] | None:
    """Tips from ``baseline.json``; ``None`` when missing, unreadable or malformed."""
    import json

    if not path:
        return None
    try:
        with _fs_open_text(path, encoding="utf-8") as fh:
            tips = json.load(fh)["tips"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(tips, list) or not all(
        isinstance(t, str) and _OBJECT_RE.fullmatch(t) for t in tips
    ):
        return None
    return tips


def _reference_transaction(args: list[str], stdin_bytes: bytes, baseline: str | None) -> int:
    if not args:
        return 1
    state = args[0]
    if state in ("committed", "aborted", "preparing"):
        # Git 2.46+ also calls the hook in state "preparing", before any update is
        # known and with no ref lines. The "prepared" call that follows carries them.
        return 0
    if state != "prepared":
        return 1
    text = stdin_bytes.decode("utf-8")
    news: list[str] = []
    symrefs = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not parts[2]:
            print(f"red-rabbit: malformed reference-transaction line: {line!r}", file=sys.stderr)
            return 1
        old, new, ref = parts
        for obj in (old, new):
            if not (
                _OBJECT_RE.fullmatch(obj)
                or _ZERO_RE.fullmatch(obj)
                or _symref_target(obj) is not None
            ):
                print(f"red-rabbit: bad object name in line: {line!r}", file=sys.stderr)
                return 1
        if _symref_target(new) is not None:
            if ref != ref.strip() or any(c.isspace() for c in ref):
                print(f"red-rabbit: bad ref name in symref line: {line!r}", file=sys.stderr)
                return 1
            symrefs += 1  # a symbolic-ref update; it names a ref, never an object
            continue
        if _ZERO_RE.fullmatch(new):
            continue  # a deletion
        if ref == AUTO_MERGE_REF and _is_tree(new):
            continue  # git's merge diagnostic pseudo-ref holds a tree; no commit is reachable
        news.append(new)
    if not news and not symrefs:
        return 0
    tips = _baseline_tips(baseline)
    if tips is None:
        print("red-rabbit: baseline missing or unreadable; refusing ref update", file=sys.stderr)
        return 1
    if not news:
        return 0  # symref-only transaction, baseline readable
    for new in dict.fromkeys(news):
        peel = run_git(["rev-parse", "--verify", "--quiet", f"{new}^{{commit}}"])
        if peel.returncode != 0:
            print(f"red-rabbit: {new} is not a commit; refused", file=sys.stderr)
            return 1
        request = "\n".join([new, "--not", *tips]) + "\n"
        proc = run_git(["rev-list", "-n", "1", "--stdin"], input=request)
        if proc.returncode != 0 or proc.stdout.strip():
            print(f"red-rabbit: ref update to {new} reaches a new commit; refused", file=sys.stderr)
            return 1
    return 0


def git_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[hook-name, --live-dir, X, [--baseline, Y], hook args...]``."""
    try:
        if not argv or argv[0] not in GIT_HOOKS:
            print(f"red-rabbit: unknown hook {argv[:1]!r}", file=sys.stderr)
            return 1
        hook = argv[0]
        live_dir, baseline, hook_args = _split_args(argv[1:])
        state, items = read_live(live_dir)
        if state == "empty":
            return 0
        if hook == "reference-transaction":
            if state == "unreadable":
                # An unreadable list still guards, but only new commits are refused.
                print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
            return _reference_transaction(hook_args, stdin_bytes, baseline)
        if state == "unreadable":
            print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
        else:
            print("red-rabbit: a rabbit is live: " + ", ".join(items), file=sys.stderr)
        return 1
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 1

ALLOWED_TOOLS = frozenset({"read_file", "fs_write", "str_replace"})
WRITE_TOOLS = frozenset({"fs_write", "str_replace"})


def _kiro_args(argv: list[str]) -> dict[str, str]:
    """Parse ``--live-dir``, ``--heartbeat``, ``--write-root`` and ``--read-root`` pairs; ignore anything else."""
    out: dict[str, str] = {}
    i = 0
    while i + 1 < len(argv):
        if argv[i] in ("--live-dir", "--heartbeat", "--write-root", "--read-root", "--nonce", "--proof"):
            out[argv[i][2:]] = argv[i + 1]
            i += 2
        else:
            i += 1
    return out


def _beat(path: str | None) -> None:
    """Write the heartbeat file. Best effort: a failure never changes the decision.

    A fresh file is written beside it and renamed over it, so a link or a hard link
    planted at the heartbeat path is replaced, never followed or truncated.
    """
    if not path:
        return
    temp = None
    try:
        import time

        parent = os.path.dirname(path)
        if parent:
            _fs_makedirs(parent, exist_ok=True)
        name = f"{path}.{os.getpid()}.{time.monotonic_ns()}.tmp"
        with _fs_open_text(name, "x", encoding="utf-8") as fh:
            temp = name
            fh.write(f"{time.time()}\n")
        _fs_replace(temp, path)
        temp = None
    except BaseException:  # noqa: BLE001
        pass
    finally:
        if temp is not None:
            try:
                _fs_unlink(temp)
            except BaseException:  # noqa: BLE001
                pass


def _norm(path: str, facts: HostFacts | None = None) -> str:
    facts = _HOST if facts is None else facts
    return facts.normcase(facts.realpath(path))


def _under(root_n: str, path_n: str, facts: HostFacts | None = None) -> bool:
    facts = _HOST if facts is None else facts
    try:
        return facts.commonpath([root_n, path_n]) == root_n
    except ValueError:  # different drives, or a mix of absolute and relative
        return False


def _inside(root: str, path: str, facts: HostFacts | None = None) -> bool:
    return _under(_norm(root, facts), _norm(path, facts), facts)


def _contained(root: str, path: str, facts: HostFacts | None = None) -> bool:
    """``_inside`` for an untrusted ``path``, with no filesystem call that can reach a share first.

    ``path`` must be local in shape and lexically inside ``root`` (the root as given
    or resolved: it is trusted), and no link on the way may name a network path.
    Only then does ``realpath`` run.
    """
    facts = _HOST if facts is None else facts
    if network_path(path):
        return False
    lexical = facts.normcase(facts.abspath(path))
    if not any(_under(base, lexical, facts) for base in (facts.normcase(facts.abspath(root)), _norm(root, facts))):
        return False
    return not _reaches(path, facts) and _inside(root, path, facts)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [text for item in items for text in _strings(item)]


def _read_decide(root: str | None, payload: dict, facts: HostFacts | None = None) -> tuple[str, str | None]:
    """``(rule_id, reason)`` for a ``read_file`` payload; the reason is ``None`` when it may proceed.

    Any string in ``tool_input``, and the payload ``cwd``, shaped like a network or
    device path is refused first, with or without a read root, before any
    filesystem call. With a read root the path must also be plain, need no
    expansion, lie inside the root (``_contained``) and exist.
    """
    facts = _HOST if facts is None else facts
    tool_input = payload.get("tool_input")
    for value in [*_strings(tool_input), payload.get("cwd")]:
        if isinstance(value, str) and network_path(value):
            facts.note("network_shaped_string", True)
            return "read.network", f"read of a network or device path: {value}"
    facts.note("network_shaped_string", False)
    if root is None:
        facts.note("read_root", None)
        return "read.unrooted", None
    facts.note("read_root", root)
    target = tool_input.get("path") if isinstance(tool_input, dict) else None
    if not isinstance(target, str) or not target or target != target.strip():
        return "read.path", "read without a plain path"
    first = target.replace("\\", "/").split("/", 1)[0]
    if first.startswith("~") or "$" in target or "%" in target:
        return "read.expansion", f"read path needs expansion: {target}"
    if not facts.isabs(target):
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not facts.isabs(cwd):
            return "read.cwd", "relative read path without an absolute cwd"
        facts.note("cwd", cwd)
        target = facts.join(cwd, target)
    facts.note("target", target)
    inside = _contained(root, target, facts)
    facts.note("inside_read_root", inside)
    if not inside:
        return "read.outside", f"read outside {root}: {target}"
    present = facts.exists(target)
    facts.note("target_exists", present)
    if not present:
        return "read.missing", f"read of a path that does not exist: {target}"
    return "read.allowed", None


def _read_allowed(root: str | None, payload: dict, facts: HostFacts | None = None) -> str | None:
    """``None`` when a ``read_file`` payload may proceed, else the refusal reason (see ``_read_decide``)."""
    return _read_decide(root, payload, facts)[1]


CONTROL_DIRS = frozenset({
    ".git", ".vscode", ".vscode-insiders", ".vs", ".idea", ".zed", ".cursor", ".windsurf",
    ".claude", ".continue", ".fleet", ".devcontainer", ".amazonq", ".gemini",
})
CONTROL_FILES = frozenset({
    ".dir-locals.el", ".dir-locals-2.el", ".vimrc", ".exrc", ".nvimrc", ".nvim.lua", ".lvimrc",
    ".envrc", ".mcp.json",
})
CONTROL_SUFFIXES = (".code-workspace", ".sublime-project", ".sublime-workspace", ".sublime-build",
                    ".sublime-settings")


def _protected_write(target: str, facts: HostFacts | None = None) -> bool:
    """True for git, agent and editor control paths, the guard itself, or a multi-link file.

    Names compare case-insensitively without trailing dots, spaces or a stream
    suffix, on every platform. Under ``.kiro`` only ``specs`` is writable: hooks,
    agents, settings and anything Kiro adds there later can run commands.
    """
    facts = _HOST if facts is None else facts
    for path in (facts.abspath(target), _norm(target, facts)):
        parts = [part.split(":", 1)[0].rstrip(" .").lower() for part in path.replace("\\", "/").split("/")]
        for part in parts:
            if part in CONTROL_DIRS:
                facts.note("control_directory", part)
                return True
        for i, part in enumerate(parts):
            if part == ".kiro" and parts[i + 1:i + 2] != ["specs"]:
                facts.note("control_directory", part)
                return True
        if parts[-1] in CONTROL_FILES or parts[-1].endswith(CONTROL_SUFFIXES):
            facts.note("control_file", parts[-1])
            return True
    if facts.isfile(target):
        if facts.samefile(target, facts.guard_path()):
            facts.note("same_file_as_guard", True)
            return True  # a hard link can alias the guard, a launcher or a file outside the root
        links = facts.stat(target).st_nlink
        facts.note("hard_link_count", links)
        if links > 1:
            return True
    same = _norm(target, facts) == _norm(facts.guard_path(), facts)
    facts.note("same_path_as_guard", same)
    return same


PORTABLE_LIVE_DIR = ".git/red-rabbit/live"


def portable_layout_problem(root: str, live_dir: str | None) -> str | None:
    """``None`` when ``root`` keeps its live folder in its own plain ``.git`` directory.

    The portable hook reads ``.git/red-rabbit/live`` relative to the workspace
    root and ``live.register`` writes there too, so ``.git`` must be a real
    directory (not a gitfile, symlink or junction) and nothing in it may send
    git elsewhere: no ``commondir`` and no object ``alternates``. The red-rabbit
    folders, when present, must be real directories as well.
    """
    if live_dir is None or live_dir.replace("\\", "/") != PORTABLE_LIVE_DIR:
        return f"portable live dir must be {PORTABLE_LIVE_DIR}, got {live_dir!r}"
    import stat

    git_dir = os.path.join(root, ".git")
    for index, path in enumerate((git_dir, os.path.join(git_dir, "red-rabbit"),
                                  os.path.join(git_dir, "red-rabbit", "live"))):
        if index and not _fs_lexists(path):
            continue
        if (not _fs_lexists(path) or not stat.S_ISDIR(_fs_lstat(path).st_mode)
                or _symlink_or_junction(_fs_lstat(path))):
            return f"{path} is not a plain directory"
    for name in ("commondir", os.path.join("objects", "info", "alternates")):
        if _fs_lexists(os.path.join(git_dir, name)):
            return f"git indirection in the workspace: {os.path.join(git_dir, name)}"
    return None


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key: {key!r}")
        out[key] = value
    return out


def _write_decide(root: str | None, payload: dict, facts: HostFacts | None = None) -> tuple[str, str | None]:
    """``(rule_id, reason)`` for an ``fs_write`` or ``str_replace`` payload (``None``: it may proceed)."""
    facts = _HOST if facts is None else facts
    tool_input = payload.get("tool_input")
    target = tool_input.get("path") if isinstance(tool_input, dict) else None
    if not root or not isinstance(target, str) or not target:
        return "write.path", "write without a write root or a path"
    facts.note("write_root", root)
    parts = target.replace("\\", "/").split("/")
    if any(part != part.strip() or part.startswith("~") for part in parts) or "$" in target or "%" in target:
        return "write.expansion", f"write path needs expansion: {target}"
    for part in parts:
        stem = part.split(":", 1)[0].rstrip(" .").split(".", 1)[0].rstrip(" ").upper()
        if stem in {"NUL", "CON", "PRN", "AUX", "CONIN$", "CONOUT$"} or re.fullmatch(r"(?:COM|LPT)[0-9¹²³]", stem):
            return "write.device", f"write to a Windows device: {target}"
    if network_path(target):
        return "write.network_raw", f"write to a network or device path: {target}"
    if not facts.isabs(target):
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not facts.isabs(cwd):
            return "write.cwd", "relative path without an absolute cwd"
        facts.note("cwd", cwd)
        target = facts.join(cwd, target)
    if network_path(target):
        return "write.network_joined", f"write to a network or device path: {target}"
    facts.note("target", target)
    inside = _contained(root, target, facts)
    facts.note("inside_write_root", inside)
    if not inside:
        return "write.outside", f"write outside {root}: {target}"
    if _protected_write(target, facts):
        return "write.protected", f"write to guard control path: {target}"
    return "write.allowed", None


class Roots(NamedTuple):
    """The folders the Kiro hook was installed with: ``--read-root`` and ``--write-root``."""

    read: str | None = None
    write: str | None = None


class Decision(NamedTuple):
    """What ``decide_kiro`` decided: the exit code (0 allow, 2 refuse), the id of the deciding branch, the
    hook's stderr text after ``red-rabbit: `` (``None`` on an allow) and the facts that the provider recorded."""

    code: int
    rule_id: str
    message: str | None
    facts: tuple


def decide_kiro(event: object, live: object, roots: Roots, facts: HostFacts | None = None) -> Decision:
    """The decision of the Kiro hook for one decoded event, with no I/O of its own.

    ``live`` is a ``(state, items)`` pair as ``read_live`` returns, or a function that returns one; the
    function is called only after the event is known to be an object with a string ``tool_name``. Order:
    event shape, live list, allowlist, then the read or write policy. Nothing in ``tool_input`` other than
    ``path`` is read, and never ``command``, apart from the network-shape check of every string of a read.
    Any exception refuses with the rule id ``guard.error``.
    """
    facts = _HOST if facts is None else facts
    try:
        if not isinstance(event, dict) or not isinstance(event.get("tool_name"), str):
            return Decision(2, "event.tool_name", "payload has no string tool_name", facts.consulted())
        tool = event["tool_name"]
        facts.note("tool_name", tool)
        state, items = live() if callable(live) else live
        facts.note("live_state", state)
        if state == "unreadable":
            return Decision(2, "live.unreadable", f"live list unreadable: {items[0]}", facts.consulted())
        if state == "empty":
            return Decision(0, "live.empty", None, facts.consulted())
        if tool not in ALLOWED_TOOLS:
            facts.note("tool_allowed", False)
            return Decision(2, "tool.denied", f"tool {tool!r} is not allowed while a rabbit is live", facts.consulted())
        facts.note("tool_allowed", True)
        if tool == "read_file":
            rule_id, reason = _read_decide(roots.read, event, facts)
        elif tool in WRITE_TOOLS:
            rule_id, reason = _write_decide(roots.write, event, facts)
        else:
            rule_id, reason = "tool.allowed", None
        return Decision(0 if reason is None else 2, rule_id, reason, facts.consulted())
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            facts.note("error", type(exc).__name__)
            seen = facts.consulted()
        except BaseException:  # noqa: BLE001
            seen = ()
        return Decision(2, "guard.error", f"guard error: {type(exc).__name__}: {exc}", seen)


def kiro_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[--live-dir X, --heartbeat Y, [--write-root Z]]``. Exit 0 allow, 2 refuse.

    Order: heartbeat, parse payload, then ``decide_kiro`` (live list, allowlist, path check). The decision
    lives in ``decide_kiro``; this adapter keeps the heartbeat, the strict decode and the stderr line.
    """
    try:
        args = _kiro_args(argv)
        _beat(args.get("heartbeat"))
        import json

        payload = json.loads(stdin_bytes.decode("utf-8"), object_pairs_hook=_json_object)
        decision = decide_kiro(
            payload, lambda: read_live(args.get("live-dir")), Roots(args.get("read-root"), args.get("write-root"))
        )
        if decision.message is not None:
            print(f"red-rabbit: {decision.message}", file=sys.stderr)
        return decision.code
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 2


def _main() -> int:
    try:
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    except BaseException:  # noqa: BLE001
        pass
    argv = sys.argv[1:]
    if argv and argv[0] == "git":
        return git_main(argv[1:], sys.stdin.buffer.read())
    if argv and argv[0] == "kiro":
        portable = "--portable" in argv[1:]
        if portable and _inside(os.getcwd(), sys.executable):
            return 2
        if portable:
            problem = portable_layout_problem(os.curdir, _kiro_args(argv[1:]).get("live-dir"))
            if problem is not None:
                print(f"red-rabbit: {problem}", file=sys.stderr)
                return 2
            if "read-root" not in _kiro_args(argv[1:]):
                print("red-rabbit: the portable guard needs --read-root", file=sys.stderr)
                return 2
        try:
            data = sys.stdin.buffer.read()
        except BaseException:  # noqa: BLE001
            return 2
        code = kiro_main(argv[1:], data)
        args = _kiro_args(argv[1:])
        if code == 0 and (portable or "proof" in args or "nonce" in args):
            nonce = args.get("nonce", "")
            if not re.fullmatch(r"[0-9]+(?:-[0-9]+){3,5}", nonce) or "proof" not in args:
                return 2
            with _fs_open_text(args["proof"], "x", encoding="utf-8") as fh:
                fh.write(nonce + "\n")
            return 17
        return code
    print(f"red-rabbit: unknown guard mode {argv[:1]!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        code = _main()
    except BaseException:  # noqa: BLE001
        code = 2 if sys.argv[1:2] == ["kiro"] else 1
    sys.exit(code)
