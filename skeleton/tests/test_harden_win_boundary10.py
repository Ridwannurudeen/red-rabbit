"""Round 10 of the Windows boundary: fakes and pure functions only (no ACL, no profile, no icacls, no process, no
kernel object).

The one blocker of the round 9 review: two runs can share an interpreter root while their journals (and the journal
locks) live in different TEMP folders. Every DACL change therefore needs one lock shared across journals and sessions:
held from the DACL read through the grant write, and from the revoke through the verification and the removal of the
journal entry, in the launcher, in the self-test release and in the gate's ordinary cleanup. Taking that lock is
bounded and fails closed: no grant, and a cleanup keeps its entry.

The machine-wide part of the lock is a fake here (``SharedMutex``): a second ``DaclLock`` on the same fake stands
for another process. The real one (a named kernel mutex) is only tested against a faked ``kernel32``.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from pathlib import Path

import pytest

from redrabbit.hardener import isolation, isolation_windows as wn

from test_harden_win_boundary9 import (JOB, OTHER, OTHER_PID, RUN, SID_OLD, FakeDll, Layer, Race, area,  # noqa: F401
                                       entry_of, plan_for, write_entry)


class SharedMutex:
    """A fake named kernel mutex: one owner at a time, a bounded wait. Each ``DaclLock`` that is given the same
    ``SharedMutex`` stands for one process of the same user."""

    def __init__(self):
        self._lock = threading.Lock()
        self.taken = 0

    def acquire(self, timeout):
        ok = self._lock.acquire(timeout=max(0.0, timeout))
        self.taken += bool(ok)
        return ok

    def release(self):
        self._lock.release()


class KernelNamespaces:
    """A fake ``kernel32`` that tells session-local names from global ones. A ``Local\\`` name is a different mutex
    in each Windows session, a ``Global\\`` name is one mutex for all. The session of a call is the one its thread
    entered with ``session`` (a thread stands for a logon session here)."""

    def __init__(self):
        self._here = threading.local()
        self._made: dict = {}
        self._handles: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self.created: list[str] = []
        self.refuse_global = False

    def session(self, name):
        self._here.name = name

    def _create(self, attrs, owned, name):
        with self._guard:
            self.created.append(name)
            if self.refuse_global and name.startswith("Global\\"):
                return 0
            key = name if name.startswith("Global\\") else (getattr(self._here, "name", None), name)
            lock = self._made.setdefault(key, threading.Lock())
            handle = len(self._handles) + 100
            self._handles[handle] = lock
            return handle

    def _wait(self, handle, ms):
        return 0 if self._handles[handle].acquire(timeout=ms / 1000.0) else 0x102

    def _release(self, handle):
        self._handles[handle].release()
        return 1

    def dll(self):
        return FakeDll(CreateMutexW=self._create, WaitForSingleObject=self._wait, ReleaseMutex=self._release)

    def install(self, monkeypatch):
        monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: self.dll(), raising=False)
        return self


class HeldElsewhere:
    """The mutex of a run that never lets go (or one that takes longer than the wait)."""

    def __init__(self):
        self.asked: list[float] = []

    def acquire(self, timeout):
        self.asked.append(timeout)
        time.sleep(min(timeout, 0.05))
        return False

    def release(self):
        raise AssertionError("released a lock that was never taken")


@pytest.fixture(autouse=True)
def machine(monkeypatch):
    """This process's DACL lock on a fake machine-wide mutex (never a real kernel object)."""
    shared = SharedMutex()
    if hasattr(wn, "DaclLock"):
        monkeypatch.setattr(wn, "_DACL_LOCK", wn.DaclLock(shared))
    return shared


def another_process_can_take(machine) -> bool:
    """Whether another process (another ``DaclLock`` on the same machine mutex) could change a DACL right now. Before
    the fix there is no such lock: nothing stops it."""
    if not hasattr(wn, "DaclLock"):
        return True
    try:
        with wn.DaclLock(machine).held():
            return True
    except wn.JournalError:
        return False


# --- the race across journals ------------------------------------------------------------------------------

