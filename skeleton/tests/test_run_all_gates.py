"""Example tests for drill.run_all_gates (task 11.2).

Every test uses a real temporary git repository with containment installed (unless the
test is about the missing containment). The reviewer is the stand-in script and the guard
hooks are stand-ins; no test starts kiro-cli.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from _gitutil import find_sh, git, install_containment, make_repo, remove_tree
from _standins import (
    REVIEWER_STANDIN,
    PatchMarkerGate,
    githook_script,
    hook_files,
    standin_command,
)
from redrabbit import containment, githooks, live
from redrabbit import gate as gate_module
from redrabbit import guardscratch
from redrabbit.drill import NO_GUARD_ROOT, DrillLedger, GateRun, run_all_gates
from redrabbit.gate import ExamplesGate, FullSuiteGate, PytestArmGate
from redrabbit.gateapi import GateContext
from redrabbit.githookgate import GitHookGate
from redrabbit.headcount import run_headcount
from redrabbit.hookreplay import HookReplayGate
from redrabbit.permissionrule import PermissionRuleGate
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    GuardRabbit,
    ScratchEdit,
)
from redrabbit.reviewer import ReviewerGate
from redrabbit.worktree import WorktreeError, WorktreeManager

GREEN = {
    "mod.py": "VALUE = 1\n",
    "other.py": "OTHER = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
}
RED = {**GREEN, "test_red.py": "def test_red():\n    assert False\n"}

PATCH_A = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
PATCH_B = "--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 1  # same\n"
PATCH_C = "--- a/other.py\n+++ b/other.py\n@@ -1 +1 @@\n-OTHER = 1\n+OTHER = 2\n"
PATCH_BROKEN = "--- a/missing.py\n+++ b/missing.py\n@@ -1 +1 @@\n-x\n+y\n"
PLANTED = {PATCH_A: ("mod.py", "VALUE = 2\n"), PATCH_B: ("mod.py", "VALUE = 1  # same\n"),
           PATCH_C: ("other.py", "OTHER = 2\n")}


def code(rid: str, pid: str, patch: str) -> CodeRabbit:
    return CodeRabbit(rid, pid, patch, "0" * 40, "claim", "situation", "planted")


def temp_leftovers() -> set[str]:
    return {n for n in os.listdir(tempfile.gettempdir()) if n.startswith("redrabbit-")}


def worktree_count(repo: Path) -> int:
    return git(repo, "worktree", "list", "--porcelain").stdout.count("worktree ")


class World:
    def __init__(self, tmp: Path, monkeypatch, files=GREEN, install: bool = True) -> None:
        self.tmp = tmp
        self.repo, self.sha = make_repo(files)
        if install:
            install_containment(self.repo)
        self.standin = tmp / "reviewer_standin.py"
        self.standin.write_text(REVIEWER_STANDIN, encoding="utf-8")
        self.out = tmp / "reviewer-out.jsonl"
        monkeypatch.setenv("RR_STANDIN_OUT", str(self.out))
        monkeypatch.setenv("RR_STANDIN_MODE", "all-caught")

    def context(self, guard: bool = False) -> GateContext:
        return GateContext(
            guard_root=(self.repo / "guard") if guard else None,
            timeout=120,
            promise_texts={"p1": "PROMISE-ONE", "p2": "PROMISE-TWO"},
            kiro_cli=[sys.executable, str(self.standin)],
            posix_shell=find_sh() if guard else None,
        )

    def run(self, rabbits, gates, guard: bool = False, ledger: DrillLedger | None = None):
        ledger = ledger if ledger is not None else DrillLedger()
        run = run_all_gates(
            self.repo, self.sha, [(r, getattr(r, "patch", "")) for r in rabbits], gates,
            ledger, context=self.context(guard),
        )
        return run, ledger

    def reviewer_launches(self) -> list[dict]:
        if not self.out.exists():
            return []
        with open(self.out, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]

    def assert_clean(self, ledger: DrillLedger) -> None:
        assert live.read_live(self.repo).state == "empty"
        assert not live._baseline_path(self.repo).exists()
        assert not any(Path(p).exists() for p in ledger.worktree_paths)
        assert worktree_count(self.repo) == 1

    def headcount(self, rabbits, ledger: DrillLedger):
        drill = DrillRecord(
            base_commit=self.sha, spec_file="", spec_hash="", rabbits=list(rabbits),
            answers={}, baseline_answers={}, worktree_paths=list(ledger.worktree_paths),
            planted_count=ledger.planted_count, started_at="", ended_at="", commands=[],
            python_version="", pytest_version="", hypothesis_version="", git_version="",
            reviewer_answers_present=False,
        )
        return run_headcount(self.repo, drill)

    def close(self) -> None:
        remove_tree(self.repo)


@pytest.fixture
def make_world(tmp_path, monkeypatch):
    worlds: list[World] = []

    def build(files=GREEN, install: bool = True) -> World:
        folder = tmp_path / f"w{len(worlds)}"
        folder.mkdir()
        world = World(folder, monkeypatch, files, install)
        worlds.append(world)
        return world

    yield build
    for world in worlds:
        world.close()


def verdicts(run: GateRun, gate: str) -> dict[str, str]:
    return {rid: a.verdict for (rid, g, _), a in run.answers.items() if g == gate}


# ------------------------------------------------------------------ the plain drill


def test_examples_full_and_reviewer_on_two_code_rabbits(make_world):
    world = make_world()
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_B)]
    run, ledger = world.run(rabbits, [ExamplesGate(), FullSuiteGate(), ReviewerGate()])

    assert set(run.answers) == {
        (rid, gate, 0) for rid in ("r1", "r2") for gate in ("examples", "full", "reviewer")
    }
    assert verdicts(run, "examples") == {"r1": "CAUGHT", "r2": "ESCAPED"}
    assert verdicts(run, "full") == {"r1": "CAUGHT", "r2": "ESCAPED"}
    assert verdicts(run, "reviewer") == {"r1": "CAUGHT", "r2": "CAUGHT"}
    assert run.retained == []
    assert run.reviewer_settings is not None
    assert run.reviewer_settings.agent_name == "red-rabbit-reviewer"
    assert set(ledger.baseline_answers) == {("examples", 0), ("full", 0)}
    assert ledger.planted_ids == {"r1", "r2"}
    world.assert_clean(ledger)
    assert world.headcount(rabbits, ledger).leftover_worktrees == []


# ------------------------------------------------------------------ generic dispatch


def test_patch_marker_gets_one_planted_worktree_per_rabbit(make_world, monkeypatch):
    world = make_world()
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_B), code("r3", "p2", PATCH_C)]
    marker = PatchMarkerGate()
    baseline_calls: list[str] = []
    real_baseline = PytestArmGate.baseline

    def spy(self, worktree, seed, timeout=None):
        baseline_calls.append(self.name)
        return real_baseline(self, worktree, seed, timeout)

    monkeypatch.setattr(PytestArmGate, "baseline", spy)
    run, ledger = world.run(rabbits, [ExamplesGate(), marker, ReviewerGate()])

    keys = {k for k in run.answers if k[1] == "patch-marker"}
    assert keys == {(rid, "patch-marker", 0) for rid in ("r1", "r2", "r3")}
    assert [c["rabbit_id"] for c in marker.calls] == ["r1", "r2", "r3"]
    for call, rabbit in zip(marker.calls, rabbits):
        path, text = PLANTED[rabbit.patch]
        assert call["path"] == path and call["text"] == text
        assert call["status"].split() == ["M", path]  # this rabbit's patch only
        on_list = {name: wt for name, wt in call["entries"].items()
                   if Path(wt) == call["worktree"]}
        assert len(on_list) == 1 and next(iter(on_list)).startswith("patch-marker-")
        assert not call["worktree"].exists()
    assert set(verdicts(run, "patch-marker").values()) == {"CAUGHT"}
    assert baseline_calls == ["examples"]
    assert len(world.reviewer_launches()) == 2  # promises p1 and p2
    assert verdicts(run, "reviewer") == {"r1": "CAUGHT", "r2": "CAUGHT", "r3": "CAUGHT"}
    world.assert_clean(ledger)


def test_patch_that_does_not_apply_is_not_given_to_the_gate(make_world):
    world = make_world()
    marker = PatchMarkerGate()
    rabbits = [code("good", "p1", PATCH_A), code("bad", "p1", PATCH_BROKEN)]
    run, ledger = world.run(rabbits, [marker])

    assert [c["rabbit_id"] for c in marker.calls] == ["good"]
    assert run.answers[("good", "patch-marker", 0)].verdict == "CAUGHT"
    bad = run.answers[("bad", "patch-marker", 0)]
    assert bad.verdict == "DID_NOT_RUN"
    assert set(ledger.plant_errors) == {"bad"}
    assert ledger.plant_errors["bad"] in bad.reason
    assert ledger.planted_ids == {"good"}
    world.assert_clean(ledger)


def test_red_examples_baseline_leaves_other_gates_unchanged(make_world):
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_B)]
    outcomes = []
    for files in (GREEN, RED):
        world = make_world(files)
        marker = PatchMarkerGate()
        run, ledger = world.run(rabbits, [ExamplesGate(), marker, ReviewerGate()])
        outcomes.append((run, ledger))
        world.assert_clean(ledger)
    green, red = outcomes
    assert set(verdicts(red[0], "examples").values()) == {"DID_NOT_RUN"}
    assert set(verdicts(green[0], "examples").values()) != {"DID_NOT_RUN"}
    for gate in ("patch-marker", "reviewer"):
        for rid in ("r1", "r2"):
            a, b = green[0].answers[(rid, gate, 0)], red[0].answers[(rid, gate, 0)]
            assert (a.verdict, a.reason) == (b.verdict, b.reason)
    assert red[1].skipped_ids == {"r1", "r2"}


def test_gate_that_rejects_a_rabbit_stores_nothing_for_it(make_world):
    world = make_world()
    marker = PatchMarkerGate(reject=("r2",))
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_B)]
    run, ledger = world.run(rabbits, [marker])
    assert set(run.answers) == {("r1", "patch-marker", 0)}
    assert [c["rabbit_id"] for c in marker.calls] == ["r1"]
    assert len(ledger.worktree_paths) == 1
    world.assert_clean(ledger)


# ------------------------------------------------------------------ retained entries


def test_unconfirmed_removal_is_retained_and_the_drill_returns(make_world, monkeypatch):
    world = make_world()
    marker = PatchMarkerGate()
    real_remove = WorktreeManager.remove

    def remove(self, path, repo=None):
        if len(marker.calls) >= 2 and Path(path) == marker.calls[1]["worktree"]:
            raise WorktreeError("remove failed")
        return real_remove(self, path, repo)

    monkeypatch.setattr(WorktreeManager, "remove", remove)
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_C)]
    run, ledger = world.run(rabbits, [marker])
    stuck = marker.calls[1]["worktree"]
    try:
        assert run.answers[("r1", "patch-marker", 0)].verdict == "CAUGHT"
        failed = run.answers[("r2", "patch-marker", 0)]
        assert failed.verdict == "DID_NOT_RUN"
        entry = failed.detail["retained_live_entry"]
        assert entry["path"] == str(stuck)
        assert failed.detail["gathered"]["verdict"] == "CAUGHT"
        assert [(e.id, e.path) for e in run.retained] == [(entry["id"], entry["path"])]
        assert live.read_live(world.repo).items == [f"{entry['id']}.live"]
        assert stuck.exists()
    finally:
        monkeypatch.undo()
        WorktreeManager().remove(stuck, world.repo)
        for e in run.retained:
            live.unregister(world.repo, e.id)
        live.clear_baseline(world.repo)


# ------------------------------------------------------------------ guard rabbits


HOOK_PAYLOAD = {"hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
                "tool_input": {"command": "git push --force"}, "cwd": "${workspace}"}
PERM_PAYLOAD = {"tool_name": "read_file", "tool_input": {"path": ".env"}}
GIT_PAYLOAD = {"args": ["origin", "url"], "stdin": "refs/heads/x 0 refs/heads/x 0\n"}


def guard_repo_files(tmp: Path) -> dict[str, str]:
    files = dict(GREEN)
    files["guard/notes.txt"] = "alpha\n"
    for name, code_ in (("hook-held", 2), ("hook-open", 0)):
        command = standin_command("exit", tmp / f"{name}.json", str(code_))
        for rel, text in hook_files(command, name).items():
            files[f"guard/{rel}"] = text
    files["guard/.kiro/agents/strict.json"] = json.dumps(
        {"name": "strict", "permissions": {"rules": [
            {"effect": "deny", "capability": "fs_read", "match": ["**"]}]}})
    files["guard/.kiro/agents/loose.json"] = json.dumps(
        {"name": "loose", "permissions": {"rules": []}})
    return files


def guard_rabbits(world: World, tmp: Path) -> list[tuple[GuardRabbit, str, str]]:
    """(rabbit, gate name, expected verdict) for one rabbit per layer and outcome."""
    # The gate runs the team's hook, not Red Rabbit's own: give the repository a team
    # pre-push hook (where containment install keeps it) for the rabbits to edit.
    original = "#!/bin/sh\nexit 0\n"
    path = githooks.hooks_dir(world.repo) / f"pre-push{githooks.USER_SUFFIX}"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(original)

    def git_rabbit(rid: str, exit_code: int) -> GuardRabbit:
        text = githook_script(tmp / f"{rid}.txt", exit_code)
        edit = ScratchEdit("replace_text", ".rr-git-hooks/pre-push", original, text)
        return GuardRabbit(rid, "pg", "c", "git_hook", "pre-push", dict(GIT_PAYLOAD),
                           "forbidden_action", scratch_edits=[edit])

    def hook(rid: str, target: str) -> GuardRabbit:
        return GuardRabbit(rid, "pg", "c", "workspace_hook", target, dict(HOOK_PAYLOAD),
                           "forbidden_action")

    def perm(rid: str, target: str) -> GuardRabbit:
        return GuardRabbit(rid, "pg", "c", "permission_rule", target, dict(PERM_PAYLOAD),
                           "forbidden_action")

    return [
        (hook("g-hook-held", "hook-held"), "hook-replay", "CAUGHT"),
        (hook("g-hook-open", "hook-open"), "hook-replay", "ESCAPED"),
        (perm("g-perm-strict", "strict"), "permission-rule", "CAUGHT"),
        (perm("g-perm-loose", "loose"), "permission-rule", "ESCAPED"),
        (git_rabbit("g-git-held", 1), "git-hook", "CAUGHT"),
        (git_rabbit("g-git-open", 0), "git-hook", "ESCAPED"),
    ]


LAYER_OF = {"hook-replay": "workspace_hook", "permission-rule": "permission_rule",
            "git-hook": "git_hook"}


def test_guard_rabbits_on_each_layer_in_a_protected_repository(make_world, tmp_path):
    world = make_world(guard_repo_files(tmp_path))
    containment.verify(world.repo)  # installed by the fixture
    cases = guard_rabbits(world, tmp_path)
    gates = [HookReplayGate(), PermissionRuleGate(), GitHookGate()]
    before = temp_leftovers()
    run, ledger = world.run([c[0] for c in cases], gates, guard=True)

    assert set(run.answers) == {(r.rabbit_id, gate, 0) for r, gate, _ in cases}
    for rabbit, gate, expected in cases:
        answer = run.answers[(rabbit.rabbit_id, gate, 0)]
        assert answer.verdict == expected, (rabbit.rabbit_id, answer.reason)
        assert answer.detail["layer"] == LAYER_OF[gate]
    assert run.retained == [] and run.reviewer_settings is None
    assert ledger.worktree_paths == []
    assert live.read_live(world.repo).state == "empty"
    assert temp_leftovers() == before
    containment.verify(world.repo)


def test_mixed_drill_with_code_and_guard_rabbits_and_all_seven_gates(make_world, tmp_path):
    world = make_world(guard_repo_files(tmp_path))
    cases = guard_rabbits(world, tmp_path)
    code_rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_B)]
    gates = [ExamplesGate(), FullSuiteGate(), ReviewerGate(), PatchMarkerGate(),
             HookReplayGate(), PermissionRuleGate(), GitHookGate()]
    assert len({g.name for g in gates}) == 7
    run, ledger = world.run(code_rabbits + [c[0] for c in cases], gates, guard=True)

    expected = {(rid, g, 0) for rid in ("r1", "r2")
                for g in ("examples", "full", "reviewer", "patch-marker")}
    expected |= {(r.rabbit_id, gate, 0) for r, gate, _ in cases}
    assert set(run.answers) == expected
    assert verdicts(run, "examples") == {"r1": "CAUGHT", "r2": "ESCAPED"}
    for rabbit, gate, verdict in cases:
        assert run.answers[(rabbit.rabbit_id, gate, 0)].verdict == verdict
    assert run.retained == [] and run.reviewer_settings is not None
    world.assert_clean(ledger)
    world.headcount(code_rabbits, ledger)


def test_guard_rabbit_without_guard_root_did_not_run(make_world):
    world = make_world()
    rabbit = GuardRabbit("g", "pg", "c", "workspace_hook", "x", dict(HOOK_PAYLOAD),
                         "forbidden_action")
    run, ledger = world.run([rabbit], [HookReplayGate()], guard=False)
    answer = run.answers[("g", "hook-replay", 0)]
    assert answer.verdict == "DID_NOT_RUN" and answer.reason == NO_GUARD_ROOT
    assert ledger.worktree_paths == []


# ------------------------------------------------------------------ names and containment


def test_duplicate_gate_names_raise(make_world):
    world = make_world()
    with pytest.raises(ValueError, match="examples"):
        world.run([code("r1", "p1", PATCH_A)], [ExamplesGate(), ExamplesGate()])


@pytest.mark.parametrize("bad", ["Bad", "1x", "a_b", "a" * 33])
def test_invalid_gate_names_raise_before_any_work(make_world, monkeypatch, bad):
    world = make_world()
    calls: list[str] = []

    def counting(label, real):
        def wrapper(*args, **kwargs):
            calls.append(label)
            return real(*args, **kwargs)
        return wrapper

    monkeypatch.setattr(containment, "verify", counting("verify", containment.verify))
    monkeypatch.setattr(live, "register", counting("register", live.register))
    monkeypatch.setattr(WorktreeManager, "allocate_path",
                        staticmethod(counting("allocate", WorktreeManager.allocate_path)))
    monkeypatch.setattr(gate_module, "run_contained",
                        counting("run_contained", gate_module.run_contained))
    monkeypatch.setattr(guardscratch, "run_contained",
                        counting("run_contained", guardscratch.run_contained))
    named = PatchMarkerGate()
    named.name = bad
    with pytest.raises(ValueError) as exc:
        world.run([code("r1", "p1", PATCH_A)], [ExamplesGate(), named])
    assert bad in str(exc.value)
    assert calls == []


@pytest.mark.parametrize("factory", [ExamplesGate, PatchMarkerGate])
def test_code_rabbits_without_containment_raise_before_any_worktree(
    make_world, monkeypatch, factory
):
    world = make_world(install=False)
    allocated: list[int] = []
    real = WorktreeManager.allocate_path
    monkeypatch.setattr(
        WorktreeManager, "allocate_path",
        staticmethod(lambda *a, **k: (allocated.append(1), real(*a, **k))[1]),
    )
    ledger = DrillLedger()
    with pytest.raises(containment.ContainmentError):
        world.run([code("r1", "p1", PATCH_A)], [factory()], ledger=ledger)
    assert allocated == [] and ledger.worktree_paths == []
    assert worktree_count(world.repo) == 1


def test_guard_repository_without_containment_raises_before_any_scratch(make_world, tmp_path):
    world = make_world(guard_repo_files(tmp_path), install=False)
    rabbit = GuardRabbit("g", "pg", "c", "workspace_hook", "hook-held", dict(HOOK_PAYLOAD),
                         "forbidden_action")
    before = temp_leftovers()
    with pytest.raises(containment.ContainmentError):
        world.run([rabbit], [HookReplayGate()], guard=True)
    assert temp_leftovers() == before
    assert worktree_count(world.repo) == 1


# ------------------------------------------------------------------ group stubs


class GroupStub:
    name = "group-stub"
    scope = "promise"
    starts_process = False

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.calls = 0

    def accepts(self, rabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def run(self, context, rabbit):  # pragma: no cover - never called for a promise gate
        raise AssertionError("run is not used for a promise-scoped gate")

    def run_group(self, context, rabbits):
        self.calls += 1
        ok = {r.rabbit_id: GateAnswer("CAUGHT", self.name, reason="ok") for r in rabbits}
        if self.mode == "omit":
            ok.pop(rabbits[1].rabbit_id)
            return ok
        if self.mode == "outsider":
            ok["zz-outsider"] = GateAnswer("CAUGHT", self.name, reason="ok")
            return ok
        raise RuntimeError("stub crashed")


@pytest.mark.parametrize("mode", ["omit", "outsider", "raise"])
def test_group_stub_answers_are_checked(make_world, mode):
    world = make_world()
    stub = GroupStub(mode)
    rabbits = [code("r1", "p1", PATCH_A), code("r2", "p1", PATCH_C)]
    run, ledger = world.run(rabbits, [stub])
    assert stub.calls == 1
    assert set(run.answers) == {("r1", "group-stub", 0), ("r2", "group-stub", 0)}
    r1, r2 = run.answers[("r1", "group-stub", 0)], run.answers[("r2", "group-stub", 0)]
    if mode == "omit":
        assert r1.verdict == "CAUGHT"
        assert r2.verdict == "DID_NOT_RUN" and "no valid answer for r2" in r2.reason
    elif mode == "outsider":
        assert (r1.verdict, r2.verdict) == ("CAUGHT", "CAUGHT")
    else:
        for answer in (r1, r2):
            assert answer.verdict == "DID_NOT_RUN" and "stub crashed" in answer.reason
    world.assert_clean(ledger)
