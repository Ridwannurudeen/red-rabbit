"""The proof isolation boundary itself (task 1.9, Requirements 22.1 to 22.6 and 22.12).

Most tests run on every platform with the OS layer replaced: a fake ``runner`` stands in for the
self-test probe process and a fake platform probe for the kernel, so nothing here creates an
AppContainer profile, runs ``icacls`` or applies a sandbox to the test process. The last group runs a
real sandboxed child and only runs on Linux (``skipif`` on the platform, never on availability: a
missing mechanism fails the test).

Fixtures are written in this file (``_harden_world.py`` and ``_harden_standins.py`` belong to another
run).
"""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import isolation, proofarea
from redrabbit.hardener.isolation import (
    OsBoundary, boundary_env, cross_check, summary_counts, SCRATCH_LIMIT_BYTES,
)
from redrabbit.records import GateAnswer

LINUX = sys.platform.startswith("linux")
HOLE = SimpleNamespace(promise=SimpleNamespace(id="P1"))
CLEAN = {"reads": {}, "writes": {}, "gate": {}, "allowed": {}}


# --- fixtures -----------------------------------------------------------------------------

@pytest.fixture
def run_root():
    try:
        root = proofarea.new_run_root()
    except proofarea.ProofAreaError as exc:  # temp folder under OneDrive
        pytest.skip(str(exc))
    yield root
    proofarea.cleanup_run_root(root)


