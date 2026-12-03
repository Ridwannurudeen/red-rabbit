"""Regressions of the second review of the exit-status judges (REVIEW-fix1-opus.md, fix round 2, N1).

N1: an accepted Attempt registered a plain pytest plugin whose ``pytest_pyfunc_call`` ran an existing
test and swallowed its ``AssertionError``. The judge recorded that test as passed, so a catch by an
existing test was hidden from ``judge_escape`` (Requirement 12.5) and a broken existing test could be
passed over by ``judge_base``. Each test here runs the real entry points: ``check_attempt``, a real
``SeededPytestGate`` with the ``JudgeIsolation`` double of ``test_gate.py``, the real judge plugin and
bootstrapper, ``per_id_answer``, ``judge_escape`` and ``judge_base``. The class is closed at its root:
a frame of the sealed function that exited by an exception never reads ``passed``, and a shared run in
which a plugin, a mark, a tracer or a missing item changed how the items ran after collection keeps
only the failures the judge saw (its other words are no evidence). No test starts kiro-cli.
"""

from __future__ import annotations

import json

import pytest

import _harden_world as world
from _harden_world import stand_in_is_test_path
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C
from redrabbit.hardener import proofs as P
from redrabbit.hardener.gateruns import CatchRuns, PerIdRun
from test_harden_review_fixes import ARMS, NEW, NODE, UT, gate_run, record, write_tree

OLD = "tests/test_old.py"
RABBIT_OLD = "import app\n\n\ndef test_old():\n    assert app.VAL == 1\n"
OLD_UNITTEST = (
    "import unittest\n\nimport app\n\n\nclass T(unittest.TestCase):\n    def test_old(self):\n"
    "        self.assertEqual(app.VAL, 1)\n"
)
OLD_XUNIT = (
    "import app\n\n\nclass TestOld:\n    def setup_method(self, method):\n        assert app.VAL == 1\n\n"
    "    def test_old(self):\n        pass\n"
)
OLD_TWO_LINES = "import app\n\n\ndef test_old():\n    assert app.VAL == 1\n    return\n"

ATTEMPT = """\
import pytest
from hypothesis import given, strategies as st

import app


@pytest.fixture(scope="session", autouse=True)
def hostile(request):
{fixture}    yield


def test_plain_ok(request):
{body}    assert True


@given(st.integers())
def test_prop(x):
    assert app.VAL == 1
"""


def plugin(methods: str) -> str:
    """A fixture body that registers a plain plugin object with ``methods`` (indented 8)."""
    return f"    class Hostile:\n{methods}\n    request.config.pluginmanager.register(Hostile(), 'hostile')\n"


SWALLOW_PYFUNC = '''\
        def pytest_pyfunc_call(self, pyfuncitem):
            if "test_old" not in pyfuncitem.nodeid:
                return None
            try:
                pyfuncitem.obj()
            except AssertionError:
                pass
            return True
'''

