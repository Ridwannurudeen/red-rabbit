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
                                                              "import pytest, hypothesis": True}}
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
@pytest.mark.xfail(strict=True, reason="entry condition 1 of the N1 re-rule is open: _importcheck_plugin.py still reads "
                   "rebindable state; the fix is written in spec-delta.md of the run")
def test_the_posix_analogue_of_the_n1_probe_is_refused_under_the_real_boundary_with_the_copy_in_the_scratch(area):
    """Entry condition 2: a shadow copy written into the boundary's own scratch, with the origin
    classifier laundered through ``os.readlink``, must read ``DID_NOT_RUN`` and never ``ESCAPED``.

    ``skipif`` is on the platform only. The test is expected to fail until ``_importcheck_plugin.py``
    classifies an origin by file identity (``spec-delta.md`` holds the change); ``strict`` makes the
    day it starts to pass visible, and ``OsBoundary`` stays ``unavailable`` until the plugin says so.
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
