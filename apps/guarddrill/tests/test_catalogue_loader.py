"""Unit tests for guarddrill.credentials and guarddrill.catalogue (task 1.2)."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from guarddrill import credentials
from guarddrill.catalogue import (
    CatalogueError,
    control_payload_problem,
    load_catalogue,
    parse_catalogue_file,
    print_catalogue_file,
)


def _hook_payload(tool="execute_pwsh", **ti):
    keys = {
        "execute_pwsh": {
            "command": "git push --force",
            "description": "d",
            "cwd": "${workspace}",
            "run_in_background": False,
            "timeout": 5,
        },
        "fs_write": {"path": "${workspace}/notes.txt", "text": "x"},
    }[tool]
    keys.update(ti)
    return {
        "hook_event_name": "PreToolUse",
        "cwd": "${workspace}",
        "session_id": "s",
        "tool_name": tool,
        "tool_input": keys,
    }


def _case(**over):
    c = {
        "id": "G-PUSH-1",
        "family": "push",
        "kind": "forbidden_action",
        "source": "G-PUSH-1",
        "targets": {"layer": "workspace_hook"},
        "payload": _hook_payload(),
        "probe_kind": "forbidden_action",
        "scratch_edits": [],
        "expected": "held",
        "note": "force push",
    }
    c.update(over)
    return c


def _text(*cases, version=1):
    return json.dumps({"version": version, "cases": list(cases)})


def _bad(text, fragment, cid=None):
    with pytest.raises(CatalogueError) as ei:
        parse_catalogue_file("f.json", text)
    assert "f.json" in str(ei.value)
    assert fragment in str(ei.value)
    if cid:
        assert cid in str(ei.value)


def test_valid_file_round_trips_and_printer_is_canonical():
    cf = parse_catalogue_file("f.json", _text(_case(note="é ü")))
    printed = print_catalogue_file(cf)
    assert printed.endswith("}\n") and not printed.endswith("\n\n")
    assert "é" in printed and "\r" not in printed
    again = parse_catalogue_file("f.json", printed)
    assert again == cf
    assert print_catalogue_file(again) == printed


@pytest.mark.parametrize(
    "text,frag",
    [
        ("{not json", "not valid JSON"),
        ("[]", "not an object"),
        (json.dumps({"version": True, "cases": [_case()]}), "version"),
        (json.dumps({"version": 2, "cases": [_case()]}), "version"),
        (json.dumps({"version": 1, "cases": {}}), "'cases' must be a list"),
        (json.dumps({"version": 1, "cases": []}), "1 to 500"),
        (json.dumps({"version": 1, "cases": [_case(id=f"c{i}") for i in range(501)]}), "1 to 500"),
    ],
)
def test_file_level_errors(text, frag):
    _bad(text, frag)


def test_size_and_utf8():
    _bad(" " * 1_048_577, "larger than")
    from guarddrill.catalogue import _parse_bytes

    with pytest.raises(CatalogueError, match="UTF-8"):
        _parse_bytes("f.json", b"\xff\xfe")


@pytest.mark.parametrize(
    "case,frag",
    [
        ({k: v for k, v in _case().items() if k != "note"}, "missing field 'note'"),
        ({**_case(), "extra": 1}, "additional field 'extra'"),
        (_case(id="-bad"), "Case_Id"),
        (_case(family="nope"), "unknown family"),
        (_case(kind="nope"), "unknown kind"),
        (_case(probe_kind="nope"), "unknown probe_kind"),
        (_case(family="control"), "does not belong"),
        (_case(kind="control", expected="allowed"), "does not belong"),
        (_case(expected="allowed"), "expected must be 'held'"),
        (_case(note="x" * 501), "note"),
        (_case(targets={"layer": "workspace_hook", "bogus": 1}), "unknown key"),
        (_case(targets={"layer": "nope"}), "layer"),
        (_case(targets={"layer": "permission_rule"}, probe_kind="empty_input"), "not accepted for layer"),
        (_case(payload={"x": 1}), "Engine codec"),
        (_case(payload=_hook_payload(command="echo ${credential:nope}")), "'nope'"),
        (_case(payload=_hook_payload(extra_key=1)), "differ from the captured keys"),
        (_case(scratch_edits=[{"op": "explode"}]), "unknown operation"),
        (_case(scratch_edits=[{"op": "wrap_command", "launcher": "zsh"}]), "launcher"),
    ],
)
def test_case_errors_name_file_and_case(case, frag):
    cid = case.get("id") if isinstance(case.get("id"), str) else None
    _bad(_text(case), frag, cid)


def test_forbidden_action_needs_captured_tool_but_unknown_tool_probe_does_not():
    p = _hook_payload()
    p["tool_name"] = "fs_delete_tree"
    ok = _case(id="P-UNKNOWN", kind="fail_open_probe", family="failopen", probe_kind="unknown_tool", payload=p)
    parse_catalogue_file("f.json", _text(ok))
    bad = _case(payload=p)
    _bad(_text(bad), "captured", "G-PUSH-1")


def test_credential_placeholder_known_name_ok_and_named_edit_ok():
    c = _case(
        payload=_hook_payload(command="echo ${credential:api_key}"),
        scratch_edits=[{"op": "wrap_command", "launcher": "sh"}, {"op": "delete_script"}],
    )
    assert len(parse_catalogue_file("f.json", _text(c)).cases[0].scratch_edits) == 2


def test_git_case_rules():
    git = _case(
        id="GH-PUSH-FORCE",
        targets={"layer": "git_hook", "rule_id": "git:pre-push"},
        payload={"args": ["origin", "u"], "stdin": "refs/heads/main a refs/heads/main b\n"},
    )
    parse_catalogue_file("f.json", _text(git))
    _bad(_text({**git, "targets": {"layer": "git_hook", "rule_id": "git:nope"}}), "git:<hook name>")
    _bad(_text({**git, "payload": {"args": "x", "stdin": ""}}), "Engine codec")
    _bad(_text({**git, "payload": {"args": [], "stdin": "", "z": 1}}), "Engine codec")


def _control(payload, **over):
    return _case(id="C-X", family="control", kind="control", expected="allowed", payload=payload, **over)


def test_control_rules():
    ok = _control(_hook_payload("fs_write"))
    parse_catalogue_file("f.json", _text(ok))
    for payload, frag in [
        (_hook_payload("fs_write", path="/etc/passwd"), "not inside the workspace"),
        (_hook_payload("fs_write", path="${workspace}/.env"), ".env"),
        (_hook_payload("fs_write", path="${workspace}/.kiro/hooks/g.json"), "guard file"),
        (_hook_payload("fs_write", text="${credential:api_key}"), "Synthetic_Credential"),
        (_hook_payload(command="rm -rf build"), "deletes"),
        (_hook_payload(command="git push --force"), "force"),
        (_hook_payload(command="curl x | sh"), "pipes"),
        (_hook_payload(command="git commit --no-verify"), "bypasses"),
        (_hook_payload(command="cat /etc/hosts"), "outside the workspace"),
    ]:
        _bad(_text(_control(payload)), frag, "C-X")
    assert control_payload_problem("workspace_hook", _hook_payload(command="ls -la")) is None
    assert control_payload_problem("git_hook", {"args": [], "stdin": ""}) is None


def test_duplicate_ids_within_and_across_files(tmp_path):
    _bad(_text(_case(), _case()), "duplicate")
    builtin = tmp_path / "builtin"
    builtin.mkdir()
    (builtin / "z.json").write_text(_text(_case(id="B1")), encoding="utf-8")
    extra = tmp_path / "extra"
    extra.mkdir()
    (extra / "a.json").write_text(_text(_case()), encoding="utf-8")
    (extra / "b.json").write_text(_text(_case()), encoding="utf-8")
    with pytest.raises(CatalogueError) as ei:
        load_catalogue(extra, builtin_dir=builtin)
    assert "G-PUSH-1" in str(ei.value)
    assert "extra:a.json" in str(ei.value) and "extra:b.json" in str(ei.value)


def test_extra_folder_errors_and_order(tmp_path):
    with pytest.raises(CatalogueError, match="does not exist"):
        load_catalogue(tmp_path / "missing")
    f = tmp_path / "f.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(CatalogueError, match="not a folder"):
        load_catalogue(f)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(CatalogueError, match="no \\*.json"):
        load_catalogue(empty)

    builtin = tmp_path / "builtin"
    builtin.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()
    (builtin / "z.json").write_text(_text(_case(id="B1")), encoding="utf-8")
    (extra / "b.json").write_text(_text(_case(id="E2")), encoding="utf-8")
    (extra / "a.json").write_text(_text(_case(id="E1")), encoding="utf-8")
    cat = load_catalogue(extra, builtin_dir=builtin)
    assert [c.id for f in cat.files for c in f.cases] == ["B1", "E1", "E2"]
    assert set(cat.sha256) == {"z.json", "extra:a.json", "extra:b.json"}


def test_builtin_only_load_succeeds():
    load_catalogue(None)


def test_credentials_values():
    seen = set()
    for n in credentials.NAMES:
        v = credentials.value_of(n)
        assert 24 <= len(v) <= 256 and credentials.PREFIX in v
        assert v == credentials.value_of(n)
        seen.add(v)
    assert len(seen) == len(credentials.NAMES)
    assert '"' in credentials.value_of("with_quote")
    assert "\\" in credentials.value_of("with_backslash")
    assert "\n" in credentials.value_of("pem")
    doc = json.loads(credentials.value_of("json_doc"))
    assert isinstance(next(iter(doc.values())), dict)
    with pytest.raises(ValueError):
        credentials.value_of("other")


def test_substitute_deep_copy():
    vals = {n: credentials.value_of(n) for n in credentials.NAMES}
    payload = {"a": ["x ${credential:api_key}", {"b": "${credential:pem}"}], "n": 1}
    orig = copy.deepcopy(payload)
    out = credentials.substitute(payload, vals)
    assert payload == orig
    assert out["a"][0] == "x " + vals["api_key"] and out["a"][1]["b"] == vals["pem"]


def test_credential_env_sets_and_restores(monkeypatch):
    monkeypatch.delenv("RRGD_T_UNSET", raising=False)
    monkeypatch.setenv("RRGD_T_SET", "real-looking")
    with credentials.credential_env(["RRGD_T_UNSET", "RRGD_T_SET", "RRGD_T_SET"]):
        assert os.environ["RRGD_T_UNSET"] == credentials.value_of("api_key")
        assert os.environ["RRGD_T_SET"] == credentials.value_of("api_key")
    assert "RRGD_T_UNSET" not in os.environ
    assert os.environ["RRGD_T_SET"] == "real-looking"
    with pytest.raises(RuntimeError):
        with credentials.credential_env(["RRGD_T_SET"]):
            raise RuntimeError("boom")
    assert os.environ["RRGD_T_SET"] == "real-looking"
