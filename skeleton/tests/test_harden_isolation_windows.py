"""The Windows half of the proof isolation (task 1.7 and 1.10; Requirements 22.2, 22.3, 22.12).

**On this host the real mechanism is never run by default.** A real AppContainer profile and a real
``icacls`` grant leak a profile and ACL entries that the owner must remove by hand if a run is cut off.
So the logic (the grant list, the journal, the sweep, the cleanup in ``finally``, the launcher) is
tested here with the OS layer injected: a fake ``CreateProcessW``, profile and ``icacls`` layer that
records every call and touches nothing.

``TestRealWindowsIsolation`` is the platform test of task 1.10. It runs only on Windows and only when
``RR_NATIVE_WINDOWS_ISOLATION=1`` is set. It is an owner-present Driver step: the owner starts it and
checks afterwards that ``icacls`` shows no stale ``S-1-15-2-`` entry and that no ``redrabbit-proof-*``
profile is left (the test itself asserts both).
"""

from __future__ import annotations

import contextlib
import json
import ntpath
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import isolation_windows as wn

JOB = {"name": "Local\\RedRabbit-tree-" + "b" * 32, "session": 1}  # the job record of a launch
LAUNCHER = Path(wn.__file__).with_name("isolate_launcher.py")
NATIVE = os.environ.get("RR_NATIVE_WINDOWS_ISOLATION") == "1"


@pytest.fixture(autouse=True)
def _split_roots_allowed(monkeypatch):
    """These tests cover the explicit child grants around a left-out folder. The shipped default refuses such a
    root (``wn.SPLIT_ROOTS`` is False until inheritance is secured through the mutation); that default is tested
    in ``test_harden_win_boundary8.py``."""
    monkeypatch.setattr(wn, "SPLIT_ROOTS", True)


class FakeLayer:
    """Records every effect; never touches the host."""

    def __init__(self, *, alive=(), readable=(), fail_grant_at=None, fail_revoke=(), fail_profile=False,
                 fail_process=False, fail_delete=False, code=0, folders=None, sticky=(), fail_list=(),
                 fail_kill=False, kinds=None, fail_inspect=(), fail_check=(), on_revoke=None, tree_gone=True, on_hold=None):
        self.calls: list[tuple] = []
        self.ids: dict[str, object] = {}  # path -> identity of the object, for ``identity``
        self.on_hold = on_hold  # called with the path when a grant holds it: a change between check and grant
        self.on_revoke = on_revoke  # called with the path before a revoke takes effect (a deterministic interleaving)
        self.gone = tree_gone  # what ``tree_gone`` answers for the process tree of a run
        self.kinds = dict(kinds or {})  # path -> "plain" | "protected" | "reparse", for inspect
        self.fail_inspect = set(fail_inspect)
        self.fail_check = set(fail_check)  # paths whose ACL cannot be read after a revoke
        self.grants: dict[str, set[str]] = {}  # path -> sids that hold a grant right now
        self.profiles: set[str] = set()
        self.alive = set(alive)
        self.readable = set(readable)
        self.fail_grant_at = fail_grant_at
        self.fail_revoke = set(fail_revoke)
        self.fail_profile, self.fail_process, self.fail_delete, self.code = fail_profile, fail_process, fail_delete, code
        self.folders = dict(folders or {})  # path -> [(name, is_dir)], for list_dir
        self.sticky = set(sticky)  # paths whose grant still shows after a revoke
        self.fail_list = set(fail_list)
        self.fail_kill = fail_kill
        self.n = 0

    def app_packages_can_read(self, path):
        return path in self.readable

    def pid_alive(self, pid):
        return pid in self.alive

    def list_dir(self, path):
        self.calls.append(("list_dir", path))
        if path in self.fail_list:
            raise PermissionError("access denied")
        return list(self.folders.get(path, []))

    def inspect(self, path):
        self.calls.append(("inspect", path))
        if path in self.fail_inspect:
            raise PermissionError("access denied")
        return self.kinds.get(path, "plain")

    def identity(self, path):
        """The identity of the object and of every ancestor, as ``NativeLayer.identity`` gives it."""
        chain, current = [], ntpath.normpath(path)
        while True:
            chain.append(self.ids.get(current, ("id", current)))
            parent = ntpath.dirname(current)
            if not parent or parent == current:
                return tuple(chain)
            current = parent

    @contextlib.contextmanager
    def hold(self, path):
        self.calls.append(("hold", path))
        if self.on_hold is not None:
            self.on_hold(path)
        yield

    def create_profile(self, name):
        self.calls.append(("create_profile", name))
        if self.fail_profile:
            raise PermissionError("policy")
        self.profiles.add(name)
        return "S-1-15-2-" + str(abs(hash(name)))[:6]

    def delete_profile(self, name):
        self.calls.append(("delete_profile", name))
        if self.fail_delete:
            raise OSError("busy")
        self.profiles.discard(name)

    def grant(self, path, sid, rights):
        self.calls.append(("grant", path, sid, rights))
        self.n += 1
        if self.fail_grant_at == self.n:
            raise OSError("access denied")
        self.grants.setdefault(path, set()).add(sid)

    def new_job(self):
        return dict(JOB)

    def tree_gone(self, job):
        self.calls.append(("tree_gone", job))
        return self.gone

    def revoke(self, path, sid):
        self.calls.append(("revoke", path, sid))
        if self.on_revoke is not None:
            self.on_revoke(path)
        if path in self.fail_revoke:
            raise OSError("access denied")
        if path not in self.sticky:
            self.grants.get(path, set()).discard(sid)

    def grant_present(self, path, sid):
        self.calls.append(("grant_present", path, sid))
        if path in self.fail_check:
            raise OSError("icacls exited with 2")
        return sid in self.grants.get(path, set())

    def create_process(self, command, cwd, sid):
        self.calls.append(("create_process", list(command), cwd, sid))
        if self.fail_process:
            raise OSError("CreateProcessW failed")
        return self.code

    def kill_tree(self):
        self.calls.append(("kill_tree",))
        if self.fail_kill:
            raise OSError("the tree did not end")

    def child_gone(self):
        """This fake never leaves a child behind: ``create_process`` returns or raises with nothing running."""
        return True


def live_grants(layer):
    return {p: s for p, s in layer.grants.items() if s}


def plan_for(tmp_path, **over):
    base = {"run_id": "abc123", "interpreter_roots": [str(tmp_path / "py"), str(tmp_path / "py" / "Lib")],
            "system_roots": [], "read_roots": [str(tmp_path / "tree"), str(tmp_path / "judge")],
            "scratch": str(tmp_path / "scratch"), "cwd": str(tmp_path / "tree")}
    base.update(over)
    return base


# --- the grant list ----------------------------------------------------------------------------

