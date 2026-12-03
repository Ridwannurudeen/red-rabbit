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
   written to the journal **before** ``icacls`` runs, so a crash between the two is still swept.
4. ``CreateProcessW`` with ``PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES``, suspended, into a Job Object of
   the launcher (``TreeJob``, nested in ``procguard``'s job; the child inherits the three standard handles),
   resume, wait, take its exit code.
5. In ``finally``: kill the whole tree of the command (``kill_tree``), remove every grant and the profile,
   check each removed path, and mark the journal.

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

import json
import ntpath
import os
import re
import sys
import time

PROFILE_PREFIX = "redrabbit-proof-"
JOURNAL_VERSION = 1
_RUN_ID = re.compile(r"[a-z0-9]{1,32}\Z")
RIGHTS_READ = "(OI)(CI)(RX)"
RIGHTS_SELF = "(RX)"  # the object itself, no inheritance: nothing below it is rewritten (Requirement 23.10)
RIGHTS_MODIFY = "(OI)(CI)(M)"
MAX_GRANTS = 4096
TREE_KILL_WAIT_SECONDS = 10.0
ALL_APP_PACKAGES = "S-1-15-2-1"
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESTDHANDLES = 0x00000100
ERROR_ALREADY_EXISTS_HRESULT = 0x800700B7
STD_HANDLES = (-10, -11, -12)  # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE


class Unavailable(Exception):
    """The mechanism cannot be set up on this machine (blocked profile, missing ACL right)."""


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


def grant_list(plan: dict, layer) -> list[tuple[str, str]]:
    """``[(path, rights)]`` for one run: read and execute on what the interpreter needs (Requirement 23.10),
    the tree and the judge folder; modify on the scratch.

    An interpreter root that ``ALL APPLICATION PACKAGES`` can read already needs nothing. Of the others,
    a root inside another one gets no grant (the inheritable grant of the outer root covers it). A root
    that holds a left-out folder (``plan["interpreter_skip"]``: the base site-packages that a venv does
    not read) is split: the root and each folder on the way down get ``RIGHTS_SELF`` on themselves only,
    each file there ``RIGHTS_SELF``, each other folder ``RIGHTS_READ``, and the left-out folder nothing,
    so no grant walks it. A left-out folder that is a root or holds one is not left out.

    Pure apart from ``layer.app_packages_can_read`` and ``layer.list_dir`` (only for a split folder).
    Never grants a path twice. Raises ``Unavailable`` for a folder that cannot be listed or for more
    than ``MAX_GRANTS`` grants.
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(path: str, rights: str) -> None:
        key = _key(path)
        if key not in seen:
            seen.add(key)
            out.append((path, rights))
            if len(out) > MAX_GRANTS:
                raise Unavailable(f"the interpreter would need more than {MAX_GRANTS} grants")

    need = [path for path in [*plan.get("interpreter_roots", ()), *plan.get("system_roots", ())]
            if not layer.app_packages_can_read(path)]
    need_keys = [_key(path) for path in need]
    skips = {_key(path) for path in plan.get("interpreter_skip", ()) if isinstance(path, str) and path}
    skips = {s for s in skips if not any(k == s or _below(k, s) for k in need_keys)}

    def cover(folder: str) -> None:
        key = _key(folder)
        if key in skips:
            return
        if not any(_below(s, key) for s in skips):
            add(folder, RIGHTS_READ)
            return
        add(folder, RIGHTS_SELF)
        try:
            entries = layer.list_dir(folder)
        except Exception as exc:  # noqa: BLE001 - a folder the gate cannot list is not granted by guess
            raise Unavailable(f"cannot list a folder of the interpreter: {type(exc).__name__}") from None
        for name, is_dir in entries:
            child = ntpath.join(folder, name)
            if is_dir:
                cover(child)
            elif _key(child) not in skips:
                add(child, RIGHTS_SELF)

    for path, key in zip(need, need_keys):
        if not any(_below(key, other) for other in need_keys):
            cover(path)
    for path in plan.get("read_roots", ()):
        add(path, RIGHTS_READ)
    scratch = plan.get("scratch")
    if scratch:
        add(scratch, RIGHTS_MODIFY)
    return out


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

def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"version": JOURNAL_VERSION, "runs": {}}
    if not isinstance(data, dict) or not isinstance(data.get("runs"), dict):
        return {"version": JOURNAL_VERSION, "runs": {}}
    return data


def _save(path: str, data: dict) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class Journal:
    """``grants.json``: every grant and profile of every run that has not been cleaned up yet.

    Shape: ``{"version": 1, "runs": {<profile>: {"pid": <launcher pid>, "sid": "", "grants": [path, ...]}}}``.
    A run is removed from the file only after every one of its grants and its profile were removed.
    """

    def __init__(self, path: str):
        self.path = path

    def runs(self) -> dict:
        return dict(_load(self.path)["runs"])

    def open_run(self, profile: str, sid: str = "") -> None:
        data = _load(self.path)
        data["runs"][profile] = {"pid": os.getpid(), "sid": sid, "grants": [], "started": time.time()}
        _save(self.path, data)

    def set_sid(self, profile: str, sid: str) -> None:
        data = _load(self.path)
        data["runs"].setdefault(profile, {"pid": os.getpid(), "grants": []})["sid"] = sid
        _save(self.path, data)

    def record_grant(self, profile: str, path: str) -> None:
        """Written before ``icacls`` runs, so a crash after the grant is still swept."""
        data = _load(self.path)
        run = data["runs"].setdefault(profile, {"pid": os.getpid(), "sid": "", "grants": []})
        if path not in run["grants"]:
            run["grants"].append(path)
        _save(self.path, data)

    def keep_grants(self, profile: str, paths: list[str]) -> None:
        """Leave only ``paths`` as the grants of ``profile`` (one write for the whole removal)."""
        data = _load(self.path)
        run = data["runs"].get(profile)
        if run is not None:
            run["grants"] = [p for p in run.get("grants", []) if p in paths]
            _save(self.path, data)

    def close_run(self, profile: str) -> None:
        data = _load(self.path)
        if data["runs"].pop(profile, None) is not None:
            _save(self.path, data)

    def outstanding(self, profile: str) -> list[str]:
        run = _load(self.path)["runs"].get(profile) or {}
        return list(run.get("grants", []))


def grant_present_text(text: str, sid: str) -> bool:
    """True when the ``icacls <path>`` output ``text`` still names the package SID ``sid`` (as a whole SID,
    not as the start of a longer one). Pure."""
    if not isinstance(text, str) or not sid:
        return False
    return re.search(r"(?<![0-9A-Za-z-])" + re.escape(sid) + r"(?![0-9-])", text, re.IGNORECASE) is not None


def remove_run(layer, journal: Journal, profile: str) -> list[str]:
    """Remove every grant and the profile of ``profile``, then check each removed path (Requirement 23.7).

    Returns the errors. A grant that could not be removed, or whose path still names the package SID
    after the profile is deleted, stays in the journal for the next sweep, and so does the run."""
    errors: list[str] = []
    run = journal.runs().get(profile, {})
    sid = run.get("sid", "")
    grants = list(run.get("grants", []))
    left: list[str] = []
    removed: list[str] = []
    for path in grants:
        try:
            if sid:
                layer.revoke(path, sid)
            removed.append(path)
        except Exception as exc:  # noqa: BLE001 - recorded, retried by the next sweep
            errors.append(f"could not remove the grant on {os.path.basename(path)}: {type(exc).__name__}")
            left.append(path)
    try:
        layer.delete_profile(profile)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"could not delete the profile: {type(exc).__name__}")
    if sid:
        for path in removed:  # checked after: the ACL of every removed path no longer names the SID
            try:
                still = bool(layer.grant_present(path, sid))
            except Exception:  # noqa: BLE001 - a path that cannot be checked is not known to be clean
                still = True
            if still:
                errors.append(f"the grant on {os.path.basename(path)} still names the package SID")
                left.append(path)
    if errors:
        if left != grants:
            journal.keep_grants(profile, left)
    else:
        journal.close_run(profile)
    return errors


def sweep(layer, journal: Journal) -> list[str]:
    """Remove the grants and profiles of runs whose launcher is gone. Returns the errors."""
    errors: list[str] = []
    for profile, run in sorted(journal.runs().items()):
        pid = run.get("pid")
        if isinstance(pid, int) and pid != os.getpid() and layer.pid_alive(pid):
            continue  # another run that is still going
        errors += remove_run(layer, journal, profile)
    return errors


def run_sandboxed(plan: dict, command: list[str], layer, journal: Journal) -> tuple[int, list[str], dict]:
    """The whole Windows run: sweep, profile, grants, process, cleanup in ``finally``.

    Returns ``(exit code of the command, cleanup errors, facts)``. Raises ``Unavailable`` when the
    profile or a grant cannot be made (the cleanup still runs first). In ``finally`` the process tree of
    the command is killed (``layer.kill_tree``) before the first grant is removed (Requirement 23.8).
    """
    profile = profile_name(plan["run_id"])
    sweep_errors = sweep(layer, journal)
    journal.open_run(profile)
    started = time.monotonic()
    try:
        try:
            sid = layer.create_profile(profile)
        except Exception as exc:  # noqa: BLE001
            raise Unavailable(f"AppContainer profile refused: {type(exc).__name__}") from None
        journal.set_sid(profile, sid)
        granted = 0
        for path, rights in grant_list(plan, layer):
            journal.record_grant(profile, path)
            try:
                layer.grant(path, sid, rights)
            except Exception as exc:  # noqa: BLE001
                raise Unavailable(f"cannot grant the package SID on {os.path.basename(path)}: "
                                  f"{type(exc).__name__}") from None
            granted += 1
        grant_seconds = round(time.monotonic() - started, 1)
        code = layer.create_process(command, plan["cwd"], sid)
        facts = {"mechanism": "appcontainer+icacls", "profile": profile, "grants": granted,
                 "grant_seconds": grant_seconds, "sweep_errors": len(sweep_errors)}
    finally:
        errors: list[str] = []
        try:
            layer.kill_tree()
        except Exception as exc:  # noqa: BLE001 - the grants are removed all the same
            errors.append(f"the process tree of the command did not end: {type(exc).__name__}")
        errors += remove_run(layer, journal, profile)
    return code, [*sweep_errors, *errors], facts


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

    # the process tree
    def kill_tree(self) -> None:
        """Terminate the Job Object of the command and everything in it, and wait until it is empty.
        Raises ``OSError`` when a process is left after ``TREE_KILL_WAIT_SECONDS``. No job: nothing to do."""
        job, self._job = self._job, None
        if job is None:
            return
        try:
            if not job.terminate():
                raise OSError("a process of the command is still alive")
        finally:
            job.close()

    def list_dir(self, path: str) -> list[tuple[str, bool]]:
        """``[(name, is_dir)]`` of one folder, sorted. A link counts as a file (it is granted on itself)."""
        with os.scandir(path) as entries:
            return sorted((entry.name, entry.is_dir(follow_symlinks=False)) for entry in entries)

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
        self._icacls([path, "/grant", f"*{sid}:{rights}", "/Q"])

    def revoke(self, path: str, sid: str) -> None:
        self._icacls([path, "/remove", f"*{sid}", "/Q"])

    def grant_present(self, path: str, sid: str) -> bool:
        """True when the ACL of ``path`` still names ``sid``. A path that is gone names nothing."""
        try:
            text = self._icacls([path])
        except OSError:
            if not os.path.lexists(path):
                return False
            raise
        return grant_present_text(text, sid)

    def app_packages_can_read(self, path: str) -> bool:
        try:
            text = self._icacls([path])
        except OSError:
            return False
        return app_packages_can_read_text(text, is_dir=not os.path.isfile(path), path=path)

    def pid_alive(self, pid: int) -> bool:
        ct = self._ct
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ct.c_void_p
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        kernel.CloseHandle(ct.c_void_p(handle))
        return True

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
            # before a grant is removed (Requirement 23.8).
            self._job = TreeJob()
            ok = kernel.CreateProcessW(None, line, None, None, True,
                                       EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED,
                                       None, cwd, ct.byref(info), ct.byref(proc))
            if not ok:
                raise OSError(f"CreateProcessW failed: {ct.get_last_error()}")
            try:
                kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
                try:
                    self._job.assign(proc.hProcess)
                except OSError:
                    kernel.TerminateProcess(proc.hProcess, 1)
                    raise
                kernel.ResumeThread.argtypes = [wintypes.HANDLE]
                kernel.ResumeThread.restype = wintypes.DWORD
                if kernel.ResumeThread(proc.hThread) == 0xFFFFFFFF:
                    kernel.TerminateProcess(proc.hProcess, 1)
                    raise OSError(f"ResumeThread failed: {ct.get_last_error()}")
                kernel.WaitForSingleObject(proc.hProcess, 0xFFFFFFFF)
                code = wintypes.DWORD(1)
                kernel.GetExitCodeProcess(proc.hProcess, ct.byref(code))
                return int(code.value)
            finally:
                kernel.CloseHandle(proc.hProcess)
                kernel.CloseHandle(proc.hThread)
        finally:
            kernel.DeleteProcThreadAttributeList(buffer)
            kernel.LocalFree(pointer)


def _quote_command(command: list[str]) -> str:
    import subprocess
    return subprocess.list2cmdline([str(c) for c in command])


CREATE_SUSPENDED = 0x00000004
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

    def __init__(self):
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
        handle = k.CreateJobObjectW(None, None)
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
        """The number of live processes in the job (0 once closed)."""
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
