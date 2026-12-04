"""Run one night of the drill and keep its report.

A night is: take the lock, make a checked night folder, install Red Rabbit's containment in the
configured repository, run the drill, read its record, build the report, store it, prune old nights.

The app writes only under ``cfg.out_dir``. The exception is the containment install, which makes
three writes outside it: Red Rabbit's git hooks in the repository's hooks folder (``.git/hooks`` or
an absolute ``core.hooksPath``, moving a same-named user hook aside), the live folder inside the Git
common directory, and the integrity record under the user's home folder. The drill refuses to start
without them, so ``repo`` should be a dedicated checkout.

Every read, write and delete under the output folder is preceded by ``_check``, which looks at each
entry from the output folder down to the target with ``lstat``. Links, junctions, hard-linked files
and real paths that leave the output folder raise ``UnsafePathError``.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import stat
import struct
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .allow import Allow, build_allow, default_allow
from .config import Config
from .records import MAX_RECORD_BYTES, RecordError, RecordView, decode_record
from .report import FAILURE_EXPLAIN, NIGHT_ID, Report, build_failure_report, build_report, passes, withheld_report
from .scrub import scrub
from .verify import HEX_COMMIT, check_text

CONFIRM_FLAG = "--confirm-credits"
LOG_TAIL = 20000
LOCK_GRACE_SECS = 300
RECORD_NAME = "drill-record.json"
CONTAINMENT_TIMEOUT_SECS = 300
MAX_REPORT_CHARS = 200_000
WITHHELD = "[report withheld: it did not pass the privacy check]"

_REPARSE_NAME_BIT = 0x20000000  # a reparse tag with this bit names another place
_NIGHT_STAMP = "%Y%m%dT%H%M%SZ"
_NO_MODULE = "No module named redrabbit"


class RunnerError(RuntimeError):
    """The night could not be stored. The message holds no path."""


class UnsafePathError(RunnerError):
    """A path under the output folder is linked, hard-linked or resolves elsewhere. No path in the message."""


# ------------------------------------------------------------------ argument lists

def _redrabbit_argv(cfg: Config, *words: str) -> list[str]:
    """The configured interpreter running the ``redrabbit`` module with ``words``."""
    return [cfg.python, "-m", "redrabbit", *words]


def build_command(cfg: Config, drill_out: Path) -> list[str]:
    """``python -m redrabbit drill`` for this config. The credit flag appears once, last, and only
    when a gate that spends credits is selected. ``--kiro-cli`` and ``--reviewer-agent`` never appear."""
    argv = _redrabbit_argv(cfg, "drill")
    argv += ["--repo", str(cfg.repo), "--spec", cfg.spec, "--rabbits", str(cfg.rabbits)]
    argv += ["--out", str(drill_out), "--gates"] + list(cfg.gates)
    argv += ["--seeds"] + [str(seed) for seed in cfg.seeds]
    if cfg.uses_credits:
        argv += [CONFIRM_FLAG]
    return argv


def build_containment_command(cfg: Config) -> list[str]:
    """The argument list that installs Red Rabbit's containment into the configured repository."""
    return _redrabbit_argv(cfg, "containment", "install", str(cfg.repo))


# ------------------------------------------------------------------ path checks

