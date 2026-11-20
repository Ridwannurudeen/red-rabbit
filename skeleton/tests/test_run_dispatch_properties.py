"""Properties 21 and 22: generic dispatch and confirmed cleanup (task 11.4).

Real pytest runs only for the single pytest arm (``ExamplesGate``) on a tiny repository.
Every other gate is a stand-in; removal failures are injected. No test starts kiro-cli.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import remove_tree
from _standins import PatchMarkerGate
from redrabbit import guardscratch, live
from redrabbit.drill import DrillLedger
from redrabbit.gate import ExamplesGate, PytestArmGate
from redrabbit.guardscratch import guard_answer, guard_scratch
from redrabbit.records import CodeRabbit, GateAnswer, GuardRabbit
from redrabbit.worktree import WorktreeError, WorktreeManager
from test_run_all_gates import (
    GREEN,
    HOOK_PAYLOAD,
    PATCH_A,
    PATCH_B,
    PATCH_C,
    PLANTED,
    RED,
    World,
)

PATCHES = [PATCH_A, PATCH_B, PATCH_C]
# What the examples gate must say about each patch when the baseline is green.
EXAMPLES_VERDICT = {PATCH_A: "CAUGHT", PATCH_B: "ESCAPED", PATCH_C: "ESCAPED"}
GUARD_FILES = {"guard/notes.txt": "alpha\n"}

gate_names = st.from_regex(r"g[a-z0-9-]{0,10}", fullmatch=True)


def code_rabbit(rid: str, pid: str, patch: str) -> CodeRabbit:
    return CodeRabbit(rid, pid, patch, "0" * 40, "claim", "situation", "planted")


def guard_rabbit(rid: str) -> GuardRabbit:
    return GuardRabbit(rid, "pg", "c", "workspace_hook", "x", dict(HOOK_PAYLOAD),
                       "forbidden_action")


class RecordingPromiseGate:
    """A promise-scoped stand-in. Records, per rabbit, the group worktree it was given."""

    scope = "promise"
    starts_process = False

    def __init__(self, name: str, reject: tuple[str, ...] = ()) -> None:
        self.name = name
        self.reject = set(reject)
        self.paths: dict[str, Path] = {}

    def accepts(self, rabbit) -> bool:
        return isinstance(rabbit, CodeRabbit) and rabbit.rabbit_id not in self.reject

    def run(self, context, rabbit):  # pragma: no cover
        raise AssertionError("not used for a promise-scoped gate")

    def run_group(self, context, rabbits):
        for r in rabbits:
            self.paths[r.rabbit_id] = Path(context.worktree)
        return {r.rabbit_id: GateAnswer("CAUGHT", self.name, reason="ok") for r in rabbits}


class ScratchGuardGate:
    """A guard-gate stand-in that works in a real scratch session. It starts no process."""

    scope = "rabbit"
    starts_process = False

    def __init__(self, name: str, reject: tuple[str, ...] = ()) -> None:
        self.name = name
        self.reject = set(reject)
        self.paths: dict[str, Path] = {}

    def accepts(self, rabbit) -> bool:
        return isinstance(rabbit, GuardRabbit) and rabbit.rabbit_id not in self.reject

    def run(self, context, rabbit):
        with guard_scratch(self.name, rabbit, context) as session:
            self.paths[rabbit.rabbit_id] = session.scratch
            answer = guard_answer(self.name, rabbit, "CAUGHT", "held")
        return session.finalize(answer)


# Feature: gates, Property 21: Generic dispatch stores one answer per accepted rabbit and gate
# **Validates: Requirements 3.7, 3.13, 3.14, 3.15, 3.16**
@settings(max_examples=10, deadline=None)
@given(
    names=st.lists(gate_names, min_size=4, max_size=4, unique=True),
    items=st.lists(
        st.tuples(st.sampled_from(["code", "guard"]), st.integers(0, 2),
                  st.integers(1, 2), st.booleans()),
        max_size=5,
    ),
    seeds=st.sampled_from([(0,), (0, 3)]),
    red=st.booleans(),
    order=st.randoms(use_true_random=False),
)
def test_property_21_generic_dispatch_one_answer_per_accepted_pair(
    names, items, seeds, red, order
):
    rabbits: list = []
    rejected: list[str] = []
    for n, (kind, patch_i, promise_i, rej) in enumerate(items):
        rid = f"r{n}"
        rabbits.append(code_rabbit(rid, f"p{promise_i}", PATCHES[patch_i]) if kind == "code"
                       else guard_rabbit(rid))
        if rej:
            rejected.append(rid)
    code_ids = [r.rabbit_id for r in rabbits if isinstance(r, CodeRabbit)]
    guard_ids = [r.rabbit_id for r in rabbits if isinstance(r, GuardRabbit)]
    by_id = {r.rabbit_id: r for r in rabbits}

    marker1 = PatchMarkerGate(reject=tuple(rejected))
    marker1.name = names[0]
    marker2 = PatchMarkerGate()
    marker2.name = names[1]
    promise = RecordingPromiseGate(names[2], tuple(rejected))
    guard = ScratchGuardGate(names[3], tuple(rejected))
    gates = [ExamplesGate(), marker1, marker2, promise, guard]
    order.shuffle(gates)

    baseline_calls: list[tuple[str, int]] = []
    real_baseline = PytestArmGate.baseline

    def spy(self, worktree, seed, timeout=None):
        baseline_calls.append((self.name, seed))
        return real_baseline(self, worktree, seed, timeout)

    tmp = Path(tempfile.mkdtemp())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(PytestArmGate, "baseline", spy)
        world = World(tmp, mp, {**(RED if red else GREEN), **GUARD_FILES})
        try:
            ledger = DrillLedger()
            from redrabbit.drill import run_all_gates

            run = run_all_gates(
                world.repo, world.sha, [(r, getattr(r, "patch", "")) for r in rabbits],
                gates, ledger, seeds=seeds, context=world.context(guard=True),
            )
            accepted_marker1 = [i for i in code_ids if i not in rejected]
            expected = {(i, "examples", s) for i in code_ids for s in seeds}
            expected |= {(i, marker1.name, 0) for i in accepted_marker1}
            expected |= {(i, marker2.name, 0) for i in code_ids}
            expected |= {(i, promise.name, 0) for i in accepted_marker1}
            expected |= {(i, guard.name, 0) for i in guard_ids if i not in rejected}
            assert set(run.answers) == expected
            assert run.retained == []

            # Verdicts: the pytest arm follows the baseline; every other gate is independent of it.
            for (rid, gate, seed), answer in run.answers.items():
                if gate == "examples":
                    want = "DID_NOT_RUN" if red else EXAMPLES_VERDICT[by_id[rid].patch]
                    assert answer.verdict == want, (rid, seed, answer.reason)
                else:
                    assert answer.verdict == "CAUGHT", (rid, gate, answer.reason)

            # Baselines: only the pytest arm, once per seed, and only when it had a rabbit.
            want_baselines = [("examples", s) for s in seeds] if code_ids else []
            assert baseline_calls == want_baselines
            assert set(ledger.baseline_answers) == set(want_baselines)

            # A non-pytest rabbit-scope gate sees a worktree holding this rabbit's patch only.
            for marker, accepted in ((marker1, accepted_marker1), (marker2, code_ids)):
                assert [c["rabbit_id"] for c in marker.calls] == accepted
                for call in marker.calls:
                    path, text = PLANTED[by_id[call["rabbit_id"]].patch]
                    assert call["path"] == path and call["text"] == text
                    assert call["status"].split() == ["M", path]
            assert live.read_live(world.repo).state == "empty"
        finally:
            world.close()
            shutil.rmtree(tmp, ignore_errors=True)


# Feature: gates, Property 22: Live entries are removed only after a confirmed removal
# **Validates: Requirements 3.7, 18.3, 18.10, 18.11, 18.12**
@settings(max_examples=10, deadline=None)
@given(
    items=st.lists(
        st.tuples(st.sampled_from(["code", "guard"]), st.integers(0, 2), st.integers(1, 2)),
        min_size=1, max_size=5,
    ),
    fail_worktrees=st.sets(st.integers(0, 6), max_size=7),
    fail_scratch=st.sets(st.integers(0, 3), max_size=4),
)
def test_property_22_live_entries_removed_only_after_confirmed_removal(
    items, fail_worktrees, fail_scratch
):
    from redrabbit.drill import run_all_gates

    rabbits = [
        code_rabbit(f"r{n}", f"p{pi}", PATCHES[ai]) if kind == "code" else guard_rabbit(f"r{n}")
        for n, (kind, ai, pi) in enumerate(items)
    ]
    marker = PatchMarkerGate()
    promise = RecordingPromiseGate("promise-rec")
    guard = ScratchGuardGate("scratch-guard")
    gates = [marker, promise, guard]

    failed: set[str] = set()
    counts = {"wt": 0, "scratch": 0}
    real_remove = WorktreeManager.remove
    real_scratch = guardscratch._scratch_removed

    def remove(self, path, repo=None):
        n = counts["wt"]
        counts["wt"] += 1
        if n in fail_worktrees:
            failed.add(str(path))
            raise WorktreeError("injected removal failure")
        return real_remove(self, path, repo)

    def scratch_removed(path):
        n = counts["scratch"]
        counts["scratch"] += 1
        if n in fail_scratch:
            failed.add(str(path))
            raise OSError("injected scratch removal failure")
        return real_scratch(path)

    tmp = Path(tempfile.mkdtemp())
    with pytest.MonkeyPatch.context() as mp:
        world = World(tmp, mp, {**GREEN, **GUARD_FILES})
        retained_paths: list[str] = []
        run = None
        try:
            mp.setattr(WorktreeManager, "remove", remove)
            mp.setattr(guardscratch, "_scratch_removed", scratch_removed)
            ledger = DrillLedger()
            run = run_all_gates(
                world.repo, world.sha, [(r, getattr(r, "patch", "")) for r in rabbits],
                gates, ledger, context=world.context(guard=True),
            )
            mp.undo()  # the real removal is back for the checks and the cleanup
            retained_paths = [e.path for e in run.retained]

            depended: dict[tuple[str, str], str] = {}
            for c in marker.calls:
                depended[(c["rabbit_id"], marker.name)] = str(c["worktree"])
            for rid, p in promise.paths.items():
                depended[(rid, promise.name)] = str(p)
            for rid, p in guard.paths.items():
                depended[(rid, guard.name)] = str(p)

            # The same paths are retained, still exist, and are still on the live list.
            assert set(retained_paths) == failed
            assert len(retained_paths) == len(set(retained_paths))
            for path in failed:
                assert Path(path).exists()
            ids = {e.id for e in run.retained}
            assert set(live.read_live(world.repo).items) == {f"{i}.live" for i in ids}
            for path in set(depended.values()) - failed:
                assert not Path(path).exists()

            # Each answer that depended on a failed path is DID_NOT_RUN and says which entry.
            for (rid, gate, seed), answer in run.answers.items():
                path = depended[(rid, gate)]
                entry = answer.detail.get("retained_live_entry")
                if path in failed:
                    assert answer.verdict == "DID_NOT_RUN"
                    assert entry is not None and entry["path"] == path
                    assert entry["id"] in ids
                else:
                    assert answer.verdict == "CAUGHT"
                    assert entry is None
            if not failed:
                world.assert_clean(ledger)
                assert run.retained == []
        finally:
            mp.undo()
            for path in failed:
                p = Path(path)
                try:
                    real_remove(WorktreeManager(), p, world.repo)
                except Exception:  # noqa: BLE001 - a scratch copy is not a worktree
                    pass
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
            if run is not None:
                for e in run.retained:
                    try:
                        live.unregister(world.repo, e.id)
                    except Exception:  # noqa: BLE001
                        pass
            try:
                live.clear_baseline(world.repo)
            except Exception:  # noqa: BLE001
                pass
            world.close()
            shutil.rmtree(tmp, ignore_errors=True)
