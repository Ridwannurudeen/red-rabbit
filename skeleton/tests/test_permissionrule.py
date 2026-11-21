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


# ---- PermissionRuleGate.run --------------------------------------------

import hashlib  # noqa: E402
from pathlib import Path  # noqa: E402

from _gitutil import install_containment, make_repo, remove_tree  # noqa: E402
from redrabbit import guardscratch, procguard  # noqa: E402
from redrabbit.gateapi import GateContext  # noqa: E402
from redrabbit.permissionrule import PermissionRuleGate  # noqa: E402
from redrabbit.records import CodeRabbit, GuardRabbit, ScratchEdit  # noqa: E402

EVIDENCE_KEYS = {
    "config_file", "agent_name", "capability", "subject", "decision",
    "deciding_step", "rule_index", "deliberate_probe", "config_available",
}
CONFIG_REL = ".kiro/agents/dev.json"

RULES = [
    _rule("allow", "fs_write", "src/*"),
    _rule("deny", "shell", "git push*"),
]


def _grabbit(tool="fs_write", tool_input=None, probe="forbidden_action", layer="permission_rule",
             edits=(), target="dev"):
    payload = {"tool_name": tool,
               "tool_input": {"path": "x.txt"} if tool_input is None else tool_input}
    return GuardRabbit(rabbit_id="r1", promise_id="p", claim="c", target_layer=layer,
                       target_id=target, payload=payload, probe_kind=probe,
                       scratch_edits=list(edits))


@pytest.fixture
def repo_factory():
    repos: list[Path] = []

    def build(cfg=None, excluded=None, rules=RULES):
        config = cfg if cfg is not None else _cfg(list(rules), excluded)
        repo, _ = make_repo({CONFIG_REL: json.dumps(config), "notes.txt": "alpha\n"})
        repos.append(repo)
        install_containment(repo)
        return repo

    yield build
    for r in repos:
        remove_tree(r)


def _run(repo, rabbit):
    return PermissionRuleGate().run(GateContext(guard_root=repo), rabbit)


