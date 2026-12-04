"""Round 9 of the Windows boundary: fakes and pure functions only (no ACL, no profile, no icacls, no process).

Each test names one blocker of the round 8 review:

1. the identity of the object is read on the held mutation handle, journalled, and verified again at cleanup;
2. DACL changes on a shared object are serialised through revoke, verification and journal removal, and the
   supervisor's release runs while the contained-run lock is still held;
3. a child is journalled as assignment-pending before it is created, its handle survives an interrupt, and an empty
   or absent inner job never stands in for its exit.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import shutil
import struct
import subprocess
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.hardener import isolation, isolation_windows as wn, proofarea

RUN = "redrabbit-proof-abc123"  # the profile of ``plan_for``
OTHER = "redrabbit-proof-old111"  # an earlier run that shares the interpreter root
OTHER_PID = 4000001
JOB = {"name": "Local\\RedRabbit-tree-" + "b" * 32, "session": 1}
SID_OLD = "S-1-15-2-1111"
SID_NEW = "S-1-15-2-4242"


class Layer:
    """A fake OS layer that tells a name lookup from a held handle.

    ``names`` is what a fresh lookup of a path reaches now (``identity``, and the pathname ``revoke`` of the old code);
    ``behind`` is what the handle that ``hold`` opened reaches (an ancestor junction flipped between the two, say).
    ``dacl`` maps an object to the package SIDs its DACL names."""

    def __init__(self, *, alive=(), gone=True, pid_state=False, child_gone=True, kinds=None):
        self.calls: list[tuple] = []
        self.dacl: dict[tuple, set[str]] = {}
        self.names: dict[str, tuple] = {}
        self.behind: dict[str, tuple] = {}
        self.kinds = dict(kinds or {})  # object -> kind as the held handle reads it
        self.alive = set(alive)
        self.gone = gone
        self.pid_state = pid_state
        self.child = child_gone
        self.profiles: set[str] = set()

    def name(self, path):
        if path not in self.names:
            self.names[path] = (7, 100 + len(self.names))
        return self.names[path]

    # checks
    def app_packages_can_read(self, path):
        return False

    def list_dir(self, path):
        return []

    def inspect(self, path):
        return "plain"

    def identity(self, path):
        self.calls.append(("identity", path))
        return (self.name(path), ("ancestor",))

    @contextlib.contextmanager
    def hold(self, path):
        self.calls.append(("hold", path))
        yield ("h", self.behind.get(path, self.name(path)))

    def held_state(self, held, root=False):
        self.calls.append(("held_state", held[1]))
        return self.kinds.get(held[1], "plain"), held[1]

    # effects
    def create_profile(self, name):
        self.profiles.add(name)
        return SID_NEW

    def delete_profile(self, name):
        self.calls.append(("delete_profile", name))
        self.profiles.discard(name)

    def grant_held(self, held, sid, rights):
        self.calls.append(("grant_held", held[1], sid))
        self.dacl.setdefault(held[1], set()).add(sid)

    def grant(self, path, sid, rights):
        raise AssertionError("a grant by pathname")

    def revoke_held(self, held, sid):
        self.calls.append(("revoke_held", held[1], sid))
        self.dacl.get(held[1], set()).discard(sid)

    def present_held(self, held, sid):
        return sid in self.dacl.get(held[1], set())

    def revoke(self, path, sid):  # by pathname: reaches whatever the name names now
        self.calls.append(("revoke", path, sid))
        self.dacl.get(self.name(path), set()).discard(sid)

    def grant_present(self, path, sid):
        return sid in self.dacl.get(self.name(path), set())

    # the process
    def new_job(self):
        return dict(JOB)

    def pid_alive(self, pid):
        return True if pid in self.alive else self.pid_state

    def tree_gone(self, job):
        self.calls.append(("tree_gone",))
        return self.gone

    def create_process(self, command, cwd, sid):
        self.calls.append(("create_process",))
        return 0

    def kill_tree(self):
        self.calls.append(("kill_tree",))

    def child_gone(self):
        return self.child


def plan_for(tmp_path, **over):
    base = {"run_id": "abc123", "interpreter_roots": [str(tmp_path / "py")], "system_roots": [],
            "read_roots": [str(tmp_path / "tree"), str(tmp_path / "judge")],
            "scratch": str(tmp_path / "scratch"), "cwd": str(tmp_path / "tree")}
    base.update(over)
    return base


def write_entry(path, profile, **run):
    entry = {"pid": 1111, "sid": SID_OLD, "grants": [], "started": 5.0, "job": JOB}
    entry.update(run)
    data = {"version": 2, "runs": {}}
    if Path(path).exists():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["runs"][profile] = entry
    Path(path).write_text(json.dumps(data), encoding="utf-8")


def entry_of(path, profile=RUN):
    return json.loads(Path(path).read_text(encoding="utf-8"))["runs"].get(profile)


def effects(layer):
    return [c for c in layer.calls if c[0] in ("grant_held", "revoke", "revoke_held", "delete_profile",
                                               "create_process")]


# --- 1. the identity of the object on the held mutation handle --------------------------------------------

@pytest.mark.parametrize("change", ["another object behind the handle", "a link behind the handle"])
def test_the_object_identity_is_read_on_the_held_handle_and_not_by_reopening_the_pathname(tmp_path, change):
    root = str(tmp_path / "py")
    layer = Layer()
    if change == "another object behind the handle":
        layer.behind[root] = (9, 999)  # the held handle reached another object; a lookup of the name still shows the old one
    else:
        layer.kinds[layer.name(root)] = "reparse"  # the handle that does not follow links opened a link
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))
    assert str(caught.value) == wn.T_CHANGED
    assert [c for c in layer.calls if c[0] in ("grant_held", "create_process")] == []
    assert layer.dacl == {}


def test_the_journal_holds_the_identity_of_each_granted_object_before_its_ace(tmp_path):
    path = str(tmp_path / "grants.json")
    seen: dict = {}

    class Spy(Layer):
        def grant_held(self, held, sid, rights):
            seen[held[1]] = entry_of(path)
            super().grant_held(held, sid, rights)

    layer = Spy()
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    for target in plan_for(tmp_path)["interpreter_roots"] + plan_for(tmp_path)["read_roots"]:
        entry = seen[layer.name(target)]
        assert target in entry["grants"] and entry["ids"][target] == list(layer.name(target))
    assert entry_of(path) is None and layer.dacl[layer.name(str(tmp_path / "py"))] == set()


@pytest.mark.parametrize("case", ["the name now reaches a replacement", "no identity was journalled"])
def test_cleanup_keeps_the_entry_when_it_cannot_verify_the_same_object(tmp_path, case):
    path = str(tmp_path / "grants.json")
    target = str(tmp_path / "py")
    layer = Layer()
    original = (7, 500)
    layer.dacl[original] = {SID_OLD}
    if case == "the name now reaches a replacement":
        layer.names[target] = (7, 501)  # a replaced name, or a junction changed above it
        layer.dacl[(7, 501)] = {SID_OLD}
        write_entry(path, RUN, grants=[target], ids={target: list(original)})
    else:
        layer.names[target] = original
        write_entry(path, RUN, grants=[target])
    errors = wn.sweep(layer, wn.Journal(path))
    assert errors and all(wn.fixed_text(e) for e in errors)
    assert entry_of(path)["grants"] == [target]
    assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held")] == []
    assert SID_OLD in layer.dacl[original]
    # control: the same object is verified, revoked through its handle and the entry closes
    layer.names[target] = original
    write_entry(path, RUN, grants=[target], ids={target: list(original)})
    assert wn.sweep(layer, wn.Journal(path)) == []
    assert entry_of(path) is None and layer.dacl[original] == set()
    assert ("revoke_held", original, SID_OLD) in layer.calls


# --- 2. one serialisation for DACL changes on a shared object -------------------------------------------

class Race(Layer):
    """Forces the old interleaving: cleanup of an earlier run revokes and verifies its SID on the shared root
    between the DACL read and the DACL write of a new grant on that root."""

    def __init__(self, root):
        super().__init__(alive={OTHER_PID})
        self.root = root
        self.in_revoke = threading.Event()
        self.read = threading.Event()
        self.verified = threading.Event()

    def _revoke(self, obj, sid):
        if sid == SID_OLD:
            self.in_revoke.set()
            self.read.wait(1.0)  # let the grant read the DACL first, if it can
        self.dacl.get(obj, set()).discard(sid)

    def _present(self, obj, sid):
        named = sid in self.dacl.get(obj, set())
        if sid == SID_OLD:
            self.verified.set()
        return named

    def revoke_held(self, held, sid):
        self.calls.append(("revoke_held", held[1], sid))
        self._revoke(held[1], sid)

    def revoke(self, path, sid):
        self.calls.append(("revoke", path, sid))
        self._revoke(self.name(path), sid)

    def present_held(self, held, sid):
        return self._present(held[1], sid)

    def grant_present(self, path, sid):
        return self._present(self.name(path), sid)

    def grant_held(self, held, sid, rights):
        self.calls.append(("grant_held", held[1], sid))
        before = set(self.dacl.get(held[1], set()))  # GetSecurityInfo
        if held[1] == self.name(self.root):
            self.read.set()
            self.verified.wait(1.0)  # cleanup may revoke and verify now, if it can
        self.dacl[held[1]] = before | {sid}  # SetSecurityInfo writes back what was read, plus the new SID


def test_a_concurrent_grant_cannot_write_back_a_sid_that_cleanup_removed_and_lose_the_entry(tmp_path):
    path = str(tmp_path / "grants.json")
    root = str(tmp_path / "py")
    layer = Race(root)
    layer.dacl[layer.name(root)] = {SID_OLD}
    write_entry(path, OTHER, pid=OTHER_PID, grants=[root], ids={root: list(layer.name(root))})
    out: list = []
    cleanup = threading.Thread(target=lambda: out.append(wn.remove_run(layer, wn.Journal(path), OTHER)))
    cleanup.start()
    assert layer.in_revoke.wait(5.0)
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    cleanup.join(30)
    assert not cleanup.is_alive() and out
    entry = entry_of(path, OTHER)
    restored = SID_OLD in layer.dacl[layer.name(root)]
    assert not (restored and (entry is None or root not in entry["grants"])), \
        "the grant wrote the removed SID back and the cleanup dropped its entry"
    assert not restored and entry is None and out == [[]]


def test_revoke_and_verification_run_under_the_journal_lock(tmp_path, monkeypatch):
    path = str(tmp_path / "grants.json")
    monkeypatch.setattr(wn, "LOCK_WAIT_SECONDS", 0.05)
    target = str(tmp_path / "a")
    free: list[bool] = []

    def lock_free():
        try:
            with wn.Journal(path).locked():  # another journal object: another process of another run
                return True
        except wn.JournalError:
            return False

    class Probe(Layer):
        def revoke_held(self, held, sid):
            free.append(lock_free())
            super().revoke_held(held, sid)

        def present_held(self, held, sid):
            free.append(lock_free())
            return super().present_held(held, sid)

        def revoke(self, path_, sid):
            free.append(lock_free())
            super().revoke(path_, sid)

        def grant_present(self, path_, sid):
            free.append(lock_free())
            return super().grant_present(path_, sid)

    layer = Probe()
    layer.dacl[layer.name(target)] = {SID_OLD}
    write_entry(path, RUN, grants=[target], ids={target: list(layer.name(target))})
    assert wn.remove_run(layer, wn.Journal(path), RUN) == []
    assert free and not any(free)
    assert entry_of(path) is None


@pytest.fixture
def area():
    try:
        root = proofarea.new_run_root()
    except proofarea.ProofAreaError as exc:  # the temp folder is inside a sync root
        pytest.skip(str(exc))
    work = Path(tempfile.mkdtemp(prefix="rr-wt-winb9-"))
    (work / "tests").mkdir()
    (work / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    try:
        yield proofarea.export_tree(root, work, proofarea.opaque_label())
    finally:
        proofarea.cleanup_run_root(root)
        shutil.rmtree(work, ignore_errors=True)


class GateLayer:
    """The gate's cleanup layer: grants by pathname, records whether the contained-run lock was held."""

    def __init__(self, state):
        self.state = state
        self.live: dict[str, str] = {}
        self.revoked: list[tuple[str, bool]] = []

    def app_packages_can_read(self, path):
        return False

    def list_dir(self, path):
        return []

    def inspect(self, path):
        return "plain"

    def pid_alive(self, pid):
        return True

    def create_profile(self, name):
        return SID_NEW

    def delete_profile(self, name):
        pass

    def grant(self, path, sid, rights):
        self.live[path] = sid

    def revoke(self, path, sid):
        self.revoked.append((path, self.state["run lock"]))
        self.live.pop(path, None)

    def grant_present(self, path, sid):
        return path in self.live


