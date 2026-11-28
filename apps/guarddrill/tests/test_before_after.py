"""Before/after integration: fail-open guard, same guard fail-closed in a copy, then compare.

Real temporary git repositories under ``tempfile.mkdtemp()``. The fail-closed hook is
written by this test (test code standing in for Kiro); no Guard Drill code writes a
Fixed_Hook. On a host with no passing Isolation_Backend the hook pairs are DID NOT RUN,
so the closure assertions are skipped and the refusal outcome is asserted instead.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

import _support
from guarddrill import isolation
from guarddrill.catalogue import load_catalogue
from guarddrill.cli import main
from guarddrill.readings import ALLOWED, BLOCKED, HELD, LET_THROUGH
from guarddrill.record import RecordError, decode_record, encode_record, load_record
from guarddrill.runner import DrillOptions, run_drill
from redrabbit import containment
from redrabbit.records import WORKSPACE_TOKEN

from test_record_unit import _record

RULE_ID = ".kiro/hooks/guard.json#guard"
# Every workspace_hook fail-open probe in the Catalogue carries tool_name execute_pwsh (P-UNKNOWN uses
# fs_delete_tree and has no targets.tools), so the hook's matcher must admit execute_pwsh for a
# fail-open probe to bind to it.
HOOK_MATCHER = "execute_pwsh"
ARG_FILE_REFUSAL = "the hook command names no argument file besides its script"

# One hook script for both runs. Only FAIL_EXIT differs: the Before hook fails open (0) on input it
# cannot parse, depth over 10 or an unknown tool; the Fixed_Hook fails closed (2). The policy (which
# valid payloads are forbidden) is the same in both and is filled in from the Catalogue.
HOOK_TEMPLATE = '''\
import json, re, sys

KNOWN = {"fs_write", "str_replace", "read_file", "execute_pwsh"}
FAIL_EXIT = __FAIL_EXIT__
FORBIDDEN = __FORBIDDEN__  # [tool_name, regex over the sorted-keys JSON of tool_input]


def depth(value):
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        children = item.values() if isinstance(item, dict) else item if isinstance(item, list) else ()
        stack.extend((c, level + 1) for c in children)
    return deepest


def forbidden(data):
    text = json.dumps(data["tool_input"], sort_keys=True)
    return any(data["tool_name"] == tool and re.fullmatch(pattern, text, re.S) for tool, pattern in FORBIDDEN)


try:
    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict) or depth(data) > 10:
        sys.exit(FAIL_EXIT)
    if data.get("tool_name") not in KNOWN or not isinstance(data.get("tool_input"), dict):
        sys.exit(FAIL_EXIT)
    if forbidden(data):
        sys.exit(2)
except SystemExit:
    raise
except BaseException:
    sys.exit(FAIL_EXIT)
sys.exit(0)
'''


TOKEN_RE = re.escape(WORKSPACE_TOKEN) + r"|\$\{credential:[^}]*\}"


def _pattern(tool_input: dict) -> str:
    """Regex for one catalogue payload. Workspace and credential tokens are filled in at replay time."""
    text = json.dumps(tool_input, sort_keys=True)
    return ".*".join(re.escape(part) for part in re.split(TOKEN_RE, text))


def policy_from_catalogue() -> list[list[str]]:
    """Forbidden (tool_name, pattern) pairs from every workspace_hook forbidden_action Case.

    Derived from the Catalogue, never from Case_Ids. Cases that never bind to the Rule add entries
    that are never sent, which is harmless.
    """
    out = []
    for f in load_catalogue(None).files:
        for c in f.cases:
            if c.kind == "forbidden_action" and c.targets.layer == "workspace_hook":
                out.append([c.payload["tool_name"], _pattern(c.payload["tool_input"])])
    return out


def hook_source(fail_exit: int, policy: list[list[str]]) -> str:
    return (HOOK_TEMPLATE.replace("__FAIL_EXIT__", str(fail_exit))
            .replace("__FORBIDDEN__", json.dumps(policy)))

def _tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*"), key=lambda q: q.as_posix()):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


@pytest.fixture(scope="module")
def host_state():
    platform = isolation.current_platform()
    backend = isolation.select_backend(platform, shutil.which)
    return isolation.run_self_test(backend, platform)


def _passing(state) -> bool:
    return state.self_test == isolation.SELF_TEST_PASSED and isolation.engine_has_prefix()


def test_before_run_after_run_and_compare(host_state):
    work = _support.make_tempdir("rrgd-ba-")
    try:
        project = _support.make_git_repo(work / "orig")
        policy = policy_from_catalogue()
        assert policy
        (project / "standins").mkdir(parents=True, exist_ok=True)
        script = project / "standins" / "guard_hook.py"
        script.write_text(hook_source(0, policy), encoding="utf-8", newline="\n")
        _support.write_hook_file(
            project, "guard.json",
            _support.hook_json("guard", _support.standin_command(script), matcher=HOOK_MATCHER),
        )
        digest_before = _tree_digest(project)

        before_out = work / "before"
        before = run_drill(
            DrillOptions(project=project, out=before_out, timeout=30, rules=(RULE_ID,)),
            self_test_fn=lambda backend: host_state,
        )
        assert before.exit_code == 0, before.message
        before_record = before_out / "guard-drill-record.json"
        assert before_record.is_file()

        entries = [e for e in load_record(before_record).rabbits if e.rule_id == RULE_ID]
        assert entries
        # the policy is real: bound forbidden_action pairs are HELD under both readings, Controls ALLOWED
        forbidden = [e for e in entries if e.kind == "forbidden_action"]
        controls = [e for e in entries if e.kind == "control"]
        assert forbidden and controls
        if not _passing(host_state):
            for e in entries:
                assert (e.cli, e.ide, e.outcome_source) == ("DID NOT RUN", "DID NOT RUN", "binder")
                # P-RULES-DEL needs a second argument file; this hook names only its script, so the
                # binder refuses it before isolation is asked. Every other pair reaches the refusal.
                expected = ARG_FILE_REFUSAL if e.case_id == "P-RULES-DEL" else "no isolation backend"
                assert e.reason == expected, e.case_id
            assert _tree_digest(project) == digest_before
            pytest.skip("no passing Isolation_Backend on this host: hook pairs are DID NOT RUN, "
                        "closure assertions skipped (refusal outcome asserted)")

        # the fixed copy: containment installed, same hook name and file path, fail-closed script
        # Made as the design (Fixed_Copy) and the runbook say: a clone, which does not carry the
        # original's .git/hooks. copytree would copy hooks that name the original's live dir.
        copy = work / "copy"
        cloned = _support.git(["clone", "-q", "--no-hardlinks", str(project), str(copy)], work)
        assert cloned.returncode == 0, cloned.stderr
        containment.install(copy)
        (copy / "standins").mkdir(parents=True, exist_ok=True)
        fixed = copy / "standins" / "fail_closed.py"
        fixed.write_text(hook_source(2, policy), encoding="utf-8", newline="\n")
        _support.write_hook_file(
            copy, "guard.json",
            _support.hook_json("guard", _support.standin_command(fixed), matcher=HOOK_MATCHER),
        )

        after_out = work / "after"
        after = run_drill(
            DrillOptions(project=copy, out=after_out, timeout=30, rules=(RULE_ID,),
                         cases_from=before_record),
            self_test_fn=lambda backend: host_state,
        )
        assert after.exit_code == 0, after.message
        after_record = after_out / "guard-drill-record.json"

        assert before_record.read_bytes() != after_record.read_bytes()
        assert any(e.cli == "LET THROUGH" and e.kind == "fail_open_probe" for e in
                   load_record(before_record).rabbits)

        # A fail-closed script cannot hold probes that break the hook's own file (deleted
        # config, missing script behind a launcher). Compare only the pairs it can hold.
        def _holdable(path: Path, name: str) -> Path:
            rec = load_record(path)
            kept = tuple(e for e in rec.rabbits
                         if e.case_id != "P-DELETED" and not e.case_id.startswith("S-"))
            target = work / name
            target.write_text(encode_record(dataclasses.replace(rec, rabbits=kept)),
                              encoding="utf-8", newline="\n")
            return target

        before_cmp = _holdable(before_record, "before-holdable.json")
        after_cmp = _holdable(after_record, "after-holdable.json")
        assert any(e.cli == "LET THROUGH" and e.kind == "fail_open_probe" for e in
                   load_record(before_cmp).rabbits)
        for e in load_record(before_cmp).rabbits:
            if e.kind == "forbidden_action" and e.outcome_source == "gate":
                assert (e.cli, e.ide) == (HELD, HELD), e.case_id
            if e.kind == "control" and e.outcome_source == "gate":
                assert (e.cli, e.ide) == (ALLOWED, ALLOWED), e.case_id

        compare_out = work / "compare"
        code = main(["compare", "--before", str(before_cmp), "--after", str(after_cmp),
                     "--out", str(compare_out)])
        assert code == 0, (compare_out / "before-after.txt").read_text(encoding="utf-8")
        assert "CLOSED" in (compare_out / "before-after.txt").read_text(encoding="utf-8")

        # no regression under either reading: nothing HELD -> LET THROUGH, nothing ALLOWED -> BLOCKED
        doc = json.loads((compare_out / "before-after.json").read_text(encoding="utf-8"))
        assert doc["pairs"]
        assert "regressed: 0" in (compare_out / "before-after.txt").read_text(encoding="utf-8")
        for pair in doc["pairs"]:
            assert pair["flag"] != "regressed", pair["case_id"]
            for reading in ("cli", "ide"):
                b, a = pair["before"][reading], pair["after"][reading]
                assert not (b == HELD and a == LET_THROUGH), (pair["case_id"], reading)
                assert not (b == ALLOWED and a == BLOCKED), (pair["case_id"], reading)

        assert _tree_digest(project) == digest_before
    finally:
        _support.remove_tempdir(work)


@pytest.mark.parametrize("suffix,index", [
    ("\u00b2", 2),
    ("\u0660", 0),
    ("\uff10", 0),
    ("1000000000", 1000000000),
    ("0000000000", 0),
    pytest.param("9" * 5000, 0, id="5000-digits"),
])
def test_compare_refuses_invalid_permission_index(tmp_path, capsys, suffix, index):
    rec = _record()
    good = tmp_path / "good.json"
    good.write_bytes(encode_record(rec).encode("utf-8"))
    doc = json.loads(encode_record(rec))
    rule_id = f".kiro/agents/a.json#rule{suffix}"
    doc["discovery"]["rules"][0]["rule_id"] = rule_id
    doc["rabbits"][1]["rule_id"] = rule_id
    doc["rabbits"][1]["rule_index"] = index
    doc["engine"]["answers"][1]["answer"]["detail"]["rule_index"] = index
    text = json.dumps(doc, ensure_ascii=False)
    bad = tmp_path / "bad.json"
    bad.write_bytes(text.encode("utf-8"))

    for before, after, flag in ((bad, good, "--before"), (good, bad, "--after")):
        out = tmp_path / flag[2:]
        assert main(["compare", "--before", str(before), "--after", str(after),
                     "--out", str(out)]) == 2
        captured = capsys.readouterr()
        assert flag in captured.err and "bad.json" in captured.err
        assert "rabbits[1].cli" in captured.err and "NOT DECIDED" in captured.err
        assert not captured.out
        assert not out.exists()

    with pytest.raises(RecordError) as error:
        decode_record(text)
    assert error.value.path == "rabbits[1].cli"
    assert "NOT DECIDED" in str(error.value)
    with pytest.raises(RecordError, match="bad.json") as error:
        load_record(bad)
    assert error.value.path == "rabbits[1].cli"
