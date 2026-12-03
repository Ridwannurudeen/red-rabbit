"""Run one night: build the Red Rabbit command, run it, store the night, build the report.

The app writes only inside ``cfg.out_dir``, with one exception: before each drill it runs
``python -m redrabbit containment install`` on the configured repository, which writes Red Rabbit's git
hooks and live folder into that repository's ``.git`` folder (the drill refuses to start without them).
Point ``repo`` at a dedicated checkout, not at a working copy.

Every write, delete and read under the output folder first checks, with ``lstat``, each entry from
the output folder down to the target. A symlink or junction anywhere on that way, a hard-linked
file, or a real path outside the output folder is refused with ``UnsafePathError``.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .allow import Allow, build_allow, default_allow
from .config import Config
from .records import MAX_RECORD_BYTES, RecordError, RecordView, decode_record
from .report import FAILURE_EXPLAIN, NIGHT_ID, Report, build_failure_report, build_report, passes, withheld_report
from .scrub import safe_id, scrub
from .verify import HEX_COMMIT, check_text

CONFIRM_FLAG = "--confirm-credits"
LOG_TAIL = 20000
LOCK_GRACE_SECS = 300
RECORD_NAME = "drill-record.json"
CONTAINMENT_TIMEOUT_SECS = 300
MAX_REPORT_CHARS = 200_000
# Windows reparse tags with this bit set name another place: symlinks, junctions and WSL links.
_NAME_SURROGATE = 0x20000000


class RunnerError(RuntimeError):
    """The night could not be stored. The message holds no path."""


class UnsafePathError(RunnerError):
    """A path under the output folder is a link, a junction or a hard-linked file, or resolves
    outside the output folder. The message holds no path."""


# ---------------------------------------------------------------- command line

def build_command(cfg: Config, drill_out: Path) -> list[str]:
    """The argument list for ``python -m redrabbit drill``. No shell is involved.

    ``--confirm-credits`` is present exactly once when a credit gate is selected, and never otherwise.
    ``--kiro-cli`` and ``--reviewer-agent`` are never passed.
    """
    cmd = [
        cfg.python, "-m", "redrabbit", "drill",
        "--repo", str(cfg.repo),
        "--spec", cfg.spec,
        "--rabbits", str(cfg.rabbits),
        "--out", str(drill_out),
        "--gates", *cfg.gates,
        "--seeds", *[str(s) for s in cfg.seeds],
    ]
    if cfg.uses_credits:
        cmd.append(CONFIRM_FLAG)
    return cmd


def build_containment_command(cfg: Config) -> list[str]:
    """The argument list that installs Red Rabbit's containment in the repository. No shell is involved."""
    return [cfg.python, "-m", "redrabbit", "containment", "install", str(cfg.repo)]

# ---------------------------------------------------------------- containment