def test_the_supervisor_release_runs_while_the_contained_run_lock_is_held(area, tmp_path, monkeypatch):
    from redrabbit import procguard

    monkeypatch.setattr(wn, "SPLIT_ROOTS", True)  # this interpreter may be a venv with a left-out base site-packages
    monkeypatch.delenv(isolation.SELF_TEST_BUDGET_ENV, raising=False)
    state = {"run lock": False}

    @contextlib.contextmanager
    def run_lock(env):
        state["run lock"] = True
        try:
            yield dict(env)
        finally:
            state["run lock"] = False

    monkeypatch.setattr(procguard, "exclusive_run", run_lock)
    layer = GateLayer(state)

    def killed_launcher(cmd, cwd, env, limit):
        plan = json.loads(Path(cmd[cmd.index("--plan") + 1]).read_text(encoding="utf-8"))
        journal = wn.Journal(plan["journal"])
        profile = wn.profile_name(plan["run_id"])
        journal.open_run(profile)
        sid = layer.create_profile(profile)
        journal.set_sid(profile, sid)
        for path, rights in wn.grant_list(plan, layer):
            journal.record_grant(profile, path)
            layer.grant(path, sid, rights)
        return None  # the launcher was killed: its own cleanup never ran

    boundary = isolation.OsBoundary(origin_check_required=False, protect_supervisor=False,
                                    platform_probe=lambda: ("appcontainer", "", "win32 test"),
                                    runner=killed_launcher, platform_name="windows", windows_layer=layer,
                                    grant_journal=str(tmp_path / "grants.json"))
    iso = boundary.start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
    iso.finish(_answer(), SimpleNamespace(fault=""))
    assert layer.revoked, "the gate released nothing"
    assert all(held for _path, held in layer.revoked), "a revoke ran after the contained-run lock was released"
    assert layer.live == {} and wn.Journal(str(tmp_path / "grants.json")).runs() == {}


