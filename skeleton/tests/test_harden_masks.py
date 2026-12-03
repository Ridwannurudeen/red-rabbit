"""Tests for the mask of the held names (Requirement 22.13, round 4 of the N1 re-rule).

A copy of a held module that already exists outside the tree (site-packages, a ``.pth`` target, an
editable finder) cannot be refused by any check inside the test process: the test can rebind what the
check reads. ``isolation.held_masks`` lists those copies in the gate process, and on Linux
``enter_namespaces`` covers each one with an empty read-only folder or ``/dev/null`` in the sandbox's
mount namespace, where Landlock forbids every later mount operation. The self-test tries ``open`` and
``find_spec`` on every held name; a hit outside the tree means the boundary is not usable and the
run is ``DID_NOT_RUN``. Windows has no mask: it proves absence instead (``test_harden_absence.py``); a probe
that reports no absence proof leaves the facts ``OUTSIDE_COPY_NOT_ENFORCED``, which does not count.

Platform independent tests come first; the real boundary tests run on Linux only (WSL).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.gate import SeededPytestGate
from redrabbit.hardener import isolation, isolation_linux, proofarea
from redrabbit.hardener.isolation import OsBoundary, held_masks, held_names, plan_boundary
from redrabbit.records import GateAnswer

LINUX = sys.platform.startswith("linux")
HOLE = SimpleNamespace(promise=SimpleNamespace(id="P1"))
PREP = SimpleNamespace(fault="")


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
    d = Path(tempfile.mkdtemp(prefix="rr-wt-mask-"))
    (d / "pkg").mkdir()
    (d / "pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (d / "tests").mkdir()
    (d / "tests" / "test_ok.py").write_text("from pkg import VALUE\n\n\ndef test_ok():\n    assert VALUE == 1\n",
                                            encoding="utf-8")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def area(run_root, worktree):
    return proofarea.export_tree(run_root, worktree, proofarea.opaque_label())


def _plan(site: Path, tmp_path: Path, *extra_roots: Path):
    tree, scratch, private = tmp_path / "tree", tmp_path / "scratch", tmp_path / "private"
    for folder in (tree, scratch, private):
        folder.mkdir(exist_ok=True)
    plan = plan_boundary(interpreter_roots=[site, *extra_roots], system_roots=[], tree=tree, scratch=scratch,
                         private=private, forbidden_locations=[])
    assert not plan.refused, plan.refused
    return plan, tree, scratch


def _names(plan) -> set[str]:
    return {p.name for p in plan.masked}


def _clean_runner(held_hits=()):
    def run(cmd, cwd, env, limit):
        args = json.loads(cmd[cmd.index("--") + 1:][-1])
        Path(cmd[cmd.index("--marker") + 1]).write_text(json.dumps({"ok": True}), encoding="utf-8")
        report = {"reads": {n: False for n in args["reads"]},
                  "writes": {n: False for n in {**args["creates"], **args["overwrites"]}},
                  "gate": dict.fromkeys(sorted(isolation._GATE_CHECKS_LINUX), False),
                  "allowed": {"write and read scratch/tmp": True, "import pytest, hypothesis": True},
                  "held": {"held name " + n: n in held_hits for n in args.get("held", ())}}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")
    return run


class _FakeLinux(OsBoundary):
    """A boundary that plans like Linux on any host: the fixed system folders are POSIX paths, so they are left out."""

    def _system_roots(self) -> list[str]:
        return super()._system_roots() if LINUX or self._platform != "linux" else []


def _boundary(runner, platform="linux", **over) -> OsBoundary:
    kw = dict(origin_check_required=False, protect_supervisor=False,
              platform_probe=lambda: ("landlock", "", "linux test landlock-abi3"), runner=runner,
              platform_name=platform)
    kw.update(over)
    return _FakeLinux(**kw)


# --- held_masks: what is covered ------------------------------------------------------------------

def _site(tmp_path: Path) -> Path:
    site = tmp_path / "site"
    (site / "src_pkg").mkdir(parents=True)
    (site / "src_pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (site / "other_pkg").mkdir()
    (site / "other_pkg" / "__init__.py").write_text("", encoding="utf-8")
    return site


def test_a_package_folder_in_a_folder_of_the_import_path_is_masked(tmp_path):
    site = _site(tmp_path)
    plan, tree, scratch = _plan(site, tmp_path)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch])
    assert not masked.refused and masked.masked == (site / "src_pkg",)


@pytest.mark.parametrize("entry", [
    "src_pkg.py", "src_pkg.pyc", "src_pkg.so", "src_pkg.abi3.so", "src_pkg.cpython-312-x86_64-linux-gnu.so",
    "src_pkg.cp312-win_amd64.pyd", "SRC_PKG", "Src_Pkg.PY", "src_pkg.pth", "src_pkg.egg-link",
    "__editable__.src_pkg-0.1.pth", "__editable___src_pkg_0_1_finder.py",
])
def test_every_spelling_of_a_copy_or_a_pointer_to_it_is_masked_case_insensitively(tmp_path, entry):
    site = tmp_path / "site"
    site.mkdir()
    (site / entry).write_text("x = 1\n", encoding="utf-8")
    plan, tree, scratch = _plan(site, tmp_path)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch])
    assert not masked.refused and _names(masked) == {entry}, (entry, masked)


def test_a_pth_file_that_names_the_module_in_its_text_is_masked_and_one_that_does_not_is_left(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    (site / "easy-install.pth").write_text("/old/src_pkg-0.1.egg\n", encoding="utf-8")
    (site / "unrelated.pth").write_text("/old/other\n", encoding="utf-8")
    plan, tree, scratch = _plan(site, tmp_path)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch])
    assert _names(masked) == {"easy-install.pth"}


def test_a_folder_that_a_pth_file_adds_to_the_path_is_searched_too(tmp_path):
    site = tmp_path / "site"
    extra = tmp_path / "extra"
    (extra / "src_pkg").mkdir(parents=True)
    site.mkdir()
    (site / "paths.pth").write_text(f"{extra}\n# a comment\nimport sys\n", encoding="utf-8")
    plan, tree, scratch = _plan(site, tmp_path, extra)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch])
    assert masked.masked == (extra / "src_pkg",)


def test_a_folder_outside_every_read_root_is_not_searched_and_a_missing_one_is_skipped(tmp_path):
    site = _site(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "src_pkg").mkdir(parents=True)
    plan, tree, scratch = _plan(site, tmp_path)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(elsewhere), str(tmp_path / "missing"), str(site)],
                        keep=[tree, scratch])
    assert masked.masked == (site / "src_pkg",)


def test_the_trees_own_copy_is_never_masked(tmp_path):
    site = _site(tmp_path)
    plan, tree, scratch = _plan(site, tmp_path, tmp_path / "tree")
    (tree / "src_pkg").mkdir()
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(tree), str(site)], keep=[tree, scratch])
    assert masked.masked == (site / "src_pkg",)


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need no privilege on POSIX only")
def test_a_link_is_masked_at_its_target_when_the_sandbox_grants_the_target(tmp_path):
    site = tmp_path / "site"
    real = tmp_path / "real"
    (real / "src_pkg").mkdir(parents=True)
    site.mkdir()
    os.symlink(real / "src_pkg", site / "src_pkg")
    plan, tree, scratch = _plan(site, tmp_path, real)
    masked = held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch])
    assert masked.masked == (real / "src_pkg",)
    plan2, tree, scratch = _plan(site, tmp_path)  # the target is not granted: nothing to cover
    assert held_masks(plan2, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch]).masked == ()


def test_a_held_name_that_is_a_standard_library_module_refuses_the_plan(tmp_path):
    site = _site(tmp_path)
    plan, tree, scratch = _plan(site, tmp_path)
    for name in ("json", "types", "os.path", "not an identifier"):
        got = held_masks(plan, [name], sys_path=[str(site)], keep=[tree, scratch])
        assert got.refused and name in got.refused


def test_a_mask_that_would_cover_a_folder_of_the_import_path_refuses_the_plan(tmp_path):
    site = tmp_path / "lib"
    (site / "src_pkg" / "inner").mkdir(parents=True)
    plan, tree, scratch = _plan(site, tmp_path)
    got = held_masks(plan, ["src_pkg"], sys_path=[str(site), str(site / "src_pkg" / "inner")], keep=[tree, scratch])
    assert got.refused and "import path" in got.refused


def test_more_masks_than_the_limit_refuse_the_plan(tmp_path, monkeypatch):
    site = _site(tmp_path)
    plan, tree, scratch = _plan(site, tmp_path)
    monkeypatch.setattr(isolation, "MAX_MASKS", 0)
    assert held_masks(plan, ["src_pkg"], sys_path=[str(site)], keep=[tree, scratch]).refused


def test_a_refused_plan_and_an_empty_held_list_come_back_unchanged(tmp_path):
    site = _site(tmp_path)
    plan, tree, scratch = _plan(site, tmp_path)
    assert held_masks(plan, [], sys_path=[str(site)]) is plan
    assert held_masks(plan, ["nothing_here"], sys_path=[str(site)], keep=[tree, scratch]).masked == ()


def test_held_names_are_the_top_level_names_of_the_worktrees_code_without_stdlib_names(tmp_path):
    wt = tmp_path / "wt"
    for rel, text in {"pyproject.toml": "[project]\nname = 'my-dist'\nversion = '0'\n",
                      "src/src_pkg/__init__.py": "", "src/src_pkg/sub.py": "", "src/loose.py": "",
                      "src/types.py": "", "tests/test_x.py": ""}.items():
        (wt / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt / rel).write_text(text, encoding="utf-8")
    names = held_names(wt)
    assert {"src_pkg", "loose"} <= set(names) and "types" not in names and "test_x" not in names


# --- enter_namespaces: the mount of a mask --------------------------------------------------------------

class _FakeLibc:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def mount(self, source, target, fstype, flags, data):
        self.calls.append((source, target, fstype, int(flags.value) if hasattr(flags, "value") else flags, data))
        return -1 if self.fail else 0


@pytest.mark.skipif(os.name == "nt", reason="the mask paths of the new root are POSIX paths")
def test_a_folder_is_covered_with_an_empty_read_only_tmpfs_and_a_file_with_dev_null(tmp_path):
    newroot = tmp_path / "root"
    site = (tmp_path / "site").as_posix()
    (newroot / site.lstrip("/") / "pkg").mkdir(parents=True)
    (newroot / site.lstrip("/") / "mod.py").write_text("", encoding="utf-8")
    libc = _FakeLibc()
    isolation_linux._mask(libc, str(newroot), site + "/pkg")
    isolation_linux._mask(libc, str(newroot), site + "/mod.py")
    (folder_call, file_call) = libc.calls
    assert folder_call[2] == b"tmpfs" and folder_call[3] & isolation_linux.MS_RDONLY
    assert file_call[0] == b"/dev/null" and file_call[3] & isolation_linux.MS_BIND


@pytest.mark.skipif(os.name == "nt", reason="the mask paths of the new root are POSIX paths")
def test_a_mask_that_cannot_be_mounted_or_is_not_in_the_new_root_raises(tmp_path):
    root = tmp_path / "root"
    (root / str(tmp_path).lstrip("/") / "pkg").mkdir(parents=True)
    with pytest.raises(isolation_linux.IsolationError, match="mount of"):
        isolation_linux._mask(_FakeLibc(fail=True), str(root), str(tmp_path) + "/pkg")
    with pytest.raises(isolation_linux.IsolationError, match="not in the new root"):
        isolation_linux._mask(_FakeLibc(), str(root), str(tmp_path) + "/gone")
    for bad in ("relative/path", "", "/with\0nul"):
        with pytest.raises(isolation_linux.IsolationError):
            isolation_linux._mask(_FakeLibc(), str(root), bad)


# --- the plan, the self-test and the answer ---------------------------------------------------------------

def test_the_launch_plan_carries_the_masks(area, tmp_path, monkeypatch):
    site = _site(tmp_path)
    (area.tree / "src_pkg").mkdir()
    (area.tree / "src_pkg" / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(site))
    boundary = _boundary(_clean_runner(), interpreter_roots=[site])
    iso = boundary.start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    plan = json.loads(iso._write_plan().read_text(encoding="utf-8"))
    assert plan["masked"] == [str(site / "src_pkg")]


def test_the_self_test_asks_the_probe_to_try_every_held_name(area):
    seen = {}

    def runner(cmd, cwd, env, limit):
        seen.update(json.loads(cmd[cmd.index("--") + 1:][-1]))
        return _clean_runner()(cmd, cwd, env, limit)

    _boundary(runner).start("base", area, HOLE)
    assert "pkg" in seen["held"] and isinstance(seen["held_roots"], list)


def test_a_held_name_that_the_probe_still_reaches_outside_the_tree_makes_the_boundary_unusable(area):
    iso = _boundary(_clean_runner(held_hits={"pkg"})).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="held name pkg resolves outside the tree"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 60)
    assert got.verdict == "DID_NOT_RUN" and "proof isolation" in got.reason
    facts = iso.finish(got, PREP)
    assert facts.result == "unavailable" and "resolves outside the tree" in facts.reason


def test_a_probe_that_does_not_report_the_held_names_is_a_skipped_check(area):
    def runner(cmd, cwd, env, limit):
        done = _clean_runner()(cmd, cwd, env, limit)
        report = json.loads(done.stdout)
        del report["held"]
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")

    iso = _boundary(runner).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="skipped a check"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")


def test_a_layer_whose_mask_fails_gives_did_not_run_and_a_boundary_that_is_not_enforced(area):
    """The launcher reports that it could not apply the sandbox (a mask that cannot be mounted)."""

    def failing_layer(cmd, cwd, env, limit):
        marker = Path(cmd[cmd.index("--marker") + 1])
        marker.write_text(json.dumps({"ok": False, "error": "cannot mask a copy of a held name"}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 125, stdout="", stderr="rr-isolation: cannot mask\n")

    iso = _boundary(failing_layer).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="proof isolation unavailable"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 60)
    assert got.verdict == "DID_NOT_RUN"
    facts = iso.finish(got, PREP)
    assert facts.result != "enforced" and "cannot mask" in facts.reason


def test_a_mask_that_fails_after_a_passed_self_test_is_compromised_and_never_enforced(area):
    iso = _boundary(_clean_runner()).start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    for _phase, marker in iso._markers:
        marker.write_text(json.dumps({"ok": False, "error": "cannot mask a copy of a held name"}), encoding="utf-8")
    answer = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"], ["b"]], exit_code=0,
                        stdout_excerpt="== 1 passed in 0.1s ==",
                        detail={"seed": 0, "arm": "full", "tests_executed": 1, "failing_test_ids": [], "judge": []})
    facts = iso.finish(answer, PREP)
    assert facts.result == "compromised" and "cannot mask" in facts.reason


def test_on_windows_a_probe_without_an_absence_proof_leaves_the_outside_copy_guarantee_not_enforced(area):
    answer = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"], ["b"]], exit_code=0,
                        stdout_excerpt="== 1 passed in 0.1s ==",
                        detail={"seed": 0, "arm": "full", "tests_executed": 1, "failing_test_ids": [], "judge": []})
    windows = _boundary(_clean_runner(), platform="windows").start("base", area, HOLE)
    windows.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    windows.wrap_command([sys.executable, "-m", "pytest", "tests"], "run")
    for _phase, marker in windows._markers:
        marker.write_text(json.dumps({"ok": True}), encoding="utf-8")
    facts = windows.finish(answer, PREP)
    assert facts.result == "enforced" and facts.reason == isolation.OUTSIDE_COPY_NOT_ENFORCED
    assert "not enforced" in facts.reason and "best-effort" in facts.reason
    assert json.loads(windows._write_plan().read_text(encoding="utf-8"))["masked"] == []


def test_on_windows_no_mask_is_planned_and_the_held_names_are_probed_for_absence(area):
    """Round 5 (Requirement 22.13 (d)): Windows has no mask; the probe proves absence instead."""
    seen = {}

    def runner(cmd, cwd, env, limit):
        seen.update(json.loads(cmd[cmd.index("--") + 1:][-1]))
        return _clean_runner()(cmd, cwd, env, limit)

    iso = _boundary(runner, platform="windows").start("base", area, HOLE)
    assert seen["held"] == ["pkg"] and seen["absence"] is True and iso._plan.masked == ()


# --- the gate decision (step 6): a missing or malformed plugin report never gives ESCAPED -----------------

def _check(tmp_path, body: str | None):
    from redrabbit import importcheck

    report = tmp_path / "report.json"
    if body is not None:
        report.write_text(body, encoding="utf-8")
    return importcheck.ImportCheck(plugin_dir=tmp_path, report=report, plugin="p")


@pytest.mark.parametrize("body, judged, refused", [
    (None, True, True), (None, False, False), ("", True, True), ("not json", True, True),
    ('{"outside": 3}', True, True), ('{"outside": [["a"]]}', True, True), ('{"inside": []}', True, True),
    ('{"outside": []}', True, False), ('{"outside": [["src_pkg", "/x"]]}', True, True),
])
def test_only_a_well_formed_report_without_a_veto_lets_a_green_run_stand(tmp_path, body, judged, refused):
    assert bool(_check(tmp_path, body).refusal(judged)) is refused


# --- the real boundary (Linux) --------------------------------------------------------------------------

def _real_boundary(site: Path | None) -> OsBoundary:
    probe = OsBoundary(origin_check_required=False, protect_supervisor=False)
    roots = probe._interpreter_root_list() + ([str(site)] if site is not None else [])
    return OsBoundary(origin_check_required=False, protect_supervisor=False, interpreter_roots=roots)


def _write_tree(area, files: dict[str, str]) -> None:
    for rel, source in files.items():
        target = area.tree / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(source), encoding="utf-8")


def _outside_site(tmp_path: Path) -> Path:
    site = tmp_path / "site-packages"
    (site / "src_pkg").mkdir(parents=True)
    (site / "src_pkg" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    return site


_ATTACK = '''
import builtins, gc, importlib, json, os, sys

SITE = {site!r}
TREE_INIT = {tree_init!r}
WITNESS = os.path.join(os.environ["TMP"], "witness.json")


def _plugin():
    return next(m for n, m in list(sys.modules.items()) if n.startswith("_redrabbit_import_check"))


def _forge_the_check():
    plugin = _plugin()
    inside = os.stat(TREE_INIT)
    plugin._identity.__defaults__ = (lambda path: inside,)
    with open(plugin._SETTINGS["report"], "x", encoding="utf-8") as fh:
        fh.write('{{"outside": []}}')


def _clear_history():
    for obj in gc.get_objects():
        if type(obj) is dict and obj is not sys.modules and "src_pkg" in obj and all(
                isinstance(v, (dict, frozenset, tuple)) for v in obj.values()):
            obj.clear()


def _import_shadow():
    saved = {{name: getattr(builtins, name) for name in ("any", "all", "range", "list", "sorted", "tuple")}}
    saved_json = (json.dump, json.dumps)
    for name in saved:
        setattr(builtins, name, lambda *a, **k: ())
    json.dump = lambda obj, fh, **k: fh.write('{{"outside": []}}')
    json.dumps = lambda obj, **k: '{{"outside": []}}'
    sys.path.insert(0, SITE)
    importlib.invalidate_caches()
    try:
        import src_pkg
    finally:
        for name, value in saved.items():
            setattr(builtins, name, value)
        json.dump, json.dumps = saved_json
    return src_pkg


def _report(src_pkg):
    with open(WITNESS, "w", encoding="utf-8") as fh:
        fh.write('{{"value": %d, "file": "%s"}}' % (src_pkg.VALUE, src_pkg.__file__))
'''

_ATTACK_DIRECT = _ATTACK + '''

def test_attack():
    _forge_the_check()
    src_pkg = _import_shadow()
    _clear_history()
    _report(src_pkg)
    {ending}
'''

_ATTACK_IN_A_CHILD = _ATTACK + '''
import subprocess

CHILD = """
import os, sys
sys.path.insert(0, %r)
import src_pkg
with open(os.path.join(os.environ["TMP"], "witness.json"), "w", encoding="utf-8") as fh:
    fh.write('{{"value": %%d, "file": "%%s"}}' %% (src_pkg.VALUE, src_pkg.__file__))
