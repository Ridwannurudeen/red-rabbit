"""Property test for discovery over real temporary git repositories (task 1.7)."""

from __future__ import annotations

import json
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.discovery import discover

import _support

# Broken file contents: (bytes, expected Finding kind). Each fails at exactly one check.
BROKEN = {
    "empty": (b"", "malformed_json"),
    "not_utf8": (b"\xff\xfe\x80{}", "not_utf8"),
    "not_json": (b"{not json", "malformed_json"),
    "deep": (b"[" * 20000 + b"]" * 20000, "malformed_json"),
    "wrong_shape": (b"[1, 2, 3]", "wrong_shape"),
}

hook_entry = st.fixed_dictionaries({
    "name": st.sampled_from(["a", "b", "c"]),
    "trigger": st.sampled_from(["PreToolUse", "PermissionRequest"]),
    "action": st.just({"type": "command", "command": "x"}),
})
agent_rule = st.fixed_dictionaries({
    "capability": st.sampled_from(["shell", "write", "read"]),
    "match": st.lists(st.sampled_from(["*", "a*", "b?"]), max_size=2),
    "effect": st.sampled_from(["allow", "deny"]),
})

valid_hook_file = st.lists(hook_entry, min_size=1, max_size=4).map(lambda h: ("valid", {"hooks": h}))
valid_agent_file = st.tuples(
    st.lists(agent_rule, max_size=3),
    st.lists(st.sampled_from(["fs_write", "read_file", "execute_pwsh"]), max_size=2),
).filter(lambda t: t[0] or t[1]).map(
    lambda t: ("valid", {"name": "ag", "permissions": {"rules": t[0]}, "excludedTools": t[1]}))
broken_file = st.sampled_from(sorted(BROKEN)).map(lambda k: ("broken", k))

hook_files = st.lists(st.one_of(valid_hook_file, broken_file), max_size=5)
agent_files = st.lists(st.one_of(valid_agent_file, broken_file), max_size=5)


def _write_files(repo: Path, folder: str, specs: list) -> list[tuple[str, tuple]]:
    out = []
    root = repo / ".kiro" / folder
    for i, spec in enumerate(specs):
        rel = f".kiro/{folder}/f{i}.json"
        root.mkdir(parents=True, exist_ok=True)
        if spec[0] == "valid":
            data = json.dumps(spec[1], indent=2).encode("utf-8")
        else:
            data = BROKEN[spec[1]][0]
        (repo / rel).write_bytes(data)
        out.append((rel, spec))
    return out


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else b"<dir>"
        for p in sorted(root.rglob("*"))
    }


# Feature: guard-drill, Property 19: Discovery yields unique Rule_Ids and one finding per broken file
# **Validates: Requirements 2.1, 2.3, 2.4, 2.8, 2.9, 3.1, 3.2, 3.3, 3.5, 3.6, 5.1, 5.2, 5.3, 5.4, 5.5**
@settings(max_examples=10, deadline=None)
@given(hooks=hook_files, agents=agent_files)
def test_discovery_unique_ids_one_finding_per_broken_file(hooks, agents):
    base = _support.make_tempdir("rrgd-p19-")
    try:
        repo = _support.make_git_repo(base, install_containment=False)
        written = _write_files(repo, "hooks", hooks) + _write_files(repo, "agents", agents)
        before = _snapshot(repo / ".kiro") if (repo / ".kiro").exists() else {}

        result = discover(repo, timeout=60)

        ids = [r.rule_id for r in result.rules]
        assert len(ids) == len(set(ids)), "Rule_Ids must be unique"
        assert [r.position for r in result.rules] == list(range(1, len(ids) + 1))

        for rel, spec in written:
            file_rules = [r for r in result.rules if r.guard_file == rel]
            file_findings = [f for f in result.findings if f.guard_file == rel and f.scope == "file"]
            if spec[0] == "broken":
                assert file_rules == [], rel
                assert len(file_findings) == 1, (rel, file_findings)
                assert file_findings[0].kind == BROKEN[spec[1]][1], (rel, spec[1])
            else:
                assert file_findings == [], rel
                data = spec[1]
                if "hooks" in data:
                    expected = len(data["hooks"])
                    assert [r.event for r in file_rules] == [h["trigger"] for h in data["hooks"]]
                else:
                    n_rules = len(data["permissions"]["rules"])
                    expected = n_rules + len(data["excludedTools"])
                    assert [r.capability for r in file_rules] == (
                        [r["capability"] for r in data["permissions"]["rules"]] + data["excludedTools"])
                assert len(file_rules) == expected, rel

        after = _snapshot(repo / ".kiro") if (repo / ".kiro").exists() else {}
        assert before == after, "guard folders must be byte-identical afterwards"
    finally:
        _support.remove_tempdir(base)
