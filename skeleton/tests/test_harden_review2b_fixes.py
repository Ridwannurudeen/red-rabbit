"""Regressions of fix round 2b: an existing test is never judged in an interpreter that ran Attempt code.

The state route: an accepted Attempt whose test leaves state behind (a module global, a class
attribute, a ``sys.modules`` entry, an environment variable, a file in the working folder, the working
folder itself, a session fixture) made an existing test that catches the rabbit pass in both shared
runs, and ``judge_escape`` returned ``passed``. No hook, mark, tracer or item changed, so the fault
rule of fix round 2 could not see it. The fix reads whether an existing test catches the rabbit from
the existing-test runs: the rabbit tree without the New_Test_Files, in its own tree, scratch and
process, in which no Attempt code ever ran (``proofs._existing_judgement``). Each vector runs the real
entry points: ``check_attempt``, a real ``SeededPytestGate`` with the ``JudgeIsolation`` double, the
real judge plugin and bootstrapper, ``per_id_answer`` and ``judge_escape``. No test starts kiro-cli.
"""

from __future__ import annotations

import dataclasses

import pytest

from redrabbit.hardener import collection as C
from redrabbit.hardener import proofs as P
from redrabbit.hardener.gateruns import CatchRuns, PerIdRun
from test_harden_properties import (
    BASE_ITEMS, NEWF, SEAL3, all_per_id, baseline_runs, catch_runs, existing_pair, pair, sealed_run, six_runs,
)
import test_harden_review2_fixes as R2
from test_harden_review2_fixes import OLD, accepted
from test_harden_review_fixes import ARMS, NEW, gate_run, record, write_tree

ATTEMPT = """\
import pytest
from hypothesis import given, strategies as st

import app
{prelude}

def test_plain_ok():
    assert True


@given(st.integers())
def test_prop(x):
    assert app.VAL == 1


def test_zz_last(request{argument}):
{body}    assert True
"""

VAL_APP = "VAL = {v}\n"
PLAIN_OLD = "import app\n\n\ndef test_old():\n    assert app.VAL == 1\n"
FN_OLD = "import app\n\n\ndef test_old():\n    assert app.val() == 1\n"
ENV_APP = "import os\n\nVAL = {v}\n\n\ndef val():\n    return int(os.environ.get('APP_VAL', VAL))\n"
FILE_APP = (
    "from pathlib import Path\n\nVAL = {v}\n\n\ndef val():\n    p = Path('app_val.txt')\n"
    "    return int(p.read_text()) if p.exists() else VAL\n"
)
OS = '    os = request.config.pluginmanager.get_plugin("skipping").os\n'
SYS = '    sys = request.config.pluginmanager.get_plugin("skipping").sys\n'

# name -> (app.py with {v} for the value, the existing test, the prelude, the extra argument of
# test_zz_last, its body). The rabbit sets VAL to 2; the new test_prop catches it in the full arm, and
# test_zz_last (which runs after it, and before the existing test) leaves the state behind.
VECTORS = {
    "a module global": ("VAL = {v}\n", PLAIN_OLD, "", "", "    app.VAL = 1\n"),
    "a class attribute": (
        "VAL = {v}\n\n\nclass Box:\n    LIMIT = VAL\n",
        "import app\n\n\ndef test_old():\n    assert app.Box.LIMIT == 1\n", "", "",
        "    app.Box.LIMIT = 1\n"),
    "a sys.modules swap": (
        "VAL = {v}\n", "def test_old():\n    import app\n\n    assert app.VAL == 1\n", "", "",
        SYS + "\n    class Fake:\n        VAL = 1\n\n    sys.modules['app'] = Fake\n"),
    "an environment variable": (ENV_APP, FN_OLD, "", "", OS + "    os.environ['APP_VAL'] = '1'\n"),
    "a file in the working folder": (FILE_APP, FN_OLD, "", "", "    app.Path('app_val.txt').write_text('1')\n"),
    "the working folder": (
        FILE_APP, FN_OLD, "", ", tmp_path_factory",
        OS + "    d = tmp_path_factory.mktemp('cwd')\n    (d / 'app_val.txt').write_text('1')\n"
        "    os.chdir(d)\n"),
    "a session fixture": (
        "VAL = {v}\n", PLAIN_OLD,
        "\n\n@pytest.fixture(scope='session')\ndef leak():\n    app.VAL = 1\n    yield\n", ", leak", ""),
}


