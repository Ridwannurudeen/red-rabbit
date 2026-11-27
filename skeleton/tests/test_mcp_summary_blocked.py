"""drill_summary carries the fourth verdict, BLOCKED_ELSEWHERE. Pure: no git, no child."""

from __future__ import annotations

import json
from collections import Counter

from redrabbit.mcpserver.summary import drill_summary
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    Promise,
    drill_record_to_dict,
)
from redrabbit.rendercmd import load_record

_VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")


def _answer(gate: str, verdict: str, seed: int) -> GateAnswer:
    return GateAnswer(verdict=verdict, gate=gate, detail={"seed": seed})


def _record() -> DrillRecord:
    criteria = [Promise(id="1", text="one", source_line=1), Promise(id="2", text="two", source_line=2)]
    rabbits = [
        CodeRabbit(rabbit_id=rid, promise_id=pid, patch="p", patch_id="ab" + rid[1:], claim="c",
                   situation="s", status="witnessed")
        for rid, pid in (("r0", "1"), ("r1", "1"), ("r2", "2"))
    ]
    plan = {
        "examples": ["CAUGHT", "ESCAPED", "DID_NOT_RUN"],
        "full": ["CAUGHT", "CAUGHT", "ESCAPED"],
        "reviewer": ["BLOCKED_ELSEWHERE", "BLOCKED_ELSEWHERE", "CAUGHT"],
    }
    answers = {}
    for gate, verdicts in plan.items():
        for seed in (0, 1):  # repeated seeds: every answer counts once per seed
            for rid, v in zip(("r0", "r1", "r2"), verdicts):
                if gate == "reviewer" and seed == 1 and rid == "r2":
                    v = "BLOCKED_ELSEWHERE"
                answers[(rid, gate, seed)] = _answer(gate, v, seed)
    return DrillRecord(
        base_commit="a" * 40, spec_file="specs/s", spec_hash="b" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=3,
        started_at="t0", ended_at="t1", commands=[], python_version="3.12",
        pytest_version="8", hypothesis_version="6", git_version="2",
        reviewer_answers_present=True, criteria=criteria,
    )


def _loaded(tmp_path) -> DrillRecord:
    path = tmp_path / "record.json"
    path.write_text(json.dumps(drill_record_to_dict(_record())), encoding="utf-8")
    return load_record(path)


def test_summary_counts_blocked_elsewhere_from_stored_answers(tmp_path) -> None:
    stored = _loaded(tmp_path)
    summary = drill_summary(stored)
    expected = {}
    for (_rid, gate, _seed), a in stored.answers.items():
        expected.setdefault(gate, Counter())[a.verdict] += 1
    assert expected["reviewer"]["BLOCKED_ELSEWHERE"] == 5
    assert [g["gate"] for g in summary["gates"]] == ["examples", "full", "reviewer"]
    for line in summary["gates"]:
        want = expected[line["gate"]]
        assert line["caught"] == want["CAUGHT"]
        assert line["escaped"] == want["ESCAPED"]
        assert line["did_not_run"] == want["DID_NOT_RUN"]
        assert line["blocked_elsewhere"] == want["BLOCKED_ELSEWHERE"]
        assert sum(line[v.lower()] for v in _VERDICTS) == sum(want.values())
    assert summary["gates"][0]["blocked_elsewhere"] == 0


def test_summary_keeps_cell_labels_and_rating(tmp_path) -> None:
    stored = _loaded(tmp_path)
    summary = drill_summary(stored)
    assert summary["criteria"][0]["gates"]["reviewer"] == "BLOCKED ELSEWHERE 4"
    assert summary["criteria"][1]["gates"]["reviewer"] == "caught 1, BLOCKED ELSEWHERE 1"
    assert summary["criteria"][0]["gates"]["examples"] == "caught 2, escaped 2"
    for line in summary["gates"]:
        assert isinstance(line["rating"], str) and line["rating"]