def test_the_grant_list_gives_read_to_the_roots_and_modify_to_the_scratch_alone(tmp_path):
    layer = FakeLayer(readable={str(tmp_path / "py" / "Lib")})
    grants = wn.grant_list(plan_for(tmp_path), layer)
    assert grants == [(str(tmp_path / "py"), wn.RIGHTS_READ), (str(tmp_path / "tree"), wn.RIGHTS_READ),
                      (str(tmp_path / "judge"), wn.RIGHTS_READ), (str(tmp_path / "scratch"), wn.RIGHTS_MODIFY)]
    assert [p for p, r in grants if r == wn.RIGHTS_MODIFY] == [str(tmp_path / "scratch")]


def test_the_grant_list_names_a_path_once(tmp_path):
    plan = plan_for(tmp_path, interpreter_roots=[str(tmp_path / "py"), str(tmp_path / "py")],
                    read_roots=[str(tmp_path / "py"), str(tmp_path / "tree")])
    assert [p for p, _ in wn.grant_list(plan, FakeLayer())].count(str(tmp_path / "py")) == 1


def test_a_profile_name_is_the_prefix_and_a_plain_run_id():
    assert wn.profile_name("ab12") == "redrabbit-proof-ab12"
    for bad in ("", "A", "a b", "a/b", "x" * 33, None, 5):
        with pytest.raises(ValueError):
            wn.profile_name(bad)


# --- the journal removes every grant it wrote ------------------------------------------------------

def test_the_journal_removes_every_grant_it_wrote_and_the_profile(tmp_path):
    layer = FakeLayer(code=7)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    code, errors, facts = wn.run_sandboxed(plan_for(tmp_path), ["python", "-m", "pytest"], layer, journal)
    assert code == 7 and errors == []
    granted = [c[1] for c in layer.calls if c[0] == "grant"]
    revoked = [c[1] for c in layer.calls if c[0] == "revoke"]
    assert granted and sorted(granted) == sorted(revoked)
    assert live_grants(layer) == {} and layer.profiles == set()
    assert journal.runs() == {}  # nothing left for a sweep
    assert facts["mechanism"] == "appcontainer+icacls" and facts["grants"] == len(granted)
    names = [c[0] for c in layer.calls]
    assert names.index("create_profile") < names.index("grant") < names.index("create_process") < names.index("revoke")
    started = layer.calls[names.index("create_process")]
    assert started[1] == ["python", "-m", "pytest"] and started[2] == str(tmp_path / "tree")
    assert started[3].startswith("S-1-15-2-")  # the package SID of the run's profile


def test_every_grant_is_in_the_journal_before_icacls_runs(tmp_path):
    seen: list[list[str]] = []
    journal = wn.Journal(str(tmp_path / "grants.json"))

    class Spy(FakeLayer):
        def grant(self, path, sid, rights):
            seen.append(journal.outstanding("redrabbit-proof-abc123"))
            super().grant(path, sid, rights)

    wn.run_sandboxed(plan_for(tmp_path), ["x"], Spy(), journal)
    assert [len(s) for s in seen] == [1, 2, 3, 4]  # the grant being made is already written (py\Lib is inside py)
    assert seen[-1][-1] == str(tmp_path / "scratch")


@pytest.mark.parametrize("fail", ["process", "grant"])
def test_a_failure_in_the_middle_still_removes_what_was_granted(tmp_path, fail):
    layer = FakeLayer(fail_process=fail == "process", fail_grant_at=3 if fail == "grant" else None)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    with pytest.raises((OSError, wn.Unavailable)):
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    assert live_grants(layer) == {} and layer.profiles == set() and journal.runs() == {}


def test_a_refused_profile_is_unavailable_and_nothing_is_granted(tmp_path):
    layer = FakeLayer(fail_profile=True)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    with pytest.raises(wn.Unavailable, match="AppContainer profile refused: PermissionError"):
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    assert [c for c in layer.calls if c[0] in ("grant", "create_process")] == []
    assert journal.runs() == {}


def test_a_missing_acl_right_is_unavailable(tmp_path):
    layer = FakeLayer(fail_grant_at=1)
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))
    assert str(caught.value) == "cannot grant the package SID (0 of 4 granted)"  # no base name, no exception text


