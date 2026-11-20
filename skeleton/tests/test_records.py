"""Example tests for redrabbit.records."""

from __future__ import annotations

import copy
import json
import subprocess

import pytest

from redrabbit.records import (
    DrillRecord,
    GateAnswer,
    Rabbit,
    SeedWarning,
    drill_record_from_dict,
    drill_record_to_dict,
    rabbit_from_dict,
    rabbit_to_dict,
)

DIFF = (
    "diff --git a/calc.py b/calc.py\n"
    "--- a/calc.py\n"
    "+++ b/calc.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def add(a, b):\n"
    "-    return a + b\n"
    "+    return a - b\n"
)


def _git_patch_id(diff: str) -> str:
    proc = subprocess.run(
        ["git", "patch-id", "--stable"],
        input=diff,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.split()[0]


def make_rabbit(rabbit_id: str = "r1", promise_id: str = "AC-1", patch: str = DIFF) -> Rabbit:
    return Rabbit(
        rabbit_id=rabbit_id,
        promise_id=promise_id,
        patch=patch,
        patch_id=_git_patch_id(patch),
        claim="add subtracts instead of adding",
        situation="calc.add",
        status="witnessed",
    )


def make_answer(seed: int, arm: str = "examples", verdict: str = "CAUGHT") -> GateAnswer:
    return GateAnswer(
        verdict=verdict,  # type: ignore[arg-type]
        gate=arm,
        commands=[["python", "-m", "pytest", "--collect-only"], ["python", "-m", "pytest"]],
        exit_code=1 if verdict == "CAUGHT" else 0,
        duration_seconds=1.5,
        durations=[0.5, 1.0],
        detail={
            "seed": seed,
            "arm": arm,
            "tests_selected": 3,
            "tests_executed": 3,
            "failing_test_ids": ["tests/test_calc.py::test_add"] if verdict == "CAUGHT" else [],
            "warnings": [{"test_id": "tests/test_calc.py::test_x", "reason": "explicit seed"}],
        },
    )


def make_drill(rabbits: list[Rabbit] | None = None, seeds: tuple[int, ...] = (0,)) -> DrillRecord:
    rabbits = rabbits if rabbits is not None else [make_rabbit("r1"), make_rabbit("r2", "AC-2")]
    answers = {}
    for r in rabbits:
        for seed in seeds:
            answers[(r.rabbit_id, "examples", seed)] = make_answer(seed)
    baseline = {("examples", seed): make_answer(seed, verdict="ESCAPED") for seed in seeds}
    return DrillRecord(
        base_commit="a" * 40,
        spec_file="specs/x/requirements.md",
        spec_hash="b" * 64,
        rabbits=rabbits,
        answers=answers,
        baseline_answers=baseline,
        worktree_paths=["/tmp/wt1", "/tmp/wt2"],
        planted_count=len(rabbits),
        started_at="2026-01-01T10:00:00+00:00",
        ended_at="2026-01-01T10:05:00+00:00",
        commands=[["git", "worktree", "add", "x"], ["python", "-m", "pytest"]],
        python_version="3.12.0",
        pytest_version="8.0.0",
        hypothesis_version="6.150.0",
        git_version="2.45.0",
        reviewer_answers_present=False,
    )


def roundtrip(dr: DrillRecord) -> DrillRecord:
    return drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(dr))))


def test_rabbit_roundtrip_every_field():
    r = make_rabbit()
    back = rabbit_from_dict(json.loads(json.dumps(rabbit_to_dict(r))))
    assert back.rabbit_id == r.rabbit_id
    assert back.promise_id == r.promise_id
    assert back.patch == r.patch
    assert back.patch_id == r.patch_id
    assert back.claim == r.claim
    assert back.situation == r.situation
    assert back.status == r.status
    assert back == r


def test_drill_record_two_rabbits_two_answers_roundtrip():
    dr = make_drill(seeds=(0,))
    assert len(dr.rabbits) == 2 and len(dr.answers) == 2
    assert roundtrip(dr) == dr


def test_rabbit_from_dict_missing_key_raises():
    d = rabbit_to_dict(make_rabbit())
    del d["claim"]
    with pytest.raises(ValueError, match="claim"):
        rabbit_from_dict(d)


def test_answers_reconstructed_with_tuple_keys():
    dr = make_drill(seeds=(0, 1))
    back = roundtrip(dr)
    assert set(back.answers) == {
        ("r1", "examples", 0),
        ("r1", "examples", 1),
        ("r2", "examples", 0),
        ("r2", "examples", 1),
    }
    assert set(back.baseline_answers) == {("examples", 0), ("examples", 1)}
    assert back.answers[("r2", "examples", 1)].seed == 1


def test_full_record_two_seeds_timestamps_versions_roundtrip():
    dr = make_drill(rabbits=[make_rabbit("r1")], seeds=(3, 4))
    back = roundtrip(dr)
    assert back == dr
    assert back.started_at == "2026-01-01T10:00:00+00:00"
    assert back.ended_at == "2026-01-01T10:05:00+00:00"
    assert (back.python_version, back.pytest_version) == ("3.12.0", "8.0.0")
    assert (back.hypothesis_version, back.git_version) == ("6.150.0", "2.45.0")


