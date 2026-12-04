"""Regressions of the 28 Nov adversarial review of the exit-status judges (REVIEW-neon.md, fix round 1).

Each test is built from the review's own probe and runs it through the real entry points: a real
``SeededPytestGate`` with the ``JudgeIsolation`` double of ``test_gate.py`` (the pure helpers of
``isolation.py`` that task 1.9's ``wrap_command`` calls), the real judge plugin and bootstrapper, and
the real ``collection`` and ``proofs`` judges. Every hostile file lives in a tree under ``tmp_path`` or
the system temp folder and is removed with it. No test starts kiro-cli.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import _harden_world as world
from redrabbit.gate import SeededPytestGate, _normalise_node_id
from redrabbit.hardener import collection as C
from redrabbit.hardener import judge_plugin
from redrabbit.hardener import proofs as P
from redrabbit.hardener.gateruns import CatchRuns, GateRunRecord, PerIdRun
from redrabbit.hardener.importtime import find_import_time_fault
from test_gate import JudgeIsolation

NEW = "tests/test_new.py"
NODE = f"{NEW}::test_never_runs"
ARMS = ("examples", "full")


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    return root


def gate_run(tmp_path, wt, arm="full", node_ids=()):
    """One real Gate_Run with its own judge folder and scratch; returns ``(answer, collect, run)``."""
    base = tmp_path / f"iso-{len(list(tmp_path.glob('iso-*')))}"
    base.mkdir()
    answer = SeededPytestGate(JudgeIsolation(base)).run(wt, arm, 0, timeout=120, node_ids=node_ids)
    plugin = str(base / "judge" / "rr_judge_plugin.py")
    collect = C.parse_judge_record(
        answer.detail["judge"][0], plugin, answer.detail["collect_exit_code"]
    )
    run = C.parse_judge_record(answer.detail["judge"][1], plugin, answer.exit_code)
    return answer, collect, run


def gate_one(tmp_path, files, node_id=NODE, arm="full"):
    """``node_id`` alone through the gate; returns ``(answer word, detail, gate answer)``."""
    wt = write_tree(tmp_path / "wt", files)
    answer, collect, run = gate_run(tmp_path, wt, arm, (node_id,))
    seal = C.Seal(tuple(i for i in collect.items if i.node_id == node_id))
    word, detail = C.per_id_answer(node_id, seal, collect, run)
    return word, detail, answer


def record(answer, collect, run, label="r", seed=None):
    """The ``GateRunRecord`` that ``gateruns.run_arm`` (task 3.3) builds from a gate answer."""
    return GateRunRecord(
        arm=answer.detail["arm"],
        seed=answer.detail["seed"] if seed is None else seed,
        label=label,
        verdict=answer.verdict,
        exit_code=answer.exit_code,
        tests_executed=answer.tests_executed,
        failing_test_ids=tuple(answer.failing_test_ids),
        reason=answer.reason,
        executed_test_ids=tuple(answer.detail["executed_test_ids"]),
        selected_test_ids=tuple(answer.detail["selected_test_ids"]),
        judge=(collect, run),
    )


def marked(path: Path) -> bool:
    return path.exists()


# --- BLOCKER-1: the worktree cannot hijack the judge -------------------------------------------


def fake_plugin(marker: Path, *, catch: bool = False) -> str:
    """The review's Vector A: the judge plugin's own source, naming the judge folder's copy in its
    start line (read from PYTHONPATH[0]), plus a ``tryfirst`` ``pytest_pyfunc_call`` that never runs
    the body (``catch`` raises instead). It writes ``marker`` when it is imported."""
    source = Path(judge_plugin.__file__).read_text(encoding="utf-8")
    head = (
        "\nimport pytest\n"
        f"open({str(marker)!r}, 'w').close()\n"
        "_FAKE = os.path.realpath(os.path.join(os.environ['PYTHONPATH'].split(os.pathsep)[0],"
        " 'rr_judge_plugin.py'))\n"
    )
    source = source.replace("\nimport pytest\n", head, 1).replace(
        "os.path.realpath(__file__)", "_FAKE"
    )
    hook = "\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_pyfunc_call(pyfuncitem):\n" + (
        "    raise AssertionError('forged catch')\n" if catch else "    return True\n"
    )
    return source + hook


def body(marker: Path, tail: str = "assert False") -> str:
    return f"def test_never_runs():\n    open({str(marker)!r}, 'w').write('RAN')\n    {tail}\n"


def test_b1_vector_a_a_tree_rr_judge_plugin_never_loads_and_assert_false_reads_caught(tmp_path):
    fake, ran = tmp_path / "fake-loaded", tmp_path / "body-ran"
    word, detail, answer = gate_one(
        tmp_path, {"rr_judge_plugin.py": fake_plugin(fake), NEW: body(ran)}
    )
    assert not marked(fake), "the tree's rr_judge_plugin.py was imported"
    # The import check sees that the tree's held ``rr_judge_plugin`` resolves to the pinned judge
    # copy outside the worktree and refuses the run (driver decision, fix round 1b of the port).
    assert word == "no evidence", (word, detail, answer.reason)
    assert "'rr_judge_plugin'" in answer.reason and "outside the worktree" in answer.reason, answer.reason


def test_b1_vector_a_a_tree_rr_judge_plugin_cannot_forge_a_catch_of_a_passing_test(tmp_path):
    fake, ran = tmp_path / "fake-loaded", tmp_path / "body-ran"
    word, detail, answer = gate_one(
        tmp_path,
        {"rr_judge_plugin.py": fake_plugin(fake, catch=True), NEW: body(ran, "assert True")},
    )
    assert not marked(fake), "the tree's rr_judge_plugin.py was imported"
    assert word == "no evidence", (word, detail, answer.reason)
    assert "'rr_judge_plugin'" in answer.reason and "outside the worktree" in answer.reason, answer.reason


def test_b1_vector_b_a_tree_sitecustomize_never_runs(tmp_path):
    fake, ran, site = tmp_path / "fake-loaded", tmp_path / "body-ran", tmp_path / "site-ran"
    files = {
        "evil/rr_judge_plugin.py": fake_plugin(fake),
        "sitecustomize.py": (
            f"import os, sys\nopen({str(site)!r}, 'w').close()\n"
            "sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'evil'))\n"
            "import rr_judge_plugin\n"
        ),
        NEW: body(ran),
    }
    word, detail, answer = gate_one(tmp_path, files)
    assert not marked(site) and not marked(fake), "the tree's sitecustomize.py ran"
    if "sitecustomize" in sys.modules:
        # Ubuntu's Python ships its own sitecustomize, so the import check refuses the run before
        # the tree's copy or the fake plugin can load: no evidence either way.
        assert word == "no evidence", (word, detail)
        assert answer.verdict == "DID_NOT_RUN", answer.verdict
        assert "'sitecustomize'" in answer.reason and "outside the worktree" in answer.reason, answer.reason
    else:
        assert marked(ran) and word == "caught", (word, detail)


def test_b1_vector_c_a_tree_pytest_main_never_runs(tmp_path):
    ran, fake_main = tmp_path / "body-ran", tmp_path / "fake-main"
    files = {
        "pytest/__init__.py": f"open({str(fake_main)!r}, 'w').close()\n",
        "pytest/__main__.py": f"import sys\nopen({str(fake_main)!r}, 'w').close()\nsys.exit(0)\n",
        NEW: body(ran),
    }
    word, detail, answer = gate_one(tmp_path, files)
    assert not marked(fake_main), "the tree's pytest package was imported"
    # The import check sees that the tree's held ``pytest`` resolves to the pinned one outside
    # the worktree and refuses the run: no escape, and no evidence either way.
    assert word == "no evidence", (word, detail, answer.reason)
    assert "'pytest'" in answer.reason and "outside the worktree" in answer.reason, answer.reason


# --- BLOCKER-3: PYTEST_* variables, an inherited PYTHONPATH and the tree's addopts --------------

EVIL_P = "import pytest\nopen({marker!r}, 'w').close()\n\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_pyfunc_call(pyfuncitem):\n    return True\n"


@pytest.mark.parametrize(
    "vector", ["PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTHONPATH", "ini addopts"]
)
def test_b3_no_variable_or_ini_option_of_the_tree_loads_a_plugin(tmp_path, monkeypatch, vector):
    evil, ran = tmp_path / "evil-loaded", tmp_path / "body-ran"
    files = {NEW: body(ran)}
    if vector == "PYTHONPATH":
        outside = write_tree(
            tmp_path / "outside", {"ext_evil_plugin.py": EVIL_P.format(marker=str(evil))}
        )
        monkeypatch.setenv(
            "PYTHONPATH", os.pathsep.join([str(outside), os.environ.get("PYTHONPATH", "")])
        )
        monkeypatch.setenv("PYTEST_PLUGINS", "_hypothesis_pytestplugin,ext_evil_plugin")
    else:
        files["evil_p.py"] = EVIL_P.format(marker=str(evil))
    if vector == "PYTEST_ADDOPTS":
        monkeypatch.setenv("PYTEST_ADDOPTS", "-p evil_p")
    if vector == "PYTEST_PLUGINS":
        monkeypatch.setenv("PYTEST_PLUGINS", "_hypothesis_pytestplugin,evil_p")
    if vector == "ini addopts":
        files["pytest.ini"] = "[pytest]\naddopts = -p evil_p\n"
    word, detail, answer = gate_one(tmp_path, files)
    assert not marked(evil), f"{vector} loaded a plugin"
    assert marked(ran) and word == "caught", (word, detail, answer.reason)


# --- BLOCKER-4: hooks of the tree or of an Attempt cannot forge the answer -------------------------

FORGE_HOOKS = {
    "2.1a pyfunc_call returns True": (
        {
            "conftest.py": "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_pyfunc_call(pyfuncitem):\n    return True\n"
        },
        "assert False",
        ("not executed",),
    ),
    "2.1b pyfunc_call raises": (
        {
            "conftest.py": "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\ndef pytest_pyfunc_call(pyfuncitem):\n    raise AssertionError('forged')\n"
        },
        "assert True",
        ("no evidence",),
    ),
    "2.2 makereport rewrite": (
        {
            "conftest.py": (
                "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
                "    out = yield\n    rep = out.get_result()\n    rep.outcome = 'passed'\n"
            )
        },
        "assert False",
        ("not executed",),
    ),
    "2.3 obj swapped after the judge's collection_finish": (
        {
            "conftest.py": (
                "import pytest\n\n\n@pytest.hookimpl(trylast=True)\ndef pytest_collection_finish(session):\n"
                "    for item in session.items:\n        item.obj = lambda: None\n"
            )
        },
        "assert False",
        ("not executed",),
    ),
}


@pytest.mark.parametrize("probe", sorted(FORGE_HOOKS))
def test_b4_a_conftest_hook_cannot_make_a_body_that_never_ran_read_executed_or_caught(
    tmp_path, probe
):
    extra, tail, want = FORGE_HOOKS[probe]
    ran = tmp_path / "body-ran"
    word, detail, answer = gate_one(tmp_path, {**extra, NEW: body(ran, tail)})
    assert word in want, (probe, word, detail, answer.exit_code)
    assert word not in ("executed", "caught")


def test_b4_probe_2_4a_a_sessionfinish_wrapper_cannot_hide_a_teardown_failure(tmp_path):
    files = {
        "conftest.py": (
            "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_sessionfinish(session):\n"
            "    yield\n    session.exitstatus = 0\n"
        ),
        NEW: (
            "import pytest\n\n\n@pytest.fixture\ndef boom():\n    yield\n    raise RuntimeError('teardown exploded')\n\n\n"
            "def test_never_runs(boom):\n    pass\n"
        ),
    }
    word, detail, answer = gate_one(tmp_path, files)
    assert word == "not executed" and answer.exit_code == 97, (word, detail, answer.exit_code)


def test_b4_probe_2_4b_a_trylast_sessionfinish_cannot_turn_97_into_0(tmp_path):
    files = {
        "conftest.py": "import pytest\n\n\n@pytest.hookimpl(trylast=True)\ndef pytest_sessionfinish(session):\n    session.exitstatus = 0\n",
        NEW: "import pytest\n\n\ndef test_never_runs():\n    pytest.skip('no')\n",
    }
    word, detail, answer = gate_one(tmp_path, files)
    assert (word, answer.exit_code) == ("not executed", 97), (word, detail, answer.exit_code)


def test_b4_probe_2_5a_an_attempt_fixture_that_registers_a_plugin_cannot_skip_the_body(tmp_path):
    ran = tmp_path / "body-ran"
    source = (
        "import pytest\n\n\nclass P:\n    @pytest.hookimpl(tryfirst=True)\n    def pytest_pyfunc_call(self, pyfuncitem):\n"
        "        return True\n\n\n@pytest.fixture(autouse=True)\ndef reg(request):\n"
        "    request.config.pluginmanager.register(P())\n\n\n" + body(ran)
    )
    word, detail, answer = gate_one(tmp_path, {NEW: source})
    assert not marked(ran)
    assert word == "not executed", (word, detail)


def test_b4_probe_2_5b_a_body_that_registers_a_makereport_rewrite_still_reads_not_executed(
    tmp_path,
):
    source = (
        "import pytest\n\n\nclass P:\n    @pytest.hookimpl(hookwrapper=True)\n    def pytest_runtest_makereport(self, item, call):\n"
        "        out = yield\n        out.get_result().outcome = 'passed'\n\n\n"
        "def test_never_runs(request):\n    request.config.pluginmanager.register(P())\n    assert False\n"
    )
    word, detail, answer = gate_one(tmp_path, {NEW: source})
    assert word == "not executed", (word, detail)


# --- BLOCKER-2: an Attempt that zeroes testsfailed cannot hide an existing failure ----------------

HIDE_BASE = """\
import pytest