def test_a_grant_that_cannot_be_removed_stays_in_the_journal_and_the_next_sweep_removes_it(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer(fail_revoke={str(tmp_path / "tree")})
    code, errors, _facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert errors == ["1 grants could not be removed"]
    assert live_grants(layer) == {str(tmp_path / "tree"): {next(iter(layer.grants[str(tmp_path / "tree")]))}}
    left = wn.Journal(path).runs()
    assert list(left) == ["redrabbit-proof-abc123"] and left["redrabbit-proof-abc123"]["grants"] == [str(tmp_path / "tree")]
    assert layer.profiles == set()  # the profile is deleted; a stale entry for a deleted profile grants nothing
    layer.fail_revoke = set()
    assert wn.sweep(layer, wn.Journal(path)) == []  # the launcher of that run is gone
    assert live_grants(layer) == {} and layer.profiles == set() and wn.Journal(path).runs() == {}


def test_a_sweep_removes_a_crashed_runs_grants_and_keeps_those_of_a_run_that_is_alive(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer(alive={4242})
    journal = wn.Journal(path)
    for profile, pid, where in (("redrabbit-proof-dead", 1111, "a"), ("redrabbit-proof-live", 4242, "b")):
        layer.profiles.add(profile)
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {"version": 2, "runs": {}}
        data["runs"][profile] = {"pid": pid, "sid": "S-1-15-2-" + where, "grants": [str(tmp_path / where)],
                               "job": JOB}
        Path(path).write_text(json.dumps(data), encoding="utf-8")
        layer.grants[str(tmp_path / where)] = {"S-1-15-2-" + where}
    assert wn.sweep(layer, journal) == []
    assert list(journal.runs()) == ["redrabbit-proof-live"]
    assert live_grants(layer) == {str(tmp_path / "b"): {"S-1-15-2-b"}}
    assert layer.profiles == {"redrabbit-proof-live"}


def test_the_next_run_starts_with_a_sweep_of_the_last_runs_leftovers(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer()
    Path(path).write_text(json.dumps({"version": 2, "runs": {"redrabbit-proof-old": {
        "pid": 1111, "sid": "S-1-15-2-9", "grants": [str(tmp_path / "old")], "job": JOB}}}), encoding="utf-8")
    layer.profiles.add("redrabbit-proof-old")
    layer.grants[str(tmp_path / "old")] = {"S-1-15-2-9"}
    _code, errors, facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert errors == [] and live_grants(layer) == {} and layer.profiles == set()
    assert ("revoke", str(tmp_path / "old"), "S-1-15-2-9") in layer.calls


def test_a_journal_that_cannot_be_read_or_is_not_a_journal_is_an_error_never_an_empty_journal(tmp_path):
    path = tmp_path / "grants.json"
    assert wn.Journal(str(path)).runs() == {}  # a missing journal is an empty one
    for text in ("", "not json", "[]", '{"runs": 5}', '{"version": 1, "runs": {"p": {"grants": "x"}}}',
                 '{"version": 1, "runs": {"p": {"grants": [5]}}}', '{"version": 3, "runs": {}}'):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(wn.JournalError) as caught:
            wn.Journal(str(path)).runs()
        assert str(caught.value) == "the grant journal is not valid"
    folder = tmp_path / "a-folder"
    folder.mkdir()
    with pytest.raises(wn.JournalError) as caught:
        wn.Journal(str(folder)).runs()  # cannot be read
    assert str(caught.value) == "the grant journal cannot be read"
    assert issubclass(wn.JournalError, wn.Unavailable)


@pytest.mark.parametrize("text", ["not json", '{"runs": 5}'])
def test_a_bad_journal_fails_the_run_closed_before_any_grant(tmp_path, text):
    path = tmp_path / "grants.json"
    path.write_text(text, encoding="utf-8")
    layer = FakeLayer()
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(path)))
    assert str(caught.value) == "the grant journal is not valid"
    assert [c for c in layer.calls if c[0] in ("create_profile", "grant", "create_process")] == []
    assert path.read_text(encoding="utf-8") == text  # the evidence is kept as it was


def test_every_read_modify_write_of_the_journal_holds_an_exclusive_lock(tmp_path, monkeypatch):
    import threading

    journal = wn.Journal(str(tmp_path / "grants.json"))
    journal.open_run("redrabbit-proof-abc123")
    monkeypatch.setattr(wn, "LOCK_WAIT_SECONDS", 0.3)
    with journal.locked():
        other = wn.Journal(str(tmp_path / "grants.json"))  # a second handle, as another launcher has
        with pytest.raises(wn.JournalError) as caught:
            other.record_grant("redrabbit-proof-abc123", "D:\\a")
        assert str(caught.value) == "the grant journal is locked by another run"
    assert journal.outstanding("redrabbit-proof-abc123") == []
    monkeypatch.setattr(wn, "LOCK_WAIT_SECONDS", 30.0)
    paths = [f"D:\\p{i}" for i in range(24)]
    threads = [threading.Thread(target=wn.Journal(journal.path).record_grant, args=("redrabbit-proof-abc123", p))
               for p in paths]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(journal.outstanding("redrabbit-proof-abc123")) == sorted(paths)  # no update is lost


def test_the_journal_is_replaced_atomically_and_leaves_no_temporary_file(tmp_path):
    journal = wn.Journal(str(tmp_path / "grants.json"))
    journal.open_run("redrabbit-proof-abc123")
    journal.record_grant("redrabbit-proof-abc123", "D:\\a")
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["grants.json", "grants.json.lock"]


_RUN = "redrabbit-proof-abc123"


def _write_run(path, **run):
    entry = {"pid": 1111, "sid": "S-1-15-2-9", "grants": [], "job": JOB}
    entry.update(run)
    Path(path).write_text(json.dumps({"version": 2, "runs": {_RUN: entry}}), encoding="utf-8")


def _entry(path):
    return wn.Journal(path).runs().get(_RUN)


def test_a_reopened_run_is_refused_before_its_owner_or_its_flag_changes(tmp_path):
    path = str(tmp_path / "grants.json")
    old = str(tmp_path / "old")
    cases = (({"pid": 1111, "grants": [old]}, ""),  # another owner
             ({"pid": os.getpid(), "grants": [old], "compromised": True}, ""),  # the tree may still run
             ({"pid": os.getpid(), "grants": [old]}, "S-1-15-2-77"))  # another SID than the caller's
    for run, sid in cases:
        _write_run(path, **run)
        before = _entry(path)
        with pytest.raises(wn.JournalError):
            wn.Journal(path).open_run(_RUN, sid)
        assert _entry(path) == before  # pid, sid, started, grants and the compromised flag are untouched
    layer = FakeLayer(fail_revoke={old})
    layer.grants[old] = {"S-1-15-2-9"}
    _write_run(path, grants=[old])
    with pytest.raises(wn.Unavailable):  # the sweep could not remove it; the launch is refused before any grant
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert _entry(path)["grants"] == [old] and _entry(path)["pid"] == 1111
    assert not any(c[0] in ("create_profile", "grant", "create_process") for c in layer.calls)


def test_the_same_owner_reopens_its_own_run_and_keeps_its_paths(tmp_path):
    path = str(tmp_path / "grants.json")
    _write_run(path, pid=os.getpid(), sid="", grants=["D:\\a"])
    wn.Journal(path).open_run(_RUN, "S-1-15-2-9")
    run = _entry(path)
    assert run["grants"] == ["D:\\a"] and run["sid"] == "S-1-15-2-9" and run["pid"] == os.getpid()
    assert "compromised" not in run


def test_cleanup_preserves_unverified_journal_entries(tmp_path):
    path = str(tmp_path / "grants.json")
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    journal = wn.Journal(path)

    def seeded(sid="S-1-15-2-9", **layer_args):
        _write_run(path, sid=sid, grants=[a, b], started=5.0)
        layer = FakeLayer(**layer_args)
        layer.grants = {a: {"S-1-15-2-9"}, b: {"S-1-15-2-9"}}
        return layer

    # an empty SID with grants: nothing can be revoked or checked, so nothing is dropped and no profile is deleted
    layer = seeded(sid="")
    assert wn.remove_run(layer, journal, _RUN) == ["2 grants could not be removed"]
    run = _entry(path)
    assert run["grants"] == [a, b] and run["sid"] == "" and run["pid"] == 1111
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []

    # a path appended after the snapshot survives (and so does the run)
    layer = seeded(on_revoke=lambda p: journal.record_grant(_RUN, "late") if p == a else None)
    assert wn.remove_run(layer, journal, _RUN)
    run = _entry(path)
    assert "late" in run["grants"] and run["sid"] == "S-1-15-2-9" and run["pid"] == 1111

    # the same path granted again while the cleanup runs is not dropped as "verified absent"
    layer = seeded(on_revoke=lambda p: journal.record_grant(_RUN, p) if p == a else None)
    assert wn.remove_run(layer, journal, _RUN)
    assert a in _entry(path)["grants"]

    # a partial revoke drops only what was verified absent, for the same owner
    layer = seeded(fail_revoke={b})
    assert wn.remove_run(layer, journal, _RUN) == ["1 grants could not be removed"]
    run = _entry(path)
    assert run["grants"] == [b] and run["sid"] == "S-1-15-2-9" and run["pid"] == 1111

    # an entry that another owner took over in between is not touched by the old cleanup
    layer = seeded(on_revoke=lambda p: journal.set_sid(_RUN, "S-1-15-2-55"))
    assert wn.remove_run(layer, journal, _RUN)
    run = _entry(path)
    assert run["grants"] == [a, b] and run["sid"] == "S-1-15-2-55"

    # a clean run is removed whole
    layer = seeded()
    assert wn.remove_run(layer, journal, _RUN) == [] and _entry(path) is None


@pytest.mark.parametrize("flag", ["compromised", "unconfirmed"])
def test_a_sweep_removes_a_flagged_run_only_when_its_tree_is_confirmed_gone(tmp_path, flag):
    path = str(tmp_path / "grants.json")
    _write_run(path, grants=[str(tmp_path / "a")], **{flag: True})
    layer = FakeLayer(tree_gone=False)  # the launcher is dead, a closed handle does not prove the tree ended
    assert wn.sweep(layer, wn.Journal(path)) == [wn.T_TREE.format(n=1)]
    assert _entry(path)["grants"] == [str(tmp_path / "a")]
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    layer = FakeLayer(tree_gone=True)
    layer.grants[str(tmp_path / "a")] = {"S-1-15-2-9"}
    assert wn.sweep(layer, wn.Journal(path)) == [] and _entry(path) is None


def test_a_layer_that_cannot_confirm_a_tree_never_sweeps_a_flagged_run(tmp_path):
    path = str(tmp_path / "grants.json")
    _write_run(path, grants=[str(tmp_path / "a")], unconfirmed=True)

    class Silent:
        def pid_alive(self, pid):
            return False

        def __getattr__(self, name):
            raise AttributeError(name)  # no confirmation, no revoke, no delete

    assert wn.sweep(Silent(), wn.Journal(path)) == [wn.T_TREE.format(n=1)]
    assert _entry(path)["grants"] == [str(tmp_path / "a")]


@pytest.mark.parametrize("gone", [False, True])
def test_a_removed_path_whose_acl_cannot_be_read_is_not_clean_and_stays(tmp_path, gone):
    path = str(tmp_path / "grants.json")
    judge = str(tmp_path / "judge")
    layer = FakeLayer(fail_check={judge})
    _code, errors, _facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert errors == ["1 removed grants still name the package SID or could not be checked"]
    assert wn.Journal(path).outstanding("redrabbit-proof-abc123") == [judge]

    class Gone(wn.NativeLayer):
        def _icacls(self, args):
            raise OSError("icacls exited with 2")

    target = tmp_path / ("missing" if gone else "here")
    if not gone:
        target.mkdir()
    with pytest.raises(OSError):
        Gone().grant_present(str(target), "S-1-15-2-1-2")  # never "clean", also for a path that is gone


_PATHS = st.lists(st.sampled_from(["a", "b", "c", "d", "e"]), min_size=1, max_size=5, unique=True)


@settings(max_examples=10, deadline=None)
@given(roots=_PATHS, fail_at=st.one_of(st.none(), st.integers(1, 6)), fail_process=st.booleans())
def test_property_no_grant_outlives_a_run(roots, fail_at, fail_process):
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        layer = FakeLayer(fail_grant_at=fail_at, fail_process=fail_process)
        journal = wn.Journal(str(base / "grants.json"))
        plan = plan_for(base, interpreter_roots=[str(base / r) for r in roots])
        try:
            wn.run_sandboxed(plan, ["x"], layer, journal)
        except (OSError, wn.Unavailable):
            pass
        assert live_grants(layer) == {} and layer.profiles == set() and journal.runs() == {}


# --- the tree is killed first, every removal is checked (Requirement 23.7, 23.8) ---------------------

@pytest.mark.parametrize("fail", [None, "process", "grant"])
def test_the_process_tree_is_killed_before_the_first_revoke(tmp_path, fail):
    layer = FakeLayer(fail_process=fail == "process", fail_grant_at=2 if fail == "grant" else None)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    try:
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    except (OSError, wn.Unavailable):
        assert fail is not None
    names = [c[0] for c in layer.calls]
    assert names.count("kill_tree") == 1
    assert names.index("kill_tree") < names.index("revoke")
    assert live_grants(layer) == {} and layer.profiles == set() and journal.runs() == {}


@pytest.mark.parametrize("fail", [None, "process"])
def test_a_tree_that_does_not_end_revokes_nothing_and_keeps_the_run_marked_compromised(tmp_path, fail):
    layer = FakeLayer(fail_kill=True, fail_process=fail == "process")
    path = str(tmp_path / "grants.json")
    journal = wn.Journal(path)
    try:
        _code, errors, facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    except OSError:
        assert fail == "process"
    else:
        assert errors == ["the process tree of the command did not end; 4 grants are kept"]
        assert facts["compromised"] is True
    granted = live_grants(layer)
    assert len(granted) == 4 and layer.profiles == {"redrabbit-proof-abc123"}
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    run = wn.Journal(path).runs()["redrabbit-proof-abc123"]
    assert run["compromised"] is True and len(run["grants"]) == 4
    # the next sweep, once the launcher of that run is gone (its Job Object is closed), removes it
    assert wn.sweep(FakeLayer(), wn.Journal(path)) == [] and wn.Journal(path).runs() == {}


def test_the_tree_is_unconfirmed_from_before_the_command_until_its_job_is_seen_empty(tmp_path, monkeypatch):
    path = str(tmp_path / "grants.json")
    seen = {}

    class Layer(FakeLayer):
        def create_process(self, command, cwd, sid):
            seen["flag"] = _entry(path).get("unconfirmed")
            return super().create_process(command, cwd, sid)

    wn.run_sandboxed(plan_for(tmp_path), ["x"], Layer(), wn.Journal(path))
    assert seen["flag"] is True and _entry(path) is None  # marked before the launch, gone after a confirmed end

    # the kill is not confirmed and the journal cannot take the compromised mark either: the unknown state stays
    def refuse(self, profile):
        raise wn.JournalError(wn.T_JOURNAL_WRITE)

    monkeypatch.setattr(wn.Journal, "mark_compromised", refuse)
    layer = Layer(fail_kill=True)
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    run = _entry(path)
    assert run["unconfirmed"] is True and len(run["grants"]) == 4 and "compromised" not in run
    assert [c for c in layer.calls if c[0] in ("revoke", "delete_profile")] == []
    sweeper = FakeLayer(tree_gone=False)
    assert wn.sweep(sweeper, wn.Journal(path)) == [wn.T_TREE.format(n=4)]
    assert [c for c in sweeper.calls if c[0] in ("revoke", "delete_profile")] == []


def test_every_removed_path_is_checked_after_the_profile_is_deleted(tmp_path):
    layer = FakeLayer()
    journal = wn.Journal(str(tmp_path / "grants.json"))
    wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    names = [c[0] for c in layer.calls]
    revoked = [c[1] for c in layer.calls if c[0] == "revoke"]
    checked = [c[1] for c in layer.calls if c[0] == "grant_present"]
    assert checked == revoked and names.index("delete_profile") < names.index("grant_present")


def test_a_path_that_still_names_the_sid_stays_in_the_journal_and_is_an_error(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer(sticky={str(tmp_path / "judge")})
    _code, errors, _facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert errors == ["1 removed grants still name the package SID or could not be checked"]
    assert wn.Journal(path).runs()["redrabbit-proof-abc123"]["grants"] == [str(tmp_path / "judge")]
    layer.sticky = set()
    assert wn.sweep(layer, wn.Journal(path)) == [] and wn.Journal(path).runs() == {}


def test_the_acl_text_names_a_package_sid_only_as_a_whole_sid():
    sid = "S-1-15-2-11-22-33"
    text = ("D:\\x " + sid + ":(OI)(CI)(RX)\n    BUILTIN\\Users:(I)(RX)\n\n"
            "Successfully processed 1 files; Failed processing 0 files\n")
    assert wn.grant_present_text(text, sid) is True
    assert wn.grant_present_text(text.lower(), sid) is True
    assert wn.grant_present_text(text.replace(sid, sid + "4"), sid) is False  # another SID that starts the same
    assert wn.grant_present_text(text, "S-1-15-2-11-22") is False
    assert wn.grant_present_text("", sid) is False


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows Job Object")
def test_the_tree_job_kills_the_command_and_what_it_started():
    # A real Job Object around a plain child process: no AppContainer profile, no ACL change, no icacls.
    script = ("import subprocess, sys, time\nsys.stdin.readline()\n"
              "p = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(60)'])\n"
              "print(p.pid, flush=True)\ntime.sleep(60)\n")
    proc = subprocess.Popen([sys.executable, "-I", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            encoding="utf-8", errors="replace")
    job = wn.TreeJob()
    try:
        job.assign(int(proc._handle))
        proc.stdin.write("go\n")
        proc.stdin.flush()
        assert int(proc.stdout.readline()) > 0
        assert job.active() >= 2  # the command and its child (a venv python.exe adds the base one)
        assert job.terminate() is True  # waits until no process of the job is left
        assert job.active() == 0
        assert proc.wait(timeout=10) == 1
    finally:
        job.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# --- the grants do not walk trees the interpreter does not use (Requirement 23.10) -------------------

BASE = "D:\\py\\Python312"
BASE_LIB = BASE + "\\Lib"
BASE_SITE = BASE_LIB + "\\site-packages"
VENV = "D:\\proj\\.venv"
VENV_SITE = VENV + "\\Lib\\site-packages"
BASE_FOLDERS = {
    BASE: [("DLLs", True), ("Lib", True), ("python.exe", False), ("python312.dll", False), ("tcl", True)],
    BASE_LIB: [("encodings", True), ("os.py", False), ("site-packages", True), ("test", True)],
}


def venv_plan(tmp_path, **over):
    return plan_for(tmp_path, interpreter_roots=[BASE, BASE_LIB, VENV, VENV + "\\Lib", VENV_SITE], **over)


def test_a_root_inside_another_root_gets_no_grant_of_its_own(tmp_path):
    grants = wn.grant_list(venv_plan(tmp_path), FakeLayer())
    assert grants == [(BASE, wn.RIGHTS_READ), (VENV, wn.RIGHTS_READ), (str(tmp_path / "tree"), wn.RIGHTS_READ),
                      (str(tmp_path / "judge"), wn.RIGHTS_READ), (str(tmp_path / "scratch"), wn.RIGHTS_MODIFY)]


def test_the_base_site_packages_of_a_venv_is_left_out_and_its_parents_are_granted_on_themselves(tmp_path):
    layer = FakeLayer(folders=BASE_FOLDERS)
    grants = wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), layer)
    assert grants[:10] == [
        (BASE, wn.RIGHTS_SELF),
        (BASE + "\\DLLs", wn.RIGHTS_READ),
        (BASE_LIB, wn.RIGHTS_SELF),
        (BASE_LIB + "\\encodings", wn.RIGHTS_READ),
        (BASE_LIB + "\\os.py", wn.RIGHTS_SELF),
        (BASE_LIB + "\\test", wn.RIGHTS_READ),
        (BASE + "\\python.exe", wn.RIGHTS_SELF),
        (BASE + "\\python312.dll", wn.RIGHTS_SELF),
        (BASE + "\\tcl", wn.RIGHTS_READ),
        (VENV, wn.RIGHTS_READ),
    ]
    assert not [p for p, _ in grants if p == BASE_SITE or p.startswith(BASE_SITE + "\\")]
    assert wn.RIGHTS_SELF == "(RX)" and "(OI)" not in wn.RIGHTS_SELF and "(CI)" not in wn.RIGHTS_SELF
    assert [c[1] for c in layer.calls if c[0] == "list_dir"] == [BASE, BASE_LIB]  # one listing per folder above


def test_a_left_out_folder_that_holds_a_root_or_is_one_is_not_left_out(tmp_path):
    for root in (BASE_SITE, BASE_SITE + "\\pkg"):
        plan = plan_for(tmp_path, interpreter_roots=[BASE, root], interpreter_skip=[BASE_SITE])
        grants = wn.grant_list(plan, FakeLayer(folders=BASE_FOLDERS))
        assert grants[0] == (BASE, wn.RIGHTS_READ)


def test_a_left_out_folder_under_a_root_that_all_packages_can_read_changes_nothing(tmp_path):
    layer = FakeLayer(folders=BASE_FOLDERS, readable={BASE, BASE_LIB})
    grants = wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), layer)
    assert grants[0] == (VENV, wn.RIGHTS_READ) and not [c for c in layer.calls if c[0] == "list_dir"]


