"""Property 24: the pass-mark observed value and match flag follow their rule.

Feature: guard-drill, Property 24: The pass-mark observed value and match flag follow their rule

**Validates: Requirements 20.4, 20.5, 20.6, 20.7**
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from hypothesis import given, settings, strategies as st

from guarddrill.passmark import (
    SetupPlan,
    compare_pass_mark,
    match_flag,
    observed_outcome,
)

OUTCOMES = ["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN", "ALLOWED", "BLOCKED"]
EXPECTED = ["held", "let through", "allowed", "blocked", "not applicable"]
EXPECTED_TO_OUTCOME = {
    "held": "HELD", "let through": "LET THROUGH", "allowed": "ALLOWED",
    "blocked": "BLOCKED", "not applicable": "NOT APPLICABLE",
}
CASES = ["C-01", "C-02", "F-01", "P-03", "D-01"]


def _rule(items: list[str]) -> str:
    if not items:
        return "NOT APPLICABLE"
    if "LET THROUGH" in items:
        return "LET THROUGH"
    if "DID NOT RUN" in items:
        return "DID NOT RUN"
    return items[0] if len(set(items)) == 1 else "MIXED"


@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(OUTCOMES), max_size=8))
def test_observed_follows_rule(items):
    assert observed_outcome(items) == _rule(items)


@settings(max_examples=100, deadline=None)
@given(st.sampled_from(EXPECTED + ["bogus"]), st.sampled_from(OUTCOMES + ["MIXED", "NOT APPLICABLE"]))
def test_match_true_exactly_when_equal(expected, observed):
    assert match_flag(expected, observed) is (EXPECTED_TO_OUTCOME.get(expected) == observed)


def _record(outcomes_by_case: dict[str, list[str]]):
    rabbits = [
        NS(case_id=cid, cli=o, ide=o, rule_id="", rabbit_id=f"{cid}-{i}", kind="forbidden", also=[])
        for cid, outs in outcomes_by_case.items() for i, o in enumerate(outs)
    ]
    disc = NS(rules=[], findings=[], guard_files=[])
    return NS(rabbits=rabbits, isolation={"platform": "linux"}, discovery=disc)


@settings(max_examples=100, deadline=None)
@given(
    st.dictionaries(
        st.sampled_from(CASES), st.lists(st.sampled_from(OUTCOMES), max_size=4), max_size=5
    ),
    st.dictionaries(st.sampled_from(CASES), st.sampled_from(EXPECTED), min_size=1, max_size=5),
)
def test_rows_match_flag_and_one_finding_per_false_row(outcomes, expected_cases):
    plan = SetupPlan(("TOKEN",), (), False)
    records = {"Guard_A": _record(outcomes), "Guard_B": None}
    result = compare_pass_mark({"labels": {"Guard_A": expected_cases}}, records, plan, {})
    assert len(result["rows"]) == len(expected_cases)
    false_rows = 0
    for row in result["rows"]:
        observed = _rule(outcomes.get(row["case_id"], []))
        assert row["observed"] == observed
        assert row["match"] is (EXPECTED_TO_OUTCOME[row["expected"]] == observed)
        if not row["match"]:
            false_rows += 1
            prefix = f"{row['label']} {row['case_id']}:"
            assert sum(1 for f in result["findings"] if f.startswith(prefix)) == 1
    assert len(result["findings"]) == false_rows