def test_a_grant_and_a_cleanup_with_different_journals_cannot_write_back_a_removed_sid_and_lose_the_entry(tmp_path):
    """The run 9 race, with the cleanup and the grant on two journal paths (two TEMP folders, two journal locks) and
    one shared interpreter root."""
    for name in ("temp-a", "temp-b"):
        (tmp_path / name).mkdir()
    earlier = str(tmp_path / "temp-a" / "rr-proof-grants.json")
    later = str(tmp_path / "temp-b" / "rr-proof-grants.json")
    root = str(tmp_path / "py")
    layer = Race(root)
    layer.dacl[layer.name(root)] = {SID_OLD}
    write_entry(earlier, OTHER, pid=OTHER_PID, grants=[root], ids={root: list(layer.name(root))})
    out: list = []
    cleanup = threading.Thread(target=lambda: out.append(wn.remove_run(layer, wn.Journal(earlier), OTHER)))
    cleanup.start()
    assert layer.in_revoke.wait(5.0)
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(later))
    cleanup.join(30)
    assert not cleanup.is_alive() and out
    entry = entry_of(earlier, OTHER)
    restored = SID_OLD in layer.dacl[layer.name(root)]
    assert not (restored and (entry is None or root not in entry["grants"])), \
        "the grant wrote the removed SID back and the cleanup dropped its entry"
    assert not restored and entry is None and out == [[]]
    assert entry_of(later) is None  # the later run cleaned up after itself as well


class Probe(Layer):
    """Records, at every DACL read and write, whether another process could take the DACL lock."""

    def __init__(self, machine, **kw):
        super().__init__(**kw)
        self.machine = machine
        self.free: list[tuple[str, bool]] = []

    def _note(self, what):
        self.free.append((what, another_process_can_take(self.machine)))

    def held_state(self, held, root=False):
        self._note("held_state")
        return super().held_state(held, root)

    def grant_held(self, held, sid, rights):
        self._note("grant_held")
        super().grant_held(held, sid, rights)

    def revoke_held(self, held, sid):
        self._note("revoke_held")
        super().revoke_held(held, sid)

    def present_held(self, held, sid):
        self._note("present_held")
        return super().present_held(held, sid)


@pytest.fixture
def short_wait(monkeypatch):
    monkeypatch.setattr(wn, "DACL_LOCK_WAIT_SECONDS", 0.05, raising=False)
    monkeypatch.setattr(wn, "LOCK_WAIT_SECONDS", 0.05)


def _noting_drop(monkeypatch, machine, free):
    original = wn.Journal.drop_verified

    def drop_verified(self, profile, paths, seen):
        free.append(("drop_verified", another_process_can_take(machine)))
        return original(self, profile, paths, seen)

    monkeypatch.setattr(wn.Journal, "drop_verified", drop_verified)


def test_the_dacl_lock_is_held_from_the_dacl_read_through_the_grant_write(tmp_path, machine, short_wait):
    layer = Probe(machine)
    path = str(tmp_path / "grants.json")
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    grants = [ok for what, ok in layer.free if what in ("held_state", "grant_held")]
    assert grants and not any(grants), "another process could change the DACL inside a grant"


def test_the_dacl_lock_is_held_from_the_revoke_through_verification_and_entry_removal(tmp_path, machine,
                                                                                     short_wait, monkeypatch):
    layer = Probe(machine)
    _noting_drop(monkeypatch, machine, layer.free)
    path = str(tmp_path / "grants.json")
    target = str(tmp_path / "a")
    layer.dacl[layer.name(target)] = {SID_OLD}
    write_entry(path, RUN, grants=[target], ids={target: list(layer.name(target))})
    assert wn.remove_run(layer, wn.Journal(path), RUN) == []
    seen = {what for what, _ in layer.free}
    assert {"revoke_held", "present_held", "drop_verified"} <= seen
    assert not any(ok for _, ok in layer.free), "another process could change the DACL inside the cleanup"
    assert entry_of(path) is None


@pytest.fixture
def gate(tmp_path, area):
    """An OS boundary isolation in its gate cleanup (``release_grants``), with a journal of its own TEMP folder."""

    def make(layer):
        boundary = isolation.OsBoundary(origin_check_required=False, protect_supervisor=False,
                                        platform_probe=lambda: ("appcontainer", "", "win32 test"), runner=None,
                                        platform_name="windows", windows_layer=layer,
                                        grant_journal=str(tmp_path / "grants.json"))
        dirs = isolation._Dirs(run_root=Path(area.run_root), label=area.label, tree=Path(area.tree),
                               scratch=Path(area.scratch), private=Path(area.private), judge=Path(area.judge))
        plan, interp = boundary._make_plan(dirs)
        iso = isolation._BoundaryIsolation(boundary, "self-test", None, dirs, plan, interp, "appcontainer",
                                           "win32 test", "", None)
        iso.launch(["python", "-c", "pass"], "run")
        profile = wn.profile_name(iso._run_id)
        target = "D:\\a"
        layer.dacl[layer.name(target)] = {SID_OLD}
        write_entry(str(tmp_path / "grants.json"), profile, pid=os.getpid(), grants=[target],
                    ids={target: list(layer.name(target))}, unconfirmed=True)
        from redrabbit import procguard

        procguard.reset_tree_state()
        procguard._note_tree(True)  # the outer job drained
        return iso, profile, target

    return make


