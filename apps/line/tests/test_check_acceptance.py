"""Tests of check_acceptance.py on canned records. No kiro-cli, no real output folder."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "acceptance-planter-sample-b" / "check_acceptance.py"
_spec = importlib.util.spec_from_file_location("check_acceptance", _SCRIPT)
check_acceptance = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_acceptance)

findings = check_acceptance.findings

REQUIREMENTS = """# Requirements

## Acceptance Criteria

1. [AC-1] The call returns the result of the first success and never sleeps after it.
2. [AC-2] An exception that is not retryable propagates at once.
3. [AC-3] The last exception is re-raised after max_attempts failures.
4. [AC-4] The delay doubles after each failed attempt.
5. [AC-5] A negative max_delay raises ValueError.
6. [AC-6] A negative base_delay raises ValueError.
"""

QUOTES = {
    "AC-1": "never sleeps after it",
    "AC-2": "propagates at once",
    "AC-3": "re-raised after max_attempts",
    "AC-4": "doubles after each failed",
    "AC-5": "negative max_delay",
    "AC-6": "negative base_delay",
}


def _planter() -> dict:
    promises = []
    for n, (pid, quote) in enumerate(QUOTES.items(), start=1):
        promises.append({"promise_id": pid, "rabbits": [{"rabbit_id": f"r{n}", "promise_id": pid, "quote": quote}]})
    return {
        "promises": promises,
        "strip": {
            "witness": {
                "deleted_count": 2,
                "deleted_first_200": ["tests/test_a.py", ".kiro/red-rabbit/plan.json"],
                "deleted_dirs": ["tests"],
                "deleted_hooks_first_200": [],
            }
        },
    }


def _answer(rabbit_id: str, gate: str, verdict: str, seed: int = 0) -> dict:
    return {"rabbit_id": rabbit_id, "gate": gate, "seed": seed, "answer": {"verdict": verdict}}


def _drill() -> dict:
    answers = []
    for n in range(1, 7):
        rid = f"r{n}"
        # r1 and r2 escape examples, r1 also escapes full; the rest are caught.
        answers.append(_answer(rid, "examples", "ESCAPED" if n <= 2 else "CAUGHT"))
        answers.append(_answer(rid, "full", "ESCAPED" if n == 1 else "CAUGHT"))
    return {"rabbits": [{"rabbit_id": f"r{n}", "patch_id": f"p{n}"} for n in range(1, 7)], "answers": answers}


def _run(planter=None, drill=None, requirements=REQUIREMENTS, **kw):
    kw.setdefault("plant_exit", 0)
    kw.setdefault("drill_exit", 0)
    return findings(planter or _planter(), drill or _drill(), requirements, **kw)


def _failed(result: dict) -> list[str]:
    return [c["name"] for c in result["checks"] if not c["ok"]]


def test_passing_set():
    result = _run()
    assert result["ok"], _failed(result)
    assert result["rabbit_count"] == 6
    assert result["distinct_patch_ids"] == 6


def test_fewer_than_six_rabbits_fails():
    planter = _planter()
    planter["promises"] = planter["promises"][:5]
    assert _failed(_run(planter=planter)) == ["at least 6 rabbits with distinct patch ids"]


def test_six_entries_with_fewer_than_six_distinct_patch_ids_fails():
    drill = _drill()
    drill["rabbits"][5]["patch_id"] = drill["rabbits"][0]["patch_id"]
    result = _run(drill=drill)
    assert result["rabbit_count"] == 6
    assert result["distinct_patch_ids"] == 5
    assert _failed(result) == ["at least 6 rabbits with distinct patch ids"]


def test_fewer_than_two_examples_escapes_fails():
    drill = _drill()
    for item in drill["answers"]:
        if item["rabbit_id"] == "r2" and item["gate"] == "examples":
            item["answer"]["verdict"] = "CAUGHT"
    assert _failed(_run(drill=drill)) == ["at least 2 rabbits ESCAPED from the examples gate"]


def test_no_full_escape_fails():
    drill = _drill()
    for item in drill["answers"]:
        item["answer"]["verdict"] = "CAUGHT" if item["gate"] == "full" else item["answer"]["verdict"]
    assert _failed(_run(drill=drill)) == ["at least 1 rabbit ESCAPED from the full gate"]


def test_escape_needs_every_seed_to_escape():
    drill = _drill()
    drill["answers"].append(_answer("r2", "examples", "CAUGHT", seed=1))
    assert _failed(_run(drill=drill)) == ["at least 2 rabbits ESCAPED from the examples gate"]


def test_quote_not_in_promise_text_fails():
    planter = copy.deepcopy(_planter())
    planter["promises"][2]["rabbits"][0]["quote"] = "a sentence the promise does not hold"
    result = _run(planter=planter)
    assert _failed(result) == ["every Clause_Quote is a substring of its Promise text"]
    assert "r3" in result["checks"][5]["detail"]


def test_missing_red_rabbit_path_fails():
    planter = _planter()
    planter["strip"]["witness"]["deleted_first_200"] = ["tests/test_a.py"]
    assert _failed(_run(planter=planter)) == [
        "paths under .kiro/red-rabbit/ are among the deleted paths of the witness worktrees"
    ]


def test_backslash_paths_count_as_red_rabbit_paths():
    planter = _planter()
    planter["strip"]["witness"]["deleted_first_200"] = [".kiro\\red-rabbit\\plan.json"]
    assert _run(planter=planter)["ok"]


def test_no_witness_strip_fails():
    planter = _planter()
    planter["strip"]["witness"] = None
    assert len(_failed(_run(planter=planter))) == 1


@pytest.mark.parametrize("which", ["plant_exit", "drill_exit"])
def test_nonzero_or_missing_exit_code_fails(which):
    name = which.replace("_exit", " exit code")
    assert _failed(_run(**{which: 1})) == [name]
    assert _failed(_run(**{which: None})) == [name]


def test_escapes_without_signoff_are_unsigned():
    result = _run()
    assert {e["rabbit_id"]: e["signoff"] for e in result["escapes"]} == {"r1": "unsigned", "r2": "unsigned"}
    assert result["escapes"][0]["gates"] == ["examples", "full"]
    assert result["holes"] == []


def test_signoff_lines_are_read_and_only_real_bug_is_a_hole():
    text = (
        "<rabbit id>: real bug | equivalent mutant | wrong clause, <date>, <name>\n"
        "r1: real bug, 2026-01-02, Maintainer\n"
        "r2: equivalent mutant, 2026-01-02, Maintainer\n"
        "r3: real bug, 2026-01-02, Someone Else\n"
    )
    result = _run(signoff_text=text)
    assert {e["rabbit_id"]: e["signoff"] for e in result["escapes"]} == {
        "r1": "real bug",
        "r2": "equivalent mutant",
    }
    assert result["holes"] == ["r1"]


def test_template_line_signs_nothing():
    template = "<rabbit id>: real bug | equivalent mutant | wrong clause, <date>, <name>\n"
    assert check_acceptance.parse_signoff(template) == {}


def test_render_names_each_finding_and_the_verdict():
    text = check_acceptance.render(_run())
    assert text.count("PASS") >= 8
    assert "ACCEPTANCE PASSED" in text
    assert "ACCEPTANCE FAILED" in check_acceptance.render(_run(plant_exit=1))