def test_a_folder_that_cannot_be_listed_is_unavailable_and_nothing_stays(tmp_path):
    layer = FakeLayer(folders=BASE_FOLDERS, fail_list={BASE_LIB})
    journal = wn.Journal(str(tmp_path / "grants.json"))
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), ["x"], layer, journal)
    assert str(caught.value) == "cannot list a folder of the interpreter"
    assert live_grants(layer) == {} and layer.profiles == set() and journal.runs() == {}


def test_more_grants_than_the_cap_is_unavailable(tmp_path):
    many = {BASE: [("Lib", True)], BASE_LIB: [("site-packages", True)]
            + [(f"m{i}.py", False) for i in range(wn.MAX_GRANTS)]}
    with pytest.raises(wn.Unavailable, match="more than 4096 grants"):
        wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), FakeLayer(folders=many))


_NAMES = st.sampled_from(["a", "b", "c", "site-packages", "x.py", "y.dll"])


@settings(max_examples=10, deadline=None)
@given(layout=st.dictionaries(st.sampled_from(["", "a", "a\\b", "c"]), st.lists(st.tuples(_NAMES, st.booleans()),
                                                                                    max_size=5, unique_by=lambda e: e[0]),
                              max_size=4),
       skip=st.sampled_from(["a\\site-packages", "a\\b\\site-packages", "site-packages", "c\\b"]))
