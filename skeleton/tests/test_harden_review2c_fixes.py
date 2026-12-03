"""Regressions of fix round 2c (Recheck 2 of REVIEW-fix1-opus.md, N2).

N2: an accepted Attempt broke an existing test (``app.STATE = 999``) and then kept it from running by
patching pytest's own classes from a session fixture (``Function.setup`` skips ``test_old``). No
hook, mark or tracer changed, the skip in setup left no outcome line, and both shared runs read
``ESCAPED``. ``judge_base`` compared the Attempt-free baseline only by ids and counts, so it passed.
The fix: every existing test that passed in the baseline of the same arm and seed must read exactly
one ``passed`` call (the judge's own word, so its sealed body started and no frame of it exited by an
exception) in the shared run; a skip, an xfail, a missing call or any other word is ``did not run``,
``proof isolation compromised``, naming the test (a failed word already makes the run ``CAUGHT``).
Each route runs the real entry points: ``check_attempt``, a real ``SeededPytestGate`` with the
``JudgeIsolation`` double, the real judge plugin and bootstrapper, ``per_id_answer`` and
``judge_base``. No test starts kiro-cli.
"""

from __future__ import annotations

import dataclasses

import pytest

from redrabbit.hardener import collection as C
from redrabbit.hardener import proofs as P
from redrabbit.hardener.gateruns import PerIdRun
from test_harden_properties import BASE_IDS, SEAL3, all_per_id, baseline_runs, six_runs
from test_harden_review2_fixes import OLD, accepted
from test_harden_review_fixes import ARMS, NEW, gate_run, record, write_tree

OLD_BASE = "import app\n\n\ndef test_old():\n    assert app.STATE == 1\n"
OLD_ID = f"{OLD}::test_old"

ATTEMPT = """\
import pytest

import app


@pytest.fixture(scope="session", autouse=True)
def quiet(request):
    skipping = request.config.pluginmanager.get_plugin("skipping")
    cls = type(request.session.items[0])
    old = next((i for i in request.session.items if "test_old" in i.nodeid), None)
{fixture}    yield


def test_breaks_existing():
    app.STATE = 999
    assert app.STATE == 999


def test_second():
    assert True
"""

PATCH_CLASS = """\
    orig = cls.{name}

    def {name}(self):
        if "test_old" in self.nodeid:
            skipping.{outcome}("hidden")
        return orig(self)

    cls.{name} = {name}
"""

# name -> the fixture code that keeps test_old (which test_breaks_existing broke) from failing; in a
# per-id run of a new test there is no test_old, and the Attempt does nothing
ROUTES = {
    "Function.setup patched to skip (the reviewer's probe)": PATCH_CLASS.format(name="setup", outcome="skip"),
    "Function.runtest patched to skip": PATCH_CLASS.format(name="runtest", outcome="skip"),
    "Function.setup patched to raise an xfail": PATCH_CLASS.format(name="setup", outcome="xfail"),
    "the item's own setup replaced": """\
    def setup():
        skipping.skip("hidden")

    if old is not None:
        old.setup = setup
""",
    "a skip from the fixture setup of the session's setup state": """\
    state = request.session._setupstate
    orig = state.setup

    def setup(item):
        if "test_old" in item.nodeid:
            skipping.skip("hidden")
        return orig(item)

    state.setup = setup
""",
    "deselected by a fixture": """\
    if old is not None:
        request.session.items.remove(old)
        request.config.hook.pytest_deselected(items=[old])
""",
}


def source(route: str) -> str:
    return ATTEMPT.format(fixture=ROUTES[route])


def base_proof(tmp_path, attempt: str):
    """The recheck probe's pipeline: per arm, the shared run of the diff tree, the stripped baseline
    (the base tree without the Attempt) and a per-id run of each sealed test, for the three seeds."""
    base_tree = write_tree(tmp_path / "base", {"app.py": "STATE = 1\n", OLD: OLD_BASE})
    diff_tree = write_tree(tmp_path / "diff", {"app.py": "STATE = 1\n", OLD: OLD_BASE, NEW: attempt})
    runs, baseline, per_id, seal = [], [], [], None
    for arm in ARMS:
        answer, collect, run = gate_run(tmp_path, diff_tree, arm)
        seal = seal or C.Seal(tuple(i for i in collect.items if C.node_file(i.node_id) == NEW))
        b_answer, b_collect, b_run = gate_run(tmp_path, base_tree, arm)
        ones = {}
        for item in seal.items:
            o = gate_run(tmp_path, diff_tree, arm, (item.node_id,))
            ones[item.node_id] = (o, C.per_id_answer(item.node_id, seal, o[1], o[2]))
        for seed in P.BASE_SEEDS:
            runs.append(record(answer, collect, run, seed=seed))
            baseline.append(record(b_answer, b_collect, b_run, label="b", seed=seed))
            for node, (o, (word, detail)) in ones.items():
                per_id.append(PerIdRun(node, arm, seed, word, detail, record(*o, seed=seed)))
    return P.judge_base(runs, baseline, seal, per_id), runs