def test_drill_record_from_dict_missing_base_commit_raises():
    d = drill_record_to_dict(make_drill())
    del d["base_commit"]
    with pytest.raises(ValueError, match="base_commit"):
        drill_record_from_dict(d)


def test_reviewer_answers_present_false_after_load():
    raw = json.dumps(drill_record_to_dict(make_drill()))
    assert drill_record_from_dict(json.loads(raw)).reviewer_answers_present is False


def test_answers_serialised_as_list_not_dict():
    d = drill_record_to_dict(make_drill())
    assert isinstance(d["answers"], list)
    assert isinstance(d["baseline_answers"], list)
    assert set(d["answers"][0]) == {"rabbit_id", "gate", "seed", "answer"}
    json.dumps(d)  # must be JSON-serialisable without tuple keys


def test_commands_is_list_of_nonempty_string_lists():
    back = roundtrip(make_drill())
    assert isinstance(back.commands, list) and back.commands
    for cmd in back.commands:
        assert isinstance(cmd, list)
        assert len(cmd) >= 1
        assert all(isinstance(x, str) for x in cmd)


def test_patch_id_matches_git_patch_id_stable():
    expected = _git_patch_id(DIFF)
    r = make_rabbit()
    assert r.patch_id == expected
    back = rabbit_from_dict(rabbit_to_dict(r))
    assert back.patch_id == expected
    assert back.patch_id == _git_patch_id(back.patch)


def test_same_promise_id_different_rabbit_ids_kept_separate():
    a = make_rabbit("r1", "AC-1")
    b = make_rabbit("r2", "AC-1")
    dr = make_drill(rabbits=[a, b])
    back = roundtrip(dr)
    assert [r.rabbit_id for r in back.rabbits] == ["r1", "r2"]
    assert {r.promise_id for r in back.rabbits} == {"AC-1"}
    assert {k[0] for k in back.answers} == {"r1", "r2"}
    assert len(back.answers) == 2


def test_malformed_values_raise_value_error():
    d = drill_record_to_dict(make_drill())
    bad = copy.deepcopy(d)
    bad["planted_count"] = "two"
    with pytest.raises(ValueError):
        drill_record_from_dict(bad)
    bad = copy.deepcopy(d)
    bad["rabbits"][0]["status"] = "bogus"
    with pytest.raises(ValueError):
        drill_record_from_dict(bad)


@pytest.mark.parametrize("bad", ["", "ABC123", "xyz", "abc 123", "abc\n", "0x1f"])
def test_rabbit_from_dict_rejects_patch_id_that_is_not_lowercase_hex(bad):
    d = rabbit_to_dict(make_rabbit())
    d["patch_id"] = bad
    with pytest.raises(ValueError, match="patch_id"):
        rabbit_from_dict(d)


@pytest.mark.parametrize("bad", ["two\nlines", "carriage\rreturn", "crlf\r\nend", "\n"])
def test_rabbit_from_dict_rejects_multiline_claim(bad):
    d = rabbit_to_dict(make_rabbit())
    d["claim"] = bad
    with pytest.raises(ValueError, match="claim"):
        rabbit_from_dict(d)


@pytest.mark.parametrize("bad", ["", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 39 + "\n"])
def test_drill_record_from_dict_rejects_base_commit_that_is_not_40_hex(bad):
    d = drill_record_to_dict(make_drill())
    d["base_commit"] = bad
    with pytest.raises(ValueError, match="base_commit"):
        drill_record_from_dict(d)


def test_plant_errors_and_skipped_ids_roundtrip():
    dr = make_drill()
    dr.plant_errors = {"r1": "git apply failed: nope"}
    dr.skipped_rabbit_ids = ["r2"]
    back = roundtrip(dr)
    assert back.plant_errors == {"r1": "git apply failed: nope"}
    assert back.skipped_rabbit_ids == ["r2"]
    assert back == dr


def test_malformed_plant_errors_raise_value_error():
    d = drill_record_to_dict(make_drill())
    d["plant_errors"] = {"r1": 5}
    with pytest.raises(ValueError, match="plant_errors"):
        drill_record_from_dict(d)

# --- rabbit id validation (AC-46) ---------------------------------------------


@pytest.mark.parametrize("bad", ["a/b", "a\\b", "a b", "a*", "..", ".hidden", "", "-x", "a" * 129])
def test_rabbit_from_dict_rejects_bad_ids(bad):
    d = rabbit_to_dict(make_rabbit())
    d["rabbit_id"] = bad
    with pytest.raises(ValueError):
        rabbit_from_dict(d)


@pytest.mark.parametrize("good", ["AC-3", "r1.2_x", "a" * 128, "0"])
def test_rabbit_from_dict_accepts_good_ids(good):
    d = rabbit_to_dict(make_rabbit())
    d["rabbit_id"] = good
    assert rabbit_from_dict(d).rabbit_id == good


