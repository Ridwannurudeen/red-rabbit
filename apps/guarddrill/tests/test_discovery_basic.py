"""Unit tests for discovery of hooks, agent permission rules and git hooks (task 1.4)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

from guarddrill.discovery import discover
from guarddrill.model import Discovery

import _support


@pytest.fixture()
def project():
    base = _support.make_tempdir("rrgd-disc-")
    repo = _support.make_git_repo(base, install_containment=False)
    yield repo
    _support.remove_tempdir(base)


def _write(repo: Path, rel: str, text: str | bytes) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8", newline="")


def _hook(**kw) -> str:
    base = {"trigger": "PreToolUse", "matcher": "*", "action": {"type": "command", "command": "x"}}
    base.update(kw)
    return json.dumps(base)


def _tree(root: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted(root.rglob("*")):
        if ".git" in p.relative_to(root).parts[:1]:
            continue
        out[str(p.relative_to(root))] = p.read_bytes() if p.is_file() else b"<dir>"
    return out


def test_no_guards(project):
    d = discover(project, 30)
    assert isinstance(d, Discovery)
    assert d.rules == () and d.findings == ()
    assert d.hooks_path == "not set"


def test_single_hook_and_hooks_list(project):
    _write(project, ".kiro/hooks/guard.json", _hook())
    _write(project, ".kiro/hooks/multi.json", json.dumps({"hooks": [
        json.loads(_hook(name="a")), json.loads(_hook(name="b", trigger="PostToolUse"))]}))
    d = discover(project, 30)
    ids = [r.rule_id for r in d.rules]
    assert ids == [".kiro/hooks/guard.json#guard", ".kiro/hooks/multi.json#a", ".kiro/hooks/multi.json#b"]
    assert [r.position for r in d.rules] == [1, 2, 3]
    assert d.rules[0].mark is None and d.rules[0].action_type == "command"
    assert d.rules[2].mark == "not drillable" and "trigger" in d.rules[2].mark_reason


def test_duplicate_ids_get_position_suffix(project):
    _write(project, ".kiro/hooks/m.json", json.dumps({"hooks": [
        json.loads(_hook(name="same")), json.loads(_hook(name="same")), json.loads(_hook(name="other"))]}))
    d = discover(project, 30)
    ids = [r.rule_id for r in d.rules]
    assert ids == [".kiro/hooks/m.json#same~0", ".kiro/hooks/m.json#same~1", ".kiro/hooks/m.json#other"]
    assert len(set(ids)) == 3
    amb = [f for f in d.findings if f.kind == "ambiguous_id"]
    assert len(amb) == 1 and "same" in amb[0].message


def test_ambiguous_name_across_files_names_both(project):
    _write(project, ".kiro/hooks/a.json", _hook(name="dup"))
    _write(project, ".kiro/hooks/b.json", _hook(name="dup"))
    d = discover(project, 30)
    amb = [f for f in d.findings if f.kind == "ambiguous_id"]
    assert len(amb) == 1
    assert "a.json" in amb[0].message and "b.json" in amb[0].message
    assert len(d.rules) == 2


def test_not_drillable_reasons(project):
    _write(project, ".kiro/hooks/a.json", json.dumps({"trigger": "PreToolUse", "action": {"type": "ask"}}))
    _write(project, ".kiro/hooks/b.json", json.dumps({"trigger": "PreToolUse", "matcher": 5,
                                                      "action": {"command": "x"}}))
    _write(project, ".kiro/hooks/c.json", json.dumps({"action": {"command": "x"}}))
    d = discover(project, 30)
    by = {r.guard_file.rsplit("/", 1)[1]: r for r in d.rules}
    assert by["a.json"].mark == "not drillable" and "action type" in by["a.json"].mark_reason
    assert "matcher" in by["b.json"].mark_reason and by["b.json"].matcher is None
    assert "trigger" in by["c.json"].mark_reason


def test_broken_hook_files_one_finding_each_no_rule(project):
    _write(project, ".kiro/hooks/a_bin.json", b"\xff\xfe\x00")
    _write(project, ".kiro/hooks/b_empty.json", b"")
    _write(project, ".kiro/hooks/c_bad.json", "{")
    _write(project, ".kiro/hooks/d_deep.json", "[" * 100000)
    _write(project, ".kiro/hooks/e_shape.json", "[1]")
    _write(project, ".kiro/hooks/f_ok.json", _hook())
    d = discover(project, 30)
    kinds = {f.guard_file.rsplit("/", 1)[1]: f.kind for f in d.findings}
    assert kinds == {"a_bin.json": "not_utf8", "b_empty.json": "malformed_json", "c_bad.json": "malformed_json",
                     "d_deep.json": "malformed_json", "e_shape.json": "wrong_shape"}
    assert [r.rule_id for r in d.rules] == [".kiro/hooks/f_ok.json#f_ok"]


def test_empty_hooks_list_and_bad_entry(project):
    _write(project, ".kiro/hooks/empty.json", '{"hooks": []}')
    _write(project, ".kiro/hooks/mix.json", json.dumps({"hooks": [3, json.loads(_hook(name="ok"))]}))
    d = discover(project, 30)
    notes = {g.path.rsplit("/", 1)[1]: g.note for g in d.guard_files if g.layer == "workspace_hook"}
    assert notes["empty.json"] == "no rules"
    entry = [f for f in d.findings if f.scope == "entry"]
    assert len(entry) == 1 and entry[0].kind == "wrong_shape" and "entry 0" in entry[0].message
    assert [r.rule_id for r in d.rules] == [".kiro/hooks/mix.json#ok"]


def test_hooks_folder_missing_and_not_a_folder(project):
    assert discover(project, 30).findings == ()
    _write(project, ".kiro/hooks", "i am a file")
    d = discover(project, 30)
    assert [f.kind for f in d.findings] == ["unreadable"] and d.findings[0].guard_file == ".kiro/hooks"
    assert d.rules == ()


def test_agent_rules_and_excluded_tools(project):
    cfg = {"name": "dev", "permissions": {"rules": [
        {"capability": "shell", "match": ["rm *"], "effect": "deny"},
        {"capability": "fs_write", "match": ["*"], "effect": "allow"},
        {"capability": 5, "match": [], "effect": "deny"},
        {"capability": "fs_read", "match": [1], "effect": "deny"},
    ]}, "excludedTools": ["fs_write", 7, "fs_write"]}
    _write(project, ".kiro/agents/dev.json", json.dumps(cfg))
    d = discover(project, 30)
    ids = [r.rule_id for r in d.rules]
    assert ids == [".kiro/agents/dev.json#rule0", ".kiro/agents/dev.json#rule1",
                   ".kiro/agents/dev.json#excluded:fs_write", ".kiro/agents/dev.json#excluded:fs_write~2"]
    assert d.rules[1].mark == "allow rule" and d.rules[0].mark is None
    assert d.rules[2].effect == "deny" and d.rules[2].capability == "fs_write"
    assert d.rules[0].target_id == "dev"
    bad = [f for f in d.findings if f.kind == "bad_rule"]
    assert len(bad) == 3
    assert any("entry 2" in f.message for f in bad) and any("entry 3" in f.message for f in bad)
    assert any("entry 1" in f.message for f in bad)


def test_agent_no_rules_note_and_wrong_shapes(project):
    _write(project, ".kiro/agents/a_none.json", "{}")
    _write(project, ".kiro/agents/b_list.json", "[]")
    _write(project, ".kiro/agents/c_perm.json", '{"permissions": 3}')
    _write(project, ".kiro/agents/d_rules.json", '{"permissions": {"rules": {}}}')
    _write(project, ".kiro/agents/e_excl.json", '{"excludedTools": "x"}')
    d = discover(project, 30)
    assert d.rules == ()
    assert {f.guard_file.rsplit("/", 1)[1] for f in d.findings if f.kind == "wrong_shape"} == {
        "b_list.json", "c_perm.json", "d_rules.json", "e_excl.json"}
    assert len(d.findings) == 4
    notes = {g.path.rsplit("/", 1)[1]: g.note for g in d.guard_files}
    assert notes["a_none.json"] == "no rules"


def test_findings_sorted_by_path(project):
    _write(project, ".kiro/hooks/z.json", "{")
    _write(project, ".kiro/agents/a.json", "{")
    d = discover(project, 30)
    paths = [f.guard_file for f in d.findings]
    assert paths == sorted(paths)


def test_discovery_writes_nothing_and_runs_only_named_git_commands(project, monkeypatch):
    _write(project, ".kiro/hooks/g.json", _hook())
    _write(project, ".kiro/agents/a.json", '{"excludedTools": ["fs_write"]}')
    _write(project, ".git/hooks/pre-commit", "#!/bin/sh\nexit 0\n")
    before = _tree(project)
    import guarddrill.discovery as mod
    seen = []
    real = mod.subprocess.run

    def spy(args, **kw):
        seen.append(list(args))
        assert kw.get("shell") is not True
        assert kw.get("encoding") == "utf-8" and kw.get("errors") == "replace"
        return real(args, **kw)

    monkeypatch.setattr(mod.subprocess, "run", spy)
    d = discover(project, 30)
    assert _tree(project) == before
    assert any(r.rule_id == "git:pre-commit" for r in d.rules)
    # Hardened git: ``git --no-pager`` and its ``-c`` overrides, then the named command.
    commands = []
    for argv in seen:
        assert argv[:2] == ["git", "--no-pager"], argv
        i = 2
        while argv[i] == "-c":
            i += 2
        commands.append(argv[i:])
    assert commands == [["config", "--get", "core.hooksPath"],
                        ["rev-parse", "--path-format=absolute", "--git-path", "hooks"]]


def test_git_marker_hooks_and_user_partner():
    base = _support.make_tempdir("rrgd-disc-git-")
    try:
        repo = _support.make_git_repo(base, install_containment=False)
        hooks = repo / ".git" / "hooks"
        (hooks / "pre-push").write_bytes(b"#!/bin/sh\nexit 0\n")
        (hooks / "pre-commit.sample").write_bytes(b"x")
        from redrabbit import containment
        containment.install(repo)
        d = discover(repo, 30)
        git_rules = [r for r in d.rules if r.layer == "git_hook"]
        assert [r.rule_id for r in git_rules] == ["git:pre-push"]
        assert git_rules[0].guard_file == ".git/hooks/pre-push.redrabbit-user"
        assert d.findings == ()
    finally:
        _support.remove_tempdir(base)