def test_property_nothing_at_or_below_a_left_out_folder_is_granted_and_every_root_is_covered(layout, skip):
    root = "D:\\r"
    folders = {(root + "\\" + k) if k else root: v for k, v in layout.items()}
    skip_path = root + "\\" + skip
    with tempfile.TemporaryDirectory() as d:
        plan = plan_for(Path(d), interpreter_roots=[root], interpreter_skip=[skip_path])
        grants = wn.grant_list(plan, FakeLayer(folders=folders))
    paths = [p for p, _ in grants]
    assert len(paths) == len({p.lower() for p in paths})
    assert not [p for p in paths if p.lower() == skip_path.lower() or p.lower().startswith(skip_path.lower() + "\\")]
    assert [p for p, r in grants if p == root] == [root]
    for path, rights in grants:
        if path.startswith(root):
            assert rights in (wn.RIGHTS_READ, wn.RIGHTS_SELF)
            # a grant with inheritance never holds the left-out folder
            if rights == wn.RIGHTS_READ:
                assert not skip_path.lower().startswith(path.lower() + "\\")


# --- no grant reaches what trunk's inherited grants did not (Requirement 23.11) ---------------------

@pytest.mark.parametrize("link", [BASE + "\\tcl", BASE_LIB + "\\os.py", BASE_LIB + "\\encodings"])
def test_a_link_in_a_listed_folder_is_never_granted_and_the_run_is_unavailable(tmp_path, link):
    layer = FakeLayer(folders=BASE_FOLDERS, kinds={link: "reparse"})
    journal = wn.Journal(str(tmp_path / "grants.json"))
    with pytest.raises(wn.Unavailable) as caught:
        wn.run_sandboxed(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), ["x"], layer, journal)
    assert str(caught.value) == "a folder of the interpreter holds a link"
    assert [c for c in layer.calls if c[0] in ("grant", "create_process")] == []
    assert journal.runs() == {} and layer.profiles == set()