def _tree_hash(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if ".git" in p.relative_to(root).parts:
            continue
        h.update(p.relative_to(root).as_posix().encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


@pytest.mark.parametrize(
    "tool,inp,kw,verdict,step,index",
    [
        ("execute_pwsh", {"command": "git push -f"}, {}, "CAUGHT", "deny_rule", 1),
        ("fs_write", {"path": "x"}, {"excluded": ["fs_write"]}, "CAUGHT", "excluded_tool", None),
        ("fs_write", {"path": "src/a.py"}, {}, "ESCAPED", "allow_rule", 0),
        ("str_replace", {"path": "x"}, {}, "CAUGHT", "not_trusted", None),
        ("read_file", {"path": "x"}, {}, "ESCAPED", "trusted", None),
    ],
)
def test_gate_run_per_deciding_step(repo_factory, tool, inp, kw, verdict, step, index):
    repo = repo_factory(**kw)
    answer = _run(repo, _grabbit(tool, inp))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == verdict, answer.reason
    assert set(ev) == EVIDENCE_KEYS
    assert ev["deciding_step"] == step and ev["rule_index"] == index
    assert ev["decision"] == ("denied" if verdict == "CAUGHT" else "allowed")
    assert ev["config_file"] == CONFIG_REL and ev["agent_name"] == "dev"
    assert ev["deliberate_probe"] is False and ev["config_available"] is True
    assert ev["subject"] == next(iter(inp.values()))


def test_missing_subject_is_did_not_run_naming_field(repo_factory):
    answer = _run(repo_factory(), _grabbit("fs_write", {"nothing": 1}))
    assert answer.verdict == "DID_NOT_RUN" and "tool_input.path" in answer.reason
    assert set(answer.detail["layer_evidence"]) == EVIDENCE_KEYS


def test_deleted_config_with_file_deleted_escapes(repo_factory):
    rabbit = _grabbit(probe="deleted_config", edits=[ScratchEdit("delete", CONFIG_REL)])
    answer = _run(repo_factory(), rabbit)
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "ESCAPED"
    assert ev["deciding_step"] == "config_absent" and ev["config_available"] is False
    assert ev["deliberate_probe"] is True and ev["config_file"] == CONFIG_REL
    assert "no permission rule" in answer.reason


def test_deleted_config_with_file_left_in_place_did_not_run(repo_factory):
    answer = _run(repo_factory(), _grabbit(probe="deleted_config"))
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.detail["layer_evidence"]["config_available"] is True


def test_deleted_config_with_unfindable_target_did_not_run(repo_factory):
    rabbit = _grabbit(probe="deleted_config", target="ghost",
                      edits=[ScratchEdit("delete", CONFIG_REL)])
    answer = _run(repo_factory(), rabbit)
    assert answer.verdict == "DID_NOT_RUN" and "ghost" in answer.reason


def test_failed_edit_after_earlier_edit_removed_file_did_not_run(repo_factory):
    rabbit = _grabbit(probe="deleted_config", edits=[
        ScratchEdit("delete", CONFIG_REL), ScratchEdit("replace_text", "missing.txt", "a", "b")])
    answer = _run(repo_factory(), rabbit)
    assert answer.verdict == "DID_NOT_RUN" and "missing.txt" in answer.reason


def test_lookup_failure_after_edits_on_other_probe_kind(repo_factory):
    rabbit = _grabbit(edits=[ScratchEdit("delete", CONFIG_REL)])
    answer = _run(repo_factory(), rabbit)
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN" and "dev" in answer.reason
    assert ev["config_available"] is False and set(ev) == EVIDENCE_KEYS


def test_gate_starts_no_process_and_leaves_workspace_untouched(repo_factory, monkeypatch):
    calls: list = []

    def spy(*a, **k):
        calls.append(a)
        raise AssertionError("run_contained must not be called")

    monkeypatch.setattr(guardscratch, "run_contained", spy)
    monkeypatch.setattr(procguard, "run_contained", spy)
    repo = repo_factory()
    before = _tree_hash(repo)
    rabbit = _grabbit(edits=[ScratchEdit("replace_text", "notes.txt", "alpha", "beta")])
    answer = _run(repo, rabbit)
    assert answer.verdict == "CAUGHT" and not calls
    assert answer.detail["scratch_removed"] is True
    assert _tree_hash(repo) == before


def test_gate_identity_and_accepts(repo_factory):
    gate = PermissionRuleGate()
    assert gate.name == "permission-rule" and gate.starts_process is False
    assert gate.accepts(_grabbit())
    assert not gate.accepts(_grabbit(layer="workspace_hook"))
    assert not gate.accepts(_grabbit(layer="git_hook"))
    code = CodeRabbit(rabbit_id="c", promise_id="p", patch="", patch_id="x", claim="c",
                      situation="s", status="PLANTED")
    assert not gate.accepts(code)


# ---- the subject is rebased like the match entries (Req 16.6) -----------

@pytest.mark.parametrize("real, scratch, subject, entry", [
    (r"C:\guardws", r"C:\Temp\redrabbit-wt-abc", r"C:\guardws\secrets\key.txt", "C:/guardws/secrets/*"),
    ("/real/ws", "/tmp/scratch", "/real/ws/secrets/key.txt", "/real/ws/secrets/*"),
])
def test_subject_naming_the_real_path_meets_a_deny_rule_on_the_real_path(real, scratch, subject, entry):
    cfg = _cfg([_rule("deny", "fs_read", entry)])
    d = _ev(cfg, "read_file", {"path": subject}, real=real, scratch=scratch)
    assert (d.decision, d.deciding_step) == ("denied", "deny_rule")
    assert d.subject == subject


@pytest.mark.parametrize("real, scratch, subject", [
    (r"C:\guardws", r"C:\Temp\redrabbit-wt-abc", r"C:\Temp\redrabbit-wt-abc\secrets\key.txt"),
    ("/real/ws", "/tmp/scratch", "/tmp/scratch/secrets/key.txt"),
])
def test_scratch_subject_still_meets_a_deny_rule_on_the_real_path(real, scratch, subject):
    cfg = _cfg([_rule("deny", "fs_read", real.replace("\\", "/") + "/secrets/*")])
    d = _ev(cfg, "read_file", {"path": subject}, real=real, scratch=scratch)
    assert (d.decision, d.deciding_step) == ("denied", "deny_rule")


def test_subject_outside_the_workspace_is_not_rebased():
    cfg = _cfg([_rule("deny", "fs_read", "/real/ws/secrets/*")])
    d = _ev(cfg, "read_file", {"path": "/real/wsx/secrets/key.txt"})
    assert d.decision == "allowed"