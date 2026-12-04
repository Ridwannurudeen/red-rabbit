"""Tests for the Windows absence proof (Requirement 22.13 (c) to (f), round 5 of the N1 re-rule).

Windows has one layer against a copy of a held module outside the tree: proved absence plus the body
allowlist. Linux has two (the OS mask and the body allowlist; ``test_harden_masks.py``). On Windows the
judged pytest runs in isolated mode with its import roots limited (``judge_boot.py --rr-judge-clean``), the
self-test probe proves that no held name is reachable from any import root, ``.pth`` folder, editable
finder or ``sys.meta_path`` finder the interpreter starts with, and the self-test is bound to the run
(the gate checks its view again at launch; the bootstrapper checks its own start state). Only then are
the facts ``enforced`` with the reason ``no-outside-copy``.

No test here creates an AppContainer profile, runs ``icacls`` or changes an ACL. The ``no_sandbox``
fixture stands for the OS layer that a test cannot start: it skips the launcher (every launch marker
says ``ok``), and the probe's own sandbox checks (reads, writes, the gate) are reported denied. The
absence proof, the binding, the bootstrapper and pytest are real. The boundary is planned as Windows
(``platform_name="windows"``) on every host, so these tests run on Windows and on Linux.
"""

from __future__ import annotations

import json
import os
import shutil
import site
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.gate import SeededPytestGate
from redrabbit.hardener import bodycheck, isolation, proofarea
from redrabbit.hardener.isolation import OsBoundary

HOLE = SimpleNamespace(promise=SimpleNamespace(id="P1"))
PREP = SimpleNamespace(fault="")
WINDOWS_HOST = sys.platform == "win32"
HONEST = "from src_pkg import VALUE\n\n\ndef test_honest():\n    assert VALUE == 2\n"


# --- fixtures -----------------------------------------------------------------------------------

@pytest.fixture
def run_root():
    try:
        root = proofarea.new_run_root()
    except proofarea.ProofAreaError as exc:
        pytest.skip(str(exc))
    yield root
    proofarea.cleanup_run_root(root)


