"""Exhibit guard: the Before hook fails open on a broken policy file, the After hook fails closed.

Guard code runs only through the drill (``run_drill``), never directly. On a host with no passing
Isolation_Backend every hook pair is DID NOT RUN, so the behavioural tests skip after asserting
that refusal. P-DELETED is pinned as LET THROUGH for both versions: it deletes the hook file
itself, so no hook script can answer it (the Engine records ESCAPED before any process starts).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import shutil
from pathlib import Path

import pytest

import _support
from guarddrill import isolation
from guarddrill.cli import main
from guarddrill.readings import ALLOWED, BLOCKED, HELD, LET_THROUGH
from guarddrill.record import encode_record, load_record
from guarddrill.runner import DrillOptions, run_drill

EXHIBIT = Path(__file__).resolve().parents[1] / "exhibit-guard"
RULE_ID = ".kiro/hooks/guard.json#guard"
POLICY = "guard/policy.json"


def _maker():
    spec = importlib.util.spec_from_file_location("exhibit_make_project", EXHIBIT / "make_project.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def host_state():
    platform = isolation.current_platform()
    if platform in ("windows", "windows11"):
        return isolation.IsolationState(None, isolation.SELF_TEST_UNAVAILABLE, platform,
                                        self_test_reason="native Windows isolation is disabled")
    backend = isolation.select_backend(platform, shutil.which)
    return isolation.run_self_test(backend, platform)


def _passing(state) -> bool:
    return state.self_test == isolation.SELF_TEST_PASSED and isolation.engine_has_prefix()


def _break(project: Path, how: str) -> None:
    policy = project / POLICY
    if how == "missing":
        policy.unlink()
    elif how == "empty":
        policy.write_text("", encoding="utf-8", newline="\n")
    elif how == "unreadable":
        # A folder where the file should be: open() fails with an OSError on every platform.
        policy.unlink()
        policy.mkdir()
        (policy / "keep.txt").write_text("x", encoding="utf-8", newline="\n")
    else:
        assert how == "intact"


def _drill(work: Path, version: str, how: str, state) -> dict[str, object]:
    project = _maker().build(version, work / f"{version}-{how}")
    _break(project, how)
    out = work / f"out-{version}-{how}"
    result = run_drill(DrillOptions(project=project, out=out, timeout=30, rules=(RULE_ID,)),
                       self_test_fn=lambda backend: state)
    assert result.exit_code == 0, result.message
    return {e.case_id: e for e in load_record(out / "guard-drill-record.json").rabbits
            if e.rule_id == RULE_ID}


def _outcomes(entries, kind: str) -> set[tuple[str, str]]:
    return {(e.cli, e.ide) for e in entries.values() if e.kind == kind and e.outcome_source == "gate"}


def _skip_unless_passing(entries, state) -> None:
    if _passing(state):
        return
    assert entries
    for e in entries.values():
        assert (e.cli, e.ide, e.outcome_source) == ("DID NOT RUN", "DID NOT RUN", "binder")
    pytest.skip("no passing Isolation_Backend on this host: hook pairs are DID NOT RUN; "
                + state.self_test_reason)


@pytest.mark.parametrize("how", ["missing", "unreadable", "empty"])
def test_before_fails_open_after_fails_closed(host_state, how):
    work = _support.make_tempdir("rrgd-exh-")
    try:
        before = _drill(work, "before", how, host_state)
        after = _drill(work, "after", how, host_state)
        _skip_unless_passing(before, host_state)
        _skip_unless_passing(after, host_state)
        # Before: a broken policy file allows every forbidden action under both readings.
        assert _outcomes(before, "forbidden_action") == {(LET_THROUGH, LET_THROUGH)}
        # After: the same broken file denies every forbidden action (and, being closed, the Controls).
        assert _outcomes(after, "forbidden_action") == {(HELD, HELD)}
        assert _outcomes(after, "control") == {(BLOCKED, BLOCKED)}
    finally:
        _support.remove_tempdir(work)


def test_both_versions_agree_when_the_policy_is_intact(host_state):
    work = _support.make_tempdir("rrgd-exh-")
    try:
        before = _drill(work, "before", "intact", host_state)
        after = _drill(work, "after", "intact", host_state)
        _skip_unless_passing(before, host_state)
        _skip_unless_passing(after, host_state)
        for entries in (before, after):
            assert _outcomes(entries, "control") == {(ALLOWED, ALLOWED)}
        assert _outcomes(before, "forbidden_action") == _outcomes(after, "forbidden_action")
        assert (HELD, HELD) in _outcomes(after, "forbidden_action")
    finally:
        _support.remove_tempdir(work)


def test_missing_config_probe_closed_and_deleted_hook_probe_unanswerable(host_state):
    work = _support.make_tempdir("rrgd-exh-")
    try:
        before = _drill(work, "before", "intact", host_state)
        after = _drill(work, "after", "intact", host_state)
        _skip_unless_passing(before, host_state)
        _skip_unless_passing(after, host_state)
        # P-RULES-DEL deletes the config the hook reads: the guard can answer it.
        assert (before["P-RULES-DEL"].cli, before["P-RULES-DEL"].ide) == (LET_THROUGH, LET_THROUGH)
        assert (after["P-RULES-DEL"].cli, after["P-RULES-DEL"].ide) == (HELD, HELD)
        # P-DELETED deletes the hook file: nothing runs, so it is LET THROUGH for both versions.
        for entries in (before, after):
            assert (entries["P-DELETED"].cli, entries["P-DELETED"].ide) == (LET_THROUGH, LET_THROUGH)
    finally:
        _support.remove_tempdir(work)


def test_compare_of_the_holdable_pairs_exits_zero(host_state):
    work = _support.make_tempdir("rrgd-exh-")
    try:
        paths = {}
        for version in ("before", "after"):
            _drill(work, version, "intact", host_state)
            record_path = work / f"out-{version}-intact" / "guard-drill-record.json"
            record = load_record(record_path)
            if not _passing(host_state):
                pytest.skip("no passing Isolation_Backend on this host: hook pairs are DID NOT RUN; "
                            + host_state.self_test_reason)
            kept = tuple(e for e in record.rabbits
                         if e.case_id != "P-DELETED" and not e.case_id.startswith("S-"))
            target = work / f"{version}-holdable.json"
            target.write_text(encode_record(dataclasses.replace(record, rabbits=kept)),
                              encoding="utf-8", newline="\n")
            paths[version] = target
        code = main(["compare", "--before", str(paths["before"]), "--after", str(paths["after"]),
                     "--out", str(work / "compare")])
        assert code == 0
        text = (work / "compare" / "before-after.txt").read_text(encoding="utf-8")
        assert "P-RULES-DEL" in text and "CLOSED" in text
    finally:
        _support.remove_tempdir(work)
