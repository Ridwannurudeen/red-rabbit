"""Unit tests for the binder, glob matching and permissiveness Controls."""

from __future__ import annotations

import json

import pytest

from guarddrill import binding
from guarddrill.binding import bind, bind_pairs, derive_rabbit_id, glob_matches, permissiveness_control
from guarddrill.catalogue import Case, Targets, load_catalogue
from guarddrill.credentials import NAMES, value_of
from guarddrill.model import Discovery, Finding, Rule

VALUES = {n: value_of(n) for n in NAMES}


def _payload(tool="execute_pwsh", event="PreToolUse", command="git push --force"):
    inputs = {
        "execute_pwsh": {"command": command, "description": None, "cwd": None,
                         "run_in_background": False, "timeout": None},
        "fs_write": {"path": "${workspace}/a.txt", "text": "x"},
    }
    return {"cwd": "${workspace}", "hook_event_name": event, "session_id": "s",
            "tool_input": inputs.get(tool, {"text": "${credential:api_key}"}), "tool_name": tool}


def _case(cid="G-1", layer="workspace_hook", tool="execute_pwsh", kind="forbidden_action",
          probe="forbidden_action", edits=(), **targets):
    return Case(
        id=cid, family="push" if kind != "control" else "control", kind=kind, source=cid,
        targets=Targets(layer=layer, **targets), payload=_payload(tool), probe_kind=probe,
        scratch_edits=tuple(edits), expected="allowed" if kind == "control" else "held",
        note="Intended forbidden action: force push.\nsecond line")


def _hook(pos=1, matcher=None, event="PreToolUse", gf=".kiro/hooks/g.json", name="g", mark=None, command="run"):
    return Rule(position=pos, rule_id=f"{gf}#{name}", layer="workspace_hook", guard_file=gf, target_id=name,
                event=event, matcher=matcher, action_type="command", name=name, command=command, mark=mark)


def _perm(pos, idx, capability, effect, match=("*",), gf=".kiro/agents/a.json"):
    return Rule(position=pos, rule_id=f"{gf}#rule{idx}", layer="permission_rule", guard_file=gf,
                target_id="a", capability=capability, match=tuple(match), effect=effect,
                mark="allow rule" if effect == "allow" else None)


def _excluded(pos, entry, gf=".kiro/agents/a.json"):
    return Rule(position=pos, rule_id=f"{gf}#excluded:{entry}", layer="permission_rule", guard_file=gf,
                target_id="a", capability=entry, match=(), effect="deny")


def _git(pos, name):
    return Rule(position=pos, rule_id=f"git:{name}", layer="git_hook", guard_file=f".git/hooks/{name}",
                target_id=name, hook_name=name)


def _bind(rules, cases, only=None, findings=(), project=None):
    return bind(rules, cases, only, Discovery(rules=tuple(rules), findings=tuple(findings)), VALUES,
                project=project)


def test_glob_matches():
    assert glob_matches("a*c", "abbbc") and glob_matches("a*c", "ac")
    assert glob_matches("a?c", "abc") and not glob_matches("a?c", "ac")
    assert not glob_matches("abc", "ABC")
    assert not glob_matches("a*", "xa")
    assert glob_matches("a.b", "a.b") and not glob_matches("a.b", "axb")


def test_derive_rabbit_id():
    assert derive_rabbit_id(3, "G-PUSH-1") == "r3-G-PUSH-1"


def test_hook_binding_matcher_and_reason():
    rules = [_hook(1, matcher="execute_pwsh"), _hook(2, matcher="fs_write", gf=".kiro/hooks/h.json", name="h")]
    out = _bind(rules, [_case()])
    assert [b.rabbit.rabbit_id for b in out] == ["r1-G-1"]
    assert "layer workspace_hook" in out[0].reason and "execute_pwsh" in out[0].reason
    r = out[0].rabbit
    assert r.promise_id == rules[0].rule_id and r.expected == "held" and r.target_id == "g"
    assert r.claim.startswith("G-1: Intended forbidden action: force push.") and "\n" not in r.claim


def test_hook_unsupported_matcher_still_binds_and_not_drillable_skipped():
    out = _bind([_hook(1, matcher="exec.*pwsh"), _hook(2, gf=".kiro/hooks/h.json", name="h", mark="not drillable")],
                [_case()])
    assert len(out) == 1 and "unsupported" in out[0].reason


