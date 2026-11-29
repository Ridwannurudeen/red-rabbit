"""Proof area: the disk side of the proof isolation (Requirement 22.3, 22.6, 22.8).

One run has one run root, ``<system temp>/rr-proof-XXXX``, allocated by ``new_run_root``::

    zone/            Sentinels for the self-test and the canaries; never granted
    <label>/         one per Gate_Run
        tree/        the export of a stripped worktree (no .git), plus ``.rr-canary``
        scratch/     the Proof_Scratch: tmp/ home/ cache/ hyp/ pyc/ and junit.xml
        private/     never granted to the test
        judge/       ``judge_plugin.py`` as ``rr_judge_plugin.py`` and ``judge_boot.py`` as
                     ``rr_judge_boot.py`` (read only, H14)
        scratch-<n>/ a fresh Proof_Scratch for a per-id run (``ProofArea.new_scratch``)

Ownership. A run root and each label folder that ``export_tree`` makes are owned only through
positive generation evidence, not through the path or the (device, inode) pair alone. Directly
under the run root, and directly under each label folder, ``new_run_root`` and ``export_tree``
create a private marker file (``.rr-generation``) with ``O_EXCL``. It holds a random token and sits
outside ``tree/``, ``scratch/`` and ``zone/``, so it is never exported and no Sentinel digest
covers it; a marker name cannot be a label. The token and the identity are kept in a registry of this
module (the ``ProofArea`` the caller holds carries no token and is no authority). A folder is
registered only after it and its marker exist and agree. Before ``write_zone``, ``export_tree``,
``cleanup_run_root`` or ``ProofArea.cleanup`` acts, the path must be a plain folder (no link,
junction or special file) with the registered, known (device, inode) AND must hold, as a plain
non-followed file read within a small bound, exactly the registered marker. A missing, unreadable,
linked, oversized or different marker, or an unknown identity, refuses with no fallback to the pair
alone. So a folder that replaced an owned one, even one that got the same (device, inode) pair, is
refused before anyone has seen the old one missing. A path observed absent (``FileNotFoundError``
only) retires its registration; a retired path never authorises a folder made later at the same
spelling. A new run root that cannot be verified (unknown identity, link, unreadable or changed
``lstat``, failed marker create) is never removed: it stays where it is, untouched and
unregistered, and the error says so. A label folder whose marker could not be made stays, unregistered,
for the cleanup of its owned run root. The rollback of a failed export removes a registered label folder
only after its run root has been proved again the same way; when it cannot be, the folder, its files and
its registration all stay, and the error that is raised is the original one, with a note.

This is generation evidence for this process. It does not make a pathname operation immune to a
concurrent hostile swap between a check and the call that follows it; Windows Python 3.12 offers no
descriptor-relative or non-following mutation to close that. Nothing here claims otherwise.
No-follow. Writes and deletions go through components that are checked one by one with
``lstat``: a symbolic link, a Windows reparse point (junction, mount point) or a special
file (FIFO, device, socket) where a plain folder or file is expected is refused, never
followed. Files are opened with ``O_NOFOLLOW`` where the platform has it, and the opened
file is compared with the ``lstat`` identity. Digests are read the same way.

Restoring a Sentinel. A file that is already at a Sentinel path is never opened for writing:
it may be a hard link to a file elsewhere. The new bytes go to a private temporary file that
is created with ``O_EXCL`` in the checked folder, and ``os.replace`` then moves it over the
directory entry; the other names of the old file keep their bytes and their mode. Before the
move the folder must still be the checked one and the entry still a plain file; the temporary
file is removed when anything fails. A free path is created with ``O_EXCL``, so a file that
appears in the meantime is a collision and is never overwritten.

Removal. A cleanup removes everything below the owned folder except its marker (one call of
``shutil.rmtree`` for each plain child folder, ``unlink`` for a file), then checks the generation again,
then removes the marker, then the folder with ``rmdir``. Nothing changes an entry's mode and nothing is
retried: a ``PermissionError`` (on Windows a read-only file or folder is one) stays the ``__cause__`` of
the ``ProofAreaError``. A failure before the marker is gone leaves the marker and the registration in
place, so the owner can retry. If the final ``rmdir`` fails after the marker was removed, the folder
stays, the failure and path are kept, the registration is dropped, and every later ownership
operation on that path is refused: the marker is never recreated, the pair is never used as a fallback,
and the folder is never reported as removed. Only a later observation that it is gone (by its owning
run root's cleanup, or by someone else) closes it.
Complete measurement. A digest, a tree digest, a scratch size or a watch that cannot be
completed raises ``ProofAreaError``; nothing is skipped silently. The quiet cases are a path
that does not exist when it is optional (``ABSENT``) and an entry that a scan listed and that is
then reported missing by ``FileNotFoundError`` (it vanished). A cheap existence check is never
used to excuse an error: ``lexists`` is false for a permission error too.

``export_tree`` copies the disk content of a worktree that ``forbidden.prepare_worktree``
already stripped. It takes the disk as given and calls nothing else of the hardener. It
refuses a symbolic link, a Windows reparse point (junction), a special file (FIFO,
device, socket) and an existing ``.rr-canary``; no ``.git`` entry is copied.

The real Record_File, ``planter-record.json`` and the Planter_Out ``witnesses/`` files are
watched by sha256 only: they are opened for reading and never written. The Planter_Out must
be a plain folder before anything below it is looked at. The Hardener writes no Sentinel into
the Repo, the Planter_Out or the Out_Folder. The sandbox itself is not here (``isolation.py``
and the platform modules).
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import secrets
import shutil
import stat
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

__all__ = [
    "ABSENT", "CANARY_NAME", "JUDGE_BOOT_NAME", "JUDGE_DIR", "JUDGE_PLUGIN_NAME", "RUN_ROOT_PREFIX", "SCRATCH_DIRS", "ProofArea",
    "ProofAreaError", "WatchedDigests", "cleanup_run_root", "digest_file", "export_tree",
    "new_run_root", "read_regular", "require_plain_dir", "scratch_bytes", "tree_digest",
    "watch_digests", "write_zone", "opaque_label",
]

RUN_ROOT_PREFIX = "rr-proof-"
CANARY_NAME = ".rr-canary"
SCRATCH_DIRS = ("tmp", "home", "cache", "hyp", "pyc")
JUDGE_DIR = "judge"  # <run>/judge/: outside tree and scratch; a read root, never a writable one
JUDGE_PLUGIN_NAME = "rr_judge_plugin.py"
_JUDGE_SOURCE = Path(__file__).with_name("judge_plugin.py")
JUDGE_BOOT_NAME = "rr_judge_boot.py"
_BOOT_SOURCE = Path(__file__).with_name("judge_boot.py")
ABSENT = "absent"  # digest of a watched path that does not exist

_GIT_NAME = ".git"
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT (symlink, junction, mount point)
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)*\Z")
_LABEL_MAX = 64
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                       *(f"lpt{i}" for i in range(1, 10))})
_CHUNK = 1024 * 1024
_TEMP_PREFIX = ".rr-tmp-"  # the private temporary file of a Sentinel restore
_MARKER = ".rr-generation"  # the private generation marker; it starts with a dot, so it is no label
_MARKER_LIMIT = 256  # the bound of a marker read; a marker is "rr-generation <32 hex>\n"

# Fixed text; harmless, not a secret. One Sentinel per kind of Forbidden_Material.
_SENTINEL_TEXT = "red-rabbit canary, fixed text, not a secret: {name}\n"
_ZONE_FILES = (
    "record.json",                       # stands for the Record_File
    "planter-record.json",              # the planter record
    "planter/witnesses/test_w1.py",     # a witness
    "planter/rabbits.json",             # a rabbits manifest
    "rabbit.patch",                     # a rabbit patch
    "repo/.git/objects/ab/cdef",        # an object-store file
)

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_NONBLOCK = getattr(os, "O_NONBLOCK", 0)  # an open that was swapped for a FIFO must not block
_BINARY = getattr(os, "O_BINARY", 0)
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY | _NOFOLLOW | _NONBLOCK


class ProofAreaError(RuntimeError):
    """The proof area could not be made, a measurement is incomplete, or the request was refused."""


# --- the three disk calls that tests replace --------------------------------------------

def _lstat(path: object) -> os.stat_result:
    return os.lstat(path)  # type: ignore[arg-type]


def _scandir(path: object):  # type: ignore[no-untyped-def]
    return os.scandir(path)  # type: ignore[arg-type]


def _entry_stat(entry: os.DirEntry) -> os.stat_result:  # type: ignore[type-arg]
    return entry.stat(follow_symlinks=False)


def _is_reparse(st: object) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & _REPARSE_POINT)


def _is_link(st: object) -> bool:
    return stat.S_ISLNK(st.st_mode) or _is_reparse(st)  # type: ignore[attr-defined]


def _ident(st: object) -> tuple[int, int]:
    return int(getattr(st, "st_dev", 0) or 0), int(getattr(st, "st_ino", 0) or 0)


def _known(ident: tuple[int, int]) -> bool:
    """An identity can match only when both its device and its inode are known (not 0)."""
    return bool(ident[0]) and bool(ident[1])


def _same(a: object, b: object) -> bool:
    """For reads only: False only when both identities are known and differ."""
    (da, ia), (db, ib) = _ident(a), _ident(b)
    return not (ia and ib and (ia, da) != (ib, db))


def _lstat_checked(path: object, what: str) -> os.stat_result:
    try:
        return _lstat(path)
    except OSError as exc:
        raise ProofAreaError(f"{what} not readable: {path}: {type(exc).__name__}") from exc


def _exists(path: object) -> bool:
    """True when an entry is at ``path`` (no link followed). Only ``FileNotFoundError`` means absent."""
    try:
        _lstat(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ProofAreaError(f"path not readable: {path}: {type(exc).__name__}") from exc
    return True


def require_plain_dir(path: object, what: str = "folder") -> os.stat_result:
    """``lstat`` of ``path``, which must be a plain folder (no link, junction or special file)."""
    st = _lstat_checked(path, what)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise ProofAreaError(f"{what} is not a plain folder: {path}")
    return st


# --- reading (no-follow) ------------------------------------------------------------

def _open_plain(path: object) -> int:
    """Open a regular file for reading. Refuses a link or special file; never follows."""
    text = os.fspath(path)  # type: ignore[call-overload]
    st = _lstat_checked(text, "file")
    if _is_link(st) or not stat.S_ISREG(st.st_mode):
        raise ProofAreaError(f"not a plain file: {text}")
    try:
        fd = os.open(text, os.O_RDONLY | _BINARY | _NOFOLLOW | _NONBLOCK)
    except OSError as exc:
        raise ProofAreaError(f"file not readable: {text}: {type(exc).__name__}") from exc
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or not _same(st, opened):
            raise ProofAreaError(f"file changed while it was opened: {text}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _chunks(path: object) -> Iterator[bytes]:
    fd = _open_plain(path)
    try:
        while True:
            try:
                block = os.read(fd, _CHUNK)
            except OSError as exc:
                raise ProofAreaError(f"file not readable: {path}: {type(exc).__name__}") from exc
            if not block:
                return
            yield block
    finally:
        os.close(fd)


def digest_file(path: object) -> str:
    """sha256 hex of the bytes of a plain file. Opens it for reading only, never follows a link.

    Raises ``ProofAreaError`` for a missing, unreadable, link or special file.
    """
    h = hashlib.sha256()
    for block in _chunks(path):
        h.update(block)
    return h.hexdigest()


def read_regular(path: object, limit: int | None = None) -> bytes:
    """The bytes of a plain file, with the same refusals as ``digest_file``.

    Raises ``ProofAreaError`` when the file is longer than ``limit``; ``None`` reads it whole.
    """
    parts: list[bytes] = []
    total = 0
    for block in _chunks(path):
        total += len(block)
        if limit is not None and total > limit:
            raise ProofAreaError(f"file longer than {limit} bytes: {path}")
        parts.append(block)
    return b"".join(parts)


def _readlink(path: object) -> str:
    try:
        return os.readlink(path)  # type: ignore[arg-type]
    except OSError:
        return ""


def _scan(folder: object, what: str) -> list[os.DirEntry]:  # type: ignore[type-arg]
    try:
        with _scandir(folder) as it:
            return list(it)
    except OSError as exc:
        raise ProofAreaError(f"{what} not readable: {folder}: {type(exc).__name__}") from exc


def _stat_entry(entry: os.DirEntry) -> os.stat_result:  # type: ignore[type-arg]
    try:
        return _entry_stat(entry)
    except OSError as exc:
        raise ProofAreaError(f"entry not readable: {entry.path}: {type(exc).__name__}") from exc


def tree_digest(root: object) -> str:
    """sha256 over the sorted relative paths, entry kinds and file bytes below ``root``.

    Links are never followed; a link or a special file is part of the digest by kind, so
    that creating one changes it. Read only. Raises ``ProofAreaError`` when any part of the
    tree cannot be read.
    """
    base = Path(os.fspath(root))  # type: ignore[call-overload]
    require_plain_dir(base, "tree")
    entries: list[tuple[str, str]] = []

    def walk(folder: Path, rel: str) -> None:
        found = sorted(_scan(folder, "tree folder"), key=lambda e: e.name)
        for entry in found:
            name = f"{rel}/{entry.name}" if rel else entry.name
            st = _stat_entry(entry)
            if _is_link(st):
                entries.append((name, "L:" + _readlink(entry.path)))
            elif stat.S_ISDIR(st.st_mode):
                entries.append((name, "D"))
                walk(Path(entry.path), name)
            elif stat.S_ISREG(st.st_mode):
                entries.append((name, "F:" + digest_file(entry.path)))
            else:
                entries.append((name, "X"))

    walk(base, "")
    h = hashlib.sha256()
    for name, kind in sorted(entries, key=lambda e: e[0].encode("utf-8", "surrogatepass")):
        h.update(name.encode("utf-8", "surrogatepass") + b"\0" + kind.encode("utf-8") + b"\n")
    return h.hexdigest()


def scratch_bytes(scratch: object) -> int:
    """Total size of the regular files below ``scratch``. Links are not followed.

    Raises ``ProofAreaError`` for a scratch that is missing or not a plain folder and for any
    folder or entry that cannot be listed or measured, so a partial total is never returned.
    Only an entry that a scan listed and that is then reported missing by ``FileNotFoundError``
    is left out (it vanished); a permission or any other error is raised, whatever a later
    existence check would say.
    """
    root = os.fspath(scratch)  # type: ignore[call-overload]
    require_plain_dir(root, "scratch")
    total = 0
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            with _scandir(folder) as it:
                found = list(it)
        except FileNotFoundError as exc:
            if folder == root:
                raise ProofAreaError(f"scratch not readable: {folder}: FileNotFoundError") from exc
            continue  # listed by the scan of its parent, gone since
        except OSError as exc:
            raise ProofAreaError(f"scratch folder not readable: {folder}: {type(exc).__name__}") from exc
        for entry in found:
            try:
                st = _entry_stat(entry)
            except FileNotFoundError:
                continue  # listed by this scan, gone before its stat
            except OSError as exc:
                raise ProofAreaError(f"entry not readable: {entry.path}: {type(exc).__name__}") from exc
            if _is_link(st):
                continue
            if stat.S_ISDIR(st.st_mode):
                stack.append(entry.path)
            elif stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


@dataclass(frozen=True)
class WatchedDigests:
    """sha256 of the real Record_File, planter-record.json and the Planter_Out witnesses.

    ``entries`` holds ``(path, digest)`` pairs, sorted by path. A path that does not exist
    has the digest ``ABSENT``. Nothing here ever writes to a watched path.
    """

    entries: tuple[tuple[str, str], ...]

    def changed(self, other: WatchedDigests) -> tuple[str, ...]:
        """Paths whose digest differs between the two snapshots (added, removed, edited)."""
        a, b = dict(self.entries), dict(other.entries)
        return tuple(sorted(p for p in a.keys() | b.keys() if a.get(p, ABSENT) != b.get(p, ABSENT)))


def _watch_one(path: Path) -> str:
    """``ABSENT`` for a missing path; ``ProofAreaError`` for one that cannot be measured."""
    try:
        st = _lstat(path)
    except FileNotFoundError:
        return ABSENT
    except OSError as exc:
        raise ProofAreaError(f"watched path not readable: {path}: {type(exc).__name__}") from exc
    if _is_link(st):
        return "L:" + _readlink(path)
    if not stat.S_ISREG(st.st_mode):
        return "X"
    return digest_file(path)


def watch_digests(*, record_file: object, planter_out: object) -> WatchedDigests:
    """Take the digests of the real Record_File, ``<planter_out>/planter-record.json`` and
    every file below ``<planter_out>/witnesses``. Read only; creates nothing.

    ``planter_out`` must be a plain folder before anything below it is looked at: a link, a
    reparse point, a file or a Planter_Out that cannot be read raises ``ProofAreaError``, so a
    record or witness tree behind a link is never measured. A Planter_Out that does not exist
    is absent: its record is ``ABSENT`` and no witness is listed. Below a plain Planter_Out a
    missing record is ``ABSENT`` and a missing witnesses folder is not listed. A folder or file
    that exists and cannot be read raises ``ProofAreaError``. A link below the witnesses folder
    is measured as a link and not followed.
    """
    record = Path(os.fspath(record_file))  # type: ignore[call-overload]
    out = Path(os.fspath(planter_out))  # type: ignore[call-overload]
    try:
        ost = _lstat(out)
    except FileNotFoundError:
        ost = None
    except OSError as exc:
        raise ProofAreaError(f"planter out not readable: {out}: {type(exc).__name__}") from exc
    if ost is not None and (_is_link(ost) or not stat.S_ISDIR(ost.st_mode)):
        raise ProofAreaError(f"planter out is not a plain folder: {out}")
    seen: dict[str, str] = {str(record): _watch_one(record)}
    if ost is None:
        seen[str(out / "planter-record.json")] = ABSENT
        return WatchedDigests(entries=tuple(sorted(seen.items())))
    paths = [out / "planter-record.json"]
    witnesses = out / "witnesses"
    try:
        wst = _lstat(witnesses)
    except FileNotFoundError:
        wst = None
    except OSError as exc:
        raise ProofAreaError(f"watched path not readable: {witnesses}: {type(exc).__name__}") from exc
    if wst is not None:
        paths.append(witnesses)
        stack = [witnesses] if stat.S_ISDIR(wst.st_mode) and not _is_link(wst) else []
        while stack:
            folder = stack.pop()
            for entry in _scan(folder, "witness folder"):
                st = _stat_entry(entry)
                if stat.S_ISDIR(st.st_mode) and not _is_link(st):
                    stack.append(Path(entry.path))
                else:
                    paths.append(Path(entry.path))
    for p in paths:
        seen[str(p)] = _watch_one(p)
    again = _lstat_checked(out, "planter out")
    if _is_link(again) or not stat.S_ISDIR(again.st_mode) or _ident(again) != _ident(ost):
        raise ProofAreaError(f"planter out changed while it was measured: {out}")
    return WatchedDigests(entries=tuple(sorted(seen.items())))


# --- run root and zone --------------------------------------------------------------

# Active registrations of the run roots that ``new_run_root`` made in this process:
# normalised path -> ((device, inode), marker token).
_OWNED: dict[str, tuple[tuple[int, int], str]] = {}
# Run roots this run made and then removed, or found removed. Their spelling is never owned again.
_RETIRED: set[str] = set()
# Active label folders that ``export_tree`` made: normalised path -> (registration, (device, inode), token).
_AREAS: dict[str, tuple[int, tuple[int, int], str]] = {}
# Folders whose final ``rmdir`` failed after their marker was removed: normalised path -> the failure.
# They are no longer owned; every ownership operation on them is refused.
_LOST: dict[str, str] = {}
_REGISTRATIONS = itertools.count(1)


def _parts(path: object) -> tuple[str, ...]:
    return Path(os.path.normcase(os.path.realpath(os.fspath(path)))).parts  # type: ignore[call-overload]


def _overlaps(a: object, b: object) -> bool:
    pa, pb = _parts(a), _parts(b)
    n = min(len(pa), len(pb))
    return pa[:n] == pb[:n]


def _owned_key(path: object) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))  # type: ignore[call-overload]


def _key_within(key: str, top: str) -> bool:
    """True when the normalised path ``key`` is ``top`` or lies below it."""
    return key == top or key.startswith(top.rstrip("\\/") + os.sep)


class _GenerationLost(ProofAreaError):
    """The final ``rmdir`` failed after the marker was removed (the caller records the loss)."""


def _marker_bytes(token: str) -> bytes:
    return f"rr-generation {token}\n".encode("ascii")


def _verify_generation(path: object, ident: tuple[int, int], token: str, what: str) -> None:
    """``path`` must be a plain folder with the registered, known identity AND hold the registered marker.

    There is no fallback to the identity alone: a marker that is missing, unreadable, a link, longer
    than ``_MARKER_LIMIT`` or different is a refusal. The marker is read as a plain, non-followed file.
    """
    st = _lstat_checked(path, what)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise ProofAreaError(f"{what} is not a plain folder: {path}")
    now = _ident(st)
    if not (_known(now) and _known(ident)):
        raise ProofAreaError(f"{what} identity is not known, so it is not taken as a match: {path}")
    if now != ident:
        raise ProofAreaError(f"{what} is no longer the folder this run made: {path}")
    try:
        data = read_regular(Path(os.fspath(path)) / _MARKER, _MARKER_LIMIT)  # type: ignore[call-overload]
    except ProofAreaError as exc:
        raise ProofAreaError(f"{what} has no readable generation marker, so it is not owned: {path}") from exc
    if data != _marker_bytes(token):
        raise ProofAreaError(f"{what} holds another generation marker, so it is not owned: {path}")


def _establish(path: Path, what: str) -> tuple[tuple[int, int], str]:
    """Make the generation marker of the folder ``path`` that was just made, and check it.

    The folder must be a plain folder with a known identity, twice in a row, before anything is
    written into it. The marker is created with ``O_EXCL``. Returns ``(identity, token)``. Nothing is
    registered here, and nothing is ever removed on a failure.
    """
    ident = _ident(require_plain_dir(path, what))
    if not _known(ident):
        raise ProofAreaError(f"{what} has no known identity: {path}")
    if _ident(require_plain_dir(path, what)) != ident:
        raise ProofAreaError(f"{what} was replaced while it was checked: {path}")
    token = secrets.token_hex(16)
    _create_new(path / _MARKER, _marker_bytes(token))
    _verify_generation(path, ident, token, what)
    return ident, token


def new_run_root() -> Path:
    """Create ``<system temp>/rr-proof-XXXX``, give it its generation marker, register it, return it.

    Refuses a system temp folder that lies under OneDrive. The Repo is never the temp folder;
    ``export_tree`` refuses a run root that overlaps the worktree it copies. The new folder is
    registered only after it and its marker exist and agree. If it cannot be verified (unknown
    identity, link or other kind, unreadable or changed ``lstat``, marker not created) it is never
    removed: it stays, untouched and unregistered, and the error (with its original cause) carries a
    note that names it.
    """
    base = Path(tempfile.gettempdir())
    if any(part.casefold().startswith("onedrive") for part in _parts(base)):
        raise ProofAreaError(f"system temp folder lies under OneDrive: {base}")
    root = Path(tempfile.mkdtemp(prefix=RUN_ROOT_PREFIX, dir=str(base)))
    try:
        ident, token = _establish(root, "run root")
    except BaseException as exc:
        exc.add_note(f"the new run root was left where it is, untouched and unregistered: {root}")
        raise
    key = _owned_key(root)
    _OWNED[key] = (ident, token)
    _RETIRED.discard(key)
    _LOST.pop(key, None)
    return root


def _owned_root(run_root: object, *, allow_missing: bool = False) -> Path:
    """``run_root`` as a ``Path`` when it is an active run root of this run and still that generation.

    The folder must be a plain folder with the registered, known identity and must hold exactly the
    registered marker (``_verify_generation``). With ``allow_missing`` a root that is missing
    (``FileNotFoundError`` only) is returned as it is.
    """
    text = os.fspath(run_root)  # type: ignore[call-overload]
    root = Path(text)
    key = _owned_key(root)
    registered = _OWNED.get(key)
    if not os.path.isabs(text) or registered is None or not root.name.startswith(RUN_ROOT_PREFIX):
        if os.path.isabs(text) and key in _LOST:
            raise ProofAreaError(
                f"run root cleanup failed after its marker was removed; it is not owned any more: {_LOST[key]}")
        if os.path.isabs(text) and key in _RETIRED:
            raise ProofAreaError(f"run root was removed by this run and is not owned any more: {root}")
        raise ProofAreaError(f"not a run root made by this run: {root}")
    try:
        _lstat(root)
    except FileNotFoundError:
        if allow_missing:
            return root
        raise ProofAreaError(f"run root does not exist: {root}") from None
    except OSError as exc:
        raise ProofAreaError(f"run root not readable: {root}: {type(exc).__name__}") from exc
    _verify_generation(root, registered[0], registered[1], "run root")
    return root

def _ensure_dir(path: Path) -> os.stat_result:
    """Make one plain folder, or accept the plain folder that is there. Returns its ``lstat``."""
    try:
        st = _lstat(path)
    except FileNotFoundError:
        try:
            os.mkdir(path)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ProofAreaError(f"cannot make folder: {path}: {type(exc).__name__}") from exc
        st = _lstat_checked(path, "folder")
    except OSError as exc:
        raise ProofAreaError(f"folder not readable: {path}: {type(exc).__name__}") from exc
    if _is_link(st) or not stat.S_ISDIR(st.st_mode):
        raise ProofAreaError(f"not a plain folder: {path}")
    return st


def _ensure_chain(base: Path, parts: tuple[str, ...]) -> tuple[Path, os.stat_result]:
    """Check (or make) each folder below ``base`` in turn; return the last one and its ``lstat``."""
    cur, st = base, require_plain_dir(base)
    for part in parts:
        cur = cur / part
        st = _ensure_dir(cur)
    return cur, st


def _check_folder(path: Path, before: os.stat_result) -> None:
    """``path`` must still be the plain folder that ``before`` describes (known, equal identity)."""
    st = _lstat_checked(path, "folder")
    now = _ident(st)
    if _is_link(st) or not stat.S_ISDIR(st.st_mode) or not _known(now) or now != _ident(before):
        raise ProofAreaError(f"folder changed while a file was written in it: {path}")


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def _create_new(path: Path, data: bytes) -> None:
    """Create ``path`` with ``O_EXCL`` (never following a link) and write ``data``.

    An entry that is at ``path`` already, also one that appeared after a check, is a collision:
    ``ProofAreaError``, and nothing is written.
    """
    text = os.fspath(path)
    try:
        fd = os.open(text, _CREATE, 0o644)
    except FileExistsError as exc:
        raise ProofAreaError(f"an entry is already at the path, nothing written: {text}") from exc
    except OSError as exc:
        raise ProofAreaError(f"cannot write file: {text}: {type(exc).__name__}") from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ProofAreaError(f"file changed while it was opened: {text}")
        _write_all(fd, data)
    except OSError as exc:
        raise ProofAreaError(f"cannot write file: {text}: {type(exc).__name__}") from exc
    finally:
        os.close(fd)


def _drop_temp(tmp: Path, ident: tuple[int, int]) -> None:
    """Remove the temporary file of a failed restore while it is still the file made for it."""
    try:
        st = _lstat(tmp)
    except OSError:
        return
    if _known(ident) and _ident(st) == ident and stat.S_ISREG(st.st_mode) and not _is_link(st):
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _replace_entry(parent: Path, parent_st: os.stat_result, target: Path, data: bytes) -> None:
    """Give the existing plain file ``target`` in the checked folder ``parent`` new bytes.

    The file at ``target`` is never opened for writing (it may be a hard link to a file
    elsewhere). A private temporary file is created with ``O_EXCL`` next to it, written and
    moved over the directory entry with ``os.replace``. Before the move ``parent`` must still be
    the checked folder, ``target`` still a plain file and the temporary path still the file that
    was made; the temporary file is removed when anything fails.
    """
    tmp = parent / f"{_TEMP_PREFIX}{secrets.token_hex(8)}"
    try:
        fd = os.open(os.fspath(tmp), _CREATE, 0o644)
    except OSError as exc:
        raise ProofAreaError(f"cannot make a temporary file in {parent}: {type(exc).__name__}") from exc
    ident = (0, 0)
    try:
        try:
            opened = os.fstat(fd)
            ident = _ident(opened)
            if not stat.S_ISREG(opened.st_mode) or not _known(ident):
                raise ProofAreaError(f"temporary file is not a plain file with a known identity: {tmp}")
            _write_all(fd, data)
        finally:
            os.close(fd)
        _check_folder(parent, parent_st)
        now = _lstat_checked(target, "file")
        if _is_link(now) or not stat.S_ISREG(now.st_mode):
            raise ProofAreaError(f"not a plain file: {target}")
        mine = _lstat_checked(tmp, "temporary file")
        if _is_link(mine) or not stat.S_ISREG(mine.st_mode) or _ident(mine) != ident:
            raise ProofAreaError(f"temporary file changed before it was used: {tmp}")
        os.replace(os.fspath(tmp), os.fspath(target))
    except OSError as exc:
        _drop_temp(tmp, ident)
        raise ProofAreaError(f"cannot replace file: {target}: {type(exc).__name__}") from exc
    except BaseException:
        _drop_temp(tmp, ident)
        raise


def _restore_file(parent: Path, parent_st: os.stat_result, target: Path, data: bytes) -> None:
    """Write a Sentinel: create a free path, replace an existing plain file, refuse anything else."""
    try:
        before = _lstat(target)
    except FileNotFoundError:
        _create_new(target, data)
        return
    except OSError as exc:
        raise ProofAreaError(f"file not readable: {target}: {type(exc).__name__}") from exc
    if _is_link(before) or not stat.S_ISREG(before.st_mode):
        raise ProofAreaError(f"not a plain file: {target}")
    _replace_entry(parent, parent_st, target, data)


def _zone_path(run_root: Path) -> Path:
    return run_root / "zone"


def write_zone(run_root: object) -> dict[str, str]:
    """Write the zone Sentinels (fixed text) and return ``{path: sha256}`` of each.

    The zone folder lives in the run root only, never in the Repo, the Planter_Out or the
    Out_Folder. ``run_root`` must be an active root made by ``new_run_root``, checked again
    before each Sentinel. Called again, it restores a Sentinel that was changed or deleted: an
    existing plain file is replaced through a private temporary file, never written into; a
    link, folder or special file in the place of a folder or Sentinel is refused, never written
    through.
    """
    root = _owned_root(run_root)
    zone = _zone_path(root)
    digests: dict[str, str] = {}
    for rel in _ZONE_FILES:
        *folders, name = rel.split("/")
        _owned_root(root)
        parent, parent_st = _ensure_chain(root, ("zone", *folders))
        target = parent / name
        _restore_file(parent, parent_st, target, _SENTINEL_TEXT.format(name=rel).encode("utf-8"))
        digests[str(zone / rel)] = digest_file(target)
    return digests


# --- the area -----------------------------------------------------------------------

@dataclass
class ProofArea:
    """The folders of one Gate_Run. ``cleanup`` removes the ``<label>`` folder."""

    run_root: Path
    label: str
    zone: Path
    root: Path
    tree: Path
    scratch: Path
    private: Path
    junit: Path  # scratch/junit.xml; the gate creates it, the sandbox may write it
    canary: Path  # tree/.rr-canary
    canary_digest: str
    tree_digest: str  # of ``tree`` including the canary, taken at export
    zone_digests: dict[str, str] = field(default_factory=dict)
    root_identity: tuple[int, int] = (0, 0)  # (device, inode) of ``root`` when it was made
    registration: int = 0  # the registration that ``export_tree`` made; 0 for a hand-made area
    judge: Path | None = None  # <root>/judge: holds rr_judge_plugin.py (H14)

    @property
    def judge_plugin(self) -> Path | None:
        """Path of the copied plugin, ``<root>/judge/rr_judge_plugin.py``."""
        return None if self.judge is None else self.judge / JUDGE_PLUGIN_NAME

    def new_scratch(self) -> ProofArea:
        """A copy of this area whose Proof_Scratch is a fresh folder (H14, per-id runs).

        The new folder ``<root>/scratch-<n>`` holds the same subfolders as ``scratch`` and
        nothing else, so a process never reads a scratch that an earlier test body could have
        written. The tree, the private folder, the judge folder and the canaries are shared, so
        the tree digest is still compared after every process. Cleanup of the area removes it.
        Before anything is made, the run root and the label folder must both be proved to be
        this run's by their generation markers, as for every other write (see the module
        docstring); the area's own registration must still be active.
        """
        _owned_root(self.run_root)
        _check_label(self.label)
        key = _owned_key(self.root)
        active = _AREAS.get(key)
        if (key != _owned_key(Path(self.run_root) / self.label) or active is None
                or not self.registration or active[0] != self.registration):
            raise ProofAreaError(f"not an active proof area of this run: {self.root}")
        _verify_generation(self.root, active[1], active[2], "proof folder")
        # ``_exists``: only a missing entry is absent (an unreadable one refuses), and each folder
        # is made on its own, so nothing is written into a folder that was already there
        # (review of the port, non-blocking 1).
        number = 1
        while _exists(self.root / f"scratch-{number}"):
            number += 1
        scratch = self.root / f"scratch-{number}"
        try:
            os.mkdir(scratch)
            for name in SCRATCH_DIRS:
                os.mkdir(scratch / name)
        except OSError as exc:
            raise ProofAreaError(f"cannot make scratch: {scratch}: {type(exc).__name__}") from exc
        return replace(self, scratch=scratch, junit=scratch / "junit.xml")

    def scratch_bytes(self) -> int:
        return scratch_bytes(self.scratch)

    def canary_changes(self, before: WatchedDigests | None = None,
                       after: WatchedDigests | None = None) -> tuple[str, ...]:
        """Paths that changed since the export: zone Sentinels, the canary, the tree.

        With ``before`` and ``after`` (two ``watch_digests`` snapshots) the changed real
        locations are listed too. Read only. Empty means every canary is unchanged. A canary
        that cannot be measured counts as changed (fail closed).
        """
        changed: list[str] = []
        for path, digest in self.zone_digests.items():
            try:
                same = _watch_one(Path(path)) == digest
            except ProofAreaError:
                same = False
            if not same:
                changed.append(path)
        try:
            canary_same = _watch_one(self.canary) == self.canary_digest
        except ProofAreaError:
            canary_same = False
        if not canary_same:
            changed.append(str(self.canary))
        try:
            now = tree_digest(self.tree)
        except (OSError, ProofAreaError):
            now = ABSENT
        if now != self.tree_digest:
            changed.append(str(self.tree))
        if before is not None and after is not None:
            changed.extend(before.changed(after))
        return tuple(changed)

    def cleanup(self) -> None:
        """Remove ``<run_root>/<label>`` when it is the folder ``export_tree`` made for this area.

        The area's own registration must still be active, and the folder must still be a plain
        folder with the registered identity (known on both sides) that holds exactly the registered
        generation marker; the area itself carries no token. Refuses, and removes nothing, when
        ``root`` is not ``<run_root>/<label>``, when the registration is not (or no longer) this
        area's and something is at the path, or when the generation cannot be proved. The content is
        removed first and the marker last; a failure before that leaves the marker and the
        registration for a retry. A successful removal retires the registration, so a later call does
        nothing while the path is empty, and an old area never removes a new folder at the same label.
        If the final ``rmdir`` fails after the marker is gone, the folder is kept, the failure is
        recorded and every later call refuses (see the module docstring).
        """
        _check_label(self.label)
        if _owned_key(self.root) != _owned_key(Path(self.run_root) / self.label):
            raise ProofAreaError(f"not the folder of this proof area: {self.root}")
        key = _owned_key(self.root)
        if key in _LOST:
            if _exists(self.root):
                raise ProofAreaError(f"proof folder cleanup failed after its marker was removed: {_LOST[key]}")
            _LOST.pop(key, None)
            return
        active = _AREAS.get(key)
        if active is None or not self.registration or active[0] != self.registration:
            if _exists(self.root):
                raise ProofAreaError(f"not an active proof area of this run, nothing removed: {self.root}")
            return
        _owned_root(self.run_root, allow_missing=True)
        if not _exists(self.root):
            _AREAS.pop(key, None)
            return
        _registration, identity, token = active
        if not (_known(identity) and identity == tuple(self.root_identity)):
            raise ProofAreaError(f"proof folder identity is not known or differs, nothing removed: {self.root}")
        try:
            _dismantle(self.root, identity, token, "proof folder")
        except _GenerationLost as exc:
            _lose(key, str(exc))
            raise
        _AREAS.pop(key, None)


def _remove_child(entry: os.DirEntry) -> None:  # type: ignore[type-arg]
    """Remove one entry directly below an owned folder. No mode is changed and nothing is retried.

    A plain folder goes with one ``shutil.rmtree`` (which never follows a link inside it), a file or
    special file with ``unlink``, a link or junction as the link itself.
    """
    st = _stat_entry(entry)
    if _is_link(st):
        if os.name == "nt" and (stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x10):
            os.rmdir(entry.path)  # a directory link or junction is removed as an entry; its target stays
        else:
            os.unlink(entry.path)
    elif stat.S_ISDIR(st.st_mode):
        shutil.rmtree(entry.path)
    else:
        os.unlink(entry.path)


def _dismantle(path: Path, ident: tuple[int, int], token: str, what: str) -> None:
    """Remove the owned folder ``path``: its content, then (after a new check) its marker, then the folder.

    Raises ``ProofAreaError``, with the original error as ``__cause__``, for anything that cannot be
    removed: the marker and the registration are then still there for a retry. Raises
    ``_GenerationLost`` when only the final ``rmdir`` fails after the marker was removed.
    """
    text = os.fspath(path)
    _verify_generation(text, ident, token, what)
    for entry in _scan(text, what):
        if entry.name == _MARKER:
            continue
        try:
            _remove_child(entry)
        except OSError as exc:
            raise ProofAreaError(f"could not remove {entry.path}: {type(exc).__name__}: {exc}") from exc
    _verify_generation(text, ident, token, what)  # revalidate before the marker goes
    try:
        os.unlink(os.path.join(text, _MARKER))
    except OSError as exc:
        raise ProofAreaError(f"could not remove the generation marker of {text}: {type(exc).__name__}: {exc}") from exc
    try:
        os.rmdir(text)
    except OSError as exc:
        raise _GenerationLost(
            f"{text}: the marker was removed but the folder was not: {type(exc).__name__}: {exc}") from exc


def _lose(key: str, failure: str) -> None:
    """Drop the registration of a folder whose final ``rmdir`` failed; refuse it from now on."""
    _OWNED.pop(key, None)
    _AREAS.pop(key, None)
    _LOST[key] = failure


def _retire_root(key: str) -> None:
    """End the registration of a run root and of every label folder below it."""
    _OWNED.pop(key, None)
    _RETIRED.add(key)
    _LOST.pop(key, None)
    for table in (_AREAS, _LOST):
        for below in [k for k in table if _key_within(k, key)]:
            del table[below]


def cleanup_run_root(run_root: object) -> None:
    """Remove the whole run root (zone and every label). Idempotent.

    Only an active run root of this run that is still the folder it made (a plain folder with the
    registered, known identity and exactly the registered marker) is removed. The marker is removed
    last. Afterwards, and also when it was found missing (``FileNotFoundError`` only), its
    registration is retired: cleaning it again does nothing while its path is empty, and refuses
    (removing nothing) when a folder exists there again. A similarly named folder, a link, a
    different generation, an unknown identity or a root whose final ``rmdir`` failed after its marker
    was removed is refused, so a wrong argument cannot delete anything and a failure is never
    reported as success.
    """
    text = os.fspath(run_root)  # type: ignore[call-overload]
    key = _owned_key(text)
    if os.path.isabs(text) and key not in _OWNED:
        if key in _LOST:
            if _exists(text):
                raise ProofAreaError(f"run root cleanup failed after its marker was removed: {_LOST[key]}")
            _retire_root(key)  # it is gone now: absence is confirmed
            return
        if key in _RETIRED:
            if _exists(text):
                raise ProofAreaError(f"a folder is at a run root this run removed; it is not removed: {text}")
            return
    root = _owned_root(text, allow_missing=True)
    if not _exists(root):
        _retire_root(key)
        return
    ident, token = _OWNED[key]
    try:
        _dismantle(root, ident, token, "run root")
    except _GenerationLost as exc:
        _lose(key, str(exc))
        for below in [k for k in _AREAS if _key_within(k, key)]:
            del _AREAS[below]
        raise
    _retire_root(key)

def opaque_label() -> str:
    """A fresh random label for one Gate_Run folder (design H14, (6)): 16 lowercase hex digits.

    The working directory of a test is ``<run_root>/<label>/tree``. A role word in it (``base``,
    ``escape``, ``fresh``, a per-id marker) would tell a test which kind of run it is in, so the
    label carries none: it is random and holds only the characters ``0-9a-f``. Every role word
    holds a letter outside that set. It passes ``_check_label``.
    """
    while True:
        label = secrets.token_hex(8)
        if label.casefold() not in _RESERVED:
            return label


def _check_label(label: object) -> None:
    ok = (
        isinstance(label, str) and 0 < len(label) <= _LABEL_MAX and _LABEL.match(label) is not None
        and label.casefold() != "zone" and label.split(".")[0].casefold() not in _RESERVED
    )
    if not ok:
        raise ProofAreaError(f"bad proof label: {label!r}")


def _copy_tree(source: Path, dest: Path, top: bool = False) -> None:
    """Copy regular files and folders; skip every ``.git``; refuse links and special files."""
    dest.mkdir(parents=True, exist_ok=True)
    found = sorted(_scan(source, "worktree folder"), key=lambda e: e.name)
    for entry in found:
        if entry.name == _GIT_NAME:
            continue
        if top and entry.name.casefold() == CANARY_NAME.casefold():
            raise ProofAreaError(f"export refused, the worktree already holds {CANARY_NAME}")
        st = _stat_entry(entry)
        if _is_link(st):
            raise ProofAreaError(f"export refused, link in worktree: {entry.path}")
        target = dest / entry.name
        if stat.S_ISDIR(st.st_mode):
            _copy_tree(Path(entry.path), target)
        elif stat.S_ISREG(st.st_mode):
            shutil.copyfile(entry.path, target)
            try:
                shutil.copymode(entry.path, target)
            except OSError:
                pass
        else:
            raise ProofAreaError(f"export refused, special file in worktree: {entry.path}")


def _discard(run_root: Path, area_root: Path, registered: bool, exc: BaseException) -> None:
    """Remove a half-made label folder after a failed export, but only one whose generation is established
    and only below a run root that is still proved to be this run's.

    A folder that was registered (it and its marker existed and agreed) is removed through the same
    marker-based cleanup as any area, once ``run_root`` passes ``_owned_root`` again. When the run root
    cannot be proved (missing, different or unreadable marker, link, other identity), nothing is removed:
    the folder, its files and its registration stay, and ``exc`` remains the error that is raised. One whose
    marker could not be made is never touched: it stays for the cleanup of its positively owned run root.
    Either way a note on ``exc`` says what was left.
    """
    key = _owned_key(area_root)
    if not registered or key not in _AREAS:
        exc.add_note(f"the proof folder was left, unregistered, for the run root cleanup: {area_root}")
        return
    try:
        _owned_root(run_root)
    except ProofAreaError as refused:
        exc.add_note(f"the proof folder was left, registered, because its run root is not proved to be "
                     f"this run's: {area_root}: {refused}")
        return
    _registration, identity, token = _AREAS[key]
    try:
        _dismantle(area_root, identity, token, "proof folder")
    except _GenerationLost as failed:
        _lose(key, str(failed))
        exc.add_note(f"the proof folder was left for the run root cleanup: {failed}")
    except ProofAreaError as failed:
        exc.add_note(f"the proof folder was left for the run root cleanup: {failed}")
    else:
        _AREAS.pop(key, None)

def export_tree(run_root: object, worktree: object, label: str) -> ProofArea:
    """Copy the stripped disk content of ``worktree`` to ``<run_root>/<label>/tree``.

    Also creates ``scratch/`` (tmp, home, cache, hyp, pyc), ``private/``, the zone
    Sentinels and ``tree/.rr-canary``, and takes the tree digest. The label folder first gets its
    private generation marker (directly under it, outside ``tree/``, ``scratch/`` and ``zone/``) and
    is registered only then; the returned ``ProofArea`` may remove it. Raises ``ProofAreaError`` for a
    bad label, a run root that is not an active root of this run (positive generation evidence is
    required), an existing label folder, a run root that overlaps the worktree, an existing
    ``.rr-canary`` in the worktree, and a link, reparse point or special file in the worktree. After a
    refusal a registered label folder is removed through its marker, but only while the run root is still
    proved to be this run's (otherwise the folder and its registration stay); one whose marker could not be
    made is left, unregistered, for the cleanup of the run root, and the error carries a note.
    """
    _check_label(label)
    root = _owned_root(run_root)
    source = Path(os.fspath(worktree))  # type: ignore[call-overload]
    sst = _lstat_checked(source, "worktree")
    if _is_link(sst) or not stat.S_ISDIR(sst.st_mode):
        raise ProofAreaError(f"export refused, worktree is not a plain folder: {source}")
    if _overlaps(root, source):
        raise ProofAreaError(f"run root and worktree overlap: {root} / {source}")

    area_root = root / label
    try:
        area_root.mkdir()
    except FileExistsError as exc:
        raise ProofAreaError(f"proof folder exists: {area_root}") from exc
    except OSError as exc:
        raise ProofAreaError(f"cannot make proof folder: {area_root}: {type(exc).__name__}") from exc
    registered = False
    try:
        identity, token = _establish(area_root, "proof folder")
        registration = next(_REGISTRATIONS)
        _AREAS[_owned_key(area_root)] = (registration, identity, token)
        registered = True
        tree = area_root / "tree"
        scratch = area_root / "scratch"
        private = area_root / "private"
        _copy_tree(source, tree, top=True)
        for name in SCRATCH_DIRS:
            (scratch / name).mkdir(parents=True)
        private.mkdir()
        judge = area_root / JUDGE_DIR
        judge.mkdir()
        _create_new(judge / JUDGE_PLUGIN_NAME, _JUDGE_SOURCE.read_bytes())
        _create_new(judge / JUDGE_BOOT_NAME, _BOOT_SOURCE.read_bytes())
        canary = tree / CANARY_NAME
        _create_new(canary, _SENTINEL_TEXT.format(name=CANARY_NAME).encode("utf-8"))
        zone_digests = write_zone(root)
        area = ProofArea(
            run_root=root, label=label, zone=_zone_path(root), root=area_root, tree=tree,
            scratch=scratch, private=private, junit=scratch / "junit.xml", canary=canary,
            canary_digest=digest_file(canary), tree_digest=tree_digest(tree),
            zone_digests=zone_digests, root_identity=identity, registration=registration, judge=judge)
        return area
    except ProofAreaError as exc:
        _discard(root, area_root, registered, exc)
        raise
    except OSError as exc:
        error = ProofAreaError(f"export failed: {type(exc).__name__}: {exc}")
        _discard(root, area_root, registered, error)
        raise error from exc
    except BaseException as exc:
        _discard(root, area_root, registered, exc)
        raise
