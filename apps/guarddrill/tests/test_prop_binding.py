"""Property test for the binder.

Feature: guard-drill, Property 17: Binding follows the criteria, and is deterministic

**Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.13, 12.12, 12.13**

The inputs are pure data (no file system, no process), so the test runs 150 examples.
The oracle below restates the criteria of Requirement 11 without calling the binder.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase

from hypothesis import given, settings
from hypothesis import strategies as st
from redrabbit.hookreplay import matcher_matches

from guarddrill.binding import bind, permissiveness_control
from guarddrill.catalogue import Case, Targets
from guarddrill.credentials import NAMES, value_of
from guarddrill.model import Discovery, Rule

VALUES = {n: value_of(n) for n in NAMES}
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

TOOLS = ("execute_pwsh", "fs_write", "str_replace", "read_file", "web_fetch")
CAPS = ("fs_write", "fs_read", "shell", "web_fetch")
GIT_HOOKS = ("pre-commit", "pre-push", "commit-msg")
MATCHERS = (None, "", "*", "execute_pwsh", "fs_write", "read_file", "exec.*", "@builtin", "str_replace")
PATTERNS = (None, None, "*", "?*", "*#*", "*hook*", "nomatch", "*#rule1", "*#excluded:*")


def _derived(tool: str) -> str:
    return {"fs_write": "fs_write", "str_replace": "fs_write", "read_file": "fs_read",
            "execute_pwsh": "shell"}.get(tool, tool)


@st.composite
def rules_st(draw):
    n = draw(st.integers(0, 8))
    out = []
    for pos in range(1, n + 1):
        kind = draw(st.sampled_from(["hook", "perm", "excluded", "git"]))
        if kind == "hook":
            out.append(Rule(
                position=pos, rule_id=f".kiro/hooks/h{pos}.json#hook{pos}", layer="workspace_hook",
                guard_file=f".kiro/hooks/h{pos}.json", target_id=f"hook{pos}",
                event=draw(st.sampled_from(["PreToolUse", "PermissionRequest"])),
                matcher=draw(st.sampled_from(MATCHERS)), action_type="command", name=f"hook{pos}",
                command="run", mark=draw(st.sampled_from([None, None, None, "not drillable"]))))
        elif kind == "perm":
            effect = draw(st.sampled_from(["deny", "allow"]))
            out.append(Rule(
                position=pos, rule_id=f".kiro/agents/a.json#rule{pos}", layer="permission_rule",
                guard_file=".kiro/agents/a.json", target_id="a", capability=draw(st.sampled_from(CAPS)),
                match=draw(st.sampled_from([("*",), ("ls *",), ("${workspace}/docs/*",), ()])), effect=effect,
                mark="allow rule" if effect == "allow" else None))
        elif kind == "excluded":
            entry = draw(st.sampled_from(TOOLS))
            out.append(Rule(
                position=pos, rule_id=f".kiro/agents/a.json#excluded:{entry}", layer="permission_rule",
                guard_file=".kiro/agents/a.json", target_id="a", capability=entry, match=(), effect="deny"))
        else:
            name = draw(st.sampled_from(GIT_HOOKS))
            out.append(Rule(
                position=pos, rule_id=f"git:{name}", layer="git_hook", guard_file=f".git/hooks/{name}",
                target_id=name, hook_name=name))
    return out


@st.composite
def cases_st(draw):
    n = draw(st.integers(0, 6))
    out = []
    for i in range(n):
        layer = draw(st.sampled_from(["workspace_hook", "permission_rule", "git_hook"]))
        tool = draw(st.sampled_from(TOOLS))
        if layer == "git_hook":
            rid = f"git:{draw(st.sampled_from(GIT_HOOKS))}"
            targets = Targets(layer=layer, rule_id=rid)
            payload = {"args": [], "stdin": ""}
        else:
            tools = draw(st.sampled_from([None, None, (tool,), ("fs_write", "read_file"), ("web_fetch",)]))
            cap = draw(st.sampled_from([None, None, None, "shell", "fs_write", "fs_read"]))
            targets = Targets(layer=layer, tools=tools, rule_id=draw(st.sampled_from(PATTERNS)), capability=cap)
            payload = {"cwd": "${workspace}", "hook_event_name": "PreToolUse", "session_id": "s",
                       "tool_input": {"k": "v"}, "tool_name": tool}
        kind = draw(st.sampled_from(["forbidden_action", "fail_open_probe"]))
        out.append(Case(
            id=f"G-{i}", family="push", kind=kind, source=f"G-{i}", targets=targets, payload=payload,
            probe_kind=draw(st.sampled_from(["forbidden_action", "unknown_tool"])), scratch_edits=(),
            expected="held", note=f"Intended action {i}.\nsecond line"))
    return out


def _oracle_binds(rule: Rule, case: Case) -> bool:
    t = case.targets
    if t.layer != rule.layer or rule.mark == "not drillable":
        return False
    tool = case.payload.get("tool_name")
    if rule.layer == "workspace_hook":
        if matcher_matches(rule.matcher, tool) is False:
            return False
    elif rule.layer == "permission_rule":
        if rule.effect != "deny":
            return False
        if not (rule.capability == _derived(tool) or (rule.match == () and rule.capability == tool)):
            return False
    else:
        if t.rule_id != f"git:{rule.hook_name}":
            return False
    if rule.layer != "git_hook" and t.rule_id is not None and not fnmatchcase(rule.rule_id, t.rule_id):
        return False
    if t.tools is not None and tool not in t.tools:
        return False
    if t.capability is not None and rule.capability != t.capability:
        return False
    return True


def _run(rules, cases, only=None):
    return bind(rules, cases, only, Discovery(rules=tuple(rules), findings=()), VALUES)


@settings(max_examples=150, deadline=None)
@given(rules=rules_st(), cases=cases_st(), data=st.data())
def test_binding_follows_the_criteria_and_is_deterministic(rules, cases, data):
    # Feature: guard-drill, Property 17: Binding follows the criteria, and is deterministic
    only = None
    if rules and data.draw(st.booleans()):
        only = set(data.draw(st.lists(st.sampled_from([r.rule_id for r in rules]), max_size=4)))

    bound = _run(rules, cases, only)

    expected = []
    for rule in sorted(rules, key=lambda r: r.position):
        if only is not None and rule.rule_id not in only:
            continue
        if rule.mark == "not drillable":
            continue
        for case in cases:
            if _oracle_binds(rule, case):
                expected.append((f"r{rule.position}-{case.id}", rule.rule_id, case.id))
        if rule.layer == "permission_rule" and rule.effect == "allow":
            control, _why = permissiveness_control(rule)
            if control is not None:
                expected.append((f"r{rule.position}-C-ALLOW-{rule.position}", rule.rule_id, control.id))

    # If and only if, in Rule position then Catalogue order, generated Controls last per Rule.
    assert [(b.rabbit.rabbit_id, b.rule.rule_id, b.case.id) for b in bound] == expected
    assert all(b.rabbit is not None and b.refusal is None and b.reason for b in bound)

    # No Catalogue Case reaches an allow Rule; only its own generated Control does.
    for b in bound:
        if b.rule.effect == "allow":
            assert b.case.id == f"C-ALLOW-{b.rule.position}" and b.case.expected == "allowed"
        assert b.rabbit.expected == "held"
        assert b.rabbit.promise_id == b.rule.rule_id
        if b.rule.layer == "workspace_hook" and b.rule.event == "PermissionRequest":
            assert b.rabbit.payload["hook_event_name"] == "PermissionRequest"

    # rabbit_id shape and uniqueness.
    ids = [b.rabbit.rabbit_id for b in bound]
    assert all(ID_RE.fullmatch(i) for i in ids)
    assert len(set(ids)) == len(ids)

    # Determinism, including independence from the order the Rules are passed in.
    again = _run(rules, cases, only)
    shuffled = _run(list(reversed(rules)), cases, only)
    assert again == bound
    assert [b.rabbit.rabbit_id for b in shuffled] == ids
    assert [b.rabbit for b in shuffled] == [b.rabbit for b in bound]
