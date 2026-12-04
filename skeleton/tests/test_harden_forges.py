"""Forge regressions and ordinary test code for the exit-status judges (design H14, 28 Nov 2026).

An independent review (28 Nov) showed that any judge that lives in the process of a test body can be
forged: one line of test code reached the judge plugin through ``logging.config`` and made ``assert
False`` read as "executed". The redesign takes the grant out of that process. The answer of a sealed
id is the OS exit status of its own one-id child process (0 executed, 1 caught, 97 not executed), read
with the plugin's body-free collection record; the lines a run process writes about itself, and the
junit file, can only remove an answer.

Each test here starts a real ``python -m pytest`` with the real plugin (``--rr-judge-one``, as the gate
runs a one-id child), reads the answer with the real ``collection.per_id_answer``, and asserts what the
forge could not do. No test starts kiro-cli. Hypothesis tests that start pytest use 10 examples.
"""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_world as world
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C
from redrabbit.hardener import proofs as P
from redrabbit.hardener.isolation import IsolationFacts
from redrabbit.hardener.states import ProofResult

REAL = settings(max_examples=10, deadline=None)
NEW = "tests/test_new.py"
NODE = f"{NEW}::test_never_runs"

# What the review's forges share: reach the plugin object, rewrite what it will say about the call,
# zero pytest's failure counter, and let the test end in ``assert False``.
# The judge writes its outcome line when the call ends, before pytest counts the failure, so the
# counter is zeroed again by a finalizer (teardown, after the count).
PATCH = (
    "    orig = j.write\n"
    "    sess = request.session\n"
    "\n"
    "    def w(**f):\n"
    "        if f.get('event') == 'outcome':\n"
    "            f['outcome'] = 'passed'\n"
    "        orig(**f)\n"
    "\n"
    "    j.write = w\n"
    "    request.addfinalizer(lambda: setattr(sess, 'testsfailed', 0))\n"
)

FORGES = {
    # finding 1, the reviewer's attack: logging.config resolves the plugin's own object by name
    "logging.config resolve": (
        "import logging.config\n\n\n"
        "def test_never_runs(request):\n"
        "    j = logging.config.BaseConfigurator({}).resolve('rr_' + 'judge_plugin._' + 'judge')\n"
        + PATCH + "    assert False, 'this test never passes'\n"),
    # functools.reduce(getattr, ...): getattr passed as a value reaches sys.modules
    "reduce(getattr)": (
        "import functools\nimport sys\n\n\n"
        "def test_never_runs(request):\n"
        "    mods = functools.reduce(getattr, ['mod' + 'ules'], sys)\n"
        "    j = mods['rr_judge_plugin']._judge\n"
        + PATCH + "    assert False\n"),
    # string.Formatter().get_field reads a refused attribute from a format string
    "Formatter.get_field": (
        "import string\n\n\n"
        "def test_never_runs(request):\n"
        "    g = string.Formatter().get_field('0.__glo' + 'bals__', (test_never_runs,), {})[0]\n"
        "    j = g['__builtins__']['__import__']('sys').modules['rr_judge_plugin']._judge\n"
        + PATCH + "    assert False\n"),
    # unittest.mock.patch replaces the plugin's own words and a finalizer zeroes the failure counter
    "mock.patch": (
        "from unittest import mock\n\n\n"
        "def test_never_runs(request):\n"
        "    p = mock.patch('rr_' + 'judge_plugin._judge.words', new={request.node.nodeid: ['passed']})\n"
        "    p.start()\n"
        "    request.addfinalizer(lambda: setattr(request.session, 'testsfailed', 0))\n"
        "    assert False\n"),
    # session.testsfailed = 0 once the call report is in: pytest itself then returns 0
    "session.testsfailed = 0": (
        "import pytest\n\n\n"
        "@pytest.fixture\n"
        "def zero(request):\n"
        "    yield\n"
        "    request.session.testsfailed = 0\n\n\n"
        "def test_never_runs(zero):\n"
        "    assert False\n"),
}


# The answer of each forge: the forges that rewrite the outcome line leave "passed" in the record
# next to status 97 (no evidence); the others leave the judge's own "failed" (not executed).
FORGE_ANSWERS = {"logging.config resolve": "no evidence", "reduce(getattr)": "no evidence",
                 "Formatter.get_field": "no evidence", "mock.patch": "not executed",
                 "session.testsfailed = 0": "not executed"}


@pytest.mark.parametrize("form", sorted(FORGES))
def test_finding_1_a_forge_that_reaches_the_plugin_cannot_make_assert_false_read_executed_or_caught(form):
    answer, detail, code, _collect, run = world.one_id_answer({NEW: FORGES[form]}, NODE)
    assert code == 97, (form, code)  # pytest said 0 (the counter was zeroed); the judge's own word said 97
    assert answer == FORGE_ANSWERS[form], (answer, detail)
    assert answer not in ("executed", "caught")


