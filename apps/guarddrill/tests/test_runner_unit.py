"""Unit tests of the drill runner with injected doubles (no isolation backend, no kiro-cli)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import _support
from guarddrill import credentials, isolation
from guarddrill.runner import RECORD_NAME, DrillOptions, run_drill
from redrabbit.records import GateAnswer


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    script = _support.write_standin(repo.parent / "scripts", "exit", 2)
    _support.write_hook_file(
        repo, "guard.json",
        _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"),
    )
    _support.write_agent_file(
        repo, "agent.json",
        _support.agent_config([_support.permission_rule("fs_write", ["**/.env"], "deny")]),
    )
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-out-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def _no_backend(platform, which):
    return None


def _passing(backend):
    return isolation.IsolationState("bwrap", "passed", "linux", ("launcher", "--"))


def _hook_entries(rec):
    return [e for e in rec.rabbits if e.gate in ("hook-replay", "git-hook")]


def test_no_backend_refuses_hook_pairs_and_still_drills_permission_rules(project, out_dir):
    seen = {}

    def spy(repo, base, rabbits, gates, ledger, *, context):
        seen["layers"] = {r.target_layer for r, _ in rabbits}
        seen["prefix"] = context.launcher_prefix
        from redrabbit.drill import run_all_gates
        return run_all_gates(repo, base, rabbits, gates, ledger, context=context)

    result = run_drill(
        DrillOptions(project=project, out=out_dir),
        select_backend_fn=_no_backend, run_gates_fn=spy,
    )
    assert result.exit_code == 0, result.message
    assert seen["layers"] == {"permission_rule"}
    assert seen["prefix"] == ()
    rec = result.record
    hooks = _hook_entries(rec)
    assert hooks
    for e in hooks:
        assert (e.cli, e.ide, e.outcome_source) == ("DID NOT RUN", "DID NOT RUN", "binder")
        assert e.reason == "no isolation backend"
    perm = [e for e in rec.rabbits if e.gate == "permission-rule"]
    assert perm and all(e.outcome_source == "gate" for e in perm)
    assert rec.isolation["self_test"] == "unavailable"
    assert (out_dir / RECORD_NAME).is_file()
    assert not (project / ".kiro" / "out").exists()


def test_engine_without_prefix_refuses_even_with_passing_self_test(project, out_dir):
    result = run_drill(
        DrillOptions(project=project, out=out_dir, rules=(".kiro/agents/agent.json#rule0",)),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing,
        engine_accepts_prefix=lambda: False,
    )
    assert result.exit_code == 0, result.message
    assert result.record.rabbits
    assert all(e.gate == "permission-rule" for e in result.record.rabbits)


def test_prefix_passed_and_timed_out_pair_is_did_not_run(project, out_dir):
    captured = {}

    def fake(repo, base, rabbits, gates, ledger, *, context):
        captured["prefix"] = context.launcher_prefix
        captured["guard_root"] = context.guard_root
        captured["timeout"] = context.timeout
        answers = {}
        for rabbit, _ in rabbits:
            assert rabbit.target_layer == "workspace_hook"
            answers[(rabbit.rabbit_id, "hook-replay", 0)] = GateAnswer(
                verdict="DID_NOT_RUN", gate="hook-replay", reason="timed out after 1s")
        return SimpleNamespace(answers=answers)

    result = run_drill(
        DrillOptions(project=project, out=out_dir, timeout=1, rules=(".kiro/hooks/guard.json#guard",)),
        select_backend_fn=lambda p, w: "bwrap", self_test_fn=_passing,
        engine_accepts_prefix=lambda: True, run_gates_fn=fake,
    )
    assert result.exit_code == 0, result.message
    assert captured["prefix"] == ("launcher", "--")
    assert captured["timeout"] == 1
    assert Path(captured["guard_root"]) == project
    entries = result.record.rabbits
    assert entries and all(e.timed_out and e.cli == "DID NOT RUN" for e in entries)


def test_credential_env_is_set_during_run_and_restored(project, out_dir, monkeypatch):
    monkeypatch.setenv("RRGD_TEST_VAR", "original")
    seen = {}

    def fake(repo, base, rabbits, gates, ledger, *, context):
        seen["during"] = os.environ.get("RRGD_TEST_VAR")
        return SimpleNamespace(answers={})

    result = run_drill(
        DrillOptions(project=project, out=out_dir, credential_env=("RRGD_TEST_VAR",)),
        select_backend_fn=_no_backend, run_gates_fn=fake,
    )
    assert result.exit_code == 0, result.message
    assert seen["during"].startswith(credentials.PREFIX)
    assert os.environ["RRGD_TEST_VAR"] == "original"
    assert result.record.credential_env == ("RRGD_TEST_VAR",)


def test_output_folder_inside_project_is_refused_and_nothing_is_written(project):
    out = project / "drill-out"
    result = run_drill(DrillOptions(project=project, out=out), select_backend_fn=_no_backend)
    assert result.exit_code == 1
    assert not out.exists()


def test_project_change_during_run_exits_1_and_keeps_record(project, out_dir):
    def fake(repo, base, rabbits, gates, ledger, *, context):
        (project / "intruder.txt").write_text("x", encoding="utf-8")
        return SimpleNamespace(answers={})

    result = run_drill(
        DrillOptions(project=project, out=out_dir),
        select_backend_fn=_no_backend, run_gates_fn=fake,
    )
    assert result.exit_code == 1
    assert "intruder.txt" in result.changed_paths
    assert (out_dir / RECORD_NAME).is_file()


def test_missing_containment_exits_1_without_creating_out_folder(out_dir):
    bare = _support.make_git_repo(install_containment=False)
    try:
        result = run_drill(DrillOptions(project=bare, out=out_dir), select_backend_fn=_no_backend)
        assert result.exit_code == 1
        assert result.message
        assert not out_dir.exists()
    finally:
        _support.remove_tempdir(bare.parent)


def test_rabbit_ids_are_stable_across_two_runs(project, out_dir):
    first = run_drill(DrillOptions(project=project, out=out_dir / "a"), select_backend_fn=_no_backend)
    second = run_drill(DrillOptions(project=project, out=out_dir / "b"), select_backend_fn=_no_backend)
    assert [e.rabbit_id for e in first.record.rabbits] == [e.rabbit_id for e in second.record.rabbits]


def test_cases_from_runs_exactly_the_recorded_pairs(project, out_dir):
    first = run_drill(DrillOptions(project=project, out=out_dir / "a"), select_backend_fn=_no_backend)
    narrowed = run_drill(
        DrillOptions(project=project, out=out_dir / "b", cases_from=first.record_path,
                     rules=(".kiro/agents/agent.json#rule0",)),
        select_backend_fn=_no_backend,
    )
    assert narrowed.exit_code == 0, narrowed.message
    want = [(e.case_id, e.rule_id) for e in first.record.rabbits if e.rule_id == ".kiro/agents/agent.json#rule0"]
    assert want
    assert [(e.case_id, e.rule_id) for e in narrowed.record.rabbits] == want