@pytest.fixture
def worktree():
    d = Path(tempfile.mkdtemp(prefix="rr-wt-absence-"))
    (d / "src_pkg").mkdir()
    (d / "src_pkg" / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
    (d / "tests").mkdir()
    (d / "tests" / "test_honest.py").write_text(HONEST, encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def area(run_root, worktree):
    return proofarea.export_tree(run_root, worktree, proofarea.opaque_label())


@pytest.fixture
def outside():
    """A folder outside the tree, the run root and every import root, removed afterwards."""
    d = Path(tempfile.mkdtemp(prefix="rr-outside-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def no_sandbox(monkeypatch):
    """The OS layer that no test may start here: the launcher is skipped and every marker says ``ok``."""
    original = isolation._BoundaryIsolation.launch
    launched: list[list[str]] = []

    def launch(self, cmd, phase):
        words = original(self, cmd, phase)
        Path(words[words.index("--marker") + 1]).write_text(json.dumps({"ok": True}), encoding="utf-8")
        inner = words[words.index("--") + 1:]
        launched.append(inner)
        return inner

    monkeypatch.setattr(isolation._BoundaryIsolation, "launch", launch)
    return launched


def probe_runner(prelude: str = "", seen: dict | None = None):
    """Runs the real self-test probe without a sandbox, after ``prelude`` (the state the interpreter starts with).

    The probe's own sandbox checks (forbidden reads and writes, the gate) are reported denied, as the OS
    layer would make them; the held names, the absence section and the start state are the probe's own.
    """
    def run(cmd, cwd, env, limit):
        words = list(cmd)
        at = words.index("-c") + 1
        if prelude:
            words[at] = textwrap.dedent(prelude) + "\n" + words[at]
        done = subprocess.run(words, cwd=str(cwd), env=env, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=limit, check=False)
        try:
            report = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return subprocess.CompletedProcess(cmd, done.returncode, stdout=done.stdout, stderr=done.stderr)
        if seen is not None:
            seen.update(report)
        for key in ("reads", "writes", "gate"):
            report[key] = {name: False for name in report.get(key, {})}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr=done.stderr)
    return run


def windows_boundary(runner, **over) -> OsBoundary:
    kw = dict(origin_check_required=False, protect_supervisor=False,
              platform_probe=lambda: ("appcontainer+icacls", "", "win32 test"), runner=runner,
              platform_name="windows")
    kw.update(over)
    return OsBoundary(**kw)


def real_roots() -> list[str]:
    return OsBoundary(origin_check_required=False, protect_supervisor=False)._interpreter_root_list()


def gate_run(iso, area, timeout=300):
    return SeededPytestGate(isolation=iso).run(area.tree, "full", 0, timeout)


def _copy(folder: Path, name: str = "src_pkg") -> Path:
    (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / name / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    return folder


def _assert_did_not_run_for_an_outside_copy(iso, area):
    with pytest.raises(RuntimeError, match="held name src_pkg resolves outside the tree"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    got = gate_run(iso, area, 120)
    assert got.verdict == "DID_NOT_RUN" and "proof isolation" in got.reason, (got.verdict, got.reason)
    facts = iso.finish(got, PREP)
    assert facts.result == "unavailable" and "resolves outside the tree" in facts.reason, facts
    assert not isolation.counts_for_merge(facts)


# --- an outside copy gives DID_NOT_RUN (Requirement 22.13 (d)) ---------------------------------------------

def test_an_outside_copy_in_site_packages_gives_did_not_run(area, outside, no_sandbox):
    site_dir = _copy(outside / "site-packages")
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(site_dir)!r})")).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def test_an_outside_copy_in_an_interpreter_root_of_the_plan_gives_did_not_run(area, outside, no_sandbox):
    site_dir = _copy(outside / "site-packages")
    iso = windows_boundary(probe_runner(), interpreter_roots=[*real_roots(), site_dir]).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def test_an_outside_copy_in_the_user_site_gives_did_not_run(area, outside, no_sandbox, monkeypatch):
    user = _copy(outside / "user-site")
    monkeypatch.setattr(site, "USER_SITE", str(user))
    iso = windows_boundary(probe_runner()).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def test_an_outside_copy_in_a_folder_that_a_pth_file_names_gives_did_not_run(area, outside, no_sandbox):
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    extra = _copy(outside / "extra")
    (site_dir / "paths.pth").write_text(f"# a comment\nimport sys\n{extra}\n", encoding="utf-8")
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(site_dir)!r})")).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def test_an_outside_copy_behind_a_pth_file_of_an_interpreter_root_gives_did_not_run(area, outside, no_sandbox):
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    extra = _copy(outside / "extra")
    (site_dir / "paths.pth").write_text(f"{extra}\n", encoding="utf-8")
    iso = windows_boundary(probe_runner(), interpreter_roots=[*real_roots(), site_dir]).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


_EDITABLE_FINDER = '''
import importlib.abc, importlib.util, sys

class _EditableFinder(importlib.abc.MetaPathFinder):  # the shape of setuptools' __editable___*_finder
    MAPPING = {{"src_pkg": {init!r}}}

    def find_spec(self, name, path=None, target=None):
        if name in self.MAPPING:
            return importlib.util.spec_from_file_location(name, self.MAPPING[name])
        return None

sys.meta_path.append(_EditableFinder())
'''


def test_an_outside_copy_served_by_an_editable_finder_gives_did_not_run(area, outside, no_sandbox):
    source = _copy(outside / "project" / "src")
    prelude = _EDITABLE_FINDER.format(init=str(source / "src_pkg" / "__init__.py"))
    iso = windows_boundary(probe_runner(prelude)).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def test_an_editable_finder_whose_files_name_the_module_gives_did_not_run(area, outside, no_sandbox):
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    (site_dir / "__editable__.src_pkg-0.1.pth").write_text(
        "import __editable___src_pkg_0_1_finder; __editable___src_pkg_0_1_finder.install()\n", encoding="utf-8")
    (site_dir / "__editable___src_pkg_0_1_finder.py").write_text("def install():\n    pass\n", encoding="utf-8")
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(site_dir)!r})")).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


@pytest.mark.parametrize("entry", ["SRC_PKG", "Src_Pkg.py", "src_PKG.PYD"])
def test_a_case_variant_name_of_an_outside_copy_gives_did_not_run(area, outside, no_sandbox, entry):
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    if "." in entry:
        (site_dir / entry).write_text("VALUE = 1\n", encoding="utf-8")
    else:
        _copy(site_dir, entry)
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(site_dir)!r})")).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)