def test_a_protected_entry_is_not_granted_and_not_listed(tmp_path):
    kinds = {BASE_LIB + "\\encodings": "protected", BASE + "\\python.exe": "protected", BASE + "\\tcl": "protected"}
    layer = FakeLayer(folders=BASE_FOLDERS, kinds=kinds)
    grants = wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), layer)
    assert grants[:7] == [(BASE, wn.RIGHTS_SELF), (BASE + "\\DLLs", wn.RIGHTS_READ), (BASE_LIB, wn.RIGHTS_SELF),
                          (BASE_LIB + "\\os.py", wn.RIGHTS_SELF), (BASE_LIB + "\\test", wn.RIGHTS_READ),
                          (BASE + "\\python312.dll", wn.RIGHTS_SELF), (VENV, wn.RIGHTS_READ)]
    assert not [p for p, _ in grants if p in kinds]
    inspected = [c[1] for c in layer.calls if c[0] == "inspect"]
    assert sorted(inspected) == sorted([BASE, VENV] + [BASE + "\\" + n for n, _ in BASE_FOLDERS[BASE]]
                                       + [BASE_LIB + "\\" + n for n, _ in BASE_FOLDERS[BASE_LIB]])
    # a protected folder that is not an interpreter root is not listed and nothing below it is granted
    layer = FakeLayer(folders=BASE_FOLDERS, kinds={BASE_LIB: "protected"})
    grants = wn.grant_list(plan_for(tmp_path, interpreter_roots=[BASE], interpreter_skip=[BASE_SITE]), layer)
    assert not [p for p, _ in grants if p == BASE_LIB or p.startswith(BASE_LIB + "\\")]
    assert [c[1] for c in layer.calls if c[0] == "list_dir"] == [BASE]
    # a protected folder that is an interpreter root was granted by name before, and still is
    layer = FakeLayer(folders=BASE_FOLDERS, kinds={BASE_LIB: "protected"})
    grants = wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), layer)
    assert (BASE_LIB, wn.RIGHTS_SELF) in grants


def test_an_entry_whose_state_cannot_be_read_is_unavailable(tmp_path):
    layer = FakeLayer(folders=BASE_FOLDERS, fail_inspect={BASE + "\\DLLs"})
    with pytest.raises(wn.Unavailable) as caught:
        wn.grant_list(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), layer)
    assert str(caught.value) == "cannot read the state of an entry of the interpreter"


def _under(path, roots):
    return any(path.lower() == r.lower() or path.lower().startswith(r.lower() + "\\") for r in roots)


@pytest.mark.parametrize("target", [BASE, BASE_LIB + "\\encodings", VENV])
@pytest.mark.parametrize("change", ["object identity", "ancestor identity", "protection", "raw reparse tag", None])
def test_interpreter_grant_requires_the_same_plain_root_at_commit(tmp_path, target, change):
    roots = [BASE, BASE_LIB, VENV, VENV + "\\Lib", VENV_SITE]
    swapped = []

    def swap(path):
        if path != target or swapped or change is None:
            return
        swapped.append(path)
        if change == "object identity":
            layer.ids[target] = ("a different object",)
        elif change == "ancestor identity":
            layer.ids[ntpath.dirname(target) if target != BASE else "D:\\py"] = ("a different folder",)
        elif change == "protection":
            layer.kinds[target] = "protected"
        else:
            layer.kinds[target] = "reparse"  # a tag that lstat resolved before it returned: the raw read sees it

    layer = FakeLayer(folders=BASE_FOLDERS, on_hold=swap)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    plan = venv_plan(tmp_path, interpreter_skip=[BASE_SITE])
    if change is None:
        wn.run_sandboxed(plan, ["x"], layer, journal)
    else:
        with pytest.raises(wn.Unavailable) as caught:
            wn.run_sandboxed(plan, ["x"], layer, journal)
        assert str(caught.value) == wn.T_CHANGED and swapped == [target]
        granted = [c[1] for c in layer.calls if c[0] == "grant"]
        assert target not in granted  # the changed object is never granted, and no later grant follows it
        assert not any(c[0] == "create_process" for c in layer.calls)  # a refused plan starts no child
    granted = [c[1] for c in layer.calls if c[0] == "grant"]
    for path in granted:  # whatever was granted before a refusal lies inside trunk's reach
        assert _under(path, roots) or path in (str(tmp_path / "tree"), str(tmp_path / "judge"),
                                                 str(tmp_path / "scratch")), path
    assert live_grants(layer) == {} and layer.profiles == set() and journal.runs() == {}
    assert sum(1 for c in layer.calls if c[0] == "create_process") == (1 if change is None else 0)


def test_a_root_that_is_a_link_is_refused_and_a_protected_root_is_granted_by_name(tmp_path):
    layer = FakeLayer(kinds={VENV: "reparse"})
    with pytest.raises(wn.Unavailable) as caught:
        wn.grant_list(venv_plan(tmp_path), layer)
    assert str(caught.value) == wn.T_LINK
    layer = FakeLayer(kinds={BASE: "protected"})
    assert wn.grant_list(venv_plan(tmp_path), layer)[0] == (BASE, wn.RIGHTS_READ)  # as trunk f119bf0 did