def _is_link(info: os.stat_result) -> bool:
    """True for a symlink, a junction or any reparse point that names another place."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_reparse_tag", 0) & _REPARSE_NAME_BIT)


def _within(child: str, root: str) -> bool:
    """True when ``child`` is ``root`` itself or a path below it, compared after case normalisation."""
    top = os.path.normcase(root)
    here = os.path.normcase(child)
    if here == top:
        return True
    return here.startswith(top.rstrip(os.sep) + os.sep)


def _entries_down(base: str, goal: str) -> list[str]:
    """``base`` followed by every path from it down to ``goal``, one name at a time.

    Refuses a ``goal`` that is neither ``base`` nor below it, and a step that is empty, ``.`` or ``..``."""
    if _within(goal, base):
        relative = os.path.relpath(goal, base)
        steps = relative.split(os.sep) if relative != os.curdir else []
        if all(step not in ("", os.curdir, os.pardir) for step in steps):
            return list(itertools.accumulate(steps, os.path.join, initial=base))
    raise UnsafePathError("refused a path outside the output folder")


def _lstat_quiet(entry: str) -> os.stat_result | None:
    """``lstat`` of ``entry``, or None when it, or a folder above it, does not exist."""
    with contextlib.suppress(FileNotFoundError, NotADirectoryError):
        return os.lstat(entry)
    return None


def _entry_complaint(info: os.stat_result, *, as_file: bool) -> str | None:
    """Why one entry on the checked chain is refused, or None. ``as_file`` marks a leaf that must be
    a plain single-link file; every other entry must be a real folder."""
    if _is_link(info):
        return "refused a symlink or junction in the output folder"
    if not as_file:
        return None if stat.S_ISDIR(info.st_mode) else "refused an entry in the output folder that is not a folder"
    if not stat.S_ISREG(info.st_mode):
        return "refused an entry in the output folder that is not a plain file"
    return "refused a hard-linked file in the output folder" if info.st_nlink > 1 else None


def _check(root: Path, path: Path, kind: str) -> os.stat_result | None:
    """Verify the chain of entries from ``root`` down to ``path`` without following links.

    ``kind`` is "dir" or "file" and describes the leaf. Returns the leaf's ``lstat`` result, or None
    if some entry on the way is missing. Raises ``UnsafePathError`` for a link on the way, a
    non-folder on the way, a leaf of the wrong kind, a leaf file with several links, an output
    folder that resolves elsewhere, or a real path outside the output folder.
    """
    base = os.path.abspath(root)
    goal = os.path.abspath(path)
    entries = _entries_down(base, goal)
    leaf = None
    for depth, entry in enumerate(entries):
        leaf = _lstat_quiet(entry)
        if leaf is None:
            return None
        complaint = _entry_complaint(leaf, as_file=depth == len(entries) - 1 and kind != "dir")
        if complaint is not None:
            raise UnsafePathError(complaint)

    problem = _resolution_problem(base, goal)
    if problem is not None:
        raise UnsafePathError(problem)
    return leaf


def _resolution_problem(base: str, goal: str) -> str | None:
    """Why the resolved output folder or target is refused, or None when both stay in place."""
    real_base = os.path.realpath(base)
    if os.path.normcase(real_base) != os.path.normcase(base):
        return "refused: the output folder resolves to another place"
    if _within(os.path.realpath(goal), real_base):
        return None
    return "refused a path that resolves outside the output folder"


def _need_dir(root: Path, path: Path) -> None:
    if _check(root, path, "dir") is not None:
        return
    raise UnsafePathError("refused: a folder in the output folder is missing")


def _make_dir(root: Path, path: Path) -> bool:
    """Make one folder under a checked parent and check it. False when it was already there."""
    _need_dir(root, path.parent)
    try:
        os.mkdir(path)
    except FileExistsError:
        _need_dir(root, path)
        return False
    _need_dir(root, path)
    return True


def _staging(path: Path) -> Path:
    return path.parent / f"{path.name}.tmp"


def _same_object(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _ready_for_write(root: Path, path: Path) -> os.stat_result | None:
    """Check the target's folder, the target and its staging file. Returns the staging file's
    ``lstat`` (a leftover of an interrupted write) or None."""
    _need_dir(root, path.parent)
    _check(root, path, "file")
    return _check(root, _staging(path), "file")


def _create_staging(stage: Path) -> int:
    """Create the staging file exclusively, never through a link, and return its descriptor."""
    no_link = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(stage, no_link | os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o666)
    except FileExistsError as exc:
        raise UnsafePathError("refused: the staging file appeared while writing") from exc


def _fill_staging(fd: int, born: os.stat_result, text: str) -> None:
    """Write ``text`` into the new staging file held by ``fd`` (closing it), provided the file was
    created as a plain file with a single link."""
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        if stat.S_ISREG(born.st_mode) and born.st_nlink == 1:
            handle.write(text)
            return
    raise UnsafePathError("refused a hard-linked staging file in the output folder")


def _swap_in(root: Path, path: Path, stage: Path, born: os.stat_result) -> None:
    """Move the staging file over ``path``, once it is still the file this write created and both
    entries still pass the check."""
    current = _check(root, stage, "file")
    if current is not None and _same_object(current, born):
        _check(root, path, "file")
        os.replace(stage, path)
        return
    raise UnsafePathError("refused: the staging file was replaced while writing")


def _drop_staging(stage: Path, born: os.stat_result) -> None:
    """After a failed write, remove the staging file, but only while it is the file this write made."""
    with contextlib.suppress(OSError):
        if _same_object(os.lstat(stage), born):
            os.unlink(stage)


def _write(root: Path, path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` through a fresh, exclusively created staging file."""
    stage = _staging(path)
    if _ready_for_write(root, path) is not None:
        os.unlink(stage)  # a plain single-link leftover of an interrupted write
    fd = _create_staging(stage)
    born = os.fstat(fd)
    try:
        _fill_staging(fd, born, text)
        _swap_in(root, path, stage, born)
    except BaseException:
        _drop_staging(stage, born)
        raise


class _TooLarge(ValueError):
    """A file is bigger than the caller allows."""


def _read_pinned(path: Path, leaf: os.stat_result, limit: int, errors: str) -> str:
    """Up to ``limit`` characters of ``path``, read only once the opened file is shown to be ``leaf``
    and to have a single link."""
    no_link = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    handle = os.fdopen(os.open(path, no_link | os.O_RDONLY), "r", encoding="utf-8", errors=errors)
    with handle:
        opened = os.fstat(handle.fileno())
        if _same_object(opened, leaf) and opened.st_nlink == 1:
            return handle.read(limit)
        raise UnsafePathError("refused: a file in the output folder changed while it was opened")


def _read_text(root: Path, path: Path, limit: int, errors: str = "strict", max_bytes: int | None = None) -> str | None:
    """The first ``limit`` characters of a checked plain file, or None when it does not exist.
    ``_TooLarge`` when the file is bigger than ``max_bytes``."""
    leaf = _check(root, path, "file")
    if leaf is not None and max_bytes is not None and leaf.st_size > max_bytes:
        raise _TooLarge("file is too large")
    return None if leaf is None else _read_pinned(path, leaf, limit, errors)


def allow_for(cfg: Config) -> Allow:
    """The claim allowlist for the configured repository, with the local names always denied."""
    return build_allow(repo=cfg.repo, private_paths=[cfg.out_dir, cfg.rabbits], public_words=[cfg.label])