# --- remote_snapshot (AC-40) --------------------------------------------------


def test_remote_snapshot_two_remotes_roundtrip():
    dr = make_drill()
    dr.remote_snapshot = {
        "origin": {"refs/heads/main": "a" * 40, "refs/tags/v1": "b" * 40},
        "backup": {"refs/heads/main": "c" * 40},
    }
    assert roundtrip(dr) == dr
    assert roundtrip(dr).remote_snapshot == dr.remote_snapshot


@pytest.mark.parametrize(
    "bad",
    [[], "origin", {"origin": []}, {"origin": "x"}, {"origin": {"refs/heads/m": 5}},
     {"origin": {"refs/heads/m": None}}],
)
def test_remote_snapshot_malformed_raises_value_error(bad):
    d = drill_record_to_dict(make_drill())
    d["remote_snapshot"] = bad
    with pytest.raises(ValueError):
        drill_record_from_dict(d)


def test_record_without_remote_snapshot_loads_empty():
    d = drill_record_to_dict(make_drill())
    del d["remote_snapshot"]
    assert drill_record_from_dict(d).remote_snapshot == {}


# ---------------------------------------------------------------------------
# Task 2.2: answers per gate, reviewer settings
# ---------------------------------------------------------------------------

from redrabbit.records import GuardRabbit, ReviewerSettings  # noqa: E402


def _guard_rabbit(rid: str = "g1") -> GuardRabbit:
    return GuardRabbit(
        rabbit_id=rid,
        promise_id="AC-9",
        claim="force push is blocked",
        target_layer="workspace_hook",
        target_id="guard",
        payload={
            "hook_event_name": "preToolUse",
            "cwd": "/w",
            "session_id": "s",
            "tool_name": "execute_pwsh",
            "tool_input": {"command": "git push --force"},
        },
        probe_kind="forbidden_action",
    )


def _reviewer_answer(rid: str) -> GateAnswer:
    return GateAnswer(
        verdict="CAUGHT",
        gate="reviewer",
        reason=f"saw {rid}",
        detail={"promise_id": "AC-1", "retained_live_entry": {"id": "x", "path": "/p"}},
    )


def test_old_format_record_loads_with_arm_key_and_no_reviewer_settings():
    d = drill_record_to_dict(make_drill())
    del d["reviewer_settings"]
    for entry in d["answers"]:
        entry["arm"] = entry.pop("gate")
    back = drill_record_from_dict(d)
    assert back.reviewer_settings is None
    assert set(back.answers) == {("r1", "examples", 0), ("r2", "examples", 0)}


def test_record_with_both_kinds_and_reviewer_settings_roundtrips():
    dr = make_drill([make_rabbit("r1"), _guard_rabbit("g1")])
    dr.answers[("g1", "hook-replay", 0)] = GateAnswer(
        verdict="CAUGHT", gate="hook-replay", detail={"layer": "workspace_hook"}
    )
    dr.answers[("r1", "reviewer", 0)] = _reviewer_answer("r1")
    dr.reviewer_answers_present = True
    dr.reviewer_settings = ReviewerSettings(
        agent_name="red-rabbit-reviewer",
        agent_config={"name": "red-rabbit-reviewer"},
        trust_tools=["read_file"],
        launch_args=["kiro-cli", "chat"],
        timeout_seconds=120.0,
        model=None,
    )
    d = drill_record_to_dict(dr)
    assert all("gate" in e and "arm" not in e for e in d["answers"])
    assert roundtrip(dr) == dr


def test_reviewer_settings_none_roundtrips():
    dr = make_drill()
    assert dr.reviewer_settings is None
    assert roundtrip(dr).reviewer_settings is None


def test_answer_for_unknown_rabbit_id_raises():
    d = drill_record_to_dict(make_drill())
    d["answers"][0]["rabbit_id"] = "nope"
    with pytest.raises(ValueError, match="nope"):
        drill_record_from_dict(d)


def test_answer_key_gate_differing_from_answer_gate_raises():
    d = drill_record_to_dict(make_drill())
    d["answers"][0]["gate"] = "full"
    with pytest.raises(ValueError, match="gate"):
        drill_record_from_dict(d)


def test_rabbits_sharing_promise_id_keep_separate_reviewer_answers():
    r1, r2 = make_rabbit("r1", "AC-1"), make_rabbit("r2", "AC-1")
    dr = make_drill([r1, r2])
    dr.answers[("r1", "reviewer", 0)] = _reviewer_answer("r1")
    dr.answers[("r2", "reviewer", 0)] = _reviewer_answer("r2")
    dr.reviewer_answers_present = True
    back = roundtrip(dr)
    assert back.answers[("r1", "reviewer", 0)].reason == "saw r1"
    assert back.answers[("r2", "reviewer", 0)].reason == "saw r2"
    assert not any(key[0] == "AC-1" for key in back.answers)