def _is_link(st: os.stat_result) -> bool:
    """A symlink, a junction, or another reparse point that names a different place."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & _NAME_SURROGATE)


def _within(child: str, root: str) -> bool:
    c, r = os.path.normcase(child), os.path.normcase(root)
    return c == r or c.startswith(r.rstrip(os.sep) + os.sep)


def _check(root: Path, path: Path, kind: str) -> os.stat_result | None:
    """Check the output folder and every entry from it down to path, without following links.

    Refuses a symlink or junction anywhere on the way, an entry on the way that is not a folder, a
    leaf of the wrong kind (``"dir"`` or ``"file"``), a leaf file with more than one hard link, and
    a real path outside the output folder. Returns the leaf's lstat, or None when an entry on the
    way does not exist.
    """
    root_s = os.path.abspath(root)
    path_s = os.path.abspath(path)
    if not _within(path_s, root_s):
        raise UnsafePathError("refused a path outside the output folder")
    rel = os.path.relpath(path_s, root_s)
    parts = [] if rel == os.curdir else rel.split(os.sep)
    if any(p in ("", os.curdir, os.pardir) for p in parts):
        raise UnsafePathError("refused a path outside the output folder")
    entry = root_s
    chain = [entry]
    for p in parts:
        entry = os.path.join(entry, p)
        chain.append(entry)
    st = None
    for i, entry in enumerate(chain):
        try:
            st = os.lstat(entry)
        except (FileNotFoundError, NotADirectoryError):
            return None
        if _is_link(st):
            raise UnsafePathError("refused a symlink or junction in the output folder")
        if i < len(chain) - 1 or kind == "dir":
            if not stat.S_ISDIR(st.st_mode):
                raise UnsafePathError("refused an entry in the output folder that is not a folder")
        elif not stat.S_ISREG(st.st_mode):
            raise UnsafePathError("refused an entry in the output folder that is not a plain file")
        elif st.st_nlink > 1:
            raise UnsafePathError("refused a hard-linked file in the output folder")
    real_root = os.path.realpath(root_s)
    if os.path.normcase(real_root) != os.path.normcase(root_s):
        raise UnsafePathError("refused: the output folder resolves to another place")
    if not _within(os.path.realpath(path_s), real_root):
        raise UnsafePathError("refused a path that resolves outside the output folder")
    return st


def _need_dir(root: Path, path: Path) -> None:
    if _check(root, path, "dir") is None:
        raise UnsafePathError("refused: a folder in the output folder is missing")


def _make_dir(root: Path, path: Path) -> bool:
    """Create one checked folder under the output folder. False when it already existed."""
    _need_dir(root, path.parent)
    try:
        os.mkdir(path)
        created = True
    except FileExistsError:
        created = False
    _need_dir(root, path)
    return created


def _staging(path: Path) -> Path:
    return path.with_name(path.name + ".tmp")


def _write(root: Path, path: Path, text: str) -> None:
    """Write text to path through a fresh staging file. Both are checked like the destination."""
    _need_dir(root, path.parent)
    _check(root, path, "file")
    tmp = _staging(path)
    if _check(root, tmp, "file") is not None:
        os.unlink(tmp)  # a plain leftover of an interrupted write; never reused
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(tmp, flags, 0o666)
    except FileExistsError as exc:
        raise UnsafePathError("refused: the staging file appeared while writing") from exc
    made = os.fstat(fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            if not stat.S_ISREG(made.st_mode) or made.st_nlink != 1:
                raise UnsafePathError("refused a hard-linked staging file in the output folder")
            fh.write(text)
        now = _check(root, tmp, "file")
        if now is None or (now.st_dev, now.st_ino) != (made.st_dev, made.st_ino):
            raise UnsafePathError("refused: the staging file was replaced while writing")
        _check(root, path, "file")
        os.replace(tmp, path)
    except BaseException:
        try:
            left = os.lstat(tmp)
            if (left.st_dev, left.st_ino) == (made.st_dev, made.st_ino):
                os.unlink(tmp)
        except OSError:
            pass
        raise


class _TooLarge(ValueError):
    pass


def _read_text(root: Path, path: Path, limit: int, errors: str = "strict", max_bytes: int | None = None) -> str | None:
    """Up to limit characters of a checked plain file under the output folder. None when it is missing.
    A file larger than max_bytes is not read."""
    seen = _check(root, path, "file")
    if seen is None:
        return None
    if max_bytes is not None and seen.st_size > max_bytes:
        raise _TooLarge("file is too large")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "r", encoding="utf-8", errors=errors) as fh:
        got = os.fstat(fh.fileno())
        if (got.st_dev, got.st_ino) != (seen.st_dev, seen.st_ino) or got.st_nlink != 1:
            raise UnsafePathError("refused: a file in the output folder changed while it was opened")
        return fh.read(limit)


def allow_for(cfg: Config) -> Allow:
    """The claim allowlist for one configured repository: its tracked paths and source names, and the
    local names (user, home, repository, output and rabbits folders) that are always denied."""
    return build_allow(cfg.repo, [cfg.out_dir, cfg.rabbits], [cfg.label])


def _load_record(root: Path, path: Path, allow: Allow | None = None) -> RecordView:
    """Read and parse a drill record under the output folder. RecordError when missing or unreadable."""
    try:
        text = _read_text(root, path, MAX_RECORD_BYTES + 1, max_bytes=MAX_RECORD_BYTES)
    except _TooLarge as exc:
        raise RecordError("record: file is too large") from exc
    except UnicodeDecodeError as exc:
        raise RecordError("record: not valid JSON") from exc
    except OSError as exc:
        raise RecordError("record: file cannot be read") from exc
    if text is None:
        raise RecordError("record: file cannot be read")
    if len(text) > MAX_RECORD_BYTES:
        raise RecordError("record: file is too large")
    return decode_record(text, allow)


# ---------------------------------------------------------------- night folders

def nights_dir(cfg_or_out: Config | Path) -> Path:
    out = cfg_or_out.out_dir if isinstance(cfg_or_out, Config) else cfg_or_out
    return out / "nights"


class _Lock:
    def __init__(self, out_dir: Path, timeout_secs: int) -> None:
        self.path = out_dir / ".lock"
        self.timeout = timeout_secs
        self.held = False

    def acquire(self) -> bool:
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    age = datetime.now(timezone.utc).timestamp() - os.lstat(self.path).st_mtime
                except OSError:
                    continue
                if age <= self.timeout + LOCK_GRACE_SECS:
                    return False
                try:
                    self.path.unlink()
                except OSError:
                    return False
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(str(os.getpid()))
            self.held = True
            return True
        return False

    def release(self) -> None:
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass
            self.held = False


def new_night(out_dir: Path, now: datetime) -> tuple[str, Path]:
    """Create a fresh, checked night folder. Its parent ``nights`` must be a real folder in out_dir."""
    parent = nights_dir(out_dir)
    _make_dir(out_dir, parent)
    moment = now.astimezone(timezone.utc).replace(microsecond=0)
    for _ in range(120):
        night_id = moment.strftime("%Y%m%dT%H%M%SZ")
        path = parent / night_id
        try:
            os.mkdir(path)
        except FileExistsError:
            moment += timedelta(seconds=1)
            continue
        _need_dir(out_dir, path)
        return night_id, path
    raise RunnerError("could not create a night folder")


def list_night_ids(out_dir: Path) -> list[str]:
    """Night ids, newest first. Only real folders with a well-formed name count; links never do."""
    parent = nights_dir(out_dir)
    try:
        if _check(out_dir, parent, "dir") is None:
            return []
        names = os.listdir(parent)
    except (OSError, UnsafePathError):
        return []
    ids = []
    for name in names:
        if not NIGHT_ID.fullmatch(name):
            continue
        try:
            if _check(out_dir, parent / name, "dir") is not None:
                ids.append(name)
        except (OSError, UnsafePathError):
            continue
    return sorted(ids, reverse=True)


def _night_ok(out_dir: Path, night_id: str) -> bool:
    try:
        text = _read_text(out_dir, nights_dir(out_dir) / night_id / "report.json", MAX_REPORT_CHARS)
        data = json.loads(text) if text is not None else None
    except (OSError, ValueError, RecursionError, UnsafePathError):
        return False
    return isinstance(data, dict) and data.get("status") == "ok"


def previous_valid(out_dir: Path, before_id: str, allow: Allow | None = None) -> tuple[str | None, RecordView | None]:
    """The newest earlier good night whose record parses. A failed or refused night is skipped.

    The search is bounded by ``prune`` (at most ``keep_runs`` nights are on disk), so it scans every
    earlier night and no cap may hide a stored good night behind a run of failed ones.
    """
    for night_id in list_night_ids(out_dir):
        if night_id >= before_id:
            continue
        if not _night_ok(out_dir, night_id):
            continue
        try:
            return night_id, _load_record(out_dir, nights_dir(out_dir) / night_id / "drill" / RECORD_NAME, allow)
        except (RecordError, UnsafePathError):
            continue
    return None, None


# ---------------------------------------------------------------- deletion

# Windows has no fd-based deletion, so shutil.rmtree there can follow a subfolder that is swapped
# for a junction between the walk's listing and its descent (shutil.rmtree.avoids_symlink_attacks
# is False). Instead we open each entry once through a handle that does not follow reparse points,
# decide from that same handle whether it is a link, and delete through the handle. An entry
# swapped for a junction just before we open it is then seen as a link and only the link is removed.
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
    _FILE_ATTRIBUTE_DIRECTORY = 0x10
    _FILE_ATTRIBUTE_REPARSE_POINT = 0x400
    _FILE_ATTRIBUTE_READONLY = 0x1
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _FileDispositionInfo = 4
    _FileBasicInfo = 0
    _FileIdExtdDirectoryInfo = 19
    _FileIdExtdDirectoryRestartInfo = 20

    class _ByHandleInfo(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    class _Disposition(ctypes.Structure):
        _fields_ = [("DeleteFile", ctypes.c_byte)]

    class _FileIdInfo(ctypes.Structure):
        _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong), ("FileId", ctypes.c_byte * 16)]

    class _BasicInfo(ctypes.Structure):
        _fields_ = [
            ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD),
        ]

    class _DirectoryInfo(ctypes.Structure):
        _fields_ = [
            ("NextEntryOffset", wintypes.DWORD), ("FileIndex", wintypes.DWORD),
            ("CreationTime", ctypes.c_longlong), ("LastAccessTime", ctypes.c_longlong),
            ("LastWriteTime", ctypes.c_longlong), ("ChangeTime", ctypes.c_longlong),
            ("EndOfFile", ctypes.c_longlong), ("AllocationSize", ctypes.c_longlong),
            ("FileAttributes", wintypes.DWORD), ("FileNameLength", wintypes.DWORD),
            ("EaSize", wintypes.DWORD), ("ReparsePointTag", wintypes.DWORD),
            ("FileId", ctypes.c_byte * 16), ("FileName", wintypes.WCHAR * 1),
        ]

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

    _FileIdInfoClass = 18  # FileIdInfo, from FILE_INFO_BY_HANDLE_CLASS

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ByHandleInfo)]
    _k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtOpenFile.restype = wintypes.LONG
    _ntdll.NtOpenFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, ctypes.POINTER(_ObjectAttributes),
        ctypes.POINTER(_IoStatusBlock), wintypes.DWORD, wintypes.DWORD,
    ]

    _DELETE_ACCESS = _DELETE | _FILE_READ_ATTRIBUTES | _FILE_WRITE_ATTRIBUTES | _FILE_LIST_DIRECTORY | _SYNCHRONIZE

    def _long_path(path: str) -> str:
        p = str(path)
        if p.startswith("\\\\?\\"):
            return p
        p = os.path.abspath(p)
        return p if p.startswith("\\\\?\\") else "\\\\?\\" + p

    def _win_open_no_follow(path: str):
        # No FILE_SHARE_DELETE: while we hold the handle, the object cannot be renamed or swapped.
        handle = _k32.CreateFileW(
            path, _DELETE_ACCESS, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None,
            _OPEN_EXISTING, _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, None,
        )
        if not handle or handle == _INVALID_HANDLE:
            return None
        return handle

    def _win_open_relative(parent, name: str):
        # A single component relative to a pinned directory; no ancestor path is resolved again.
        if not name or name in (".", "..") or any(c in name for c in "\\/:"):
            return None
        text = ctypes.create_unicode_buffer(name)
        size = len(name.encode("utf-16-le", errors="surrogatepass"))
        value = _UnicodeString(size, size + 2, ctypes.cast(text, wintypes.LPWSTR))
        attrs = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), parent, ctypes.pointer(value), 0, None, None)
        status = _IoStatusBlock()
        opened = wintypes.HANDLE()
        result = _ntdll.NtOpenFile(
            ctypes.byref(opened), _DELETE_ACCESS, ctypes.byref(attrs), ctypes.byref(status),
            _FILE_SHARE_READ | _FILE_SHARE_WRITE,
            0x00200000 | 0x00004000 | 0x00000020,  # OPEN_REPARSE_POINT, BACKUP_INTENT, SYNCHRONOUS_IO_NONALERT
        )
        return opened.value if result >= 0 else None

    def _win_list_names(handle) -> list[str] | None:
        buffer = ctypes.create_string_buffer(65536)
        names = []
        kind = _FileIdExtdDirectoryRestartInfo
        while _k32.GetFileInformationByHandleEx(handle, kind, buffer, ctypes.sizeof(buffer)):
            offset = 0
            while True:
                entry = _DirectoryInfo.from_buffer(buffer, offset)
                name = ctypes.wstring_at(ctypes.addressof(buffer) + offset + _DirectoryInfo.FileName.offset,
                                         entry.FileNameLength // ctypes.sizeof(wintypes.WCHAR))
                if name not in (".", ".."):
                    names.append(name)
                if not entry.NextEntryOffset:
                    break
                offset += entry.NextEntryOffset
            kind = _FileIdExtdDirectoryInfo
        return names if ctypes.get_last_error() == 18 else None  # ERROR_NO_MORE_FILES

    def _win_mark_delete(handle) -> bool:
        info = _Disposition(1)
        return bool(_k32.SetFileInformationByHandle(handle, _FileDispositionInfo, ctypes.byref(info), ctypes.sizeof(info)))

    def _win_ident(handle) -> tuple | None:
        # Python's st_ino uses the full FileId, including on ReFS.
        vol = _FileIdInfo()
        if not _k32.GetFileInformationByHandleEx(handle, _FileIdInfoClass, ctypes.byref(vol), ctypes.sizeof(vol)):
            return None
        return (vol.VolumeSerialNumber, int.from_bytes(bytes(vol.FileId), "little"))

    def _win_delete_entry(path: str, expect=None, parent=None) -> bool:
        """Delete one entry through handles, iteratively.

        ``expect``, when given, is the ``(st_dev, st_ino)`` identity ``_check`` recorded for the top
        entry. The first handle must name that same object or nothing is deleted. During prune,
        ``parent`` pins the checked real ``nights`` folder; every child is opened relative to its
        held parent. The explicit stack avoids overflowing the call stack on deeply nested folders.
        Returns True only when the top entry was marked for deletion and its handle closed.
        """
        top = _win_open_no_follow(path) if parent is None else _win_open_relative(parent, path)
        if top is None:
            return False
        info = _ByHandleInfo()
        if not _k32.GetFileInformationByHandle(top, ctypes.byref(info)):
            _k32.CloseHandle(top)
            return False
        identity = _win_ident(top)
        if identity is None or (expect is not None and identity != expect):
            _k32.CloseHandle(top)  # the checked entry was swapped; refuse, never delete through it
            return False
        stack = [(top, info, False)]
        held = {top}
        removed = False
        retries = 50  # One half-second wait budget for the entire tree.
        try:
            while stack:
                h, inf, visited = stack.pop()
                attrs = inf.dwFileAttributes
                if attrs & _FILE_ATTRIBUTE_DIRECTORY and not attrs & _FILE_ATTRIBUTE_REPARSE_POINT and not visited:
                    names = _win_list_names(h)
                    if names is not None:
                        stack.append((h, inf, True))
                        for name in names:
                            ch = _win_open_relative(h, name)
                            if ch is None:
                                continue
                            held.add(ch)
                            cinfo = _ByHandleInfo()
                            if not _k32.GetFileInformationByHandle(ch, ctypes.byref(cinfo)) or _win_ident(ch) is None:
                                _k32.CloseHandle(ch)
                                held.remove(ch)
                                continue
                            stack.append((ch, cinfo, False))
                        continue
                    marked = False
                else:
                    marked = _win_mark_delete(h)
                    # A directory can still contain a delete-pending child held by another reader.
                    # Retry only on the already inspected handle, never by reopening its path.
                    while visited and not marked and ctypes.get_last_error() == 145 and retries:
                        retries -= 1
                        time.sleep(0.01)
                        marked = _win_mark_delete(h)
                    # Only an identity-checked, single-link file may have its attributes changed.
                    if not marked and not attrs & (_FILE_ATTRIBUTE_DIRECTORY | _FILE_ATTRIBUTE_REPARSE_POINT):
                        if inf.nNumberOfLinks == 1 and attrs & _FILE_ATTRIBUTE_READONLY:
                            basic = _BasicInfo()
                            basic.FileAttributes = (attrs & ~_FILE_ATTRIBUTE_READONLY) or _FILE_ATTRIBUTE_NORMAL
                            if _k32.SetFileInformationByHandle(h, _FileBasicInfo, ctypes.byref(basic), ctypes.sizeof(basic)):
                                marked = _win_mark_delete(h)
                if h == top:
                    removed = marked
                _k32.CloseHandle(h)
                held.remove(h)
        finally:
            for h in held:
                _k32.CloseHandle(h)
        return removed

    def _win_rmtree(path: str, expect=None, parent=None) -> bool:
        return _win_delete_entry(_long_path(path) if parent is None else path, expect, parent)


def _rmtree_posix(path: Path, expect: tuple | None = None, parent=None) -> bool:
    target = path if parent is None else path.name
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current = None
    try:
        current = os.open(target, flags, dir_fd=parent)
        seen = os.fstat(current)
        if not stat.S_ISDIR(seen.st_mode) or (expect is not None and (seen.st_dev, seen.st_ino) != expect):
            return False
        stack = []
        names = iter(os.listdir(current))
        while True:
            name = next(names, None)
            if name is not None:
                child = os.lstat(name, dir_fd=current)
                if not stat.S_ISDIR(child.st_mode):
                    os.unlink(name, dir_fd=current)
                    continue
                opened = os.open(name, flags, dir_fd=current)
                stack.append((name, seen, names))
                os.close(current)
                current = opened
                seen = os.fstat(current)
                if not os.path.samestat(seen, child):
                    return False
                names = iter(os.listdir(current))
                continue
            if not stack:
                if not os.path.samestat(os.lstat(target, dir_fd=parent), seen):
                    return False
                os.rmdir(target, dir_fd=parent)
                return True
            # Reopen the parent by handle and verify it before deleting through it.
            # This keeps only two walk descriptors open, regardless of nesting depth.
            name, expected_parent, names = stack.pop()
            opened = os.open("..", flags, dir_fd=current)
            os.close(current)
            current = opened
            if not os.path.samestat(os.fstat(current), expected_parent):
                return False
            if not os.path.samestat(os.lstat(name, dir_fd=current), seen):
                return False
            os.rmdir(name, dir_fd=current)
            seen = expected_parent
    except OSError:
        return False
    finally:
        if current is not None:
            os.close(current)


def _rmtree(path: Path, expect: tuple | None = None, parent=None) -> bool:
    """Delete a checked night folder. Never follows a link, even one swapped in during the delete.

    ``expect`` is the ``(st_dev, st_ino)`` identity the caller's check recorded for the night.
    ``parent`` pins the checked nights directory; deletion uses a single name relative to it.
    """
    if os.name == "nt":
        return _win_rmtree(str(path) if parent is None else path.name, expect, parent)
    else:
        return _rmtree_posix(path, expect, parent)


def prune(out_dir: Path, keep: int) -> int:
    """Delete night folders beyond the newest ``keep``, but never the newest good night.

    Only real folders whose real path is inside out_dir are deleted. A link or junction is never
    followed and never deleted.
    """
    ids = list_night_ids(out_dir)
    keep_set = set(ids[:keep])
    newest_ok = next((i for i in ids if _night_ok(out_dir, i)), None)
    if newest_ok:
        keep_set.add(newest_ok)
    removed = 0
    parent = nights_dir(out_dir)
    held = None
    try:
        seen = _check(out_dir, parent, "dir")
    except (OSError, UnsafePathError):
        return 0
    if seen is None:
        return 0
    if os.name == "nt":
        held = _win_open_no_follow(_long_path(str(parent)))
        if held is None:
            return 0
        info = _ByHandleInfo()
        if (not _k32.GetFileInformationByHandle(held, ctypes.byref(info))
                or _win_ident(held) != (seen.st_dev, seen.st_ino)
                or info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT
                or not info.dwFileAttributes & _FILE_ATTRIBUTE_DIRECTORY):
            _k32.CloseHandle(held)
            return 0
    else:
        try:
            held = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return 0
    try:
        if os.name != "nt":
            got = os.fstat(held)
            if not stat.S_ISDIR(got.st_mode) or (got.st_dev, got.st_ino) != (seen.st_dev, seen.st_ino):
                return 0
        for night_id in ids:
            if night_id in keep_set:
                continue
            target = parent / night_id
            try:
                st = _check(out_dir, target, "dir")
                if st is None:
                    continue
            except (OSError, UnsafePathError):
                continue
            if _rmtree(target, (st.st_dev, st.st_ino), held):
                removed += 1
    finally:
        if held is not None:
            if os.name == "nt":
                _k32.CloseHandle(held)
            else:
                os.close(held)
    return removed


# ---------------------------------------------------------------- the night

@dataclass(frozen=True)
class NightResult:
    night_id: str
    status: str  # "ok", or the failure category
    report: Report
    stored: bool

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def _tail(text: str) -> str:
    return text if len(text) <= LOG_TAIL else text[-LOG_TAIL:]


def _store(cfg: Config, night_dir: Path, report: Report, allow: Allow | None = None) -> Report:
    """Write the report and return the report that was written. A report that fails the last check is
    replaced by the withheld notice, and the notice is what is returned."""
    if not passes(report, allow):  # a last check before anything is written; fail closed
        report = withheld_report(cfg.label, night_dir.name, cfg.uses_credits, allow)
    files = [
        (night_dir / "report.md", report.text),
        (night_dir / "report.json", json.dumps(report.data, indent=2, sort_keys=True) + "\n"),
        (cfg.out_dir / "latest-report.md", report.text),
    ]
    for path, _ in files:  # check all first, so a refusal leaves no half-stored night
        _need_dir(cfg.out_dir, path.parent)
        _check(cfg.out_dir, path, "file")
        _check(cfg.out_dir, _staging(path), "file")
    for path, text in files:
        _write(cfg.out_dir, path, text)
    return report


def _refused(cfg: Config, night_id: str, exit_code: int | None, credits_used: bool) -> NightResult:
    report = build_failure_report(cfg.label, night_id, "unsafe_output", exit_code, credits_used)
    return NightResult(night_id, "unsafe_output", report, False)


def run_nightly(cfg: Config, now: datetime | None = None) -> NightResult:
    """Run the drill once and store and return the report. Never raises for a drill failure.

    An output folder that fails the containment check gives an ``unsafe_output`` night: the drill
    does not start, or nothing more is stored.
    """
    now = now or datetime.now(timezone.utc)
    night_id = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    try:
        _need_dir(cfg.out_dir, cfg.out_dir)
    except UnsafePathError:
        return _refused(cfg, night_id, None, False)
    lock = _Lock(cfg.out_dir, cfg.timeout_secs)
    if not lock.acquire():
        return NightResult(night_id, "locked", build_failure_report(cfg.label, night_id, "locked", None, False), False)
    category, exit_code, started = "ok", None, False
    t0 = time.monotonic()
    allow = allow_for(cfg)
    try:
        night_id, night_dir = new_night(cfg.out_dir, now)
        drill_out = night_dir / "drill"
        _make_dir(cfg.out_dir, drill_out)  # the drill gets a folder that already passed the check
        cmd = build_command(cfg, drill_out)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        exit_code, log = 0, ""
        try:
            # The drill refuses a repository without containment, so every night installs it first.
            # The install is idempotent: it rewrites the same hooks and keeps the live folder.
            install_timeout = min(cfg.timeout_secs, CONTAINMENT_TIMEOUT_SECS)
            try:
                setup = subprocess.run(
                    build_containment_command(cfg), cwd=str(night_dir), stdin=subprocess.DEVNULL,
                    capture_output=True, encoding="utf-8", errors="replace",
                    timeout=install_timeout, env=env, shell=False,
                )
            except subprocess.TimeoutExpired as install_exc:
                # A stuck install is not a drill timeout: the drill never started.
                setup = None
                category, exit_code = "containment_failed", None
                out = install_exc.stdout.decode("utf-8", "replace") if isinstance(install_exc.stdout, bytes) else (install_exc.stdout or "")
                err = install_exc.stderr.decode("utf-8", "replace") if isinstance(install_exc.stderr, bytes) else (install_exc.stderr or "")
                log = f"containment install timeout after {install_timeout}s\n--- stdout ---\n{_tail(out)}\n--- stderr ---\n{_tail(err)}\n"
            if setup is None:
                pass
            elif setup.returncode != 0:
                exit_code = setup.returncode
                category = "not_installed" if "No module named redrabbit" in (setup.stderr or "") else "containment_failed"
                log = (f"containment install exit {setup.returncode}\n--- stdout ---\n{_tail(setup.stdout or '')}"
                       f"\n--- stderr ---\n{_tail(setup.stderr or '')}\n")
            else:
                proc = subprocess.run(
                    cmd, cwd=str(night_dir), stdin=subprocess.DEVNULL, capture_output=True,
                    encoding="utf-8", errors="replace", timeout=cfg.timeout_secs, env=env, shell=False,
                )
                exit_code = proc.returncode
                log = f"exit {proc.returncode}\n--- stdout ---\n{_tail(proc.stdout or '')}\n--- stderr ---\n{_tail(proc.stderr or '')}\n"
                if proc.returncode == 2:
                    category = "input_rejected"
                elif proc.returncode != 0:
                    category = "not_installed" if "No module named redrabbit" in (proc.stderr or "") else "failed"
        except subprocess.TimeoutExpired as exc:
            category, exit_code = "timeout", None
            out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            log = f"timeout after {cfg.timeout_secs}s\n--- stdout ---\n{_tail(out)}\n--- stderr ---\n{_tail(err)}\n"
        except OSError:
            category, exit_code = "not_installed", None
            log = "the configured python could not be started\n"
        started = category not in ("input_rejected", "not_installed", "containment_failed")
        _write(cfg.out_dir, night_dir / "drill.log", log)

        cur = None
        if category == "ok":
            record_path = drill_out / RECORD_NAME
            try:
                cur = _load_record(cfg.out_dir, record_path, allow)
            except RecordError as exc:
                category = "no_record" if _check(cfg.out_dir, record_path, "file") is None else "bad_record"
                _write(cfg.out_dir, night_dir / "drill.log", log + f"\n{exc}\n")

        if cur is None:
            report = build_failure_report(
                cfg.label, night_id, category, exit_code, cfg.uses_credits and started, allow,
            )
        else:
            prev_id, prev = previous_valid(cfg.out_dir, night_id, allow)
            report = build_report(
                cfg.label, night_id, cur, prev, prev_id, cfg.uses_credits,
                duration_secs=int(time.monotonic() - t0), allow=allow,
            )
        report = _store(cfg, night_dir, report, allow)
        if category == "ok" and report.data.get("status") != "ok":
            category = "withheld"  # the report did not pass the check: the night is not an ok night
        prune(cfg.out_dir, cfg.keep_runs)
        return NightResult(night_id, category, report, True)
    except UnsafePathError:
        return _refused(cfg, night_id, exit_code, cfg.uses_credits and started)
    finally:
        lock.release()


# ---------------------------------------------------------------- reading stored nights

WITHHELD = "[report withheld: it did not pass the privacy check]"


def _clean_read(out_dir: Path, path: Path, allow: Allow | None = None) -> str | None:
    """A stored report, checked again by the independent verifier. None when missing; UnsafePathError
    when refused. Text that fails the check is rewritten line by line by the allowlist scrubber and
    checked once more; if it still fails, a fixed notice is returned instead."""
    try:
        text = _read_text(out_dir, path, MAX_REPORT_CHARS, errors="replace")
    except OSError:
        return None
    if text is None:
        return None
    allow = (allow or default_allow()).extended(private=(str(out_dir),))
    if not check_text(text, allow):
        return text
    rewritten = scrub(text, allow)
    return rewritten if not check_text(rewritten, allow) else WITHHELD


def latest_report_text(out_dir: Path, allow: Allow | None = None) -> str:
    """The latest stored report. Raises UnsafePathError when the file or the folder is refused."""
    text = _clean_read(out_dir, out_dir / "latest-report.md", allow)
    return text if text is not None else "No night has run yet."


def _report_count(data: dict, count_key: str, list_key: str) -> int:
    """The stored ``*_count``, or the length of the stored list, whichever is well-formed. A
    hand-edited ``report.json`` that stores a non-list, non-int there must not crash the listing."""
    n = data.get(count_key)
    if isinstance(n, int) and not isinstance(n, bool):
        return n
    items = data.get(list_key)
    return len(items) if isinstance(items, list) else 0


def list_nights(out_dir: Path) -> list[dict]:
    """Stored nights, newest first. Raises UnsafePathError when the nights folder is refused."""
    _check(out_dir, nights_dir(out_dir), "dir")
    rows = []
    for night_id in list_night_ids(out_dir):
        try:
            text = _read_text(out_dir, nights_dir(out_dir) / night_id / "report.json", MAX_REPORT_CHARS)
            data = json.loads(text) if text is not None else None
        except (OSError, ValueError, RecursionError, UnsafePathError):
            data = None
        if not isinstance(data, dict):
            rows.append({"night": night_id, "status": "no report"})
            continue
        status = data.get("status")
        row = {"night": night_id, "status": status if status in ("ok", "failed") else "unknown"}
        if status == "ok":
            row.update({
                "commit": data.get("commit") if isinstance(data.get("commit"), str) and HEX_COMMIT.fullmatch(data["commit"]) else "unknown",
                "got_through": _report_count(data, "got_through_count", "got_through"),
                "fell_asleep": _report_count(data, "fell_asleep_count", "fell_asleep"),
                "credits_used": bool(data.get("credits_used")),
            })
        else:
            category = data.get("category")
            row["category"] = category if isinstance(category, str) and category in FAILURE_EXPLAIN else "failed"
        rows.append(row)
    return rows


def get_night(out_dir: Path, night_id: object, allow: Allow | None = None) -> str:
    """The stored report of one night. Raises ValueError for any id that is not a night id, and for
    a night folder or report that is a link, a junction or a hard-linked file."""
    if not isinstance(night_id, str) or not NIGHT_ID.fullmatch(night_id):
        raise ValueError("night: expected an id like 20261125T020000Z")
    try:
        text = _clean_read(out_dir, nights_dir(out_dir) / night_id / "report.md", allow)
    except UnsafePathError as exc:
        raise ValueError("night: refused, the night folder or its report is a link, a junction or a hard-linked file") from exc
    if text is None:
        raise ValueError("night: no report stored for that id")
    return text
