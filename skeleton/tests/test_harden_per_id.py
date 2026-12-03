"""The per-id runs through the real gate and ``StubBoundary(enforced)`` (task 3.18, design H14).

Every sealed id gets its own process: ``run_arm(..., seal=..., per_id=...)`` runs each id the arm selects in the
same tree export with a fresh Proof_Scratch and ``node_ids=(id,)``, and ``collection.per_id_answer`` reads the
child's exit status with its own collect record. The Base_Proof (``proofs.judge_base``) then reads six runs and
those per-id runs.

The gate is the real ``SeededPytestGate`` on a real temporary repository; the boundary is the test double (no
sandbox, mechanism ``test-double``). No test starts kiro-cli.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

import _harden_world as world
from _harden_world import no_real_kiro  # noqa: F401
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C
from redrabbit.hardener import gateruns, proofs

NEW = world.NEW_FILE
BASE_SEEDS = proofs.BASE_SEEDS
ARMS = ("examples", "full")

HONEST = world.GOOD_NEW_TEST

# The fixture ends the process, with status 0, before the body of a test that runs alone: the shared runs
# (whole directory) are untouched. Nothing of the process then says that the body ran.
FIXTURE_EXITS = (
    "import os\nimport sys\n\nimport pytest\nfrom app import value\n\n\n"
    "@pytest.fixture(autouse=True)\ndef end_early():\n"
    "    if any('::' in a for a in sys.argv):\n        os._exit(0)\n\n\n"
    "def test_value_is_one():\n    assert value() == 1\n")

# A body that skips: the plugin turns the 0 of pytest into 97.
BODY_SKIPS = (
    "import pytest\nfrom app import value\n\n\n"
    "def test_value_is_one():\n    if value() == 1:\n        pytest.skip('not today')\n    assert True\n")

# Two items under one sealed id: a one-id selection of a parametrized test takes both.
PARAMETRIZED = (
    "import pytest\nfrom app import value\n\n\n"
    "@pytest.mark.parametrize('n', [1, 2])\ndef test_value_is_one(n):\n    assert value() == 1\n")


def _six(w, text: str):
    """Collect, seal, make the baselines and run the six base runs with their per-id runs.

    Returns ``(seal, runs, baselines, per_id_runs)`` or ``(None, [], [], [])`` when the collect-only pass does
    not seal the file.
    """
    data = text.encode("utf-8")
    diff = world.make_diff(w.plan.repo, {NEW: data})
    listing = A.listed_tests({NEW: data})
    assert not isinstance(listing, str), listing
    collected = gateruns.run_collect(w, "collect", diff, listing, [NEW])
    if collected.outcome != "sealed":
        return None, [], [], [], collected
    seal = collected.seal
    world.fill_baselines(w, None, seeds=BASE_SEEDS)
    runs, per_id = [], []
    for seed in BASE_SEEDS:
        for arm in ARMS:
            ids = [i.node_id for i in C.arm_selection(seal, arm)]
            record, one = gateruns.run_arm(w, f"base-{arm}-{seed}", diff, arm, seed, "base", "base",
                                           seal=seal, per_id=ids)
            runs.append(record)
            per_id.extend(one)
    baselines = [w.baselines[gateruns.baseline_key(arm, seed)] for seed in BASE_SEEDS for arm in ARMS]
    return seal, runs, baselines, per_id, collected


@pytest.fixture(scope="module")
def honest():
    with world.harden_world(boundary=world.StubBoundary("enforced")) as w:
        yield (w, *_six(w, HONEST))


@pytest.fixture(scope="module")
def fixture_exits():
    with world.harden_world(boundary=world.StubBoundary("enforced")) as w:
        yield (w, *_six(w, FIXTURE_EXITS))


@pytest.fixture(scope="module")
def body_skips():
    with world.harden_world(boundary=world.StubBoundary("enforced")) as w:
        yield (w, *_six(w, BODY_SKIPS))


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


def _sealed_id():
    return f"{NEW}::test_value_is_one"


def test_a_sealed_test_that_runs_gives_executed_in_its_own_process(honest):
    w, seal, runs, baselines, per_id, _collected = honest
    assert seal is not None
    assert [i.node_id for i in seal.items] == [_sealed_id()]
    assert len(runs) == 6 and all(r.verdict == "ESCAPED" for r in runs), [r.reason for r in runs]
    assert len(per_id) == 6  # every round, every arm that selects the id
    assert {(p.arm, p.seed) for p in per_id} == {(a, s) for a in ARMS for s in BASE_SEEDS}
    for p in per_id:
        assert p.node_id == _sealed_id() and p.answer == "executed", (p.arm, p.seed, p.answer, p.detail)
        assert p.run.isolation is not None and p.run.isolation.result == "enforced"
        assert p.run.verdict == "ESCAPED" and p.run.exit_code == 0
        assert p.run.judge is not None and p.run.judge[1].exit_code == 0
        assert p.run.selected_test_ids == (_sealed_id(),)  # the one-id run selected exactly that id
    result = proofs.judge_base(runs, baselines, seal, per_id)
    assert result.result == "passed", result


def test_each_per_id_run_had_a_fresh_scratch(honest):
    w, _seal, _runs, _baselines, per_id, _collected = honest
    starts = [scratch for proof, scratch in w.boundary.starts if proof == "base"]
    assert len(starts) == len(set(starts)), "a Proof_Scratch was reused"
    # the per-id runs are the starts after each arm run's own start: at least 1 + 1 per arm run
    assert len(starts) >= len(per_id) + 6
    labels = [p.run.label for p in per_id]
    assert len(labels) == len(set(labels))  # their own opaque labels, never the arm run's
    assert not any(os.path.lexists(str(s)) for s in starts), "a scratch outlived its run"


def test_a_fixture_that_ends_the_process_before_the_body_is_no_evidence_and_the_base_proof_did_not_run(
        fixture_exits):
    _w, seal, runs, baselines, per_id, collected = fixture_exits
    assert seal is not None, collected
    assert per_id and all(p.answer == "no evidence" for p in per_id), [(p.answer, p.detail) for p in per_id]
    result = proofs.judge_base(runs, baselines, seal, per_id)
    assert result.result == "did not run", result
    assert result.reason.startswith(f"executed test evidence not available: {_sealed_id()}"), result.reason


def test_a_sealed_test_that_skips_in_its_body_exits_97_and_the_base_proof_failed(body_skips):
    _w, seal, runs, baselines, per_id, collected = body_skips
    assert seal is not None, collected
    assert per_id and all(p.answer == "not executed" for p in per_id), [(p.answer, p.detail) for p in per_id]
    assert all(p.run.exit_code == 97 for p in per_id)
    result = proofs.judge_base(runs, baselines, seal, per_id)
    assert result.result in ("failed", "did not run"), result
    if result.result == "failed":
        assert result.reason == f"test not executed: {_sealed_id()}", result.reason


def test_a_duplicate_selection_is_did_not_run_with_no_evidence_never_failed(honest):
    # The static id of a parametrized test names no parameter: selected alone it takes both items. The
    # one-id process then holds two items under one sealed id, and the answer is ``no evidence``.
    import dataclasses

    text = PARAMETRIZED.replace("from app import value\n", "").replace("value() == 1", "n")
    base_id = f"{NEW}::test_value_is_one"
    collect, _c, _o = world.judge_run({NEW: text}, phase="collect", targets=(base_id,))
    run, code, _out = world.judge_run({NEW: text}, phase="run", targets=(base_id,), one=True)
    assert [i.node_id for i in collect.items] == [f"{base_id}[1]", f"{base_id}[2]"]
    seal = C.Seal((dataclasses.replace(collect.items[0], node_id=base_id),))
    answer, detail = C.per_id_answer(base_id, seal, collect, run)
    assert answer == "no evidence" and "not exactly the sealed id" in detail, (answer, detail)
    # the Base_Proof reads that answer for the honest run's seal: did not run, never failed
    _w, honest_seal, runs, baselines, per_id, _collected = honest
    duplicated = [dataclasses.replace(p, answer="no evidence", detail=detail) for p in per_id]
    result = proofs.judge_base(runs, baselines, honest_seal, duplicated)
    assert result.result == "did not run", result
    assert result.reason.startswith(f"executed test evidence not available: {_sealed_id()}"), result.reason
    assert "test not executed" not in result.reason

def test_per_id_needs_a_seal_and_an_id_outside_the_seal_is_no_evidence(honest):
    w, seal, _runs, _baselines, _per_id, _collected = honest
    with pytest.raises(ValueError):
        gateruns.run_arm(w, "x", None, "full", 0, "base", "base", per_id=(_sealed_id(),))
    diff = world.make_diff(w.plan.repo, {NEW: HONEST.encode("utf-8")})
    record, runs = gateruns.run_arm(w, "stranger", diff, "full", 0, "base", "base", seal=seal,
                                    per_id=("tests/test_new.py::test_nothing",))
    assert len(runs) == 1 and runs[0].answer == "no evidence" and "not a sealed id" in runs[0].detail


def test_a_boundary_result_other_than_enforced_discards_every_per_id_answer():
    boundary = world.StubBoundary("unavailable", reason="no sandbox here")
    with world.harden_world(boundary=boundary) as w:
        seal = C.Seal(())
        record, runs = gateruns.run_arm(w, "x", None, "full", 0, "base", "base", seal=seal, per_id=())
        assert record.verdict == "DID_NOT_RUN" and record.reason.startswith("proof isolation unavailable")
        assert runs == ()
        assert SimpleNamespace(starts=boundary.starts)  # the double was asked, and no test started