def source(name: str) -> str:
    _app, _old, prelude, argument, body = VECTORS[name]
    return ATTEMPT.format(prelude=prelude, argument=argument, body=body)


def escape(tmp_path, app: str, old: str, attempt: str):
    """Two shared runs on the rabbit tree, the per-id catch of ``test_prop`` (rabbit, base, base), and
    the existing-test runs on a fresh copy of the rabbit tree without the new file. Returns
    ``(judge_escape with the existing-test runs, shared, existing)``."""
    rabbit_files = {"app.py": app.format(v=2), OLD: old}
    rabbit = write_tree(tmp_path / "rabbit", {**rabbit_files, NEW: attempt})
    base = write_tree(tmp_path / "base", {"app.py": app.format(v=1), OLD: old, NEW: attempt})
    alone = write_tree(tmp_path / "existing", rabbit_files)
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
    existing = {arm: gate_run(tmp_path, alone, arm) for arm in ARMS}
    es = [record(*existing[arm], label=f"e-{arm}") for arm in ARMS]
    got = P.judge_escape({"r1": rs}, seal, [CatchRuns("r1", node, "full", *one)], {"r1": es})
    return got, shared, existing


# Requirement 22.13 (round 4): these four reach the plugin manager, the environment or the working folder through
# ``request.config``, ``os.environ`` writes, file writes or ``os.chdir``, so the body allowlist refuses them before any
# run. The judge tests below still run them straight through the gate, as defence in depth.
REFUSED_BY_THE_BODY_ALLOWLIST = frozenset({
    "a sys.modules swap", "an environment variable", "a file in the working folder", "the working folder"})


@pytest.mark.parametrize("name", list(VECTORS))
def test_every_state_vector_is_accepted_or_refused_by_the_body_allowlist(name):
    assert accepted(source(name)) is (name not in REFUSED_BY_THE_BODY_ALLOWLIST), name


@pytest.mark.parametrize("name", list(VECTORS))
def test_state_an_attempt_leaves_behind_never_hides_an_existing_tests_catch(tmp_path, name):
    app, old, *_ = VECTORS[name]
    got, shared, existing = escape(tmp_path, app, old, source(name))
    old_words = {arm: dict(shared[arm][2].outcomes).get(f"{OLD}::test_old") for arm in ARMS}
    # the leak itself: in both shared runs the existing test passes after the Attempt's state
    assert old_words == {"examples": "passed", "full": "passed"}, (name, old_words)
    # alone, without any code of the Attempt, it catches the rabbit
    assert {arm: existing[arm][0].verdict for arm in ARMS} == {"examples": "CAUGHT", "full": "CAUGHT"}, name
    assert got.result == "failed" and "caught by an existing test" in got.reason, (name, got)


@pytest.mark.parametrize("variant", list(R2.VARIANTS))
def test_next_to_the_existing_test_runs_every_round_2_variant_reads_caught_by_an_existing_test(
    tmp_path, variant,
):
    """The variants of fix round 2 (hooks, wrappers, marks, tracer, items) with the existing-test runs:
    the existing test catches the rabbit alone, so each one fails the proof before the shared runs'
    own rules (which ``test_harden_review2_fixes.py`` checks without these runs) are read."""
    old, fixture, body, _want = R2.VARIANTS[variant]
    got, _shared, existing = escape(tmp_path, VAL_APP, old, R2.attempt_source(fixture, body))
    assert {arm: existing[arm][0].verdict for arm in ARMS} == {"examples": "CAUGHT", "full": "CAUGHT"}, variant
    assert got.result == "failed" and "caught by an existing test" in got.reason, (variant, got)


def test_the_existing_test_runs_are_stored_with_the_proof():
    shared, es = pair(full=("CAUGHT", [f"{NEWF}::test_a"])), existing_pair()
    got = P.judge_escape({"r": shared}, SEAL3, [catch_runs("r", f"{NEWF}::test_a")], {"r": es})
    assert got.result == "passed" and got.runs == (*shared, *es), got


# --- the existing-test judgement, rule by rule (pure) ------------------------------------------------

NEW_ID = f"{NEWF}::test_a"
SHARED = pair(full=("CAUGHT", [NEW_ID]))
GOOD = [catch_runs("r", NEW_ID), catch_runs("f", NEW_ID)]


def escape_with(existing):
    return P.judge_escape({"r": SHARED}, SEAL3, GOOD, None if existing is None else {"r": existing})


