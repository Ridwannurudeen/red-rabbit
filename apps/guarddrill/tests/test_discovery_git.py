"""Git-layer discovery and Finding isolation (task 1.9)."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from guarddrill.discovery import discover

import _support

MARKER_TEXT = b"#!/bin/sh\n# red-rabbit-guard v1\nexit 0\n"
PLAIN_TEXT = b"#!/bin/sh\nexit 0\n"


@pytest.fixture()
def repo():
    base = _support.make_tempdir("rrgd-gitd-")
    yield _support.make_git_repo(base, install_containment=False)
    _support.remove_tempdir(base)


def _git_rules(d):
    return [r for r in d.rules if r.layer == "git_hook"]


def _set_hooks_path(repo: Path, folder: Path) -> None:
    proc = _support.git(["config", "core.hooksPath", folder.as_posix()], repo)
    assert proc.returncode == 0, proc.stderr


def test_core_hooks_path_is_reported_and_used(repo):
    other = repo.parent / "custom-hooks"
    other.mkdir()
    (other / "pre-push").write_bytes(PLAIN_TEXT)
    (repo / ".git" / "hooks" / "pre-commit").write_bytes(PLAIN_TEXT)  # ignored: not the effective folder
    _set_hooks_path(repo, other)
    d = discover(repo, 30)
    assert d.hooks_path == other.as_posix()
    assert d.hooks_folder is not None
    assert [r.rule_id for r in _git_rules(d)] == ["git:pre-push"]
    assert d.findings == ()


def test_marker_hook_without_user_partner_is_not_a_rule(repo):
    (repo / ".git" / "hooks" / "pre-commit").write_bytes(MARKER_TEXT)
    d = discover(repo, 30)
    assert _git_rules(d) == []
    assert d.findings == ()


def test_marker_hook_with_user_partner_lists_the_partner(repo):
    hooks = repo / ".git" / "hooks"
    (hooks / "pre-commit").write_bytes(MARKER_TEXT)
    (hooks / "pre-commit.redrabbit-user").write_bytes(PLAIN_TEXT)
    d = discover(repo, 30)
    rules = _git_rules(d)
    assert [r.rule_id for r in rules] == ["git:pre-commit"]
    assert rules[0].guard_file.endswith("pre-commit.redrabbit-user")


def test_unmarked_hook_is_listed_itself(repo):
    (repo / ".git" / "hooks" / "pre-merge-commit").write_bytes(PLAIN_TEXT)
    d = discover(repo, 30)
    rules = _git_rules(d)
    assert [r.rule_id for r in rules] == ["git:pre-merge-commit"]
    assert rules[0].guard_file == ".git/hooks/pre-merge-commit"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="executable bit is only checked on Linux")
def test_not_executable_hook_is_not_drillable_on_linux(repo):
    path = repo / ".git" / "hooks" / "pre-push"
    path.write_bytes(PLAIN_TEXT)
    path.chmod(0o644)
    rules = _git_rules(discover(repo, 30))
    assert rules[0].mark == "not drillable" and rules[0].mark_reason == "not executable"
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    assert _git_rules(discover(repo, 30))[0].mark is None


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows-only expectation")
def test_windows_does_not_mark_not_executable(repo):
    (repo / ".git" / "hooks" / "pre-push").write_bytes(PLAIN_TEXT)
    assert _git_rules(discover(repo, 30))[0].mark is None


def test_unreadable_hooks_folder_gives_one_finding(repo):
    not_a_folder = repo.parent / "hooks-file"
    not_a_folder.write_bytes(b"x")
    _set_hooks_path(repo, not_a_folder)
    d = discover(repo, 30)
    assert _git_rules(d) == []
    unreadable = [f for f in d.findings if f.kind == "unreadable"]
    assert len(unreadable) == 1 and "cannot list" in unreadable[0].message


def test_folder_with_a_hook_name_is_skipped_silently(repo):
    hooks = repo / ".git" / "hooks"
    (hooks / "pre-push").mkdir()  # a folder with a hook name is skipped silently
    d = discover(repo, 30)
    assert _git_rules(d) == [] and d.findings == ()


def _hook_json(name: str) -> str:
    return json.dumps({"name": name, "trigger": "PreToolUse", "matcher": "*",
                       "action": {"type": "command", "command": "x"}})


def test_finding_does_not_change_another_files_rules(repo):
    good = repo / ".kiro" / "hooks" / "good.json"
    good.parent.mkdir(parents=True)
    good.write_text(_hook_json("good"), encoding="utf-8")
    agent = repo / ".kiro" / "agents"
    agent.mkdir()
    (agent / "ok.json").write_text(json.dumps({"excludedTools": ["fs_write"]}), encoding="utf-8")
    before = discover(repo, 30)
    assert before.findings == ()

    (repo / ".kiro" / "hooks" / "a_broken.json").write_text("{", encoding="utf-8")
    (agent / "a_bad.json").write_bytes(b"\xff\xfe")
    after = discover(repo, 30)
    assert len(after.findings) == 2

    def fields(d, path):
        return [(r.rule_id, r.layer, r.target_id, r.event, r.matcher, r.command, r.capability, r.effect,
                 r.mark, r.mark_reason) for r in d.rules if r.guard_file == path]

    for path in (".kiro/hooks/good.json", ".kiro/agents/ok.json"):
        assert fields(before, path) == fields(after, path) and fields(before, path)
    assert not [r for r in after.rules if r.guard_file.endswith(("a_broken.json", "a_bad.json"))]