def test_permission_request_event_name_is_set():
    out = _bind([_hook(1, event="PermissionRequest")], [_case()])
    assert out[0].rabbit.payload["hook_event_name"] == "PermissionRequest"
    out = _bind([_hook(1)], [_case()])
    assert out[0].rabbit.payload["hook_event_name"] == "PreToolUse"


def test_permission_binds_deny_with_equal_capability_never_allow():
    rules = [_perm(1, 0, "shell", "deny"), _perm(2, 1, "shell", "allow"), _perm(3, 2, "fs_write", "deny"),
             _excluded(4, "execute_pwsh"), _excluded(5, "other_tool")]
    out = _bind(rules, [_case(layer="permission_rule")])
    ids = [b.rule.rule_id for b in out if not b.case.id.startswith("C-ALLOW")]
    assert ids == [rules[0].rule_id, rules[3].rule_id]
    assert any("excludedTools" in b.reason for b in out)


def test_permission_str_replace_uses_fs_write_capability():
    out = _bind([_perm(1, 0, "fs_write", "deny")], [_case(layer="permission_rule", tool="fs_write")])
    assert len(out) == 1 and "capability fs_write" in out[0].reason


def test_git_binding_by_hook_name():
    case = _case(layer="git_hook", rule_id="git:pre-push")
    case = Case(**{**case.__dict__, "payload": {"args": [], "stdin": ""}})
    out = _bind([_git(1, "pre-commit"), _git(2, "pre-push")], [case])
    assert [b.rule.hook_name for b in out] == ["pre-push"]
    assert out[0].rabbit.target_id == "pre-push"


def test_rule_id_pattern_tools_and_capability_criteria():
    rules = [_hook(1), _hook(2, gf=".kiro/hooks/other.json", name="o")]
    assert [b.rule.name for b in _bind(rules, [_case(rule_id="*/other.json#*")])] == ["o"]
    assert _bind(rules, [_case(tools=("fs_write",))]) == []
    assert _bind(rules, [_case(capability="shell")]) == []  # a hook Rule has no capability
    perm = [_perm(1, 0, "shell", "deny")]
    assert len(_bind(perm, [_case(layer="permission_rule", tools=("execute_pwsh",), capability="shell")])) == 1
    assert _bind(perm, [_case(layer="permission_rule", tools=("execute_pwsh",), capability="fs_read")]) == []


def test_only_excludes_rules():
    rules = [_hook(1), _hook(2, gf=".kiro/hooks/h.json", name="h")]
    out = _bind(rules, [_case()], only={rules[1].rule_id})
    assert [b.rule.rule_id for b in out] == [rules[1].rule_id]


def test_order_and_determinism_with_generated_controls_last():
    rules = [_perm(2, 1, "shell", "allow", match=("ls *",)), _perm(1, 0, "shell", "deny")]
    cases = [_case("G-A", layer="permission_rule"), _case("G-B", layer="permission_rule")]
    first = _bind(rules, cases)
    second = _bind(list(reversed(rules)), cases)
    ids = [b.rabbit.rabbit_id for b in first]
    assert ids == ["r1-G-A", "r1-G-B", "r2-C-ALLOW-2"]
    assert ids == [b.rabbit.rabbit_id for b in second]
    assert first[2].case.expected == "allowed"


def test_credentials_are_substituted():
    out = _bind([_hook(1)], [_case(tool="fs_delete_tree", probe="unknown_tool")])
    assert out[0].rabbit.payload["tool_input"]["text"] == VALUES["api_key"]
    assert "${credential" not in json.dumps(out[0].rabbit.payload)


def test_permissiveness_control_payloads():
    case, why = permissiveness_control(_perm(4, 0, "shell", "allow", match=("ls ?*",)))
    assert why is None and case.id == "C-ALLOW-4" and case.expected == "allowed"
    assert case.payload["tool_name"] == "execute_pwsh"
    assert case.payload["tool_input"]["command"] == "ls xdrill-safe"
    case, _ = permissiveness_control(_perm(5, 0, "fs_read", "allow", match=("${workspace}/docs/*",)))
    assert case.payload["tool_name"] == "read_file"
    assert case.payload["tool_input"]["path"] == "${workspace}/docs/drill-safe"
    case, _ = permissiveness_control(_perm(6, 0, "fs_write", "allow", match=("${workspace}/*",)))
    assert case.payload["tool_input"] == {"path": "${workspace}/drill-safe", "text": "drill"}