def _answer():
    from redrabbit.records import GateAnswer

    return GateAnswer(verdict="ESCAPED", gate="full", commands=[], exit_code=0, detail={})


# --- 3. a child is assignment-pending until its exit or the outer drain is confirmed ------------------------

def test_the_child_is_journalled_as_assignment_pending_before_it_is_created(tmp_path):
    path = str(tmp_path / "grants.json")
    seen = {}

    class Spy(Layer):
        def create_process(self, command, cwd, sid):
            seen["entry"] = entry_of(path)
            return super().create_process(command, cwd, sid)

    wn.run_sandboxed(plan_for(tmp_path), ["x"], Spy(), wn.Journal(path))
    assert seen["entry"]["assigning"] is True and seen["entry"]["unconfirmed"] is True
    assert entry_of(path) is None  # the command ran to its end: its exit was seen


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit, OSError])
def test_an_empty_inner_job_is_no_proof_for_a_pending_child_in_the_run_path(tmp_path, interrupt):
    path = str(tmp_path / "grants.json")

    class Pending(Layer):
        def create_process(self, command, cwd, sid):
            self.calls.append(("create_process",))
            raise interrupt("between creation and assignment")

    layer = Pending(child_gone=False)  # the inner job is empty (kill_tree is fine); the child's exit is not confirmed
    with pytest.raises(interrupt):
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held", "delete_profile")] == []
    entry = entry_of(path)
    assert entry["assigning"] is True and len(entry["grants"]) == 4
    assert all(SID_NEW in sids for sids in layer.dacl.values())
    # control: the layer confirmed the child's exit through its handle; everything is removed
    path2 = str(tmp_path / "grants2.json")
    layer = Pending(child_gone=True)
    with pytest.raises(interrupt):
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path2))
    assert entry_of(path2) is None and all(not sids for sids in layer.dacl.values())