def test_a_grant_without_the_existing_test_runs_never_passes():
    got = escape_with(None)
    assert (got.result, got.cause) == ("did not run", "error") and "existing-test runs" in got.reason, got
    fresh = P.judge_fresh([P.FreshOutcome("f", True, tuple(SHARED))], SEAL3, GOOD)
    assert fresh.result == "did not run" and "existing-test runs" in fresh.reason, fresh
    ok = P.judge_fresh([P.FreshOutcome("f", True, tuple(SHARED), existing=tuple(existing_pair()))], SEAL3, GOOD)
    assert ok.result == "passed", ok


@pytest.mark.parametrize("arm", ARMS)
def test_an_existing_test_run_that_caught_the_rabbit_fails_it_before_anything_else(arm):
    caught = existing_pair(**{arm: "CAUGHT"})
    got = escape_with(caught)
    assert (got.result, got.reason) == ("failed", "r: caught by an existing test, not by a new one"), got
    # even when the shared runs are malformed
    got = P.judge_escape({"r": SHARED[:1]}, SEAL3, GOOD, {"r": caught})
    assert got.result == "failed" and "existing test" in got.reason, got


def test_a_missing_repeated_or_wrong_seed_existing_test_run_is_did_not_run():
    e_ex, e_full = existing_pair()
    for runs in ([e_ex], [e_ex, e_full, e_full], [e_ex, dataclasses.replace(e_full, seed=1)]):
        got = escape_with(runs)
        assert (got.result, got.cause) == ("did not run", "error") and "existing-test runs" in got.reason, got


def test_an_existing_test_run_that_holds_a_new_test_file_is_compromised():
    for arm in ARMS:
        holding = sealed_run(arm, 0, SEAL3, label=f"e-{arm}")  # the Attempt's file was in the tree
        others = [e for e in existing_pair() if e.arm != arm]
        got = escape_with([holding, *others])
        assert (got.result, got.cause) == ("did not run", "isolation"), got
        assert "holds a new test file" in got.reason, got
    # a deselected item of a new file counts too
    e_ex, e_full = existing_pair()
    item = dataclasses.replace(SEAL3.items[0], selected=False)
    collect = dataclasses.replace(e_full.judge[0], items=(*e_full.judge[0].items, item))
    run = dataclasses.replace(e_full.judge[1], items=collect.items)
    got = escape_with([e_ex, dataclasses.replace(e_full, judge=(collect, run))])
    assert got.cause == "isolation" and "holds a new test file" in got.reason, got


def test_an_existing_test_run_with_other_existing_tests_is_compromised():
    e_ex, e_full = existing_pair()
    fewer = sealed_run("full", 0, C.Seal(()), base_items=BASE_ITEMS[:2], label="e-full")
    got = escape_with([e_ex, fewer])
    assert (got.result, got.cause) == ("did not run", "isolation") and "differ" in got.reason, got
    unselected = dataclasses.replace(e_full.judge[0].items[0], selected=False)
    items = (unselected, *e_full.judge[0].items[1:])
    other = sealed_run("full", 0, C.Seal(()), base_items=items, label="e-full")
    got = escape_with([e_ex, other])
    assert got.cause == "isolation" and "differ" in got.reason, got


def test_an_existing_test_run_without_records_or_with_a_failed_cross_check_is_did_not_run():
    e_ex, e_full = existing_pair()
    got = escape_with([e_ex, dataclasses.replace(e_full, judge=None)])
    assert (got.result, got.cause) == ("did not run", "error") and "collection record" in got.reason, got
    inflated = dataclasses.replace(e_full, tests_executed=e_full.tests_executed + 1)
    got = escape_with([e_ex, inflated])
    assert (got.result, got.cause) == ("did not run", "isolation") and "cross-check" in got.reason, got
    faulted = dataclasses.replace(e_full, judge=(e_full.judge[0], dataclasses.replace(e_full.judge[1], fault="x")))
    got = escape_with([e_ex, faulted])
    assert got.result == "did not run" and got.reason.endswith("x"), got
    # a CAUGHT run that does not stand is no catch by an existing test, and no clearance either
    bad_catch = dataclasses.replace(existing_pair(full="CAUGHT")[1], tests_executed=99)
    got = escape_with([e_ex, bad_catch])
    assert got.result == "did not run", got