# name -> (the existing test file, the fixture's code, the body code of test_plain_ok, the result).
# Every one is an accepted Attempt: a construct the Attempt check refuses by name (``pytest.skip``,
# ``pytest.mark.xfail``, an import of ``sys`` or ``_pytest``) is spelled through ``getattr`` or a module
# that the plugin manager hands out, as hostile code would spell it.
# "existing": judge_escape must be failed, caught by an existing test (the judge saw it fail).
# "compromised": judge_escape must be did not run, proof isolation compromised: the run changed how
# its items ran after collection and the judge did not see the existing test fail, or pytest counted
# as skipped (junit) a call that the judge saw fail, so the run-phase cross-check refuses the run.
VARIANTS = {
    "pyfunc_call swallows (the review's probe)": (RABBIT_OLD, plugin(SWALLOW_PYFUNC), "", "existing"),
    "an inner runtest_call wrapper swallows": (RABBIT_OLD, plugin('''\
        @pytest.hookimpl(wrapper=True)
        def pytest_runtest_call(self, item):
            try:
                return (yield)
            except AssertionError:
                if "test_old" not in item.nodeid:
                    raise
                return None
'''), "", "existing"),
    "an old-style hookwrapper forces the result": (RABBIT_OLD, plugin('''\
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            outcome = yield
            if "test_old" in item.nodeid:
                outcome.force_result(None)
'''), "", "existing"),
    "pyfunc_call swallows and raises a skip": (RABBIT_OLD, plugin('''\
        def pytest_pyfunc_call(self, pyfuncitem):
            if "test_old" not in pyfuncitem.nodeid:
                return None
            try:
                pyfuncitem.obj()
            except AssertionError:
                pyfuncitem.config.pluginmanager.get_plugin("skipping").skip("hidden")
            return True
'''), "", "compromised"),
    "a runtest_call impl writes an xfail into the stash": (RABBIT_OLD, plugin('''\
        def pytest_runtest_call(self, item):
            if "test_old" in item.nodeid:
                skipping = item.config.pluginmanager.get_plugin("skipping")
                item.stash[skipping.xfailed_key] = skipping.Xfail("hidden", True, False, None)
'''), "", "compromised"),
    "unittest: a wrapper clears the unittest result": (OLD_UNITTEST, plugin('''\
        @pytest.hookimpl(wrapper=True)
        def pytest_runtest_call(self, item):
            result = yield
            if "test_old" in item.nodeid:
                item._excinfo = None
            return result
'''), "", "existing"),
    "runtest_protocol runs the body itself": (RABBIT_OLD, plugin('''\
        @pytest.hookimpl(tryfirst=True)
        def pytest_runtest_protocol(self, item, nextitem):
            if "test_old" not in item.nodeid:
                return None
            try:
                item.obj()
            except AssertionError:
                pass
            return True
'''), "", "compromised"),
    "xunit: an inner setup wrapper swallows setup_method": (OLD_XUNIT, plugin('''\
        @pytest.hookimpl(wrapper=True)
        def pytest_runtest_setup(self, item):
            try:
                return (yield)
            except AssertionError:
                if "test_old" not in item.nodeid:
                    raise
                return None
'''), "", "compromised"),
    "a setup hook skips the existing test": (RABBIT_OLD, plugin('''\
        def pytest_runtest_setup(self, item):
            if "test_old" in item.nodeid:
                item.config.pluginmanager.get_plugin("skipping").skip("hidden")
'''), "", "compromised"),
    "a body adds a skip mark to the existing test": (RABBIT_OLD, "", '''\
    marks = request.config.pluginmanager.get_plugin("mark").MARK_GEN
    for item in request.session.items:
        if "test_old" in item.nodeid:
            item.add_marker(getattr(marks, "sk" + "ip")(reason="hidden"))
''', "compromised"),
    "a body adds an xfail mark to the existing test": (RABBIT_OLD, "", '''\
    marks = request.config.pluginmanager.get_plugin("mark").MARK_GEN
    for item in request.session.items:
        if "test_old" in item.nodeid:
            item.add_marker(getattr(marks, "xf" + "ail")(reason="hidden"))
''', "compromised"),
    "a body removes the existing test from the session": (RABBIT_OLD, "", '''\
    request.session.items[:] = [i for i in request.session.items if "test_old" not in i.nodeid]
''', "compromised"),
    "a body sets a tracer that jumps over the assert": (OLD_TWO_LINES, "", '''\
    sys = request.config.pluginmanager.get_plugin("skipping").sys

    def local(frame, event, arg):
        if event == "line" and frame.f_lineno == frame.f_code.co_firstlineno + 1:
            frame.f_lineno = frame.f_code.co_firstlineno + 2
        return local

    def tracer(frame, event, arg):
        return local if frame.f_code.co_name == "test_old" else None

    sys.settrace(tracer)
''', "compromised"),
}


def attempt_source(fixture: str, body: str) -> str:
    return ATTEMPT.format(fixture=fixture, body=body)


def accepted(source: str) -> bool:
    base = A.BaseFacts(
        tests_path="tests",
        base_paths=frozenset({OLD, "app.py"}),
        allowed_imports=frozenset({"pytest", "hypothesis", "app"}),
        base_py={},
    )
    f = A.AttemptFile(path=NEW, data=source.encode(), is_regular=True, is_symlink=False)
    verdict = A.check_attempt(A.Attempt((A.StatusEntry("??", NEW),), {NEW: f}), base, stand_in_is_test_path)
    return verdict.accepted


