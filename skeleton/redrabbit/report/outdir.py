"""The Out_Folder: the checks before any write, the write itself, and the ``--check`` compare.

Every path that this module writes or deletes is ``<resolved Out_Folder>/<name>`` where ``name``
is a flat Site file name that passed ``NAME_RE`` (an immediate child of the folder). The names
of a fresh ``SiteFiles`` and of a previous manifest are both validated against ``NAME_RE``
before any path is joined, checked, written or deleted. Nothing is created, written or deleted
by ``check_out_folder``, ``preflight`` or ``compare_site``.

What the run observed, and what it owns
---------------------------------------

``check_out_folder`` pins the identity (``st_dev`` and ``st_ino`` from ``os.lstat``) of the
Out_Folder, or of its nearest existing parent folder when the Out_Folder does not exist yet. It
reads the previous manifest once, through a no-follow handle, and validates exactly those bytes.

``preflight`` returns the prepared state. It holds, for every target that the run may write or
delete and for ``rr-site.json``, one observation (``Seen``): the target was absent, or it was
one regular file with a nonzero identity, a size and a sha256 of its bytes. A name in the
previous manifest is where ownership starts; it never allows a later overwrite of a changed
object. Whatever a listed file was before the preflight (edited, or missing) is the reference of
the run. A manifest that no longer is what ``check_out_folder`` read is refused, not adopted.
``write_site`` accepts only a prepared state and never observes the folder afresh to adopt it.

Before every overwrite, every stale delete, every manifest replacement, every rollback delete and
every retry, the run reads the folder again (pinned identity, no link, same resolved path) and
reads the target again: an object other than the observed one stops the run, whatever its bytes.
A target that was absent may be created only while it is still absent. A run that changes a
target updates its own observation only after it checked its own change.

How a file is written
---------------------

The shared ``outfiles.write_text_file`` writes its bytes to a temporary file and only then calls
``os.replace``; checking a target before that call proves nothing about the replace. This module
uses ``write_text_file`` only to prepare a uniquely named staging file of its own in the
Out_Folder. Then it observes the staging file, observes the target, checks the folder, and makes
the final ``os.replace(staging, target)`` itself, so the last check is as close to the system call
as Python allows. A staging file that is not the one this run made is never deleted.

Rollback
--------

When a write or delete fails, the run takes back the files that it created: names that were
absent at the preflight. A file is deleted only when it is still the file that this run wrote:
the same identity, size and digest, read through a no-follow handle and checked again after the
read. Ownership for rollback is kept apart from the names that a manifest lists. A file that was
replaced or edited, or that cannot be read safely, is left and reported in ``left_new`` when its
presence is known. An entry whose presence cannot be established is reported in ``uncertain``;
a staging file that is not this run's any more is never deleted.

What cannot be guaranteed
-------------------------

Between the last check of a step and its system call (the final ``os.replace``, or ``os.unlink``)
another process that can write to the parent folder could still swap the Out_Folder or a target.
Python's portable file API has no rename or delete relative to an open folder handle on Windows
(``dir_fd`` is POSIX only), and no compare-and-replace on any platform, so that window of one
system call stays open. The checks narrow it, the run stops at the next check, and a file that
such a swap redirected is reported and never deleted afterwards. This is not an atomic guarantee.
A run that is killed rather than failing takes nothing back: the next run refuses its new files
as foreign until a person removes them.

A refusal raises ``InputError`` (the command exits with code 2). A failed write raises
``WriteError`` (exit code 1) that names the file and says what the run wrote, removed and took
back.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import BinaryIO, Mapping

from redrabbit.inputs import InputError
from redrabbit.outfiles import write_bytes_file, write_text_file
from redrabbit.report.plan import SiteFiles
from redrabbit.report.sources import work_tree_root

MANIFEST_NAME = "rr-site.json"
MANIFEST_FORMAT = "rr-site/1"
SITE_FOLDER = "docs"
REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: a junction or any other reparse point
STAGE_PREFIX = ".rr-stage-"  # the staging files of one run; never a Site name

# The flat file names that a run generates (Requirement 4.1). ``fullmatch`` only.
NAME_RE = re.compile(
    r"(?:index|how|spot|line|guard|cachetools|drill)\.html|rr\.css|favicon\.svg|rr-site\.json|\.nojekyll|(?:map|harden|guard)-[1-9][0-9]*\.html"
)
_SHA_RE = re.compile(r"[0-9a-f]{64}")
# The repository's existing public documentation stays unowned by the builder.
# An edit, another name, or an unsafe object remains an extra file.
_PUBLIC_COMPANIONS = {
    "CONTAINMENT.md": "d10ede952045f99a320f43d2c537a472abf8328be612237f8fac68eb2683c258",
}

ATTEMPTS = 3  # tries of one write or delete when the OS says "permission denied" (a busy file)
RETRY_SECONDS = 0.1
READ_LIMIT = 256 * 1024 * 1024  # a managed file larger than this is not read: no ownership
_CHUNK = 64 * 1024


def _pause(seconds: float) -> None:
    time.sleep(seconds)


class WriteError(OSError):
    """A write or delete failed, or the Out_Folder or a target changed under the run.

    ``name`` is the file. ``written`` holds the files this run replaced and left as it wrote
    them (outputs that existed at the preflight), ``removed`` the stale files it deleted,
    ``rolled_back`` the new files it created and took back, ``left_new`` the entries known to
    remain but not taken back, and ``uncertain`` the entries whose presence could not be checked.
    A later run may refuse remaining new files as foreign until they are inspected.
    """

    def __init__(
        self,
        name: str,
        written: list[str],
        removed: list[str],
        cause: BaseException | str,
        rolled_back: list[str] | tuple[str, ...] = (),
        left_new: list[str] | tuple[str, ...] = (),
        uncertain: list[str] | tuple[str, ...] = (),
    ) -> None:
        message = f"cannot write {name}: {cause}"
        if uncertain:
            message += f"; cannot determine whether these entries remain: {', '.join(uncertain)}; inspect the Out_Folder"
        super().__init__(message)
        self.name = name
        self.written = list(written)
        self.removed = list(removed)
        self.rolled_back = list(rolled_back)
        self.left_new = list(left_new)
        self.uncertain = list(uncertain)


class WriteReport(list):
    """The names written in this run, in write order (the manifest is last); ``removed`` is the stale files."""

    def __init__(self) -> None:
        super().__init__()
        self.removed: list[str] = []


# ---------------------------------------------------------------------------
# Observations
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Seen:
    """What the run saw at one path: nothing, or one regular file read without following a link.

    ``identity`` is ``(st_dev, st_ino)``, both nonzero. ``digest`` is the sha256 of the bytes that
    were read through the opened handle. Two observations are equal only for the same object with
    the same size and the same bytes, so an inode that was replaced by a file with the same bytes,
    and an edit in place that kept the identity and the length, both differ.
    """

    present: bool
    identity: tuple[int, int] = (0, 0)
    size: int = 0
    digest: str = ""


ABSENT = Seen(False)


class _Uncertain(Exception):
    """A path whose state cannot be established safely: no ownership, no destructive action."""


def _identity(st: os.stat_result) -> tuple[int, int]:
    return (getattr(st, "st_dev", 0), getattr(st, "st_ino", 0))


def _plain(st: os.stat_result, what: str) -> None:
    """Raise ``_Uncertain`` unless ``st`` is a regular file with a known identity and no link."""
    if stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT):
        raise _Uncertain(f"{what} is a symbolic link or a reparse point")
    if not stat.S_ISREG(st.st_mode):
        raise _Uncertain(f"{what} is not a regular file")
    dev, ino = _identity(st)
    if not dev or not ino:
        raise _Uncertain(f"{what} has no usable identity")


def _open_nofollow(path: Path) -> BinaryIO:
    """Open ``path`` for reading as the object it names, never through a link.

    Linux: ``O_RDONLY | O_NOFOLLOW | O_NONBLOCK`` (so that a FIFO cannot block the open). The
    caller checks ``fstat`` before it reads a byte. Windows has no ``O_NOFOLLOW``: ``CreateFileW``
    opens with ``FILE_FLAG_OPEN_REPARSE_POINT``, so a link or junction is opened as itself and
    refused by its attributes, and with all three share modes so that a rename or delete by
    someone else is not blocked by this read. The handle becomes a descriptor through
    ``msvcrt.open_osfhandle``, which owns it from then on.
    """
    if sys.platform != "win32":
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(path, flags)
        try:
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    generic_read, share_all, open_existing = 0x80000000, 0x1 | 0x2 | 0x4, 3
    open_reparse_point, backup_semantics = 0x00200000, 0x02000000
    invalid = ctypes.c_void_p(-1).value
    handle = kernel32.CreateFileW(
        str(path), generic_read, share_all, None, open_existing, open_reparse_point | backup_semantics, None
    )  # lpSecurityAttributes is NULL: the handle is not inheritable
    if handle is None or handle == invalid:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | getattr(os, "O_NOINHERIT", 0))
    except BaseException:
        kernel32.CloseHandle(handle)  # the descriptor was not made, so the handle is still ours
        raise
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)  # the descriptor owns the handle now
        raise


def _hash(handle: BinaryIO, size: int, keep: bool) -> tuple["hashlib._Hash", list[bytes]]:
    """The sha256 of the next ``size`` bytes of ``handle``, and the chunks when ``keep``."""
    digest = hashlib.sha256()
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = handle.read(min(_CHUNK, remaining))
        if not chunk:
            raise _Uncertain("it is shorter than it was observed")
        remaining -= len(chunk)
        digest.update(chunk)
        if keep:
            chunks.append(chunk)
    return digest, chunks

def _observe(path: Path, *, keep: bool = False) -> tuple[Seen, bytes | None]:
    """The state of ``path``: ``ABSENT``, or the identity, size and digest of the regular file.

    Nothing is read from a link, a reparse point or a non-regular file, or from an object whose
    identity differs from the one the path showed. The object is opened without following a
    link, checked with ``fstat``, read up to its observed size through that handle, and checked
    again (the handle and the path) after the read. ``keep`` also returns the bytes. Raises
    ``_Uncertain`` when anything is unknown or changed; a missing path is ``ABSENT``.
    """
    try:
        before = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return ABSENT, None
    except OSError as exc:
        raise _Uncertain(f"cannot be examined: {exc.strerror or exc}") from exc
    _plain(before, "it")
    if before.st_size > READ_LIMIT:
        raise _Uncertain("it is too large to be read")
    try:
        handle = _open_nofollow(path)
    except OSError as exc:
        raise _Uncertain(f"cannot be opened: {exc.strerror or exc}") from exc
    try:
        with handle:
            opened = os.fstat(handle.fileno())
            _plain(opened, "the opened object")
            if _identity(opened) != _identity(before) or opened.st_size != before.st_size:
                raise _Uncertain("it changed while it was opened")
            digest, chunks = _hash(handle, opened.st_size, keep)
            if handle.read(1):
                raise _Uncertain("it grew while it was read")
            # A second pass through the same handle: a modification time does not always move for
            # a quick edit, so two passes that must agree narrow the window of an edit in place.
            handle.seek(0)
            if _hash(handle, opened.st_size, False)[0].digest() != digest.digest():
                raise _Uncertain("its bytes changed while they were read")
            closed = os.fstat(handle.fileno())
    except OSError as exc:
        raise _Uncertain(f"cannot be read: {exc.strerror or exc}") from exc
    try:
        after = os.lstat(path)
    except OSError as exc:
        raise _Uncertain(f"it changed while it was read: {exc.strerror or exc}") from exc
    _plain(after, "it")
    marks = {(_identity(st), st.st_size, st.st_mtime_ns) for st in (opened, closed, after)}
    if len(marks) != 1:
        raise _Uncertain("it changed while it was read")
    return Seen(True, _identity(opened), opened.st_size, digest.hexdigest()), (b"".join(chunks) if keep else None)


def _seen(path: Path) -> Seen:
    return _observe(path)[0]


@dataclass(frozen=True)
class OutFolderState:
    out: Path  # the resolved Out_Folder
    root: Path | None  # the working tree that holds it, if any
    previous: frozenset[str]  # names of the validated previous manifest
    has_manifest: bool  # a previous manifest was there and was validated
    given: Path  # the --out path as given, made absolute (no link resolved)
    anchor: Path  # the Out_Folder when it exists, else its nearest existing parent folder
    anchor_id: tuple[int, int]  # (st_dev, st_ino) of the anchor at the check, read with os.lstat
    manifest_seen: Seen = ABSENT  # the manifest whose bytes established ``previous``
    planned: Mapping[str, Seen] | None = None  # set by ``preflight``: what each target was then


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _lstat(path: Path) -> os.stat_result | None:
    """``os.lstat`` of ``path``; None when it (or a parent) is missing. Never follows a link."""
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        raise InputError(f"cannot read {path.name!r}: {exc.strerror or exc}") from exc


def is_link(st: os.stat_result) -> bool:
    """A symbolic link or a Windows reparse point (a junction)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def _same(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def _refuse_link(name: str) -> InputError:
    return InputError(f"{name!r} is a symbolic link or a reparse point; the report never writes through one")


def check_site_names(files: SiteFiles, *, need_manifest: bool = False) -> None:
    """Refuse a ``SiteFiles`` that holds a name a report run does not generate (``NAME_RE``).

    This runs before any path is joined, so a name with a separator, ``..``, a drive or UNC
    form, or any other name cannot reach the disk.
    """
    for name in files.files:
        if NAME_RE.fullmatch(name) is None:
            raise InputError(f"the site holds {name!r}, which is not a file name that a report run generates")
    if need_manifest and MANIFEST_NAME not in files.files:
        raise InputError(f"the site holds no {MANIFEST_NAME}, so its files could not be listed")


def _folder_problem(folder: Path, pinned: tuple[int, int], what: str) -> str | None:
    """Why ``folder`` is no longer the folder that was checked, or None when it still is."""
    try:
        st = os.lstat(folder)
    except OSError as exc:
        return f"the {what} cannot be read any more: {exc.strerror or exc}"
    if is_link(st) or not stat.S_ISDIR(st.st_mode):
        return f"the {what} is no longer a plain folder (it is a link, a reparse point or a file)"
    if _identity(st) != pinned:
        return f"the {what} was replaced by another folder after it was checked"
    if not _same(os.path.realpath(folder), folder):
        return f"the path of the {what} now leads to another place"
    return None


# ---------------------------------------------------------------------------
# The previous manifest
# ---------------------------------------------------------------------------


def _manifest_error(detail: str) -> InputError:
    return InputError(f"{MANIFEST_NAME}: {detail}")


def validate_manifest(raw: bytes, out: Path) -> frozenset[str]:
    """The names that a previous ``rr-site.json`` lists, after a strict check. Raises ``InputError``.

    The schema is exact: ``format``, ``files`` and ``sources`` and nothing else. Each listed name
    is one of the generated flat names, appears once, holds no separator, ``..``, drive or UNC
    form (the pattern allows none of them), is not a link, and resolves to an immediate child of
    the resolved Out_Folder.
    """
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise _manifest_error(f"cannot be read as UTF-8 JSON ({exc.__class__.__name__})") from exc
    if not isinstance(data, dict) or set(data) != {"files", "format", "sources"}:
        raise _manifest_error('must be an object with exactly the keys "files", "format" and "sources"')
    if data["format"] != MANIFEST_FORMAT:
        raise _manifest_error(f'"format" must be {MANIFEST_FORMAT!r}')
    files, sources = data["files"], data["sources"]
    if not isinstance(files, list) or not isinstance(sources, list):
        raise _manifest_error('"files" and "sources" must be lists')
    for source in sources:
        if (
            not isinstance(source, dict)
            or set(source) != {"kind", "location", "run_id", "sha256"}
            or not all(isinstance(v, str) for v in source.values())
        ):
            raise _manifest_error('each entry of "sources" must hold the string keys kind, location, run_id, sha256')
    names: list[str] = []
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {"bytes", "name", "sha256"}:
            raise _manifest_error('each entry of "files" must hold exactly bytes, name and sha256')
        size, name, digest = entry["bytes"], entry["name"], entry["sha256"]
        if not isinstance(name, str):
            raise _manifest_error('a "name" must be text')
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise _manifest_error(f"the entry {name!r} must hold a whole number of bytes")
        if not isinstance(digest, str) or _SHA_RE.fullmatch(digest) is None:
            raise _manifest_error(f"the entry {name!r} must hold a lower-case hexadecimal sha256")
        names.append(name)
    for name in names:
        if NAME_RE.fullmatch(name) is None:
            raise _manifest_error(f"lists {name!r}, which is not a file name that a report run generates")
    if len(set(names)) != len(names):
        raise _manifest_error("lists a file name twice")
    real_out = os.path.realpath(out)
    for name in names:
        target = out / name
        st = _lstat(target)
        if st is not None and is_link(st):
            raise _refuse_link(name)
        if not _same(os.path.realpath(target), os.path.join(real_out, name)):
            raise _manifest_error(f"lists {name!r}, which resolves outside the Out_Folder")
    return frozenset(names)


# ---------------------------------------------------------------------------
# Checks before a write
# ---------------------------------------------------------------------------


def check_out_folder(out: Path) -> OutFolderState:
    """Accept or refuse the Out_Folder, validate its previous manifest and pin its identity. Writes nothing.

    Accepts a folder outside every working tree, and ``<root>/docs`` inside one. Refuses every
    other folder inside a working tree, anything inside ``.git``, a path that is not a folder,
    and a folder that is a symbolic link or a Windows reparse point. The previous manifest is read
    once through a no-follow handle; the state keeps the observation of exactly those bytes.
    """
    raw = Path(out)
    st = _lstat(raw)
    if st is not None and is_link(st):
        raise _refuse_link(raw.name or str(raw))
    if st is not None and not stat.S_ISDIR(st.st_mode):
        raise InputError(f"--out {raw.name!r} exists and is not a folder")
    resolved = raw.resolve()
    anchor = resolved
    anchor_st = _lstat(anchor)
    while anchor_st is None and anchor.parent != anchor:
        anchor = anchor.parent
        anchor_st = _lstat(anchor)
    if anchor_st is None or is_link(anchor_st) or not stat.S_ISDIR(anchor_st.st_mode):
        where = anchor.name or str(anchor)
        raise InputError(f"--out {raw.name!r} lies below {where!r}, which is not a folder")
    root = work_tree_root(resolved)
    if root is not None:
        parts = resolved.relative_to(root).parts
        if any(_same(part, ".git") for part in parts):
            raise InputError(f"--out {raw.name!r} lies inside a .git folder of the working tree {root.name!r}")
        if len(parts) != 1 or not _same(parts[0], SITE_FOLDER):
            raise InputError(
                f"--out {raw.name!r} lies inside the working tree {root.name!r}; "
                f"the only folder that a run may write there is {SITE_FOLDER}/ ({root / SITE_FOLDER})"
            )
    previous: frozenset[str] = frozenset()
    manifest = resolved / MANIFEST_NAME
    manifest_seen = ABSENT
    mst = _lstat(manifest)
    if mst is not None:
        if is_link(mst):
            raise _refuse_link(MANIFEST_NAME)
        if not stat.S_ISREG(mst.st_mode):
            raise _manifest_error("is not a file")
        try:
            manifest_seen, data = _observe(manifest, keep=True)
        except _Uncertain as exc:
            raise _manifest_error(f"cannot be read safely: {exc}") from exc
        if not manifest_seen.present or data is None:
            raise _manifest_error("disappeared while it was read")
        previous = validate_manifest(data, resolved)
    return OutFolderState(
        out=resolved,
        root=root,
        previous=previous,
        has_manifest=mst is not None,
        given=Path(os.path.abspath(raw)),
        anchor=anchor,
        anchor_id=_identity(anchor_st),
        manifest_seen=manifest_seen,
    )


def preflight(state: OutFolderState, files: SiteFiles, *, check: bool = False) -> OutFolderState:
    """Refuse before the first write, and return the prepared state that ``write_site`` needs.

    Refuses a bad name, a link, a folder or a foreign file in the way. A target is a name of the
    new Site, a name of the previous manifest (a stale file to delete) and the manifest. A name of
    the new Site that exists and that the previous manifest does not list is a foreign file in
    the way. The prepared state holds an observation of each target (see ``Seen``): the reference
    of the run, whatever a listed file was before. The manifest must still be the one that
    ``check_out_folder`` read; a changed manifest is refused, not adopted.

    With ``check`` (``--check``, which writes nothing) only a bad name and a link refuse; a folder
    or a foreign file at a Site name is a difference that ``compare_site`` reports, and ``state``
    is returned unchanged.
    """
    check_site_names(files)
    names = set(files.files)
    targets = sorted(names | state.previous | {MANIFEST_NAME})
    for name in targets:
        path = state.out / name
        st = _lstat(path)
        if st is None:
            continue
        if is_link(st):
            raise _refuse_link(name)
        if check:
            continue
        if stat.S_ISDIR(st.st_mode):
            raise InputError(f"{name!r} is a folder where the report would write a file")
        if name in names and name != MANIFEST_NAME and name not in state.previous:
            raise InputError(
                f"{name!r} already exists in the Out_Folder and the previous {MANIFEST_NAME} does not list it; "
                "it is not a file of this report, so nothing was written"
            )
        if name == MANIFEST_NAME and not state.has_manifest:
            raise InputError(f"{MANIFEST_NAME} appeared in the Out_Folder after it was checked; nothing was written")
    if check:
        return state
    planned: dict[str, Seen] = {}
    for name in targets:
        try:
            planned[name] = _seen(state.out / name)
        except _Uncertain as exc:
            raise InputError(f"{name!r} cannot be examined safely, so nothing was written: {exc}") from exc
        listed = name in state.previous or name == MANIFEST_NAME
        if planned[name].present and not listed:
            raise InputError(f"{name!r} appeared in the Out_Folder after it was checked; nothing was written")
    if planned[MANIFEST_NAME] != state.manifest_seen:
        raise InputError(
            f"{MANIFEST_NAME} changed after it was read; it is not the manifest that was validated, "
            "so nothing was written"
        )
    return dataclasses.replace(state, planned=MappingProxyType(planned))


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------


@dataclass
class _Stage:
    path: Path
    seen: Seen  # what the staging file was when it was made


class _Writer:
    """One run of ``write_site``: the pinned folder, what each target was, what this run created."""

    def __init__(self, files: SiteFiles, state: OutFolderState, texts: dict[str, str]) -> None:
        assert state.planned is not None
        self.files = files
        self.state = state
        self.texts = texts
        self.base = state.out
        self.report = WriteReport()
        self.pinned: tuple[int, int] | None = state.anchor_id if _same(state.anchor, state.out) else None
        # What each target is expected to be: the preflight view, updated by this run's own changes.
        self.expected: dict[str, Seen] = dict(state.planned)
        # The files this run created (absent at the preflight): the only ones it may take back.
        self.created: dict[str, Seen] = {}
        self.stage: _Stage | None = None
        self._stage_left: list[str] = []
        self._unverified_stages: list[str] = []
        self._gone: list[str] = []
        self._uncertain: list[str] = []
        self._interrupt: KeyboardInterrupt | None = None
        self._taken_back: tuple[list[str], list[str]] | None = None

    # -- failure ------------------------------------------------------------

    def _folder_ok(self) -> bool:
        return self.pinned is not None and _folder_problem(self.base, self.pinned, "Out_Folder") is None

    def _path_present(self, path: Path) -> bool | None:
        try:
            if not self._folder_ok():
                return None
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except KeyboardInterrupt as exc:
            if self._interrupt is None:
                self._interrupt = exc
            return None
        except OSError:
            return None
        return True

    def _drop_stage(self) -> None:
        """Delete the staging file when it is still the one this run made; otherwise leave it."""
        stage, self.stage = self.stage, None
        if stage is None:
            return
        try:
            now = _seen(stage.path)
        except _Uncertain:
            self._stage_left.append(stage.path.name)
            return
        if not now.present:
            return
        if now != stage.seen or not self._folder_ok():
            self._stage_left.append(stage.path.name)  # replaced since: not ours to delete
            return
        try:
            os.unlink(stage.path)
        except OSError:
            self._stage_left.append(stage.path.name)

    def _rollback(self) -> tuple[list[str], list[str]]:
        """Take back the new files that this run created and still owns. Runs once."""
        if self._taken_back is not None:
            return self._taken_back
        stage = self.stage
        rolled: list[str] = []
        left: list[str] = []
        stage_done = False
        stages_added = False
        while True:
            try:
                if not stage_done:
                    try:
                        self._drop_stage()
                    except KeyboardInterrupt as exc:
                        if self._interrupt is None:
                            self._interrupt = exc
                        self.stage = None
                        if (stage is not None and stage.path.name not in self._stage_left
                                and self._path_present(stage.path) is not False):
                            self._stage_left.append(stage.path.name)
                    stage_done = True
                for name in sorted(self.created):
                    if name in rolled or name in left or name in self._gone:
                        continue
                    path = self.base / name
                    try:
                        if not self._folder_ok():  # the folder is read again before each delete
                            left.append(name)
                            continue
                        try:
                            now = _seen(path)
                        except _Uncertain:
                            left.append(name)  # unknown state: no ownership, no delete
                            continue
                        if not now.present:
                            self._gone.append(name)
                            continue  # someone removed it already
                        if now != self.created[name] or not self._folder_ok():
                            left.append(name)  # replaced or edited since this run wrote it
                            continue
                        try:
                            os.unlink(path)
                        except OSError:
                            left.append(name)
                            continue
                        rolled.append(name)
                    except KeyboardInterrupt as exc:
                        if self._interrupt is None:
                            self._interrupt = exc
                        if name not in rolled and name not in left:
                            if self._path_present(path) is False:
                                self._gone.append(name)
                            else:
                                left.append(name)
                if not stages_added:
                    left.extend(self._stage_left)
                    stages_added = True
                remaining: list[str] = []
                for name in dict.fromkeys(left):
                    present = self._path_present(self.base / name)
                    if present is not None and name in self._uncertain:
                        self._uncertain.remove(name)
                    if present is False:
                        if name in self.created:
                            self._gone.append(name)
                    elif present:
                        remaining.append(name)
                    elif name not in self._uncertain:
                        self._uncertain.append(name)
                self._taken_back = (rolled, remaining)
                return self._taken_back
            except KeyboardInterrupt as exc:
                if self._interrupt is None:
                    self._interrupt = exc

    def error(self, name: str, cause: BaseException | str, *, origin: BaseException | None = None) -> WriteError:
        while True:
            try:
                rolled, left = self._rollback()
                kept: list[str] = []
                uncertain = list(self._uncertain)
                for n in self.report:
                    if n in rolled or n in left or n in self._gone or n in uncertain:
                        continue
                    present = self._path_present(self.base / n)
                    if present:
                        kept.append(n)
                    elif present is None:
                        uncertain.append(n)
                report = WriteError(name, kept, self.report.removed, cause, rolled_back=rolled, left_new=left,
                                    uncertain=uncertain)
                break
            except KeyboardInterrupt as exc:
                if self._interrupt is None:
                    self._interrupt = exc
        if self._interrupt is not None:
            if origin is not None:
                report.__cause__ = origin
            for written in report.written:
                self._interrupt.add_note(f"left {written}, which this run replaced")
            for removed in report.removed:
                self._interrupt.add_note(f"removed the stale file {removed}")
            for rolled_name in report.rolled_back:
                self._interrupt.add_note(f"took back {rolled_name}, which this run had written")
            for left_name in report.left_new:
                if left_name in self._unverified_stages:
                    self._interrupt.add_note(f"found {left_name} matching a staging temporary name; inspect it before retrying")
                else:
                    self._interrupt.add_note(f"left {left_name}: it changed or could not be removed; inspect it before retrying")
            if report.uncertain:
                self._interrupt.add_note(f"cannot determine whether these entries remain: "
                                         f"{', '.join(report.uncertain)}; inspect the Out_Folder before retrying")
            raise self._interrupt from report
        return report

    # -- checks ---------------------------------------------------------------

    def check_folder(self, name: str) -> None:
        assert self.pinned is not None
        problem = _folder_problem(self.base, self.pinned, "Out_Folder")
        if problem is not None:
            raise self.error(name, problem)

    def verify_target(self, name: str) -> None:
        """The target must still be exactly what the run expects: no other object, no other bytes."""
        expected = self.expected[name]
        try:
            now = _seen(self.base / name)
        except _Uncertain as exc:
            raise self.error(name, f"its state cannot be established safely ({exc}); it was not touched", origin=exc) from exc
        if now == expected:
            return
        if not expected.present:
            raise self.error(name, "a file of that name appeared after the preflight; it is not a file of "
                                   "this report, so it was not overwritten")
        if not now.present:
            raise self.error(name, "it disappeared after the preflight; it was not recreated")
        raise self.error(name, "it is not the file that the preflight saw (another object or other bytes); "
                               "it was not touched")

    def verify_stage(self, name: str) -> None:
        assert self.stage is not None
        try:
            now = _seen(self.stage.path)
        except _Uncertain as exc:
            raise self.error(name, f"its staging file cannot be established safely ({exc})", origin=exc) from exc
        if now != self.stage.seen:
            raise self.error(name, "its staging file is not the file that this run made")

    # -- steps ------------------------------------------------------------------

    def open_folder(self) -> None:
        """Pin the Out_Folder: check it, or check its parent, create it and pin the new folder."""
        if self.pinned is not None:
            self.check_folder(self.base.name)
            return
        problem = _folder_problem(self.state.anchor, self.state.anchor_id, "parent folder of the Out_Folder")
        if problem is not None:
            raise WriteError(self.base.name, [], [], problem)
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            st = os.lstat(self.base)
        except OSError as exc:
            raise WriteError(self.base.name, [], [], exc.strerror or exc) from exc
        if is_link(st) or not stat.S_ISDIR(st.st_mode) or not _same(os.path.realpath(self.base), self.base):
            raise WriteError(self.base.name, [], [], "the new Out_Folder is not a plain folder at its checked path")
        self.pinned = _identity(st)

    def _prepare_stage(self, name: str) -> None:
        """Make this run's own staging file: the shared writer only prepares it, it never replaces a target."""
        stage_path: Path | None = None
        preparing = False
        failure: str | None = None
        cause: BaseException | None = None
        try:
            for _ in range(8):
                stage_path = self.base / f"{STAGE_PREFIX}{secrets.token_hex(8)}.tmp"
                try:
                    if _seen(stage_path).present:
                        continue  # that name is taken: not ours, pick another
                except _Uncertain:
                    continue
                break
            else:
                failure = "no free name for a staging file"
            if failure is None:
                assert stage_path is not None
                preparing = True
                try:
                    write_text_file(stage_path, self.texts[name])
                    seen = _seen(stage_path)
                    data = self.files.files[name]
                    if not seen.present or seen.size != len(data) or seen.digest != hashlib.sha256(data).hexdigest():
                        # Other bytes at the staging name are not this run's file: keep that object and name it.
                        self.stage = None
                        if seen.present:
                            self._stage_left.append(stage_path.name)
                        failure = "its staging file does not hold the bytes that were written"
                    else:
                        self.stage = _Stage(stage_path, seen)
                except PermissionError:
                    raise
                except OSError as exc:
                    failure, cause = str(exc.strerror or exc), exc
                except _Uncertain as exc:
                    self.stage = None
                    self._stage_left.append(stage_path.name)
                    failure, cause = f"its staging file cannot be established safely ({exc})", exc
        except KeyboardInterrupt as exc:
            if self._interrupt is None:
                first = exc
                trace = exc.__traceback__
                while trace is not None and trace.tb_frame.f_code is not write_bytes_file.__code__:
                    trace = trace.tb_next
                while trace is not None and isinstance(first.__context__, KeyboardInterrupt):
                    previous = first.__context__
                    earlier = previous.__traceback__
                    while earlier is not None and earlier.tb_frame is not trace.tb_frame:
                        earlier = earlier.tb_next
                    if earlier is None:
                        break
                    first = previous
                self._interrupt = first
            if preparing and stage_path is not None and self.stage is None:
                if stage_path.name in self._stage_left:
                    self._stage_left.remove(stage_path.name)
                present = self._path_present(stage_path)
                if present is None:
                    self._uncertain.append(stage_path.name)
                elif present:
                    self._stage_left.append(stage_path.name)
                pattern = stage_path.name + ".*.tmp"
                try:
                    if not self._folder_ok():
                        raise OSError("the Out_Folder cannot be verified")
                    prefix = os.path.normcase(stage_path.name + ".")
                    with os.scandir(self.base) as entries:
                        for entry in entries:
                            entry_name = os.path.normcase(entry.name)
                            if entry_name.startswith(prefix) and entry_name.endswith(".tmp"):
                                self._stage_left.append(entry.name)
                                self._unverified_stages.append(entry.name)
                except (OSError, KeyboardInterrupt):
                    self._uncertain.append(pattern)
            raise self.error(name, "interrupted while preparing its staging file")
        if failure is not None:
            raise self.error(name, failure, origin=cause) from cause

    def put(self, name: str) -> None:
        """Write one file: stage it, check target and stage, then replace; retry only a busy file."""
        path = self.base / name
        last: BaseException | None = None
        for attempt in range(ATTEMPTS):
            self.check_folder(name)
            if self.stage is None:
                try:
                    self._prepare_stage(name)
                except PermissionError as exc:  # a busy folder: try again a little later
                    last = exc
                    if attempt < ATTEMPTS - 1:
                        _pause(RETRY_SECONDS * (attempt + 1))
                    continue
                self.check_folder(name)
            # The last checks, right before the replace: the target, then the staging file.
            self.verify_target(name)
            self.verify_stage(name)
            self.check_folder(name)
            assert self.stage is not None
            try:
                os.replace(self.stage.path, path)
            except PermissionError as exc:  # a busy file: try again, after the checks above
                last = exc
                if attempt < ATTEMPTS - 1:
                    _pause(RETRY_SECONDS * (attempt + 1))
                continue
            except OSError as exc:
                raise self.error(name, exc.strerror or exc, origin=exc) from exc
            break
        else:
            raise self.error(name, last or "permission denied", origin=last) from last
        written, self.stage = self.stage.seen, None  # the staging file is the target now
        self.report.append(name)
        if not self.expected[name].present:
            self.created[name] = written  # created by this run: it may take it back
        self.check_folder(name)  # a swap of the folder during the replace stops the run here
        try:
            now = _seen(path)
        except _Uncertain as exc:
            raise self.error(name, f"it cannot be established safely after the write ({exc})", origin=exc) from exc
        if now != written:
            raise self.error(name, "it is not the file that this run wrote (it changed during the write)")
        self.expected[name] = now  # only now: after this run checked its own change

    def remove(self, name: str) -> None:
        """Delete one stale file of the previous manifest, only while it is still the file that was seen."""
        path = self.base / name
        last: BaseException | None = None
        for attempt in range(ATTEMPTS):
            self.check_folder(name)
            self.verify_target(name)
            if not self.expected[name].present:
                return  # absent at the preflight and still absent: nothing to delete
            self.check_folder(name)
            try:
                os.unlink(path)
            except FileNotFoundError:
                return  # gone between the check and the delete: not deleted by this run, not reported
            except PermissionError as exc:  # a busy file: try again, after the checks above
                last = exc
                if attempt < ATTEMPTS - 1:
                    _pause(RETRY_SECONDS * (attempt + 1))
                continue
            except OSError as exc:
                raise self.error(name, exc.strerror or exc, origin=exc) from exc
            self.report.removed.append(name)
            self.expected[name] = ABSENT
            return
        raise self.error(name, last or "permission denied", origin=last) from last


def write_site(out: Path, files: SiteFiles, state: OutFolderState) -> WriteReport:
    """Write the Site into the Out_Folder and return the names written, the manifest last.

    ``state`` must be the state that ``preflight`` returned for this ``files``; the run keeps its
    observations and never adopts a change by looking again. Every file goes through a staging
    file of this run (``outfiles.write_text_file``) and a final ``os.replace`` that follows the
    checks of the target. The stale files of the previous manifest are deleted after the new files
    and before the manifest, so a run that fails leaves the old manifest, which still lists every
    output it had. A run that fails takes back the new files it created and still owns, so nothing
    of it stands in the way of the next run.
    """
    check_site_names(files, need_manifest=True)
    if state.planned is None:
        raise ValueError("the OutFolderState was not prepared by preflight(); the write needs its observations")
    texts: dict[str, str] = {}
    for name, data in files.files.items():
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InputError(f"{name!r} is not UTF-8 text") from exc
        if "\r" in text:
            raise InputError(f"{name!r} holds a carriage return")
        texts[name] = text
    if not _same(os.path.abspath(out), state.given):
        raise ValueError("the OutFolderState does not belong to this Out_Folder")
    stale = sorted(state.previous - set(files.files))
    missing = [n for n in [*files.files, *stale, MANIFEST_NAME] if n not in state.planned]
    if missing:
        raise ValueError(f"the OutFolderState was prepared for other files: {missing[0]!r} has no observation")
    writer = _Writer(files, state, texts)
    writer.open_folder()
    name = MANIFEST_NAME
    try:
        for name in sorted(n for n in files.files if n != MANIFEST_NAME):
            writer.put(name)
        for name in stale:
            writer.remove(name)
        name = MANIFEST_NAME
        writer.put(name)
    except WriteError:
        raise
    except KeyboardInterrupt as exc:
        if exc is writer._interrupt and isinstance(exc.__cause__, WriteError):
            raise
        if writer._interrupt is None:
            writer._interrupt = exc
        raise writer.error(name, "interrupted while writing the site")
    except BaseException:
        writer._rollback()
        raise
    return writer.report


# ---------------------------------------------------------------------------
# --check
# ---------------------------------------------------------------------------


def compare_site(out: Path, files: SiteFiles) -> list[str]:
    """Differences between the Out_Folder and ``files``, as ``differs: x``, ``missing: x``, ``extra: x``.

    Only the exact public companion document may coexist outside the generated Site. Any
    other unowned file is extra. Nothing is written and no link is followed: a link or a
    folder at a Site name differs. Sorted by file name.
    """
    check_site_names(files)
    base = Path(out)
    found: list[tuple[str, str]] = []
    for name, data in files.files.items():
        path = base / name
        st = _lstat(path)
        if st is None:
            found.append((name, "missing"))
        elif is_link(st) or not stat.S_ISREG(st.st_mode) or st.st_size != len(data):
            found.append((name, "differs"))
        else:
            try:
                with _open_nofollow(path) as handle:
                    _plain(os.fstat(handle.fileno()), "the open site file")
                    same = handle.read(len(data) + 1) == data
            except (OSError, _Uncertain):
                same = False
            if not same:
                found.append((name, "differs"))
    try:
        entries = sorted(p.name for p in base.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        entries = []
    except OSError as exc:
        raise InputError(f"cannot list the Out_Folder: {exc.strerror or exc}") from exc
    for name in entries:
        if name in files.files:
            continue
        if name in _PUBLIC_COMPANIONS:
            try:
                companion, _ = _observe(base / name)
            except _Uncertain:
                companion = ABSENT
            if companion.present and companion.digest == _PUBLIC_COMPANIONS[name]:
                continue
        found.append((name, "extra"))
    return [f"{kind}: {name}" for name, kind in sorted(found)]