@pytest.mark.parametrize("job_answer", [True])
def test_the_sweep_never_takes_an_empty_or_absent_inner_job_for_the_exit_of_a_pending_child(tmp_path, job_answer):
    path = str(tmp_path / "grants.json")
    target = str(tmp_path / "a")
    layer = Layer(gone=job_answer, pid_state=False)  # the launcher is dead and its inner job is gone or empty
    layer.dacl[layer.name(target)] = {SID_OLD}
    write_entry(path, RUN, grants=[target], ids={target: list(layer.name(target))}, assigning=True,
                unconfirmed=True)
    errors = wn.sweep(layer, wn.Journal(path))
    assert errors and all(wn.fixed_text(e) for e in errors)
    assert entry_of(path)["grants"] == [target] and entry_of(path)["assigning"] is True
    assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held", "delete_profile")] == []
    # once the child joined its job (the flag is cleared then), the inner job answers for it
    write_entry(path, RUN, grants=[target], ids={target: list(layer.name(target))}, unconfirmed=True)
    assert wn.sweep(layer, wn.Journal(path)) == [] and entry_of(path) is None


@pytest.mark.parametrize("drained", [False, True])
def test_the_gate_revokes_a_pending_entry_only_after_the_outer_job_drained(area, tmp_path, drained):
    from redrabbit import procguard

    layer = Layer()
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
    path = str(tmp_path / "grants.json")
    profile = wn.profile_name(iso._run_id)
    target = "D:\\a"
    layer.dacl[layer.name(target)] = {SID_OLD}
    write_entry(path, profile, pid=os.getpid(), grants=[target], ids={target: list(layer.name(target))},
                assigning=True, unconfirmed=True)
    procguard.reset_tree_state()
    procguard._note_tree(drained)
    left = iso.release_grants()
    if drained:
        assert left == 0 and entry_of(path, profile) is None and layer.dacl[layer.name(target)] == set()
    else:
        assert left == 1 and entry_of(path, profile)["grants"] == [target]
        assert [c for c in layer.calls if c[0] in ("revoke", "revoke_held")] == []


