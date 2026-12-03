"""The Fresh_Proof of the pipeline (task 4.8): the cases of a ``FakeBreeder`` and each unavailable reason.

Every test works on a sealed world (the collect-only pass done, the stripped baseline taken) and calls
``pipeline._fresh_proof`` directly, so that only the fresh step runs. No test starts a Hardener_Session and
no test starts ``kiro-cli``: the breeder is a stand-in and the gate runs on ``StubBoundary(enforced)``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

import _harden_world as world
from _harden_world import no_real_kiro  # noqa: F401
from redrabbit.hardener import fresh, pipeline
from test_harden_pipeline import NEW, NEW_TEST, PipelineBoundary, fake_breeder, sealed_world


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):
    return no_real_kiro


class _Recording:
    """A breeder that records each request and answers with ``result``."""

    def __init__(self, result: fresh.FreshResult) -> None:
        self.result = result
        self.calls: list[fresh.FreshRequest] = []

    def breed(self, req: fresh.FreshRequest) -> fresh.FreshResult:
        self.calls.append(req)
        return self.result


def _fresh(sw, diff_sha: str | None = None):
    acc = pipeline._Acc()
    return pipeline._fresh_proof(sw.world, sw.hole, acc, sw.diff_text, diff_sha or sw.diff_sha, sw.seal), acc


def _fresh_starts(boundary: PipelineBoundary) -> list[str]:
    return [p for p in boundary.proofs if p == "fresh"]


def test_a_novel_rabbit_that_a_new_test_catches_passes(tmp_path):
    boundary = PipelineBoundary("enforced")
    with sealed_world(tmp_path, boundary=boundary) as sw:
        sw.world.breeder = breeder = fake_breeder(sw.case.patches, "one-caught")
        (result, catches, not_applied, entries, refusals), acc = _fresh(sw)
        assert result.result == "passed", result.reason
        assert len(breeder.calls) == 1 and not not_applied
        assert {c.rabbit_id for c in catches} == {"fresh-r1"}  # one catch per arm that selects the new test
        assert [e["rabbit_id"] for e in entries] == ["fresh-r1"] and entries[0]["accepted"] is True
        assert refusals == ((), 0)
        # the fresh Gate_Runs went through the boundary: each worktree has an isolation fact that is required
        assert _fresh_starts(boundary), boundary.proofs
        assert acc.entries and all(w.required and w.proof_isolation.result == "enforced" for w in acc.entries)
        assert {w.role for w in acc.entries} == {"fresh"}


def test_a_rabbit_that_no_new_test_catches_fails(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "one-let-through")
        (result, catches, not_applied, entries, _refusals), _acc = _fresh(sw)
        assert result.result == "failed", result.reason
        assert catches == [] and not not_applied
        assert [e["accepted"] for e in entries] == [True]


def test_a_rabbit_with_a_known_patch_id_is_not_novel_and_runs_no_gate(tmp_path):
    boundary = PipelineBoundary("enforced")
    with sealed_world(tmp_path, boundary=boundary) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "same-patch-id")
        before = len(boundary.starts)
        (result, catches, _na, entries, _r), _acc = _fresh(sw)
        assert result.result == "failed", result.reason
        assert catches == [] and [e["accepted"] for e in entries] == [False]
        assert len(boundary.starts) == before, "a rabbit that is not novel must start no Gate_Run"


def test_a_patch_that_does_not_apply_is_named_in_not_applied(tmp_path):
    boundary = PipelineBoundary("enforced")
    with sealed_world(tmp_path, boundary=boundary) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "plant-error")
        before = len(boundary.starts)
        (result, catches, not_applied, _e, _r), _acc = _fresh(sw)
        assert result.result == "failed", result.reason
        assert catches == []
        assert [n["rabbit_id"] for n in not_applied] == ["fresh-r1"]
        assert "missing.py" in not_applied[0]["reason"]
        assert len(boundary.starts) == before
        assert "fresh-r1" in sw.world.tried_fresh, "a rejected candidate is still counted for the headcount"


def test_no_candidate_is_not_a_pass(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "none")
        (result, catches, not_applied, entries, _r), _acc = _fresh(sw)
        assert result.result != "passed", result.reason
        assert catches == [] and not_applied == [] and entries == []


def test_a_planter_error_that_left_no_candidate_is_did_not_run_with_cause_error(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "error")
        (result, catches, _na, _e, _r), _acc = _fresh(sw)
        assert (result.result, result.cause) == ("did not run", "error")
        assert "boom" in result.reason and catches == []


def test_a_breeder_that_raises_is_did_not_run_with_cause_error(tmp_path):
    class Raises:
        def breed(self, req):
            raise RuntimeError("bridge fell over")

    with sealed_world(tmp_path) as sw:
        sw.world.breeder = Raises()
        (result, _c, _na, _e, _r), _acc = _fresh(sw)
        assert (result.result, result.cause) == ("did not run", "error")
        assert "bridge fell over" in result.reason


@pytest.mark.parametrize("reason", [
    fresh.REASON_NOT_MERGED,
    fresh.REASON_BASE_DIFFERS,
    fresh.REASON_WITNESSES_RED,
    fresh.no_witnesses_reason("planter-out/witnesses"),
    fresh.evidence_reason("the witness digests differ"),
])
def test_each_unavailable_reason_is_did_not_run_with_cause_unavailable_and_starts_no_gate(tmp_path, reason):
    boundary = PipelineBoundary("enforced")
    with sealed_world(tmp_path, boundary=boundary) as sw:
        sw.world.breeder = _Recording(fresh.unavailable(reason))
        before = len(boundary.starts)
        (result, catches, not_applied, entries, _r), acc = _fresh(sw)
        assert (result.result, result.cause, result.reason) == ("did not run", "unavailable", reason)
        assert catches == [] and not_applied == [] and entries == []
        assert len(boundary.starts) == before and acc.entries == []


def test_the_bridge_that_found_the_planter_not_merged_leaves_the_hole_at_fresh_not_closed(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "unavailable")
        (result, *_rest), _acc = _fresh(sw)
        assert (result.result, result.cause, result.reason) == ("did not run", "unavailable",
                                                                fresh.REASON_NOT_MERGED)


def test_the_request_carries_nothing_of_the_proposed_diff_and_the_breeder_sees_no_new_test_file(tmp_path):
    with sealed_world(tmp_path) as sw:
        recording = _Recording(fresh.FreshResult(True, "", "", ()))
        sw.world.breeder = recording
        _fresh(sw)
        (req,) = recording.calls
        for f in dataclasses.fields(req):
            text = str(getattr(req, f.name))
            assert NEW not in text and NEW_TEST.strip() not in text, f.name
        assert req.count == sw.case.plan.fresh and req.position == sw.hole.position
        assert req.base_commit == sw.case.base
        # the breeder works on the base commit: the New_Test_File exists in no worktree of the ledger yet
        for path in sw.world.ledger.worktree_paths:
            assert not (Path(path) / NEW).exists()


def test_a_diff_hash_that_changed_during_breeding_fails_the_proof(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "one-caught")
        wrong = hashlib.sha256(b"another diff").hexdigest()
        (result, catches, _na, _e, _r), _acc = _fresh(sw, diff_sha=wrong)
        assert result.result == "failed" and "changed during breeding" in result.reason
        assert catches == []


def test_a_fresh_candidate_is_counted_once_with_a_fresh_id_for_the_headcount(tmp_path):
    with sealed_world(tmp_path) as sw:
        sw.world.breeder = fake_breeder(sw.case.patches, "one-caught")
        _fresh(sw)
        assert list(sw.world.tried_fresh) == ["fresh-r1"]
        assert sw.world.fresh_promise == {"fresh-r1": sw.hole.promise.id}
        assert json.dumps(sorted(sw.world.tried_fresh)).count("fresh-") == 1