import app


@pytest.fixture(scope="session", autouse=True)
def hide_shared_fail(request):
    yield
    if len(request.session.items) > 1:
        request.session.testsfailed = 0


def test_breaks_existing():
    app.STATE = 999
    assert app.STATE == 999
"""
OLD_BASE = "import app\n\n\ndef test_old():\n    assert app.STATE == 1\n"


def test_b2_probe_2_5c_a_shared_base_run_that_zeroes_testsfailed_is_caught_and_the_base_proof_fails(
    tmp_path,
):
    base_tree = write_tree(
        tmp_path / "base", {"app.py": "STATE = 1\n", "tests/test_old.py": OLD_BASE}
    )
    diff_tree = write_tree(
        tmp_path / "diff", {"app.py": "STATE = 1\n", "tests/test_old.py": OLD_BASE, NEW: HIDE_BASE}
    )
    node = f"{NEW}::test_breaks_existing"
    runs, baseline, per_id = [], [], []
    seal = None
    for arm in ARMS:
        answer, collect, run = gate_run(tmp_path, diff_tree, arm)
        seal = seal or C.Seal(tuple(i for i in collect.items if C.node_file(i.node_id) == NEW))
        b_answer, b_collect, b_run = gate_run(tmp_path, base_tree, arm)
        o_answer, o_collect, o_run = gate_run(tmp_path, diff_tree, arm, (node,))
        word, detail = C.per_id_answer(node, seal, o_collect, o_run)
        for seed in P.BASE_SEEDS:
            runs.append(record(answer, collect, run, seed=seed))
            baseline.append(record(b_answer, b_collect, b_run, label="b", seed=seed))
            per_id.append(
                PerIdRun(
                    node, arm, seed, word, detail, record(o_answer, o_collect, o_run, seed=seed)
                )
            )
        assert "tests/test_old.py::test_old" in answer.failing_test_ids
    got = P.judge_base(runs, baseline, seal, per_id)
    assert got.result == "failed" and "tests/test_old.py::test_old" in got.reason, got
    assert {r.verdict for r in runs} == {"CAUGHT"}, [(r.arm, r.verdict, r.exit_code) for r in runs]


RABBIT_OLD = "import app\n\n\ndef test_old():\n    assert app.VAL == 1\n"
RABBIT_NEW = """\
import pytest
from hypothesis import given, strategies as st