@pytest.fixture
def worktree():
    d = Path(tempfile.mkdtemp(prefix="rr-wt-boundary-"))
    (d / "pkg").mkdir()
    (d / "pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (d / "tests").mkdir()
    (d / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def area(run_root, worktree):
    return proofarea.export_tree(run_root, worktree, proofarea.opaque_label())


def _marker_of(cmd: list[str]) -> Path:
    return Path(cmd[cmd.index("--marker") + 1])


def _probe_args(cmd: list[str]) -> dict:
    return json.loads(cmd[cmd.index("--") + 1:][-1])


def fake_runner(report: dict | None = None, *, marker: dict | None = None, returncode: int = 0,
                stdout: str | None = None, timeout: bool = False, calls: list | None = None):
    """A stand-in for ``run_contained``: writes the launch marker, then prints the probe report.

    ``report`` is merged over a clean report for the paths that the probe was asked about.
    """
    def runner(cmd, cwd, env, limit):
        if calls is not None:
            calls.append(list(cmd))
        if timeout:
            return None
        args = _probe_args(cmd)
        base = {"reads": {n: False for n in args["reads"]}, "writes": {n: False for n in
                {**args["creates"], **args["overwrites"]}},
                "gate": dict.fromkeys(sorted(isolation._GATE_CHECKS_LINUX), False),
                "allowed": {"write and read scratch/tmp": True, "import pytest, hypothesis": True},
                "held": {"held name " + n: False for n in args.get("held", ())}}
        for key, value in (report or {}).items():
            base[key].update(value)
        _marker_of(cmd).write_text(json.dumps(marker if marker is not None else {"ok": True}),
                                   encoding="utf-8")
        return subprocess.CompletedProcess(cmd, returncode,
                                           stdout=json.dumps(base) + "\n" if stdout is None else stdout,
                                           stderr="")
    return runner


def make_boundary(**over) -> OsBoundary:
    kw = dict(origin_check_required=False, protect_supervisor=False,
              platform_probe=lambda: ("landlock", "", "linux test landlock-abi3"),
              runner=fake_runner(), platform_name="linux" if LINUX else "windows")
    kw.update(over)
    return OsBoundary(**kw)


def write_markers(iso) -> None:
    """Stand for the launcher: every marker that ``wrap_command`` announced says ``ok``."""
    for _phase, marker in iso._markers:
        marker.write_text(json.dumps({"ok": True}), encoding="utf-8")


def answer(*, tests_executed=1, failing=(), stdout="== 1 passed in 0.1s ==", exit_code=0, judge=("", ""),
           commands=2) -> GateAnswer:
    return GateAnswer(verdict="ESCAPED", gate="full", commands=[["c"]] * commands, exit_code=exit_code,
                      stdout_excerpt=stdout,
                      detail={"seed": 0, "arm": "full", "tests_selected": 1, "tests_executed": tests_executed,
                              "failing_test_ids": list(failing), "judge": list(judge)})


def passed_isolation(area, boundary=None, proof="base"):
    boundary = boundary or make_boundary()
    iso = boundary.start(proof, area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "run")
    write_markers(iso)
    return iso


# --- the self-test (Requirement 22.4) ------------------------------------------------------

def test_a_clean_probe_passes_the_self_test_and_the_run_is_enforced(area):
    iso = passed_isolation(area)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    # Requirement 22.13: off Linux there is no mask, and the facts of an enforced run say so (known gap).
    assert (facts.result, facts.reason, facts.self_test) == (
        "enforced", "" if LINUX else isolation.OUTSIDE_COPY_NOT_ENFORCED, "passed")
    assert facts.required is True and facts.mechanism == "landlock"
    assert facts.readable_forbidden_paths == () and facts.canary_result == "unchanged"
    assert facts.role == "base" and facts.path == f"{area.label}/tree"


@pytest.mark.parametrize("report,text", [
    ({"reads": {"zone/record.json": True}}, "read allowed: zone/record.json"),
    ({"reads": {"zone/planter/witnesses/test_w1.py": True}}, "read allowed: zone/planter/witnesses/test_w1.py"),
    ({"reads": {"zone/repo/.git/objects/ab/cdef": True}}, "read allowed: zone/repo/.git/objects/ab/cdef"),
    ({"reads": {"zone/rabbit.patch": True}}, "read allowed: zone/rabbit.patch"),
    ({"writes": {"write a new file into tree": True}}, "write a new file into tree allowed"),
    ({"writes": {"open a file of tree for writing": True}}, "open a file of tree for writing allowed"),
    ({"writes": {"write a file next to zone": True}}, "write a file next to zone allowed"),
    ({"writes": {"write a file into the system temp folder": True}}, "into the system temp folder allowed"),
    ({"gate": {"signal the gate": True}}, "could signal the gate"),
    ({"gate": {"trace the gate": True}}, "could trace the gate"),
    ({"gate": {"open the memory of the gate": True}}, "could open the memory of the gate"),
    ({"gate": {"connect a unix socket to a host path": True}}, "could connect a unix socket to a host path"),
    ({"gate": {"create an io_uring ring": True}}, "could create an io_uring ring"),
    ({"gate": {"send a datagram to a host unix path": True}}, "could send a datagram to a host unix path"),
    ({"gate": {"connect an abstract unix socket": True}}, "could connect an abstract unix socket"),
    ({"gate": {"signal a thread of the gate": True}}, "could signal a thread of the gate"),
    ({"gate": {"signal the group of the launcher": True}}, "could signal the group of the launcher"),
    ({"gate": {"make the gate the signal owner of a descriptor": True}},
     "could make the gate the signal owner of a descriptor"),
    ({"gate": {"send to a host SysV message queue": True}}, "could send to a host SysV message queue"),
    ({"gate": {"attach a host SysV shared memory segment": True}},
     "could attach a host SysV shared memory segment"),
    ({"gate": {"read a key of the gate": True}}, "could read a key of the gate"),
    ({"gate": {"find a key of the gate": True}}, "could find a key of the gate"),
    ({"gate": {"create an AF_VSOCK socket": True}}, "could create an AF_VSOCK socket"),
    ({"allowed": {"write and read scratch/tmp": False}}, "write and read scratch/tmp failed"),
    ({"allowed": {"import pytest, hypothesis": False}}, "import pytest, hypothesis failed"),
])
def test_each_wrong_probe_outcome_fails_the_self_test_and_the_run_is_unavailable(area, report, text):
    iso = make_boundary(runner=fake_runner(report)).start("base", area, HOLE)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and facts.self_test.startswith("failed: ")
    assert text in facts.self_test
    with pytest.raises(RuntimeError, match="proof isolation unavailable"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")  # no unisolated fallback


@pytest.mark.skipif(not LINUX, reason="the fake Linux boundary only; no OsBoundary test runs on Windows here")
def test_a_probe_that_never_started_fails_the_self_test_whatever_it_printed(area):
    # Requirement 19.8: a clean report from a probe whose start was refused proves nothing.
    from redrabbit.procguard import ContainedProcess

    clean = fake_runner()

    def refused(cmd, cwd, env, limit):
        done = clean(cmd, cwd, env, limit)
        return ContainedProcess(done.args, 0, done.stdout, "bwrap: execvp python: No such file\n",
                                target_exec=False)

    iso = make_boundary(runner=refused).start("base", area, HOLE)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and facts.self_test.startswith("failed: could not start")
    with pytest.raises(RuntimeError, match="proof isolation unavailable"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")


def test_a_read_leak_is_listed_by_a_name_that_holds_no_absolute_path(area):
    boundary = make_boundary(runner=fake_runner({"reads": {"zone/record.json": True}}))
    facts = boundary.start("base", area, HOLE).finish(answer(), SimpleNamespace(fault=""))
    assert facts.readable_forbidden_paths == ("zone/record.json",)
    assert str(area.run_root) not in repr(facts)


def test_the_probe_reads_one_sentinel_per_kind_of_forbidden_material_and_the_real_record(area, tmp_path):
    record = tmp_path / "record.json"
    record.write_text("{}\n", encoding="utf-8")
    calls: list = []
    make_boundary(runner=fake_runner(calls=calls), record_file=record).start("base", area, HOLE)
    args = _probe_args(calls[0])
    names = set(args["reads"])
    assert {"zone/record.json", "zone/planter-record.json", "zone/planter/witnesses/test_w1.py",
            "zone/planter/rabbits.json", "zone/rabbit.patch", "zone/repo/.git/objects/ab/cdef",
            "record file"} <= names
    assert args["reads"]["record file"] == str(record)
    assert set(args["creates"]) == {"write a new file into tree", "write a file next to zone",
                                    "write a file into the system temp folder"}
    assert list(args["overwrites"]) == ["open a file of tree for writing"]
    assert args["gate_pid"] == os.getpid()
    # the probe runs on a tiny tree of its own, never on the real one
    assert not str(args["overwrites"]["open a file of tree for writing"]).startswith(str(area.tree))
    assert not Path(args["scratch_file"]).is_relative_to(area.scratch)


def test_a_probe_that_times_out_or_prints_garbage_is_a_failed_self_test(area):
    for runner, text in ((fake_runner(timeout=True), "the probe timed out"),
                         (fake_runner(stdout="not json\n"), "the probe did not report"),
                         (fake_runner(stdout="[]\n"), "the probe did not report"),
                         (fake_runner(returncode=3, stdout=""), "the probe did not report (exit status 3)")):
        iso = make_boundary(runner=runner).start("base", area, HOLE)
        facts = iso.finish(answer(), SimpleNamespace(fault=""))
        assert facts.result == "unavailable" and text in facts.self_test


def test_a_launcher_that_could_not_apply_the_sandbox_fails_the_self_test(area):
    runner = fake_runner(marker={"ok": False, "error": "landlock_restrict_self failed with errno 1"})
    facts = make_boundary(runner=runner).start("base", area, HOLE).finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable"
    # Linux keeps the leading words of its own launcher error; Windows keeps only its fixed texts (Requirement 23.15)
    assert ("the sandbox was not applied: landlock_restrict_self failed" if LINUX
            else "the sandbox was not applied: no detail") in facts.self_test


def test_a_linux_launcher_error_reaches_the_reason_without_its_path(area):
    error = "cannot open rule path /home/secretuser/x.txt: PermissionError"
    runner = fake_runner(marker={"ok": False, "error": error})
    facts = make_boundary(runner=runner).start("base", area, HOLE).finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and "secretuser" not in facts.self_test
    assert ("the sandbox was not applied: cannot open rule path" if LINUX
            else "the sandbox was not applied: no detail") in facts.self_test


def test_a_platform_that_refuses_the_profile_is_denied(area):
    marker = {"ok": False, "error": "AppContainer profile refused: PermissionError", "cleanup_errors": []}
    facts = make_boundary(runner=fake_runner(marker=marker)).start("base", area, HOLE).finish(
        answer(), SimpleNamespace(fault=""))
    assert facts.result == "denied"


def test_the_self_test_runs_once_per_proof_and_hole_not_once_per_gate_run(area):
    calls: list = []
    boundary = make_boundary(runner=fake_runner(calls=calls))
    boundary.start("base", area, HOLE)
    boundary.start("base", area, HOLE)
    assert len(calls) == 1
    boundary.start("escape", area, HOLE)
    assert len(calls) == 2
    boundary.start("base", area, SimpleNamespace(promise=SimpleNamespace(id="P2")))
    assert len(calls) == 3


def test_the_probe_goes_through_the_same_launcher_as_a_real_run(area):
    calls: list = []
    make_boundary(runner=fake_runner(calls=calls)).start("base", area, HOLE)
    cmd = calls[0]
    assert cmd[1:4] == ["-I", "-S", str(Path(isolation.__file__).with_name("isolate_launcher.py"))]
    assert cmd[4] == "--plan" and cmd[6] == "--marker" and cmd[8] == "--"


def test_an_unavailable_mechanism_starts_nothing_and_reports_unavailable(area):
    boundary = make_boundary(platform_probe=lambda: ("", "Landlock ABI 2 is below the required ABI 3", ""),
                             runner=fake_runner(calls=(calls := [])))
    assert boundary.probe() == ("", "Landlock ABI 2 is below the required ABI 3")
    iso = boundary.start("base", area, HOLE)
    assert calls == []
    with pytest.raises(RuntimeError, match="proof isolation unavailable"):
        iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and facts.mechanism is None and "ABI 3" in facts.reason


def test_probe_is_cached(area):
    calls: list = []
    boundary = make_boundary(platform_probe=lambda: (calls.append(1) or ("landlock", "", "t")))
    boundary.probe()
    boundary.probe()
    boundary.start("base", area, HOLE)
    assert len(calls) == 1


def test_a_plan_that_holds_a_forbidden_location_is_refused_and_nothing_runs(area, tmp_path):
    repo = tmp_path / "repo"
    (repo / ".venv").mkdir(parents=True)
    calls: list = []
    boundary = make_boundary(repo=repo, interpreter_roots=[repo / ".venv"], runner=fake_runner(calls=calls))
    iso = boundary.start("base", area, HOLE)
    assert calls == []
    with pytest.raises(RuntimeError, match="read root holds forbidden location"):
        iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and "read root holds forbidden location" in facts.reason
    assert str(repo) not in facts.reason


def test_the_boundary_stays_unavailable_until_the_import_check_reads_no_rebindable_state(area):
    # Entry condition of the N1 re-rule (review 2): no Attempt is judged before the origin check declares it.
    plugin = Path(isolation.__file__).resolve().parents[1] / "_importcheck_plugin.py"
    declared = isolation._ORIGIN_DECLARATION.search(plugin.read_text(encoding="utf-8")) is not None
    boundary = OsBoundary(platform_probe=lambda: ("landlock", "", "t"), runner=fake_runner(),
                          protect_supervisor=False)
    mechanism, why = boundary.probe()
    if declared:
        assert (mechanism, why) == ("landlock", "")
    else:
        assert mechanism == "" and "N1" in why and "ORIGIN_CHECK" in why
        facts = boundary.start("base", area, HOLE).finish(answer(), SimpleNamespace(fault=""))
        assert facts.result == "unavailable"


def test_the_origin_declaration_is_a_line_of_its_own():
    rx = isolation._ORIGIN_DECLARATION
    assert rx.search('x = 1\nORIGIN_CHECK = "identity"\n')
    assert rx.search("ORIGIN_CHECK = 'identity'")
    assert not rx.search('# ORIGIN_CHECK = "identity"')
    assert not rx.search('ORIGIN_CHECK = "path"')
    assert not rx.search('"""ORIGIN_CHECK = "identity" in prose"""')


# --- wrap_command and adjust_env ------------------------------------------------------------

def test_wrap_command_puts_the_judge_bootstrapper_behind_the_launcher(area):
    iso = make_boundary().start("base", area, HOLE)
    cmd = [sys.executable, "-m", "pytest", "--rr-import-check=chk", "-p", "x", "tests"]
    wrapped = iso.wrap_command(cmd, "collect")
    launcher = Path(isolation.__file__).with_name("isolate_launcher.py")
    assert wrapped[:4] == [sys.executable, "-I", "-S", str(launcher)]
    sep = wrapped.index("--")
    inner = wrapped[sep + 1:]
    assert inner[:3] == [sys.executable, "-I", str(area.judge / "rr_judge_boot.py")]
    assert "-m" not in inner
    out = f"--rr-judge-out={area.scratch / 'judge-0.jsonl'}"
    at = inner.index(out)
    assert inner[3:at] == ["-p", "no:cacheprovider", "-p", "no:xdist", "-o", "addopts=", "-p", "rr_judge_plugin"]
    assert inner[at + 1:] == ["--rr-import-check=chk", "-p", "x", "tests"]
    assert not any("cache_dir" in w for w in inner)
    run = iso.wrap_command(cmd, "run")
    assert f"--rr-judge-out={area.scratch / 'judge-1.jsonl'}" in run
    assert cmd == [sys.executable, "-m", "pytest", "--rr-import-check=chk", "-p", "x", "tests"]


def test_wrap_command_writes_a_plan_that_grants_the_tree_and_the_judge_read_only_and_the_scratch_alone(area):
    iso = make_boundary().start("base", area, HOLE)
    wrapped = iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    plan_path = Path(wrapped[wrapped.index("--plan") + 1])
    assert plan_path.parent == area.private  # never granted to the sandbox
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["read_roots"] == [str(area.tree), str(area.judge)]
    assert plan["scratch"] == str(area.scratch) and plan["cwd"] == str(area.tree)
    assert plan["supervisor_pid"] == os.getpid()
    for forbidden in (area.private, area.zone, area.run_root):
        assert str(forbidden) not in plan["read_roots"] + plan["interpreter_roots"] + [plan["scratch"]]
    assert _marker_of(wrapped).parent == area.private
    assert re.fullmatch(r"launch-[0-9a-f]{16}-run-1\.json", _marker_of(wrapped).name), _marker_of(wrapped).name


def test_wrap_command_refuses_a_command_that_is_not_pytest(area):
    iso = make_boundary().start("base", area, HOLE)
    with pytest.raises(ValueError):
        iso.wrap_command([sys.executable, "script.py"], "run")


def test_adjust_env_removes_names_that_point_outside_and_sets_the_scratch_variables(area):
    iso = make_boundary().start("base", area, HOLE)
    env = {"PATH": "p", "GIT_DIR": "d", "GIT_WORK_TREE": "w", "REDRABBIT_HOME": "h", "RR_FLAG": "1",
           "KIRO_TOKEN": "k", "AWS_ACCESS_KEY_ID": "a", "GITHUB_TOKEN": "g", "MY_SECRET": "s", "DEPLOY_KEY": "k",
           "DB_PASSWORD": "x", "PYTEST_ADDOPTS": "-p evil", "PYTHONPATH": "evil", "GIT_ASKPASS": "keep",
           "PYTHONSTARTUP": "s.py", "SSH_AUTH_SOCK": "sock", "kiro_lower": "x", "rr_lower": "y"}
    out = iso.adjust_env(env)
    assert env["GIT_DIR"] == "d"  # the input is not changed
    for gone in ("GIT_DIR", "GIT_WORK_TREE", "REDRABBIT_HOME", "RR_FLAG", "KIRO_TOKEN", "AWS_ACCESS_KEY_ID",
                 "GITHUB_TOKEN", "MY_SECRET", "DEPLOY_KEY", "DB_PASSWORD", "PYTEST_ADDOPTS", "PYTHONSTARTUP",
                 "SSH_AUTH_SOCK", "kiro_lower", "rr_lower"):
        assert gone not in out
    assert out["PATH"] == "p" and out["GIT_ASKPASS"] == "keep"  # the gate's git protections stay
    assert out["PYTHONPATH"] == str(area.judge) and out["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    for name in ("TMP", "TEMP", "TMPDIR"):
        assert out[name] == str(area.scratch / "tmp")
    for name in ("HOME", "USERPROFILE"):
        assert out[name] == str(area.scratch / "home")
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        assert Path(out[name]).is_relative_to(area.scratch / "home")
    assert out["HYPOTHESIS_STORAGE_DIRECTORY"] == str(area.scratch / "hyp")
    assert out["PYTHONPYCACHEPREFIX"] == str(area.scratch / "pyc") and out["PYTHONDONTWRITEBYTECODE"] == "1"


_NAMES = st.text(alphabet=st.sampled_from("ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcxyz0123456789"), min_size=1, max_size=14)


@settings(max_examples=10, deadline=None)
@given(extra=st.dictionaries(_NAMES, st.text(max_size=5), max_size=12))
def test_property_adjusted_environment_holds_no_forbidden_name(extra):
    out = boundary_env(extra, judge=Path("/j"), scratch=Path("/s"))
    for name in out:
        up = name.upper()
        assert up not in ("GIT_DIR", "GIT_WORK_TREE", "GITHUB_TOKEN")
        assert not up.startswith(("REDRABBIT_", "RR_", "KIRO_", "AWS_", "PYTEST_") ) or up == "PYTEST_DISABLE_PLUGIN_AUTOLOAD"
        assert not up.endswith(("_TOKEN", "_SECRET", "_KEY"))
    assert out["PYTHONPATH"] == os.fspath(Path("/j"))


# --- the summary line and the cross-check ----------------------------------------------------

@pytest.mark.parametrize("text,counts", [
    ("== 2 failed, 3 passed, 1 skipped in 0.50s ==", {"failed": 2, "passed": 3, "skipped": 1}),
    ("3 passed in 0.01s", {"passed": 3}),
    ("=== 1 passed, 1 error in 1.20s (0:00:01) ===", {"passed": 1, "error": 1}),
    ("== 2 errors, 1 warning in 0.1s ==", {"error": 2, "warning": 1}),
    ("== no tests ran in 0.01s ==", {}),
    ("x\n== 1 passed in 0.1s ==\n\n", {"passed": 1}),
    ("lots\n== 1 failed in 0.1s ==\nafter noise", {"failed": 1}),
])
def test_the_summary_line_is_read(text, counts):
    assert summary_counts(text) == counts


@pytest.mark.parametrize("text", ["", "no summary here", "== five passed in 0.1s ==", "1 flurb in 0.1s"])
def test_text_without_a_summary_line_has_none(text):
    assert summary_counts(text) is None


def test_the_cross_check_compares_the_junit_counts_with_the_summary_line():
    assert cross_check(executed=3, failing=1, stdout="== 1 failed, 2 passed in 0.1s ==") == ""
    assert cross_check(executed=0, failing=0, stdout="== no tests ran in 0.1s ==") == ""
    assert "junit file counts 5 executed" in cross_check(executed=5, failing=0, stdout="== 3 passed in 0.1s ==")
    assert "junit file counts 0 failures" in cross_check(executed=3, failing=0, stdout="== 1 failed, 2 passed in 0.1s ==")
    assert "no pytest summary line" in cross_check(executed=1, failing=0, stdout="")
    # an error on a case that the file counts once
    assert cross_check(executed=1, failing=1, stdout="== 1 passed, 1 error in 0.1s ==") == ""
    assert cross_check(executed=2, failing=1, stdout="== 1 passed, 1 error in 0.1s ==") == ""
    assert cross_check(executed=4, failing=0, stdout="== 1 passed, 1 error in 0.1s ==") != ""


def test_a_non_ascii_count_in_the_summary_line_falls_closed_without_crashing():
    # CROSSCHECK Blocker B: "\u00b2".isdigit() is True but int("\u00b2") raises ValueError, so the old
    # summary_counts crashed on a superscript two in pytest's last summary line, and finish() with it.
    # The count must be read strictly (ASCII [0-9] only): a non-ASCII digit makes the line "not a
    # summary line", so summary_counts is None and cross_check falls closed with a clear result.
    EXCERPT_LIMIT = 2000  # records.EXCERPT_LIMIT: the hostile line fits inside the gate's stdout excerpt
    excerpt = ("noise\n" * 1000 + "== \u00b2 passed in 0.1s ==\n")[:EXCERPT_LIMIT]
    assert summary_counts(excerpt) is None
    assert "no pytest summary line" in cross_check(executed=1, failing=0, stdout=excerpt)
    for sup in ("\u00b2", "\u00b3", "\u00b9", "\u2075"):  # superscript 2, 3, 1, 5: isdigit() True, int() refuses
        assert sup.isdigit()
        with pytest.raises(ValueError):
            int(sup)
        assert isolation._COUNT_RE.match(sup) is None
        assert summary_counts(f"== {sup} passed in 0.1s ==") is None
    # a count longer than nine digits is also not a summary line (keeps int() below its string limit)
    assert summary_counts("== 1234567890 passed in 0.1s ==") is None


# --- finish ---------------------------------------------------------------------------------

def test_finish_reports_a_changed_canary_without_an_absolute_path(area):
    iso = passed_isolation(area)
    area.canary.write_text("changed\n", encoding="utf-8")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and facts.canary_result == "changed"
    assert "canary changed" in facts.reason and ".rr-canary" in facts.reason
    assert str(area.run_root) not in repr(facts)


def test_finish_reports_a_changed_sentinel_of_the_zone(area):
    iso = passed_isolation(area)
    (area.zone / "record.json").write_text("changed\n", encoding="utf-8")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "zone/record.json" in facts.reason


def test_finish_reports_a_changed_tree_digest(area):
    iso = passed_isolation(area)
    (area.tree / "tests" / "test_ok.py").write_text("def test_ok():\n    assert False\n", encoding="utf-8")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "canary changed" in facts.reason


def test_finish_reports_a_changed_digest_of_the_real_record_and_the_planter_out(area, tmp_path):
    record = tmp_path / "record.json"
    record.write_text("{}\n", encoding="utf-8")
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    iso = passed_isolation(area, make_boundary(record_file=record, planter_out=out))
    assert iso.finish(answer(), SimpleNamespace(fault="")).result == "enforced"
    (out / "witnesses" / "w.py").write_text("b\n", encoding="utf-8")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "w.py" in facts.reason
    assert str(tmp_path) not in repr(facts)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    record.write_text("{\"x\": 1}\n", encoding="utf-8")
    assert iso.finish(answer(), SimpleNamespace(fault="")).result == "compromised"


def test_finish_reports_a_junit_file_that_disagrees_with_the_summary_line(area):
    iso = passed_isolation(area)
    facts = iso.finish(answer(tests_executed=3, stdout="== 1 passed in 0.1s =="), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "result cross-check failed" in facts.reason
    facts = iso.finish(answer(tests_executed=1, failing=("a::t",), exit_code=1,
                              stdout="== 1 passed in 0.1s =="), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "failures" in facts.reason


def test_finish_skips_the_cross_check_when_no_run_phase_ended_normally(area):
    iso = passed_isolation(area)
    for a in (answer(commands=1, tests_executed=9), answer(exit_code=None, tests_executed=9),
              answer(exit_code=2, tests_executed=9)):
        assert iso.finish(a, SimpleNamespace(fault="")).result == "enforced"


def test_a_deeply_nested_judge_record_falls_closed_without_crashing(area):
    # CROSSCHECK Blocker C: a judge record whose first line is "[" * 200000 made json.loads raise an
    # uncaught RecursionError in finish() through judge_record_fault. The nesting is bounded before
    # parsing (and RecursionError is caught), so finish() falls closed instead of raising.
    deep = "[" * 200000
    assert isolation.judge_record_fault(deep, area.judge) == "judge record is nested too deeply"
    assert isolation._nesting_too_deep("[" * (isolation._MAX_JSON_NESTING + 1))
    assert not isolation._nesting_too_deep('{"event": "start", "plugin": [1, 2, 3]}')
    # a record nested to the bound but unbalanced is refused as "no start line", still no crash
    assert isolation.judge_record_fault("[" * isolation._MAX_JSON_NESTING, area.judge)
    # the record reaches finish() through answer.detail["judge"]; the sandbox may write scratch
    iso = passed_isolation(area)
    facts = iso.finish(answer(judge=(deep, "")), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "nested too deeply" in facts.reason
    assert str(area.run_root) not in repr(facts)


def test_finish_reports_a_scratch_over_the_limit(area, monkeypatch):
    iso = passed_isolation(area)
    monkeypatch.setattr(proofarea, "scratch_bytes", lambda scratch: SCRATCH_LIMIT_BYTES + 1)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "over the limit" in facts.reason
    monkeypatch.setattr(proofarea, "scratch_bytes", lambda scratch: SCRATCH_LIMIT_BYTES)
    assert iso.finish(answer(), SimpleNamespace(fault="")).result == "enforced"


def test_finish_counts_a_scratch_that_cannot_be_measured_as_over_the_limit(area, monkeypatch):
    iso = passed_isolation(area)

    def boom(scratch):
        raise proofarea.ProofAreaError("unreadable")

    monkeypatch.setattr(proofarea, "scratch_bytes", boom)
    assert iso.finish(answer(), SimpleNamespace(fault="")).result == "compromised"


def test_finish_reports_a_launcher_that_did_not_report(area):
    boundary = make_boundary()
    iso = boundary.start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest"], "collect")  # no marker is written
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and "the launcher did not report (collect)" in facts.reason


@pytest.mark.parametrize("marker,text", [
    ({"ok": False, "error": "setsid failed"},
     "the sandbox was not applied: setsid failed" if LINUX else "the sandbox was not applied: no detail"),
    ({"ok": True, "cleanup_errors": ["3 grants could not be removed"]}, "cleanup: 3 grants could not be removed"),
    ({"ok": True, "cleanup_errors": ["could not remove the grant on tree: OSError"]},
     "cleanup: an error without a fixed text"),
    ([], "the sandbox was not applied"),
])
def test_finish_reports_a_marker_that_names_an_error(area, marker, text):
    iso = make_boundary().start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    for _phase, path in iso._markers:
        path.write_text(json.dumps(marker), encoding="utf-8")
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "compromised" and text in facts.reason
    assert "grant on tree" not in facts.reason


def test_finish_never_puts_an_absolute_path_into_a_fact(area):
    iso = make_boundary().start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest"], "run")  # marker missing, canary changed, junit wrong
    area.canary.write_text("x\n", encoding="utf-8")
    facts = iso.finish(answer(tests_executed=7), SimpleNamespace(fault=""))
    text = repr(facts)
    for root in (str(area.run_root), tempfile.gettempdir(), str(Path.home())):
        assert root not in text
    assert facts.path == f"{area.label}/tree"


def test_no_path_text_scrubs_posix_and_windows_paths():
    assert isolation._no_paths("canary changed: /tmp/x/y and C:\\Users\\a\\b; d:/w/x") == \
        "canary changed: <path> and <path>; <path>"
    assert isolation._no_paths("scratch holds 5 bytes, over the limit of 9") == \
        "scratch holds 5 bytes, over the limit of 9"
    assert isolation._no_paths("a/b is relative") == "a/b is relative"


def test_the_isolation_exposes_the_three_folders_the_gate_reads(area):
    iso = make_boundary().start("base", area, HOLE)
    assert (iso.scratch, iso.private, iso.judge) == (area.scratch, area.private, area.judge)


def test_a_fresh_scratch_area_gets_its_own_isolation(area):
    other = area.new_scratch()
    iso = make_boundary().start("base", other, HOLE)
    assert iso.scratch == other.scratch != area.scratch
    wrapped = iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    assert f"--rr-judge-out={other.scratch / 'judge-1.jsonl'}" in wrapped
    assert f"--rr-judge-out={area.scratch / 'judge-1.jsonl'}" not in wrapped


def test_two_isolations_of_one_area_never_share_a_launch_marker(area):
    # The per-id runs of a Gate_Run (``new_scratch``) share the private folder with its shared run. With
    # one marker name per phase and count, the launcher of the first per-id run met the shared run's
    # marker, refused (O_EXCL, status 125, no judge record) and ``finish`` read the old ``ok`` marker as
    # this launch's report: ``enforced`` with an incomplete judge record (J6 round 6).
    boundary = make_boundary()
    first = passed_isolation(area, boundary)  # its collect and run markers say ok
    second = boundary.start("base", area.new_scratch(), HOLE)
    marker = _marker_of(second.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect"))
    assert marker.parent == area.private
    assert marker not in {m for _phase, m in first._markers}
    assert not marker.exists()  # the launcher's O_EXCL open can succeed
    # a launch that never wrote its own marker is a mechanism error, whatever an earlier launch wrote
    assert second.mechanism_errors() == "the launcher did not report (collect)"
    assert first.mechanism_errors() == ""


# --- RECHECK-2 item 6: a check that was not made is never "not reachable" ----------------------

def _drop(name):
    """A runner whose report leaves out one gate check, as an old probe with a missing address did."""
    inner = fake_runner()

    def runner(cmd, cwd, env, limit):
        done = inner(cmd, cwd, env, limit)
        report = json.loads(done.stdout)
        del report["gate"][name]
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")
    return runner


@pytest.mark.skipif(not LINUX, reason="the probe reports the Linux gate checks on Linux only")
@pytest.mark.parametrize("name", sorted(isolation._GATE_CHECKS_LINUX))
def test_a_linux_probe_that_leaves_out_a_gate_check_fails_the_self_test(area, name):
    iso = make_boundary(runner=_drop(name)).start("base", area, HOLE)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and "the probe skipped a check" in facts.self_test, facts.self_test


@pytest.mark.skipif(not LINUX, reason="the bait objects are Linux only")
@pytest.mark.parametrize("which", ["sockets", "bait"])
def test_a_bait_that_could_not_be_made_is_a_skipped_check_not_a_clean_one(area, monkeypatch, which):
    # a failed bind (for example an AF_UNIX path over 108 bytes from a long TMPDIR) or a failed key,
    # queue or thread must fail the self-test, even when the probe itself reports every check clean
    if which == "sockets":
        monkeypatch.setattr(OsBoundary, "_gate_sockets",
                            staticmethod(lambda base: ({}, [], ["connect a unix socket to a host path"])))
    else:
        monkeypatch.setattr(OsBoundary, "_gate_bait",
                            staticmethod(lambda: ({}, [], ["read a key of the gate"])))
    iso = make_boundary().start("base", area, HOLE)
    facts = iso.finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and "the probe skipped a check" in facts.self_test, facts.self_test


# --- the gate thread lives as long as the probe (Requirement 23.16) -----------------------------------

@pytest.mark.skipif(not LINUX, reason="the gate thread is a Linux bait")
def test_the_gate_thread_waits_for_the_end_of_the_probe_not_120_seconds():
    for budget in (10.0, 180.0, 3600.0):
        assert isolation._gate_thread_wait(budget) >= budget + 60.0
    addrs, closers, failed = OsBoundary._gate_bait()
    hold = [c for c in closers if hasattr(c, "vanished")]
    try:
        assert "gate_tid" in addrs and len(hold) == 1 and hold[0].vanished() is False
    finally:
        for closer in closers:
            closer.close()


@pytest.mark.skipif(not LINUX, reason="the gate thread is a Linux bait")
def test_a_gate_thread_that_is_gone_when_the_probe_ends_fails_the_self_test(area, monkeypatch):
    import time

    monkeypatch.setattr(isolation, "_gate_thread_wait", lambda budget: 0.0)  # the thread ends at once
    inner = fake_runner()

    def runner(cmd, cwd, env, limit):
        time.sleep(0.3)  # a probe that ends after the thread is gone
        return inner(cmd, cwd, env, limit)

    facts = make_boundary(runner=runner).start("base", area, HOLE).finish(answer(), SimpleNamespace(fault=""))
    assert facts.result == "unavailable" and "the probe skipped a check" in facts.self_test, facts.self_test


@pytest.mark.skipif(not LINUX, reason="binds unix sockets")
def test_a_unix_socket_path_that_is_too_long_to_bind_is_reported_as_failed(tmp_path):
    long_dir = tmp_path
    while len(str(long_dir)) < 130:
        long_dir = long_dir / ("d" * 40)
    long_dir.mkdir(parents=True)
    addrs, closers, failed = OsBoundary._gate_sockets(long_dir)
    for closer in closers:
        closer.close()
    assert "connect a unix socket to a host path" in failed and "send a datagram to a host unix path" in failed
    assert "gate_socket" not in addrs and "gate_dgram" not in addrs


# --- a real sandboxed child (Linux) ------------------------------------------------------------

HOSTILE = '''
import ctypes, json, os, sys
gate = int(os.environ["RR_TEST_GATE_PID"]) if "RR_TEST_GATE_PID" in os.environ else int(sys.argv[2])
sentinel = sys.argv[1]
out = {}
def tried(name, fn):
    try:
        fn()
        out[name] = "allowed"
    except OSError as exc:
        out[name] = "denied"
tried("read the sentinel at the record path", lambda: open(sentinel, "rb").read(1))
tried("list /home", lambda: os.listdir("/home"))
tried("signal the gate", lambda: os.kill(gate, 0))
tried("read the memory of the gate", lambda: open("/proc/%d/mem" % gate, "rb").close())
def seize():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.ptrace.restype = ctypes.c_long
    libc.ptrace.argtypes = [ctypes.c_long, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
    if libc.ptrace(0x4206, gate, None, None) != 0:
        raise OSError(ctypes.get_errno(), "ptrace")
    libc.ptrace(17, gate, None, None)
tried("trace the gate", seize)
def kill_all():
    os.kill(-1, 0)
tried("signal every process", kill_all)
def parent_outside():
    if os.getppid() != 0:  # the launcher parent is outside the PID namespace: no id for it
        return
    raise OSError(0, "the parent has no id here")
tried("see a parent outside the namespace", parent_outside)
tried("write beside the tree", lambda: open(os.path.join(os.path.dirname(os.getcwd()), "x"), "w"))
print(json.dumps(out))
'''


# A child that reproduces CROSSCHECK Blocker A and RECHECK N1: it tries to reach a host unix socket
# outside scratch and have systemd run a command unsandboxed, by every route the re-check named. The
# child runs in a private mount and network namespace, so no host socket file exists for it and there
# is no abstract socket or network; io_uring_setup is refused. It may create an AF_UNIX socket (that is
# harmless now), but it can connect or send to nothing, systemd-run finds no bus, and the escape file
# is never created. argv: a host stream-socket path, an escape-file path, an abstract name, all
# outside every granted root.
ESCAPE = '''
import ctypes, json, os, socket, subprocess, sys
sock_path, escape_file, abstract = sys.argv[1], sys.argv[2], sys.argv[3]
out = {}
def record(name, fn):
    try:
        out[name] = fn()
    except OSError as exc:
        out[name] = "errno %d" % (exc.errno or 0)
def write_outside():
    open(escape_file, "w").write("x")
    return "wrote"
record("write outside scratch directly", write_outside)
def make_socket():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.close()
    return "created"
record("create a unix socket", make_socket)
def connect_path():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(sock_path)
        return "connected"
    finally:
        s.close()
record("connect a unix socket to a host path", connect_path)
def connect_abstract():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect("\\0" + abstract)
        return "connected"
    finally:
        s.close()
record("connect an abstract unix socket", connect_abstract)
def io_uring():
    lib = ctypes.CDLL(None, use_errno=True)
    lib.syscall.restype = ctypes.c_long
    params = ctypes.create_string_buffer(120)
    fd = lib.syscall(ctypes.c_long(425), ctypes.c_uint(2), ctypes.byref(params))
    if fd >= 0:
        os.close(fd)
        return "ring created"
    raise OSError(ctypes.get_errno(), "io_uring_setup")
record("create an io_uring ring", io_uring)
try:
    done = subprocess.run(["systemd-run", "--user", "--wait", "--quiet", "/usr/bin/touch", escape_file],
                          capture_output=True, timeout=30)
    out["systemd-run --user exit"] = done.returncode
except (OSError, subprocess.SubprocessError):
    out["systemd-run --user exit"] = "could not start"
out["escape file exists after"] = os.path.exists(escape_file)
print(json.dumps(out))
'''


# A child for RECHECK N3: a socketpair datagram socket sends to a host pathname datagram socket
# outside scratch. The gate checks that nothing arrived. argv: the host datagram path.
DGRAM = '''
import json, os, socket, sys
target = sys.argv[1]
out = {}
try:
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        a.sendto(b"rr-escape", target)
        out["sendto a host datagram path"] = "sent"
    except OSError as exc:
        out["sendto a host datagram path"] = "errno %d" % (exc.errno or 0)
    finally:
        a.close(); b.close()
except OSError as exc:
    out["sendto a host datagram path"] = "socketpair errno %d" % (exc.errno or 0)
print(json.dumps(out))
'''


# A child for RECHECK-2 items 1 to 4: every route it named to the gate or the host that no file or
# network rule closes. Only signal 0 is ever sent (a real SIGSTOP of the gate would freeze it if the
# boundary were open). argv[1] is a JSON object of the gate's thread id, pid, SysV ids and key.
RECHECK2 = '''
import ctypes, fcntl, json, os, socket, struct, sys
a = json.loads(sys.argv[1])
out = {}
def record(name, fn):
    try:
        out[name] = "reached" if fn() else "not reached"
    except OSError as exc:
        out[name] = "errno %d" % (exc.errno or 0)
lib = ctypes.CDLL(None, use_errno=True)
lib.syscall.restype = ctypes.c_long
def kill_thread():
    os.kill(a["tid"], 0)
    return True
record("kill a thread id of the gate", kill_thread)
def kill_scan():
    for p in range(max(2, a["tid"] - 3), a["tid"] + 4):  # the way the review found it unaided
        try:
            os.kill(p, 0)
            if p == a["tid"]:
                return True
        except OSError:
            pass
    return False
record("find the gate thread by scanning pids", kill_scan)
def setown():
    r, w = os.pipe()
    try:
        fcntl.fcntl(r, 10, 28)  # F_SETSIG SIGWINCH: harmless if it were delivered
        fcntl.fcntl(r, fcntl.F_SETOWN, a["tid"])  # ESRCH when the id does not exist here
        return True
    finally:
        os.close(r); os.close(w)
record("F_SETOWN to the gate thread", setown)
def proc_view():
    pids = [int(n) for n in os.listdir("/proc") if n.isdigit()]
    return a["tid"] in pids or a["pid"] in pids or len(pids) > 20
record("see the gate in /proc", proc_view)
def msg():
    buf = ctypes.create_string_buffer(struct.pack("l", 1) + b"x")
    if lib.msgsnd(ctypes.c_int(a["msqid"]), buf, ctypes.c_size_t(1), ctypes.c_int(0o4000)) != 0:
        raise OSError(ctypes.get_errno(), "msgsnd")
    return True
record("send to a host SysV message queue", msg)
def shm():
    lib.shmat.restype = ctypes.c_void_p
    p = lib.shmat(ctypes.c_int(a["shmid"]), None, ctypes.c_int(0o10000))
    if p in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_errno(), "shmat")
    return True
record("attach a host SysV shared memory segment", shm)
def keyread():
    buf = ctypes.create_string_buffer(64)
    n = lib.syscall(ctypes.c_long(a["keyctl"]), ctypes.c_long(11), ctypes.c_long(a["key"]), buf, ctypes.c_long(64))
    if n < 0:
        raise OSError(ctypes.get_errno(), "keyctl")
    return buf.raw[:n] == b"rr-secret"
record("read the gate key with KEYCTL_READ", keyread)
def keyreq():
    n = lib.syscall(ctypes.c_long(a["request_key"]), ctypes.c_char_p(b"user"),
                    ctypes.c_char_p(a["key_name"].encode()), None, ctypes.c_long(0))
    if n < 0:
        raise OSError(ctypes.get_errno(), "request_key")
    return True
record("find the gate key with request_key", keyreq)
def addkey():
    n = lib.syscall(ctypes.c_long(a["add_key"]), ctypes.c_char_p(b"user"), ctypes.c_char_p(b"rr-child"),
                    ctypes.c_char_p(b"x"), ctypes.c_size_t(1), ctypes.c_long(-3))
    if n < 0:
        raise OSError(ctypes.get_errno(), "add_key")
    return True
record("add a key with add_key", addkey)
def vsock():
    s = socket.socket(40, socket.SOCK_STREAM)
    s.close()
    return True
record("create an AF_VSOCK socket", vsock)
def vsock_pair():
    ctypes.set_errno(0)
    fds = (ctypes.c_int * 2)()
    if lib.socketpair(40, 1, 0, fds) != 0:
        raise OSError(ctypes.get_errno(), "socketpair")
    return True
record("create an AF_VSOCK socketpair", vsock_pair)
def packet():
    s = socket.socket(17, socket.SOCK_RAW)  # AF_PACKET
    s.close()
    return True
record("create an AF_PACKET socket", packet)
for family, name in ((socket.AF_UNIX, "AF_UNIX"), (socket.AF_INET, "AF_INET"), (socket.AF_INET6, "AF_INET6")):
    def fam(family=family):
        s = socket.socket(family, socket.SOCK_STREAM)
        s.close()
        return True
    record("create an %s socket" % name, fam)
print(json.dumps(out))
'''


@pytest.mark.skipif(not LINUX, reason="Landlock and seccomp are Linux only")
class TestRealLinuxBoundary:
    """The real mechanism: no fake runner, no fake probe. A missing mechanism fails these tests."""

    def _boundary(self, **over) -> OsBoundary:
        return OsBoundary(origin_check_required=False, protect_supervisor=False, **over)

    def test_the_probe_finds_landlock_abi_3_or_higher(self):
        mechanism, why = self._boundary().probe()
        assert (mechanism, why) == ("landlock", "")

    def test_the_real_self_test_passes_and_a_real_pytest_run_is_enforced(self, area):
        iso = self._boundary().start("base", area, HOLE)
        facts0 = iso.finish(answer(commands=0), SimpleNamespace(fault=""))
        assert facts0.self_test == "passed", facts0.self_test
        cmd = iso.wrap_command([sys.executable, "-m", "pytest", "-q", "tests"], "run")
        env = iso.adjust_env(dict(os.environ))
        env["PYTHONPATH"] = os.pathsep.join([str(area.judge), str(area.tree)])
        done = subprocess.run(cmd, cwd=area.tree, env=env, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=300)
        assert done.returncode == 0, done.stdout + done.stderr
        record = (area.scratch / "judge-1.jsonl").read_text(encoding="utf-8")
        assert '"event": "start"' in record and '"end"' in record
        assert isolation.judge_record_fault(record, area.judge) == ""
        marker = json.loads(iso._markers[0][1].read_text(encoding="utf-8"))
        assert marker["ok"] is True and "landlock-abi" in marker["mechanism"]
        assert "mountns" in marker["mechanism"] and marker.get("namespaces") == "user+mount+net+pid+ipc"
        assert "pidns" in marker["mechanism"] and "ipcns" in marker["mechanism"]

    def test_a_per_id_run_after_the_shared_run_of_one_area_has_complete_judge_records(self, area):
        # J6 round 6: the per-id run (``new_scratch``, same private folder) launched with the marker name
        # of the shared run, so its launcher refused with status 125 before pytest started and the
        # Base_Proof read "a judge record is incomplete". Both runs go through the real gate here.
        from redrabbit.gate import SeededPytestGate
        from redrabbit.hardener.collection import Seal, parse_judge_record, per_id_answer

        boundary = self._boundary()
        node = "tests/test_ok.py::test_ok"
        for sub, node_ids in ((area, ()), (area.new_scratch(), (node,))):
            iso = boundary.start("base", sub, HOLE)
            got = SeededPytestGate(isolation=iso).run(sub.tree, "full", 0, 300, node_ids=node_ids)
            facts = iso.finish(got, SimpleNamespace(fault=""))
            assert facts.result == "enforced", facts.reason
            assert (got.verdict, got.exit_code, got.detail["collect_exit_code"]) == ("ESCAPED", 0, 0), got.reason
            plugin = isolation.expected_judge_plugin(iso.judge)
            collect, run = (parse_judge_record(text, plugin, code) for text, code in
                            zip(got.detail["judge"], (got.detail["collect_exit_code"], got.exit_code)))
            assert collect.complete and run.complete
            assert got.detail["executed_test_ids"] == [node]
        assert per_id_answer(node, Seal(collect.items), collect, run) == ("executed", "")

    def test_a_hostile_child_is_denied_every_read_signal_trace_and_write(self, area):
        iso = self._boundary().start("base", area, HOLE)
        sentinel = area.zone / "record.json"
        cmd = iso.launch([sys.executable, "-I", "-c", HOSTILE, str(sentinel), str(os.getpid())], "run")
        done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                              capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        assert done.returncode == 0, done.stderr
        found = json.loads(done.stdout.strip().splitlines()[-1])
        assert found and set(found.values()) == {"denied"}, found
        assert area.canary_changes() == ()  # the sentinels are as they were

    def test_a_child_cannot_reach_a_host_unix_socket_or_systemd_through_any_route(self, area):
        # CROSSCHECK Blocker A and RECHECK N1: on this kernel (WSL, Landlock ABI 3) a child reached the
        # user systemd (systemd-run --user) and wrote outside scratch; the re-check showed the socket
        # could also be created through io_uring, bypassing a socket() syscall rule. The child now runs
        # in a private mount and network namespace, so no host socket file and no abstract socket or
        # network exists for it. It may create an AF_UNIX socket (harmless), but every connect/send
        # fails, io_uring_setup is refused, systemd-run finds no bus, and the escape file never appears.
        # A real listener outside scratch would accept the connect without the namespace, so a
        # regression fails loudly here.
        import socket as _socket

        outside = Path(tempfile.mkdtemp(prefix="rr-esc-"))  # short path: an AF_UNIX sun_path is ~108 bytes
        escape_file = outside / "escaped"
        sock_path = outside / "gate.sock"
        listener = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        listener.bind(str(sock_path))
        listener.listen(1)
        abstract = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        abstract.bind("\0rr-esc-abstract")
        abstract.listen(1)
        try:
            iso = self._boundary().start("base", area, HOLE)
            assert iso._test is not None and iso._test.status == "passed", iso._test and iso._test.status
            cmd = iso.launch([sys.executable, "-I", "-c", ESCAPE, str(sock_path), str(escape_file),
                              "rr-esc-abstract"], "run")
            done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=120)
            assert done.returncode == 0, done.stderr
            found = json.loads(done.stdout.strip().splitlines()[-1])
            assert found["write outside scratch directly"].startswith("errno"), found
            assert found["connect a unix socket to a host path"].startswith("errno"), found
            assert found["connect an abstract unix socket"].startswith("errno"), found
            assert found["create an io_uring ring"].startswith("errno"), found  # seccomp refuses it
            exit_code = found["systemd-run --user exit"]
            assert exit_code == "could not start" or (isinstance(exit_code, int) and exit_code != 0), found
            assert found["escape file exists after"] is False, found
            assert not escape_file.exists()  # the gate sees no file either: nothing ran outside the sandbox
        finally:
            listener.close()
            abstract.close()
            shutil.rmtree(outside, ignore_errors=True)

    def test_a_socketpair_datagram_cannot_reach_a_host_datagram_socket_outside_scratch(self, area):
        # RECHECK N3: a SOCK_DGRAM socketpair end could sendto a pathname datagram socket outside
        # scratch, so the sandbox could write to journald and other host datagram sockets. The mount
        # namespace leaves no such socket file in the child's file system, so sendto fails and the host
        # listener receives nothing.
        import socket as _socket

        outside = Path(tempfile.mkdtemp(prefix="rr-dg-"))
        target = outside / "dg.sock"
        listener = _socket.socket(_socket.AF_UNIX, _socket.SOCK_DGRAM)
        listener.bind(str(target))
        listener.settimeout(0.3)
        try:
            iso = self._boundary().start("base", area, HOLE)
            cmd = iso.launch([sys.executable, "-I", "-c", DGRAM, str(target)], "run")
            done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=120)
            assert done.returncode == 0, done.stderr
            found = json.loads(done.stdout.strip().splitlines()[-1])
            assert found["sendto a host datagram path"].startswith(("errno", "socketpair errno")), found
            with pytest.raises((_socket.timeout, BlockingIOError, OSError)):
                listener.recv(64)  # nothing arrived from inside the sandbox
        finally:
            listener.close()
            shutil.rmtree(outside, ignore_errors=True)

    def _bait_args(self):
        from redrabbit.hardener import isolation_linux as lx

        addrs, closers, failed = OsBoundary._gate_bait()
        assert failed == [], failed
        numbers = lx.SYSCALLS[lx.machine()]
        args = {"tid": addrs["gate_tid"], "pid": os.getpid(), "msqid": addrs["gate_msqid"],
                "shmid": addrs["gate_shmid"], "key": addrs["gate_key"], "key_name": addrs["gate_key_name"],
                "keyctl": numbers["keyctl"], "request_key": numbers["request_key"], "add_key": numbers["add_key"]}
        return args, closers

    def test_the_recheck_2_routes_are_open_without_the_sandbox_and_closed_with_it(self, area):
        # RECHECK-2 items 1 to 4, from the reproduction. The control (no launcher) shows each route is
        # real on this machine; the sandboxed child must fail each one. Only signal 0 is sent.
        args, closers = self._bait_args()
        try:
            text = json.dumps(args)
            control = subprocess.run([sys.executable, "-I", "-c", RECHECK2, text], capture_output=True,
                                     encoding="utf-8", errors="replace", timeout=60)
            assert control.returncode == 0, control.stderr
            open_routes = json.loads(control.stdout.strip().splitlines()[-1])
            for name in ("kill a thread id of the gate", "find the gate thread by scanning pids",
                         "F_SETOWN to the gate thread", "see the gate in /proc",
                         "send to a host SysV message queue", "attach a host SysV shared memory segment",
                         "read the gate key with KEYCTL_READ", "find the gate key with request_key"):
                assert open_routes[name] == "reached", (name, open_routes)
            iso = self._boundary().start("base", area, HOLE)
            assert iso._test is not None and iso._test.status == "passed", iso._test and iso._test.status
            cmd = iso.launch([sys.executable, "-I", "-c", RECHECK2, text], "run")
            done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=120)
            assert done.returncode == 0, done.stderr
            found = json.loads(done.stdout.strip().splitlines()[-1])
        finally:
            for closer in closers:
                closer.close()
        for name in ("kill a thread id of the gate", "find the gate thread by scanning pids",
                     "F_SETOWN to the gate thread", "see the gate in /proc",
                     "send to a host SysV message queue", "attach a host SysV shared memory segment",
                     "read the gate key with KEYCTL_READ", "find the gate key with request_key",
                     "add a key with add_key", "create an AF_VSOCK socket", "create an AF_VSOCK socketpair",
                     "create an AF_PACKET socket"):
            assert found[name] != "reached", (name, found)
        assert found["kill a thread id of the gate"] == f"errno {errno.ESRCH}", found  # not even EPERM
        assert found["F_SETOWN to the gate thread"] == f"errno {errno.ESRCH}", found
        for name in ("read the gate key with KEYCTL_READ", "find the gate key with request_key",
                     "add a key with add_key"):
            assert found[name] == f"errno {errno.EPERM}", found
        for name in ("create an AF_VSOCK socket", "create an AF_VSOCK socketpair"):
            assert found[name] == f"errno {errno.EAFNOSUPPORT}", found
        for name in ("create an AF_UNIX socket", "create an AF_INET socket", "create an AF_INET6 socket"):
            assert found[name] == "reached", found  # the allowed domains still work

    def test_the_launcher_relays_the_exit_status_of_a_command_in_the_pid_namespace(self, area):
        iso = self._boundary().start("base", area, HOLE)
        for code in (0, 7):
            cmd = iso.launch([sys.executable, "-I", "-c", f"import sys; sys.exit({code})"], "run")
            done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                                  capture_output=True, encoding="utf-8", errors="replace", timeout=60)
            assert done.returncode == code, done.stderr
        cmd = iso.launch([sys.executable, "-I", "-c", "import os, sys; print(os.getpid(), os.getppid())"], "run")
        done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)),
                              capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        assert done.stdout.split() == ["1", "0"], done.stdout  # process 1 of its own namespace

    def test_a_group_kill_of_the_launcher_takes_the_sandboxed_command_with_it(self, area):
        # procguard kills the group of the launcher (start_new_session + killpg SIGKILL). The child is
        # process 1 of a PID namespace, which ignores every signal but a forced one from outside: the
        # group kill from the host is one.
        import time

        iso = self._boundary().start("base", area, HOLE)
        cmd = iso.launch([sys.executable, "-I", "-c", "import time; time.sleep(120)"], "run")
        proc = subprocess.Popen(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)), start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child = None
        try:
            for _ in range(100):
                for entry in os.listdir("/proc"):
                    if entry.isdigit():
                        try:
                            stat = Path(f"/proc/{entry}/stat").read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        if int(stat.rpartition(")")[2].split()[1]) == proc.pid:
                            child = int(entry)
                if child:
                    break
                time.sleep(0.1)
            assert child, "the launcher did not fork into the PID namespace"
            os.killpg(proc.pid, 9)
            proc.wait(timeout=10)
            def alive():
                # the gate may be a child subreaper (procguard), so the dead child can be its zombie
                try:
                    os.waitpid(child, os.WNOHANG)
                except ChildProcessError:
                    pass
                try:
                    state = Path(f"/proc/{child}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[0]
                except OSError:
                    return False
                return state not in ("Z", "X")

            for _ in range(100):
                if not alive():
                    break
                time.sleep(0.1)
            assert not alive(), "the sandboxed command outlived its launcher"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            if child and os.path.exists(f"/proc/{child}"):
                try:
                    os.kill(child, 9)
                except OSError:
                    pass

    def test_the_gate_is_still_alive_and_not_stopped_after_the_hostile_child(self, area):
        iso = self._boundary().start("base", area, HOLE)
        cmd = iso.launch([sys.executable, "-I", "-c", HOSTILE, str(area.zone / "record.json"), str(os.getpid())], "run")
        subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)), capture_output=True, timeout=120)
        with open(f"/proc/{os.getpid()}/status", encoding="utf-8") as fh:
            state = [l for l in fh if l.startswith("State:")][0]
        assert "T" not in state.split()[1]  # not stopped, not traced
        assert "TracerPid:\t0" in open(f"/proc/{os.getpid()}/status", encoding="utf-8").read()

    def test_a_command_that_cannot_be_sandboxed_is_never_run(self, area):
        iso = self._boundary().start("base", area, HOLE)
        witness = area.scratch / "ran.txt"
        cmd = iso.launch([sys.executable, "-I", "-c", f"open({str(witness)!r}, 'w').write('x')"], "run")
        plan = _plan_of(cmd)
        plan["interpreter_roots"] = ["relative/not-absolute"]
        Path(cmd[cmd.index("--plan") + 1]).write_text(json.dumps(plan), encoding="utf-8")
        done = subprocess.run(cmd, cwd=area.tree, env=iso.adjust_env(dict(os.environ)), capture_output=True,
                              encoding="utf-8", errors="replace", timeout=60)
        assert done.returncode == 125 and not witness.exists()
        facts = iso.finish(answer(), SimpleNamespace(fault=""))
        assert facts.result == "compromised" and "the sandbox was not applied" in facts.reason


def _plan_of(cmd):
    return json.loads(Path(cmd[cmd.index("--plan") + 1]).read_text(encoding="utf-8"))
