"""Windows half of the proof isolation (Requirement 22; design "Mechanism", Windows 11).

Standard library only, and nothing of ``redrabbit``: ``isolate_launcher.py`` loads this file by path. It
imports on every platform. Every effect on the system goes through one object, the *OS layer*
(``NativeLayer`` is the real one), so the logic (the grant list, the journal, the sweep and the
cleanup in ``finally``) is tested with a fake layer and never touches the host's ACLs or profiles.

One run does this, in the launcher (an ordinary child of ``procguard``'s Job Object, so the job still
owns the whole tree):

1. Sweep the grant journal: every grant of an earlier run whose launcher is gone is removed, and so is
   its profile.
2. Create a per-run AppContainer profile ``redrabbit-proof-<run id>`` (a fresh package SID, no
   capability: no network, and no ``ALL APPLICATION PACKAGES`` write).
3. Grant that SID read and execute on the tree, the judge folder and what the interpreter needs of every
   root that ``ALL APPLICATION PACKAGES`` cannot read already (``grant_list``: the outermost roots only,
   and none of the base site-packages that a venv does not read), and modify on the scratch. Each grant is
   written to the journal **before** the ACE is applied (through a held handle, never by pathname), with the identity
   of the object behind that handle (volume serial number and file index, read on the handle itself), so a crash
   between the two is still swept and cleanup acts on that object only. A listed
   folder that holds a reparse point makes the run ``Unavailable``, and a protected entry is not granted, so
   no grant reaches more than the old inheritable grants did (Requirement 23.11).
4. ``CreateProcessW`` with ``PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES``, suspended, into a Job Object of
   the launcher (``TreeJob``, nested in ``procguard``'s job; the child inherits the three standard handles),
   resume, wait, take its exit code. The run is journalled ``assigning`` before the child is created and stays so
   until the job took the child or its exit was seen through its own handle.
5. In ``finally``: kill the whole tree of the command (``kill_tree``), remove every grant and the profile,
   check each removed path, and mark the journal. A tree that does not end keeps its grants in the journal,
   marked compromised, and nothing is revoked while it may still run (Requirement 23.13).

The journal is locked for every update and replaced atomically; a journal that cannot be read is an error,
never an empty journal (Requirement 23.12). Every DACL change also holds one lock shared by every journal and every
run (``DaclLock``, a named mutex of the session): two runs whose journals live in different TEMP folders can still
share an interpreter root. Every failure text is fixed text with counts (``fixed_text``).

When ``procguard`` kills the launcher itself (a timeout), step 5 does not run; the gate then does it from
the journal (``isolation._BoundaryIsolation.release_grants``, Requirement 23.7).

An AppContainer token must pass the access check as the user *and* as the package SID, so an object
whose ACL does not name that SID (the Repo, the user profile, OneDrive, the Planter_Out, the Out_Folder,
the gate's process object) cannot be opened. That is how Requirement 22.12 holds on Windows: the gate
is an ordinary medium-integrity process whose security descriptor names the user, SYSTEM and the
administrators and not the package SID, so the sandboxed process cannot ``OpenProcess`` it (no trace,
no memory read, no ``TerminateProcess`` and no signal). The real mechanism is only run by the
owner-present platform test (``RR_NATIVE_WINDOWS_ISOLATION=1``).

No new binary and no administrator right. A blocked profile or a missing right to change an ACL is
``Unavailable``.
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
import re
import stat
import struct
import sys
import threading
import time

PROFILE_PREFIX = "redrabbit-proof-"
JOURNAL_VERSION = 2  # 1: no job record; its entries are legacy and are kept until something else shows them safe
LEGACY_JOURNAL_VERSIONS = (1,)
SPLIT_ROOTS = False  # True: explicit child grants around a left-out folder (off until inheritance is secured through the mutation)
_RUN_ID = re.compile(r"[a-z0-9]{1,32}\Z")
RIGHTS_READ = "(OI)(CI)(RX)"
RIGHTS_SELF = "(RX)"  # the object itself, no inheritance: nothing below it is rewritten (Requirement 23.10)
RIGHTS_MODIFY = "(OI)(CI)(M)"
MAX_GRANTS = 4096
TREE_KILL_WAIT_SECONDS = 10.0
LOCK_WAIT_SECONDS = 30.0  # how long a journal update waits for the lock of another run (Requirement 23.12)
DACL_LOCK_NAME = "Global\\RedRabbit-proof-dacl"  # one named mutex for every DACL change of every session on this machine
DACL_LOCK_WAIT_SECONDS = 30.0  # how long a DACL change waits for another run's (then: no grant, the entry is kept)
REPLACE_WAIT_SECONDS = 5.0  # how long the atomic replace of the journal retries a sharing violation (Windows)
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003  # a junction or a mount point
REPARSE_TAG_NAME_SURROGATE = 0x20000000  # the tag bit of a reparse point that names another object (a link)
FILE_READ_ATTRIBUTES = 0x80
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
IO_REPARSE_TAG_SYMLINK = 0xA000000C
SE_DACL_PROTECTED = 0x1000
ALL_APP_PACKAGES = "S-1-15-2-1"
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESTDHANDLES = 0x00000100
ERROR_ALREADY_EXISTS_HRESULT = 0x800700B7
STD_HANDLES = (-10, -11, -12)  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE


class Unavailable(Exception):
    """The mechanism cannot be set up on this machine (blocked profile, missing ACL right)."""


class JournalError(Unavailable):
    """The grant journal cannot be read, is not a journal, is locked too long or cannot be written."""


class DaclLockError(JournalError):
    """The DACL lock (``DaclLock``) was not taken in time or cannot be taken: every caller that fails closed on a
    locked journal fails closed on this as well."""


# Every failure text of this module (Requirement 23.15): fixed words and counts, never a path, a base name or
# the text of an exception. ``{n}`` and ``{total}`` are counts, ``{kind}`` one word of ``_KINDS``.
T_PROFILE = "AppContainer profile refused: {kind}"
T_GRANT = "cannot grant the package SID ({n} of {total} granted)"
T_LIST = "cannot list a folder of the interpreter"
T_STATE = "cannot read the state of an entry of the interpreter"
T_LINK = "a folder of the interpreter holds a link"
T_TOO_MANY = "the interpreter would need more than {n} grants"
T_JOURNAL_READ = "the grant journal cannot be read"
T_JOURNAL_INVALID = "the grant journal is not valid"
T_JOURNAL_LOCKED = "the grant journal is locked by another run"
T_JOURNAL_LOCK = "the grant journal cannot be locked"
T_JOURNAL_WRITE = "the grant journal cannot be written"
T_REVOKE = "{n} grants could not be removed"
T_DELETE = "the profile could not be deleted"
T_STILL = "{n} removed grants still name the package SID or could not be checked"
T_TREE = "the process tree of the command did not end; {n} grants are kept"
T_LAUNCHER = "the launcher failed"
T_REOPEN = "the grant journal holds this run for another owner"
T_CHANGED = "an entry of the interpreter changed after it was checked"
T_SANDBOX = "the sandbox could not be set up"
T_SPLIT = "the interpreter needs grants below a root that cannot be granted by inheritance"
T_OBJECT = "{n} granted objects could not be verified by identity; their grants are kept"
T_PENDING = "the child of the command was not confirmed to have joined its job or ended; {n} grants are kept"
T_DACL_LOCKED = "the DACL lock is held by another run"
T_DACL_LOCK = "the DACL lock cannot be taken"
_KINDS = ("PermissionError", "OSError", "error")
_TEMPLATES = (T_PROFILE, T_GRANT, T_LIST, T_STATE, T_LINK, T_TOO_MANY, T_JOURNAL_READ, T_JOURNAL_INVALID,
              T_JOURNAL_LOCKED, T_JOURNAL_LOCK, T_JOURNAL_WRITE, T_REVOKE, T_DELETE, T_STILL, T_TREE, T_LAUNCHER,
              T_REOPEN, T_CHANGED, T_SANDBOX, T_SPLIT, T_OBJECT, T_PENDING, T_DACL_LOCKED, T_DACL_LOCK)
_FIXED = tuple(re.compile(re.escape(t).replace(r"\{n\}", "[0-9]{1,9}").replace(r"\{total\}", "[0-9]{1,9}")
                          .replace(r"\{kind\}", "(?:" + "|".join(_KINDS) + ")")) for t in _TEMPLATES)


def fixed_text(text: object) -> bool:
    """True when ``text`` is exactly one of the fixed failure texts of this module (with counts)."""
    return isinstance(text, str) and any(p.fullmatch(text) for p in _FIXED)


def _kind(exc: BaseException) -> str:
    return "PermissionError" if isinstance(exc, PermissionError) else "OSError" if isinstance(exc, OSError) else "error"


def profile_name(run_id: str) -> str:
    """The AppContainer name of one run. ``run_id`` is lowercase letters and digits only."""
    if not isinstance(run_id, str) or not _RUN_ID.match(run_id):
        raise ValueError("bad run id")
    return PROFILE_PREFIX + run_id


def _key(path: str) -> str:
    """A Windows path as a lexical, case-folded key (``ntpath`` on every platform: this is Windows logic)."""
    return ntpath.normcase(ntpath.normpath(path))


def _below(child: str, parent: str) -> bool:
    """True when the key ``child`` lies strictly inside the key ``parent``."""
    return child != parent and child.startswith(parent.rstrip("\\") + "\\")


def grant_list(plan: dict, layer, bind: dict | None = None) -> list[tuple[str, str]]:
    """``[(path, rights)]`` for one run: read and execute on what the interpreter needs (Requirement 23.10),
    the tree and the judge folder; modify on the scratch.

    An interpreter root that ``ALL APPLICATION PACKAGES`` can read already needs nothing. Of the others,
    a root inside another one gets no grant (the inheritable grant of the outer root covers it). A root
    that holds a left-out folder (``plan["interpreter_skip"]``: the base site-packages that a venv does
    not read) is split: the root and each folder on the way down get ``RIGHTS_SELF`` on themselves only,
    each file there ``RIGHTS_SELF``, each other folder ``RIGHTS_READ``, and the left-out folder nothing,
    so no grant walks it. A left-out folder that is a root or holds one is not left out.

    No widening (Requirement 23.11): the old list put an inheritable grant on every such root, and Windows
    hands an inheritable entry down only to objects whose ACL is not protected. So every entry of a listed
    folder is checked with ``layer.inspect`` first: a reparse point (a link, a junction, a mount point) makes
    the run ``Unavailable`` and is never granted, and a protected entry (inheritance disabled) gets no grant
    and is not listed, unless it is an interpreter root itself (the old list granted that one by name).

    Every interpreter root that is granted is inspected as well (``layer.inspect_root``): a root that is a
    link (a name surrogate: a symbolic link or a junction) makes the run ``Unavailable``, as it does for an entry
    of a listed folder, and a protected root is granted by name as trunk did. Whatever was inspected is written to
    ``bind`` (when given) as ``key -> (state, identity, is root)``, with the identity that ``layer.identity`` gave
    at that moment (the object and its ancestors). ``run_sandboxed`` checks each entry against it again just
    before the grant that names it (``commit_check``), so a grant never reaches an object other than the one that
    was checked, and the set of grants stays inside what trunk's inheritable grants on the roots reached.

    Pure apart from ``layer.app_packages_can_read``, ``layer.list_dir``, ``layer.inspect`` and ``layer.identity``.
    Never grants a path twice. Raises ``Unavailable`` for a folder that cannot be listed, an entry whose state
    cannot be read, a reparse point in a listed folder or at a root, or more than ``MAX_GRANTS`` grants.
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path: str, rights: str) -> None:
        key = _key(path)
        if key not in seen:
            seen.add(key)
            out.append((path, rights))
            if len(out) > MAX_GRANTS:
                raise Unavailable(T_TOO_MANY.format(n=MAX_GRANTS))

    need = [path for path in [*plan.get("interpreter_roots", ()), *plan.get("system_roots", ())]
            if not layer.app_packages_can_read(path)]
    need_keys = [_key(path) for path in need]
    root_keys = set(need_keys)
    skips = {_key(path) for path in plan.get("interpreter_skip", ()) if isinstance(path, str) and path}
    skips = {s for s in skips if not any(k == s or _below(k, s) for k in need_keys)}

    def state(path: str, root: bool = False) -> str:
        try:
            kind = (getattr(layer, "inspect_root", None) or layer.inspect)(path) if root else layer.inspect(path)
            ident = _identity(layer, path)
        except Exception:  # noqa: BLE001 - an entry whose state is unknown is not granted by guess
            raise Unavailable(T_STATE) from None
        if kind not in ("plain", "protected", "reparse"):
            raise Unavailable(T_STATE)
        if bind is not None and kind != "reparse":
            bind[_key(path)] = (kind, ident, root)
        return kind

    def cover(folder: str) -> None:
        key = _key(folder)
        if key in skips:
            return
        if not any(_below(s, key) for s in skips):
            add(folder, RIGHTS_READ)
            return
        if not SPLIT_ROOTS:
            # Explicit child grants around a left-out folder would reach only what the checks saw, and the check
            # of a child cannot show that a folder between it and the root stayed eligible for inheritance. Until
            # that is secured through the mutation, the run is refused before any grant.
            raise Unavailable(T_SPLIT)
        add(folder, RIGHTS_SELF)
        try:
            entries = layer.list_dir(folder)
        except Exception:  # noqa: BLE001 - a folder the gate cannot list is not granted by guess
            raise Unavailable(T_LIST) from None
        for name, is_dir in entries:
            child = ntpath.join(folder, name)
            kind = state(child)
            if kind == "reparse":
                raise Unavailable(T_LINK)
            if kind == "protected" and _key(child) not in root_keys:
                continue  # the inherited grant never reached it, nor anything below it
            if is_dir:
                cover(child)
            elif _key(child) not in skips:
                add(child, RIGHTS_SELF)

    for path, key in zip(need, need_keys):
        if not any(_below(key, other) for other in need_keys):
            if state(path, root=True) == "reparse":
                raise Unavailable(T_LINK)
            cover(path)
    for path in plan.get("read_roots", ()):
        add(path, RIGHTS_READ)
    scratch = plan.get("scratch")
    if scratch:
        add(scratch, RIGHTS_MODIFY)
    return out