def test_the_gate_cleanup_holds_the_dacl_lock_through_revoke_verification_and_entry_removal(
        gate, tmp_path, machine, short_wait, monkeypatch):
    """The ordinary gate cleanup (``finish`` -> ``release_grants``) runs after the contained-run mutex is gone; the
    self-test release takes the same path. Neither may let another process change the DACL in between."""
    layer = Probe(machine)
    _noting_drop(monkeypatch, machine, layer.free)
    iso, profile, target = gate(layer)
    assert iso.release_grants() == 0
    seen = {what for what, _ in layer.free}
    assert {"revoke_held", "present_held", "drop_verified"} <= seen
    assert not any(ok for _, ok in layer.free), "another process could change the DACL inside the gate cleanup"
    assert entry_of(str(tmp_path / "grants.json"), profile) is None


# --- a lock that cannot be taken fails closed --------------------------------------------------------------

def _held_elsewhere(monkeypatch):
    other = HeldElsewhere()
    if hasattr(wn, "DaclLock"):
        monkeypatch.setattr(wn, "_DACL_LOCK", wn.DaclLock(other))
    return other


def test_a_dacl_lock_timeout_makes_no_grant(tmp_path, short_wait, monkeypatch):
    other = _held_elsewhere(monkeypatch)
    layer = Layer()
    path = str(tmp_path / "grants.json")
    started = time.monotonic()
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert time.monotonic() - started < 5.0, "the wait for the DACL lock is not bounded"
    assert [c for c in layer.calls if c[0] in ("grant_held", "revoke_held", "create_process")] == []
    assert str(caught.value) == wn.T_DACL_LOCKED and wn.fixed_text(str(caught.value))
    assert other.asked and all(t <= 0.05 + 1e-6 for t in other.asked)
    assert (entry_of(path) or {}).get("grants", []) == []


def test_a_dacl_lock_timeout_in_cleanup_keeps_the_entry(tmp_path, short_wait, monkeypatch):
    _held_elsewhere(monkeypatch)
    layer = Layer()
    path = str(tmp_path / "grants.json")
    target = str(tmp_path / "a")
    layer.dacl[layer.name(target)] = {SID_OLD}
    write_entry(path, RUN, grants=[target], ids={target: list(layer.name(target))})
    before = entry_of(path)
    errors = wn.remove_run(layer, wn.Journal(path), RUN)
    assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held", "delete_profile")] == []
    assert entry_of(path) == before
    assert errors == [wn.T_DACL_LOCKED]


def test_a_dacl_lock_timeout_in_the_gate_cleanup_keeps_the_entry(gate, tmp_path, short_wait, monkeypatch):
    iso, profile, target = gate(Layer())
    _held_elsewhere(monkeypatch)
    layer = iso._b._windows_layer()
    before = entry_of(str(tmp_path / "grants.json"), profile)
    assert iso.release_grants() == 1
    assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held", "delete_profile")] == []
    assert entry_of(str(tmp_path / "grants.json"), profile) == before
    assert SID_OLD in layer.dacl[layer.name(target)]


def test_a_dacl_lock_that_cannot_be_created_fails_closed(tmp_path, short_wait, monkeypatch):
    class Broken:
        def acquire(self, timeout):
            raise OSError("no mutex")

        def release(self):
            raise AssertionError("released a lock that was never taken")

    monkeypatch.setattr(wn, "_DACL_LOCK", wn.DaclLock(Broken()))
    layer = Layer()
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))
    assert str(caught.value) == wn.T_DACL_LOCK
    assert [c for c in layer.calls if c[0] in ("grant_held", "create_process")] == []


# --- the lock itself --------------------------------------------------------------------------------------

def test_the_dacl_lock_is_reentrant_in_one_thread_and_exclusive_across_threads(machine, short_wait):
    lock = wn.DaclLock(machine)
    with lock.held():
        with lock.held():  # remove_run inside the gate's release
            assert not another_process_can_take(machine)
        result: list[bool] = []

        def other_thread():
            try:
                with lock.held():
                    result.append(True)
            except wn.JournalError:
                result.append(False)

        worker = threading.Thread(target=other_thread)
        worker.start()
        worker.join(5)
        assert result == [False]
    assert another_process_can_take(machine)


def test_journals_of_different_paths_share_one_dacl_lock(tmp_path):
    assert wn.Journal(str(tmp_path / "a.json")).dacl() is wn.Journal(str(tmp_path / "b.json")).dacl()
    assert wn.Journal(str(tmp_path / "a.json")).dacl() is wn.dacl_lock()


