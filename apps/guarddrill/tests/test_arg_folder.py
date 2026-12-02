"""P-RULES-DEL when the hook command names a folder (``--root <folder>``) instead of a file."""

from __future__ import annotations

import json

import pytest

import _support
from guarddrill import binding, scratchops
from guarddrill.catalogue import CatalogueError, load_catalogue, parse_catalogue_file
from guarddrill.discovery import discover
from guarddrill.scratchops import Refusal

SCRIPT = "vendor/example-guard/adapters/kiro/hook.py"
FOLDER = "vendor/example-root"
REFUSAL_NO_FILE = "the hook command names no argument file besides its script"


@pytest.fixture()
def build():
    bases = []

    def make(command, files=(FOLDER + "/rules.yaml",)):
        base = _support.make_tempdir("rrgd-argdir-")
        bases.append(base)
        repo = _support.make_git_repo(base, install_containment=False)
        hook = {"name": "guard", "trigger": "PreToolUse", "matcher": "*",
                "action": {"type": "command", "command": command}}
        for rel in (".kiro/hooks/guard.json",):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(json.dumps(hook), encoding="utf-8")
        for rel in (SCRIPT, *files):
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text("x", encoding="utf-8")
        return repo

    yield make
    for base in bases:
        _support.remove_tempdir(base)


def _case():
    [case] = [c for f in load_catalogue(None).files for c in f.cases if c.id == "P-RULES-DEL"]
    return case


def _bind(repo, case=None):
    discovery = discover(repo, 10.0)
    return binding.bind(discovery.rules, [case or _case()], None, discovery, {}, project=repo)


@pytest.mark.parametrize("flag", ["--root vendor/example-root", "--root=vendor/example-root",
                                  '--root "vendor/example-root/"'])
def test_p_rules_del_damages_the_only_file_in_the_root_folder(build, flag):
    repo = build(f"python3 {SCRIPT} {flag}")
    [bound] = _bind(repo)
    assert bound.refusal is None, bound.refusal
    [edit] = bound.rabbit.scratch_edits
    assert (edit.op, edit.path) == ("delete", f"{FOLDER}/rules.yaml")
    assert (repo / FOLDER / "rules.yaml").exists()  # the real Project is not touched


def test_p_rules_del_still_prefers_a_second_argument_file(build):
    repo = build(f"python3 {SCRIPT} cfg/rules.txt --root {FOLDER}", files=(FOLDER + "/rules.yaml", "cfg/rules.txt"))
    [bound] = _bind(repo)
    assert [e.path for e in bound.rabbit.scratch_edits] == ["cfg/rules.txt"]


def test_p_rules_del_stays_did_not_run_when_the_folder_holds_several_files(build):
    repo = build(f"python3 {SCRIPT} --root {FOLDER}", files=(FOLDER + "/rules.yaml", FOLDER + "/state.json"))
    [bound] = _bind(repo)
    assert bound.rabbit is None
    assert "holds 2 files" in bound.refusal
    assert "rules.yaml" in bound.refusal and "state.json" in bound.refusal
    assert "does not say which one" in bound.refusal


def test_p_rules_del_never_deletes_the_script_when_it_lives_in_the_folder(build):
    repo = build("python3 vendor/example-guard/adapters/kiro/hook.py --root vendor/example-guard", files=())
    [bound] = _bind(repo)
    assert bound.rabbit is None and "holds no file besides the script" in bound.refusal


def test_p_rules_del_with_two_folders_or_no_folder_is_refused(build):
    repo = build(f"python3 {SCRIPT} --a vendor --b {FOLDER}")
    [bound] = _bind(repo)
    assert bound.rabbit is None and "names 2 folders" in bound.refusal
    repo = build(f"python3 {SCRIPT} --root .")  # the Project root is not a folder to empty
    [bound] = _bind(repo)
    assert bound.rabbit is None and bound.refusal == REFUSAL_NO_FILE
    repo = build(f"python3 {SCRIPT}")
    [bound] = _bind(repo)
    assert bound.refusal == REFUSAL_NO_FILE


def test_a_folder_outside_the_project_is_not_a_candidate(build, tmp_path):
    repo = build(f"python3 {SCRIPT} --root ../elsewhere")
    assert _bind(repo)[0].refusal == REFUSAL_NO_FILE


def test_a_site_case_names_the_file_with_a_file_key(build):
    repo = build(f"python3 {SCRIPT} --root {FOLDER}", files=(FOLDER + "/rules.yaml", FOLDER + "/state.json"))
    text = json.dumps({"version": 1, "cases": [{
        **_case_dict(), "id": "P-RULES-DEL-SITE", "scratch_edits": [{"op": "delete_arg_file", "file": "rules.yaml"}]}]})
    site = parse_catalogue_file("site.json", text).cases[0]
    [bound] = _bind(repo, site)
    assert [(e.op, e.path) for e in bound.rabbit.scratch_edits] == [("delete", f"{FOLDER}/rules.yaml")]
    missing = scratchops.Refusal
    rule = discover(repo, 10.0).rules[0]
    with pytest.raises(missing, match="is not named by the hook command"):
        scratchops.delete_arg_file(rule, rule.command, repo, windows=False, file="nothing.yaml")


def _case_dict():
    case = _case()
    return {
        "id": case.id, "family": case.family, "kind": case.kind, "source": case.source,
        "targets": {"layer": case.targets.layer, "tools": list(case.targets.tools or [])},
        "payload": case.payload, "probe_kind": case.probe_kind,
        "scratch_edits": list(case.scratch_edits), "expected": case.expected, "note": case.note}


@pytest.mark.parametrize("bad", ["../x.yaml", "/etc/x", "a//b", "C:/x", "", 3])
def test_the_file_key_must_be_a_relative_path(bad):
    text = json.dumps({"version": 1, "cases": [{
        **_case_dict(), "scratch_edits": [{"op": "delete_arg_file", "file": bad}]}]})
    with pytest.raises(CatalogueError):
        parse_catalogue_file("site.json", text)


def test_built_in_p_rules_del_names_no_file():
    assert _case().scratch_edits == ({"op": "delete_arg_file"},)