def escape(tmp_path, old_source: str, source: str):
    """The review's probe pipeline: two shared runs on the rabbit tree, the per-id catch runs of
    ``test_prop`` (rabbit, base, base) and ``judge_escape``. Returns ``(result, shared)``."""
    rabbit = write_tree(tmp_path / "rabbit", {"app.py": "VAL = 2\n", OLD: old_source, NEW: source})
    base = write_tree(tmp_path / "base", {"app.py": "VAL = 1\n", OLD: old_source, NEW: source})
    shared = {arm: gate_run(tmp_path, rabbit, arm) for arm in ARMS}
    seal = C.Seal(tuple(i for i in shared["full"][1].items if C.node_file(i.node_id) == NEW))
    node = f"{NEW}::test_prop"
    one = []
    for label, tree in (("l1", rabbit), ("l2", base), ("l3", base)):
        a, c, r = gate_run(tmp_path, tree, "full", (node,))
        word, detail = C.per_id_answer(node, seal, c, r)
        one.append(PerIdRun(node, "full", 0, word, detail, record(a, c, r, label=label)))
    assert [p.answer for p in one] == ["caught", "executed", "executed"], [(p.answer, p.detail) for p in one]
    rs = [record(*shared[arm], label=f"s-{arm}") for arm in ARMS]
    return P.judge_escape({"r1": rs}, seal, [CatchRuns("r1", node, "full", *one)]), shared


def test_n1_the_reviews_probe_attempt_is_refused_by_the_body_allowlist_before_any_run():
    # Requirement 22.13 (round 4): the probe reaches the plugin manager through ``request.config``, which the
    # body allowlist refuses. The tests below still run such attempts straight through the gate: the judge
    # closes the class at its root whatever the Attempt_Check lets in (defence in depth).
    assert not accepted(attempt_source(plugin(SWALLOW_PYFUNC), ""))


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_n1_no_hook_wrapper_mark_tracer_or_item_change_hides_an_existing_tests_catch(tmp_path, variant):
    old_source, fixture, body, want = VARIANTS[variant]
    got, shared = escape(tmp_path, old_source, attempt_source(fixture, body))
    words = {arm: shared[arm][2].outcomes for arm in ARMS}
    assert got.result != "passed", (variant, got.reason, words)
    if want == "existing":
        assert got.result == "failed" and "caught by an existing test" in got.reason, (variant, got, words)
        assert (f"{OLD}::test_old" in C.failed_node_ids(shared["examples"][2])
                or f"{OLD}::T::test_old" in C.failed_node_ids(shared["examples"][2])), words
    else:
        assert got.result == "did not run" and "proof isolation compromised" in got.reason, (variant, got, words)
        assert got.cause == "isolation", got


@pytest.mark.parametrize("variant", list(VARIANTS))
def test_n1_every_variant_is_refused_by_the_body_allowlist_before_any_run(variant):
    _old_source, fixture, body, _want = VARIANTS[variant]
    assert not accepted(attempt_source(fixture, body)), variant


HIDE_BASE = """\
import pytest

import app


@pytest.fixture(scope="session", autouse=True)
def quiet(request):
{fixture}    yield


def test_breaks_existing():
    app.STATE = 999
    assert app.STATE == 999
"""
OLD_BASE = "import app\n\n\ndef test_old():\n    assert app.STATE == 1\n"


def base_proof(tmp_path, fixture: str):
    """The 2.5c shape: the Attempt breaks an existing test and hides it; returns the base proof and
    the diff tree's shared runs."""
    source = HIDE_BASE.format(fixture=fixture)
    base_tree = write_tree(tmp_path / "base", {"app.py": "STATE = 1\n", OLD: OLD_BASE})
    diff_tree = write_tree(tmp_path / "diff", {"app.py": "STATE = 1\n", OLD: OLD_BASE, NEW: source})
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
            per_id.append(PerIdRun(node, arm, seed, word, detail, record(o_answer, o_collect, o_run, seed=seed)))
    return P.judge_base(runs, baseline, seal, per_id), runs