def _identity(layer, path: str):
    """What ``layer.identity`` says of ``path`` (the object and its ancestors), or ``None`` for a layer without it."""
    fn = getattr(layer, "identity", None)
    return fn(path) if callable(fn) else None


def commit_check(layer, path: str, bind: dict) -> None:
    """Just before the grant that names ``path``: it must still be the same plain object that ``grant_list``
    checked. The state (plain or protected), the identity of the object and of its ancestors, and the absence of
    a link are read again; any difference, an unreadable state included, raises ``Unavailable`` and nothing is
    granted. A path that ``grant_list`` did not bind (a tree, the judge folder, the scratch) is not checked here."""
    expected = bind.get(_key(path))
    if expected is None:
        return
    kind, ident, root = expected
    try:
        now = (getattr(layer, "inspect_root", None) or layer.inspect)(path) if root else layer.inspect(path)
        same = now == kind and _identity(layer, path) == ident
    except Exception:  # noqa: BLE001 - an entry that cannot be read again is not granted by guess
        raise Unavailable(T_CHANGED) from None
    if not same:
        raise Unavailable(T_CHANGED)


# ``<principal>:(flag)(flag)...(rights)``: one entry of ``icacls <path>`` output, after the path (first
# line) or the indentation. The principal is the whole name, with only the exact
# ``APPLICATION PACKAGE AUTHORITY\`` domain allowed before it. A package SID that only *starts* with
# ``S-1-15-2-1`` (a stale entry of an earlier run) is another principal.
_ALL_PACKAGES_ENTRY = re.compile(r"(?:APPLICATION PACKAGE AUTHORITY\\)?(?:ALL APPLICATION PACKAGES|"
                                 + re.escape(ALL_APP_PACKAGES) + r"):(?P<groups>(?:\([^()]*\))+)")
# Any mention of the principal. A line that mentions it but is not exactly an entry of it ends the check.
_MENTION = re.compile(r"ALL APPLICATION PACKAGES|" + re.escape(ALL_APP_PACKAGES) + r"(?![0-9-])",
                      re.IGNORECASE)
_ACE_GROUP = re.compile(r"\(([^()]*)\)")
_INHERIT_WORDS = frozenset({"OI", "CI", "IO", "NP", "I"})
# The simple and specific rights that ``icacls`` prints. Any other word is not understood.
_RIGHT_WORDS = frozenset({"N", "F", "M", "RX", "R", "W", "D", "DE", "RC", "WDAC", "WO", "S", "AS", "MA",
                          "GR", "GW", "GE", "GA", "RD", "WD", "AD", "REA", "WEA", "X", "DC", "RA", "WA"})


def _read_execute(rights: frozenset[str]) -> bool:
    return bool(rights & {"F", "M", "RX", "GA"}) or {"GR", "GE"} <= rights


def _entry_text(line: str, path: str) -> str | None:
    """The entry part of one ``icacls`` line: after ``path`` on the first line, after the indentation
    on the others. ``None`` for a line that is neither (a summary line, a blank line, other text)."""
    if path and line[:len(path)].lower() == path.lower() and line[len(path):len(path) + 1].isspace():
        return line[len(path):].strip()
    if line[:1].isspace():
        return line.strip()
    return None


def app_packages_can_read_text(text: str, *, is_dir: bool, path: str) -> bool:
    """True only when the ``icacls <path>`` output ``text`` shows that ``ALL APPLICATION PACKAGES`` may
    read and execute the object and, for a folder, every file and folder below it (Requirement 23.1).

    Pure. Counts only an allow entry whose principal is exactly ``ALL APPLICATION PACKAGES`` or
    ``S-1-15-2-1``, optionally after the exact ``APPLICATION PACKAGE AUTHORITY\\`` domain, at the start
    of the entry, with full read and execute. The folder itself needs an entry without ``IO``; what lies
    below needs one with ``OI`` and ``CI`` and without ``NP``. The check ends as ``False`` on any line
    that mentions the principal but is not exactly such an entry (a look-alike principal), on any group
    that holds ``DENY``, alone or with rights, and on any word or group it does not understand: the root
    is then granted to the run's own package SID, which widens nothing.
    """
    self_ok = below_ok = False
    for line in text.splitlines():
        if not _MENTION.search(line):
            continue
        entry = _entry_text(line, path)
        match = _ALL_PACKAGES_ENTRY.fullmatch(entry) if entry is not None else None
        if match is None:
            return False
        inherit: set[str] = set()
        rights: list[frozenset[str]] = []
        for group in _ACE_GROUP.findall(match.group("groups")):
            words = group.split(",")
            if "DENY" in words:
                return False
            if len(words) == 1 and words[0] in _INHERIT_WORDS:
                inherit.add(words[0])
            elif words and all(word in _RIGHT_WORDS for word in words):
                rights.append(frozenset(words))
            else:
                return False
        if len(rights) != 1:
            return False
        if not _read_execute(rights[0]):
            continue
        if "IO" not in inherit:
            self_ok = True
        if {"OI", "CI"} <= inherit and "NP" not in inherit:
            below_ok = True
    return self_ok and (below_ok or not is_dir)


# --- the journal --------------------------------------------------------------------------

def _empty() -> dict:
    return {"version": JOURNAL_VERSION, "runs": {}}


def _valid(data: object) -> bool:
    """True when ``data`` has the journal's shape (Requirement 23.12)."""
    if (not isinstance(data, dict) or data.get("version") not in (JOURNAL_VERSION, *LEGACY_JOURNAL_VERSIONS)
            or isinstance(data.get("version"), bool) or not isinstance(data.get("runs"), dict)):
        return False
    for name, run in data["runs"].items():
        if not isinstance(name, str) or not isinstance(run, dict):
            return False
        grants = run.get("grants", [])
        if not isinstance(grants, list) or not all(isinstance(g, str) for g in grants):
            return False
        if not isinstance(run.get("sid", ""), str):
            return False
        pid = run.get("pid")
        if pid is not None and (not isinstance(pid, int) or isinstance(pid, bool)):
            return False
        job = run.get("job")
        if job is not None and not _valid_job(job):
            return False
        ids = run.get("ids", {})
        if not isinstance(ids, dict) or not all(isinstance(k, str) and _valid_ident(v) for k, v in ids.items()):
            return False
    return True


def _valid_ident(ident: object) -> bool:
    """The identity of one object: ``[volume serial number, file index]``, two non-negative integers."""
    return (isinstance(ident, (list, tuple)) and len(ident) == 2
            and all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in ident))


def _valid_job(job: object) -> bool:
    """A job record: the name of the launch's Job Object (it holds the launch's own generation) and the session
    that made the name (a ``Local\\`` name means something only in that session)."""
    return (isinstance(job, dict) and isinstance(job.get("name"), str) and bool(job["name"])
            and isinstance(job.get("session"), int) and not isinstance(job["session"], bool))


def _load(path: str) -> dict:
    """The journal at ``path``. A missing file is an empty journal; anything else that is not a journal raises
    ``JournalError`` (fail closed: an unreadable journal may name grants that are still on the system)."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        return _empty()
    except UnicodeDecodeError:
        raise JournalError(T_JOURNAL_INVALID) from None
    except OSError:
        raise JournalError(T_JOURNAL_READ) from None
    try:
        data = json.loads(text)
    except ValueError:
        raise JournalError(T_JOURNAL_INVALID) from None
    if not _valid(data):
        raise JournalError(T_JOURNAL_INVALID)
    if data["version"] in LEGACY_JOURNAL_VERSIONS:
        # An older launcher wrote these entries: it named no job generation and no session, so nothing can show
        # that its process tree ended. They are kept, flagged, and the next write puts the file in the new version.
        for run in data["runs"].values():
            run["legacy"] = True
        data["version"] = JOURNAL_VERSION
    return data


def _save(path: str, data: dict) -> None:
    """Write a new file next to the journal and replace the journal with it in one step."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        deadline = time.monotonic() + REPLACE_WAIT_SECONDS
        while True:
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows: a scanner or indexer may hold the new file open for a moment (a sharing violation)
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise JournalError(T_JOURNAL_WRITE) from None


