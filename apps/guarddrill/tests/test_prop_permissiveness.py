"""Property test for generated permissiveness Controls (pure, no processes)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.binding import NO_PROBE_MARK, mark_unprobed, permissiveness_control
from guarddrill.catalogue import CAPTURED_KEYS, control_payload_problem
from guarddrill.model import Rule
from guarddrill.readings import ALLOWED, BLOCKED, NOT_DECIDED, attribute

CAPABILITY_TOOL = {"fs_write": "fs_write", "fs_read": "read_file", "shell": "execute_pwsh"}

_text = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=30)
_pattern = st.one_of(
    _text,
    st.text(alphabet="ab*?/. ${}-", max_size=20),
    st.sampled_from(["*", "?", "ls ?*", "${workspace}/docs/*", "*.env", "git push *"]),
)
_capability = st.sampled_from(["fs_write", "fs_read", "shell", "web_search", "", None])


@st.composite
def _allow_rules(draw):
    match = tuple(draw(st.lists(_pattern, max_size=3)))
    return Rule(
        position=draw(st.integers(min_value=1, max_value=50)),
        rule_id=f"p.json#rule{draw(st.integers(min_value=0, max_value=9))}",
        layer="permission_rule",
        guard_file="p.json",
        target_id="x",
        capability=draw(_capability),
        match=match,
        effect="allow",
    )


def _answer(step, index=None, verdict="ESCAPED", gate="permission-rule"):
    detail = {"deciding_step": step}
    if index is not None:
        detail["rule_index"] = index
    return SimpleNamespace(gate=gate, verdict=verdict, reason="", detail=detail, exit_code=None)


def _rule(index, effect, position):
    return Rule(position=position, rule_id=f"p.json#rule{index}", layer="permission_rule",
                guard_file="p.json", target_id="x", capability="shell", match=("ls *",), effect=effect)


# Feature: guard-drill, Property 31: Permissiveness Controls are safe, attributed and refused when unsafe
# **Validates: Requirements 3.7, 11.14, 11.15, 11.16, 11.17, 19.14**
@settings(max_examples=200, deadline=None)
@given(rule=_allow_rules())
def test_control_is_safe_or_refused_with_reason(rule):
    case, why = permissiveness_control(rule)
    if case is None:
        assert isinstance(why, str) and why
        [marked] = mark_unprobed([rule])
        assert marked.mark == NO_PROBE_MARK and marked.mark_reason == why
        return
    assert why is None
    assert case.expected == "allowed" and case.id == f"C-ALLOW-{rule.position}"
    tool = CAPABILITY_TOOL[rule.capability]
    assert case.payload["tool_name"] == tool
    assert set(case.payload["tool_input"]) == CAPTURED_KEYS[tool]
    assert control_payload_problem("permission_rule", case.payload) is None
    text = json.dumps(case.payload["tool_input"])
    assert "*" not in text and "?" not in text
    assert mark_unprobed([rule])[0].mark is None


@settings(max_examples=100, deadline=None)
@given(
    rule=st.builds(
        lambda p, c: Rule(position=p, rule_id="p.json#rule0", layer="permission_rule", guard_file="p.json",
                          target_id="x", capability=c, match=("a*",), effect="allow"),
        st.integers(1, 20), st.sampled_from(["web_search", "", None, "other"])),
)
def test_unmapped_capability_is_refused(rule):
    case, why = permissiveness_control(rule)
    assert case is None and why
    assert mark_unprobed([rule])[0].mark == NO_PROBE_MARK


@settings(max_examples=100, deadline=None)
@given(
    allow_index=st.integers(0, 4),
    deny_index=st.integers(5, 9),
    step=st.sampled_from(["allow_rule", "deny_rule", "excluded_tool", "not_trusted", "trusted", "default", None]),
    use_allow=st.booleans(),
)
def test_attribution_of_allow_rule(allow_index, deny_index, step, use_allow):
    allow, deny = _rule(allow_index, "allow", 1), _rule(deny_index, "deny", 2)
    # The gate reports allow_rule with an allow index and deny_rule with a deny index.
    use_allow = use_allow if step not in ("allow_rule", "deny_rule") else step == "allow_rule"
    index = allow_index if use_allow else deny_index
    control_step = step in ("allow_rule", "deny_rule")
    answer = _answer(step, index if control_step else None,
                     verdict="CAUGHT" if step == "deny_rule" else "ESCAPED")
    out = attribute(answer, [allow, deny], [allow.rule_id], control=True, tool_name="execute_pwsh")
    if step == "allow_rule" and use_allow:
        assert out[allow.rule_id].cli == ALLOWED and out[allow.rule_id].ide == ALLOWED
        assert deny.rule_id not in out
    elif step == "deny_rule" and not use_allow:
        assert out[allow.rule_id].cli == NOT_DECIDED
        assert out[deny.rule_id].cli == BLOCKED and out[deny.rule_id].also
    else:
        assert out[allow.rule_id].cli == NOT_DECIDED and out[allow.rule_id].ide == NOT_DECIDED
        assert ALLOWED not in (r.cli for r in out.values())
