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

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import isolation_windows as wn

LAUNCHER = Path(wn.__file__).with_name("isolate_launcher.py")
NATIVE = os.environ.get("RR_NATIVE_WINDOWS_ISOLATION") == "1"


class FakeLayer:
    """Records every effect; never touches the host."""

    def __init__(self, *, alive=(), readable=(), fail_grant_at=None, fail_revoke=(), fail_profile=False,
                 fail_process=False, fail_delete=False, code=0, folders=None, sticky=(), fail_list=(),
                 fail_kill=False):
        self.calls: list[tuple] = []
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

    def revoke(self, path, sid):
        self.calls.append(("revoke", path, sid))
        if path in self.fail_revoke:
            raise OSError("access denied")
        if path not in self.sticky:
            self.grants.get(path, set()).discard(sid)

    def grant_present(self, path, sid):
        self.calls.append(("grant_present", path, sid))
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
    with pytest.raises(wn.Unavailable, match="cannot grant the package SID on py: OSError"):
        wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(str(tmp_path / "grants.json")))


def test_a_grant_that_cannot_be_removed_stays_in_the_journal_and_the_next_sweep_removes_it(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer(fail_revoke={str(tmp_path / "tree")})
    code, errors, _facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert len(errors) == 1 and "could not remove the grant on tree" in errors[0]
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
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {"version": 1, "runs": {}}
        data["runs"][profile] = {"pid": pid, "sid": "S-1-15-2-" + where, "grants": [str(tmp_path / where)]}
        Path(path).write_text(json.dumps(data), encoding="utf-8")
        layer.grants[str(tmp_path / where)] = {"S-1-15-2-" + where}
    assert wn.sweep(layer, journal) == []
    assert list(journal.runs()) == ["redrabbit-proof-live"]
    assert live_grants(layer) == {str(tmp_path / "b"): {"S-1-15-2-b"}}
    assert layer.profiles == {"redrabbit-proof-live"}


def test_the_next_run_starts_with_a_sweep_of_the_last_runs_leftovers(tmp_path):
    path = str(tmp_path / "grants.json")
    layer = FakeLayer()
    Path(path).write_text(json.dumps({"version": 1, "runs": {"redrabbit-proof-old": {
        "pid": 1111, "sid": "S-1-15-2-9", "grants": [str(tmp_path / "old")]}}}), encoding="utf-8")
    layer.profiles.add("redrabbit-proof-old")
    layer.grants[str(tmp_path / "old")] = {"S-1-15-2-9"}
    _code, errors, facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, wn.Journal(path))
    assert errors == [] and live_grants(layer) == {} and layer.profiles == set()
    assert ("revoke", str(tmp_path / "old"), "S-1-15-2-9") in layer.calls


def test_a_journal_that_is_not_json_is_an_empty_journal(tmp_path):
    path = tmp_path / "grants.json"
    for text in ("", "not json", "[]", '{"runs": 5}'):
        path.write_text(text, encoding="utf-8")
        assert wn.Journal(str(path)).runs() == {}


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


def test_a_tree_that_does_not_end_is_a_cleanup_error_and_the_grants_are_still_removed(tmp_path):
    layer = FakeLayer(fail_kill=True)
    journal = wn.Journal(str(tmp_path / "grants.json"))
    _code, errors, _facts = wn.run_sandboxed(plan_for(tmp_path), ["x"], layer, journal)
    assert errors == ["the process tree of the command did not end: OSError"]
    assert live_grants(layer) == {} and layer.profiles == set()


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
    assert errors == ["the grant on judge still names the package SID"]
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
    with pytest.raises(wn.Unavailable, match="cannot list a folder of the interpreter: PermissionError"):
        wn.run_sandboxed(venv_plan(tmp_path, interpreter_skip=[BASE_SITE]), ["x"], layer, journal)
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
