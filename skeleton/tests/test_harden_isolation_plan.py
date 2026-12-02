# NOTE: task 1.10 has two parts. This file holds only the PURE part (boundary plan,
# classify, IsolationFacts, proof area digests). The PLATFORM tests of 1.10 (Linux Landlock
# ABI probe and /home unreadable, Windows grant journal removal) are PENDING a safe
# environment and are not written here.
"""Boundary plan and classifier tests (hardener task 1.10, pure part)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.hardener import isolation
from redrabbit.hardener.isolation import (
    RESULTS, SCRATCH_LIMIT_BYTES, BoundaryPlan, IsolationFacts, classify, plan_boundary)
from redrabbit.hardener import proofarea

ANCHOR = Path(Path.cwd().anchor)
LINUX_SYSTEM = [ANCHOR / p for p in ("usr", "lib", "lib64", "bin", "sbin", "etc")]  # fully qualified on every platform


def _key(p):
    return Path(os.path.normcase(os.path.normpath(str(p)))).parts


def _within(c, p):
    return len(c) >= len(p) and c[:len(p)] == p


def _overlap(a, b):
    return _within(a, b) or _within(b, a)


def _plan(**kw):
    base = dict(interpreter_roots=[], system_roots=[], tree=ANCHOR / "run" / "tree",
                scratch=ANCHOR / "run" / "scratch", private=ANCHOR / "run" / "private",
                forbidden_locations=[])
    base.update(kw)
    return plan_boundary(**base)


def _clean(**over):
    kw = dict(mechanism_error="", self_test="passed", probe_leaks=[], canary_changed=[],
              plan=BoundaryPlan((), (), (), ""), scratch_bytes=0, denied=False)
    kw.update(over)
    return classify(**kw)


# --- Property 18 --------------------------------------------------------------------

_seg = st.sampled_from(["a", "b", "c", "A"])
_path = st.lists(_seg, min_size=1, max_size=3).map(lambda s: ANCHOR.joinpath("w", *s))
_paths = st.lists(_path, max_size=3)


# Feature: hardener, Property 18: The boundary plan is deny by default
# **Validates: Requirements 22.2, 22.3, 22.4**
@settings(max_examples=100, deadline=None)
@given(interp=_paths, system=_paths, tree=_path, scratch=_path, private=_path,
       forbidden=_paths)
def test_property_18_boundary_plan_is_deny_by_default(
        interp, system, tree, scratch, private, forbidden):
    kw = dict(interpreter_roots=interp, system_roots=system, tree=tree, scratch=scratch,
              private=private, forbidden_locations=forbidden)
    plan = plan_boundary(**kw)
    assert plan == plan_boundary(**kw)  # deterministic
    if not plan.refused:
        assert plan.rw_roots == (scratch,)
        skey = _key(scratch)
        for root in plan.read_roots:
            rkey = _key(root)
            assert not _overlap(skey, rkey)
            for loc in plan.forbidden_locations:
                assert not _overlap(rkey, _key(loc))
        for loc in plan.forbidden_locations:
            assert not _overlap(skey, _key(loc))
        assert not _overlap(skey, _key(private))
    else:
        assert _clean(plan=plan)[0] != "enforced"
        assert _clean(plan=plan)[0] == "unavailable"


# --- plan examples ------------------------------------------------------------------

def test_read_root_equal_to_repo_is_refused():
    repo = ANCHOR / "work" / "repo"
    plan = _plan(interpreter_roots=[repo], forbidden_locations=[repo])
    assert plan.refused.startswith("read root holds forbidden location")
    assert _clean(plan=plan)[0] != "enforced"


def test_venv_inside_repo_is_refused_by_code():
    # Contract conflict (1): design allows a venv inside the Repo "only as its own
    # folder"; the code refuses any read root inside a forbidden location.
    repo = ANCHOR / "work" / "repo"
    plan = _plan(interpreter_roots=[repo / ".venv"], forbidden_locations=[repo])
    assert plan.refused.startswith("read root holds forbidden location")
    assert plan.rw_roots == (ANCHOR / "run" / "scratch",)


def test_read_root_containing_forbidden_location_is_refused():
    plan = _plan(interpreter_roots=[ANCHOR / "work"],
                 forbidden_locations=[ANCHOR / "work" / "repo"])
    assert plan.refused


def test_scratch_inside_tree_is_refused():
    tree = ANCHOR / "run" / "tree"
    plan = _plan(tree=tree, scratch=tree / "scratch")
    assert plan.refused.startswith("scratch is not private")
    assert plan.rw_roots == (tree / "scratch",)  # still only the scratch, never wider
    assert _clean(plan=plan)[0] == "unavailable"


def test_scratch_containing_a_read_root_is_refused():
    plan = _plan(tree=ANCHOR / "run" / "scratch" / "tree")
    assert plan.refused


def test_scratch_equal_to_private_is_refused():
    p = ANCHOR / "run" / "x"
    assert _plan(scratch=p, private=p).refused


def test_clean_plan_with_fixed_linux_system_list():
    home = ANCHOR / "home"
    plan = _plan(system_roots=LINUX_SYSTEM, interpreter_roots=[ANCHOR / "opt" / "py"],
                 forbidden_locations=[home])
    assert plan.refused == ""
    assert set(plan.read_roots) >= set(LINUX_SYSTEM)
    assert home not in plan.read_roots
    assert plan.rw_roots == (ANCHOR / "run" / "scratch",)
    assert ANCHOR / "run" / "private" in plan.forbidden_locations  # private always denied


def test_duplicate_roots_are_listed_once():
    plan = _plan(system_roots=[ANCHOR / "usr", ANCHOR / "usr"])
    assert plan.read_roots.count(ANCHOR / "usr") == 1


@pytest.mark.parametrize("bad", ["", None, 5])
def test_plan_is_total_on_bad_paths(bad):
    plan = _plan(tree=bad)
    assert plan.refused.startswith("invalid path")
    assert plan.read_roots == () and plan.rw_roots == ()


# --- classify -----------------------------------------------------------------------

def test_classify_enforced_when_all_clean():
    assert _clean() == ("enforced", "")
    assert _clean(scratch_bytes=SCRATCH_LIMIT_BYTES)[0] == "enforced"


@pytest.mark.parametrize("over,expected", [
    (dict(mechanism_error="boom", self_test="passed"), "compromised"),
    (dict(mechanism_error="boom", self_test="failed: x"), "unavailable"),
    (dict(denied=True), "denied"),
    (dict(self_test="failed: write into tree"), "unavailable"),
    (dict(self_test=""), "unavailable"),
    (dict(probe_leaks=["/x"]), "compromised"),
    (dict(canary_changed=["/y"]), "compromised"),
    (dict(plan=BoundaryPlan((), (), (), "refused")), "unavailable"),
    (dict(scratch_bytes=SCRATCH_LIMIT_BYTES + 1), "compromised"),
])
def test_each_single_failing_condition_prevents_enforced(over, expected):
    result, reason = _clean(**over)
    assert result == expected and result in RESULTS
    assert reason


def test_scratch_limit_is_256_mib():
    assert SCRATCH_LIMIT_BYTES == 256 * 1024 * 1024


def test_semantic_split_of_mechanism_error_and_probe_leaks():
    # Contract conflicts (2) and (3): the self-test outcome decides the split.
    assert _clean(mechanism_error="e", self_test="failed: q")[0] == "unavailable"
    assert _clean(mechanism_error="e", self_test="passed")[0] == "compromised"
    assert _clean(probe_leaks=["p"], self_test="failed: q")[0] == "unavailable"
    assert _clean(probe_leaks=["p"], self_test="passed")[0] == "compromised"


def test_denied_wins_over_everything():
    assert _clean(denied=True, probe_leaks=["p"], self_test="failed: q")[0] == "denied"


# --- IsolationFacts -----------------------------------------------------------------

def _facts(**over):
    kw = dict(role="proof", path="p", required=True, mechanism="landlock", platform="linux",
              result="enforced", reason="", self_test="passed", readable_forbidden_paths=(),
              writable_paths=("s",), canary_result="unchanged")
    kw.update(over)
    return IsolationFacts(**kw)


def test_facts_accept_every_valid_combination():
    for result in RESULTS:
        if result == "not required":
            _facts(result=result, required=False)
        elif result == "enforced":
            _facts(result=result, required=True)
        else:
            _facts(result=result, required=True)
            _facts(result=result, required=False)


def test_facts_reject_unknown_result():
    with pytest.raises(ValueError):
        _facts(result="maybe")


def test_facts_reject_not_required_when_required():
    with pytest.raises(ValueError):
        _facts(result="not required", required=True)


def test_facts_reject_enforced_when_not_required():
    with pytest.raises(ValueError):
        _facts(result="enforced", required=False)


def test_facts_not_started_is_not_implemented():
    # Contract conflict (4): IsolationFacts.not_started does not exist.
    assert not hasattr(IsolationFacts, "not_started")


# --- proof area (pure, system temp, no links, no ACLs) ------------------------------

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
    d = Path(tempfile.mkdtemp(prefix="rr-wt-test-"))
    (d / "pkg").mkdir()
    (d / "pkg" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (d / ".git").mkdir()
    (d / ".git" / "HEAD").write_text("ref\n", encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_export_tree_copies_without_git_and_cleans_up(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "p1")
    assert (area.tree / "pkg" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not (area.tree / ".git").exists()
    assert area.canary.is_file()
    assert area.canary_changes() == ()
    for name in proofarea.SCRATCH_DIRS:
        assert (area.scratch / name).is_dir()
    assert area.private.is_dir()
    area.cleanup()
    area.cleanup()  # idempotent
    assert not area.root.exists()
    assert (worktree / "pkg" / "a.py").exists()  # the source is untouched


def test_changed_canary_and_tree_are_detected(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, "p1")
    (area.tree / "pkg" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert str(area.tree) in area.canary_changes()
    area.canary.write_text("other\n", encoding="utf-8")
    assert str(area.canary) in area.canary_changes()


def test_digest_and_watch_are_read_only(tmp_path):
    f = tmp_path / "record.json"
    f.write_text("{}\n", encoding="utf-8")
    out = tmp_path / "out"
    (out / "witnesses").mkdir(parents=True)
    (out / "witnesses" / "w.py").write_text("a\n", encoding="utf-8")
    before = proofarea.watch_digests(record_file=f, planter_out=out)
    assert dict(before.entries)[str(out / "planter-record.json")] == proofarea.ABSENT
    assert not (out / "planter-record.json").exists()  # never created
    (out / "witnesses" / "w.py").write_text("b\n", encoding="utf-8")
    after = proofarea.watch_digests(record_file=f, planter_out=out)
    assert before.changed(after) == (str(out / "witnesses" / "w.py"),)
    assert before.changed(before) == ()


def test_export_refuses_bad_label_and_cleans_nothing_left(run_root, worktree):
    with pytest.raises(proofarea.ProofAreaError):
        proofarea.export_tree(run_root, worktree, "../x")
    proofarea.export_tree(run_root, worktree, "p1")
    with pytest.raises(proofarea.ProofAreaError):
        proofarea.export_tree(run_root, worktree, "p1")


def test_cleanup_run_root_refuses_foreign_folder(tmp_path):
    with pytest.raises(proofarea.ProofAreaError):
        proofarea.cleanup_run_root(tmp_path)
    assert tmp_path.exists()


# --- the judge folder in the plan and the plugin on the command line (design H14) ----------

def test_the_judge_folder_is_a_read_root_and_never_a_writable_one():
    judge = ANCHOR / "run" / "judge"
    plan = _plan(judge=judge)
    assert plan.refused == "" and judge in plan.read_roots
    assert plan.rw_roots == (ANCHOR / "run" / "scratch",)
    assert judge not in _plan().read_roots  # without the argument the plan is as before
    assert _plan(judge=judge).read_roots[-1] == judge


@pytest.mark.parametrize("judge", [ANCHOR / "run" / "scratch" / "judge", ANCHOR / "run" / "private" / "judge",
                                   ANCHOR / "run"])
def test_a_judge_folder_that_overlaps_the_scratch_or_private_folder_refuses_the_plan(judge):
    assert _plan(judge=judge).refused != ""


def test_a_judge_folder_inside_a_forbidden_location_refuses_the_plan():
    repo = ANCHOR / "work" / "repo"
    assert _plan(judge=repo / "judge", forbidden_locations=[repo]).refused.startswith("read root holds forbidden")
    assert _plan(judge="relative/judge").refused.startswith("invalid path")


def test_judge_command_runs_the_bootstrapper_under_dash_i_for_each_phase(tmp_path):
    judge = tmp_path / "judge"
    cmd = ["python", "-B", "-m", "pytest", "--collect-only", "-q", "tree"]
    out = isolation.judge_command(cmd, "collect", tmp_path, judge)
    assert out[:4] == ["python", "-B", "-I", str(judge / "rr_judge_boot.py")]
    assert out[4:12] == ["-p", "no:cacheprovider", "-p", "no:xdist", "-o", "addopts=", "-p", "rr_judge_plugin"]
    assert out[12:] == [f"--rr-judge-out={tmp_path / 'judge-0.jsonl'}", *cmd[4:]]  # no key option
    assert "-m" not in out  # a tree's pytest/__main__.py is never the entry point (BLOCKER-1)
    run = isolation.judge_command(["python", "-m", "pytest", "tree"], "run", tmp_path, judge)
    assert f"--rr-judge-out={tmp_path / 'judge-1.jsonl'}" in run
    assert not any("key" in word for word in run)
    assert cmd == ["python", "-B", "-m", "pytest", "--collect-only", "-q", "tree"]  # the input is not changed
    with pytest.raises(ValueError):
        isolation.judge_command(["python", "script.py"], "run", tmp_path, judge)
    with pytest.raises(ValueError):
        isolation.judge_command(cmd, "other", tmp_path, judge)
    assert isolation.judge_out_path(tmp_path, "run") == tmp_path / "judge-1.jsonl"


def test_there_is_no_key_helper_and_no_key_file_name_in_isolation():
    # H14 (28 Nov 2026): the record is not signed. Nothing writes, names or passes a key.
    for name in ("new_judge_key", "judge_key_path", "JUDGE_KEY_NAMES"):
        assert not hasattr(isolation, name), name
        assert name not in isolation.__all__
    assert not any("key" in name.lower() for name in isolation.JUDGE_OUT_NAMES.values())


def test_judge_env_drops_pytest_variables_and_the_inherited_pythonpath_without_changing_the_input(tmp_path):
    env = {"PYTHONPATH": "a", "X": "1", "PYTEST_ADDOPTS": "-p evil", "PYTEST_PLUGINS": "evil",
           "pytest_debug": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": ""}
    out = isolation.judge_env(env, tmp_path)
    assert out == {"X": "1", "PYTHONPATH": str(tmp_path), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    assert env["PYTHONPATH"] == "a" and env["PYTEST_ADDOPTS"] == "-p evil"
    assert isolation.judge_env({}, tmp_path)["PYTHONPATH"] == str(tmp_path)


def test_judge_record_fault_is_empty_only_for_the_copy_in_the_judge_folder(tmp_path):
    import json

    def text(path):
        return json.dumps({"event": "start", "plugin": str(path), "pytest": "9", "args": []}) + "\n"

    copy = isolation.expected_judge_plugin(tmp_path)
    assert copy == str(tmp_path / "rr_judge_plugin.py")
    assert isolation.judge_record_fault(text(copy), tmp_path) == ""
    assert "not from" in isolation.judge_record_fault(text(tmp_path / "tree" / "rr_judge_plugin.py"), tmp_path)
    for broken in ("", "not json\n", "[1]\n", json.dumps({"event": "item"}) + "\n", None):
        assert isolation.judge_record_fault(broken, tmp_path) == "judge record has no start line"  # type: ignore[arg-type]

# --- the plan that OsBoundary builds is deny by default (task 1.10) ----------------------------------

@pytest.mark.skipif(os.name == "nt", reason="the fixed system list is a POSIX list")
def test_the_fixed_linux_system_list_constant_makes_a_clean_plan_and_names_no_home():
    from redrabbit.hardener import isolation_linux

    system = list(isolation_linux.SYSTEM_PATHS)
    assert not any(p.startswith(("/home", "/root", "/mnt", "/media", "/var", "/opt")) for p in system)
    plan = _plan(system_roots=system, interpreter_roots=["/opt/py"], forbidden_locations=["/home", "/root"])
    assert plan.refused == "" and set(Path(p) for p in system) <= set(plan.read_roots)
    assert plan.rw_roots == (ANCHOR / "run" / "scratch",)


def test_the_plan_of_the_os_boundary_reads_the_tree_and_the_judge_folder_and_writes_the_scratch_alone(run_root, worktree):
    area = proofarea.export_tree(run_root, worktree, proofarea.opaque_label())
    boundary = isolation.OsBoundary(origin_check_required=False, protect_supervisor=False)
    plan, interp = boundary._make_plan(isolation._Dirs(
        run_root=area.run_root, label=area.label, tree=area.tree, scratch=area.scratch, private=area.private,
        judge=area.judge, zone=area.zone, zone_digests=area.zone_digests))
    assert plan.refused == "", plan.refused
    assert plan.rw_roots == (area.scratch,)
    assert area.tree in plan.read_roots and area.judge in plan.read_roots
    for never in (area.private, area.zone, area.run_root, area.scratch):
        assert never not in plan.read_roots
        if never in (area.private, area.zone):
            assert _key(never) in [_key(f) for f in plan.forbidden_locations]
    assert set(map(str, plan.read_roots)) >= {str(Path(p)) for p in interp}


def test_a_repo_that_holds_the_interpreter_refuses_the_plan_of_the_os_boundary(run_root, worktree, tmp_path):
    area = proofarea.export_tree(run_root, worktree, proofarea.opaque_label())
    repo = tmp_path / "repo"
    (repo / ".venv").mkdir(parents=True)
    boundary = isolation.OsBoundary(origin_check_required=False, repo=repo, interpreter_roots=[repo / ".venv"])
    plan, _ = boundary._make_plan(isolation._Dirs(
        run_root=area.run_root, label=area.label, tree=area.tree, scratch=area.scratch, private=area.private,
        judge=area.judge, zone=area.zone, zone_digests=area.zone_digests))
    assert plan.refused.startswith("read root holds forbidden location")
