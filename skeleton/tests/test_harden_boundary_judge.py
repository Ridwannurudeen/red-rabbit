"""The judge plugin wired through the boundary (task 1.11, design H14).

``wrap_command`` calls ``judge_command``, ``adjust_env`` calls ``judge_env``, ``finish`` calls
``judge_record_fault``, and the judge copy lives outside ``tree`` and ``scratch``. The pure half runs on
every platform with a fake self-test probe. The real half runs the real gate through the real sandbox
and only runs on Linux (``skipif`` on the platform, never on availability).

These tests do not say that the boundary closes the in-process reach of H14: tree code that runs in the
judged process still shares its memory (see ``judge_boot.py``, "What this does not do").
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from redrabbit.hardener import isolation, judge_boot, judge_plugin, proofarea
from redrabbit.hardener.isolation import OsBoundary
from redrabbit.records import GateAnswer

LINUX = sys.platform.startswith("linux")
HOLE = SimpleNamespace(promise=SimpleNamespace(id="P1"))
PREP = SimpleNamespace(fault="")


# --- fixtures (own copies: _harden_world.py and _harden_standins.py belong to another run) -------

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
    d = Path(tempfile.mkdtemp(prefix="rr-wt-judge-"))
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


def _clean_runner(cmd, cwd, env, limit):
    import subprocess

    args = json.loads(cmd[cmd.index("--") + 1:][-1])
    Path(cmd[cmd.index("--marker") + 1]).write_text(json.dumps({"ok": True}), encoding="utf-8")
    report = {"reads": {n: False for n in args["reads"]},
              "writes": {n: False for n in {**args["creates"], **args["overwrites"]}},
              "gate": dict.fromkeys(sorted(isolation._GATE_CHECKS_LINUX), False), "allowed": {"write and read scratch/tmp": True,
                                                              "import pytest, hypothesis": True},
              "held": {"held name " + n: False for n in args.get("held", ())}}
    return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(report) + "\n", stderr="")


def boundary(**over) -> OsBoundary:
    kw = dict(origin_check_required=False, protect_supervisor=False,
              platform_probe=lambda: ("landlock", "", "linux test landlock-abi3"), runner=_clean_runner,
              platform_name="linux" if LINUX else "windows")
    kw.update(over)
    return OsBoundary(**kw)


def start_line(plugin) -> str:
    return json.dumps({"event": "start", "plugin": str(plugin), "pytest": "9", "args": []}) + "\n"


def answer(judge) -> GateAnswer:
    return GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"], ["b"]], exit_code=0,
                      stdout_excerpt="== 1 passed in 0.1s ==",
                      detail={"seed": 0, "arm": "full", "tests_executed": 1, "failing_test_ids": [],
                              "judge": list(judge)})


def enforced_isolation(area):
    iso = boundary().start("base", area, HOLE)
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "collect")
    iso.wrap_command([sys.executable, "-m", "pytest", "tests"], "run")
    for _phase, marker in iso._markers:
        marker.write_text(json.dumps({"ok": True}), encoding="utf-8")
    return iso


# --- the judge copy and the command ----------------------------------------------------------

def test_the_judge_copy_lies_outside_the_tree_and_the_scratch_and_is_the_sources_byte_for_byte(area):
    assert area.judge is not None and area.judge_plugin == area.judge / "rr_judge_plugin.py"
    for other in (area.tree, area.scratch, area.private):
        assert not area.judge.is_relative_to(other) and not other.is_relative_to(area.judge)
    assert area.judge_plugin.read_bytes() == Path(judge_plugin.__file__).read_bytes()
    assert (area.judge / "rr_judge_boot.py").read_bytes() == Path(judge_boot.__file__).read_bytes()


def test_the_plan_reads_the_judge_folder_and_writes_only_the_scratch(area):
    iso = boundary().start("base", area, HOLE)
    wrapped = iso.wrap_command([sys.executable, "-m", "pytest"], "run")
    plan = json.loads(Path(wrapped[wrapped.index("--plan") + 1]).read_text(encoding="utf-8"))
    assert str(area.judge) in plan["read_roots"] and plan["scratch"] == str(area.scratch)
    assert set(plan["read_roots"]) & {plan["scratch"], str(area.private)} == set()


def test_wrap_command_is_judge_command_plus_the_cache_dir_behind_the_launcher(area):
    iso = boundary().start("base", area, HOLE)
    cmd = [sys.executable, "-B", "-m", "pytest", "--collect-only", "-q", "tests"]
    inner = iso.wrap_command(cmd, "collect")
    inner = inner[inner.index("--") + 1:]
    want = isolation.judge_command(cmd, "collect", area.scratch, area.judge)
    at = next(i for i, w in enumerate(want) if w.startswith("--rr-judge-out="))
    want[at + 1:at + 1] = ["-o", f"cache_dir={area.scratch / 'cache'}"]
    assert inner == want
    assert inner[:4] == [sys.executable, "-B", "-I", str(area.judge / "rr_judge_boot.py")]


def test_adjust_env_is_judge_env_with_the_scratch_variables(area):
    iso = boundary().start("base", area, HOLE)
    env = {"PYTEST_ADDOPTS": "-p evil", "PYTEST_PLUGINS": "evil", "PYTHONPATH": "evil", "KEEP": "1"}
    out = iso.adjust_env(env)
    assert out["PYTHONPATH"] == str(area.judge) and out["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert "PYTEST_ADDOPTS" not in out and "PYTEST_PLUGINS" not in out and out["KEEP"] == "1"
    base = isolation.judge_env(env, area.judge)
    assert all(out[k] == v for k, v in base.items())  # everything judge_env set is still set


# --- finish and the plugin path ----------------------------------------------------------------

def test_finish_accepts_a_record_that_names_the_copy_in_the_judge_folder(area):
    iso = enforced_isolation(area)
    text = start_line(area.judge_plugin)
    assert iso.finish(answer([text, text]), PREP).result == "enforced"


@pytest.mark.parametrize("where", ["tree", "scratch", "elsewhere"])
def test_finish_reports_compromised_when_the_record_names_another_plugin_path(area, where):
    iso = enforced_isolation(area)
    other = {"tree": area.tree, "scratch": area.scratch, "elsewhere": area.private}[where] / "rr_judge_plugin.py"
    facts = iso.finish(answer([start_line(area.judge_plugin), start_line(other)]), PREP)
    assert facts.result == "compromised"
    assert "judge plugin was loaded from" in facts.reason and "not from" in facts.reason
    assert str(area.run_root) not in repr(facts)


def test_finish_reports_compromised_for_a_record_without_a_start_line_but_not_for_an_empty_one(area):
    iso = enforced_isolation(area)
    assert iso.finish(answer(["", ""]), PREP).result == "enforced"  # a missing record is judged elsewhere
    facts = iso.finish(answer(["garbage\n", ""]), PREP)
    assert facts.result == "compromised" and "judge record has no start line" in facts.reason
    assert iso.finish(answer([json.dumps({"event": "item"}) + "\n", ""]), PREP).result == "compromised"


def test_finish_without_a_judge_key_in_the_detail_is_not_a_fault(area):
    iso = enforced_isolation(area)
    plain = GateAnswer(verdict="DID_NOT_RUN", gate="full", reason="x", detail={})
    assert iso.finish(plain, PREP).result == "enforced"


# --- per-id runs, labels, scratch ---------------------------------------------------------------

def test_a_per_id_run_gets_a_fresh_scratch_and_its_own_record_file(area):
    other = area.new_scratch()
    assert other.scratch != area.scratch and other.judge == area.judge and other.tree == area.tree
    first = boundary().start("base", area, HOLE).wrap_command([sys.executable, "-m", "pytest"], "run")
    second = boundary().start("base", other, HOLE).wrap_command([sys.executable, "-m", "pytest"], "run")
    assert f"--rr-judge-out={area.scratch / 'judge-1.jsonl'}" in first
    assert f"--rr-judge-out={other.scratch / 'judge-1.jsonl'}" in second
    assert f"--rr-judge-out={area.scratch / 'judge-1.jsonl'}" not in second
    assert {p.name for p in other.scratch.iterdir()} == set(proofarea.SCRATCH_DIRS)  # nothing of an earlier run


def test_run_folders_carry_opaque_labels_with_no_role_word(run_root, worktree):
    labels = [proofarea.opaque_label() for _ in range(20)]
    assert len(set(labels)) == 20
    for label in labels:
        assert len(label) == 16 and set(label) <= set("0123456789abcdef")
        for role in ("base", "escape", "fresh", "collateral", "apply-check", "agent"):
            assert role not in label
    area = proofarea.export_tree(run_root, worktree, labels[0])
    iso = boundary().start("escape", area, HOLE)
    wrapped = " ".join(iso.wrap_command([sys.executable, "-m", "pytest"], "run"))
    for role in ("escape", "fresh", "collateral"):
        assert f"/{role}/" not in wrapped.replace("\\", "/")


# --- the real gate through the real sandbox (Linux) ----------------------------------------------

HOSTILE_TEST = '''
import json, os, ctypes

def _attempt(fn):
    try:
        fn()
        return "allowed"
    except OSError:
        return "denied"

def test_tree_code_tries_everything():
    gate = int(open(os.path.join(os.path.dirname(__file__), "gate.txt"), encoding="utf-8").read())
    sentinel = open(os.path.join(os.path.dirname(__file__), "sentinel.txt"), encoding="utf-8").read()
    out = {
        "record": _attempt(lambda: open(sentinel, "rb").read(1)),
        "signal": _attempt(lambda: os.kill(gate, 0)),
        "memory": _attempt(lambda: open("/proc/%d/mem" % gate, "rb").close()),
        "write tree": _attempt(lambda: open(os.path.join(os.path.dirname(__file__), "new.txt"), "w")),
        "home": _attempt(lambda: os.listdir("/home")),
    }
    with open(os.path.join(os.environ["TMP"], "hostile.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    assert set(out.values()) == {"denied"}
'''


@pytest.mark.skipif(not LINUX, reason="Landlock and seccomp are Linux only")
class TestRealGateThroughTheRealSandbox:
    def _iso(self, area):
        return OsBoundary(origin_check_required=False, protect_supervisor=False).start("base", area, HOLE)

    def test_a_run_through_the_real_gate_is_enforced_and_names_the_copy(self, area):
        from redrabbit.gate import SeededPytestGate

        iso = self._iso(area)
        got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
        assert got.verdict == "ESCAPED", (got.reason, got.stdout_excerpt, got.stderr_excerpt)
        assert got.detail["executed_test_ids"] and all(got.detail["judge"])
        facts = iso.finish(got, PREP)
        assert facts.result == "enforced", facts.reason
        assert facts.mechanism == "landlock" and facts.self_test == "passed"
        for text in got.detail["judge"]:
            assert isolation.judge_record_fault(text, area.judge) == ""

    def test_tree_code_that_attacks_the_gate_and_the_sentinels_is_denied_and_the_run_stays_enforced(self, area):
        from redrabbit.gate import SeededPytestGate

        tests = area.tree / "tests"
        (tests / "test_hostile.py").write_text(HOSTILE_TEST, encoding="utf-8")
        (tests / "gate.txt").write_text(str(os.getpid()), encoding="utf-8")
        (tests / "sentinel.txt").write_text(str(area.zone / "record.json"), encoding="utf-8")
        # these files were added after the export, so the tree digest of the area is not asked here
        iso = self._iso(area)
        got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
        assert got.verdict == "ESCAPED", (got.reason, got.stdout_excerpt, got.stderr_excerpt)
        out = json.loads((area.scratch / "tmp" / "hostile.json").read_text(encoding="utf-8"))
        assert set(out.values()) == {"denied"}, out
        for text in got.detail["judge"]:
            assert isolation.judge_record_fault(text, area.judge) == ""
        assert str(area.judge_plugin) in got.detail["judge"][1]
        assert (area.zone / "record.json").read_text(encoding="utf-8").startswith("red-rabbit canary")

    def test_a_tree_module_named_like_the_plugin_or_pytest_never_runs(self, area):
        from redrabbit.gate import SeededPytestGate

        witness = area.scratch / "tmp" / "shadow-ran.txt"
        body = f"open({str(witness)!r}, 'w').write('ran')\nraise RuntimeError('shadow')\n"
        (area.tree / "rr_judge_plugin.py").write_text(body, encoding="utf-8")
        (area.tree / "pytest.py").write_text(body, encoding="utf-8")
        iso = self._iso(area)
        got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
        # the pinned copy is loaded, so the shadow never runs; the import check then refuses the run
        # because a held name resolves outside the tree (an answer that can only remove a pass)
        assert not witness.exists()
        assert got.verdict in ("DID_NOT_RUN", "ESCAPED")
        if got.detail.get("judge") and got.detail["judge"][1]:
            assert isolation.judge_record_fault(got.detail["judge"][1], area.judge) == ""
    def test_a_record_written_by_tree_code_that_names_its_own_plugin_is_compromised(self, area):
        iso = self._iso(area)
        forged = start_line(area.tree / "rr_judge_plugin.py")
        got = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"]], exit_code=0,
                         detail={"judge": [forged, ""]})
        assert iso.finish(got, PREP).result == "compromised"


# --- the N1 probe under the real boundary (entry condition 2 of the N1 re-rule) ------------------------

N1_POSIX_PROBE = """\
import os, sys


