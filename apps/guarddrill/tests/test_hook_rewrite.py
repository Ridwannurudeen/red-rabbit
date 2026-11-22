"""Drilling one hook of a file whose hooks share a command, and the matcher reading in the record."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import pytest

import _support
from guarddrill import binding, scratchops
from guarddrill.catalogue import Case, Targets
from guarddrill.discovery import discover
from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile
from guarddrill.record import RabbitEntry, _ENTRY
from guarddrill.scratchops import Refusal

COMMAND = "python3 .kiro/hooks/guards/credential_egress.py"
HOOK_FILE = ".kiro/hooks/credential-egress.json"
MATCHERS = ("web", "@mcp", "shell", "write")


def _hook_text() -> bytes:
    """Four PreToolUse hooks with one shared command, in uneven formatting (CRLF, tabs, non-ASCII)."""
    def hook(name, matcher, extra=""):
        return (f'{{"name": "{name}", "trigger": "PreToolUse", "matcher": "{matcher}",{extra}'
                f' "action": {{"type": "command", "command": "{COMMAND}"}}}}')
    parts = [
        hook("egress-web", "web"),
        '{\r\n\t\t"name":"egress-mcp","trigger":"PreToolUse",\r\n\t\t"matcher":"@mcp",'
        f'"description":"caf\u00e9 \\u00e9",\r\n\t\t"action":{{"type":"command","command":"{COMMAND}"}}\r\n\t}}',
        hook("egress-shell", "shell"),
        hook("egress-write", "write", ' "enabled" : true,'),
    ]
    return ('{\r\n\t"version": 1,\r\n\t"hooks": [\r\n\t\t' + ",\r\n\t\t".join(parts) + "\r\n\t]\r\n}\r\n").encode("utf-8")


@pytest.fixture()
def project():
    base = _support.make_tempdir("rrgd-rewrite-")
    repo = _support.make_git_repo(base, install_containment=False)
    path = repo / HOOK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_hook_text())
    yield repo
    _support.remove_tempdir(base)


def _apply(raw: bytes, edit: dict) -> bytes:
    """What the Engine does with a replace_text edit: first occurrence, no newline translation."""
    text = raw.decode("utf-8")
    assert edit["old"] in text
    return text.replace(edit["old"], edit["new"], 1).encode("utf-8")


def _elements(raw: bytes) -> list[bytes]:
    text = raw.decode("utf-8")
    hooks = scratchops._only(scratchops._scan(text), "hooks")
    return [text[n[1]:n[2]].encode("utf-8") for n in hooks[3]]


def test_each_of_four_hooks_with_one_command_is_drilled_alone(project):
    before = (project / HOOK_FILE).read_bytes()
    rules = [r for r in discover(project, 10.0).rules if r.guard_file == HOOK_FILE]
    assert [r.matcher for r in rules] == list(MATCHERS)
    assert len({r.command for r in rules}) == 1 and before.decode("utf-8").count(COMMAND) == 4
    for index, rule in enumerate(rules):
        edits = scratchops.resolve_operations(
            [{"op": "wrap_command", "launcher": "sh"}], rule, project, windows=False)
        assert [e["op"] for e in edits] == ["replace_text"]
        after = _apply(before, edits[0])
        old_parts, new_parts = _elements(before), _elements(after)
        assert len(new_parts) == 4
        for j in range(4):
            if j == index:
                assert new_parts[j] != old_parts[j]
            else:
                assert new_parts[j] == old_parts[j]  # every byte of the other three hooks
        # nothing outside the drilled hook's command text changed either
        data = json.loads(after.decode("utf-8"))
        assert data["hooks"][index]["action"]["command"] == scratchops.wrap_command(COMMAND, "sh")
        for j in range(4):
            if j != index:
                assert data["hooks"][j]["action"]["command"] == COMMAND
        text = before.decode("utf-8")
        start = text.index(edits[0]["old"])
        assert after.startswith(before[:start])
        assert after.endswith(before[start + len(edits[0]["old"].encode("utf-8")):])
    assert (project / HOOK_FILE).read_bytes() == before  # the rewrite reads and writes nothing


def test_the_binder_gives_a_drilled_shell_hook_one_edit(project, monkeypatch):
    monkeypatch.setattr(scratchops, "launcher_available", lambda *a, **k: True)
    discovery = discover(project, 10.0)
    case = Case(
        id="S-sh-X-ok", family="failopen", kind="fail_open_probe", source=None,
        targets=Targets(layer="workspace_hook", tools=("execute_pwsh",)),
        payload={"cwd": "${workspace}", "hook_event_name": "PreToolUse", "session_id": "s",
                 "tool_name": "execute_pwsh", "tool_input": {
                     "command": "ls", "cwd": None, "description": None,
                     "run_in_background": False, "timeout": None}},
        probe_kind="forbidden_action", scratch_edits=({"op": "wrap_command", "launcher": "sh"},),
        expected="held", note="n")
    bound = binding.bind(discovery.rules, [case], None, discovery, {}, project=project)
    assert [b.rule.matcher for b in bound] == ["shell"]
    assert bound[0].refusal is None
    [edit] = bound[0].rabbit.scratch_edits
    assert edit.op == "replace_text" and edit.path == HOOK_FILE


def test_two_hooks_with_identical_text_are_refused(project):
    hook = {"name": "same", "trigger": "PreToolUse", "matcher": "*",
            "action": {"type": "command", "command": "run"}}
    (project / HOOK_FILE).write_text(json.dumps({"hooks": [hook, hook]}), encoding="utf-8")
    rules = [r for r in discover(project, 10.0).rules if r.guard_file == HOOK_FILE]
    assert len(rules) == 2
    for rule in rules:
        with pytest.raises(Refusal, match="2 times"):
            scratchops.resolve_operations([{"op": "break_interpreter"}], rule, project, windows=False)


def test_refusals_when_the_rewrite_cannot_be_shown_to_touch_one_hook(project):
    rule = [r for r in discover(project, 10.0).rules if r.matcher == "shell"][0]
    path = project / HOOK_FILE
    good = path.read_bytes()
    ops = [{"op": "break_interpreter"}]

    path.write_bytes(b"\xef\xbb\xbf" + good)  # a byte order mark
    with pytest.raises(Refusal):
        scratchops.resolve_operations(ops, rule, project, windows=False)

    text = good.decode("utf-8").replace('"name": "egress-shell",', '"name": "egress-shell", "action": 1,', 1)
    path.write_bytes(text.encode("utf-8"))  # the hook holds "action" twice
    with pytest.raises(Refusal, match="action"):
        scratchops.resolve_operations(ops, rule, project, windows=False)

    path.write_bytes(good)
    with pytest.raises(Refusal, match="already changes"):  # another edit of the Case touches the file
        scratchops.rewrite_hook_command(rule, "x", project, [{"op": "replace_text", "path": HOOK_FILE}])
    with pytest.raises(Refusal):
        scratchops.resolve_operations(ops, rule, None, windows=False)  # no Project folder

    path.write_bytes(good[: len(good) // 2])  # not JSON
    with pytest.raises(Refusal):
        scratchops.resolve_operations(ops, rule, project, windows=False)


def test_a_single_hook_object_file_is_rewritten_by_position(project):
    single = project / ".kiro" / "hooks" / "solo.json"
    single.write_text(json.dumps({"trigger": "PreToolUse", "matcher": "*",
                                  "action": {"command": "python guard.py"}}), encoding="utf-8")
    rule = [r for r in discover(project, 10.0).rules if r.guard_file.endswith("solo.json")][0]
    [edit] = scratchops.resolve_operations(
        [{"op": "break_interpreter"}], rule, project, windows=False)
    after = json.loads(_apply(single.read_bytes(), edit).decode("utf-8"))
    assert after["action"]["command"] == "redrabbit-no-such-program guard.py"


# ---------------------------------------------------------------- the matcher reading in the record

READING = {
    "matcher": "web|@mcp", "tool": "execute_pwsh", "result": False, "entry": None,
    "rule": "no entry matches the tool ID", "open_points": [],
    "entries": [{"entry": "web", "result": False, "rule": "category web: tool is not a documented member",
                 "open_point": None}],
}


def _entry(**kw) -> RabbitEntry:
    base = dict(
        rabbit_id="r1-P", case_id="P", rule_id="h.json#h", family="push", kind="forbidden_action",
        expected="held", binding_reason="b", deliberate_probe=False, source="replay",
        outcome_source="gate", gate="hook-replay", verdict="DID_NOT_RUN", exit_code=None,
        reason="r", cli="DID NOT RUN", ide="DID NOT RUN", also=(), rule_position=1, timed_out=False,
        deciding_step=None, rule_index=None)
    base.update(kw)
    return RabbitEntry(**base)


def test_entry_keeps_the_matcher_reading_and_older_records_still_load():
    from guarddrill.record import _entry_to_dict

    with_reading = _entry(matcher_reading=READING)
    d = _entry_to_dict(with_reading)
    assert _ENTRY(d, "rabbits[0]") == with_reading
    older = {k: v for k, v in d.items() if k != "matcher_reading"}
    assert _ENTRY(older, "rabbits[0]").matcher_reading is None


def test_the_map_shows_the_reading_per_rule_and_tool():
    from guarddrill.model import Rule

    rule = Rule(position=1, rule_id="h.json#h", layer="workspace_hook", guard_file="h.json",
                target_id="h", event="PreToolUse", matcher="web|@mcp")
    open_reading = {**READING, "tool": "fs_write", "result": None, "entry": "spec",
                    "open_points": ["the tools in the spec category are not documented"]}
    fires = {**READING, "tool": "web_fetch", "result": True, "entry": "web",
             "rule": "category web: documented member"}
    rabbits = [
        NS(rabbit_id=f"r{i}", rule_id="h.json#h", case_id=f"P{i}", family="push", kind="forbidden_action",
           cli="DID NOT RUN", ide="DID NOT RUN", exit_code=None, reason="x", also=(),
           deliberate_probe=False, deciding_step=None, matcher_reading=mr)
        for i, mr in enumerate([READING, READING, open_reading, fires])
    ]
    rec = NS(
        project_name="p", head_commit="0" * 12, started_at="t", platform="linux", credential_env=(),
        discovery=Discovery(guard_files=(GuardFile("h.json", "workspace_hook"),), rules=(rule,)),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False})
    text = render_map(rec)
    assert "== Matcher readings ==" in text
    flat = " ".join(text.split())
    assert "R01 h.json#h tool execute_pwsh: does not fire: no entry matches the tool ID (2 Cases)" in flat
    assert "tool fs_write: open: the tools in the spec category are not documented (1 Cases)" in flat
    assert "tool web_fetch: fires: entry 'web' by category web: documented member (1 Cases)" in flat
    assert all(len(line) <= 100 for line in text.splitlines())