def _link_folder(link: Path, target: Path) -> None:
    if WINDOWS_HOST:
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_an_outside_copy_reached_through_a_link_gives_did_not_run(area, outside, no_sandbox):
    real = _copy(outside / "real")
    linked_root = outside / "linked-root"
    _link_folder(linked_root, real)
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    _link_folder(site_dir / "src_pkg", real / "src_pkg")
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(linked_root)!r})")).start(
        "base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso, area)
    iso2 = windows_boundary(probe_runner(), interpreter_roots=[*real_roots(), site_dir]).start("base", area, HOLE)
    _assert_did_not_run_for_an_outside_copy(iso2, area)


def test_an_import_function_replaced_at_start_gives_did_not_run(area, no_sandbox):
    prelude = "import builtins\n_orig = builtins.__import__\nbuiltins.__import__ = lambda *a, **k: _orig(*a, **k)\n"
    iso = windows_boundary(probe_runner(prelude)).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="import function"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    assert gate_run(iso, area, 120).verdict == "DID_NOT_RUN"


def test_a_probe_that_does_not_report_the_held_names_fails_the_self_test(area, no_sandbox):
    real = probe_runner()

    def runner(cmd, cwd, env, limit):
        done = real(cmd, cwd, env, limit)
        report = json.loads(done.stdout)
        del report["held"]
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")

    iso = windows_boundary(runner).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="skipped a check"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    assert gate_run(iso, area, 120).verdict == "DID_NOT_RUN"


def test_an_absence_report_that_leaves_out_a_root_of_the_gate_fails_the_self_test(area, outside, no_sandbox):
    real = probe_runner()
    extra = outside / "root"
    extra.mkdir()

    def runner(cmd, cwd, env, limit):
        done = real(cmd, cwd, env, limit)
        report = json.loads(done.stdout)
        report["absence"]["roots"] = [r for r in report["absence"]["roots"]
                                      if os.path.normcase(os.path.realpath(r)) != os.path.normcase(os.path.realpath(extra))]
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")

    iso = windows_boundary(runner, interpreter_roots=[*real_roots(), extra]).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="skipped a check"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")


def _move_to_unreachable(extra):
    """A runner that reports ``extra`` as a root the probe could not reach (not as a root it checked)."""
    real = probe_runner()

    def runner(cmd, cwd, env, limit):
        done = real(cmd, cwd, env, limit)
        report = json.loads(done.stdout)
        key = os.path.normcase(os.path.realpath(extra))
        kept = [r for r in report["absence"]["roots"] if os.path.normcase(os.path.realpath(r)) != key]
        report["absence"]["unreachable"] = [r for r in report["absence"]["roots"] if r not in kept]
        report["absence"]["roots"] = kept
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")
    return runner


def test_a_held_root_the_probe_could_not_reach_and_the_gate_scan_finds_clean_passes_the_self_test(
        area, outside, no_sandbox):
    extra = outside / "root"
    extra.mkdir()
    iso = windows_boundary(_move_to_unreachable(extra), interpreter_roots=[*real_roots(), extra]).start(
        "base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")  # no "skipped a check"


