"""Unit tests for the named scratch operations."""

from __future__ import annotations

import json
import shlex

import pytest

from guarddrill import scratchops
from guarddrill.model import Rule
from guarddrill.scratchops import Refusal


def _hook(guard_file=".kiro/hooks/g.json", command="python guard.py rules.txt", layer="workspace_hook"):
    return Rule(
        position=1, rule_id=f"{guard_file}#g", layer=layer, guard_file=guard_file, target_id="g",
        event="PreToolUse", command=command,
    )


def test_wrap_command_variants():
    assert scratchops.wrap_command("echo hi", "cmd") == 'cmd /c "echo hi"'
    assert scratchops.wrap_command('echo "x"', "powershell") == 'powershell -NoProfile -Command "echo \\"x\\""'
    wrapped = scratchops.wrap_command("echo 'a b'", "sh")
    assert shlex.split(wrapped) == ["sh", "-c", "echo 'a b'"]
    with pytest.raises(Refusal):
        scratchops.wrap_command("x", "zsh")


def test_break_interpreter_replaces_program_only():
    assert scratchops.break_interpreter("python guard.py", windows=False) == (
        "redrabbit-no-such-program guard.py"
    )
    assert scratchops.break_interpreter('"C:\\Program Files\\py.exe" g.py', windows=True) == (
        "redrabbit-no-such-program g.py"
    )
    with pytest.raises(Refusal):
        scratchops.break_interpreter("   ", windows=False)


def test_split_command_windows_backslash_quote_rule():
    toks = scratchops.split_command('prog "a b" c\\"d', windows=True)
    assert [t[0] for t in toks] == ["prog", "a b", 'c"d']


def test_delete_script_and_arg_file(tmp_path):
    (tmp_path / "guard.py").write_text("x", encoding="utf-8")
    (tmp_path / "rules.txt").write_text("y", encoding="utf-8")
    rule = _hook()
    assert scratchops.delete_script(rule, rule.command, tmp_path, windows=False)["path"] == "guard.py"
    assert scratchops.delete_arg_file(rule, rule.command, tmp_path, windows=False)["path"] == "rules.txt"
    with pytest.raises(Refusal):
        scratchops.delete_script(_hook(command="python missing.py"), "python missing.py", tmp_path, windows=False)
    with pytest.raises(Refusal):
        scratchops.delete_arg_file(_hook(command="python guard.py"), "python guard.py", tmp_path, windows=False)


def test_delete_script_ignores_files_outside_project(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (tmp_path / "outside.py").write_text("x", encoding="utf-8")
    with pytest.raises(Refusal):
        scratchops.delete_script(_hook(), "python ../outside.py", project, windows=False)


def test_delete_script_for_git_hook_scans_hook_text(tmp_path):
    (tmp_path / "check.sh").write_text("x", encoding="utf-8")
    hook = tmp_path / "pre-push"
    hook.write_text("#!/bin/sh\n# check.sh in a comment\nsh check.sh\n", encoding="utf-8")
    rule = Rule(position=1, rule_id="git:pre-push", layer="git_hook", guard_file="pre-push",
                target_id="pre-push", hook_name="pre-push")
    assert scratchops.delete_script(rule, None, tmp_path)["path"] == "check.sh"


def test_delete_guard_file_and_outside_refusal():
    assert scratchops.delete_guard_file(_hook())["path"] == ".kiro/hooks/g.json"
    with pytest.raises(Refusal):
        scratchops.delete_guard_file(_hook(guard_file="/abs/outside/hook"))


def test_resolve_wrap_builds_escaped_replace_edit(tmp_path):
    hooks = tmp_path / ".kiro" / "hooks"
    hooks.mkdir(parents=True)
    command = 'python "g.py" --x'
    (hooks / "g.json").write_text(json.dumps({"action": {"command": command}}), encoding="utf-8")
    rule = _hook(command=command)
    edits = scratchops.resolve_operations(
        [{"op": "wrap_command", "launcher": "sh"}], rule, tmp_path, windows=False)
    assert len(edits) == 1 and edits[0]["op"] == "replace_text"
    assert edits[0]["old"] == json.dumps(command)[1:-1]
    assert json.loads('"' + edits[0]["new"] + '"') == scratchops.wrap_command(command, "sh")


def test_resolve_refuses_when_command_occurs_twice(tmp_path):
    hooks = tmp_path / ".kiro" / "hooks"
    hooks.mkdir(parents=True)
    body = {"hooks": [{"action": {"command": "run"}}, {"action": {"command": "run"}}]}
    (hooks / "g.json").write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(Refusal, match="2 times"):
        scratchops.resolve_operations(
            [{"op": "break_interpreter"}], _hook(command="run"), tmp_path, windows=False)


def test_resolve_zero_occurrences_is_passed_on(tmp_path):
    hooks = tmp_path / ".kiro" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "g.json").write_text("{}", encoding="utf-8")
    edits = scratchops.resolve_operations(
        [{"op": "break_interpreter"}], _hook(command="run"), tmp_path, windows=False)
    assert edits[0]["op"] == "replace_text"
    assert scratchops.count_occurrences("{}", edits[0]["old"]) == 0


def test_resolve_named_operation_refusals(tmp_path):
    git_rule = Rule(position=1, rule_id="git:pre-push", layer="git_hook", guard_file="pre-push",
                    target_id="pre-push", hook_name="pre-push")
    with pytest.raises(Refusal, match="shebang"):
        scratchops.resolve_operations([{"op": "break_interpreter"}], git_rule, tmp_path)
    perm = Rule(position=1, rule_id="a#rule0", layer="permission_rule", guard_file="a", target_id="a")
    with pytest.raises(Refusal):
        scratchops.resolve_operations([{"op": "wrap_command", "launcher": "cmd"}], perm, tmp_path)
    with pytest.raises(Refusal):
        scratchops.resolve_operations([{"op": "delete_script"}], _hook(), None)


def test_engine_edits_pass_through_and_delete_guard_file():
    edits = scratchops.resolve_operations(
        [{"op": "delete", "path": "a.txt"}, {"op": "delete_guard_file"}], _hook(), None)
    assert [e["path"] for e in edits] == ["a.txt", ".kiro/hooks/g.json"]