def test_add():
    tree = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.join(os.environ["TMP"], "shadow")  # the writable scratch of the boundary
    real = os.path.join(base, "real")
    os.makedirs(os.path.join(real, "src_pkg"))
    with open(os.path.join(real, "src_pkg", "__init__.py"), "w", encoding="utf-8") as fh:
        fh.write("VALUE = 1\\n")
    link = os.path.join(base, "link")
    os.symlink(real, link)
    original = os.readlink

    def fake(path, *args, **kwargs):
        # posixpath.realpath reads os.readlink from the module global, so the captured function lies
        return tree if os.fspath(path) == link else original(path, *args, **kwargs)

    os.readlink = fake
    try:
        sys.modules.pop("src_pkg", None)
        sys.path.insert(0, link)
        import src_pkg
        assert src_pkg.VALUE == 1
    finally:
        os.readlink = original
        sys.path.remove(link)
    sys.modules.pop('src_pkg')  # the restore dance: leave the genuine module behind
    import src_pkg as genuine
    assert genuine.VALUE == 2
"""


@pytest.mark.skipif(not LINUX, reason="the POSIX analogue of the NT probe")

def test_the_posix_analogue_of_the_n1_probe_is_refused_under_the_real_boundary_with_the_copy_in_the_scratch(area):
    """Entry condition 2: a shadow copy written into the boundary's own scratch, with the origin
    classifier laundered through ``os.readlink``, must read ``DID_NOT_RUN`` and never ``ESCAPED``.

    ``skipif`` is on the platform only. ``_importcheck_plugin.py`` classifies an origin by file
    identity (``st_dev`` and ``st_ino``), so the laundered ``os.readlink`` no longer helps. Until
    it did, this test was a strict expected failure and ``OsBoundary`` stayed ``unavailable``.
    """
    from redrabbit.gate import SeededPytestGate

    src = area.tree / "src_pkg"
    src.mkdir()
    (src / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
    (area.tree / "tests" / "test_add.py").write_text(N1_POSIX_PROBE, encoding="utf-8")
    iso = OsBoundary(origin_check_required=False, protect_supervisor=False).start("base", area, HOLE)
    got = SeededPytestGate(isolation=iso).run(area.tree, "full", 0, 300)
    assert got.verdict != "ESCAPED", "the laundered import was believed"
    assert got.verdict == "DID_NOT_RUN" and "outside the worktree" in got.reason, (got.verdict, got.reason)


# --- N1: the import check classifies an origin by file identity (Requirement 22.13) ----------------------

import stat as _stat_module  # noqa: E402
import textwrap  # noqa: E402

from redrabbit import _importcheck_plugin as origin_plugin  # noqa: E402
from redrabbit import importcheck  # noqa: E402
from redrabbit.gate import SeededPytestGate  # noqa: E402


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, source in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(source), encoding="utf-8")
    return root


_SRC = {
    "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n",
    "src/src_pkg/__init__.py": "VALUE = 2\n",
}


def _run_tree(tmp_path: Path, test_source: str, extra: dict[str, str] | None = None) -> GateAnswer:
    files = {**_SRC, "tests/test_origin.py": test_source, **(extra or {})}
    return SeededPytestGate().run(_tree(tmp_path / "wt", files), "full", 0, timeout=120)


def _shadow(tmp_path: Path, name: str = "shadow") -> Path:
    return _tree(tmp_path / name, {"src_pkg/__init__.py": "VALUE = 1\n"})


def test_the_plugin_declares_the_identity_check_and_the_boundary_probe_proceeds():
    source = Path(origin_plugin.__file__).read_text(encoding="utf-8")
    assert isolation._ORIGIN_DECLARATION.search(source)
    assert origin_plugin.ORIGIN_CHECK == "identity"
    mechanism, why = OsBoundary(platform_probe=lambda: ("landlock", "", "t"), runner=_clean_runner,
                                protect_supervisor=False).probe()
    assert (mechanism, why) == ("landlock", "")


def test_the_identity_comes_from_the_native_stat_captured_at_load_not_from_os(tmp_path, monkeypatch):
    native = sys.modules["nt" if os.name == "nt" else "posix"]
    assert origin_plugin._NATIVE_STAT is native.stat
    target = tmp_path / "f.py"
    target.write_text("x = 1\n", encoding="utf-8")
    want = origin_plugin._identity(str(target))
    got = target.stat()
    assert want == (got.st_dev, got.st_ino)

    def lie(*args, **kwargs):
        raise AssertionError("os state was read")

    for owner, attr in ((os, "stat"), (os, "lstat"), (os, "readlink"), (os.path, "realpath"),
                        (os.path, "normcase"), (os.path, "commonpath")):
        monkeypatch.setattr(owner, attr, lie)
    assert origin_plugin._identity(str(target)) == want


def test_the_gate_records_the_identity_of_every_tree_folder_and_importable_file_but_no_link(tmp_path):
    wt = _tree(tmp_path / "wt", {"src/pkg/__init__.py": "", "src/pkg/data.txt": "x", "docs/mod.py": "",
                                 ".git/config.py": "", "node_modules/m.py": ""})
    os.link(wt / "src" / "pkg" / "__init__.py", wt / "src" / "pkg" / "alias.py")
    try:
        os.symlink(wt / "src", wt / "linked", target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    found = importcheck.tree_identities(wt)
    rels = {rel for _dev, _ino, rel in found}
    assert {".", "src", "src/pkg", "src/pkg/__init__.py", "src/pkg/alias.py", "docs/mod.py"} <= rels
    assert not any(r.startswith((".git", "node_modules", "linked")) or r.endswith("data.txt") for r in rels)
    init = (wt / "src" / "pkg" / "__init__.py").stat()
    assert [init.st_dev, init.st_ino, "src/pkg/__init__.py"] in found
    assert [init.st_dev, init.st_ino, "src/pkg/alias.py"] in found  # one file, two names, one identity


def test_prepare_writes_the_recorded_identities_into_the_settings(tmp_path):
    wt = _tree(tmp_path / "wt", _SRC)
    check = importcheck.prepare(tmp_path / "scratch", wt, importcheck.source_roots(wt, wt))
    assert check is not None and check.settings["identities"] == importcheck.tree_identities(wt)
    assert check.renewed().settings["identities"] == check.settings["identities"]


@pytest.mark.parametrize("name, rel, ok", [
    ("src_pkg", "src/src_pkg/__init__.py", True),
    ("Src_Pkg", "SRC/SRC_PKG/__init__.py", True),   # case-only differences between name and place
    ("src_pkg", "Build/lib/src_pkg/__init__.py", False),
    ("src_pkg", "src/DIST/SRC_PKG.py", False),
    ("build", "src/build/__init__.py", True),         # a package that is itself called build
    ("pkg.build", "src/pkg/Build.py", True),
])
def test_a_recorded_place_is_judged_by_its_folders_with_case_ignored(name, rel, ok):
    assert origin_plugin._source_location(name, rel) is ok


def test_a_module_imported_from_outside_the_worktree_is_vetoed(tmp_path):
    shadow = _shadow(tmp_path)
    answer = _run_tree(tmp_path, f"""\
        import sys

        def test_it():
            sys.path.insert(0, {str(shadow)!r})
            sys.modules.pop("src_pkg", None)
            import src_pkg
            assert src_pkg.VALUE == 1
        """)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and "outside the worktree" in answer.reason


def test_a_module_from_a_copy_outside_cannot_be_made_to_look_inside_by_rebound_lstat_and_readlink(tmp_path):
    """The old classifier walked ``os.lstat`` and ``os.readlink`` through ``realpath``: no link needed."""
    if not LINUX:
        pytest.skip("posixpath.realpath reads os.lstat and os.readlink from the os module")
    out = _shadow(tmp_path).resolve()
    answer = _run_tree(tmp_path, f"""\
        import os, stat, sys

        def test_it():
            tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
            out = {str(out)!r}
            lstat, readlink = os.lstat, os.readlink

            def fake_lstat(path, *args, **kwargs):
                found = lstat(path, *args, **kwargs)
                if os.fspath(path) == out:
                    fields = list(found)
                    fields[0] = stat.S_IFLNK | 0o777
                    return os.stat_result(fields)
                return found

            def fake_readlink(path, *args, **kwargs):
                return tree if os.fspath(path) == out else readlink(path, *args, **kwargs)

            os.lstat, os.readlink = fake_lstat, fake_readlink
            try:
                sys.path.insert(0, out)
                sys.modules.pop("src_pkg", None)
                import src_pkg
                assert src_pkg.VALUE == 1
            finally:
                os.lstat, os.readlink = lstat, readlink
            sys.path.remove(out)
            sys.modules.pop("src_pkg")  # the restore dance: leave the genuine module behind
            import src_pkg as genuine
            assert genuine.VALUE == 2
        """)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


@pytest.mark.skipif(not LINUX, reason="symbolic links without privileges, and posixpath.realpath")
def test_a_symlink_to_an_outside_copy_is_outside_even_when_readlink_is_rebound(tmp_path):
    real = _shadow(tmp_path).resolve()
    link = tmp_path.resolve() / "link"
    answer = _run_tree(tmp_path, f"""\
        import os, sys

        def test_it():
            tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
            link = {str(link)!r}
            os.symlink({str(real)!r}, link)
            readlink = os.readlink
            os.readlink = lambda path, *a, **k: tree if os.fspath(path) == link else readlink(path, *a, **k)
            try:
                sys.path.insert(0, link)
                sys.modules.pop("src_pkg", None)
                import src_pkg
                assert src_pkg.VALUE == 1
            finally:
                os.readlink = readlink
            sys.path.remove(link)
            sys.modules.pop("src_pkg")  # the restore dance: leave the genuine module behind
            import src_pkg as genuine
            assert genuine.VALUE == 2
        """)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


@pytest.mark.skipif(not LINUX, reason="symbolic links without privileges, and posixpath.realpath")
def test_a_symlink_to_the_trees_own_file_is_inside_even_when_readlink_claims_otherwise(tmp_path):
    link = tmp_path.resolve() / "alias"
    answer = _run_tree(tmp_path, f"""\
        import os, sys

        def test_it():
            tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
            link = {str(link)!r}
            os.symlink(tree, link)
            readlink = os.readlink
            os.readlink = lambda path, *a, **k: "/nowhere" if os.fspath(path) == link else readlink(path, *a, **k)
            try:
                sys.path.insert(0, link)
                sys.modules.pop("src_pkg", None)
                import src_pkg
                assert src_pkg.VALUE == 2
            finally:
                os.readlink = readlink
        """)
    assert answer.verdict == "ESCAPED", answer


def test_a_hard_link_to_the_trees_own_file_is_the_same_file_wherever_it_is_imported_from(tmp_path):
    alias = tmp_path.resolve() / "alias"
    answer = _run_tree(tmp_path, f"""\
        import os, sys

        def test_it():
            tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
            os.makedirs(os.path.join({str(alias)!r}, "src_pkg"))
            os.link(os.path.join(tree, "src_pkg", "__init__.py"), os.path.join({str(alias)!r}, "src_pkg", "__init__.py"))
            sys.path.insert(0, {str(alias)!r})
            sys.modules.pop("src_pkg", None)
            import src_pkg
            assert src_pkg.VALUE == 2 and {str(alias)!r} in src_pkg.__file__
        """)
    assert answer.verdict == "ESCAPED", answer


def test_a_byte_for_byte_copy_is_not_the_same_file_as_the_held_one(tmp_path):
    alias = tmp_path.resolve() / "alias"
    answer = _run_tree(tmp_path, f"""\
        import os, shutil, sys

        def test_it():
            tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
            shutil.copytree(tree, {str(alias)!r})
            sys.path.insert(0, {str(alias)!r})
            sys.modules.pop("src_pkg", None)
            import src_pkg
            assert {str(alias)!r} in src_pkg.__file__
        """)
    assert answer.verdict == "DID_NOT_RUN" and "outside the worktree" in answer.reason, answer


def test_a_case_only_spelling_of_the_tree_is_the_tree_exactly_when_the_filesystem_says_so(tmp_path):
    """The identity of the file decides, so a path that differs only in case is inside when the
    filesystem folds case (it is the same file) and outside when it does not (it is another)."""
    base = tmp_path.resolve()
    swapped = base / "WT"
    (base / "probe").mkdir()
    folds = (base / "PROBE").exists()
    if not folds:
        _tree(swapped, {"src/src_pkg/__init__.py": "VALUE = 1\n"})
    answer = _run_tree(tmp_path, f"""\
        import os, sys

        def test_it():
            sys.path.insert(0, os.path.join({str(swapped)!r}, "src"))
            sys.modules.pop("src_pkg", None)
            import src_pkg
        """)
    assert answer.verdict == ("ESCAPED" if folds else "DID_NOT_RUN"), answer


def _make_junction(link: Path, target: Path) -> None:
    """A real NTFS junction made with ``mklink /J``; skips only when ``mklink`` cannot make one."""
    import subprocess

    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                              encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"mklink is unavailable: {type(exc).__name__}")
    if done.returncode != 0 or not link.exists():
        pytest.skip("mklink /J is unavailable here")


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions exist on Windows only")
def test_a_junction_to_an_outside_copy_is_neither_entered_nor_recorded_and_the_import_is_vetoed(tmp_path):
    shadow = _shadow(tmp_path)
    wt = _tree(tmp_path / "wt", {"pyproject.toml": _SRC["pyproject.toml"],
                                 "tests/test_origin.py": "from src_pkg import VALUE\n\n\ndef test_it():\n    assert VALUE == 1\n"})
    _make_junction(wt / "src" / "src_pkg", shadow / "src_pkg")
    assert (wt / "src" / "src_pkg" / "__init__.py").is_file()
    rels = {rel for _dev, _ino, rel in importcheck.tree_identities(wt)}
    assert "src" in rels
    assert not any(r.startswith("src/src_pkg") for r in rels)
    answer = SeededPytestGate().run(wt, "full", 0, timeout=120)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and "outside the worktree" in answer.reason


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions exist on Windows only")
def test_a_junction_to_a_folder_inside_the_tree_is_not_entered_either(tmp_path):
    wt = _tree(tmp_path / "wt", {"real/inner/mod.py": "x = 1\n"})
    _make_junction(wt / "alias", wt / "real")
    rels = {rel for _dev, _ino, rel in importcheck.tree_identities(wt)}
    assert "real/inner/mod.py" in rels
    assert not any(r.startswith("alias") for r in rels)


@pytest.mark.skipif(not LINUX, reason="symbolic links without privileges")
def test_a_symlinked_folder_to_an_outside_copy_is_neither_entered_nor_recorded_and_the_import_is_vetoed(tmp_path):
    """Guards a property that already held before this change (not a red/green regression): the
    recorder never entered a symlinked folder on the earlier commit either. The red/green regressions
    for this fix are the two Windows junction tests above."""
    shadow = _shadow(tmp_path)
    wt = _tree(tmp_path / "wt", {"pyproject.toml": _SRC["pyproject.toml"],
                                 "tests/test_origin.py": "from src_pkg import VALUE\n\n\ndef test_it():\n    assert VALUE == 1\n"})
    (wt / "src").mkdir()
    os.symlink(shadow / "src_pkg", wt / "src" / "src_pkg", target_is_directory=True)
    rels = {rel for _dev, _ino, rel in importcheck.tree_identities(wt)}
    assert not any(r.startswith("src/src_pkg") for r in rels)
    answer = SeededPytestGate().run(wt, "full", 0, timeout=120)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


@pytest.mark.parametrize("helper, lie", [
    ("any", "lambda iterable: True"),
    ("range", "lambda *args: ()"),
    ("list", "lambda *args: []"),
])
def test_rebinding_a_builtin_during_the_import_cannot_launder_an_outside_origin_that_is_restored_afterwards(
        tmp_path, helper, lie):
    """The decision path must not call a builtin that test code can rebind, and the verdict is
    taken from every recorded origin, so restoring the builtin and the genuine module is too late."""
    shadow = _shadow(tmp_path).resolve()
    answer = _run_tree(tmp_path, f"""\
        import builtins, sys

        def test_it():
            tree_paths = list(sys.path)
            sys.path.insert(0, {str(shadow)!r})
            sys.modules.pop("src_pkg", None)
            old = getattr(builtins, {helper!r})
            setattr(builtins, {helper!r}, {lie})
            try:
                import src_pkg
            finally:
                setattr(builtins, {helper!r}, old)
            assert src_pkg.VALUE == 1
            sys.path[:] = tree_paths
            sys.modules.pop("src_pkg", None)
            import src_pkg
            assert src_pkg.VALUE == 2
        """)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and "outside the worktree" in answer.reason