_RECORD_TOO_BIG = "record: file is too large"
_RECORD_UNREADABLE = "record: file cannot be read"


def _record_complaint(cause: BaseException) -> str:
    """The pinned message for a failure while reading the record file."""
    if isinstance(cause, _TooLarge):
        return _RECORD_TOO_BIG
    if isinstance(cause, UnicodeDecodeError):
        return "record: not valid JSON"
    return _RECORD_UNREADABLE


def _load_record(root: Path, path: Path, allow: Allow | None = None) -> RecordView:
    """Read and decode a drill record. Raises ``RecordError`` when it is missing or unusable."""
    ceiling = MAX_RECORD_BYTES
    try:
        body = _read_text(root, path, ceiling + 1, max_bytes=ceiling)
    except (_TooLarge, UnicodeDecodeError, OSError) as cause:
        raise RecordError(_record_complaint(cause)) from cause
    if body is not None and len(body) <= ceiling:
        return decode_record(body, allow)
    raise RecordError(_RECORD_UNREADABLE if body is None else _RECORD_TOO_BIG)


# ------------------------------------------------------------------ night folders

def nights_dir(cfg_or_out: Config | Path) -> Path:
    if isinstance(cfg_or_out, Config):
        return cfg_or_out.out_dir / "nights"
    return cfg_or_out / "nights"


class _Lock:
    """A lock file in the output folder, created exclusively and holding the process id."""

    def __init__(self, out_dir: Path, timeout_secs: int) -> None:
        self.path = out_dir / ".lock"
        self.stale_after = timeout_secs + LOCK_GRACE_SECS
        self.held = False

    def _expired(self) -> bool | None:
        """True when the lock file is older than the stale limit, None when it has vanished."""
        try:
            modified = os.lstat(self.path).st_mtime
        except OSError:
            return None
        return time.time() - modified > self.stale_after

    def _clear(self) -> bool:
        try:
            self.path.unlink()
        except OSError:
            return False
        return True

    def _create(self) -> int | None:
        """The descriptor of a freshly created lock file, or None when one already exists."""
        with contextlib.suppress(FileExistsError):
            return os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        return None

    def _stamp(self, fd: int) -> None:
        """Write this process id into the new lock file held by ``fd`` and close it."""
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))

    def acquire(self) -> bool:
        """Take the lock, clearing one expired holder on the way. False when someone else holds it."""
        for _attempt in range(2):
            fd = self._create()
            if fd is not None:
                self._stamp(fd)
                self.held = True
                return True
            expired = self._expired()
            if expired is False or (expired and not self._clear()):
                return False
        return False

    def release(self) -> None:
        """Remove the lock file if this object took it."""
        if not self.held:
            return
        self.held = False
        try:
            self.path.unlink()
        except OSError:
            pass


def _mkdir_if_free(target: Path) -> bool:
    """Create ``target``; False when the name is already taken."""
    try:
        os.mkdir(target)
    except FileExistsError:
        return False
    return True


def new_night(out_dir: Path, now: datetime) -> tuple[str, Path]:
    """Make a fresh checked night folder named for ``now`` in UTC, moving on a second at a time
    (up to 120 times) when the name is taken."""
    base = nights_dir(out_dir)
    _make_dir(out_dir, base)
    start = now.astimezone(timezone.utc).replace(microsecond=0)
    for offset in range(120):
        stamp = (start + timedelta(seconds=offset)).strftime(_NIGHT_STAMP)
        target = base / stamp
        if _mkdir_if_free(target):
            _need_dir(out_dir, target)
            return stamp, target
    raise RunnerError("could not create a night folder")


def list_night_ids(out_dir: Path) -> list[str]:
    """Ids of the stored nights, newest first. Links and badly named entries are not listed."""
    parent = nights_dir(out_dir)
    names: list[str] = []
    try:
        if _check(out_dir, parent, "dir") is not None:
            names = os.listdir(parent)
    except (OSError, UnsafePathError):
        names = []

    def real_night(name: str) -> bool:
        try:
            return _check(out_dir, parent / name, "dir") is not None
        except (OSError, UnsafePathError):
            return False

    return sorted((n for n in names if NIGHT_ID.fullmatch(n) and real_night(n)), reverse=True)


def _stored_json(out_dir: Path, night_id: str) -> object | None:
    """The parsed ``report.json`` of a night, or None if it is missing, unsafe or not JSON."""
    try:
        text = _read_text(out_dir, nights_dir(out_dir) / night_id / "report.json", MAX_REPORT_CHARS)
        return None if text is None else json.loads(text)
    except (OSError, ValueError, RecursionError, UnsafePathError):
        return None


def _night_ok(out_dir: Path, night_id: str) -> bool:
    data = _stored_json(out_dir, night_id)
    return isinstance(data, dict) and data.get("status") == "ok"


def previous_valid(out_dir: Path, before_id: str, allow: Allow | None = None) -> tuple[str | None, RecordView | None]:
    """The newest night strictly before ``before_id`` that stored status ``ok`` and has a readable record.

    Every retained night is scanned, so a long run of failures cannot hide an older good night."""
    for night_id in list_night_ids(out_dir):
        if night_id < before_id and _night_ok(out_dir, night_id):
            found = _night_record(out_dir, night_id, allow)
            if found is not None:
                return night_id, found
    return None, None