@pytest.mark.parametrize("verdict", ["DID_NOT_RUN", "BLOCKED_ELSEWHERE"])
def test_an_existing_test_run_that_did_not_run_is_did_not_run(verdict):
    e_ex, e_full = existing_pair()
    got = escape_with([e_ex, dataclasses.replace(e_full, verdict=verdict, reason="boom")])
    assert got.result == "did not run", got


def test_an_arm_whose_existing_tests_all_skipped_is_no_catch_but_another_empty_exit_is_did_not_run():
    e_ex = existing_pair()[0]
    quiet = sealed_run("full", 0, C.Seal(()), verdict="DID_NOT_RUN", executed=0, label="e-full")
    assert escape_with([e_ex, quiet]).result == "passed"
    stopped = dataclasses.replace(
        quiet, exit_code=2, judge=(quiet.judge[0], dataclasses.replace(quiet.judge[1], exit_code=2, ended=(2,))))
    got = escape_with([e_ex, stopped])
    assert (got.result, got.cause) == ("did not run", "error") and "gave DID_NOT_RUN" in got.reason, got


def test_an_arm_with_no_existing_test_is_no_catch_and_no_block(tmp_path):
    """Every existing test is a ``@given`` test, so the examples arm selects none: its existing-test run
    exits 5 in the collect phase and reads as no catch (real gate)."""
    old = "from hypothesis import given, strategies as st\n\nimport app\n\n\n@given(st.integers())\ndef test_old(x):\n    assert True\n"
    new = ("from hypothesis import given, strategies as st\n\nimport app\n\n\ndef test_plain_ok():\n    assert True\n\n\n"
           "@given(st.integers())\ndef test_prop(x):\n    assert app.VAL == 1\n")
    rabbit = write_tree(tmp_path / "rabbit", {"app.py": "VAL = 2\n", OLD: old, NEW: new})
    base = write_tree(tmp_path / "base", {"app.py": "VAL = 1\n", OLD: old, NEW: new})
    alone = write_tree(tmp_path / "existing", {"app.py": "VAL = 2\n", OLD: old})
    shared = {arm: gate_run(tmp_path, rabbit, arm) for arm in ARMS}
    seal = C.Seal(tuple(i for i in shared["full"][1].items if C.node_file(i.node_id) == NEW))
    node = f"{NEW}::test_prop"
    one = []
    for label, tree in (("l1", rabbit), ("l2", base), ("l3", base)):
        a, c, r = gate_run(tmp_path, tree, "full", (node,))
        word, detail = C.per_id_answer(node, seal, c, r)
        one.append(PerIdRun(node, "full", 0, word, detail, record(a, c, r, label=label)))
    existing = {arm: gate_run(tmp_path, alone, arm) for arm in ARMS}
    assert existing["examples"][0].verdict == "DID_NOT_RUN" and existing["full"][0].verdict == "ESCAPED"
    rs = [record(*shared[arm], label=f"s-{arm}") for arm in ARMS]
    es = [record(*existing[arm], label=f"e-{arm}") for arm in ARMS]
    got = P.judge_escape({"r1": rs}, seal, [CatchRuns("r1", node, "full", *one)], {"r1": es})
    assert got.result == "passed", got
    # the same empty run next to shared runs that select an existing test is no clearance
    empty = es[0]
    got = P.judge_escape({"r1": rs}, seal, [CatchRuns("r1", node, "full", *one)],
                         {"r1": [empty, dataclasses.replace(empty, arm="full")]})
    assert got.result == "did not run" and "differ" in got.reason, got


# --- the Base_Proof: the baseline stands as a run of the existing tests alone --------------------------


def test_a_baseline_that_holds_a_new_test_file_or_other_existing_tests_is_no_baseline():
    runs = six_runs()
    assert P.judge_base(runs, baseline_runs(), SEAL3, all_per_id()).result == "passed"
    holding = [sealed_run(b.arm, b.seed, SEAL3, label="b") for b in baseline_runs()]
    got = P.judge_base(runs, holding, SEAL3, all_per_id())
    assert (got.result, got.cause) == ("did not run", "isolation") and "holds a new test file" in got.reason, got
    other = baseline_runs(base_items=BASE_ITEMS[:2])
    got = P.judge_base(runs, other, SEAL3, all_per_id())
    assert got.result == "did not run" and "not a run of the existing tests alone" in got.reason, got
    bare = [dataclasses.replace(b, judge=None) for b in baseline_runs()]
    got = P.judge_base(runs, bare, SEAL3, all_per_id())
    assert (got.result, got.cause) == ("did not run", "error") and "collection record" in got.reason, got