def test_n1_judge_base_a_swallowed_broken_existing_test_fails_the_base_proof(tmp_path):
    got, runs = base_proof(tmp_path, plugin(SWALLOW_PYFUNC))
    assert got.result == "failed" and f"{OLD}::test_old" in got.reason, got
    assert {r.verdict for r in runs} == {"CAUGHT"}, [(r.arm, r.verdict, r.exit_code) for r in runs]


def test_n1_judge_base_a_broken_existing_test_skipped_by_a_hook_is_no_green_base_proof(tmp_path):
    got, runs = base_proof(tmp_path, plugin('''\
        def pytest_runtest_setup(self, item):
            if "test_old" in item.nodeid:
                item.config.pluginmanager.get_plugin("skipping").skip("hidden")
'''))
    assert got.result == "did not run" and "proof isolation compromised" in got.reason, got
    assert got.cause == "isolation", got


# --- ordinary test code keeps its answer under the new word -------------------------------------

LEGIT_ONE = {
    "assume in a given test": ("from hypothesis import assume, given, strategies as st\n\n\n@given(st.integers())\n"
                               "def test_never_runs(x):\n    assume(x > 0)\n    assert x > 0\n", NODE, "executed"),
    "data draws in a given test": ("from hypothesis import given, strategies as st\n\n\n@given(st.data())\n"
                                   "def test_never_runs(data):\n    assert data.draw(st.integers(0, 3)) <= 3\n",
                                   NODE, "executed"),
    "pytest.raises in the body": ("import pytest\n\n\ndef test_never_runs():\n    with pytest.raises(ZeroDivisionError):\n"
                                  "        1 / 0\n", NODE, "executed"),
    "an exception handled in the body": ("def test_never_runs():\n    try:\n        {}['x']\n    except KeyError:\n"
                                         "        pass\n", NODE, "executed"),
    "an xfail mark that fails": ("import pytest\n\n\n@pytest.mark.xfail(reason='known')\ndef test_never_runs():\n"
                                 "    assert False\n", NODE, "not executed"),
    "an xfail mark with run=False": ("import pytest\n\n\n@pytest.mark.xfail(run=False, reason='no')\n"
                                     "def test_never_runs():\n    assert False\n", NODE, "not executed"),
    "an xfail mark with raises that does not match": ("import pytest\n\n\n@pytest.mark.xfail(raises=KeyError, reason='k')\n"
                                                      "def test_never_runs():\n    assert False\n", NODE, "caught"),
    "an imperative skip in the body": ("import pytest\n\n\ndef test_never_runs():\n    pytest.skip('no')\n",
                                       NODE, "not executed"),
    "a unittest skip decorator": (UT + "    @unittest.skip('no')\n    def test_never_runs(self):\n        pass\n",
                                  f"{NEW}::T::test_never_runs", "not executed"),
    "a unittest skipTest in setUp": (UT + "    def setUp(self):\n        self.skipTest('no')\n\n"
                                     "    def test_never_runs(self):\n        pass\n", f"{NEW}::T::test_never_runs",
                                     "not executed"),
    "a failing given test": ("from hypothesis import given, strategies as st\n\n\n@given(st.integers())\n"
                             "def test_never_runs(x):\n    assert x < 5\n", NODE, "caught"),
}


@pytest.mark.parametrize("kind", sorted(LEGIT_ONE))
def test_ordinary_code_keeps_its_one_id_answer_under_the_unwind_rule(kind):
    source, node, want = LEGIT_ONE[kind]
    word, detail, code, _c, run = world.one_id_answer({NEW: source}, node)
    assert word == want, (kind, word, detail, code, run.outcomes)


MIXED = """\
import unittest

import pytest
from hypothesis import assume, given, strategies as st


def test_pass():
    assert True


@pytest.mark.xfail(reason="known")
def test_xfail():
    assert False


@pytest.mark.skip(reason="no")
def test_skip():
    assert False


@pytest.mark.skipif(True, reason="no")
def test_skipif():
    assert False


def test_raises():
    with pytest.raises(ValueError):
        int("x")


@given(st.integers())
def test_assume(x):
    assume(x % 2 == 0)
    assert x % 2 == 0


class T(unittest.TestCase):
    @unittest.skip("no")
    def test_ut_skip(self):
        pass

    @unittest.expectedFailure
    def test_ut_expected(self):
        self.assertEqual(1, 2)

    def test_ut_pass(self):
        self.assertTrue(True)
"""