def test_a_held_root_the_probe_could_not_reach_with_a_held_name_in_it_does_not_pass(area, outside, no_sandbox):
    extra = outside / "root"
    (extra / "src_pkg").mkdir(parents=True)
    (extra / "src_pkg" / "__init__.py").write_text("VALUE = 3\n", encoding="utf-8")
    iso = windows_boundary(_move_to_unreachable(extra), interpreter_roots=[*real_roots(), extra]).start(
        "base", area, HOLE)
    with pytest.raises(RuntimeError, match="src_pkg"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")


def test_the_probe_reports_a_held_root_it_cannot_reach_apart_from_its_roots(outside):
    gone = str(outside / "not-there")
    seen: dict = {}
    args = {"reads": {}, "creates": {}, "overwrites": {}, "scratch_file": str(outside / "s.txt"),
            "held": ["src_pkg"], "held_roots": [gone], "absence": True, "gate_pid": os.getpid()}
    probe_runner(seen=seen)([sys.executable, "-I", "-c", isolation._PROBE_SOURCE, json.dumps(args)],
                            str(outside), dict(os.environ), 120)
    assert seen["absence"]["unreachable"] == [gone]
    assert os.path.normcase(os.path.realpath(gone)) not in {
        os.path.normcase(os.path.realpath(r)) for r in seen["absence"]["roots"]}

def _report(roots, unreachable="absent", names=("src_pkg",)):
    start = {key: None for key in isolation._START_KEYS}
    start["import"] = isolation._BUILTIN_IMPORT
    report = {"start": start, "roots": list(roots), "names": sorted(names)}
    if unreachable != "absent":
        report["unreachable"] = unreachable
    return report


def test_the_absence_proof_counts_an_unreachable_clean_root_as_covered(outside):
    reached, gone = outside / "a", outside / "b"
    reached.mkdir()
    gone.mkdir()
    held = [str(reached), str(gone)]
    start, problem, skipped = OsBoundary._absence_proof(_report([str(reached)], [str(gone)]), ["src_pkg"], held)
    assert start is not None and not problem and not skipped


def test_the_absence_proof_skips_when_the_unreachable_root_holds_a_held_name(outside):
    reached, gone = outside / "a", outside / "b"
    reached.mkdir()
    (gone / "src_pkg").mkdir(parents=True)
    held = [str(reached), str(gone)]
    assert OsBoundary._absence_proof(_report([str(reached)], [str(gone)]), ["src_pkg"], held)[2] is True


def test_the_absence_proof_skips_when_the_gate_cannot_list_a_root_the_probe_calls_unreachable(outside, monkeypatch):
    # R12 blocker: a held root that is a directory but whose listing the gate is denied must not count as covered
    reached, gone = outside / "a", outside / "b"
    reached.mkdir()
    (gone / "src_pkg").mkdir(parents=True)  # a held module is inside, but the gate cannot see it
    held = [str(reached), str(gone)]
    real_listdir = os.listdir

    def listdir(path="."):
        if os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(gone)):
            raise PermissionError(13, "Access is denied", str(path))
        return real_listdir(path)

    monkeypatch.setattr(isolation.os, "listdir", listdir)
    report = _report([str(reached)], [str(gone)])
    assert OsBoundary._absence_proof(report, ["src_pkg"], held) == (None, "", True)
    assert OsBoundary._absence_proof(_report([str(reached), str(gone)], []), ["src_pkg"], held)[0] is not None


def test_the_absence_hits_scan_is_lenient_by_default_and_raises_in_strict_mode(outside, monkeypatch):
    def listdir(path="."):
        raise PermissionError(13, "Access is denied", str(path))

    monkeypatch.setattr(isolation.os, "listdir", listdir)
    assert isolation._absence_hits([str(outside)], ["src_pkg"]) == []
    with pytest.raises(OSError):
        isolation._absence_hits([str(outside)], ["src_pkg"], strict=True)

@pytest.mark.parametrize("unreachable", ["absent", None, "x", [1], [[]], {"a": 1}, []])
def test_the_absence_proof_skips_for_a_missing_malformed_or_empty_unreachable_report(outside, unreachable):
    reached, gone = outside / "a", outside / "b"
    reached.mkdir()
    gone.mkdir()
    held = [str(reached), str(gone)]
    assert OsBoundary._absence_proof(_report([str(reached)], unreachable), ["src_pkg"], held)[2] is True


def test_the_absence_proof_never_treats_a_reached_root_as_unreachable(outside):
    reached, gone = outside / "a", outside / "b"
    reached.mkdir()
    gone.mkdir()
    held = [str(reached), str(gone)]
    # b is reported as both reached and not reached, and a is reported nowhere
    assert OsBoundary._absence_proof(_report([str(gone)], [str(gone)]), ["src_pkg"], held)[2] is True
    # a root in neither list stays a skipped check
    assert OsBoundary._absence_proof(_report([str(reached)], []), ["src_pkg"], held)[2] is True

def test_the_self_test_asks_the_probe_for_the_held_names_and_the_absence_proof_on_windows(area, no_sandbox):
    seen: dict = {}

    def runner(cmd, cwd, env, limit):
        seen.update(json.loads(cmd[-1]))
        return probe_runner()(cmd, cwd, env, limit)

    iso = windows_boundary(runner).start("base", area, HOLE)
    assert seen["held"] == ["src_pkg"] and seen["absence"] is True and iso._plan.masked == ()


# --- a clean environment: enforced, no-outside-copy, an ESCAPED that counts (Requirement 22.13 (f)) -----------