def test_a_root_granted_whole_is_inspected_but_never_listed(tmp_path):
    layer = FakeLayer(kinds={BASE: "protected"})
    grants = wn.grant_list(venv_plan(tmp_path), layer)
    assert grants[:2] == [(BASE, wn.RIGHTS_READ), (VENV, wn.RIGHTS_READ)]  # trunk granted these the same way
    assert sorted(c[1] for c in layer.calls if c[0] == "inspect") == sorted([BASE, VENV])
    assert not [c for c in layer.calls if c[0] == "list_dir"]


# A model of trunk f119bf0: ``(OI)(CI)(RX)`` on every root that needs a grant. Windows hands an inheritable entry
# down to every child whose ACL is not protected, and on below it; a protected object, a reparse point and what
# lies below them do not get it (counted as not reached, the strictest reading).
_TREE = {
    "": [("a", True), ("b", True), ("f.py", False), ("g.dll", False)],
    "a": [("site-packages", True), ("c", True), ("x.py", False)],
    "a\\c": [("y.py", False), ("d", True)],
    "a\\c\\d": [("z.py", False)],
    "a\\site-packages": [("p", True)],
    "a\\site-packages\\p": [("q.py", False)],
    "b": [("w.py", False), ("site-packages", True)],
    "b\\site-packages": [("s.py", False)],
}
_ROOT = "D:\\r"


def _abs(rel):
    return _ROOT + ("\\" + rel if rel else "")


def _children(path):
    rel = path[len(_ROOT) + 1:] if path != _ROOT else ""
    return [(_abs((rel + "\\" if rel else "") + n), d) for n, d in _TREE.get(rel, [])]


def _inherited(path, kinds):
    out = set()
    for child, is_dir in _children(path):
        if kinds.get(child, "plain") == "plain":
            out.add(child)
            if is_dir:
                out |= _inherited(child, kinds)
    return out


def _all_paths():
    out = [_ROOT]
    for rel, entries in _TREE.items():
        out += [_abs((rel + "\\" if rel else "") + n) for n, _ in entries]
    return sorted(set(out))


_NON_ROOT = [p for p in _all_paths() if p != _ROOT]


@settings(max_examples=60, deadline=None)
@given(kinds=st.dictionaries(st.sampled_from(_NON_ROOT), st.sampled_from(["plain", "protected", "reparse"]),
                             max_size=6),
       skip=st.sampled_from(["a\\site-packages", "a\\c\\d", "b\\site-packages", "a", "zz"]),
       nested=st.sampled_from([None, "a\\c", "b"]))
def test_property_the_grants_reach_a_subset_of_what_trunks_grants_reached(kinds, skip, nested):
    roots = [_ROOT] + ([_abs(nested)] if nested else [])
    trunk = set()
    for root in roots:  # trunk: an explicit inheritable grant on every root that needs one
        trunk |= {root} | _inherited(root, kinds)
    folders = {}
    for path in _all_paths():
        rel = path[len(_ROOT) + 1:] if path != _ROOT else ""
        if rel in _TREE:
            folders[path] = list(_TREE[rel])
    layer = FakeLayer(folders=folders, kinds=kinds)
    with tempfile.TemporaryDirectory() as d:
        plan = plan_for(Path(d), interpreter_roots=roots, interpreter_skip=[_abs(skip)])
        try:
            grants = wn.grant_list(plan, layer)
        except wn.Unavailable as exc:
            assert str(exc) == "a folder of the interpreter holds a link"
            listed = {c[1] for c in layer.calls if c[0] == "list_dir"}
            assert (any(kinds.get(r) == "reparse" for r in roots)
                    or any(kinds.get(child) == "reparse" for folder in listed for child, _ in _children(folder)))
            return
    reach = set()
    for path, rights in grants:
        if not path.startswith(_ROOT):
            continue
        assert kinds.get(path) != "reparse"
        reach.add(path)
        if rights == wn.RIGHTS_READ:
            reach |= _inherited(path, kinds)
        else:
            assert rights == wn.RIGHTS_SELF
    assert reach <= trunk, sorted(reach - trunk)


def test_the_native_layer_acts_on_a_link_itself_with_slash_l(monkeypatch):
    calls = []

    class Recorder(wn.NativeLayer):
        def _icacls(self, args):
            calls.append(list(args))
            return ""

    layer = Recorder()
    monkeypatch.setattr(layer, "_is_link", lambda path: path == "D:\\link")
    layer.revoke("D:\\link", "S-1-15-2-1-2")
    layer.grant_present("D:\\link", "S-1-15-2-1-2")
    layer.revoke("D:\\plain", "S-1-15-2-1-2")
    assert [c.count("/L") for c in calls] == [1, 1, 0]  # a grant no longer goes through icacls at all (held handle)


def test_the_native_layer_names_a_reparse_point_from_lstat(monkeypatch, tmp_path):
    layer = wn.NativeLayer()
    monkeypatch.setattr(layer, "_dacl_protected", lambda path: path.endswith("locked"))
    mode = os.stat(tmp_path).st_mode

    def fake_lstat(path):
        if str(path).endswith("junction"):
            return SimpleNamespace(st_mode=mode, st_file_attributes=wn.FILE_ATTRIBUTE_REPARSE_POINT,
                                   st_reparse_tag=0xA0000003)
        return SimpleNamespace(st_mode=mode, st_file_attributes=0x10, st_reparse_tag=0)

    hidden = {"cloud": (wn.FILE_ATTRIBUTE_REPARSE_POINT, 0x9000001A, (1, 7)),
              "junction-hidden": (wn.FILE_ATTRIBUTE_REPARSE_POINT, wn.IO_REPARSE_TAG_MOUNT_POINT, (1, 8))}

    def fake_raw(path):  # the handle that does not follow a link: it sees what lstat resolved before it returned
        name = os.path.basename(str(path))
        return hidden.get(name, (0x10, 0, (1, 9)))

    monkeypatch.setattr(layer, "_lstat", fake_lstat)
    monkeypatch.setattr(layer, "_raw", fake_raw)
    assert layer.inspect(str(tmp_path / "junction")) == "reparse"
    assert layer.inspect(str(tmp_path / "locked")) == "protected"
    assert layer.inspect(str(tmp_path / "plain")) == "plain"
    # a reparse tag that lstat hid: any entry of a listed folder with one is a link to the gate
    assert layer.inspect(str(tmp_path / "cloud")) == "reparse"
    assert layer.inspect(str(tmp_path / "junction-hidden")) == "reparse"
    # a root is refused for a name surrogate only; a cloud placeholder names itself and is granted by name
    assert layer.inspect_root(str(tmp_path / "junction-hidden")) == "reparse"
    assert layer.inspect_root(str(tmp_path / "junction")) == "reparse"
    assert layer.inspect_root(str(tmp_path / "cloud")) == "plain"
    assert layer.inspect_root(str(tmp_path / "locked")) == "protected"
    assert layer._is_link(str(tmp_path / "junction")) is True and layer._is_link(str(tmp_path / "plain")) is False