class FakeDll:
    """A stand-in for a ``WinDLL``: every function returns 1 unless an implementation is given; calls are logged."""

    def __init__(self, **impls):
        self.impls = impls
        self.log: list[tuple] = []
        self._fns: dict[str, object] = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name not in self._fns:
            impl = self.impls.get(name, lambda *a: 1)

            def fn(*args, _name=name, _impl=impl):
                self.log.append((_name, *[getattr(a, "value", a) for a in args]))
                return _impl(*args)

            self._fns[name] = fn
        return self._fns[name]


def _process_api(monkeypatch, waits, assign):
    def create(*a):
        proc = a[9]._obj
        proc.hProcess, proc.hThread, proc.dwProcessId = 111, 222, 5
        return 1

    dll = FakeDll(CreateProcessW=create, AssignProcessToJobObject=assign, CreateJobObjectW=lambda *a: 9,
                  WaitForSingleObject=lambda h, ms: waits[0])
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    return dll


def _closed(dll, handle):
    return [c for c in dll.log if c[0] == "CloseHandle" and c[1] == handle]


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_at_assignment_keeps_the_child_handle_until_its_exit_is_confirmed(monkeypatch, interrupt):
    def assign(*a):
        raise interrupt()

    waits = [258]  # WAIT_TIMEOUT: the terminated child is still there
    dll = _process_api(monkeypatch, waits, assign)
    layer = wn.NativeLayer()
    with pytest.raises(interrupt):
        layer.create_process(["x"], "D:\\cwd", "S-1-15-2-1-2")
    assert _closed(dll, 111) == []  # the handle is the only proof of the child's end: it stays open
    assert layer.child_gone() is False
    with pytest.raises(OSError):
        layer.kill_tree()  # the inner job is empty, but it never held this child
    waits[0] = 0  # WAIT_OBJECT_0
    layer.kill_tree()
    assert len(_closed(dll, 111)) == 1 and layer.child_gone() is True


