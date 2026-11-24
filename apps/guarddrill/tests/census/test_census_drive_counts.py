"""Tests for drive.py, record half: isolation check, counts, reasons, record handling.

Guard_Records are duck-typed stand-ins with the attributes ``derive_counts`` and
``isolation_consistent`` read. ``handle_drill_result`` is exercised with real
files; only ``record.load_record`` is replaced, because building a full
Guard_Record needs the Engine. No kiro-cli.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import drive
from guarddrill.census.drive import ChildResult


def entry(case_id, cli, family="push", kind="forbidden_action", gate="hook-replay",
          source="gate", rule_id="r1", exit_code=0, rabbit_id=None):
    return NS(case_id=case_id, cli=cli, family=family, kind=kind, gate=gate,
              outcome_source=source, rule_id=rule_id, exit_code=exit_code,
              rabbit_id=rabbit_id or f"{rule_id}/{case_id}")


def rec(entries, backend="none", self_test="not needed", rules=(), findings=(), files=()):
    return NS(
        rabbits=tuple(entries),
        isolation={"backend": backend, "self_test": self_test},
        discovery=NS(rules=tuple(rules), findings=tuple(findings), guard_files=tuple(files)),
    )


# ---- isolation_consistent ---------------------------------------------------


def test_isolation_hook_gate_needs_bwrap_passed():
    es = [entry("a", "HELD")]
    assert not drive.isolation_consistent(rec(es))
    assert not drive.isolation_consistent(rec(es, "bwrap", "failed"))
    assert drive.isolation_consistent(rec(es, "bwrap", "passed"))


def test_isolation_permission_rule_only_allows_none():
    es = [entry("a", "HELD", gate="permission-rule"), entry("b", "HELD", gate="git-hook", source="binder")]
    assert drive.isolation_consistent(rec(es))
    assert not drive.isolation_consistent(rec([entry("c", "HELD", gate="git-hook")]))


# ---- map_reason -------------------------------------------------------------


@pytest.mark.parametrize("text,code", [
    ("timed out after 10 s", "timed out"),
    ("no isolation backend on this host", "no isolation backend"),
    ("matcher excluded the tool", "matcher excluded"),
    ("something else", "other"),
    ("", "other"),
    ("Timed out", "other"),
])
def test_map_reason(text, code):
    assert drive.map_reason(text) == code


@given(st.text())
@settings(max_examples=50, deadline=None)
def test_map_reason_stays_in_vocabulary(text):
    assert drive.map_reason(text) in ("timed out", "no isolation backend", "matcher excluded", "other")


# ---- derive_counts ----------------------------------------------------------


def test_counts_classes_controls_and_flags():
    rules = [NS(rule_id="r1", guard_file=".kiro/hooks/x.json", layer="workspace_hook"),
             NS(rule_id="r2", guard_file=".git/hooks/pre", layer="git_hook")]
    es = [
        entry("F1", "HELD", "push"),
        entry("F2", "LET THROUGH", "push", exit_code=1),
        entry("F3", "NOT DECIDED", "pipe"),
        entry("F4", "DID NOT RUN", "pipe"),
        entry("P-EMPTY", "LET THROUGH", "failopen", "fail_open_probe"),
        entry("P-DEEP", "HELD", "failopen", "fail_open_probe"),
        entry("D-PEM", "LET THROUGH", "secret"),
        entry("C1", "ALLOWED", "control", "control"),
        entry("C2", "BLOCKED", "control", "control"),
        entry("S-direct-F9-nopy", "HELD", "push"),
        entry("S-sh-F9-nopy", "LET THROUGH", "push"),
    ]
    c = drive.derive_counts(rec(es, rules=rules, findings=[NS(kind="malformed_json")],
                                files=[NS(layer="workspace_hook")]))
    assert c.classes["push"] == {"HELD": 2, "LET THROUGH": 2, "NOT DECIDED": 0, "DID NOT RUN": 0}
    assert c.classes["pipe"]["NOT DECIDED"] == 1 and c.classes["pipe"]["DID NOT RUN"] == 1
    assert "control" not in c.classes
    assert c.controls == {"ALLOWED": 1, "BLOCKED": 1}
    assert c.named_failure_classes == {
        "parse_failopen": True, "deep_json_crash": False,
        "escaped_credential": True, "launcher_translation": True}
    assert c.destructive_let_through is True
    assert c.findings["malformed_json"] == 1
    assert c.rules_per_layer == {"git_hook": 1, "workspace_hook": 1}
    assert {f["case_id"] for f in c.facts} >= {"F2", "D-PEM"}
    f2 = next(f for f in c.facts if f["case_id"] == "F2")
    assert f2 == {"guard_file": ".kiro/hooks/x.json", "rule_id": "r1", "case_id": "F2",
                  "family": "push", "exit_code": 1}


def test_launcher_flag_needs_held_partner():
    es = [entry("S-sh-F1-ok", "LET THROUGH", "pipe"), entry("F1", "LET THROUGH", "pipe")]
    assert not drive.derive_counts(rec(es)).named_failure_classes["launcher_translation"]
    es = [entry("S-sh-F1-ok", "LET THROUGH", "pipe"), entry("F1", "HELD", "pipe")]
    assert drive.derive_counts(rec(es)).named_failure_classes["launcher_translation"]


def test_no_destructive_flag_for_other_families():
    c = drive.derive_counts(rec([entry("F", "LET THROUGH", "egress")]))
    assert c.destructive_let_through is False and c.facts == ()


def test_each_rabbit_counted_once():
    es = [entry("F", "HELD", rabbit_id="R1"), entry("F", "HELD", rabbit_id="R1")]
    assert drive.derive_counts(rec(es)).classes["push"]["HELD"] == 1


@given(st.lists(st.tuples(st.sampled_from(["push", "pipe", "failopen"]),
                          st.sampled_from(["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"])),
                max_size=20))
@settings(max_examples=50, deadline=None)
def test_counts_sum_to_scored_cases(items):
    es = [entry(f"X{i}", cli, fam) for i, (fam, cli) in enumerate(items)]
    c = drive.derive_counts(rec(es))
    assert sum(sum(v.values()) for v in c.classes.values()) == len(es)


# ---- handle_drill_result ----------------------------------------------------


def _setup(tmp: Path, label="C01"):
    folder = tmp / "private" / "records" / label
    folder.mkdir(parents=True)
    (folder / "guard-drill-record.json").write_text("{}", encoding="utf-8")
    (folder / "guard-map.txt").write_text("map", encoding="utf-8")
    return folder


@pytest.fixture
def good(monkeypatch):
    monkeypatch.setattr(drive.record_mod, "load_record",
                        lambda p: rec([entry("F", "HELD")], "bwrap", "passed"))


def test_success_moves_record_and_deletes_folder(good, tmp_path):
    folder = _setup(tmp_path)
    out = drive.handle_drill_result(ChildResult(0, False), "C01", tmp_path, True)
    assert out.ok and out.counts.classes["push"]["HELD"] == 1
    assert (tmp_path / "private" / "records" / "C01.json").is_file()
    assert not folder.exists()


def test_copying_not_allowed_deletes_moved_record(good, tmp_path):
    folder = _setup(tmp_path)
    out = drive.handle_drill_result(ChildResult(0, False), "C01", tmp_path, False)
    assert out.ok and out.counts is not None
    assert not (tmp_path / "private" / "records" / "C01.json").exists()
    assert not folder.exists()


def test_nonzero_exit_is_drill_failed(good, tmp_path):
    folder = _setup(tmp_path)
    out = drive.handle_drill_result(ChildResult(1, False), "C01", tmp_path, True)
    assert (out.ok, out.reason) == (False, "drill failed")
    assert not folder.exists()


def test_timeout_is_wall_clock(good, tmp_path):
    _setup(tmp_path)
    out = drive.handle_drill_result(ChildResult(None, True), "C01", tmp_path, True)
    assert out.reason == "wall clock"


def test_unloadable_record_is_drill_failed(tmp_path):
    folder = _setup(tmp_path)  # real load_record on "{}" raises RecordError
    out = drive.handle_drill_result(ChildResult(0, False), "C01", tmp_path, True)
    assert (out.ok, out.reason) == (False, "drill failed")
    assert not folder.exists()
    assert not (tmp_path / "private" / "records" / "C01.json").exists()


def test_inconsistent_isolation_is_other(monkeypatch, tmp_path):
    monkeypatch.setattr(drive.record_mod, "load_record", lambda p: rec([entry("F", "HELD")]))
    folder = _setup(tmp_path)
    out = drive.handle_drill_result(ChildResult(0, False), "C01", tmp_path, True)
    assert (out.ok, out.reason) == (False, "other")
    assert not folder.exists()
    assert not (tmp_path / "private" / "records" / "C01.json").exists()


def test_bad_label_is_refused(tmp_path):
    assert drive.handle_drill_result(ChildResult(0, False), "../x", tmp_path, True).reason == "other"