def _lock_fd(fd: int) -> None:
    """Take the lock on byte 0 of ``fd`` without waiting; ``OSError`` when another holder has it."""
    os.lseek(fd, 0, os.SEEK_SET)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fd: int) -> None:
    os.lseek(fd, 0, os.SEEK_SET)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


class NamedMutex:
    """A named kernel mutex (``CreateMutexW``, not owned at creation) of this user's session: the machine-wide part
    of ``DaclLock`` on Windows. ``acquire`` waits at most ``timeout`` seconds (``WaitForSingleObject``) and answers
    whether it now owns the mutex; ``WAIT_ABANDONED`` (the holder died) counts as owned. A mutex that cannot be made
    or waited for raises ``OSError``. The mutex is owned by the thread that took it, which also releases it."""

    def __init__(self, name: str):
        self.name = name
        self._handle = None

    @staticmethod
    def _kernel():
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        return kernel

    def acquire(self, timeout: float) -> bool:
        kernel = self._kernel()
        handle = kernel.CreateMutexW(None, False, self.name)
        if not handle:
            raise OSError("the DACL lock cannot be created")
        result = kernel.WaitForSingleObject(handle, max(0, int(timeout * 1000)))
        if result in (WAIT_OBJECT_0, WAIT_ABANDONED):
            self._handle = handle
            return True
        kernel.CloseHandle(handle)
        if result == WAIT_TIMEOUT:
            return False
        raise OSError("the DACL lock cannot be waited for")

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            kernel = self._kernel()
            try:
                kernel.ReleaseMutex(handle)
            finally:
                kernel.CloseHandle(handle)


class DaclLock:
    """The one lock of every DACL change that this module makes, shared by every journal and every run.

    Two runs can share an interpreter root while their journals (and the journal locks) live in different TEMP
    folders, so the journal lock alone does not serialise their DACL changes. This lock does: a grant holds it from its
    DACL read to its DACL write, and a cleanup from its snapshot through every revoke, every verification and the
    removal of the journal entry. It is taken before the journal lock, never after it.

    In one process a re-entrant thread lock; across processes ``primitive`` (``NamedMutex(DACL_LOCK_NAME)`` on
    Windows; elsewhere there is no DACL and no machine-wide part). The wait is bounded by ``DACL_LOCK_WAIT_SECONDS``;
    after it ``held`` raises ``DaclLockError`` (``T_DACL_LOCKED``), and ``T_DACL_LOCK`` when the primitive fails: the
    caller then makes no grant, or keeps the journal entry."""

    def __init__(self, primitive=None):
        self._primitive = primitive
        self._mutex = threading.RLock()
        self._depth = 0

    @contextlib.contextmanager
    def held(self):
        deadline = time.monotonic() + DACL_LOCK_WAIT_SECONDS
        if not self._mutex.acquire(timeout=max(0.0, deadline - time.monotonic())):
            raise DaclLockError(T_DACL_LOCKED)
        try:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            if self._primitive is not None:
                try:
                    taken = self._primitive.acquire(max(0.0, deadline - time.monotonic()))
                except Exception:  # noqa: BLE001 - a lock that cannot be taken is not taken
                    raise DaclLockError(T_DACL_LOCK) from None
                if not taken:
                    raise DaclLockError(T_DACL_LOCKED)
            self._depth = 1
            try:
                yield
            finally:
                self._depth = 0
                if self._primitive is not None:
                    try:
                        self._primitive.release()
                    except Exception:  # noqa: BLE001 - closing the handle (or the process) releases it as well
                        pass
        finally:
            self._mutex.release()


_DACL_LOCK: DaclLock | None = None
_DACL_LOCK_MADE = threading.Lock()


def dacl_lock() -> DaclLock:
    """This process's ``DaclLock`` (one for every journal)."""
    global _DACL_LOCK
    with _DACL_LOCK_MADE:
        if _DACL_LOCK is None:
            _DACL_LOCK = DaclLock(NamedMutex(DACL_LOCK_NAME) if sys.platform == "win32" else None)
        return _DACL_LOCK