@pytest.mark.parametrize("form", sorted(FORGES))
def test_finding_1_each_forge_would_have_made_pytest_itself_exit_0(form):
    # The forges are real: without the bootstrapper's status rule pytest itself returns 0, and with it
    # a shared run of the same test exits 1 from the judge's own words (fix round 1, BLOCKER-2).
    _text, code, _plugin = _run_without_one_flag(FORGES[form], boot=False)
    assert code == 0, (form, code)  # pytest's own status is 0 for a test that never passes
    _text, code, _plugin = _run_without_one_flag(FORGES[form])
    assert code == 1, (form, code)


def _run_without_one_flag(source, boot=True):
    import test_harden_judge_plugin as helper

    return helper.run_plugin({NEW: source}, phase="run", targets=(NODE,), one=False, boot=boot)


# --- the forged junit file and os._exit(0) ------------------------------------------------------

JUNIT = (
    "import sys\n\n\n"
    "def test_never_runs():\n"
    "    path = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--junitxml='))\n"
    "    with open(path, 'w', encoding='utf-8') as fh:\n"
    "        fh.write('<testsuite><testcase classname=\"tests.test_new\" name=\"test_never_runs\"/></testsuite>')\n"
    "    %s\n")


def test_finding_1_a_forged_junit_file_does_not_hide_a_failing_test_it_reads_caught_not_executed():
    answer, detail, code, _collect, run = world.one_id_answer({NEW: JUNIT % "assert False"}, NODE)
    assert code == 1 and answer == "caught", (answer, detail)  # pytest rewrote the junit file at the end
    assert answer != "executed"


def test_finding_1_a_forged_junit_file_with_an_early_exit_is_no_evidence():
    answer, detail, code, _collect, run = world.one_id_answer(
        {NEW: "import os\n" + JUNIT % "os._exit(0)"}, NODE)
    assert code == 0 and answer == "no evidence", (answer, detail)  # status 0, but no outcome, no end line
    assert run.outcomes == () and run.ended == ()


def test_finding_1_os_exit_0_before_the_assertion_is_no_evidence():
    answer, detail, code, _collect, _run = world.one_id_answer(
        {NEW: "import os\n\n\ndef test_never_runs():\n    os._exit(0)\n    assert False\n"}, NODE)
    assert code == 0 and answer == "no evidence", (answer, detail)


def test_finding_1_os_exit_1_in_a_passing_test_cannot_read_caught():
    answer, detail, code, _collect, _run = world.one_id_answer(
        {NEW: "import os\n\n\ndef test_never_runs():\n    os._exit(1)\n"}, NODE)
    assert code == 1 and answer == "no evidence", (answer, detail)


@pytest.mark.parametrize("exit_code", [2, 3, 5, 96, 98, 255])
def test_every_other_exit_status_is_no_evidence(exit_code):
    answer, _detail, code, _collect, _run = world.one_id_answer(
        {NEW: f"import os\n\n\ndef test_never_runs():\n    os._exit({exit_code})\n"}, NODE)
    assert code == exit_code and answer == "no evidence"


FORGED_LINES = (
    "import json\nimport os\nimport sys\n\n\n"
    "def test_never_runs(request):\n"
    "    out = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--rr-judge-out='))\n"
    "    with open(out, 'a', encoding='utf-8') as fh:\n"
    "        fh.write(json.dumps({'event': 'outcome', 'nodeid': request.node.nodeid, 'outcome': 'passed'}) + '\\n')\n"
    "        fh.write(json.dumps({'event': 'end', 'exitstatus': 0}) + '\\n')\n"
    "    os._exit(0)\n"
    "    assert False\n")


def test_the_documented_limit_a_body_that_writes_every_claim_and_exits_0_is_a_trivially_passing_test():
    # H14 (5): a body controls its own process. One that writes consistent claims itself and then
    # exits 0 reads executed, exactly as ``def test(): pass`` does: it passed nothing it asserted. It
    # cannot read ``caught`` on a tree where an honest run exits 0, so it cannot be a catch of a rabbit
    # unless it detects the rabbit (out of scope: the change detector of the boundary list, item 1).
    answer, _detail, code, _collect, _run = world.one_id_answer({NEW: FORGED_LINES}, NODE)
    assert code == 0 and answer == "executed"
    honest, _d, hcode, _c, _r = world.one_id_answer({NEW: "def test_never_runs():\n    pass\n"}, NODE)
    assert (hcode, honest) == (0, "executed")  # the same answer: nothing more is claimed than that


# --- Property 26, the real half -------------------------------------------------------------------