def _night_record(out_dir: Path, night_id: str, allow: Allow | None) -> RecordView | None:
    """The decoded drill record of a stored night, or None when it is missing, unusable or refused."""
    try:
        return _load_record(out_dir, nights_dir(out_dir) / night_id / "drill" / RECORD_NAME, allow)
    except (RecordError, UnsafePathError):
        return None


# ------------------------------------------------------------------ deleting a night (Windows)

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _DELETE = 0x00010000
    _FILE_READ_ATTRIBUTES = 0x80
    _FILE_WRITE_ATTRIBUTES = 0x100
    _FILE_LIST_DIRECTORY = 0x1
    _SYNCHRONIZE = 0x100000
    _FILE_SHARE_READ = 0x1
    _FILE_SHARE_WRITE = 0x2
    _OPEN_EXISTING = 3
    _FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    _FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    _FILE_ATTRIBUTE_READONLY = 0x1
    _FILE_ATTRIBUTE_DIRECTORY = 0x10
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _FILE_ATTRIBUTE_REPARSE_POINT = 0x400
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _ERROR_NO_MORE_FILES = 18
    _ERROR_DIR_NOT_EMPTY = 145
    _INFO_BASIC = 0
    _INFO_DISPOSITION = 4
    _INFO_FILE_ID = 18
    _INFO_ID_DIRECTORY = 19
    _INFO_ID_DIRECTORY_RESTART = 20
    _DELETE_ACCESS = _DELETE | _FILE_READ_ATTRIBUTES | _FILE_WRITE_ATTRIBUTES | _FILE_LIST_DIRECTORY | _SYNCHRONIZE
    _NT_OPEN_OPTIONS = 0x00200000 | 0x00004000 | 0x00000020  # reparse point, backup intent, synchronous
    _DIR_ENTRY_NAME_AT = 88  # offset of FileName in FILE_ID_EXTD_DIR_INFORMATION
    _DIR_ENTRY_NAMELEN_AT = 60
    _RETRY_BUDGET = 50
    _RETRY_PAUSE = 0.01

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", wintypes.LPWSTR)]

    class _ObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.ULONG), ("RootDirectory", wintypes.HANDLE),
            ("ObjectName", ctypes.POINTER(_UnicodeString)), ("Attributes", wintypes.ULONG),
            ("SecurityDescriptor", wintypes.LPVOID), ("SecurityQualityOfService", wintypes.LPVOID),
        ]

    class _IoStatusBlock(ctypes.Structure):
        _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtOpenFile.restype = wintypes.LONG
    _ntdll.NtOpenFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, ctypes.POINTER(_ObjectAttributes),
        ctypes.POINTER(_IoStatusBlock), wintypes.DWORD, wintypes.DWORD,
    ]

    def _long_path(path: str) -> str:
        prefix = "\\\\?\\"
        text = str(path)
        if not text.startswith(prefix):
            text = os.path.abspath(text)  # may itself return an extended-length path
        return text if text.startswith(prefix) else prefix + text

    def _win_open_no_follow(path: str):
        """Open ``path`` for deletion without following a reparse point. None on failure.

        FILE_SHARE_DELETE is left out so the object cannot be renamed or swapped while held."""
        handle = _k32.CreateFileW(
            path, _DELETE_ACCESS, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None, _OPEN_EXISTING,
            _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        return None if (not handle or handle == _INVALID_HANDLE) else handle

    def _single_component(name: str) -> bool:
        """True for a name that can only mean one entry of the held directory."""
        if not isinstance(name, str) or name in ("", ".", ".."):
            return False
        return not any(separator in name for separator in ("\\", "/", ":"))

    def _win_open_relative(parent, name: str):
        """Open one child of an already held directory, by name only. None on failure."""
        if not _single_component(name):
            return None
        encoded = name.encode("utf-16-le", errors="surrogatepass")
        # The name's UTF-16 code units followed by a two-byte terminator that Length does not count.
        storage = ctypes.create_string_buffer(encoded, len(encoded) + 2)
        object_name = _UnicodeString(
            Length=len(encoded), MaximumLength=len(storage), Buffer=ctypes.cast(storage, wintypes.LPWSTR),
        )
        where = _ObjectAttributes(
            Length=ctypes.sizeof(_ObjectAttributes), RootDirectory=parent, ObjectName=ctypes.pointer(object_name),
        )
        handle = wintypes.HANDLE()
        status = _ntdll.NtOpenFile(
            ctypes.byref(handle), _DELETE_ACCESS, ctypes.byref(where), ctypes.byref(_IoStatusBlock()),
            _FILE_SHARE_READ | _FILE_SHARE_WRITE, _NT_OPEN_OPTIONS,
        )
        if status < 0:  # an NTSTATUS error
            return None
        return handle.value

    def _win_file_info(handle):
        """``(attributes, link_count)`` of an open handle, or None."""
        raw = ctypes.create_string_buffer(52)
        if not _k32.GetFileInformationByHandle(handle, raw):
            return None
        return struct.unpack_from("<I", raw, 0)[0], struct.unpack_from("<I", raw, 40)[0]

    def _win_ident(handle):
        """``(volume serial, 128-bit file id)`` of an open handle, matching ``st_dev`` and ``st_ino``."""
        raw = ctypes.create_string_buffer(24)
        if not _k32.GetFileInformationByHandleEx(handle, _INFO_FILE_ID, raw, len(raw)):
            return None
        return struct.unpack_from("<Q", raw, 0)[0], int.from_bytes(raw.raw[8:24], "little")

    def _win_mark_delete(handle) -> bool:
        flag = ctypes.c_ubyte(1)
        return bool(_k32.SetFileInformationByHandle(handle, _INFO_DISPOSITION, ctypes.byref(flag), 1))

    def _win_clear_readonly(handle, attributes: int) -> bool:
        raw = ctypes.create_string_buffer(40)  # FILE_BASIC_INFO, all times zero means "leave as is"
        struct.pack_into("<I", raw, 32, (attributes & ~_FILE_ATTRIBUTE_READONLY) or _FILE_ATTRIBUTE_NORMAL)
        return bool(_k32.SetFileInformationByHandle(handle, _INFO_BASIC, raw, len(raw)))

    def _win_list_names(handle) -> list[str] | None:
        """Names of the entries in a directory handle. None if the listing stopped on an error."""
        raw = ctypes.create_string_buffer(65536)
        names: list[str] = []
        which = _INFO_ID_DIRECTORY_RESTART
        while _k32.GetFileInformationByHandleEx(handle, which, raw, len(raw)):
            which = _INFO_ID_DIRECTORY
            at = 0
            while True:
                following = struct.unpack_from("<I", raw, at)[0]
                length = struct.unpack_from("<I", raw, at + _DIR_ENTRY_NAMELEN_AT)[0]
                start = at + _DIR_ENTRY_NAME_AT
                name = raw.raw[start:start + length].decode("utf-16-le", "surrogatepass")
                if name not in (".", ".."):
                    names.append(name)
                if not following:
                    break
                at += following
        return names if ctypes.get_last_error() == _ERROR_NO_MORE_FILES else None

    def _win_delete_tree(target: str, expect, parent) -> bool:
        """Delete one entry and everything under it through handles, without recursion.

        ``target`` is a full path, or a single name when ``parent`` (a held directory) is given.
        ``expect`` is the identity the caller's check recorded for the entry; a different object is
        never touched. Returns True only when the top entry was marked for deletion."""
        top = _win_open_no_follow(target) if parent is None else _win_open_relative(parent, target)
        if top is None:
            return False
        open_now = {top}

        def drop(handle) -> None:
            _k32.CloseHandle(handle)
            open_now.discard(handle)

        try:
            top_info = _win_file_info(top)
            top_id = _win_ident(top)
            if top_info is None or top_id is None or (expect is not None and top_id != expect):
                return False
            todo = [(top, top_info[0], top_info[1], False)]
            waits = _RETRY_BUDGET
            top_gone = False
            while todo:
                handle, attrs, links, listed = todo.pop()
                real_dir = bool(attrs & _FILE_ATTRIBUTE_DIRECTORY) and not attrs & _FILE_ATTRIBUTE_REPARSE_POINT
                if real_dir and not listed:
                    names = _win_list_names(handle)
                    if names is not None:
                        todo.append((handle, attrs, links, True))
                        for name in names:
                            child = _win_open_relative(handle, name)
                            if child is not None:
                                open_now.add(child)
                                child_info = _win_file_info(child)
                                if child_info is not None and _win_ident(child) is not None:
                                    todo.append((child, child_info[0], child_info[1], False))
                                else:
                                    drop(child)
                        continue
                    gone = False
                else:
                    gone = _win_mark_delete(handle)
                    while listed and not gone and waits and ctypes.get_last_error() == _ERROR_DIR_NOT_EMPTY:
                        waits -= 1
                        time.sleep(_RETRY_PAUSE)
                        gone = _win_mark_delete(handle)
                    plain_file = not attrs & (_FILE_ATTRIBUTE_DIRECTORY | _FILE_ATTRIBUTE_REPARSE_POINT)
                    if not gone and plain_file and links == 1 and attrs & _FILE_ATTRIBUTE_READONLY:
                        gone = _win_clear_readonly(handle, attrs) and _win_mark_delete(handle)
                if handle == top:
                    top_gone = gone
                drop(handle)
            return top_gone
        finally:
            for leftover in list(open_now):
                _k32.CloseHandle(leftover)


# ------------------------------------------------------------------ deleting a night (POSIX)

def _open_parent(fd: int, flags: int) -> int:
    """Open the parent of the directory held in ``fd`` and close ``fd``; return the parent's."""
    parent_fd = os.open("..", flags, dir_fd=fd)
    os.close(fd)
    return parent_fd


def _open_child(fd: int, name: str, flags: int) -> int:
    """Open the entry ``name`` of the directory held in ``fd`` and close ``fd``; return the child's.
    If the open fails ``fd`` stays open for the caller to close."""
    child_fd = os.open(name, flags, dir_fd=fd)
    os.close(fd)
    return child_fd


def _is_expected_parent(parent_fd: int, saved_parent, name: str, child) -> bool:
    """True when the held parent is the one saved on the way down and its entry ``name`` is still
    the child that was just emptied."""
    if not os.path.samestat(os.fstat(parent_fd), saved_parent):
        return False
    return os.path.samestat(os.lstat(name, dir_fd=parent_fd), child)


class _PosixWalk:
    """One held directory descriptor that moves down by name and back up through ``..``.

    Only the current directory is held open, so the depth of the tree never costs descriptors."""

    def __init__(self, flags: int) -> None:
        self.flags = flags
        self.fd: int | None = None

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)

    def open_top(self, name, parent, expect) -> os.stat_result | None:
        """Hold the top folder; its ``fstat`` when it is a folder with the expected identity."""
        self.fd = os.open(name, self.flags, dir_fd=parent)
        info = os.fstat(self.fd)
        if stat.S_ISDIR(info.st_mode) and (expect is None or (info.st_dev, info.st_ino) == expect):
            return info
        return None

    def remove(self, top, parent, expect) -> bool:
        """Empty the top folder through the held descriptor, then remove it by name from ``parent``."""
        here = self.open_top(top, parent, expect)
        if here is None:
            return False
        waiting = os.listdir(self.fd)
        climb = []  # (stat of the folder above, its unread names, the name of the folder below)
        while True:
            while waiting:
                name = waiting.pop()
                seen = os.lstat(name, dir_fd=self.fd)
                if not stat.S_ISDIR(seen.st_mode):
                    os.unlink(name, dir_fd=self.fd)
                    continue
                climb.append((here, waiting, name))
                self.fd = _open_child(self.fd, name, self.flags)
                here = os.fstat(self.fd)
                if not os.path.samestat(here, seen):
                    return False
                waiting = os.listdir(self.fd)
            if not climb:
                break
            above, waiting, name = climb.pop()
            self.fd = _open_parent(self.fd, self.flags)
            if not _is_expected_parent(self.fd, above, name, here):
                return False
            os.rmdir(name, dir_fd=self.fd)
            here = above
        if os.path.samestat(os.lstat(top, dir_fd=parent), here):
            os.rmdir(top, dir_fd=parent)
            return True
        return False