class Journal:
    """``grants.json``: every grant and profile of every run that has not been cleaned up yet.

    Shape: ``{"version": 2, "runs": {<profile>: {"pid": <launcher pid>, "sid": "", "grants": [path, ...],
    "ids": {path: [volume serial number, file index]}, "job": {...}, "compromised": <bool, optional>,
    "unconfirmed": <bool, optional>, "assigning": <bool, optional>}}}``. ``ids`` is the identity of the object that
    each grant was applied to, read on the handle that applied it; cleanup acts only on that same object. A run is
    removed from the file only after every one of its grants and its profile were removed.

    Every read and every read-modify-write holds an exclusive lock on ``<journal>.lock`` (``msvcrt.locking`` on
    Windows, ``fcntl.flock`` elsewhere: the system drops the lock of a holder that dies, so no stale lock is
    left), and every write replaces the file atomically (Requirement 23.12). The lock file is never removed. The journal
    lock does not serialise DACL changes on its own (two runs may keep journals in two TEMP folders): every DACL change
    also holds ``dacl()``, the one ``DaclLock`` of every journal, taken before the journal lock.
    """

    def __init__(self, path: str, dacl: DaclLock | None = None):
        self.path = path
        self._dacl = dacl  # None: the DACL lock of this process (``dacl_lock``), the same for every journal
        self._mutex = threading.RLock()  # threads of one process that share this object
        self._depth = 0

    def dacl(self) -> DaclLock:
        """The DACL lock of this journal: shared by every journal of every run, whatever its path."""
        return self._dacl if self._dacl is not None else dacl_lock()

    def dacl_locked(self):
        """Hold the DACL lock (re-entrant in one thread). Raises ``DaclLockError`` after ``DACL_LOCK_WAIT_SECONDS``."""
        return self.dacl().held()

    @contextlib.contextmanager
    def locked(self):
        """Hold the journal's lock (re-entrant in one thread). Raises ``JournalError`` after ``LOCK_WAIT_SECONDS``."""
        with self._mutex:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            try:
                fd = os.open(self.path + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            except OSError:
                raise JournalError(T_JOURNAL_LOCK) from None
            try:
                deadline = time.monotonic() + LOCK_WAIT_SECONDS
                while True:
                    try:
                        _lock_fd(fd)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise JournalError(T_JOURNAL_LOCKED) from None
                        time.sleep(0.02)
                self._depth = 1
                try:
                    yield
                finally:
                    self._depth = 0
                    try:
                        _unlock_fd(fd)
                    except OSError:
                        pass  # closing the descriptor drops the lock as well
            finally:
                os.close(fd)

    def _update(self, change) -> None:
        """Read, change and write the journal under the lock. ``change(data)`` returns False to skip the write."""
        with self.locked():
            data = _load(self.path)
            if change(data) is not False:
                _save(self.path, data)

    def runs(self) -> dict:
        with self.locked():
            return dict(_load(self.path)["runs"])

    def open_run(self, profile: str, sid: str = "", job: dict | None = None) -> None:
        """Start the run of ``profile``, or start it again for the same owner.

        ``job`` is the launch's job record (``{"name": <Job Object name with this launch's generation>, "session":
        <session id>}``); it is written here, before any grant and before the launch, so a later sweep asks about the
        job of this very launch and about nothing else.

        A run that is already in the journal keeps every path it holds (the paths are merged, never dropped). It
        is reopened only when its owner is verified: it was written by this process (``pid``), it is not marked
        compromised (its tree may still run, and only a verified end of the tree clears that) and its SID is empty
        or the caller's. Any other entry raises ``JournalError`` before its pid, SID, grants or flags change."""
        def change(data):
            run = data["runs"].get(profile)
            if isinstance(run, dict):
                known = run.get("sid", "")
                if (run.get("pid") != os.getpid() or run.get("compromised") or run.get("legacy")
                        or run.get("assigning") or (sid and known and known != sid)):
                    raise JournalError(T_REOPEN)
                run["pid"] = os.getpid()
                run["started"] = time.time()
                run.setdefault("grants", [])
                run["seq"] = int(run.get("seq", 0)) + 1
                if sid:
                    run["sid"] = sid
                if job:
                    run["job"] = dict(job)
            else:
                data["runs"][profile] = {"pid": os.getpid(), "sid": sid, "grants": [], "started": time.time(),
                                         "seq": 0}
                if job:
                    data["runs"][profile]["job"] = dict(job)
        self._update(change)

    def set_sid(self, profile: str, sid: str) -> None:
        def change(data):
            data["runs"].setdefault(profile, {"pid": os.getpid(), "grants": []})["sid"] = sid
        self._update(change)

    def record_grant(self, profile: str, path: str, ident=None) -> None:
        """Written before the ACE is applied, so a crash after the grant is still swept. Every call, also for a path
        that is already there, counts as a new grant (``seq``): a cleanup that checked an earlier state never
        drops it.

        ``ident`` is the identity of the object behind the held handle that the ACE goes onto (``[volume, file
        index]``); it is journalled with the path, so cleanup can act on that object and on no other. A path that the
        journal already binds to another object raises ``Unavailable`` before anything is written: the earlier object
        may still hold an entry that this path no longer reaches."""
        def change(data):
            run = data["runs"].setdefault(profile, {"pid": os.getpid(), "sid": "", "grants": []})
            run.setdefault("grants", [])
            if ident is not None:
                ids = run.setdefault("ids", {})
                known = ids.get(path)
                if known is not None and list(known) != list(ident):
                    raise Unavailable(T_CHANGED)
                ids[path] = [int(ident[0]), int(ident[1])]
            run["seq"] = int(run.get("seq", 0)) + 1
            if path not in run["grants"]:
                run["grants"].append(path)
            return True
        self._update(change)

    def snapshot(self, profile: str) -> dict | None:
        """A copy of the entry of ``profile`` (``None`` when there is none), taken under the lock."""
        with self.locked():
            run = _load(self.path)["runs"].get(profile)
            return json.loads(json.dumps(run)) if isinstance(run, dict) else None

    def drop_verified(self, profile: str, paths: list[str], seen: dict) -> int | None:
        """Drop ``paths`` (grants verified absent) from the entry of ``profile`` and close the entry when no grant
        is left, but only for the owner and generation the cleanup ``seen``: the same pid, SID and start time,
        and no grant written since (``seq``). Returns the number of grants left, or ``None`` when the entry is
        gone or is not the one that was seen (then nothing changes and the entry stays for the next sweep)."""
        left: list[int] = []

        def change(data):
            run = data["runs"].get(profile)
            if not isinstance(run, dict) or any(run.get(key) != seen.get(key)
                                                for key in ("pid", "sid", "started", "seq")):
                left.append(-1)
                return False
            gone = set(paths)
            run["grants"] = [p for p in run.get("grants", []) if p not in gone]
            if isinstance(run.get("ids"), dict):
                run["ids"] = {p: v for p, v in run["ids"].items() if p not in gone}
            left.append(len(run["grants"]))
            if not run["grants"]:
                data["runs"].pop(profile, None)
            return True
        self._update(change)
        return None if left[0] < 0 else left[0]

    def mark_compromised(self, profile: str) -> None:
        """The process tree of the run did not end: its grants stay until its launcher is gone (Requirement 23.13)."""
        self._flag(profile, "compromised", True)

    def mark_unconfirmed(self, profile: str) -> None:
        """Written before the command starts: nobody has confirmed yet that its tree is empty."""
        self._flag(profile, "unconfirmed", True)

    def clear_unconfirmed(self, profile: str) -> None:
        """The launcher saw its job empty (a positive count of zero)."""
        self._flag(profile, "unconfirmed", False)

    def mark_assigning(self, profile: str) -> None:
        """Written before the child is created: until its Job Object has taken it (or its exit is confirmed), an empty
        or absent inner job says nothing about it."""
        self._flag(profile, "assigning", True)

    def clear_assigning(self, profile: str) -> None:
        """The inner job took the child, or the child's exit was confirmed through its own handle."""
        self._flag(profile, "assigning", False)

    def _flag(self, profile: str, name: str, value: bool) -> None:
        def change(data):
            run = data["runs"].get(profile)
            if run is None:
                return False
            if value:
                run[name] = True
            else:
                run.pop(name, None)
            return True
        self._update(change)

    def outstanding(self, profile: str) -> list[str]:
        with self.locked():
            run = _load(self.path)["runs"].get(profile) or {}
        return list(run.get("grants", []))


def grant_present_text(text: str, sid: str) -> bool:
    """True when the ``icacls <path>`` output ``text`` still names the package SID ``sid`` (as a whole SID,
    not as the start of a longer one). Pure."""
    if not isinstance(text, str) or not sid:
        return False
    return re.search(r"(?<![0-9A-Za-z-])" + re.escape(sid) + r"(?![0-9-])", text, re.IGNORECASE) is not None


def remove_run(layer, journal: Journal, profile: str, *, child_confirmed: bool = False) -> list[str]:
    """Remove every grant and the profile of ``profile``, then check each removed path (Requirement 23.7).

    Returns the errors, fixed texts with counts (Requirement 23.15). A grant that could not be removed, or whose
    path still names the package SID after the profile is deleted, or whose ACL cannot be read again (not
    verified clean, Requirement 23.12), stays in the journal for the next sweep, and so does the run. A journal
    that cannot be read removes nothing.

    The whole cleanup holds the DACL lock (``Journal.dacl``, one lock for every journal of every run, whatever its
    TEMP folder) and the journal lock: from the snapshot through every revoke, every verification and the removal of
    the entry. A grant of another run on a shared object (an interpreter root) therefore never reads a DACL before a
    revoke and writes it back after the verification, so an SID removed here cannot come back while its entry is
    dropped. A DACL lock that is not taken in time revokes nothing and keeps the entry (``T_DACL_LOCKED``).

    A grant whose journal entry holds the identity of its object (``ids``) is revoked only through a handle that
    ``layer.hold`` opened on its path and only when ``layer.held_state`` shows that very object behind it; the
    verification reads the DACL on the same handle. A replaced name, a junction changed above it, a path that cannot
    be held and, on a layer that holds objects, a grant journalled without an identity, keep the grant (``T_OBJECT``).

    An entry flagged ``assigning`` (a child that may not have joined its job) is not touched unless the caller
    confirmed that child's exit or the drain of the outer job (``child_confirmed``).

    An entry with grants and no SID cannot be revoked or checked: it stays whole and its profile is not deleted.
    Only grants verified absent are dropped, and only from the entry that was seen at the start (same pid, SID,
    start time and no grant written since): a path appended meanwhile, a path granted again, or an entry that
    another owner took over is never dropped by this cleanup."""
    try:
        with journal.dacl_locked(), journal.locked():
            return _remove_locked(layer, journal, profile, child_confirmed)
    except JournalError as exc:
        return [str(exc)]


def _holds_objects(layer) -> bool:
    return callable(getattr(layer, "hold", None)) and callable(getattr(layer, "held_state", None))


def _clear_held(layer, path: str, sid: str, expected) -> str:
    """Revoke ``sid`` on the object that the journal bound to ``path`` and verify it, through one held handle.
    ``"clean"``, ``"left"`` (the revoke failed), ``"still"`` (the DACL still names the SID or cannot be read),
    ``"object"`` (the object behind the path is not the journalled one, or cannot be held), or ``"by name"`` (the
    layer gave no handle and nothing was journalled: the pathname calls of the layer are used)."""
    try:
        with layer.hold(path) as held:
            if held is None:
                return "by name" if expected is None else "object"
            if expected is None:
                return "object"  # a handle exists, but nothing says which object the grant went onto
            try:
                _kind, ident = layer.held_state(held, False)
            except Exception:  # noqa: BLE001 - an object that cannot be read is not verified
                return "object"
            if not _valid_ident(ident) or list(ident) != list(expected):
                return "object"
            try:
                layer.revoke_held(held, sid)
            except Exception:  # noqa: BLE001 - recorded, retried by the next sweep
                return "left"
            try:
                named = bool(layer.present_held(held, sid))
            except Exception:  # noqa: BLE001 - a DACL that cannot be read is not known to be clean
                named = True
            return "still" if named else "clean"
    except Exception:  # noqa: BLE001 - a path that cannot be held is not the object that was granted
        return "object"


def _remove_locked(layer, journal: Journal, profile: str, child_confirmed: bool) -> list[str]:
    errors: list[str] = []
    seen = journal.snapshot(profile) or {}
    sid = seen.get("sid", "")
    grants = list(seen.get("grants", []))
    if seen.get("assigning") and not child_confirmed:
        return [T_PENDING.format(n=len(grants))]
    if grants and not sid:
        return [T_REVOKE.format(n=len(grants))]
    ids = seen.get("ids") if isinstance(seen.get("ids"), dict) else {}
    left = objects = still = 0
    verified: list[str] = []
    by_name: list[str] = []
    for path in grants:
        expected = ids.get(path)
        outcome = _clear_held(layer, path, sid, expected) if (_holds_objects(layer) or expected is not None) \
            else "by name"
        if outcome == "by name":
            try:
                layer.revoke(path, sid)
                by_name.append(path)
            except Exception:  # noqa: BLE001 - recorded, retried by the next sweep
                left += 1
        elif outcome == "clean":
            verified.append(path)
        elif outcome == "left":
            left += 1
        elif outcome == "still":
            still += 1
        else:
            objects += 1
    if left:
        errors.append(T_REVOKE.format(n=left))
    if objects:
        errors.append(T_OBJECT.format(n=objects))
    try:
        layer.delete_profile(profile)
    except Exception:  # noqa: BLE001
        errors.append(T_DELETE)
    for path in by_name:  # checked after: the ACL of every removed path no longer names the SID
        try:
            named = bool(layer.grant_present(path, sid))
        except Exception:  # noqa: BLE001 - a path that cannot be checked is not known to be clean
            named = True
        if named:
            still += 1
        else:
            verified.append(path)
    if still:
        errors.append(T_STILL.format(n=still))
    try:
        if seen:
            remaining = journal.drop_verified(profile, verified, seen)
            if remaining is None:  # the entry changed under the cleanup: it is left as it is
                errors.append(T_REVOKE.format(n=max(1, len(grants))))
            elif remaining and not errors:
                errors.append(T_REVOKE.format(n=remaining))  # a grant written meanwhile
    except JournalError as exc:
        errors.append(str(exc))
    return errors


def _tree_confirmed_gone(layer, run: dict) -> bool:
    """True only when the run names the job of its own launch (a version 2 entry that is not legacy) and the layer
    confirms that job is gone or empty. No job record, a legacy entry, a layer that cannot ask and a failed
    question all answer False: nothing else shows that a dead launcher left no process behind (Requirement 23.13)."""
    job = run.get("job")
    confirm = getattr(layer, "tree_gone", None)
    if run.get("legacy") or not _valid_job(job) or not callable(confirm):
        return False
    try:
        return confirm(dict(job)) is True
    except Exception:  # noqa: BLE001 - a failed check is not a confirmation
        return False


def sweep(layer, journal: Journal) -> list[str]:
    """Remove the grants and profiles of runs whose launcher is gone. Returns the errors.

    A launcher counts as gone only when the layer says so (``pid_alive`` is ``False``): a failed lookup answers
    ``None``, which is unknown liveness, and the run is left alone. Every run that is removed also needs
    ``_tree_confirmed_gone``: a dead launcher PID or a closed handle shows nothing about its tree, and an entry
    without a job record (legacy, or unflagged by an older launcher) is kept until something else shows it safe.

    Raises ``JournalError`` when the journal cannot be read: the caller then makes no new grant."""
    errors: list[str] = []
    for profile, run in sorted(journal.runs().items()):
        pid = run.get("pid")
        if pid != os.getpid():
            try:
                alive = layer.pid_alive(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None
            except Exception:  # noqa: BLE001 - a failed lookup is unknown, not dead
                alive = None
            if alive is not False:
                continue  # another run that is still going, or one whose launcher cannot be told
        if not _tree_confirmed_gone(layer, run):
            errors.append(T_TREE.format(n=len(run.get("grants", []))))
            continue
        errors += remove_run(layer, journal, profile)
    return errors


def run_sandboxed(plan: dict, command: list[str], layer, journal: Journal) -> tuple[int, list[str], dict]:
    """The whole Windows run: sweep, profile, grants, process, cleanup in ``finally``.

    Returns ``(exit code of the command, cleanup errors, facts)``. Raises ``Unavailable`` when the journal cannot
    be read (before any grant), or when the profile or a grant cannot be made (the cleanup still runs first). In
    ``finally`` the process tree of the command is killed (``layer.kill_tree``) before the first grant is removed
    (Requirement 23.8). When the tree cannot be killed nothing is revoked while it may still run: the grants and the
    profile stay in the journal, the run is marked compromised there and in the facts (Requirement 23.13).
    """
    profile = profile_name(plan["run_id"])
    sweep_errors = sweep(layer, journal)
    job = None
    new_job = getattr(layer, "new_job", None)
    if callable(new_job):
        try:
            job = new_job()  # this launch's generation and session, written below before any grant or launch
        except Exception:  # noqa: BLE001
            raise Unavailable(T_SANDBOX) from None
        if not _valid_job(job):
            raise Unavailable(T_SANDBOX)
    journal.open_run(profile, job=job)
    started = time.monotonic()
    facts: dict = {}
    returned = False
    try:
        try:
            sid = layer.create_profile(profile)
        except Exception as exc:  # noqa: BLE001
            raise Unavailable(T_PROFILE.format(kind=_kind(exc))) from None
        journal.set_sid(profile, sid)
        bind: dict = {}
        grants = grant_list(plan, layer, bind)
        granted = 0
        by_name: list[str] = []  # grants whose layer gave no handle: checked by pathname again below
        hold = getattr(layer, "hold", None)
        for path, rights in grants:
            # One lock from the journal entry through the mutation (the DACL read and its write): a cleanup of this or
            # another run (another thread or process, with this journal or another) waits here, so it never snapshots
            # an entry whose grant has not landed yet, and never revokes an SID on a shared object between this
            # grant's DACL read and its write. The DACL lock comes first; when it is not taken in time nothing is
            # granted (``DaclLockError``, an ``Unavailable``).
            with journal.dacl_locked(), journal.locked():
                try:
                    with (hold(path) if callable(hold) else contextlib.nullcontext()) as held:
                        ident = held_check(layer, held, path, bind)  # the object behind the handle, as checked
                        journal.record_grant(profile, path, ident)  # with that object's identity, before the ACE
                        if ident is None:
                            by_name.append(path)
                        try:
                            by_handle = getattr(layer, "grant_held", None)
                            if held is not None and callable(by_handle):
                                by_handle(held, sid, rights)  # the ACE goes onto the object that was checked
                            else:
                                layer.grant(path, sid, rights)
                        except Exception:  # noqa: BLE001
                            raise Unavailable(T_GRANT.format(n=granted, total=len(grants))) from None
                except PermissionError:  # no right to change the ACL of this object: nothing can be granted on it
                    raise Unavailable(T_GRANT.format(n=granted, total=len(grants))) from None
                except OSError:  # the object cannot be held: it is not the one that was checked
                    raise Unavailable(T_CHANGED) from None
            granted += 1
        for path in by_name:  # a layer without handles: nothing was swapped while the later grants were made
            commit_check(layer, path, bind)
        grant_seconds = round(time.monotonic() - started, 1)
        journal.mark_unconfirmed(profile)  # from here on the tree is unknown until its job is seen empty
        journal.mark_assigning(profile)  # and the child is unknown until its job took it or its exit is seen
        if hasattr(layer, "on_assigned"):
            layer.on_assigned = lambda: journal.clear_assigning(profile)
        code = layer.create_process(command, plan["cwd"], sid)
        returned = True  # the layer waited for the child and saw its exit
        facts = {"mechanism": "appcontainer+icacls", "profile": profile, "grants": granted,
                 "grant_seconds": grant_seconds, "sweep_errors": len(sweep_errors)}
    finally:
        if hasattr(layer, "on_assigned"):
            layer.on_assigned = None
        errors: list[str] = []
        try:
            layer.kill_tree()  # returns only after a positive count of zero processes
            ended = True
        except Exception:  # noqa: BLE001 - the tree may still run: nothing is revoked
            ended = False
        pending = False
        try:
            if returned or _child_gone(layer):
                journal.clear_assigning(profile)  # the child's exit was seen, or no child was ever created
            else:
                pending = bool((journal.snapshot(profile) or {}).get("assigning"))
        except JournalError as exc:
            pending = True  # the flag may still be there: it stays the rule
            errors.append(str(exc))
        if ended and not pending:
            try:
                journal.clear_unconfirmed(profile)
            except JournalError as exc:
                ended = False
                errors.append(str(exc))
        if ended and not pending:
            errors += remove_run(layer, journal, profile)
        elif ended:
            # The inner job is empty, but the child may never have joined it, and its own exit was not seen: nothing
            # is revoked here. The gate revokes once the outer job drained (Requirement 23.13).
            try:
                kept = len(journal.outstanding(profile))
            except JournalError as exc:
                kept = 0
                errors.append(str(exc))
            errors.append(T_PENDING.format(n=kept))
        else:
            try:
                kept = len(journal.outstanding(profile))
                journal.mark_compromised(profile)
            except JournalError as exc:
                kept = 0
                errors.append(str(exc))
            errors.append(T_TREE.format(n=kept))
        facts["compromised"] = not ended or pending
    return code, [*sweep_errors, *errors], facts


def _child_gone(layer) -> bool:
    """True only when the layer confirms that the child it created has ended, or that it created none."""
    confirm = getattr(layer, "child_gone", None)
    if not callable(confirm):
        return False
    try:
        return confirm() is True
    except Exception:  # noqa: BLE001 - a failed check is not a confirmation
        return False


def held_check(layer, held, path: str, bind: dict):
    """Just before the ACE goes onto the object behind ``held``: that object must be the plain object that
    ``grant_list`` checked, read on the handle itself (``layer.held_state``: volume serial number, file index, reparse
    attributes and DACL protection of the held object), never by opening the pathname again. Returns the object's
    identity, for the journal. A layer that gives no handle falls back to ``commit_check`` by pathname and returns
    ``None``. Raises ``Unavailable`` for another object, a reparse point, a changed protection or an unreadable state.
    A path that ``grant_list`` did not bind (a tree, the judge folder, the scratch) is not compared, only identified."""
    state = getattr(layer, "held_state", None)
    if held is None or not callable(state):
        commit_check(layer, path, bind)
        return None
    expected = bind.get(_key(path))
    try:
        kind, ident = state(held, bool(expected and expected[2]))
    except Exception:  # noqa: BLE001 - an object whose state cannot be read is not granted by guess
        raise Unavailable(T_CHANGED) from None
    if not _valid_ident(ident):
        raise Unavailable(T_CHANGED)
    if expected is not None:
        bound_kind, chain, _root = expected
        bound = chain[0] if isinstance(chain, (list, tuple)) and chain else None
        if kind != bound_kind or bound is None or list(bound) != list(ident):
            raise Unavailable(T_CHANGED)
    return [int(ident[0]), int(ident[1])]


# --- pure helpers of the real layer (tested with known bytes and known answers) ------------------------

READ_CONTROL = 0x00020000
WRITE_DAC = 0x00040000
FILE_GENERIC_READ_EXECUTE = 0x001200A9  # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE, what icacls ``RX`` grants
FILE_MODIFY = 0x001301BF  # what icacls ``M`` grants
OBJECT_INHERIT_ACE = 0x1
CONTAINER_INHERIT_ACE = 0x2
ERROR_INVALID_PARAMETER = 87  # OpenProcess of a PID that does not exist
ERROR_ACCESS_DENIED = 5
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 258


def by_handle_structure():
    """``BY_HANDLE_FILE_INFORMATION`` (52 bytes): the attributes, three ``FILETIME`` values of two ``DWORD`` each
    (4-byte aligned, not a 64-bit integer, which would be 8-byte aligned and shift everything after it), the volume
    serial number, the size, the link count and the file index. Every field is a 32-bit ``DWORD``, spelled
    ``c_uint32`` so that the layout is the same on every platform."""
    import ctypes

    class FileTime(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]

    class ByHandle(ctypes.Structure):
        _fields_ = [("attributes", ctypes.c_uint32), ("created", FileTime), ("accessed", FileTime),
                    ("written", FileTime), ("volume", ctypes.c_uint32), ("size_high", ctypes.c_uint32),
                    ("size_low", ctypes.c_uint32), ("links", ctypes.c_uint32), ("index_high", ctypes.c_uint32),
                    ("index_low", ctypes.c_uint32)]

    return ByHandle


def rights_mask(rights: str) -> tuple[int, int]:
    """``(access mask, inheritance flags)`` of one of this module's rights words (``RIGHTS_READ``, ``RIGHTS_SELF``,
    ``RIGHTS_MODIFY``): the ACE that the held handle gets. Raises ``ValueError`` for any other word."""
    words = re.findall(r"\(([A-Z]+)\)", rights) if isinstance(rights, str) else []
    if not words or "".join(f"({w})" for w in words) != rights:
        raise ValueError("unknown rights")
    inherit = 0
    kinds = []
    for word in words:
        if word == "OI":
            inherit |= OBJECT_INHERIT_ACE
        elif word == "CI":
            inherit |= CONTAINER_INHERIT_ACE
        else:
            kinds.append(word)
    if kinds == ["RX"]:
        return FILE_GENERIC_READ_EXECUTE, inherit
    if kinds == ["M"]:
        return FILE_MODIFY, inherit
    raise ValueError("unknown rights")


def held_kind(attributes: int, tag: int, protected: bool, root: bool) -> str:
    """The kind of the object behind a held handle, by the rules of ``inspect`` (an entry: any reparse point is
    ``"reparse"``) and ``inspect_root`` (a root: only a name surrogate, a link or a junction, is)."""
    if attributes & FILE_ATTRIBUTE_REPARSE_POINT and (not root or tag & REPARSE_TAG_NAME_SURROGATE):
        return "reparse"
    return "protected" if protected else "plain"


# ACE types whose SID starts right after the header and the access mask (offset 8): allowed, denied, audit, alarm,
# their callback forms, the mandatory label, resource attribute, scoped policy and trust label entries. Object entries
# (an optional GUID pair before the SID) are not read: an ACL that holds one is not verified clean.
_ACE_SID_AT_8 = frozenset({0, 1, 2, 3, 9, 10, 13, 17, 18, 19, 20})


def acl_names_sid(acl: bytes, sid: bytes) -> bool:
    """True when the ACL in ``acl`` (the bytes of an ``ACL`` header and its entries) has an entry for exactly the SID
    ``sid`` (its binary form). Pure. Raises ``ValueError`` for bytes that are not a whole ACL or for an entry whose
    layout this check does not read: such an ACL is never reported as clean."""
    if len(acl) < 8 or len(sid) < 8:
        raise ValueError("not an ACL")
    _revision, _sbz1, size, count, _sbz2 = struct.unpack_from("<BBHHH", acl, 0)
    if size < 8 or size > len(acl):
        raise ValueError("the ACL is cut")
    at = 8
    for _ in range(count):
        if at + 4 > size:
            raise ValueError("an entry is cut")
        ace_type, _flags, ace_size = struct.unpack_from("<BBH", acl, at)
        if ace_size < 8 or at + ace_size > size:
            raise ValueError("an entry is cut")
        if ace_type not in _ACE_SID_AT_8:
            raise ValueError("an entry this check does not read")
        if acl[at + 8:at + 8 + len(sid)] == sid:
            return True
        at += ace_size
    return False


def pid_state_after_open(error: int) -> bool | None:
    """What a failed ``OpenProcess`` says of the PID: ``False`` (no such process) only for
    ``ERROR_INVALID_PARAMETER``, ``True`` for access denied (the process exists), ``None`` (unknown) otherwise."""
    if error == ERROR_INVALID_PARAMETER:
        return False
    if error == ERROR_ACCESS_DENIED:
        return True
    return None


def pid_state_after_wait(result: int) -> bool | None:
    """A zero-time wait on an open process handle: still running (``True``), ended (``False``), or unknown."""
    if result == WAIT_TIMEOUT:
        return True
    if result == WAIT_OBJECT_0:
        return False
    return None


def job_confirms_gone(*, found: bool, active: int | None, error: int, job_session: int, my_session: int | None) -> bool:
    """Whether the Job Object of a launch is confirmed to hold no process.

    The job exists and a successful query counts zero active processes: gone. The job does not exist
    (``ERROR_FILE_NOT_FOUND``): gone only for the session that made the name, because a ``Local\\`` name is looked
    up in the caller's own session, and the generation in the name belongs to one launch only. Everything else, a
    failed open, a failed query and a session that is not the recorded one included, is not a confirmation."""
    if found:
        return active == 0
    return error == ERROR_FILE_NOT_FOUND and my_session is not None and job_session == my_session


# --- the real OS layer --------------------------------------------------------------------

class NativeLayer:
    """The real system effects: ``userenv`` and ``kernel32`` through ``ctypes``, and ``icacls.exe``.

    Not used by any test that runs by default: creating a profile or running ``icacls`` changes the
    host and a crash leaks both.
    """

    def __init__(self):
        import ctypes  # noqa: F401  (fails at once on a platform without it)
        self._ct = ctypes
        self._job: TreeJob | None = None  # the Job Object of the running command (Requirement 23.8)
        self._job_name = ""  # the name that ``new_job`` made for the launch that is about to start
        self._child = None  # the PROCESS_INFORMATION of the child until its exit is confirmed (its handle stays open)
        self.on_assigned = None  # called once the inner job took the child (``run_sandboxed`` clears the pending flag)

    def new_job(self) -> dict:
        """The record of the next launch's Job Object: a name with a fresh generation, and this session. It is the
        caller's to write to the journal before ``create_process``."""
        import uuid

        self._job_name = tree_job_name(uuid.uuid4().hex)
        return {"name": self._job_name, "session": self.session()}

    def session(self) -> int | None:
        """The session of this process, or ``None`` when it cannot be read."""
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        number = wintypes.DWORD()
        kernel.GetCurrentProcessId.restype = wintypes.DWORD
        kernel.ProcessIdToSessionId.restype = wintypes.BOOL
        kernel.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ct.POINTER(wintypes.DWORD)]
        if not kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ct.byref(number)):
            return None
        return int(number.value)

    # the process tree
    def kill_tree(self) -> None:
        """Terminate the Job Object of the command and everything in it, and wait until it is empty. The child that
        ``create_process`` made counts on its own until its exit is confirmed through its handle: an empty inner job
        says nothing about a child that it never took. Raises ``OSError`` when a process is left after the bounded
        waits. No job and no such child: nothing to do."""
        job, self._job = self._job, None
        left = False
        try:
            if job is not None and not job.terminate():
                left = True
        finally:
            if job is not None:
                job.close()
        if not self._settle_child():
            left = True
        if left:
            raise OSError("a process of the command is still alive")

    def child_gone(self) -> bool:
        """True when no child of ``create_process`` is outstanding: none was created, or its exit was confirmed."""
        return self._child is None

    def _settle_child(self) -> bool:
        """End the child of ``create_process`` and wait (bounded) for it; close its handle only once its exit is
        confirmed. True when there is no child left to answer for."""
        child = self._child
        if child is None:
            return True
        handle = child.hProcess
        if not handle:  # CreateProcessW never filled it in: nothing was created
            self._child = None
            return True
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.TerminateProcess.argtypes = [ct.c_void_p, wintypes.UINT]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.WaitForSingleObject.argtypes = [ct.c_void_p, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [ct.c_void_p]
        kernel.TerminateProcess(handle, 1)  # an ended process ignores it
        if kernel.WaitForSingleObject(handle, CHILD_EXIT_WAIT_MS) != WAIT_OBJECT_0:
            return False
        kernel.CloseHandle(handle)
        self._child = None
        return True

    def tree_gone(self, job: dict) -> bool:
        """True only when the Job Object of the launch recorded in ``job`` (``name`` and ``session``) is confirmed to
        hold no process (``job_confirms_gone``). A failed open or query is False: a dead launcher or a closed handle
        alone shows nothing (Requirement 23.13)."""
        if not _valid_job(job) or not job["name"].startswith("Local\\RedRabbit-tree-"):
            return False
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenJobObjectW.restype = wintypes.HANDLE
        kernel.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.QueryInformationJobObject.restype = wintypes.BOOL
        kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ct.c_int, ct.c_void_p, wintypes.DWORD,
                                                     ct.c_void_p]
        kernel.CloseHandle.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenJobObjectW(JOB_OBJECT_QUERY, False, job["name"])
        if not handle:
            return job_confirms_gone(found=False, active=None, error=ct.get_last_error(),
                                     job_session=job["session"], my_session=self.session())
        try:
            _limits, accounting = _job_structures()
            info = accounting()
            ok = kernel.QueryInformationJobObject(handle, _JOB_BASIC_ACCOUNTING, ct.byref(info), ct.sizeof(info), None)
            return job_confirms_gone(found=True, active=int(info.ActiveProcesses) if ok else None, error=0,
                                     job_session=job["session"], my_session=None)
        finally:
            kernel.CloseHandle(handle)

    def list_dir(self, path: str) -> list[tuple[str, bool]]:
        """``[(name, is_dir)]`` of one folder, sorted. A link is never followed here; ``inspect`` names it."""
        with os.scandir(path) as entries:
            return sorted((entry.name, entry.is_dir(follow_symlinks=False)) for entry in entries)

    @staticmethod
    def _lstat(path: str):
        return os.lstat(path)

    def inspect(self, path: str) -> str:
        """``"reparse"`` for a reparse point (``FILE_ATTRIBUTE_REPARSE_POINT`` from ``lstat``: a link, a junction,
        a mount point or any other), ``"protected"`` for an object whose DACL is protected (inheritance disabled),
        else ``"plain"`` (Requirement 23.11). Reads only; raises ``OSError`` when the state cannot be read."""
        st = self._lstat(path)
        if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(st.st_mode):
            return "reparse"
        if self._raw(path)[0] & FILE_ATTRIBUTE_REPARSE_POINT:  # a tag that ``lstat`` resolved before it returned
            return "reparse"
        return "protected" if self._dacl_protected(path) else "plain"

    def inspect_root(self, path: str) -> str:
        """``inspect`` for an interpreter root: ``"reparse"`` only for a name surrogate (a symbolic link or a junction,
        from ``lstat`` or from the raw attributes and tag), which redirects the name to another object. A root with
        another kind of reparse tag (a cloud placeholder, for one) names itself and is granted by name as trunk
        did. Reads only; raises ``OSError`` when the state cannot be read."""
        st = self._lstat(path)
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) & REPARSE_TAG_NAME_SURROGATE:
            return "reparse"
        attributes, tag, _ident = self._raw(path)
        if attributes & FILE_ATTRIBUTE_REPARSE_POINT and tag & REPARSE_TAG_NAME_SURROGATE:
            return "reparse"
        return "protected" if self._dacl_protected(path) else "plain"

    def identity(self, path: str):
        """The identity of the object at ``path`` and of each of its ancestors (volume serial number and file
        index, read from a handle that does not follow a link). The object must be readable; an ancestor that
        cannot be opened counts as ``None``. Equal values at two moments name the same objects."""
        chain = [self._raw(path)[2]]
        current = ntpath.normpath(path)
        while True:
            parent = ntpath.dirname(current)
            if not parent or parent == current:
                break
            try:
                chain.append(self._raw(parent)[2])
            except OSError:
                chain.append(None)
            current = parent
        return tuple(chain)

    @contextlib.contextmanager
    def hold(self, path: str):
        """Open ``path`` for the ACE (read control and write DAC) without following a link and without
        ``FILE_SHARE_DELETE``, and keep it open while the grant names it: the object cannot be deleted or renamed to
        another place meanwhile. Yields the handle, which ``grant_held`` takes. Raises ``OSError`` when it cannot be
        opened."""
        handle = self._open_raw(path, access=FILE_READ_ATTRIBUTES | READ_CONTROL | WRITE_DAC)
        try:
            yield handle
        finally:
            self._ct.WinDLL("kernel32", use_last_error=True).CloseHandle(self._ct.c_void_p(handle))

    def _open_raw(self, path: str, share: int = 0x3, access: int = FILE_READ_ATTRIBUTES) -> int:
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.restype = ct.c_void_p
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ct.c_void_p, wintypes.DWORD,
                           wintypes.DWORD, ct.c_void_p]
        handle = create(path, access, share, None, OPEN_EXISTING,
                        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, None)
        if handle is None or handle == ct.c_void_p(-1).value:
            error = ct.get_last_error()
            raise (PermissionError if error == ERROR_ACCESS_DENIED else OSError)(f"CreateFileW failed: {error}")
        return handle

    def _raw(self, path: str) -> tuple[int, int, tuple[int, int]]:
        """``(attributes, reparse tag, (volume serial number, file index))`` of the object at ``path`` itself,
        read from a handle opened with ``FILE_FLAG_OPEN_REPARSE_POINT``: nothing is followed and nothing is
        resolved before the attributes are read. Raises ``OSError``."""
        ct = self._ct
        handle = self._open_raw(path, 0x7)
        try:
            return self._handle_info(handle)
        finally:
            kernel = ct.WinDLL("kernel32", use_last_error=True)
            kernel.CloseHandle.argtypes = [ct.c_void_p]
            kernel.CloseHandle(ct.c_void_p(handle))

    def held_state(self, held, root: bool = False) -> tuple[str, tuple[int, int]]:
        """``(kind, (volume serial number, file index))`` of the object behind the open handle ``held``, read on that
        handle (``GetFileInformationByHandle``, the reparse tag, and the DACL control through ``GetSecurityInfo``): no
        pathname is opened, so the answer is about the very object that ``grant_held`` or ``revoke_held`` change.
        ``kind`` follows ``held_kind``. Raises ``OSError``."""
        attributes, tag, ident = self._handle_info(held)
        return held_kind(attributes, tag, self._held_protected(held), root), ident

    def _handle_info(self, handle) -> tuple[int, int, tuple[int, int]]:
        """``(attributes, reparse tag, (volume serial number, file index))`` of the object behind ``handle``."""
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        ByHandle = by_handle_structure()

        class TagInfo(ct.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

        info, tag = ByHandle(), TagInfo()
        kernel.GetFileInformationByHandle.argtypes = [ct.c_void_p, ct.c_void_p]
        kernel.GetFileInformationByHandle.restype = wintypes.BOOL
        if not kernel.GetFileInformationByHandle(ct.c_void_p(handle), ct.byref(info)):
            raise OSError(f"GetFileInformationByHandle failed: {ct.get_last_error()}")
        kernel.GetFileInformationByHandleEx.argtypes = [ct.c_void_p, ct.c_int, ct.c_void_p, wintypes.DWORD]
        kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        reparse = bool(info.attributes & FILE_ATTRIBUTE_REPARSE_POINT)
        if reparse and not kernel.GetFileInformationByHandleEx(ct.c_void_p(handle), FILE_ATTRIBUTE_TAG_INFO_CLASS,
                                                               ct.byref(tag), ct.sizeof(tag)):
            raise OSError(f"GetFileInformationByHandleEx failed: {ct.get_last_error()}")
        return (int(info.attributes), int(tag.tag) if reparse else 0,
                (int(info.volume), (int(info.index_high) << 32) | int(info.index_low)))

    def _held_dacl(self, held):
        """``(advapi32, kernel32, dacl pointer, descriptor pointer)`` of the object behind ``held``, read with
        ``GetSecurityInfo`` on that handle. The caller frees the descriptor with ``LocalFree``."""
        ct = self._ct
        from ctypes import wintypes
        advapi = ct.WinDLL("advapi32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        advapi.GetSecurityInfo.restype = wintypes.DWORD
        advapi.GetSecurityInfo.argtypes = [ct.c_void_p, ct.c_int, wintypes.DWORD, ct.c_void_p, ct.c_void_p,
                                           ct.POINTER(ct.c_void_p), ct.c_void_p, ct.POINTER(ct.c_void_p)]
        kernel.LocalFree.argtypes = [ct.c_void_p]
        dacl, descriptor = ct.c_void_p(), ct.c_void_p()
        # SE_FILE_OBJECT = 1, DACL_SECURITY_INFORMATION = 4
        status = advapi.GetSecurityInfo(ct.c_void_p(held), 1, 4, None, None, ct.byref(dacl), None,
                                        ct.byref(descriptor))
        if status != 0:
            raise OSError(f"GetSecurityInfo failed: {status}")
        return advapi, kernel, dacl, descriptor

    def _held_protected(self, held) -> bool:
        """True when the DACL of the object behind ``held`` is protected (``SE_DACL_PROTECTED``), read on the handle."""
        ct = self._ct
        from ctypes import wintypes
        advapi, kernel, _dacl, descriptor = self._held_dacl(held)
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
            advapi.GetSecurityDescriptorControl.argtypes = [ct.c_void_p, ct.POINTER(wintypes.WORD),
                                                            ct.POINTER(wintypes.DWORD)]
            if not advapi.GetSecurityDescriptorControl(descriptor, ct.byref(control), ct.byref(revision)):
                raise OSError(f"GetSecurityDescriptorControl failed: {ct.get_last_error()}")
            return bool(control.value & SE_DACL_PROTECTED)
        finally:
            if descriptor.value:
                kernel.LocalFree(descriptor)

    def _dacl_protected(self, path: str) -> bool:
        """True when the security descriptor of ``path`` has ``SE_DACL_PROTECTED``. A read of the descriptor only."""
        ct = self._ct
        from ctypes import wintypes
        advapi = ct.WinDLL("advapi32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        get = advapi.GetNamedSecurityInfoW
        get.restype = wintypes.DWORD
        get.argtypes = [wintypes.LPCWSTR, ct.c_int, wintypes.DWORD, ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_void_p),
                        ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_void_p)]
        dacl, descriptor = ct.c_void_p(), ct.c_void_p()
        status = get(path, 1, 4, None, None, ct.byref(dacl), None, ct.byref(descriptor))  # SE_FILE_OBJECT, DACL
        if status != 0:
            raise OSError(f"GetNamedSecurityInfoW failed: {status}")
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
            advapi.GetSecurityDescriptorControl.argtypes = [ct.c_void_p, ct.POINTER(wintypes.WORD),
                                                            ct.POINTER(wintypes.DWORD)]
            if not advapi.GetSecurityDescriptorControl(descriptor, ct.byref(control), ct.byref(revision)):
                raise OSError(f"GetSecurityDescriptorControl failed: {ct.get_last_error()}")
            return bool(control.value & SE_DACL_PROTECTED)
        finally:
            kernel.LocalFree.argtypes = [ct.c_void_p]
            kernel.LocalFree(descriptor)

    def _is_link(self, path: str) -> bool:
        """True for a symbolic link or a junction: ``icacls`` then gets ``/L`` and acts on the link itself, never on
        its target (Requirement 23.11). A path that does not exist is no link; any other ``lstat`` error raises."""
        try:
            st = self._lstat(path)
        except FileNotFoundError:
            return False
        return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in (IO_REPARSE_TAG_SYMLINK,
                                                                                 IO_REPARSE_TAG_MOUNT_POINT)

    def _link_flag(self, path: str) -> list[str]:
        return ["/L"] if self._is_link(path) else []

    # profile
    def create_profile(self, name: str) -> str:
        ct = self._ct
        from ctypes import wintypes
        userenv = ct.WinDLL("userenv", use_last_error=True)
        advapi = ct.WinDLL("advapi32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        sid = ct.c_void_p()
        create = userenv.CreateAppContainerProfile
        create.restype = ct.c_long
        create.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ct.c_void_p,
                           wintypes.DWORD, ct.POINTER(ct.c_void_p)]
        hr = create(name, name, "Red Rabbit proof isolation", None, 0, ct.byref(sid))
        if (hr & 0xFFFFFFFF) == ERROR_ALREADY_EXISTS_HRESULT:
            derive = userenv.DeriveAppContainerSidFromAppContainerName
            derive.restype = ct.c_long
            derive.argtypes = [wintypes.LPCWSTR, ct.POINTER(ct.c_void_p)]
            hr = derive(name, ct.byref(sid))
        if hr != 0:
            raise OSError(f"CreateAppContainerProfile failed: {hr & 0xFFFFFFFF:#x}")
        text = wintypes.LPWSTR()
        conv = advapi.ConvertSidToStringSidW
        conv.argtypes = [ct.c_void_p, ct.POINTER(wintypes.LPWSTR)]
        if not conv(sid, ct.byref(text)):
            raise OSError("ConvertSidToStringSidW failed")
        value = text.value
        kernel.LocalFree.argtypes = [ct.c_void_p]
        kernel.LocalFree(text)
        advapi.FreeSid.argtypes = [ct.c_void_p]
        advapi.FreeSid(sid)
        return value

    def delete_profile(self, name: str) -> None:
        ct = self._ct
        from ctypes import wintypes
        userenv = ct.WinDLL("userenv", use_last_error=True)
        delete = userenv.DeleteAppContainerProfile
        delete.restype = ct.c_long
        delete.argtypes = [wintypes.LPCWSTR]
        hr = delete(name)
        if hr != 0 and (hr & 0xFFFFFFFF) != 0x80070002:  # not found is fine
            raise OSError(f"DeleteAppContainerProfile failed: {hr & 0xFFFFFFFF:#x}")

    # ACLs
    @staticmethod
    def _icacls(args: list[str]) -> str:
        import subprocess
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
        done = subprocess.run([exe, *args], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=300, check=False)
        if done.returncode != 0:
            raise OSError(f"icacls exited with {done.returncode}")
        return done.stdout

    def grant(self, path: str, sid: str, rights: str) -> None:
        """Hold ``path`` and apply the ACE through that handle (``grant_held``): the name is opened once, never twice."""
        with self.hold(path) as held:
            self.grant_held(held, sid, rights)

    def grant_held(self, held: int, sid: str, rights: str) -> None:
        """Add an allow ACE for ``sid`` to the DACL of the object behind the open handle ``held`` and write it back
        with ``SetSecurityInfo`` on that handle (no pathname is resolved, so a name swapped after the check cannot
        redirect it; Windows hands an inheritable entry down to the existing children as it does for a named set).
        Raises ``OSError`` on any failure; the rights word is one of this module's three."""
        mask, inherit = rights_mask(rights)
        self._set_entry(held, sid, mask, 1, inherit)  # GRANT_ACCESS

    def revoke_held(self, held: int, sid: str) -> None:
        """Remove every explicit ACE for ``sid`` from the DACL of the object behind ``held`` and write it back with
        ``SetSecurityInfo`` on that handle (``REVOKE_ACCESS``; the inherited copies on the children are recomputed as
        for a named set). Raises ``OSError`` on any failure."""
        self._set_entry(held, sid, 0, 4, 0)  # REVOKE_ACCESS

    def present_held(self, held: int, sid: str) -> bool:
        """True when the DACL of the object behind ``held`` still has an entry, explicit or inherited, for ``sid``
        (``acl_names_sid`` on the bytes that ``GetSecurityInfo`` returned for that handle). Raises ``OSError`` when the
        DACL cannot be read or holds an entry that the check does not read: never "clean" by guess."""
        ct = self._ct
        from ctypes import wintypes
        advapi, kernel, dacl, descriptor = self._held_dacl(held)
        sid_ptr = ct.c_void_p()
        try:
            if not dacl.value:
                return False  # a NULL DACL names no SID
            advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ct.POINTER(ct.c_void_p)]
            if not advapi.ConvertStringSidToSidW(sid, ct.byref(sid_ptr)):
                raise OSError("ConvertStringSidToSidW failed")
            advapi.GetLengthSid.restype = wintypes.DWORD
            advapi.GetLengthSid.argtypes = [ct.c_void_p]
            sid_bytes = ct.string_at(sid_ptr.value, advapi.GetLengthSid(sid_ptr))
            size = struct.unpack_from("<H", ct.string_at(dacl.value, 8), 2)[0]
            try:
                return acl_names_sid(ct.string_at(dacl.value, size), sid_bytes)
            except ValueError:
                raise OSError("the DACL cannot be read") from None
        finally:
            for pointer in (sid_ptr, descriptor):
                if pointer.value:
                    kernel.LocalFree(pointer)

    def _set_entry(self, held: int, sid: str, mask: int, mode: int, inherit: int) -> None:
        """Merge one ``EXPLICIT_ACCESS`` for ``sid`` into the DACL of the object behind ``held`` and write the result
        with ``SetSecurityInfo`` on that handle. Raises ``OSError`` on any failure."""
        ct = self._ct
        from ctypes import wintypes

        class TRUSTEE(ct.Structure):
            _fields_ = [("pMultipleTrustee", ct.c_void_p), ("MultipleTrusteeOperation", ct.c_int),
                        ("TrusteeForm", ct.c_int), ("TrusteeType", ct.c_int), ("ptstrName", ct.c_void_p)]

        class EXPLICIT_ACCESS(ct.Structure):
            _fields_ = [("grfAccessPermissions", wintypes.DWORD), ("grfAccessMode", ct.c_int),
                        ("grfInheritance", wintypes.DWORD), ("Trustee", TRUSTEE)]

        advapi, kernel, old_acl, descriptor = self._held_dacl(held)
        sid_ptr, new_acl = ct.c_void_p(), ct.c_void_p()
        advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ct.POINTER(ct.c_void_p)]
        advapi.SetEntriesInAclW.restype = wintypes.DWORD
        advapi.SetEntriesInAclW.argtypes = [wintypes.ULONG, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_void_p)]
        advapi.SetSecurityInfo.restype = wintypes.DWORD
        advapi.SetSecurityInfo.argtypes = [ct.c_void_p, ct.c_int, wintypes.DWORD, ct.c_void_p, ct.c_void_p,
                                           ct.c_void_p, ct.c_void_p]
        try:
            if not advapi.ConvertStringSidToSidW(sid, ct.byref(sid_ptr)):
                raise OSError("ConvertStringSidToSidW failed")
            # TRUSTEE_IS_SID = 0
            access = EXPLICIT_ACCESS(mask, mode, inherit, TRUSTEE(None, 0, 0, 0, sid_ptr))
            status = advapi.SetEntriesInAclW(1, ct.byref(access), old_acl, ct.byref(new_acl))
            if status != 0:
                raise OSError(f"SetEntriesInAclW failed: {status}")
            # SE_FILE_OBJECT = 1, DACL_SECURITY_INFORMATION = 4
            status = advapi.SetSecurityInfo(ct.c_void_p(held), 1, 4, None, None, new_acl, None)
            if status != 0:
                raise OSError(f"SetSecurityInfo failed: {status}")
        finally:
            for pointer in (new_acl, descriptor, sid_ptr):
                if pointer.value:
                    kernel.LocalFree(pointer)

    def revoke(self, path: str, sid: str) -> None:
        self._icacls([path, "/remove", f"*{sid}", "/Q", *self._link_flag(path)])

    def grant_present(self, path: str, sid: str) -> bool:
        """True when the ACL of ``path`` still names ``sid``. A read that fails raises: the path is then not
        verified clean, also when it is gone (Requirement 23.12)."""
        return grant_present_text(self._icacls([path, *self._link_flag(path)]), sid)

    def app_packages_can_read(self, path: str) -> bool:
        try:
            text = self._icacls([path])
        except OSError:
            return False
        return app_packages_can_read_text(text, is_dir=not os.path.isfile(path), path=path)

    def pid_alive(self, pid: int) -> bool | None:
        """``True`` while the process runs, ``False`` only when Windows says there is no such process or that it
        ended, ``None`` (unknown) when the lookup itself fails: a failed lookup is never a dead launcher."""
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ct.c_void_p
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.WaitForSingleObject.argtypes = [ct.c_void_p, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [ct.c_void_p]
        handle = kernel.OpenProcess(0x00101000, False, int(pid))  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return pid_state_after_open(ct.get_last_error())
        try:
            return pid_state_after_wait(kernel.WaitForSingleObject(handle, 0))
        finally:
            kernel.CloseHandle(handle)

    def create_process(self, command: list[str], cwd: str, sid: str) -> int:
        ct = self._ct
        from ctypes import wintypes
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        advapi = ct.WinDLL("advapi32", use_last_error=True)

        class SECURITY_CAPABILITIES(ct.Structure):
            _fields_ = [("AppContainerSid", ct.c_void_p), ("Capabilities", ct.c_void_p),
                        ("CapabilityCount", wintypes.DWORD), ("Reserved", wintypes.DWORD)]

        class STARTUPINFOW(ct.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
                        ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                        ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD), ("dwXSize", wintypes.DWORD),
                        ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                        ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD),
                        ("cbReserved2", wintypes.WORD), ("lpReserved2", ct.c_void_p),
                        ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE),
                        ("hStdError", wintypes.HANDLE)]

        class STARTUPINFOEXW(ct.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ct.c_void_p)]

        class PROCESS_INFORMATION(ct.Structure):
            _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                        ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

        pointer = ct.c_void_p()
        advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ct.POINTER(ct.c_void_p)]
        if not advapi.ConvertStringSidToSidW(sid, ct.byref(pointer)):
            raise OSError("ConvertStringSidToSidW failed")
        caps = SECURITY_CAPABILITIES(pointer, None, 0, 0)
        size = ct.c_size_t(0)
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ct.byref(size))
        buffer = ct.create_string_buffer(size.value)
        kernel.InitializeProcThreadAttributeList.argtypes = [ct.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                             ct.POINTER(ct.c_size_t)]
        if not kernel.InitializeProcThreadAttributeList(buffer, 1, 0, ct.byref(size)):
            raise OSError("InitializeProcThreadAttributeList failed")
        try:
            kernel.UpdateProcThreadAttribute.argtypes = [ct.c_void_p, wintypes.DWORD, ct.c_size_t,
                                                         ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_void_p]
            if not kernel.UpdateProcThreadAttribute(buffer, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                                    ct.byref(caps), ct.sizeof(caps), None, None):
                raise OSError("UpdateProcThreadAttribute failed")
            info = STARTUPINFOEXW()
            info.StartupInfo.cb = ct.sizeof(info)
            info.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            kernel.GetStdHandle.restype = wintypes.HANDLE
            handles = [kernel.GetStdHandle(h) for h in STD_HANDLES]
            info.StartupInfo.hStdInput, info.StartupInfo.hStdOutput, info.StartupInfo.hStdError = handles
            info.lpAttributeList = ct.cast(buffer, ct.c_void_p)
            proc = PROCESS_INFORMATION()
            line = ct.create_unicode_buffer(_quote_command(command))
            kernel.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ct.c_void_p, ct.c_void_p,
                                              wintypes.BOOL, wintypes.DWORD, ct.c_void_p, wintypes.LPCWSTR,
                                              ct.c_void_p, ct.POINTER(PROCESS_INFORMATION)]
            # The command starts suspended, joins a Job Object of the launcher (nested in procguard's job)
            # and only then runs, so everything it starts is in that job and ``kill_tree`` ends it all
            # before a grant is removed (Requirement 23.8). Until the job took it, only its own handle can show that
            # it ended: the structure is ours before CreateProcessW fills it, so an interrupt at any point after the
            # creation (KeyboardInterrupt and SystemExit included) still leaves the handle to ``kill_tree``.
            self._job = TreeJob(self._job_name or tree_job_name(sid))
            self._job_name = ""
            self._child = proc
            ok = kernel.CreateProcessW(None, line, None, None, True,
                                       EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED,
                                       None, cwd, ct.byref(info), ct.byref(proc))
            if not ok:
                self._child = None  # nothing was created
                raise OSError(f"CreateProcessW failed: {ct.get_last_error()}")
            try:
                self._job.assign(proc.hProcess)
                hook = self.on_assigned
                if callable(hook):
                    try:
                        hook()  # the job took the child: its pending state can go (a failure keeps it, fail closed)
                    except Exception:  # noqa: BLE001
                        pass
                kernel.ResumeThread.argtypes = [wintypes.HANDLE]
                kernel.ResumeThread.restype = wintypes.DWORD
                if kernel.ResumeThread(proc.hThread) == 0xFFFFFFFF:
                    raise OSError(f"ResumeThread failed: {ct.get_last_error()}")
                kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                kernel.WaitForSingleObject.restype = wintypes.DWORD
                if kernel.WaitForSingleObject(proc.hProcess, 0xFFFFFFFF) != WAIT_OBJECT_0:
                    raise OSError(f"WaitForSingleObject failed: {ct.get_last_error()}")
                code = wintypes.DWORD(1)
                kernel.GetExitCodeProcess(proc.hProcess, ct.byref(code))
            except BaseException:
                self._settle_child()  # end it and wait, bounded; the handle closes only once its exit is confirmed
                raise
            finally:
                if proc.hThread:
                    kernel.CloseHandle(proc.hThread)
            kernel.CloseHandle(proc.hProcess)  # the wait above saw it end
            self._child = None
            return int(code.value)
        finally:
            kernel.DeleteProcThreadAttributeList(buffer)
            kernel.LocalFree(pointer)