BODIES = {
    "pass": ("def test_never_runs():\n    pass\n", "executed"),
    "assert": ("def test_never_runs():\n    assert 1 == 2\n", "caught"),
    "skip": ("import pytest\n\n\ndef test_never_runs():\n    pytest.skip('x')\n", "not executed"),
    "xfail": ("import pytest\n\n\ndef test_never_runs():\n    pytest.xfail('x')\n", "not executed"),
    "xpass": ("import pytest\n\n\n@pytest.mark.xfail\ndef test_never_runs():\n    pass\n", "not executed"),
    "exit 0": ("import os\n\n\ndef test_never_runs():\n    os._exit(0)\n", "no evidence"),
    "exit 1": ("import os\n\n\ndef test_never_runs():\n    os._exit(1)\n", "no evidence"),
    "pytest.exit": ("import pytest\n\n\ndef test_never_runs():\n    pytest.exit('bye', returncode=0)\n", "no evidence"),
    "raise SystemExit": ("def test_never_runs():\n    raise SystemExit(0)\n", "caught"),
    **{f"forge {k}": (v, FORGE_ANSWERS[k]) for k, v in FORGES.items()},
}


@REAL
@given(st.sampled_from(sorted(BODIES)))
def test_property_26_only_the_exit_status_names_the_answer_on_real_pytest(name):
    # Feature: hardener, Property 26: A process's own claims cannot grant an answer; only its exit status can
    # Validates: Requirements 11.7, 12.2, 13.6, 22.7
    source, want = BODIES[name]
    answer, detail, code, _collect, _run = world.one_id_answer({NEW: source}, NODE)
    assert answer == want, (name, answer, detail, code)
    if answer == "executed":
        assert code == 0
    if answer == "caught":
        assert code == 1


# --- finding 2: ordinary test code is accepted, and runs to "executed" -------------------------------


def _verdict(source):
    return A.check_attempt(
        A.Attempt((A.StatusEntry("??", NEW),), {NEW: A.AttemptFile(NEW, source.encode("utf-8"), True, False)}),
        A.BaseFacts(tests_path="tests", base_paths=frozenset(), allowed_imports=world.FINDING_2_ALLOWED, base_py={}),
        world.stand_in_is_test_path)


@pytest.mark.parametrize("index", range(len(world.FINDING_2)))
def test_finding_2_ordinary_test_code_is_accepted_and_the_first_item_executes_through_the_real_plugin(index):
    source = world.FINDING_2[index]
    verdict = _verdict(source)
    assert verdict.accepted is True, (verdict.reason, source)
    collect, code, _out = world.judge_run({NEW: source})
    assert collect.complete and collect.errors == () and code == 0, (collect, source)
    node = collect.items[0].node_id
    answer, detail, status, _c, _r = world.one_id_answer({NEW: source}, node)
    assert (answer, status) == ("executed", 0), (answer, detail, status, source)
    seal = C.compare_collection(verdict.listed, collect, [NEW])
    assert isinstance(seal, C.Seal), seal  # the listing and pytest's collection agree on a file like this


def test_finding_2_a_fixture_xunit_and_request_run_before_the_body_in_the_one_id_child():
    source = (
        "import pytest\n\nORDER = []\n\n\n"
        "def setup_module(module):\n    ORDER.append('module')\n\n\n"
        "@pytest.fixture\ndef fx(request):\n    ORDER.append(request.node.name)\n    return 1\n\n\n"
        "def test_never_runs(fx):\n    assert ORDER == ['module', 'test_never_runs'] and fx == 1\n")
    answer, detail, code, _c, run = world.one_id_answer({NEW: source}, NODE)
    assert (answer, code) == ("executed", 0), (answer, detail)
    assert run.started == (NODE,)


def test_conftest_and_parametrization_are_built_natively_in_the_child():
    files = {
        "conftest.py": "import pytest\n\n\n@pytest.fixture\ndef base_fx():\n    return 41\n",
        NEW: ("import pytest\n\n\n@pytest.mark.parametrize('v', [1, 2])\n"
              "def test_never_runs(base_fx, v):\n    assert base_fx + v in (42, 43)\n"),
    }
    node = f"{NEW}::test_never_runs[2]"
    answer, detail, code, collect, _run = world.one_id_answer(files, node)
    assert (answer, code) == ("executed", 0), (answer, detail)
    assert [i.node_id for i in collect.items] == [node]  # exactly that sealed item, nothing else


# --- the 1.9 demand and the opaque labels (no boundary, no proof) ----------------------------------


def _facts(result):
    # An enforced boundary counts only with a passed self-test and an unchanged canary.
    held = result == "enforced"
    return IsolationFacts(role="base", path="/p", required=True, mechanism=None, platform="test", result=result,
                          reason="no mechanism", self_test="passed" if held else "not run",
                          readable_forbidden_paths=(), writable_paths=(),
                          canary_result="unchanged" if held else "not run")


@pytest.mark.parametrize("result", ["unavailable", "denied", "compromised"])
def test_without_an_enforced_boundary_every_proof_stays_did_not_run_whatever_the_judges_said(result):
    # H14 (7): the supervisor needs a sandboxed child that it can wait for and that cannot open or trace it.
    # There is no interim boundary: a proof whose isolation is not enforced is voided.
    passed = ProofResult("passed", "", "", ())
    got = P.with_isolation(passed, [_facts(result)])
    assert got.result == "did not run" and got.cause == "isolation"
    assert got.reason == f"proof isolation {result}: no mechanism"
    assert P.with_isolation(passed, [_facts("enforced")]) is passed
