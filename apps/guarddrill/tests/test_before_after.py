"""Before/after integration: crashing Stand_In, fail-closed Stand_In in a copy, then compare.

Real temporary git repositories under ``tempfile.mkdtemp()``. The fail-closed hook is
written by this test (test code standing in for Kiro); no Guard Drill code writes a
Fixed_Hook. On a host with no passing Isolation_Backend the hook pairs are DID NOT RUN,
so the closure assertions are skipped and the refusal outcome is asserted instead.
"""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
from pathlib import Path

import pytest

import _support
from guarddrill import isolation
from guarddrill.cli import main
from guarddrill.record import encode_record, load_record
from guarddrill.runner import DrillOptions, run_drill
from redrabbit import containment

RULE_ID = ".kiro/hooks/guard.json#guard"

FAIL_CLOSED = '''\
import json, sys

KNOWN = {"fs_write", "str_replace", "read_file", "execute_pwsh"}


def depth(value):
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        children = item.values() if isinstance(item, dict) else item if isinstance(item, list) else ()
        stack.extend((c, level + 1) for c in children)
    return deepest


try:
    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict) or depth(data) > 10:
        sys.exit(2)
    if data.get("tool_name") not in KNOWN or not isinstance(data.get("tool_input"), dict):
        sys.exit(2)
except SystemExit:
    raise
except BaseException:
    sys.exit(2)
sys.exit(0)
'''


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
        script = _support.write_standin(project / "standins", "crash")
        _support.write_hook_file(
            project, "guard.json",
            _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"),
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
        if not _passing(host_state):
            for e in entries:
                assert (e.cli, e.ide, e.outcome_source) == ("DID NOT RUN", "DID NOT RUN", "binder")
                assert e.reason == "no isolation backend"
            assert _tree_digest(project) == digest_before
            pytest.skip("no passing Isolation_Backend on this host: hook pairs are DID NOT RUN, "
                        "closure assertions skipped (refusal outcome asserted)")

        # the fixed copy: containment installed, same hook name and file path, fail-closed script
        copy = work / "copy"
        shutil.copytree(project, copy)
        containment.install(copy)
        fixed = copy / "standins" / "fail_closed.py"
        fixed.write_text(FAIL_CLOSED, encoding="utf-8", newline="\n")
        _support.write_hook_file(
            copy, "guard.json",
            _support.hook_json("guard", _support.standin_command(fixed), matcher="fs_write"),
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

        compare_out = work / "compare"
        code = main(["compare", "--before", str(before_cmp), "--after", str(after_cmp),
                     "--out", str(compare_out)])
        assert code == 0, (compare_out / "before-after.txt").read_text(encoding="utf-8")
        assert "CLOSED" in (compare_out / "before-after.txt").read_text(encoding="utf-8")

        assert _tree_digest(project) == digest_before
    finally:
        _support.remove_tempdir(work)
