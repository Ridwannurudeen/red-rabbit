"""Tests for the ported pytest gates (ExamplesGate, FullSuiteGate)."""

from __future__ import annotations

from pathlib import Path

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from redrabbit.drill import DrillLedger, run_gate_with_baseline
from redrabbit.gate import PYTEST_GATES, ExamplesGate, FullSuiteGate, SeededPytestGate
from redrabbit.gateapi import Gate, GateContext
from redrabbit.records import CodeRabbit, GuardRabbit

FILES = {
    "mod.py": "VALUE = 1\n",
    "test_mod.py": "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
}


def code_rabbit(rabbit_id: str = "r1") -> CodeRabbit:
    return CodeRabbit(
        rabbit_id=rabbit_id,
        promise_id="1",
        patch="",
        patch_id="0" * 40,
        claim="c",
        situation="s",
        status="planted",
    )


def guard_rabbit() -> GuardRabbit:
    return GuardRabbit(
        rabbit_id="g1",
        promise_id="1",
        claim="c",
        target_layer="git_hook",
        target_id="pre-commit",
        payload={"args": [], "stdin": ""},
        probe_kind="forbidden_action",
    )


def norm(commands):
    """Blank the random junit file name so two runs compare equal."""
    return [
        ["--junitxml=<tmp>" if a.startswith("--junitxml=") else a for a in c]
        for c in commands
    ]


@pytest.fixture(scope="module")
def tiny_repo():
    repo, _ = make_repo(FILES)
    yield repo
    remove_tree(repo)


def test_examples_gate_agrees_with_seeded_gate(tiny_repo):
    ctx = GateContext(worktree=tiny_repo, seed=5)
    got = ExamplesGate().run(ctx, code_rabbit())
    want = SeededPytestGate().run(tiny_repo, "examples", 5, None)
    assert got.verdict == want.verdict == "ESCAPED"
    assert norm(got.commands) == norm(want.commands)
    assert got.exit_code == want.exit_code == 0
    assert got.gate == "examples"
    assert len(got.durations) == 2
    assert "passed" in got.stdout_excerpt


def test_full_gate_name_and_registry():
    assert FullSuiteGate().name == "full"
    assert set(PYTEST_GATES) == {"examples", "full"}
    assert isinstance(PYTEST_GATES["full"], Gate)
    assert PYTEST_GATES["examples"].name == "examples"


def test_accepts_only_code_rabbits():
    gate = ExamplesGate()
    assert gate.accepts(code_rabbit()) is True
    assert gate.accepts(guard_rabbit()) is False


def test_none_worktree_is_did_not_run_with_reason():
    answer = FullSuiteGate().run(GateContext(), code_rabbit())
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.gate == "full"
    assert answer.reason


def test_baseline_matches_seeded_gate(tiny_repo):
    got = PYTEST_GATES["full"].baseline(tiny_repo, 2, None)
    want = SeededPytestGate().run(tiny_repo, "full", 2, None)
    assert (got.verdict, norm(got.commands), got.exit_code) == (
        want.verdict,
        norm(want.commands),
        want.exit_code,
    )


def test_guard_rabbit_raises_type_error_before_any_worktree(monkeypatch):
    from redrabbit.worktree import WorktreeManager

    repo, sha = make_repo(FILES)
    install_containment(repo)
    touched: list[str] = []
    monkeypatch.setattr(
        WorktreeManager, "allocate_path", lambda *a, **k: touched.append("x")
    )
    ledger = DrillLedger()
    try:
        with pytest.raises(TypeError):
            run_gate_with_baseline(repo, sha, "examples", 0, [(guard_rabbit(), "")], ledger)
        assert touched == []
        assert ledger.worktree_paths == []
    finally:
        remove_tree(repo)