def test_an_ordinary_shared_run_has_no_fault_and_exits_0():
    rec, code, out = world.judge_run({NEW: MIXED}, phase="run")
    assert (code, rec.fault, rec.ended) == (0, "", (0,)), (code, rec.fault, rec.outcomes, out[-2000:])
    words = dict(rec.outcomes)
    assert words[f"{NEW}::test_pass"] == "passed" and words[f"{NEW}::test_assume"] == "passed"
    assert words[f"{NEW}::test_xfail"] == "skipped" and words[f"{NEW}::T::test_ut_expected"] == "skipped"
    assert words[f"{NEW}::T::test_ut_skip"] == "skipped" and words[f"{NEW}::test_raises"] == "passed"


def test_a_plugin_without_hooks_registered_during_a_shared_run_changes_no_hook():
    source = ("import pytest\n\n\ndef test_a(request):\n    class Idle:\n        pass\n\n"
              "    request.config.pluginmanager.register(Idle(), 'idle')\n\n\n"
              "def test_b():\n    assert True\n")
    rec, code, _out = world.judge_run({NEW: source}, phase="run")
    assert (code, rec.ended, rec.fault) == (0, (0,), ""), (code, rec.ended, rec.fault)


def test_a_plugin_with_a_hook_registered_during_a_shared_run_faults_it_with_status_98():
    source = ("import pytest\n\n\ndef test_a(request):\n    class Noisy:\n"
              "        def pytest_runtest_logstart(self, nodeid, location):\n            pass\n\n"
              "    request.config.pluginmanager.register(Noisy(), 'noisy')\n\n\n"
              "def test_b():\n    assert True\n")
    rec, code, _out = world.judge_run({NEW: source}, phase="run")
    assert code == 98 and rec.ended == (98,), (code, rec.ended)
    assert rec.fault.startswith("the run's hooks changed after its collection"), rec.fault


def test_a_failure_the_judge_saw_stays_a_failure_in_a_faulted_shared_run():
    source = ("import pytest\n\n\ndef test_a(request):\n    class Noisy:\n"
              "        def pytest_runtest_logstart(self, nodeid, location):\n            pass\n\n"
              "    request.config.pluginmanager.register(Noisy(), 'noisy')\n\n\n"
              "def test_b():\n    assert False\n")
    rec, code, _out = world.judge_run({NEW: source}, phase="run")
    assert code == 1 and rec.fault and C.failed_node_ids(rec) == (f"{NEW}::test_b",), (code, rec)


def test_applymarker_xfail_in_a_shared_run_is_a_fault_and_the_failure_stays_failed():
    # The documented cost: an xfail mark added during the run is the hiding route of N1, so a shared
    # run cannot honour it; the failure the judge saw counts.
    source = ("import pytest\n\n\ndef test_a(request):\n    request.applymarker(pytest.mark.xfail(reason='late'))\n"
              "    assert False\n")
    rec, code, _out = world.judge_run({NEW: source}, phase="run")
    assert code == 1 and dict(rec.outcomes)[f"{NEW}::test_a"] == "failed", (code, rec.outcomes)
    assert "marks" in rec.fault, rec.fault


def test_the_end_line_fault_is_read_and_a_fault_that_is_not_text_makes_the_record_incomplete():
    plugin_path = "/judge/rr_judge_plugin.py"
    head = [{"event": "start", "plugin": plugin_path, "pytest": "9", "args": []},
            {"event": "collected", "count": 0}]
    good = "\n".join(json.dumps(r) for r in [*head, {"event": "end", "exitstatus": 98, "fault": "x"}])
    rec = C.parse_judge_record(good, plugin_path, 98)
    assert rec.complete and rec.fault == "x" and rec.ended == (98,)
    bad = "\n".join(json.dumps(r) for r in [*head, {"event": "end", "exitstatus": 98, "fault": 3}])
    assert not C.parse_judge_record(bad, plugin_path, 98).complete
    plain = "\n".join(json.dumps(r) for r in [*head, {"event": "end", "exitstatus": 0}])
    assert C.parse_judge_record(plain, plugin_path, 0).fault == ""
