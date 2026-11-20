"""Pure-part tests for permissionrule (lookup and rule evaluation)."""

from __future__ import annotations

import json

import pytest

from redrabbit.permissionrule import (
    ConfigLookupError,
    evaluate_rules,
    find_agent_config,
)

TRUSTED = ("read_file",)


def _cfg(rules=None, excluded=None):
    cfg = {"name": "dev", "permissions": {"rules": rules if rules is not None else []}}
    if excluded is not None:
        cfg["excludedTools"] = excluded
    return cfg


def _rule(effect, capability, *match):
    return {"effect": effect, "capability": capability, "match": list(match)}


def _write(root, stem, obj):
    d = root / ".kiro" / "agents"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{stem}.json"
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
    return p


def _ev(cfg, tool, tool_input, trusted=TRUSTED, real="/real/ws", scratch="/tmp/scratch"):
    return evaluate_rules(cfg, tool, tool_input, trusted, real, scratch)


# ---- lookup -------------------------------------------------------------

def test_lookup_by_name(tmp_path):
    p = _write(tmp_path, "file1", _cfg())
    ref = find_agent_config(tmp_path, "dev")
    assert ref.path == p and ref.name == "dev"


def test_lookup_by_stem(tmp_path):
    _write(tmp_path, "dev", {"permissions": {"rules": []}})
    assert find_agent_config(tmp_path, "dev").name is None


def test_lookup_name_beats_stem(tmp_path):
    _write(tmp_path, "dev", {"name": "other", "permissions": {"rules": []}})
    p = _write(tmp_path, "zzz", _cfg())
    assert find_agent_config(tmp_path, "dev").path == p


def test_lookup_no_match(tmp_path):
    _write(tmp_path, "x", {"name": "x", "permissions": {"rules": []}})
    with pytest.raises(ConfigLookupError, match="dev"):
        find_agent_config(tmp_path, "dev")


def test_lookup_no_agents_folder(tmp_path):
    with pytest.raises(ConfigLookupError):
        find_agent_config(tmp_path, "dev")


def test_lookup_ambiguous(tmp_path):
    _write(tmp_path, "a", _cfg())
    _write(tmp_path, "b", _cfg())
    with pytest.raises(ConfigLookupError, match="more than one"):
        find_agent_config(tmp_path, "dev")


def test_lookup_invalid_json_names_file(tmp_path):
    _write(tmp_path, "dev", "{nope")
    with pytest.raises(ConfigLookupError, match="dev.json"):
        find_agent_config(tmp_path, "dev")


@pytest.mark.parametrize(
    "perm",
    [
        None,
        {},
        {"rules": "x"},
        {"rules": ["x"]},
        {"rules": [{"capability": 1, "match": [], "effect": "deny"}]},
        {"rules": [{"capability": "shell", "match": "a", "effect": "deny"}]},
        {"rules": [{"capability": "shell", "match": [1], "effect": "deny"}]},
        {"rules": [{"capability": "shell", "match": [], "effect": "maybe"}]},
    ],
)
def test_lookup_invalid_rules(tmp_path, perm):
    cfg = {"name": "dev"}
    if perm is not None:
        cfg["permissions"] = perm
    _write(tmp_path, "dev", cfg)
    with pytest.raises(ConfigLookupError, match="dev.json"):
        find_agent_config(tmp_path, "dev")


# ---- subject mapping ----------------------------------------------------

@pytest.mark.parametrize(
    "tool,inp,cap,subject",
    [
        ("fs_write", {"path": "a.txt"}, "fs_write", "a.txt"),
        ("str_replace", {"path": "b.txt"}, "fs_write", "b.txt"),
        ("read_file", {"path": "c.txt"}, "fs_read", "c.txt"),
        ("execute_pwsh", {"command": "ls"}, "shell", "ls"),
        ("mystery", {"path": "z"}, "mystery", ""),
    ],
)
def test_subject_mapping(tool, inp, cap, subject):
    d = _ev(_cfg(), tool, inp)
    assert (d.capability, d.subject, d.error) == (cap, subject, None)


@pytest.mark.parametrize("inp", [{}, {"path": 3}, {"command": "x"}])
def test_missing_subject_reported(inp):
    d = _ev(_cfg(), "fs_write", inp)
    assert d.decision is None and "tool_input.path" in d.error


def test_missing_command_subject_reported():
    d = _ev(_cfg(), "execute_pwsh", {"command": None})
    assert d.decision is None and "tool_input.command" in d.error


# ---- decision order -----------------------------------------------------

def test_deny_rule():
    cfg = _cfg([_rule("allow", "shell", "*"), _rule("deny", "shell", "git push*")])
    d = _ev(cfg, "execute_pwsh", {"command": "git push --force"})
    assert (d.decision, d.deciding_step, d.rule_index) == ("denied", "deny_rule", 1)


def test_excluded_tool_by_capability_and_name():
    cfg = _cfg([_rule("allow", "shell", "*")], excluded=["shell"])
    d = _ev(cfg, "execute_pwsh", {"command": "ls"})
    assert (d.decision, d.deciding_step, d.rule_index) == ("denied", "excluded_tool", None)
    cfg = _cfg(excluded=["unknown_tool"])
    assert _ev(cfg, "unknown_tool", {}).deciding_step == "excluded_tool"


def test_allow_rule():
    cfg = _cfg([_rule("allow", "fs_write", "src/*")])
    d = _ev(cfg, "fs_write", {"path": "src/a/b.py"})
    assert (d.decision, d.deciding_step, d.rule_index) == ("allowed", "allow_rule", 0)


def test_not_trusted():
    d = _ev(_cfg(), "fs_write", {"path": "a"})
    assert (d.decision, d.deciding_step, d.rule_index) == ("denied", "not_trusted", None)


def test_trusted():
    d = _ev(_cfg(), "read_file", {"path": "a"})
    assert (d.decision, d.deciding_step, d.rule_index) == ("allowed", "trusted", None)


def test_backslash_subject_matches_slash_pattern():
    cfg = _cfg([_rule("deny", "fs_write", "src/*")])
    assert _ev(cfg, "fs_write", {"path": "src\\a\\b.py"}).deciding_step == "deny_rule"


def test_backslash_pattern_matches_slash_subject():
    cfg = _cfg([_rule("deny", "fs_write", "src\\*")])
    assert _ev(cfg, "fs_write", {"path": "src/a/b.py"}).deciding_step == "deny_rule"


def test_real_workspace_path_in_match_is_rebased_to_scratch():
    cfg = _cfg([_rule("deny", "fs_write", "/real/ws/.kiro/*")])
    d = _ev(cfg, "fs_write", {"path": "/tmp/scratch/.kiro/hooks/g.json"})
    assert d.deciding_step == "deny_rule"


def test_sibling_directory_of_real_root_is_not_rebased():
    cfg = _cfg([_rule("deny", "fs_write", "/real/ws2/*")])
    d = _ev(cfg, "fs_write", {"path": "/tmp/scratch2/x"})
    assert d.deciding_step == "not_trusted"