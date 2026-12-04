"""Round 8 of the Windows boundary: fakes and pure functions only (no ACL, no profile, no icacls, no process).

Each test names one blocker of the round 7 review:

1. a split interpreter root fails closed; the native file information layout; the ACE through the held handle;
2. grant intent and the ACL mutation are one step against cleanup; an unknown PID is unknown liveness;
3. the job generation and session are in the journal before the launch; a legacy entry is retained;
4. a child that cannot be confirmed ended is never forgotten, so nothing is revoked;
5. a launch is pending before it starts, the watcher binding is covered, the last wait is bounded;
6. a failed run's worktree is the opaque ``label/tree`` form, with no account or TEMP path in the entry.
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import json
import ntpath
import os
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.hardener import isolation_windows as wn

RUN = "redrabbit-proof-abc123"
JOB = {"name": "Local\\RedRabbit-tree-" + "a" * 32, "session": 1}


class Layer:
    """A fake OS layer with the round 8 surface: a held handle, a job record, a session."""

    def __init__(self, *, alive=(), gone=True, pid_state=False, on_grant=None, held=True):
        self.calls: list[tuple] = []
        self.grants: dict[str, set[str]] = {}
        self.profiles: set[str] = set()
        self.alive = set(alive)
        self.gone = gone
        self.pid_state = pid_state
        self.on_grant = on_grant
        self.held = held

    def app_packages_can_read(self, path):
        return False

    def list_dir(self, path):
        return []

    def inspect(self, path):
        return "plain"

    def identity(self, path):
        return ("id", path)

    def new_job(self):
        self.calls.append(("new_job",))
        return dict(JOB)

    def pid_alive(self, pid):
        return True if pid in self.alive else self.pid_state

    def tree_gone(self, job):
        self.calls.append(("tree_gone", job))
        return self.gone

    @contextlib.contextmanager
    def hold(self, path):
        self.calls.append(("hold", path))
        yield ("held", path) if self.held else None

    def create_profile(self, name):
        self.profiles.add(name)
        return "S-1-15-2-4242"

    def delete_profile(self, name):
        self.calls.append(("delete_profile", name))
        self.profiles.discard(name)

    def _mutate(self, path, sid):
        if self.on_grant is not None:
            self.on_grant(path)
        self.grants.setdefault(path, set()).add(sid)

    def grant_held(self, held, sid, rights):
        self.calls.append(("grant_held", held[1], sid, rights))
        self._mutate(held[1], sid)

    def grant(self, path, sid, rights):
        self.calls.append(("grant", path, sid, rights))
        self._mutate(path, sid)

    def revoke(self, path, sid):
        self.calls.append(("revoke", path, sid))
        self.grants.get(path, set()).discard(sid)

    def grant_present(self, path, sid):
        return sid in self.grants.get(path, set())

    def create_process(self, command, cwd, sid):
        self.calls.append(("create_process", list(command)))
        return 0

    def kill_tree(self):
        self.calls.append(("kill_tree",))


def plan_for(tmp_path, **over):
    base = {"run_id": "abc123", "interpreter_roots": [str(tmp_path / "py")], "system_roots": [],
            "read_roots": [str(tmp_path / "tree"), str(tmp_path / "judge")],
            "scratch": str(tmp_path / "scratch"), "cwd": str(tmp_path / "tree")}
    base.update(over)
    return base


def write_journal(path, version, **run):
    entry = {"pid": 1111, "sid": "S-1-15-2-9", "grants": [], "started": 5.0}
    entry.update(run)
    Path(path).write_text(json.dumps({"version": version, "runs": {RUN: entry}}), encoding="utf-8")


def entry_of(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))["runs"].get(RUN)


# --- 1. a split interpreter root fails closed; the native layout; the held handle ----------------------------

BASE = "D:\\py\\Python312"
BASE_LIB = BASE + "\\Lib"
BASE_SITE = BASE_LIB + "\\site-packages"


def test_a_split_interpreter_root_fails_closed_until_inheritance_is_secured(tmp_path):
    folders = {BASE: [("Lib", True), ("python.exe", False)], BASE_LIB: [("site-packages", True), ("os.py", False)]}

    class Split(Layer):
        def list_dir(self, path):
            return list(folders.get(path, []))

    layer = Split()
    plan = plan_for(tmp_path, interpreter_roots=[BASE], interpreter_skip=[BASE_SITE])
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan, ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))
    assert wn.fixed_text(str(caught.value))
    assert [c for c in layer.calls if c[0] in ("grant", "grant_held", "create_process")] == []
    assert layer.profiles == set() and wn.Journal(str(tmp_path / "grants.json")).runs() == {}
    # a root with nothing left out is still granted whole
    wn.run_sandboxed(plan_for(tmp_path, interpreter_roots=[BASE]), ["x"], Layer(),
                     wn.Journal(str(tmp_path / "grants2.json")))


def test_the_file_information_layout_reads_the_volume_and_the_index_at_the_right_offsets(monkeypatch):
    words = [0x10, 1, 2, 3, 4, 5, 6, 0xAABBCCDD, 7, 8, 1, 0x11223344, 0x55667788]
    data = struct.pack("<13I", *words)  # BY_HANDLE_FILE_INFORMATION: three 8-byte FILETIMEs after the attributes
    assert len(data) == 52

    def info(handle, ref):
        ctypes.memmove(ctypes.addressof(ref._obj), data, min(len(data), ctypes.sizeof(ref._obj)))
        return 1

    dll = FakeDll(CreateFileW=lambda *a: 4242, GetFileInformationByHandle=info)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 0, raising=False)
    attributes, tag, ident = wn.NativeLayer()._raw("D:\\x")
    assert (attributes, tag) == (0x10, 0)
    assert ident == (0xAABBCCDD, (0x11223344 << 32) | 0x55667788)


def test_the_structure_packs_to_52_bytes_with_the_serial_and_the_index_where_windows_puts_them():
    cls = wn.by_handle_structure()
    assert ctypes.sizeof(cls) == 52
    offsets = {name: getattr(cls, name).offset for name, _t in cls._fields_}
    assert offsets["volume"] == 28 and offsets["index_high"] == 44 and offsets["index_low"] == 48
    assert offsets["created"] == 4 and offsets["accessed"] == 12 and offsets["written"] == 20


@pytest.mark.parametrize("rights, mask, inherit", [("(OI)(CI)(RX)", 0x1200A9, 3), ("(RX)", 0x1200A9, 0),
                                                   ("(OI)(CI)(M)", 0x1301BF, 3)])
def test_the_rights_words_map_to_an_access_mask_and_inheritance_flags(rights, mask, inherit):
    assert wn.rights_mask(rights) == (mask, inherit)
    with pytest.raises(ValueError):
        wn.rights_mask("(OI)(F)")


def test_every_ace_is_applied_through_the_held_handle_never_by_pathname(tmp_path):
    class Held(Layer):
        def grant(self, path, sid, rights):
            raise AssertionError("a grant by pathname reopens the name: " + path)

    layer = Held()
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))
    granted = [c for c in layer.calls if c[0] == "grant_held"]
    assert [c[1] for c in granted] == [str(tmp_path / "py"), str(tmp_path / "tree"), str(tmp_path / "judge"),
                                       str(tmp_path / "scratch")]
    names = [c[0] for c in layer.calls]
    for i, call in enumerate(layer.calls):  # the handle of that very path was held when the ACE was applied
        if call[0] == "grant_held":
            assert layer.calls[i - 1] == ("hold", call[1]) or layer.calls[i - 2][0] == "hold"
    assert names.index("hold") < names.index("grant_held") < names.index("create_process")


# --- 2. one lock from the journal entry through the mutation; unknown liveness is not a dead launcher -----------

def test_cleanup_cannot_snapshot_between_the_journal_entry_and_the_mutation(tmp_path, monkeypatch):
    path = str(tmp_path / "grants.json")
    monkeypatch.setattr(wn, "LOCK_WAIT_SECONDS", 0.2)
    during: list = []

    def cleanup_attempt(target):
        if during:
            return
        other = wn.Journal(path)  # another journal object: the other process of the same run
        rival = Layer()
        rival.grants[target] = {"S-1-15-2-4242"}
        during.append((target, wn.remove_run(rival, other, RUN), other_entry(path)))

    def other_entry(p):
        return entry_of(p)

    layer = Layer(on_grant=cleanup_attempt)
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    target, errors, seen = during[0]
    assert errors, "the cleanup ran between the journal entry and the mutation"
    assert seen is not None and target in seen["grants"]  # the entry was not dropped before the grant landed
    assert entry_of(path) is None  # the owner's own cleanup, after the run, removed it whole


@pytest.mark.parametrize("answer", [None])
def test_a_failed_pid_lookup_is_unknown_liveness_and_the_run_is_kept(tmp_path, answer):
    path = str(tmp_path / "grants.json")
    write_journal(path, 2, grants=[str(tmp_path / "a")], job=JOB)
    layer = Layer(pid_state=answer)
    layer.grants[str(tmp_path / "a")] = {"S-1-15-2-9"}
    wn.sweep(layer, wn.Journal(path))
    assert entry_of(path)["grants"] == [str(tmp_path / "a")]
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    layer = Layer(pid_state=False)  # control: a confirmed dead launcher with a confirmed empty job is swept
    layer.grants[str(tmp_path / "a")] = {"S-1-15-2-9"}
    assert wn.sweep(layer, wn.Journal(path)) == [] and entry_of(path) is None


def test_the_native_pid_answer_is_dead_only_when_windows_says_no_such_process():
    assert wn.pid_state_after_open(error=87) is False  # ERROR_INVALID_PARAMETER: no such process
    assert wn.pid_state_after_open(error=5) is True  # access denied: it exists
    assert wn.pid_state_after_open(error=1450) is None  # anything else: unknown
    assert wn.pid_state_after_wait(258) is True and wn.pid_state_after_wait(0) is False
    assert wn.pid_state_after_wait(0xFFFFFFFF) is None


# --- 3. the job generation and session are in the journal before the launch --------------------------------

def test_the_job_generation_and_session_are_journalled_before_the_launch(tmp_path):
    path = str(tmp_path / "grants.json")
    seen = {}

    class Spy(Layer):
        def create_process(self, command, cwd, sid):
            seen["entry"] = entry_of(path)
            seen["version"] = json.loads(Path(path).read_text(encoding="utf-8"))["version"]
            return super().create_process(command, cwd, sid)

    wn.run_sandboxed(plan_for(tmp_path), ["x"], Spy(), wn.Journal(path))
    assert seen["version"] == 2 and wn.JOURNAL_VERSION == 2
    assert seen["entry"]["job"] == JOB and seen["entry"]["unconfirmed"] is True


@pytest.mark.parametrize("version, run", [(1, {}), (1, {"unconfirmed": True}), (2, {}), (2, {"legacy": True, "job": JOB})])
def test_a_legacy_or_unproven_entry_is_retained_even_when_the_launcher_is_dead_and_a_job_looks_gone(
        tmp_path, version, run):
    path = str(tmp_path / "grants.json")
    write_journal(path, version, grants=[str(tmp_path / "a")], **run)
    layer = Layer(gone=True)  # the layer would answer "gone": the entry gives no job generation to ask about
    layer.grants[str(tmp_path / "a")] = {"S-1-15-2-9"}
    errors = wn.sweep(layer, wn.Journal(path))
    assert errors and all(wn.fixed_text(e) for e in errors)
    assert entry_of(path)["grants"] == [str(tmp_path / "a")]
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    # the next run keeps it too, and the journal is rewritten in the new version
    wn.run_sandboxed(plan_for(tmp_path, run_id="zzz999"), ["x"], Layer(gone=True), wn.Journal(path))
    assert json.loads(Path(path).read_text(encoding="utf-8"))["version"] == 2
    assert entry_of(path)["grants"] == [str(tmp_path / "a")]


def test_a_missing_job_name_is_proof_only_for_the_session_that_made_it():
    me = 3
    assert wn.job_confirms_gone(found=True, active=0, error=0, job_session=9, my_session=me) is True
    assert wn.job_confirms_gone(found=True, active=2, error=0, job_session=me, my_session=me) is False
    assert wn.job_confirms_gone(found=True, active=None, error=0, job_session=me, my_session=me) is False
    assert wn.job_confirms_gone(found=False, active=None, error=2, job_session=me, my_session=me) is True
    assert wn.job_confirms_gone(found=False, active=None, error=2, job_session=9, my_session=me) is False
    assert wn.job_confirms_gone(found=False, active=None, error=5, job_session=me, my_session=me) is False
    assert wn.job_confirms_gone(found=False, active=None, error=2, job_session=me, my_session=None) is False


# --- 4. a child that cannot be confirmed ended is not forgotten ---------------------------------------------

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


def _fake_process_api(monkeypatch, waits):
    def create(*a):
        proc = a[9]._obj
        proc.hProcess, proc.hThread, proc.dwProcessId = 111, 222, 5
        return 1

    dll = FakeDll(CreateProcessW=create, AssignProcessToJobObject=lambda *a: 0, CreateJobObjectW=lambda *a: 9,
                  WaitForSingleObject=lambda h, ms: waits[0])
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **k: dll, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    return dll


def _closed(dll, handle):
    return [c for c in dll.log if c[0] == "CloseHandle" and c[1] == handle]


def test_a_child_that_is_not_confirmed_ended_is_not_closed_and_nothing_may_be_revoked(monkeypatch):
    waits = [258]  # WAIT_TIMEOUT: the terminated child is still there
    dll = _fake_process_api(monkeypatch, waits)
    layer = wn.NativeLayer()
    with pytest.raises(OSError):
        layer.create_process(["x"], "D:\\cwd", "S-1-15-2-1-2")  # the job refuses the child
    assert ("TerminateProcess", 111, 1) in dll.log
    assert _closed(dll, 111) == []  # the handle is the only proof that it ended: it stays open
    with pytest.raises(OSError):
        layer.kill_tree()  # still not ended: the caller keeps its grants
    waits[0] = 0  # WAIT_OBJECT_0
    layer.kill_tree()
    assert len(_closed(dll, 111)) == 1


def test_a_child_that_ended_after_the_refusal_is_closed_at_once(monkeypatch):
    dll = _fake_process_api(monkeypatch, [0])
    layer = wn.NativeLayer()
    with pytest.raises(OSError):
        layer.create_process(["x"], "D:\\cwd", "S-1-15-2-1-2")
    assert len(_closed(dll, 111)) == 1
    layer.kill_tree()  # nothing is left to wait for
    assert len(_closed(dll, 111)) == 1


# --- 5. a launch is pending before it starts; the binding is covered; the last wait is bounded --------------

def _contained_harness(monkeypatch, interrupt_bind=False, on_start=None, drains=True):
    from redrabbit import procguard

    boxes: list = []

    class Box:
        def __init__(self):
            self.killed = 0
            self.drained = False
            self.proc = SimpleNamespace(wait=lambda timeout=None: 0, pid=1, returncode=0)

        def kill(self):
            self.killed += 1
            self.drained = drains

        def escape_messages(self):
            return []

    class Watch:
        def __init__(self, interrupt):
            self.interrupt = interrupt

        def bind(self, container):
            if self.interrupt:
                raise KeyboardInterrupt

        def abandon(self):
            pass

        def finish(self, container):
            return [], []

    def start(*a):
        if on_start is not None:
            on_start()
        boxes.append(Box())
        return boxes[-1]

    monkeypatch.setattr(procguard, "_start", start)
    monkeypatch.setattr(procguard, "_start_watch", lambda paths: Watch(interrupt_bind))
    for name in ("process_launching", "process_launched", "record_process"):
        monkeypatch.setattr(procguard.live_list, name, lambda *a, **k: None)
    return procguard, boxes


def test_an_interrupt_while_binding_the_watcher_still_kills_and_never_confirms_a_stale_phase(monkeypatch, tmp_path):
    procguard, boxes = _contained_harness(monkeypatch)
    procguard.reset_tree_state()
    procguard._run_contained(["x"], tmp_path, {})
    assert procguard.tree_confirmed() is True  # an earlier phase, confirmed
    procguard, boxes = _contained_harness(monkeypatch, interrupt_bind=True, drains=False)
    with pytest.raises(KeyboardInterrupt):
        procguard._run_contained(["x"], tmp_path, {})
    assert boxes[0].killed >= 1  # the teardown ran
    assert procguard.tree_confirmed() is False  # its own end was not confirmed: the earlier phase does not stand in


def test_the_launch_is_pending_before_the_process_starts(monkeypatch, tmp_path):
    seen = []
    from redrabbit import procguard

    procguard, _boxes = _contained_harness(monkeypatch)
    procguard.reset_tree_state()
    procguard._run_contained(["x"], tmp_path, {})
    assert procguard.tree_confirmed() is True
    procguard, _boxes = _contained_harness(monkeypatch, on_start=lambda: seen.append(procguard.tree_confirmed()))
    procguard._run_contained(["x"], tmp_path, {})
    assert seen == [False]  # while the process may be starting nobody has confirmed anything
    assert procguard.tree_confirmed() is True  # and the confirmed end of this run clears it


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows job container")
def test_the_last_wait_of_the_job_container_is_bounded_by_the_drain_deadline(monkeypatch):
    import subprocess as sp

    from redrabbit import procguard

    waited = []

    def wait(timeout=None):
        waited.append(timeout)
        if timeout is None:
            raise AssertionError("an unbounded wait")
        raise sp.TimeoutExpired("x", timeout)

    class K32:
        def QueryInformationJobObject(self, job, klass, info, size, ret):
            info._obj.ActiveProcesses = 0
            return 1

        def TerminateJobObject(self, job, code):
            return 1

        def CloseHandle(self, job):
            return 1

    monkeypatch.setattr(procguard, "_k32", K32())
    monkeypatch.setattr(procguard, "JOB_KILL_WAIT_SECONDS", 0.5)
    box = procguard._WindowsContainer(SimpleNamespace(wait=wait), 1)
    box.kill()
    assert len(waited) == 1 and 0 <= waited[0] <= 0.5
    assert box.drained is False  # a process that cannot be seen to exit is not a confirmed empty tree


# --- 6. a failed run's worktree is the opaque label/tree form -----------------------------------------------

_ACCOUNT = "Some Body"
_PRIVATE = "C:\\Users\\" + _ACCOUNT + "\\AppData\\Local\\Temp\\rr x"
_LABEL = "0123456789abcdef"


class _Iso:
    judge = None

    def finish(self, answer, prep):
        raise OSError(_PRIVATE)

    def release_grants(self):
        return 0


@pytest.mark.parametrize("stage", ["start", "gate", "finish"])
@pytest.mark.parametrize("mode", ["gate run", "per id", "collect"])
def test_a_failed_worktree_is_recorded_as_label_tree_and_the_whole_entry_holds_no_private_text(
        monkeypatch, stage, mode):
    import redrabbit.gate
    from redrabbit.hardener import gateruns, pipeline

    class Gate:
        def __init__(self, isolation):
            pass

        def run(self, *a, **k):
            if stage == "gate":
                raise OSError(_PRIVATE)
            return SimpleNamespace(verdict="ESCAPED", reason="", exit_code=0, detail={})

        collect = run

    monkeypatch.setattr(redrabbit.gate, "SeededPytestGate", Gate)

    def start(proof, area, hole=None):
        if stage == "start":
            raise OSError(_PRIVATE)
        return _Iso()

    tree = Path(_PRIVATE) / _LABEL / "tree"
    world = SimpleNamespace(boundary=SimpleNamespace(start=start), hole=None)
    area = SimpleNamespace(tree=tree, label=_LABEL, new_scratch=lambda: SimpleNamespace(tree=tree, label=_LABEL))
    prep = SimpleNamespace(role="base", fault="")
    seal = SimpleNamespace(items=(SimpleNamespace(node_id="tests/test_a.py::test_a"),))
    if mode == "gate run":
        record, _ = gateruns._gate_runs(world, area, prep, "L1", "full", 0, "base", "base", None, (), None)
        facts = record.isolation
    elif mode == "per id":
        one = gateruns._one_id_run(world, area, prep, "base", "base", None, "full", 0, seal, "tests/test_a.py::test_a")
        facts = one.run.isolation
    else:
        out = gateruns._collect_runs(world, area, prep, "L1", (), (), None, Gate, lambda *a: None)
        facts = out.facts
    assert facts.path == _LABEL + "/tree"
    text = json.dumps(dataclasses.asdict(pipeline._wt_entry(facts, None)))
    for private in (_ACCOUNT, "AppData", "Temp", "Users", "rr x", "C:\\\\"):
        assert private not in text, private


def test_a_failure_before_the_tree_exists_gets_a_fresh_opaque_label(monkeypatch, tmp_path):
    from redrabbit.hardener import forbidden, gateruns, pipeline, proofarea

    handle = SimpleNamespace(path=Path(_PRIVATE) / "wt")
    world = SimpleNamespace(run_root=tmp_path, material=None)
    for fault in ("", "the preparation failed"):
        monkeypatch.setattr(forbidden, "prepare_worktree", lambda *a, f=fault: SimpleNamespace(fault=f, role="base"))

        def export(*a):
            raise OSError(_PRIVATE)

        monkeypatch.setattr(proofarea, "export_tree", export)
        record, _ = gateruns._run_in_worktree(world, handle, "L1", "full", 0, "base", "base", None, (), None)
        label, _, tail = record.isolation.path.partition("/")
        assert tail == "tree" and label and label.isalnum(), record.isolation.path
        text = json.dumps(dataclasses.asdict(pipeline._wt_entry(record.isolation, None)))
        assert _ACCOUNT not in text and "AppData" not in text and "Temp" not in text