def test_the_pending_state_is_cleared_only_after_the_job_took_the_child(monkeypatch):
    order: list[str] = []

    def assign(*a):
        order.append("assigned")
        return 1

    dll = _process_api(monkeypatch, [0], assign)
    layer = wn.NativeLayer()
    layer.on_assigned = lambda: order.append("hook")
    assert layer.create_process(["x"], "D:\\cwd", "S-1-15-2-1-2") == 1
    assert order == ["assigned", "hook"]
    names = [c[0] for c in dll.log]
    assert names.index("AssignProcessToJobObject") < names.index("ResumeThread")
    assert len(_closed(dll, 111)) == 1 and layer.child_gone() is True  # the wait saw its exit


# --- pure helpers and the native reads on the held handle --------------------------------------------------

def _sid_bytes(*subs, authority=15):
    return struct.pack("<BB", 1, len(subs)) + authority.to_bytes(6, "big") + struct.pack(f"<{len(subs)}I", *subs)


def _ace(ace_type, sid, mask=0x1200A9, flags=3, extra=b""):
    body = struct.pack("<I", mask) + sid + extra
    return struct.pack("<BBH", ace_type, flags, 4 + len(body)) + body


def _acl(*aces):
    data = b"".join(aces)
    return struct.pack("<BBHHH", 2, 0, 8 + len(data), len(aces), 0) + data


def test_the_acl_bytes_name_a_sid_only_as_the_whole_sid():
    mine, longer, other = _sid_bytes(2, 1111), _sid_bytes(2, 1111, 5), _sid_bytes(2, 2222)
    assert wn.acl_names_sid(_acl(_ace(0, other), _ace(0, mine)), mine) is True
    assert wn.acl_names_sid(_acl(_ace(1, mine)), mine) is True  # a deny entry names it too
    assert wn.acl_names_sid(_acl(_ace(9, mine, extra=b"cond")), mine) is True  # a callback entry
    assert wn.acl_names_sid(_acl(_ace(0, longer), _ace(0, other)), mine) is False
    assert wn.acl_names_sid(_acl(), mine) is False
    for bad in (_acl(_ace(5, mine)), _acl(_ace(0, mine))[:-3], b"\x02\x00"):
        with pytest.raises(ValueError):
            wn.acl_names_sid(bad, mine)  # an entry this check cannot read is never "absent"


@pytest.mark.parametrize("attributes, tag, protected, root, kind", [
    (0x10, 0, False, False, "plain"), (0x10, 0, True, False, "protected"),
    (0x410, 0x9000001A, False, False, "reparse"), (0x410, 0x9000001A, False, True, "plain"),
    (0x410, 0xA0000003, False, True, "reparse"), (0x410, 0xA000000C, True, False, "reparse")])
def test_the_kind_of_the_held_object(attributes, tag, protected, root, kind):
    assert wn.held_kind(attributes, tag, protected, root) == kind


def test_the_held_state_reads_the_held_handle_and_opens_no_name(monkeypatch):
    words = [0x10, 1, 2, 3, 4, 5, 6, 0xAABBCCDD, 7, 8, 1, 0x11223344, 0x55667788]
    data = struct.pack("<13I", *words)

    def info(handle, ref):
        ctypes.memmove(ctypes.addressof(ref._obj), data, min(len(data), ctypes.sizeof(ref._obj)))
        return 1

    def control(descriptor, ref, revision):
        ref._obj.value = 0
        return 1

    def forbid(*a):
        raise AssertionError("a pathname was opened")

    dll = FakeDll(CreateFileW=forbid, GetFileInformationByHandle=info, GetSecurityInfo=lambda *a: 0,
                  GetSecurityDescriptorControl=control, GetNamedSecurityInfoW=forbid)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    kind, ident = wn.NativeLayer().held_state(4242, False)
    assert kind == "plain" and tuple(ident) == (0xAABBCCDD, (0x11223344 << 32) | 0x55667788)
    assert [c[1] for c in dll.log if c[0] in ("GetFileInformationByHandle", "GetSecurityInfo")] == [4242, 4242]


def test_every_new_failure_text_is_fixed():
    for text in (wn.T_OBJECT.format(n=2), wn.T_PENDING.format(n=3)):
        assert wn.fixed_text(text), text