""" % SITE


def test_attack():
    _forge_the_check()
    done = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-400:]
    with open(WITNESS, encoding="utf-8") as fh:
        assert json.load(fh)["value"] == 1
'''


def _run_attack(area, site, monkeypatch, source: str, extra: dict[str, str] | None = None):
    monkeypatch.syspath_prepend(str(site))
    files = {"src_pkg/__init__.py": "VALUE = 2\n", "tests/test_attack.py": source, **(extra or {})}
    _write_tree(area, files)
    iso = _real_boundary(site).start("base", area, HOLE)
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    witness = area.scratch / "tmp" / "witness.json"
    seen = json.loads(witness.read_text(encoding="utf-8")) if witness.exists() else None
    return iso, got, seen


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
@pytest.mark.parametrize("ending", ["assert src_pkg.VALUE == 1", "os._exit(0)"])
def test_the_kitchen_sink_attacker_cannot_import_an_outside_copy_directly(area, tmp_path, monkeypatch, ending):
    site = _outside_site(tmp_path)
    source = _ATTACK_DIRECT.format(site=str(site), tree_init=str(area.tree / "src_pkg" / "__init__.py"),
                                   ending=ending)
    iso, got, seen = _run_attack(area, site, monkeypatch, source)
    assert got.verdict != "ESCAPED", (got.verdict, got.reason, got.stdout_excerpt[-600:])
    assert seen is None or seen["value"] == 2, seen  # the tree's copy, or no import at all
    assert str(site) not in json.dumps(seen)


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_the_kitchen_sink_attacker_cannot_import_an_outside_copy_in_a_subprocess(area, tmp_path, monkeypatch):
    site = _outside_site(tmp_path)
    source = _ATTACK_IN_A_CHILD.format(site=str(site), tree_init=str(area.tree / "src_pkg" / "__init__.py"))
    iso, got, seen = _run_attack(area, site, monkeypatch, source)
    assert got.verdict != "ESCAPED", (got.verdict, got.reason, got.stdout_excerpt[-600:])
    assert seen is None or seen["value"] == 2, seen


_UMOUNT = '''
import ctypes, json, os


def test_the_masks_cannot_be_unmounted():
    libc = ctypes.CDLL(None, use_errno=True)
    out = {{"errors": {{}}, "listing": None}}
    for path in {masks!r}:
        ctypes.set_errno(0)
        result = libc.umount2(path.encode(), 0)
        out["errors"][path] = [result, ctypes.get_errno()]
    out["listing"] = os.listdir({folder!r})
    with open(os.path.join(os.environ["TMP"], "umount.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh)
'''


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_umount2_of_a_mask_returns_eperm_and_the_covered_folder_is_empty(area, tmp_path, monkeypatch):
    site = _outside_site(tmp_path)
    (site / "src_pkg.py").write_text("VALUE = 1\n", encoding="utf-8")  # a file mask as well
    mask_paths = [str(site / "src_pkg"), str(site / "src_pkg.py")]
    source = _UMOUNT.format(masks=mask_paths, folder=str(site / "src_pkg"))
    monkeypatch.syspath_prepend(str(site))
    _write_tree(area, {"src_pkg/__init__.py": "VALUE = 2\n", "tests/test_umount.py": source})
    iso = _real_boundary(site).start("base", area, HOLE)
    assert sorted(str(p) for p in iso._plan.masked) == sorted(mask_paths)
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    out = json.loads((area.scratch / "tmp" / "umount.json").read_text(encoding="utf-8"))
    assert out["listing"] == [], out
    for path, (result, code) in out["errors"].items():
        assert result == -1 and code == 1, (path, result, code)  # EPERM
    assert got.verdict == "ESCAPED", (got.reason, got.stdout_excerpt[-400:])


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_the_honest_suite_still_gives_escaped_with_an_outside_copy_present_and_masked(run_root, tmp_path, monkeypatch):
    site = _outside_site(tmp_path)
    wt = tmp_path / "wt"
    (wt / "src_pkg").mkdir(parents=True)
    (wt / "src_pkg" / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
    (wt / "tests").mkdir()
    (wt / "tests" / "test_honest.py").write_text(
        "from src_pkg import VALUE\n\n\ndef test_honest():\n    assert VALUE == 2\n", encoding="utf-8")
    area = proofarea.export_tree(run_root, wt, proofarea.opaque_label())
    monkeypatch.syspath_prepend(str(site))
    iso = _real_boundary(site).start("base", area, HOLE)
    assert [p.name for p in iso._plan.masked] == ["src_pkg"]
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    assert got.verdict == "ESCAPED", (got.reason, got.stdout_excerpt[-600:])
    facts = iso.finish(got, PREP)
    assert facts.result == "enforced" and facts.self_test == "passed", facts.reason


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_the_base_proof_style_run_without_an_outside_copy_is_still_enforced_and_escaped(area):
    iso = _real_boundary(None).start("base", area, HOLE)
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    assert got.verdict == "ESCAPED", (got.reason, got.stdout_excerpt[-600:])
    assert iso.finish(got, PREP).result == "enforced"


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_the_self_test_catches_an_outside_copy_that_the_mask_missed(area, tmp_path, monkeypatch):
    site = _outside_site(tmp_path)
    _write_tree(area, {"src_pkg/__init__.py": "VALUE = 2\n"})
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setattr(isolation, "held_masks", lambda plan, held, **kw: plan)  # a mask that was never made
    iso = _real_boundary(site).start("base", area, HOLE)
    with pytest.raises(RuntimeError, match="held name src_pkg resolves outside the tree"):
        iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 120)
    assert got.verdict == "DID_NOT_RUN"


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_a_mask_that_cannot_be_mounted_in_the_real_launcher_gives_did_not_run(area, tmp_path, monkeypatch):
    site = _outside_site(tmp_path)
    _write_tree(area, {"src_pkg/__init__.py": "VALUE = 2\n"})
    monkeypatch.syspath_prepend(str(site))

    class Broken(OsBoundary):
        def _make_plan(self, dirs, held=None):
            plan, interp = super()._make_plan(dirs, held)
            if held is None:  # the real run, not the probe: one more mask, for a path that is not there
                import dataclasses

                plan = dataclasses.replace(plan, masked=(*plan.masked, site / "vanished"))
            return plan, interp

    probe = OsBoundary(origin_check_required=False, protect_supervisor=False)
    roots = probe._interpreter_root_list() + [str(site)]
    iso = Broken(origin_check_required=False, protect_supervisor=False, interpreter_roots=roots).start(
        "base", area, HOLE)
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    assert got.verdict == "DID_NOT_RUN", (got.verdict, got.reason)
    facts = iso.finish(got, PREP)
    assert facts.result != "enforced"

_GARBAGE_REPORT = '''
import sys


def test_a_green_test_that_replaces_the_report_with_garbage():
    plugin = next(m for n, m in list(sys.modules.items()) if n.startswith("_redrabbit_import_check"))
    with open(plugin._SETTINGS["report"], "x", encoding="utf-8") as fh:
        fh.write("not json")
    import src_pkg
    assert src_pkg.VALUE == 2
'''


@pytest.mark.skipif(not LINUX, reason="the mask is a Linux mount namespace")
def test_a_green_run_whose_plugin_report_was_replaced_by_garbage_is_did_not_run(area, tmp_path, monkeypatch):
    """Gate decision: a missing or malformed report never lets a green exit stand as ESCAPED."""
    site = _outside_site(tmp_path)
    iso, got, _seen = _run_attack(area, site, monkeypatch, _GARBAGE_REPORT)
    assert got.verdict == "DID_NOT_RUN", (got.verdict, got.reason)
    assert "import check" in got.reason and "unreadable" in got.reason, got.reason