_RECORD_PATH = '''
import json, os, sys

from src_pkg import VALUE


def test_honest():
    assert VALUE == 2
    finders = [getattr(f, "__qualname__", type(f).__qualname__) for f in sys.meta_path]
    with open(os.path.join(os.environ["TMP"], "seen.json"), "w", encoding="utf-8") as fh:
        json.dump({"path": list(sys.path), "finders": finders, "user_site": sys.flags.no_user_site,
                   "isolated": sys.flags.isolated}, fh)
'''


def test_a_clean_environment_gives_enforced_no_outside_copy_and_the_honest_suite_an_escaped_that_counts(
        area, no_sandbox):
    iso = windows_boundary(probe_runner()).start("base", area, HOLE)
    got = gate_run(iso, area)
    assert got.verdict == "ESCAPED", (got.verdict, got.reason, got.stdout_excerpt[-800:], got.stderr_excerpt[-800:])
    facts = iso.finish(got, PREP)
    assert (facts.result, facts.reason, facts.self_test) == ("enforced", isolation.NO_OUTSIDE_COPY, "passed")
    assert isolation.counts_for_merge(facts)
    assert len(no_sandbox) == 3  # the probe, collect and run
    for command in no_sandbox[1:]:
        assert "--rr-judge-clean" in command and any(w.startswith("--rr-judge-bind=") for w in command)


def test_the_judged_interpreter_is_isolated_and_its_import_roots_are_limited(area, no_sandbox):
    (area.tree / "tests" / "test_honest.py").write_text(_RECORD_PATH, encoding="utf-8")
    iso = windows_boundary(probe_runner()).start("base", area, HOLE)
    got = gate_run(iso, area)
    assert got.verdict == "ESCAPED", (got.verdict, got.reason, got.stdout_excerpt[-800:])
    seen = json.loads((area.scratch / "tmp" / "seen.json").read_text(encoding="utf-8"))
    assert seen["isolated"] == 1 and seen["user_site"] == 1

    def norm(p):
        return os.path.normcase(os.path.realpath(p))

    import sysconfig

    import pytest as _pytest_module

    paths = sysconfig.get_paths()
    stdlib = {norm(paths[k]) for k in ("stdlib", "platstdlib")}
    stdlib |= {norm(os.path.join(paths[k], "lib-dynload")) for k in ("stdlib", "platstdlib")}
    stdlib |= {norm(os.path.join(sys.base_prefix, "DLLs")), norm(os.path.join(sys.base_exec_prefix, "DLLs"))}
    pytest_home = norm(os.path.dirname(os.path.dirname(_pytest_module.__file__)))
    allowed = stdlib | {pytest_home, norm(area.judge), norm(area.tree)}
    for entry in seen["path"]:
        e = norm(entry)
        assert (e in allowed or e.startswith(norm(area.tree) + os.sep) or e.endswith(".zip")), entry
    assert norm(sys.prefix) not in {norm(p) for p in seen["path"]}  # the bare venv folder is not a root
    assert set(seen["finders"]) <= {"BuiltinImporter", "FrozenImporter", "PathFinder", "AssertionRewritingHook",
                                    "_install_check.<locals>._OriginWatcher"}, seen


def test_a_probe_without_an_absence_proof_stays_not_enforced_and_does_not_count(area):
    def runner(cmd, cwd, env, limit):
        args = json.loads(cmd[-1])
        Path(cmd[cmd.index("--marker") + 1]).write_text(json.dumps({"ok": True}), encoding="utf-8")
        report = {"reads": {n: False for n in args["reads"]},
                  "writes": {n: False for n in {**args["creates"], **args["overwrites"]}},
                  "gate": dict.fromkeys(sorted(isolation._GATE_CHECKS_LINUX), False),
                  "allowed": {"write and read scratch/tmp": True, "import pytest, hypothesis": True},
                  "held": {"held name " + n: False for n in args.get("held", ())}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")

    iso = windows_boundary(runner).start("base", area, HOLE)
    run = iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "run")
    assert not any(w.startswith("--rr-judge-bind=") for w in run)
    for _phase, marker in iso._markers:
        marker.write_text(json.dumps({"ok": True}), encoding="utf-8")
    from redrabbit.records import GateAnswer

    answer = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"], ["b"]], exit_code=0,
                        stdout_excerpt="== 1 passed in 0.1s ==",
                        detail={"seed": 0, "arm": "full", "tests_executed": 1, "failing_test_ids": [], "judge": []})
    facts = iso.finish(answer, PREP)
    assert facts.result == "enforced" and facts.reason == isolation.OUTSIDE_COPY_NOT_ENFORCED
    assert not isolation.counts_for_merge(facts)