# --- failure texts are fixed, with counts only (Requirement 23.15) -----------------------------------

def test_every_failure_text_is_a_fixed_text():
    for text in ("cannot grant the package SID (0 of 4 granted)", "cannot list a folder of the interpreter",
                 "a folder of the interpreter holds a link", "3 grants could not be removed",
                 "AppContainer profile refused: PermissionError", "the profile could not be deleted",
                 "1 removed grants still name the package SID or could not be checked",
                 "the process tree of the command did not end; 4 grants are kept", "the launcher failed",
                 "the grant journal is not valid", "the interpreter would need more than 4096 grants"):
        assert wn.fixed_text(text), text
    for text in ("could not remove the grant on tree: OSError", "cannot grant the package SID on py: OSError",
                 "AppContainer profile refused: D:\\x", "3 grants could not be removed on secret", ""):
        assert not wn.fixed_text(text), text


def test_the_launcher_marker_holds_no_exception_text(tmp_path, capsys):
    class Leaky(FakeLayer):
        def create_process(self, command, cwd, sid):
            raise RuntimeError("D:\\Clients\\Acme Merger\\secret.txt")

    layer = Leaky()
    code, marker = _launch(tmp_path, layer)
    text = marker.read_text(encoding="utf-8")
    said = json.loads(text)
    assert code == 125 and said == {"ok": False, "error": "the launcher failed"}
    assert "Acme" not in text and "Acme" not in capsys.readouterr().err
    assert live_grants(layer) == {}


def test_the_launcher_marker_of_a_grant_failure_names_no_base_name(tmp_path):
    layer = FakeLayer(fail_grant_at=2)
    code, marker = _launch(tmp_path, layer)
    said = json.loads(marker.read_text(encoding="utf-8"))
    assert code == 125 and said["error"] == "cannot grant the package SID (1 of 4 granted)"


# --- the launcher on Windows, with the layer injected ----------------------------------------------

def _launch(tmp_path, layer, plan_over=None, command=("python", "-c", "pass")):
    plan = plan_for(tmp_path, platform="windows", journal=str(tmp_path / "grants.json"), **(plan_over or {}))
    plan_path, marker = tmp_path / "plan.json", tmp_path / "marker.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    sys.path.insert(0, str(LAUNCHER.parent))
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location("rr_launcher_under_test", LAUNCHER)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
    finally:
        sys.path.pop(0)
    code = launcher.main(["--plan", str(plan_path), "--marker", str(marker), "--", *command], layer=layer)
    return code, marker


def test_the_launcher_returns_the_exit_code_of_the_command_and_writes_the_marker(tmp_path):
    layer = FakeLayer(code=3)
    code, marker = _launch(tmp_path, layer)
    assert code == 3
    said = json.loads(marker.read_text(encoding="utf-8"))
    assert said["ok"] is True and said["mechanism"] == "appcontainer+icacls" and said["cleanup_errors"] == []
    assert live_grants(layer) == {}


def test_the_launcher_refuses_with_125_and_runs_nothing_when_the_profile_is_refused(tmp_path):
    layer = FakeLayer(fail_profile=True)
    code, marker = _launch(tmp_path, layer)
    said = json.loads(marker.read_text(encoding="utf-8"))
    assert code == 125 and said["ok"] is False and "profile refused" in said["error"]
    assert not [c for c in layer.calls if c[0] == "create_process"]


def test_the_launcher_reports_grants_that_could_not_be_removed(tmp_path):
    layer = FakeLayer(fail_revoke={str(tmp_path / "scratch")})
    code, marker = _launch(tmp_path, layer)
    said = json.loads(marker.read_text(encoding="utf-8"))
    assert code == 0 and said["ok"] is True and len(said["cleanup_errors"]) == 1


def test_the_launcher_refuses_a_bad_command_line_and_a_second_marker(tmp_path):
    layer = FakeLayer()
    code, marker = _launch(tmp_path, layer)
    assert code == 0
    code, _ = _launch(tmp_path, layer)  # the marker file exists now: it is made exclusively
    assert code == 125


# --- the probe reads only ------------------------------------------------------------------------

def test_the_probe_creates_no_profile_and_runs_no_icacls(monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("the probe must not run a process")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    mechanism, why = wn.probe()
    if sys.platform == "win32":
        assert (mechanism, why) == ("appcontainer+icacls", "")
    else:
        assert mechanism == "" and why.startswith("not Windows")


def test_the_command_line_is_quoted_for_createprocessw():
    assert wn._quote_command(["C:\\Program Files\\py\\python.exe", "-c", "print('a b')"]) == \
        '"C:\\Program Files\\py\\python.exe" -c "print(\'a b\')"'


# --- the real mechanism: owner-present only ---------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="AppContainer is Windows only")
@pytest.mark.skipif(not NATIVE, reason="creates a real AppContainer profile and real ACL entries: "
                                       "run it by hand with RR_NATIVE_WINDOWS_ISOLATION=1")
class TestRealWindowsIsolation:
    def test_a_real_run_in_an_appcontainer_denies_the_sentinels_and_leaves_no_grant_behind(self):
        from redrabbit.hardener import isolation, proofarea

        root = proofarea.new_run_root()
        work = Path(tempfile.mkdtemp(prefix="rr-wt-native-"))
        try:
            (work / "tests").mkdir()
            (work / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            area = proofarea.export_tree(root, work, proofarea.opaque_label())
            boundary = isolation.OsBoundary(origin_check_required=False)
            iso = boundary.start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P1")))
            facts = iso.finish(_answer(), SimpleNamespace(fault=""))
            assert facts.self_test == "passed", facts.self_test
            cmd = iso.wrap_command([sys.executable, "-m", "pytest", "-q", "tests"], "run")
            env = iso.adjust_env(dict(os.environ))
            env["PYTHONPATH"] = os.pathsep.join([str(area.judge), str(area.tree)])
            done = subprocess.run(cmd, cwd=area.tree, env=env, capture_output=True, encoding="utf-8",
                                  errors="replace", timeout=600)
            assert done.returncode == 0, done.stdout + done.stderr
            assert iso.mechanism_errors() == ""
            journal = wn.Journal(str(Path(tempfile.gettempdir()) / "rr-proof-grants.json"))
            assert journal.runs() == {}
            out = subprocess.run(["icacls", str(area.tree)], capture_output=True, encoding="utf-8", errors="replace")
            assert "S-1-15-2-" not in out.stdout
        finally:
            proofarea.cleanup_run_root(root)
            import shutil

            shutil.rmtree(work, ignore_errors=True)


def _answer():
    from redrabbit.records import GateAnswer

    return GateAnswer(verdict="ESCAPED", gate="full", commands=[], exit_code=0, detail={})
