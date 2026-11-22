"""Setup failures of the isolation launcher exit fast and release everything; the self-test
records why it failed and the reason reaches the record, the map and the pass-mark note.

No test touches a real ACL: ``icacls`` is replaced by a stand-in script, and the real
AppContainer launcher is only started with that stand-in, so the first grant fails (or
hangs) before any Python folder is involved.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import _support
from guarddrill import guardmap, isolate, isolation, passmark
from guarddrill.record import decode_record, encode_record
from guarddrill.runner import DrillOptions, run_drill

import test_passmark as tp

RULE_ID = ".kiro/hooks/guard.json#guard"
WINDOWS = sys.platform == "win32"
SECONDS = 15  # "within a few seconds" with room for a slow runner


def _write(path: Path, text: str) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(textwrap.dedent(text))
    return path


def _alive(pid: int) -> bool:
    if WINDOWS:
        done = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=False, timeout=20)
        return str(pid) in done.stdout
    try:
        import os
        os.kill(pid, 0)
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# run_icacls and revoke_grants (any platform)
# ---------------------------------------------------------------------------


@pytest.fixture
def folder():
    root = _support.make_tempdir("rrgd-setupfail-")
    yield root
    _support.remove_tempdir(root)


def test_run_icacls_reports_failure_timeout_and_missing_program(folder, monkeypatch):
    fail = _write(folder / "fail.py", "import sys; sys.exit(5)\n")
    slow = _write(folder / "slow.py", "import time; time.sleep(60)\n")
    monkeypatch.setattr(isolate, "ICACLS_COMMAND", (sys.executable, str(fail)))
    assert isolate.run_icacls("x", [], 10) == "exit code 5"
    monkeypatch.setattr(isolate, "ICACLS_COMMAND", (sys.executable, str(slow)))
    started = time.monotonic()
    assert "timed out" in isolate.run_icacls("x", [], 1)
    assert time.monotonic() - started < SECONDS
    monkeypatch.setattr(isolate, "ICACLS_COMMAND", (str(folder / "no-such-program"),))
    assert isolate.run_icacls("x", [], 5).startswith("cannot start icacls")
    ok = _write(folder / "ok.py", "pass\n")
    monkeypatch.setattr(isolate, "ICACLS_COMMAND", (sys.executable, str(ok)))
    assert isolate.run_icacls("x", [], 10) is None


def test_revoke_grants_tries_every_path_newest_first_and_reports_failures(folder, monkeypatch):
    log = folder / "log.txt"
    stand_in = _write(folder / "icacls.py", f"""
        import sys
        with open({str(log)!r}, "a", encoding="utf-8") as h:
            h.write(sys.argv[1] + "|" + sys.argv[2] + "|" + sys.argv[3] + "\\n")
        sys.exit(5 if sys.argv[1] == "b" else 0)
    """)
    monkeypatch.setattr(isolate, "ICACLS_COMMAND", (sys.executable, str(stand_in)))
    problems = isolate.revoke_grants(["a", "b", "c"], "S-1-15-2-9", budget=10)
    assert log.read_text(encoding="utf-8").splitlines() == [
        "c|/remove:g|*S-1-15-2-9", "b|/remove:g|*S-1-15-2-9", "a|/remove:g|*S-1-15-2-9"]
    assert len(problems) == 1 and problems[0].startswith("could not remove the ACL entry on b")


# ---------------------------------------------------------------------------
# The real launcher with a stand-in icacls (Windows)
# ---------------------------------------------------------------------------

_WRAPPER = """
import sys
sys.path.insert(0, {pkg!r})
import isolate
isolate.ICACLS_COMMAND = (sys.executable, {stand_in!r})
isolate.SETUP_BUDGET = {setup}
isolate.CLEANUP_BUDGET = {cleanup}
isolate._exit(isolate.main(["--backend", "appcontainer", "--", sys.executable, "-c", "print(1)"]))
"""

_STAND_IN = """
import os, sys, time
log = {log!r}
with open(log, "a", encoding="utf-8") as h:
    h.write("%d|%s|%s\\n" % (os.getpid(), sys.argv[2], sys.argv[1]))
count = sum(1 for _ in open(log, encoding="utf-8"))
if {mode!r} == "hang":
    time.sleep(120)