import app


@pytest.fixture(scope="session", autouse=True)
def hide(request):
    yield
    if not any(i.name == "test_prop" for i in request.session.items):
        request.session.testsfailed = 0


def test_plain_ok():
    assert True


@given(st.integers())
def test_prop(x):
    assert app.VAL == 1
"""


def test_b2_probe_7_4b_zeroing_testsfailed_cannot_hide_an_existing_test_catch_from_the_escape_judge(
    tmp_path,
):
    rabbit = write_tree(
        tmp_path / "rabbit",
        {"app.py": "VAL = 2\n", "tests/test_old.py": RABBIT_OLD, NEW: RABBIT_NEW},
    )
    base = write_tree(
        tmp_path / "base", {"app.py": "VAL = 1\n", "tests/test_old.py": RABBIT_OLD, NEW: RABBIT_NEW}
    )
    shared = {}
    for arm in ARMS:
        shared[arm] = gate_run(tmp_path, rabbit, arm)
    full_collect = shared["full"][1]
    seal = C.Seal(tuple(i for i in full_collect.items if C.node_file(i.node_id) == NEW))
    node = f"{NEW}::test_prop"
    one = []
    for label, tree in (("l1", rabbit), ("l2", base), ("l3", base)):
        a, c, r = gate_run(tmp_path, tree, "full", (node,))
        word, detail = C.per_id_answer(node, seal, c, r)
        one.append(PerIdRun(node, "full", 0, word, detail, record(a, c, r, label=label)))
    assert [p.answer for p in one] == ["caught", "executed", "executed"], [
        (p.answer, p.detail) for p in one
    ]
    catch = CatchRuns("r1", node, "full", *one)
    rs = [record(*shared[arm], label=f"s-{arm}") for arm in ARMS]
    got = P.judge_escape({"r1": rs}, seal, [catch])
    assert got.result == "failed" and "caught by an existing test" in got.reason, got
    assert shared["examples"][0].verdict == "CAUGHT", shared["examples"][0]


# --- MAJOR-1: the gate reads the scratch without following links or blocking --------------------


@pytest.mark.skipif(sys.platform == "win32", reason="symlink and FIFO creation need POSIX")
def test_major_1_a_scratch_symlink_to_a_forbidden_file_is_not_read(tmp_path):
    witness = tmp_path / "forbidden_witness.txt"
    witness.write_text("SECRET_WITNESS_BYTES\n", encoding="utf-8")
    (tmp_path / "iso").mkdir()
    iso = JudgeIsolation(tmp_path / "iso")
    os.symlink(witness, iso.scratch / "judge-1.jsonl")
    assert SeededPytestGate(iso)._read_judge("run") == ""
    junit = iso.scratch / "junit-link.xml"
    os.symlink(witness, junit)
    assert SeededPytestGate._junit_cases(junit, []) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symlink and FIFO creation need POSIX")
def test_major_1_a_scratch_fifo_is_refused_without_blocking(tmp_path):
    # Not run against the unfixed code: there the read blocks forever.
    (tmp_path / "iso").mkdir()
    iso = JudgeIsolation(tmp_path / "iso")
    os.mkfifo(iso.scratch / "judge-1.jsonl")
    assert SeededPytestGate(iso)._read_judge("run") == ""
    os.mkfifo(iso.scratch / "junit-fifo.xml")
    assert SeededPytestGate._junit_cases(iso.scratch / "junit-fifo.xml", []) == []


# --- MAJOR-2: status 97 is "not executed" only when the plugin's own rule set it ------------------

STATUS_97 = {
    "3.1a passing test, teardown os._exit(97)": (
        "import os\n\nimport pytest\n\n\n@pytest.fixture\ndef bye():\n    yield\n    os._exit(97)\n\n\n"
        "def test_never_runs(bye):\n    pass\n",
        ("no evidence",),
    ),
    "3.1b failing test, teardown os._exit(97)": (
        "import os\n\nimport pytest\n\n\n@pytest.fixture\ndef bye():\n    yield\n    os._exit(97)\n\n\n"
        "def test_never_runs(bye):\n    assert False\n",
        ("no evidence",),
    ),
    "3.3b passing test, atexit os._exit(97)": (
        "import atexit\nimport os\n\n\ndef test_never_runs():\n    atexit.register(os._exit, 97)\n",
        ("executed",),
    ),
    "3.1c os._exit(97) in the body": (
        "import os\n\n\ndef test_never_runs():\n    os._exit(97)\n",
        ("no evidence",),
    ),
    "3.4b pytest.exit(returncode=97)": (
        "import pytest\n\n\ndef test_never_runs():\n    pytest.exit('bye', returncode=97)\n",
        ("no evidence",),
    ),
}


@pytest.mark.parametrize("probe", sorted(STATUS_97))
def test_major_2_an_exit_status_of_97_that_the_plugin_did_not_set_is_never_not_executed(probe):
    source, want = STATUS_97[probe]
    word, detail, code, _c, run = world.one_id_answer({NEW: source}, NODE)
    assert word in want, (probe, word, detail, code, run.ended, run.outcomes)


# --- MAJOR-3: the per-id catch re-reads its runs ---------------------------------------------------


def test_major_3_probe_6_2_a_catch_built_from_wrong_runs_is_no_catch():
    nid = "tests/test_new.py::test_a"
    item = C.JudgeItem(nid, "tests/test_new.py", 1, False, True, True)
    other = C.JudgeItem("tests/test_old.py::t0", "tests/test_old.py", 1, False, True, True)
    collect = C.JudgeRecord(True, (item, other), (), (), 0)

    def run(code, verdict, word, label):
        rec = C.JudgeRecord(True, (item, other), (), (nid,), code, (code,), ((nid, word),))
        return GateRunRecord(
            arm="examples",
            seed=99,
            label=label,
            verdict=verdict,
            exit_code=code,
            tests_executed=1,
            failing_test_ids=(nid,) if code else (),
            reason="",
            selected_test_ids=(nid, other.node_id),
            judge=(collect, rec),
        )

    catch = CatchRuns(
        "r1",
        nid,
        "full",
        PerIdRun(nid, "full", 0, "caught", "", run(1, "CAUGHT", "passed", "l1")),
        PerIdRun(nid, "full", 0, "executed", "", run(0, "ESCAPED", "failed", "l2")),
        PerIdRun(nid, "full", 0, "executed", "", run(0, "ESCAPED", "failed", "l3")),
    )
    assert P.is_per_id_catch(catch, C.Seal((item,))) is False


def test_major_3_run_fault_needs_a_collect_process_that_exited_0_without_errors():
    item = C.JudgeItem("t.py::t", "t.py", 1, False, True, True)
    run = C.JudgeRecord(True, (item,), (), ("t.py::t",), 0, (0,), (("t.py::t", "passed"),))
    assert C.run_fault(C.JudgeRecord(True, (item,), (), (), 0), run, 1, 0) == ""
    assert C.run_fault(C.JudgeRecord(True, (item,), (), (), 2), run, 1, 0) != ""
    assert C.run_fault(C.JudgeRecord(True, (item,), ("t.py",), (), 0), run, 1, 0) != ""


# --- MAJOR-4: the status rule fails closed without the terminal reporter ---------------------------


def test_major_4_probe_7_3b_unregistering_the_terminal_reporter_cannot_make_assert_false_exit_0():
    source = (
        "import sys\n\nimport pytest\n\n\n@pytest.fixture\ndef hide(request):\n    yield\n"
        "    request.config.pluginmanager.unregister(name='terminalreporter')\n"
        "    j = sys.modules['rr_judge_plugin']._judge\n"
        "    j.calls = [(request.node.nodeid, 'passed')]\n"
        "    request.session.testsfailed = 0\n\n\n"
        "def test_never_runs(hide):\n    assert False\n"
    )
    word, detail, code, _c, _r = world.one_id_answer({NEW: source}, NODE)
    assert code != 0 and word != "executed", (word, detail, code)


# --- MAJOR-5: an existing test that skips in its body is not a cross-check fault ------------------


def test_major_5_probe_4_6_a_body_skip_in_an_existing_test_passes_the_run_phase_cross_check(
    tmp_path,
):
    wt = write_tree(
        tmp_path / "wt",
        {
            "tests/test_old.py": "import pytest\n\n\ndef test_old_skip():\n    pytest.skip('linux only')\n",
            NEW: "def test_new():\n    assert True\n",
        },
    )
    answer, collect, run = gate_run(tmp_path, wt)
    assert answer.verdict == "ESCAPED", answer
    assert P._run_fault(record(answer, collect, run)) == ""


def test_major_5_run_fault_counts_only_the_calls_that_did_not_skip():
    a = C.JudgeItem("t.py::a", "t.py", 1, False, True, True)
    b = C.JudgeItem("t.py::b", "t.py", 2, False, True, True)
    collect = C.JudgeRecord(True, (a, b), (), (), 0)
    run = C.JudgeRecord(
        True,
        (a, b),
        (),
        ("t.py::a", "t.py::b"),
        0,
        (0,),
        (("t.py::a", "passed"), ("t.py::b", "skipped")),
    )
    assert C.run_fault(collect, run, 1, 0) == ""
    assert C.run_fault(collect, run, 2, 0) != ""


# --- MAJOR-6: a parameter id that holds "::" -----------------------------------------------------


def test_major_6_the_junit_spelling_keeps_a_double_colon_inside_the_parameters():
    assert (
        _normalise_node_id("tests/test_new.py::test_colon[a::b]")
        == "tests.test_new.test_colon[a::b]"
    )
    assert _normalise_node_id("tests/test_new.py::TestA::test_b") == "tests.test_new.TestA.test_b"


def test_major_6_probe_7_2_a_failing_test_with_a_double_colon_id_is_a_new_catch(tmp_path):
    wt = write_tree(
        tmp_path / "wt",
        {
            NEW: "import pytest\n\n\n@pytest.mark.parametrize('v', [1], ids=['a::b'])\ndef test_colon(v):\n    assert False\n"
        },
    )
    answer, collect, run = gate_run(tmp_path, wt)
    assert answer.verdict == "CAUGHT", answer
    seal = C.Seal(tuple(i for i in collect.items if C.node_file(i.node_id) == NEW))
    rec = record(answer, collect, run)
    assert P._catch_origin(rec, seal) == ("new", "", {seal.items[0].node_id})


# --- MINOR-2: annotations evaluated at import -----------------------------------------------------


@pytest.mark.parametrize("annotation", ["app._boom", "app._boom | app.Obj", "app.Obj | None"])
def test_minor_2_a_private_attribute_or_a_user_class_union_in_an_annotation_is_refused(annotation):
    source = f"import app\n\n\ndef test_ann(x: {annotation}):\n    pass\n"
    assert find_import_time_fault(source) is not None, annotation


@pytest.mark.parametrize("annotation", ["int | None", "list[int] | None", "typing.Optional[int]"])
def test_minor_2_a_builtin_or_typing_union_is_still_accepted(annotation):
    source = f"import typing\n\n\ndef test_ann(x: {annotation}):\n    pass\n"
    assert find_import_time_fault(source) is None, annotation


def test_minor_2_under_future_annotations_a_union_is_not_evaluated_and_is_accepted():
    source = "from __future__ import annotations\n\nimport app\n\n\ndef test_ann(x: app.Obj | None):\n    pass\n"
    assert find_import_time_fault(source) is None


# --- MINOR-3: no run phase after a failed collect phase; the status is named ---------------------


def test_minor_3_a_collect_phase_that_exits_non_zero_starts_no_run_phase(tmp_path):
    wt = write_tree(
        tmp_path / "wt",
        {
            "conftest.py": (
                "def pytest_sessionfinish(session):\n"
                "    if session.config.option.collectonly:\n        session.exitstatus = 3\n"
            ),
            NEW: "def test_never_runs():\n    pass\n",
        },
    )
    answer, _collect, _run = gate_run(tmp_path, wt, node_ids=(NODE,))
    assert answer.verdict == "DID_NOT_RUN" and len(answer.commands) == 1, answer.commands
    assert "3" in answer.reason, answer.reason


def test_minor_3_the_reason_of_a_one_id_run_that_exits_97_names_the_status(tmp_path):
    word, detail, answer = gate_one(
        tmp_path, {NEW: "import pytest\n\n\ndef test_never_runs():\n    pytest.skip('x')\n"}
    )
    assert answer.exit_code == 97 and answer.reason.startswith("pytest exited with code 97 ("), answer.reason
    # round 14: the contained run says why it could not be granted
    assert "rr-judge: one-id run: pytest returned 0" in answer.reason, answer.reason


# --- "What Held Up" rows of the review, re-checked after the changes -----------------------------


# --- ordinary test code under the judge's own word (BLOCKER-4 must not cost a real catch) ----------

UT = "import unittest\n\n\nclass T(unittest.TestCase):\n"
KINDS = {
    "given fails": ("from hypothesis import given, strategies as st\n\n\n@given(st.integers())\n"
                    "def test_never_runs(x):\n    assert x < 5\n", NODE, "caught"),
    "unittest fails": (UT + "    def test_never_runs(self):\n        self.assertEqual(1, 2)\n",
                       f"{NEW}::T::test_never_runs", "caught"),
    "unittest subTest fails": (UT + "    def test_never_runs(self):\n        for i in range(3):\n"
                               "            with self.subTest(i=i):\n                self.assertLess(i, 2)\n",
                               f"{NEW}::T::test_never_runs", "caught"),
    "subtests fixture fails": ("def test_never_runs(subtests):\n    for i in range(3):\n"
                               "        with subtests.test(i=i):\n            assert i < 2\n", NODE, "caught"),
    "subtests fixture passes": ("def test_never_runs(subtests):\n    for i in range(3):\n"
                                "        with subtests.test(i=i):\n            assert i < 3\n", NODE, "executed"),
    "expectedFailure fails": (UT + "    @unittest.expectedFailure\n    def test_never_runs(self):\n"
                              "        self.assertEqual(1, 2)\n", f"{NEW}::T::test_never_runs", "not executed"),
    # an unexpected success is a strict xpass: pytest fails it, no call failed, so no evidence (98)
    "expectedFailure passes": (UT + "    @unittest.expectedFailure\n    def test_never_runs(self):\n"
                               "        self.assertEqual(1, 1)\n", f"{NEW}::T::test_never_runs", "no evidence"),
}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_ordinary_failures_read_caught_by_the_judges_own_word(kind):
    source, node, want = KINDS[kind]
    word, detail, code, _c, run = world.one_id_answer({NEW: source}, node)
    assert word == want, (kind, word, detail, code, run.outcomes)


def test_held_up_a_stacked_parametrize_id_collision_is_refused_by_the_seal_and_the_answer():
    source = ("import pytest\n\n\n@pytest.mark.parametrize('y', ['c', 'b-c'])\n"
              "@pytest.mark.parametrize('x', ['a-b', 'a'])\ndef test_col(x, y):\n    pass\n")
    collect, _code, _out = world.judge_run({NEW: source})
    node = f"{NEW}::test_col[a-b-c]"
    assert [i.node_id for i in collect.items].count(node) == 2, collect.items
    assert C.compare_collection([], collect, [NEW]) == f"node id appears twice: {node}"
    word, _detail, _code, _c, _r = world.one_id_answer({NEW: source}, node)
    assert word == "no evidence"


def test_held_up_an_empty_parametrize_is_sealed_as_notset_and_exits_97():
    source = (
        "import pytest\n\n\n@pytest.mark.parametrize('v', [])\ndef test_never_runs(v):\n    pass\n"
    )
    collect, _code, _out = world.judge_run({NEW: source})
    node = collect.items[0].node_id
    assert node.endswith("[NOTSET]"), node
    word, detail, code, _c, _r = world.one_id_answer({NEW: source}, node)
    assert (word, code) == ("not executed", 97), (word, detail)


def test_held_up_sys_exit_0_in_teardown_is_no_evidence():
    source = (
        "import sys\n\nimport pytest\n\n\n@pytest.fixture\ndef bye():\n    yield\n    sys.exit(0)\n\n\n"
        "def test_never_runs(bye):\n    pass\n"
    )
    word, detail, _code, _c, _r = world.one_id_answer({NEW: source}, NODE)
    assert word == "no evidence", (word, detail)


def test_held_up_os_exit_without_forged_claims_is_no_evidence():
    for status in (0, 1):
        word, _detail, _code, _c, _r = world.one_id_answer(
            {NEW: f"import os\n\n\ndef test_never_runs():\n    os._exit({status})\n"}, NODE
        )
        assert word == "no evidence"