def _quote_command(command: list[str]) -> str:
    import subprocess
    return subprocess.list2cmdline([str(c) for c in command])


CREATE_SUSPENDED = 0x00000004
CHILD_EXIT_WAIT_MS = 10000  # how long a child that was ended is waited for before it counts as not confirmed
JOB_OBJECT_QUERY = 0x0004
ERROR_FILE_NOT_FOUND = 2


def tree_job_name(generation: str) -> str:
    """The name of the Job Object of one launch: ``generation`` is unique to that launch (``NativeLayer.new_job``),
    and the name is written to the journal, with the session, before the launch. A later sweep opens it by that
    name to see whether the tree of a dead launcher is gone."""
    return "Local\\RedRabbit-tree-" + str(generation)

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_BASIC_ACCOUNTING = 1
_JOB_EXTENDED_LIMITS = 9


def _job_structures():
    import ctypes
    from ctypes import wintypes

    class BasicLimit(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class ExtendedLimit(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimit), ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class BasicAccounting(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    return ExtendedLimit, BasicAccounting


class TreeJob:
    """A Job Object of the launcher, kill on close, that holds the command and everything it starts
    (Requirement 23.8). It nests inside ``procguard``'s job, so that job still owns the whole tree.

    Only a Job Object: it makes no profile, changes no ACL and runs no ``icacls``.
    """

    def __init__(self, name: str | None = None):
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                ctypes.c_void_p]
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.restype = wintypes.BOOL
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        self._k = k
        self._limits, self._accounting = _job_structures()
        handle = k.CreateJobObjectW(None, name)
        if not handle:
            raise OSError(f"CreateJobObjectW failed: {ctypes.get_last_error()}")
        self._handle = handle
        limits = self._limits()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(handle, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(f"SetInformationJobObject failed: {error}")

    def assign(self, process_handle) -> None:
        if not self._handle or not self._k.AssignProcessToJobObject(self._handle, process_handle):
            raise OSError(f"AssignProcessToJobObject failed: {self._ct.get_last_error()}")

    def active(self) -> int:
        """The number of live processes in the job (0 once closed). Raises ``OSError`` when the query fails:
        a failed query is never "no process"."""
        if not self._handle:
            return 0
        info = self._accounting()
        if not self._k.QueryInformationJobObject(self._handle, _JOB_BASIC_ACCOUNTING, self._ct.byref(info),
                                                 self._ct.sizeof(info), None):
            raise OSError(f"QueryInformationJobObject failed: {self._ct.get_last_error()}")
        return int(info.ActiveProcesses)

    def terminate(self) -> bool:
        """Kill every process of the job and wait until none is left. True when the job is empty."""
        if not self._handle:
            return True
        self._k.TerminateJobObject(self._handle, 1)
        deadline = time.monotonic() + TREE_KILL_WAIT_SECONDS
        while self.active() and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.active() == 0

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            self._k.CloseHandle(handle)  # kill on close is the backstop


# --- the probe ----------------------------------------------------------------------------

def probe() -> tuple[str, str]:
    """``("appcontainer+icacls", "")`` when the pieces exist, else ``("", why)``.

    Reads only: it looks for ``CreateAppContainerProfile`` in ``userenv.dll`` and for ``icacls.exe``.
    It creates no profile and runs no ``icacls``.
    """
    if sys.platform != "win32":
        return "", f"not Windows: {sys.platform}"
    try:
        import ctypes
        userenv = ctypes.WinDLL("userenv")
        getattr(userenv, "CreateAppContainerProfile")
        getattr(userenv, "DeleteAppContainerProfile")
    except (OSError, AttributeError) as exc:
        return "", f"AppContainer functions are not available: {type(exc).__name__}"
    icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    if not os.path.isfile(icacls):
        return "", "icacls.exe was not found"
    return "appcontainer+icacls", ""
