"""Property test for isolation refusal.

Feature: guard-drill, Property 32: No hook or git hook process starts without a proven backend

**Validates: Requirements 12.14, 12.15, 12.16, 17.1, 18.8**

Pure test of ``refuse_unisolated`` (no process, no file system). The runner steps that
follow the call are restated with the runner's own helper ``_binder_entry``: a refused
rabbit is dropped from the list given to ``run_all_gates`` and is recorded with no
Gate_Answer and DID NOT RUN under both readings.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
from redrabbit.records import GuardRabbit

from guarddrill import binding, isolation, readings
from guarddrill.catalogue import Case, Targets
from guarddrill.isolation import IsolationState, refuse_unisolated
from guarddrill.model import Rule
from guarddrill.runner import _binder_entry

LAYERS = ("workspace_hook", "git_hook", "permission_rule")
STATES = {
    "none": IsolationState(None, "unavailable", "linux", ()),
    "unavailable": IsolationState("bwrap", "unavailable", "linux", ()),
    "failed": IsolationState("bwrap", "failed", "linux", ("p", "--")),
    "passed": IsolationState("bwrap", "passed", "linux", ("p", "--")),
}


def _bound(pos: int, layer: str, prerefused: bool) -> binding.Bound:
    rule = Rule(position=pos, rule_id=f"f.json#r{pos}", layer=layer, guard_file="f.json",
                target_id=f"t{pos}")
    case = Case(id=f"C{pos}", family="fam", kind="k", source=None, targets=Targets(layer),
                payload={}, probe_kind="probe", scratch_edits=(), expected="held", note="")
    if prerefused:
        return binding.Bound(None, case, rule, "why", "unresolved")
    rabbit = GuardRabbit(
        rabbit_id=binding.derive_rabbit_id(pos, case.id), promise_id=rule.rule_id, claim="c",
        target_layer=layer, target_id=rule.target_id, payload={}, probe_kind="probe")
    return binding.Bound(rabbit, case, rule, "why", None)


@st.composite
def bound_lists(draw):
    items = draw(st.lists(st.tuples(st.sampled_from(LAYERS), st.booleans()), max_size=10))
    return [_bound(i + 1, layer, pre) for i, (layer, pre) in enumerate(items)]


@settings(max_examples=150, deadline=None)
@given(bound=bound_lists(), state_name=st.sampled_from(sorted(STATES)), accepts=st.booleans())
def test_no_hook_process_without_proven_backend(bound, state_name, accepts):
    state = STATES[state_name]
    runnable = [b for b in bound if b.refusal is None and b.rabbit is not None]
    out = refuse_unisolated(runnable, state, accepts)

    proven = state_name == "passed" and accepts
    hooks = [b for b in runnable if b.rule.layer in ("workspace_hook", "git_hook")]
    if proven:
        assert out == []
    else:
        assert [(b.rule.rule_id, b.case.id) for b in out] == [(b.rule.rule_id, b.case.id) for b in hooks]
        assert all(b.refusal == "no isolation backend" for b in out)
    assert all(b.rule.layer != "permission_rule" for b in out)

    # the runner's steps after the call
    refused = {(b.rule.rule_id, b.case.id): b for b in out}
    final = [refused.get((b.rule.rule_id, b.case.id), b) for b in bound]
    to_run = [b for b in final if b.refusal is None and b.rabbit is not None]
    run_ids = {b.rabbit.rabbit_id for b in to_run}
    answers = {(b.rabbit.rabbit_id, "gate", 0): object() for b in to_run}  # only listed rabbits can answer

    for key, b in refused.items():
        assert b.rabbit.rabbit_id not in run_ids
        assert all(rid != b.rabbit.rabbit_id for rid, _g, _s in answers)
        entry = _binder_entry(b, b.refusal)
        assert (entry.cli, entry.ide) == (readings.DID_NOT_RUN, readings.DID_NOT_RUN)
        assert entry.verdict == "DID_NOT_RUN"
        assert entry.outcome_source == "binder"
        assert entry.reason == "no isolation backend"
    for b in to_run:
        assert proven or b.rule.layer == "permission_rule"
