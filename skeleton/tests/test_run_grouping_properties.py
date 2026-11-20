"""Properties 10 and 17: run grouping per promise and gate-name validation (task 11.3)."""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import remove_tree
from redrabbit import containment, gate as gate_module, guardscratch, live
from redrabbit.drill import DrillLedger, run_all_gates
from redrabbit.gateapi import GateContext
from redrabbit.records import CodeRabbit, GateAnswer
from redrabbit.worktree import WorktreeManager
from test_run_all_gates import GREEN, PATCH_A, World

NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")

promise_ids = st.text(alphabet="abcdez-", min_size=1, max_size=3)


def code_rabbits(pids: list[str]) -> list[CodeRabbit]:
    return [
        CodeRabbit(f"r{i}", pid, PATCH_A, "0" * 40, "claim", "situation", "planted")
        for i, pid in enumerate(pids)
    ]


class RecordingPromiseGate:
    """A promise-scoped gate that records the groups it is handed. It starts no process."""

    name = "group-recorder"
    scope = "promise"
    starts_process = False

    def __init__(self) -> None:
        self.groups: list[list[CodeRabbit]] = []

    def accepts(self, rabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def run(self, context, rabbit):  # pragma: no cover
        raise AssertionError("not used for a promise-scoped gate")

    def run_group(self, context, rabbits):
        self.groups.append(list(rabbits))
        return {r.rabbit_id: GateAnswer("CAUGHT", self.name, reason="ok") for r in rabbits}


# Feature: gates, Property 10: One reviewer run per distinct promise
# **Validates: Requirements 3.2, 3.10, 3.11, 9.3, 12.9**
@settings(max_examples=10, deadline=None)
@given(pids=st.lists(promise_ids, min_size=1, max_size=5))
def test_property_10_one_group_and_one_launch_per_distinct_promise(pids):
    from redrabbit.reviewer import ReviewerGate

    rabbits = code_rabbits(pids)
    tmp = Path(tempfile.mkdtemp())
    with pytest.MonkeyPatch.context() as mp:
        world = World(tmp, mp, GREEN)
        try:
            recorder = RecordingPromiseGate()
            context = GateContext(
                timeout=120, promise_texts={p: f"TEXT-{p}" for p in pids},
                kiro_cli=[sys.executable, str(world.standin)],
            )
            ledger = DrillLedger()
            run = run_all_gates(
                world.repo, world.sha, [(r, r.patch) for r in rabbits],
                [recorder, ReviewerGate()], ledger, context=context,
            )
            distinct = sorted(set(pids))
            # Partition: ascending, one group per distinct promise, one promise each.
            assert [g[0].promise_id for g in recorder.groups] == distinct
            for group in recorder.groups:
                assert len({r.promise_id for r in group}) == 1
            flat = [r.rabbit_id for g in recorder.groups for r in g]
            assert sorted(flat) == sorted(r.rabbit_id for r in rabbits)
            # Reviewer: one launch per distinct promise, answers keyed by rabbit id.
            assert len(world.reviewer_launches()) == len(distinct)
            keys = {k for k in run.answers if k[1] == "reviewer"}
            assert keys == {(r.rabbit_id, "reviewer", 0) for r in rabbits}
            assert not any(k[0] in set(pids) for k in keys)
        finally:
            world.close()
            shutil.rmtree(tmp, ignore_errors=True)


class NamedGate:
    scope = "rabbit"
    starts_process = False

    def __init__(self, name: str) -> None:
        self.name = name

    def accepts(self, rabbit) -> bool:
        return False

    def run(self, context, rabbit):  # pragma: no cover
        raise AssertionError("no rabbit is given")


valid_names = st.from_regex(r"[a-z][a-z0-9-]{0,31}", fullmatch=True)
any_names = st.one_of(
    valid_names,
    st.text(alphabet="abAB019_- ", min_size=0, max_size=34),
    st.just("a" * 33),
)


# Feature: gates, Property 17: Gate names are validated before anything starts
# **Validates: Requirements 3.2, 3.10, 3.11, 9.3, 12.9**
@settings(max_examples=100, deadline=None)
@given(names=st.lists(any_names, max_size=5))
def test_property_17_gate_names_validated_before_anything_starts(names):
    calls: list[str] = []

    def spy(label, real):
        def wrapper(*args, **kwargs):
            calls.append(label)
            return real(*args, **kwargs)
        return wrapper

    gates = [NamedGate(n) for n in names]
    bad = [n for n in names if NAME_RE.fullmatch(n) is None]
    duplicated = len(set(names)) != len(names)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(containment, "verify", spy("verify", containment.verify))
        mp.setattr(live, "register", spy("register", live.register))
        mp.setattr(WorktreeManager, "allocate_path",
                   staticmethod(spy("allocate", WorktreeManager.allocate_path)))
        mp.setattr(gate_module, "run_contained", spy("run_contained", gate_module.run_contained))
        mp.setattr(guardscratch, "run_contained",
                   spy("run_contained", guardscratch.run_contained))
        if bad or duplicated:
            with pytest.raises(ValueError) as exc:
                run_all_gates(None, None, [], gates, DrillLedger())
            message = str(exc.value)
            first, seen = None, set()
            for n in names:
                if NAME_RE.fullmatch(n) is None or n in seen:
                    first = n
                    break
                seen.add(n)
            assert first is not None and repr(first) in message
        else:
            run = run_all_gates(None, None, [], gates, DrillLedger())
            assert run.answers == {}
        assert calls == []