def _rmtree_posix(path: Path, expect: tuple | None = None, parent=None) -> bool:
    """Delete a folder tree through directory descriptors that never follow a link.

    ``path`` is opened by name relative to ``parent`` (a held descriptor) when one is given.
    ``expect`` is the ``(st_dev, st_ino)`` the caller's check recorded. Only the current directory
    is held open; to go back up it reopens ``..`` and compares it with the identity saved on the way
    down. True only when the top folder itself was removed.
    """
    walk = _PosixWalk(os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        return walk.remove(path if parent is None else path.name, parent, expect)
    except OSError:
        return False
    finally:
        walk.close()


def _rmtree(path: Path, expect: tuple | None = None, parent=None) -> bool:
    """Delete a checked night folder without ever following a link, even one swapped in meanwhile.

    ``expect`` is the identity the caller's check saw. ``parent`` is the held ``nights`` folder
    (a descriptor on POSIX, a handle on Windows); the night is then addressed by name alone."""
    if os.name == "nt":
        target = _long_path(str(path)) if parent is None else path.name
        return _win_delete_tree(target, expect, parent)
    return _rmtree_posix(path, expect, parent)


def _pin_folder(folder: Path, seen: os.stat_result):
    """Hold ``folder`` open so it cannot be swapped, after confirming it is the object ``seen`` describes.
    Returns the descriptor or handle, or None when it is not that object."""
    if os.name == "nt":
        handle = _win_open_no_follow(_long_path(str(folder)))
        if handle is None:
            return None
        info = _win_file_info(handle)
        is_plain_dir = (
            info is not None
            and bool(info[0] & _FILE_ATTRIBUTE_DIRECTORY)
            and not info[0] & _FILE_ATTRIBUTE_REPARSE_POINT
        )
        if not is_plain_dir or _win_ident(handle) != (seen.st_dev, seen.st_ino):
            _k32.CloseHandle(handle)
            return None
        return handle
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    keep = False
    try:  # from here on the descriptor is closed on every path except a confirmed match
        opened = os.fstat(fd)
        keep = stat.S_ISDIR(opened.st_mode) and _same_object(opened, seen)
    finally:
        if not keep:
            os.close(fd)
    return fd if keep else None


def _unpin_folder(pinned) -> None:
    if os.name == "nt":
        _k32.CloseHandle(pinned)
    else:
        os.close(pinned)


def prune(out_dir: Path, keep: int) -> int:
    """Delete stored nights beyond the newest ``keep``, always sparing the newest ``ok`` night.

    Only real night folders are deleted, each through the pinned ``nights`` folder. Links are never
    followed or removed. Returns how many deletions succeeded."""
    ids = list_night_ids(out_dir)
    spared = set(ids[:keep])
    for night_id in ids:  # newest first, so the first ``ok`` night is the newest one
        if _night_ok(out_dir, night_id):
            spared.add(night_id)
            break
    parent = nights_dir(out_dir)
    try:
        seen = _check(out_dir, parent, "dir")
    except (OSError, UnsafePathError):
        return 0
    pinned = None if seen is None else _pin_folder(parent, seen)
    if pinned is None:
        return 0
    try:
        removed = sum(
            1 for night_id in ids if night_id not in spared and _delete_night(out_dir, parent / night_id, pinned)
        )
    finally:
        _unpin_folder(pinned)
    return removed


def _delete_night(out_dir: Path, folder: Path, pinned) -> bool:
    """Delete one checked night folder through the pinned ``nights`` folder. False when it is
    missing, refused or not removed."""
    try:
        checked = _check(out_dir, folder, "dir")
    except (OSError, UnsafePathError):
        return False
    return bool(checked is not None and _rmtree(folder, (checked.st_dev, checked.st_ino), pinned))


# ------------------------------------------------------------------ one night

@dataclass(frozen=True)
class NightResult:
    night_id: str
    status: str  # "ok" or the failure category
    report: Report
    stored: bool  # False when the night ended before its report was written

    @property
    def ok(self) -> bool:
        """True only for the status ``ok``."""
        return self.status in ("ok",)


def _tail(text: str) -> str:
    return text[-LOG_TAIL:] if len(text) > LOG_TAIL else text


def _as_text(captured) -> str:
    if isinstance(captured, bytes):
        return captured.decode("utf-8", "replace")
    return captured or ""


def _store(cfg: Config, night_dir: Path, report: Report, allow: Allow | None = None) -> Report:
    """Write the report to its three places and return what was written.

    A report that fails the final privacy check is swapped for the withheld notice first. Every
    destination, its folder and its staging file are checked before the first write, so a refusal
    leaves nothing half-stored."""
    stored = report if passes(report, allow) else withheld_report(cfg.label, night_dir.name, cfg.uses_credits, allow)
    payloads = {
        night_dir / "report.md": stored.text,
        night_dir / "report.json": json.dumps(stored.data, indent=2, sort_keys=True) + "\n",
        cfg.out_dir / "latest-report.md": stored.text,
    }
    for path in payloads:
        _ready_for_write(cfg.out_dir, path)
    for path, body in payloads.items():
        _write(cfg.out_dir, path, body)
    return stored


def _refused(cfg: Config, night_id: str, exit_code: int | None, credits_used: bool) -> NightResult:
    return NightResult(
        night_id=night_id,
        status="unsafe_output",
        report=build_failure_report(cfg.label, night_id, "unsafe_output", exit_code, credits_used),
        stored=False,
    )


def _failure_log(headline: str, out: str, err: str) -> str:
    return f"{headline}\n--- stdout ---\n{_tail(out)}\n--- stderr ---\n{_tail(err)}\n"


def _run_steps(cfg: Config, night_dir: Path, drill_out: Path) -> tuple[str, int | None, str]:
    """Install containment, then run the drill. Returns ``(category, exit_code, log)``.

    The category is "ok" when the drill exited 0; the record is judged by the caller."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    common = dict(
        cwd=str(night_dir), stdin=subprocess.DEVNULL, capture_output=True,
        encoding="utf-8", errors="replace", env=env, shell=False,
    )
    install_limit = min(cfg.timeout_secs, CONTAINMENT_TIMEOUT_SECS)
    try:
        try:
            install = subprocess.run(build_containment_command(cfg), timeout=install_limit, **common)
        except subprocess.TimeoutExpired as stuck:
            log = _failure_log(f"containment install timeout after {install_limit}s",
                               _as_text(stuck.stdout), _as_text(stuck.stderr))
            return "containment_failed", None, log
        if install.returncode != 0:
            missing = _NO_MODULE in (install.stderr or "")
            log = _failure_log(f"containment install exit {install.returncode}",
                               install.stdout or "", install.stderr or "")
            return ("not_installed" if missing else "containment_failed"), install.returncode, log

        drill = subprocess.run(build_command(cfg, drill_out), timeout=cfg.timeout_secs, **common)
        log = _failure_log(f"exit {drill.returncode}", drill.stdout or "", drill.stderr or "")
        if drill.returncode == 0:
            return "ok", 0, log
        if drill.returncode == 2:
            return "input_rejected", 2, log
        missing = _NO_MODULE in (drill.stderr or "")
        return ("not_installed" if missing else "failed"), drill.returncode, log
    except subprocess.TimeoutExpired as late:
        log = _failure_log(f"timeout after {cfg.timeout_secs}s", _as_text(late.stdout), _as_text(late.stderr))
        return "timeout", None, log
    except OSError:
        return "not_installed", None, "the configured python could not be started\n"


def _output_folder_safe(out_dir: Path) -> bool:
    """False when the output folder itself fails the containment check."""
    try:
        _need_dir(out_dir, out_dir)
    except UnsafePathError:
        return False
    return True


def run_nightly(cfg: Config, now: datetime | None = None) -> NightResult:
    """Run one night, store its report and return it. A drill failure never raises.

    If the output folder fails the containment check the night ends as ``unsafe_output``: the drill
    does not start, and nothing further is stored."""
    moment = datetime.now(timezone.utc) if now is None else now
    night_id = moment.astimezone(timezone.utc).strftime(_NIGHT_STAMP)
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    if not _output_folder_safe(cfg.out_dir):
        return _refused(cfg, night_id, None, False)

    lock = _Lock(cfg.out_dir, cfg.timeout_secs)
    if not lock.acquire():
        busy = build_failure_report(cfg.label, night_id, "locked", None, False)
        return NightResult(night_id, "locked", busy, False)

    started_at = time.monotonic()
    allow = allow_for(cfg)
    exit_code, drill_ran = None, False
    try:
        night_id, night_dir = new_night(cfg.out_dir, moment)
        drill_out = night_dir / "drill"
        _make_dir(cfg.out_dir, drill_out)

        category, exit_code, log = _run_steps(cfg, night_dir, drill_out)
        drill_ran = category not in ("input_rejected", "not_installed", "containment_failed")
        _write(cfg.out_dir, night_dir / "drill.log", log)
        category, current = _night_outcome(category, cfg, night_dir, drill_out, log, allow)

        if current is not None:
            earlier_id, earlier = previous_valid(cfg.out_dir, night_id, allow)
            report = build_report(
                cfg.label, night_id, current, earlier, earlier_id, cfg.uses_credits,
                duration_secs=int(time.monotonic() - started_at), allow=allow,
            )
        else:
            report = build_failure_report(cfg.label, night_id, category, exit_code, cfg.uses_credits and drill_ran, allow)
        stored = _store(cfg, night_dir, report, allow)
        withheld = category == "ok" and stored.data.get("status") != "ok"
        prune(cfg.out_dir, cfg.keep_runs)
        return NightResult(night_id, "withheld" if withheld else category, stored, True)
    except UnsafePathError:
        return _refused(cfg, night_id, exit_code, cfg.uses_credits and drill_ran)
    finally:
        lock.release()


def _night_outcome(category: str, cfg: Config, night_dir: Path, drill_out: Path, log: str,
                   allow: Allow) -> tuple[str, RecordView | None]:
    """The night's category and, after a successful drill, its decoded record.

    A missing record makes the night ``no_record`` and an unusable one ``bad_record``; the reason is
    then appended to the drill log."""
    if category != "ok":
        return category, None
    record_path = drill_out / RECORD_NAME
    try:
        return "ok", _load_record(cfg.out_dir, record_path, allow)
    except RecordError as problem:
        category = "no_record" if _check(cfg.out_dir, record_path, "file") is None else "bad_record"
        _write(cfg.out_dir, night_dir / "drill.log", f"{log}\n{problem}\n")
        return category, None


# ------------------------------------------------------------------ reading stored nights

def _clean_read(out_dir: Path, path: Path, allow: Allow | None = None) -> str | None:
    """A stored report, re-verified. None when absent; ``UnsafePathError`` when refused.

    Text that passes the independent check is returned as it is. Otherwise it is scrubbed and
    checked again, and if that fails too the fixed ``WITHHELD`` notice is returned."""
    try:
        text = _read_text(out_dir, path, MAX_REPORT_CHARS, errors="replace")
    except OSError:
        text = None
    return None if text is None else _verified(text, (allow or default_allow()).extended(private=(str(out_dir),)))


def _report_candidates(text: str, rules: Allow):
    """The stored text, then (only when asked for) its scrubbed form."""
    yield text
    yield scrub(text, rules)


def _verified(text: str, rules: Allow) -> str:
    """The first candidate that passes the independent check, else the fixed ``WITHHELD`` notice."""
    for candidate in _report_candidates(text, rules):
        if not check_text(candidate, rules):
            return candidate
    return WITHHELD


def latest_report_text(out_dir: Path, allow: Allow | None = None) -> str:
    """The latest stored report, or a note that no night has run. Raises ``UnsafePathError`` if refused."""
    text = _clean_read(out_dir, out_dir / "latest-report.md", allow)
    return "No night has run yet." if text is None else text


def _count_of(data: dict, count_key: str, list_key: str) -> int:
    """The stored integer count, else the length of the stored list, else 0 (tolerates hand edits)."""
    value = data.get(count_key)
    if isinstance(value, bool) or not isinstance(value, int):
        items = data.get(list_key)
        value = len(items) if isinstance(items, list) else 0
    return value


def _listing_row(night_id: str, data: object) -> dict:
    if not isinstance(data, dict):
        return {"night": night_id, "status": "no report"}
    status = data.get("status")
    row = {"night": night_id, "status": status if status in ("ok", "failed") else "unknown"}
    if status == "ok":
        commit = data.get("commit")
        row["commit"] = commit if isinstance(commit, str) and HEX_COMMIT.fullmatch(commit) else "unknown"
        row["got_through"] = _count_of(data, "got_through_count", "got_through")
        row["fell_asleep"] = _count_of(data, "fell_asleep_count", "fell_asleep")
        row["credits_used"] = bool(data.get("credits_used"))
    else:
        category = data.get("category")
        known = isinstance(category, str) and category in FAILURE_EXPLAIN
        row["category"] = category if known else "failed"
    return row


def list_nights(out_dir: Path) -> list[dict]:
    """One summary row per stored night, newest first. Raises ``UnsafePathError`` if ``nights`` is refused."""
    _check(out_dir, nights_dir(out_dir), "dir")
    return [_listing_row(night_id, _stored_json(out_dir, night_id)) for night_id in list_night_ids(out_dir)]


def get_night(out_dir: Path, night_id: object, allow: Allow | None = None) -> str:
    """The stored report of one night. ``ValueError`` for a bad id, a refused path or no report."""
    if not (isinstance(night_id, str) and NIGHT_ID.fullmatch(night_id)):
        raise ValueError("night: expected an id like 20261125T020000Z")
    text = _stored_report(out_dir, night_id, allow)
    if text is not None:
        return text
    raise ValueError("night: no report stored for that id")


def _stored_report(out_dir: Path, night_id: str, allow: Allow | None) -> str | None:
    """The re-verified report of a valid night id, or None. A refused path becomes ``ValueError``."""
    try:
        return _clean_read(out_dir, nights_dir(out_dir) / night_id / "report.md", allow)
    except UnsafePathError as refusal:
        raise ValueError(
            "night: refused, the night folder or its report is a link, a junction or a hard-linked file"
        ) from refusal