if {mode!r} == "second-fails" and count == 1:
    sys.exit(0)
sys.exit(5)
"""


def _mappings() -> int:
    import winreg
    key = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryInfoKey(handle)[0]
    except OSError:
        return 0


def _launch(folder: Path, mode: str, setup: float = 15, cleanup: float = 8):
    scratch = folder / "scratch"
    scratch.mkdir(exist_ok=True)
    log = folder / "icacls-log.txt"
    stand_in = _write(folder / "icacls_stand_in.py", _STAND_IN.format(log=str(log), mode=mode))
    wrapper = _write(folder / "wrapper.py", _WRAPPER.format(
        pkg=str(Path(isolate.__file__).resolve().parent), stand_in=str(stand_in),
        setup=setup, cleanup=cleanup))
    profiles = _mappings()
    started = time.monotonic()
    done = subprocess.run([sys.executable, str(wrapper)], cwd=str(scratch), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, check=False,
                          stdin=subprocess.DEVNULL)
    elapsed = time.monotonic() - started
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, elapsed, [ln.split("|") for ln in lines], profiles, scratch


@pytest.mark.skipif(not WINDOWS, reason="AppContainer launcher is Windows only")
def test_failing_icacls_exits_fast_and_removes_the_entry_it_tried_to_add(folder):
    done, elapsed, calls, profiles, scratch = _launch(folder, "fail")
    assert done.returncode == isolate.LAUNCHER_FAILURE
    assert elapsed < SECONDS
    assert "icacls grant failed for" in done.stderr and "exit code 5" in done.stderr
    # one grant that failed, then the removal of the same path (the grant may have been partial)
    assert [c[1] for c in calls[:2]] == ["/grant", "/remove:g"] and calls[0][2] == calls[1][2]
    assert Path(calls[0][2]).resolve() == scratch.resolve()
    assert _mappings() == profiles  # the AppContainer profile was deleted again


@pytest.mark.skipif(not WINDOWS, reason="AppContainer launcher is Windows only")
def test_failure_after_a_first_grant_removes_both_entries(folder):
    done, elapsed, calls, profiles, _ = _launch(folder, "second-fails")
    if len(calls) < 4:  # sys.prefix and sys.base_prefix may both be skipped as the same folder
        pytest.skip("only one grant happened on this interpreter layout")
    assert done.returncode == isolate.LAUNCHER_FAILURE and elapsed < SECONDS
    grants = [c[2] for c in calls if c[1] == "/grant"]
    removals = [c[2] for c in calls if c[1] == "/remove:g"]
    assert removals == list(reversed(grants))
    assert _mappings() == profiles


@pytest.mark.skipif(not WINDOWS, reason="AppContainer launcher is Windows only")
def test_hanging_icacls_is_cut_off_and_leaves_no_child(folder):
    done, elapsed, calls, profiles, _ = _launch(folder, "hang", setup=1, cleanup=1)
    assert done.returncode == isolate.LAUNCHER_FAILURE
    assert elapsed < SECONDS
    assert "timed out" in done.stderr
    assert calls, "the stand-in icacls never ran"
    assert not any(_alive(int(c[0])) for c in calls)
    assert _mappings() == profiles


# ---------------------------------------------------------------------------
# The self-test records why it failed
# ---------------------------------------------------------------------------


def test_self_test_records_the_launcher_stderr_line(folder, monkeypatch):
    launcher = _write(folder / "launcher.py", """
        import sys
        sys.stderr.write("isolate: appcontainer failed: icacls grant failed for C:\\\\Py (exit code 5)\\n")
        sys.exit(125)
    """)
    monkeypatch.setattr(isolation, "ISOLATE_PATH", launcher)
    state = isolation.run_self_test("appcontainer", "windows11")
    assert state.self_test == "failed"
    assert state.self_test_reason == "isolate: appcontainer failed: icacls grant failed for C:\\Py (exit code 5)"


def test_self_test_records_a_timeout_and_returns_even_if_a_grandchild_holds_the_pipes(folder, monkeypatch):
    launcher = _write(folder / "launcher.py", """
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(12)"])
        time.sleep(60)
    """)
    monkeypatch.setattr(isolation, "ISOLATE_PATH", launcher)
    monkeypatch.setattr(isolation, "SELF_TEST_TIMEOUT", 2)
    started = time.monotonic()
    state = isolation.run_self_test("bwrap", "linux")
    assert time.monotonic() - started < 25
    assert (state.self_test, state.self_test_reason) == ("failed", "timeout after 2 s")


def test_self_test_reason_for_an_empty_report_and_for_a_pass(folder, monkeypatch):
    launcher = _write(folder / "launcher.py", "import sys; sys.exit(0)\n")
    monkeypatch.setattr(isolation, "ISOLATE_PATH", launcher)
    state = isolation.run_self_test("bwrap", "linux")
    assert state.self_test == "failed"
    assert "launcher exit code 0" in state.self_test_reason and "report" in state.self_test_reason
    assert isolation.IsolationState("bwrap", "passed", "linux", ("p",)).self_test_reason == ""


def test_launcher_reason_is_one_clean_line():
    text = isolation.launcher_reason("noise\nisolate: first\x1b[0m\tline\nisolate: second\n", 125)
    assert text == "isolate: first [0m line"
    assert isolation.launcher_reason("", 7) == "launcher exit code 7"


# ---------------------------------------------------------------------------
# The reason reaches the record, the map and the pass-mark note
# ---------------------------------------------------------------------------

REASON = "isolate: appcontainer failed: icacls grant failed for C:\\Py (exit code 5)"


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    root = _support.make_tempdir("rrgd-setupout-")
    yield root / "out"
    _support.remove_tempdir(root)


def test_reason_reaches_the_record_and_the_map_and_the_refusal_stays(project, out_dir):
    script = _support.write_standin(project / "standins", "exit", 0)
    _support.write_hook_file(project, "guard.json",
                             _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"))
    state = isolation.IsolationState("appcontainer", "failed", "windows11", (), REASON)
    result = run_drill(DrillOptions(project=project, out=out_dir, timeout=30, rules=(RULE_ID,)),
                       self_test_fn=lambda backend: state)
    assert result.exit_code == 0, result.message
    assert result.record.isolation["self_test_reason"] == REASON
    assert result.record.isolation["self_test"] == "failed"
    hook_entries = [e for e in result.record.rabbits if e.rule_id == RULE_ID]
    assert hook_entries and all(e.reason == "no isolation backend" for e in hook_entries)
    on_disk = (out_dir / "guard-drill-record.json").read_text(encoding="utf-8")
    assert decode_record(on_disk).isolation["self_test_reason"] == REASON
    text = " ".join(guardmap.render_map(result.record).split())  # the map wraps at 100 characters
    assert "Isolation: backend appcontainer, self-test failed (" + REASON + ")" in text


def test_older_records_without_the_field_still_load_and_render():
    rec = tp._record({"C-X": "ALLOWED"})
    text = encode_record(rec)
    assert "self_test_reason" not in text
    assert decode_record(text) == rec
    assert "Isolation:" not in guardmap.render_map(rec)  # a passing self-test adds no line


def test_a_non_string_reason_is_rejected():
    rec = dataclasses.replace(tp._record({"C-X": "ALLOWED"}),
                              isolation={"backend": "b", "self_test": "failed", "platform": "linux",
                                         "self_test_reason": "why"})
    data = json.loads(encode_record(rec))
    assert decode_record(json.dumps(data)).isolation["self_test_reason"] == "why"
    data["isolation"]["self_test_reason"] = 7
    with pytest.raises(Exception):
        decode_record(json.dumps(data))


def test_pass_mark_note_names_the_reason():
    failed = dataclasses.replace(tp._record({"C-X": "ALLOWED"}, "windows"), isolation={
        "backend": "appcontainer", "self_test": "failed", "platform": "windows",
        "self_test_reason": REASON})
    records = {"Guard_A": failed, "Guard_B": tp._record({"C-X": "ALLOWED"}, "windows")}
    expected = {"labels": {"Guard_A": {}, "Guard_B": {}}}
    comparison = passmark.compare_pass_mark(expected, records, passmark.plan_setup(True, ["TOKEN"], True))
    notes = [n for n in comparison["notes"] if "self-test" in n]
    assert len(notes) == 1 and notes[0].startswith("Guard_A:") and REASON in notes[0]
    assert "no isolation backend" in notes[0]
    assert REASON in passmark.render_text(comparison)