@pytest.mark.parametrize("result, reason, mechanism, counts", [
    ("enforced", "", "landlock", True), ("enforced", "no-outside-copy", "appcontainer+icacls", True),
    ("enforced", isolation.OUTSIDE_COPY_NOT_ENFORCED, "appcontainer+icacls", False),
    ("enforced", "", "appcontainer+icacls", False), ("unavailable", "x", "landlock", False),
    ("compromised", "no-outside-copy", "appcontainer+icacls", False),
])
def test_only_a_proven_enforced_run_counts_for_the_merge_rule(result, reason, mechanism, counts):
    facts = isolation.IsolationFacts(role="base", path="x/tree", required=True, mechanism=mechanism, platform="p",
                                     result=result, reason=reason, self_test="passed",
                                     readable_forbidden_paths=(), writable_paths=("scratch",),
                                     canary_result="unchanged")
    assert isolation.counts_for_merge(facts) is counts


# --- the self-test is bound to the run (Requirement 22.13 (e)) ----------------------------------------------

def test_the_probe_and_the_bootstrapper_take_the_same_start_state_and_digest():
    from redrabbit.hardener import judge_boot

    space: dict = {}
    exec(isolation._START_STATE_SOURCE, space)  # noqa: S102 - the probe's own text, run here to compare
    probe_state = space["_rr_start_state"]()
    assert probe_state == judge_boot.start_state()
    assert isolation._state_digest(json.loads(json.dumps(probe_state))) == judge_boot.state_digest(
        judge_boot.start_state())
    assert set(probe_state) == isolation._START_KEYS and probe_state["import"] == "builtins.__import__"
    assert judge_boot.BIND_FAULT_NAME == isolation.BIND_FAULT_NAME

def _assert_bind_fault(iso, area):
    got = gate_run(iso, area)
    assert got.verdict == "DID_NOT_RUN", (got.verdict, got.reason, got.stdout_excerpt[-400:])
    assert (area.scratch / "judge-bind-fault.txt").exists()
    facts = iso.finish(got, PREP)
    assert facts.result != "enforced" and "self-test" in facts.reason, facts
    assert not isolation.counts_for_merge(facts)


def test_a_sys_path_that_changed_between_the_self_test_and_the_run_gives_did_not_run(area, outside, no_sandbox):
    empty = outside / "was-on-the-path"
    empty.mkdir()
    iso = windows_boundary(probe_runner(f"import sys\nsys.path.append({str(empty)!r})")).start("base", area, HOLE)
    _assert_bind_fault(iso, area)


def test_a_finder_list_that_changed_between_the_self_test_and_the_run_gives_did_not_run(area, no_sandbox):
    prelude = ("import sys\nclass _Quiet:\n    def find_spec(self, name, path=None, target=None):\n"
               "        return None\nsys.meta_path.append(_Quiet())\n")
    iso = windows_boundary(probe_runner(prelude)).start("base", area, HOLE)
    _assert_bind_fault(iso, area)


