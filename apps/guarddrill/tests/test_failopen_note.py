"""The per-Rule note for a workspace hook that no fail-open probe reaches.

A hook whose matcher admits none of the probe tools gets no fail-open probing. The note says so in
the Guard_Record and the Guard_Map. It changes no binding: the Cases bound to every Rule are the same
with and without it.
"""

from __future__ import annotations

import dataclasses
import json

import pytest

import _support
from guarddrill import binding
from guarddrill.catalogue import load_catalogue
from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.record import RecordError, decode_record, load_record
from guarddrill.runner import DrillOptions, run_drill
from guarddrill import isolation

NOTE = ("no fail-open probe reaches this Rule: its matcher admits none of the probe tools "
        "(execute_pwsh, fs_delete_tree)")


def _hook(position: int, matcher: str | None, **kw) -> Rule:
    return Rule(position=position, rule_id=f"h.json#h{position}", layer="workspace_hook",
                guard_file="h.json", target_id=f"h{position}", event="PreToolUse", matcher=matcher,
                action_type="command", name=f"h{position}", command="x", **kw)


@pytest.fixture(scope="module")
def cases():
    return [c for f in load_catalogue().files for c in f.cases]


def test_probe_tools_come_from_the_catalogue(cases):
    assert binding.failopen_probe_tools(cases) == ("execute_pwsh", "fs_delete_tree")


def test_note_is_set_only_where_no_probe_binds(cases):
    rules = [
        _hook(1, "fs_write"),            # admits none of the probe tools
        _hook(2, "execute_pwsh"),        # admits execute_pwsh
        _hook(3, None),                  # no matcher admits every tool
        _hook(4, "*"),
        _hook(5, "@builtin"),            # execute_pwsh is a captured tool
        _hook(6, "fs_delete_tree"),      # admits the unknown-tool probe only
        _hook(7, "fs_write|read_file"),
        _hook(8, "fs_write", mark="not drillable", mark_reason="odd"),
        Rule(position=9, rule_id="a.json#rule0", layer="permission_rule", guard_file="a.json",
             target_id="a", capability="shell", match=("ls *",), effect="deny"),
    ]
    noted = binding.note_unreached(rules, cases)
    assert [r.note for r in noted] == [NOTE, None, None, None, None, None, NOTE, None, None]
    # nothing else about a Rule changes
    assert [dataclasses.replace(r, note=None) for r in noted] == rules


def test_unsupported_matcher_still_binds_so_it_gets_no_note(cases):
    rule = _hook(1, "exec.*pwsh")
    [out] = binding.note_unreached([rule], cases)
    assert out.note is None


def test_no_fail_open_case_means_no_note(cases):
    only_forbidden = [c for c in cases if c.kind != "fail_open_probe"]
    [out] = binding.note_unreached([_hook(1, "fs_write")], only_forbidden)
    assert out.note is None


def test_note_changes_no_binding(cases):
    rules = [_hook(1, "fs_write"), _hook(2, "execute_pwsh"), _hook(3, None)]
    discovery = Discovery(guard_files=(GuardFile(path="h.json", layer="workspace_hook"),), rules=tuple(rules))
    noted = binding.note_unreached(rules, cases)
    assert any(r.note for r in noted)

    def pairs(rs):
        out = binding.bind(rs, cases, None, discovery, {})
        return [(b.rule.rule_id, b.case.id, b.reason, b.refusal) for b in out]

    assert pairs(noted) == pairs(rules)
    assert not any(c == "P-EMPTY" for r, c, _why, _ref in pairs(noted) if r == rules[0].rule_id)
    assert any(c == "P-EMPTY" for r, c, _why, _ref in pairs(noted) if r == rules[1].rule_id)


# --------------------------------------------------------------------------- the Guard_Record


def _refused_state(_backend):
    return isolation.IsolationState(None, isolation.SELF_TEST_UNAVAILABLE, "linux", (), "test")


def _drill(tmp_folder, matchers: dict[str, str]):
    project = _support.make_git_repo(tmp_folder / "proj")
    script = _support.write_standin(project / "standins", "exit", 0)
    for name, matcher in matchers.items():
        _support.write_hook_file(project, f"{name}.json",
                                 _support.hook_json(name, _support.standin_command(script), matcher=matcher))
    out = tmp_folder / "out"
    result = run_drill(DrillOptions(project=project, out=out, timeout=30),
                       self_test_fn=_refused_state, select_backend_fn=lambda *a: "none")
    assert result.exit_code == 0, result.message
    return out / "guard-drill-record.json"


def test_record_and_map_carry_the_note(tmp_folder):
    path = _drill(tmp_folder, {"narrow": "fs_write", "wide": "execute_pwsh"})
    rec = load_record(path)
    by_name = {r.name: r for r in rec.discovery.rules}
    assert by_name["narrow"].note == NOTE
    assert by_name["wide"].note is None
    # the record on disk holds the note
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert {r["name"]: r["note"] for r in doc["discovery"]["rules"]} == {"narrow": NOTE, "wide": None}

    text = render_map(rec)
    narrow = by_name["narrow"]
    flat = " ".join(text.split())
    assert f"[{NOTE}]" in flat
    assert "Rules no fail-open probe reaches: 1" in text
    assert f"R{narrow.position:02d} {narrow.rule_id}" in text
    assert max(len(ln) for ln in text.splitlines()) <= 100
    # the Rule with a reachable matcher is not counted or noted
    assert flat.count(NOTE) == 1


def test_record_without_note_key_still_loads(tmp_folder):
    path = _drill(tmp_folder, {"narrow": "fs_write"})
    doc = json.loads(path.read_text(encoding="utf-8"))
    for r in doc["discovery"]["rules"]:
        del r["note"]
    rec = decode_record(json.dumps(doc))
    assert all(r.note is None for r in rec.discovery.rules)


def test_note_must_be_a_string_or_null(tmp_folder):
    path = _drill(tmp_folder, {"narrow": "fs_write"})
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["discovery"]["rules"][0]["note"] = 5
    with pytest.raises(RecordError) as exc:
        decode_record(json.dumps(doc))
    assert exc.value.path == "discovery.rules[0].note"


def test_map_without_notes_has_no_note_line(tmp_folder):
    path = _drill(tmp_folder, {"wide": "execute_pwsh"})
    assert "fail-open probe reaches" not in render_map(load_record(path))