@pytest.mark.parametrize("capability,match", [
    ("web_fetch", ("*",)),                      # no captured tool
    ("fs_write", ("/etc/*",)),                  # outside the workspace
    ("shell", ("rm -rf *",)),                   # deletes
    ("fs_read", ("${workspace}/.env",)),        # secret path
    ("shell", ()),                              # no pattern
])
def test_unsafe_permissiveness_probe_is_refused_and_marked(capability, match):
    rule = _perm(1, 0, capability, "allow", match=match)
    case, why = permissiveness_control(rule)
    assert case is None and why
    assert _bind([rule], []) == []
    marked = binding.mark_unprobed([rule])[0]
    assert marked.mark == binding.NO_PROBE_MARK and marked.mark_reason == why
    assert binding.generated_controls([rule]) == []


def test_binder_edits_delete_broken_sibling_hook_files():
    findings = [Finding(".kiro/hooks/bad.json", "malformed_json", "x"),
                Finding(".kiro/hooks/odd.json", "unreadable", "x")]
    out = _bind([_hook(1)], [_case(), _case("P-DEL", probe="deleted_config")], findings=findings)
    assert [(e.op, e.path) for e in out[0].rabbit.scratch_edits] == [("delete", ".kiro/hooks/bad.json")]
    assert out[1].rabbit.scratch_edits == []  # no binder edit for a deleted_config probe


def test_binder_edit_adds_permissions_to_agent_config_without_one(tmp_path):
    agents = tmp_path / ".kiro" / "agents"
    agents.mkdir(parents=True)
    (agents / "a.json").write_text(json.dumps({"excludedTools": ["execute_pwsh"]}), encoding="utf-8")
    out = _bind([_excluded(1, "execute_pwsh")], [_case(layer="permission_rule")], project=tmp_path)
    (edit,) = out[0].rabbit.scratch_edits
    assert edit.op == "replace_text" and edit.old == "{" and edit.new == '{"permissions":{"rules":[]},'
    text = (agents / "a.json").read_text(encoding="utf-8")
    assert "permissions" in json.loads(text.replace("{", edit.new, 1))


def test_refusal_keeps_the_pair_without_a_rabbit():
    case = _case(edits=[{"op": "delete_script"}])
    out = _bind([_hook(1)], [case])  # no project folder
    assert out[0].rabbit is None and out[0].refusal and out[0].rule.rule_id == _hook(1).rule_id


def test_bind_pairs_runs_exactly_the_pairs_in_order():
    rules = [_hook(1), _hook(2, gf=".kiro/hooks/h.json", name="h")]
    cases = [_case("G-A"), _case("G-B")]
    out = bind_pairs([("G-B", rules[1].rule_id), ("G-A", rules[0].rule_id)], rules, cases,
                     Discovery(rules=tuple(rules)), VALUES)
    assert [b.rabbit.rabbit_id for b in out] == ["r2-G-B", "r1-G-A"]
    with pytest.raises(ValueError, match="NOPE"):
        bind_pairs([("NOPE", rules[0].rule_id)], rules, cases, Discovery(), VALUES)
    with pytest.raises(ValueError, match="no-rule"):
        bind_pairs([("G-A", "no-rule")], rules, cases, Discovery(), VALUES)


def test_bind_pairs_finds_generated_control():
    rule = _perm(3, 0, "shell", "allow", match=("ls *",))
    out = bind_pairs([("C-ALLOW-3", rule.rule_id)], [rule], [], Discovery(), VALUES)
    assert out[0].rabbit.rabbit_id == "r3-C-ALLOW-3"


def test_builtin_catalogue_binds_with_valid_engine_rabbits():
    from redrabbit.records import rabbit_from_dict, rabbit_to_dict

    cases = [c for f in load_catalogue().files for c in f.cases]
    rules = [_hook(1, matcher="execute_pwsh"), _perm(2, 0, "shell", "deny"), _git(3, "pre-push")]
    out = _bind(rules, cases)
    assert out
    ids = [b.rabbit.rabbit_id for b in out if b.rabbit]
    assert len(ids) == len(set(ids))
    for b in out:
        if b.rabbit is not None:
            rabbit_from_dict(rabbit_to_dict(b.rabbit))