def test_an_interpreter_root_that_changed_after_the_self_test_gives_did_not_run(area, outside, no_sandbox,
                                                                              monkeypatch):
    iso = windows_boundary(probe_runner()).start("base", area, HOLE)
    later = outside / "user-site-later"
    later.mkdir()
    monkeypatch.setattr(site, "USER_SITE", str(later))
    with pytest.raises(RuntimeError, match="changed after the self-test"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    got = gate_run(iso, area, 120)
    assert got.verdict == "DID_NOT_RUN"
    facts = iso.finish(got, PREP)
    assert facts.result != "enforced" and not isolation.counts_for_merge(facts)


def test_an_outside_copy_that_appears_after_the_self_test_gives_did_not_run(area, outside, no_sandbox):
    site_dir = outside / "site-packages"
    site_dir.mkdir()
    iso = windows_boundary(probe_runner(), interpreter_roots=[*real_roots(), site_dir]).start("base", area, HOLE)
    _copy(site_dir)
    with pytest.raises(RuntimeError, match="changed after the self-test"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    assert gate_run(iso, area, 120).verdict == "DID_NOT_RUN"


def test_a_run_under_another_interpreter_than_the_self_test_gives_did_not_run(area, outside, no_sandbox):
    iso = windows_boundary(probe_runner()).start("base", area, HOLE)
    other = str(outside / ("python.exe" if WINDOWS_HOST else "python"))
    with pytest.raises(RuntimeError, match="changed after the self-test"):
        iso.wrap_command([other, "-m", "pytest", "tests"], "collect")


# --- the kitchen-sink attacker of round 4 (Requirement 22.13, one layer on Windows) -----------------------------

def test_the_kitchen_sink_attacker_cannot_import_an_outside_copy_on_windows(area, outside, no_sandbox, monkeypatch):
    from test_harden_masks import _ATTACK_DIRECT, _ATTACK_IN_A_CHILD

    site_dir = _copy(outside / "site-packages")
    tree_init = str(area.tree / "src_pkg" / "__init__.py")
    direct = _ATTACK_DIRECT.format(site=str(site_dir), tree_init=tree_init, ending="assert src_pkg.VALUE == 1")
    child = _ATTACK_IN_A_CHILD.format(site=str(site_dir), tree_init=tree_init)
    # Layer one: the Attempt_Check refuses both before any run (the body allowlist).
    assert bodycheck.find_body_fault(textwrap.dedent(direct)) is not None
    assert bodycheck.find_body_fault(textwrap.dedent(child)) is not None
    # Absence: with the copy in an import root of the interpreter the run never starts.
    monkeypatch.syspath_prepend(str(site_dir))
    for source in (direct, child):
        (area.tree / "tests" / "test_attack.py").write_text(source, encoding="utf-8")
        iso = windows_boundary(probe_runner(), interpreter_roots=[*real_roots(), site_dir]).start("base", area, HOLE)
        got = gate_run(iso, area)
        assert got.verdict == "DID_NOT_RUN", (got.verdict, got.reason, got.stdout_excerpt[-600:])
        assert not (area.scratch / "tmp" / "witness.json").exists()


# --- Linux keeps round 4 (mask plus allowlist), with the meta-path check of review follow-up 1 -------------------

class _FakeLinux(OsBoundary):
    def _system_roots(self) -> list[str]:
        return super()._system_roots() if sys.platform.startswith("linux") else []


def _linux(runner, **over) -> OsBoundary:
    kw = dict(origin_check_required=False, protect_supervisor=False,
              platform_probe=lambda: ("landlock", "", "linux test landlock-abi3"), runner=runner,
              platform_name="linux")
    kw.update(over)
    return _FakeLinux(**kw)


def test_on_linux_the_plan_and_the_command_are_those_of_round_4(area):
    seen: dict = {}

    def runner(cmd, cwd, env, limit):
        args = json.loads(cmd[-1])
        seen.update(args)
        Path(cmd[cmd.index("--marker") + 1]).write_text(json.dumps({"ok": True}), encoding="utf-8")
        report = {"reads": {n: False for n in args["reads"]},
                  "writes": {n: False for n in {**args["creates"], **args["overwrites"]}},
                  "gate": dict.fromkeys(sorted(isolation._GATE_CHECKS_LINUX), False),
                  "allowed": {"write and read scratch/tmp": True, "import pytest, hypothesis": True},
                  "held": {"held name " + n: False for n in args.get("held", ())}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")

    iso = _linux(runner).start("base", area, HOLE)
    run = iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "run")
    assert "absence" not in seen and seen["held"] == ["src_pkg"]
    assert "--rr-judge-clean" not in run and not any(w.startswith("--rr-judge-bind=") for w in run)
    for _phase, marker in iso._markers:
        marker.write_text(json.dumps({"ok": True}), encoding="utf-8")
    from redrabbit.records import GateAnswer

    answer = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"], ["b"]], exit_code=0,
                        stdout_excerpt="== 1 passed in 0.1s ==",
                        detail={"seed": 0, "arm": "full", "tests_executed": 1, "failing_test_ids": [], "judge": []})
    facts = iso.finish(answer, PREP)
    assert (facts.result, facts.reason) == ("enforced", "") and isolation.counts_for_merge(facts)


def test_on_linux_a_meta_path_finder_that_serves_a_held_name_fails_the_self_test(area, outside, no_sandbox):
    source = _copy(outside / "project" / "src")
    prelude = _EDITABLE_FINDER.format(init=str(source / "src_pkg" / "__init__.py"))
    iso = _linux(probe_runner(prelude)).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="held name src_pkg resolves outside the tree"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
