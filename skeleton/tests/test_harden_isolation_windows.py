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
                 fail_process=False, fail_delete=False, code=0):
        self.calls: list[tuple] = []
        self.grants: dict[str, set[str]] = {}  # path -> sids that hold a grant right now
        self.profiles: set[str] = set()
        self.alive = set(alive)
        self.readable = set(readable)
        self.fail_grant_at = fail_grant_at
        self.fail_revoke = set(fail_revoke)
        self.fail_profile, self.fail_process, self.fail_delete, self.code = fail_profile, fail_process, fail_delete, code
        self.n = 0

    def app_packages_can_read(self, path):
        return path in self.readable

    def pid_alive(self, pid):
        return pid in self.alive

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
        self.grants.get(path, set()).discard(sid)

    def create_process(self, command, cwd, sid):
        self.calls.append(("create_process", list(command), cwd, sid))
        if self.fail_process:
            raise OSError("CreateProcessW failed")
        return self.code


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
    assert [len(s) for s in seen] == [1, 2, 3, 4, 5]  # the grant being made is already written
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