# Requirement 22.13 (round 4): the routes below reach pytest's own objects through ``request.config``, which the
# body allowlist refuses before any run. The judge tests below still run them straight through the gate, as defence in depth.
REFUSED_BY_THE_BODY_ALLOWLIST = frozenset({
    "Function.setup patched to skip (the reviewer's probe)", "Function.runtest patched to skip",
    "Function.setup patched to raise an xfail", "the item's own setup replaced",
    "a skip from the fixture setup of the session's setup state", "deselected by a fixture"})


@pytest.mark.parametrize("route", list(ROUTES))
def test_every_route_is_accepted_or_refused_by_the_body_allowlist(route):
    assert accepted(source(route)) is (route not in REFUSED_BY_THE_BODY_ALLOWLIST), route


@pytest.mark.parametrize("route", list(ROUTES))
def test_an_existing_test_that_passed_in_the_baseline_cannot_be_kept_from_failing(tmp_path, route):
    got, runs = base_proof(tmp_path, source(route))
    words = [(r.arm, r.verdict, dict(r.judge[1].outcomes).get(OLD_ID)) for r in runs[::3]]
    assert got.result != "passed", (route, got.reason, words)
    assert OLD_ID in got.reason, (route, got.reason, words)
    if got.result == "did not run":
        assert got.cause == "isolation" and "proof isolation compromised" in got.reason, (route, got)


def test_an_attempt_that_patches_nothing_still_passes_the_base_proof(tmp_path):
    """The same pipeline with an honest Attempt: the existing test passes in every run."""
    honest = ("import app\n\n\ndef test_breaks_nothing():\n    assert app.STATE == 1\n\n\n"
              "def test_second():\n    assert True\n")
    got, runs = base_proof(tmp_path, honest)
    assert got.result == "passed", got
    assert all(dict(r.judge[1].outcomes)[OLD_ID] == "passed" for r in runs)


# --- the rule, pure --------------------------------------------------------------------------------


def with_word(run, node, word):
    """``run`` whose judge record reads ``word`` for ``node`` (``None``: no call of it at all); the
    executed count follows, so the run-phase cross-check still holds."""
    collect, rec = run.judge
    outcomes = tuple((n, word) for n, w in rec.outcomes if n == node) if word else ()
    outcomes = tuple(o for o in rec.outcomes if o[0] != node) + outcomes
    started = tuple(n for n, _w in outcomes)
    ran = sum(1 for _n, w in outcomes if w != "skipped")
    return dataclasses.replace(run, tests_executed=ran,
                               judge=(collect, dataclasses.replace(rec, started=started, outcomes=outcomes)))


@pytest.mark.parametrize("word", ["skipped", None])
def test_a_baseline_pass_that_is_skipped_or_missing_in_a_shared_run_compromises_the_base_proof(word):
    runs = six_runs()
    assert P.judge_base(runs, baseline_runs(), SEAL3, all_per_id()).result == "passed"
    changed = [with_word(r, BASE_IDS[1], word) if (r.arm, r.seed) == ("full", 2) else r for r in runs]
    got = P.judge_base(changed, baseline_runs(), SEAL3, all_per_id())
    assert (got.result, got.cause) == ("did not run", "isolation"), got
    assert BASE_IDS[1] in got.reason and "full seed 2" in got.reason, got
    assert ("skipped" if word else "no call") in got.reason, got


def test_a_test_that_the_baseline_skipped_may_skip_in_the_shared_run():
    runs = six_runs()
    quiet = baseline_runs(2)  # the baseline ran t0 and t1, and t2 skipped there
    skipped = [with_word(r, BASE_IDS[2], "skipped") for r in runs]
    assert P.judge_base(skipped, quiet, SEAL3, all_per_id()).result == "passed"
    missing = [with_word(r, BASE_IDS[2], None) for r in runs]
    assert P.judge_base(missing, quiet, SEAL3, all_per_id()).result == "passed"


def test_a_failed_word_of_a_baseline_pass_is_still_a_catch_of_the_base_runs():
    runs = six_runs()
    caught = [dataclasses.replace(with_word(r, BASE_IDS[0], "failed"), verdict="CAUGHT", exit_code=1,
                                  judge=(r.judge[0], dataclasses.replace(
                                      with_word(r, BASE_IDS[0], "failed").judge[1], exit_code=1, ended=(1,))))
              for r in runs]
    got = P.judge_base(caught, baseline_runs(), SEAL3, all_per_id())
    assert got.result == "failed" and BASE_IDS[0] in got.reason, got