@pytest.mark.parametrize("wait, taken", [(0x0, True), (0x80, True), (0x102, False)])
def test_the_named_mutex_is_one_fixed_global_name_and_its_wait_is_bounded(monkeypatch, wait, taken):
    dll = FakeDll(CreateMutexW=lambda *a: 77, WaitForSingleObject=lambda h, ms: wait)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    mutex = wn.NamedMutex(wn.DACL_LOCK_NAME)
    assert mutex.acquire(1.5) is taken
    assert wn.DACL_LOCK_NAME.startswith("Global\\") and "\\" not in wn.DACL_LOCK_NAME[len("Global\\"):]
    created = [c for c in dll.log if c[0] == "CreateMutexW"]
    assert created and created[0][3] == wn.DACL_LOCK_NAME and not created[0][2]  # not owned at creation
    waits = [c for c in dll.log if c[0] == "WaitForSingleObject"]
    assert waits and waits[0][2] == 1500
    if taken:
        assert not [c for c in dll.log if c[0] == "CloseHandle"]
        mutex.release()
        names = [c[0] for c in dll.log]
        assert names.index("ReleaseMutex") < names.index("CloseHandle")
    else:
        assert [c for c in dll.log if c[0] == "CloseHandle" and c[1] == 77]
        assert not [c for c in dll.log if c[0] == "ReleaseMutex"]


@pytest.mark.parametrize("create, wait", [(0, 0), (77, 0xFFFFFFFF)])
def test_the_named_mutex_raises_when_it_cannot_be_made_or_waited_for(monkeypatch, create, wait):
    dll = FakeDll(CreateMutexW=lambda *a: create, WaitForSingleObject=lambda h, ms: wait)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    with pytest.raises(OSError):
        wn.NamedMutex(wn.DACL_LOCK_NAME).acquire(0.1)


def test_every_new_failure_text_is_fixed():
    for text in (wn.T_DACL_LOCKED, wn.T_DACL_LOCK):
        assert wn.fixed_text(text)
    assert JOB["name"] != wn.DACL_LOCK_NAME


# --- the mutex name is global: two Windows sessions on one interpreter root --------------------------------

def test_the_fake_tells_a_local_name_from_a_global_one(monkeypatch):
    kernel = KernelNamespaces().install(monkeypatch)
    taken: dict = {}
    for name in ("Local\\x", "Global\\x"):
        kernel.session("A")
        first = wn.NamedMutex(name)
        assert first.acquire(0.05)
        kernel.session("B")
        taken[name] = wn.NamedMutex(name).acquire(0.05)
        kernel.session("A")
        first.release()
    assert taken == {"Local\\x": True, "Global\\x": False}


def test_two_sessions_cannot_write_back_a_removed_sid_and_lose_the_entry(tmp_path, monkeypatch):
    """The round 10 race with two Windows sessions (two ``DaclLock`` on a fake kernel that keeps ``Local\\`` names
    apart per session), two journals and one shared interpreter root."""
    kernel = KernelNamespaces().install(monkeypatch)
    for name in ("temp-a", "temp-b"):
        (tmp_path / name).mkdir()
    earlier = str(tmp_path / "temp-a" / "rr-proof-grants.json")
    later = str(tmp_path / "temp-b" / "rr-proof-grants.json")
    root = str(tmp_path / "py")
    layer = Race(root)
    layer.dacl[layer.name(root)] = {SID_OLD}
    write_entry(earlier, OTHER, pid=OTHER_PID, grants=[root], ids={root: list(layer.name(root))})
    out: list = []

    def session_a():
        kernel.session("A")
        lock = wn.DaclLock(wn.NamedMutex(wn.DACL_LOCK_NAME))
        out.append(wn.remove_run(layer, wn.Journal(earlier, lock), OTHER))

    cleanup = threading.Thread(target=session_a)
    cleanup.start()
    assert layer.in_revoke.wait(5.0)
    kernel.session("B")
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(later, wn.DaclLock(wn.NamedMutex(wn.DACL_LOCK_NAME))))
    cleanup.join(30)
    assert not cleanup.is_alive() and out
    entry = entry_of(earlier, OTHER)
    restored = SID_OLD in layer.dacl[layer.name(root)]
    assert not (restored and (entry is None or root not in entry["grants"])), \
        "the grant wrote the removed SID back and the cleanup dropped its entry"
    assert not restored and entry is None and out == [[]]


def test_a_global_mutex_that_cannot_be_created_fails_closed_without_a_local_fallback(tmp_path, monkeypatch):
    kernel = KernelNamespaces().install(monkeypatch)
    kernel.refuse_global = True
    kernel.session("A")
    layer = Layer()
    journal = wn.Journal(str(tmp_path / "grants.json"), wn.DaclLock(wn.NamedMutex(wn.DACL_LOCK_NAME)))
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    assert str(caught.value) == wn.T_DACL_LOCK
    assert [c for c in layer.calls if c[0] in ("grant_held", "create_process")] == []
    assert kernel.created and all(name.startswith("Global\\") for name in kernel.created)
