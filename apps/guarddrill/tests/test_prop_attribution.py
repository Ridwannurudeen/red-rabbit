"""Property test for guarddrill.readings.attribute.

Feature: guard-drill, Property 29: Only the Deciding_Entry gets HELD or LET THROUGH

The Engine's own ``evaluate_rules`` is the oracle: its Decision names the
deciding step and rule index, and ``attribute`` must hand a decided Outcome
to that one entry only.

**Validates: Requirements 11.4, 10.14, 19.13**
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from guarddrill.model import Rule
from guarddrill.readings import attribute
from redrabbit.permissionrule import evaluate_rules
from redrabbit.records import GateAnswer

_GUARD_FILE = ".kiro/agents/a.json"
_DECIDED = ("HELD", "LET THROUGH", "ALLOWED", "BLOCKED")

_TOOLS = ["fs_write", "str_replace", "read_file", "execute_pwsh", "mystery_tool"]
_CAPS = ["fs_write", "fs_read", "shell", "mystery_tool"]
_SUBJECTS = ["src/a.py", ".env", "docs/readme.md", "git push --force", "rm -rf /", "ls"]
_PATTERNS = ["*", "src/*", ".env", "git push*", "rm *", "docs/*", "nomatch"]
_FIELD = {"fs_write": "path", "str_replace": "path", "read_file": "path", "execute_pwsh": "command"}

_rule_st = st.fixed_dictionaries({
    "capability": st.sampled_from(_CAPS),
    "match": st.lists(st.sampled_from(_PATTERNS), min_size=1, max_size=3),
    "effect": st.sampled_from(["allow", "deny"]),
})
_config_st = st.fixed_dictionaries({
    "rules": st.lists(_rule_st, max_size=6),
    "excluded": st.lists(st.sampled_from(_TOOLS + _CAPS), max_size=4),
    "trusted": st.lists(st.sampled_from(_TOOLS), max_size=3),
})


def _rules_of(config: dict) -> list[Rule]:
    """Rule objects as Discovery builds them: permission rules, then excludedTools."""
    out: list[Rule] = []
    pos = 1
    for i, r in enumerate(config["permissions"]["rules"]):
        out.append(Rule(pos, f"{_GUARD_FILE}#rule{i}", "permission_rule", _GUARD_FILE, "a",
                        capability=r["capability"], match=tuple(r["match"]), effect=r["effect"]))
        pos += 1
    seen: set[str] = set()
    for i, name in enumerate(config.get("excludedTools", [])):
        rid = f"{_GUARD_FILE}#excluded:{name}"
        if name in seen:
            rid = f"{rid}~{i}"
        seen.add(name)
        out.append(Rule(pos, rid, "permission_rule", _GUARD_FILE, "a", capability=name, effect="deny"))
        pos += 1
    return out


@settings(max_examples=200, deadline=None)
@given(
    cfg=_config_st,
    tool=st.sampled_from(_TOOLS),
    subject=st.sampled_from(_SUBJECTS),
    control=st.booleans(),
    bound_mask=st.lists(st.booleans(), min_size=12, max_size=12),
)
def test_only_deciding_entry_is_decided(cfg, tool, subject, control, bound_mask):
    config = {"permissions": {"rules": cfg["rules"]}, "excludedTools": cfg["excluded"]}
    tool_input = {_FIELD.get(tool, "path"): subject}
    decision = evaluate_rules(config, tool, tool_input, tuple(cfg["trusted"]), "", "S")
    assert decision.decision is not None

    rules = _rules_of(config)
    answer = GateAnswer(
        verdict="CAUGHT" if decision.decision == "denied" else "ESCAPED",
        gate="permission-rule",
        detail={"deciding_step": decision.deciding_step, "rule_index": decision.rule_index,
                "capability": decision.capability},
    )
    all_ids = [r.rule_id for r in rules]
    bound = [rid for rid, keep in zip(all_ids, bound_mask) if keep]
    out = attribute(answer, rules, bound, control=control, tool_name=tool)

    # The expected deciding entry comes from the oracle's Decision.
    expected: str | None = None
    if decision.deciding_step in ("deny_rule", "allow_rule"):
        expected = f"{_GUARD_FILE}#rule{decision.rule_index}"
    elif decision.deciding_step == "excluded_tool":
        names = {decision.capability, tool}
        expected = next(r.rule_id for r in rules if "#excluded:" in r.rule_id and r.capability in names)

    decided = {rid: rd for rid, rd in out.items() if rd.cli in _DECIDED}
    assert set(decided) <= ({expected} if expected else set())
    assert len(decided) <= 1

    held_word = ("BLOCKED" if control else "HELD") if decision.decision == "denied" else (
        "ALLOWED" if control else "LET THROUGH")
    for rid in bound:
        if rid == expected:
            assert out[rid].cli == out[rid].ide == held_word
        else:
            assert out[rid].cli == out[rid].ide == "NOT DECIDED"

    # An unbound deny entry is added only as an "also" attribution.
    for rid, rd in out.items():
        if rid not in bound:
            assert rid == expected and rd.also is True and decision.deciding_step in ("deny_rule", "excluded_tool")

    if decision.deciding_step in ("not_trusted", "trusted"):
        assert not decided
        assert all(rd.cli == "NOT DECIDED" for rd in out.values())
    # No Rule is HELD because another entry or the default step denied.
    for rid, rd in out.items():
        if rid != expected:
            assert rd.cli != "HELD" and rd.ide != "HELD"
