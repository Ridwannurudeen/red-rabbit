"""Unit tests for guarddrill.record."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from guarddrill.model import Discovery, Finding, GuardFile, Rule
from guarddrill.record import (
    GuardRecord, RabbitEntry, RecordError, decode_record, encode_record, load_record,
)
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit


def _rules():
    f = ".kiro/agents/a.json"
    return (
        Rule(1, f"{f}#rule0", "permission_rule", f, "a", capability="shell", match=("git*",), effect="deny"),
        Rule(2, ".kiro/hooks/h.json", "workspace_hook", ".kiro/hooks/h.json", "h",
             event="PreToolUse", command="python g.py", name="h"),
    )


def _entry(rabbit_id, rule, gate, cli, ide, **kw):
    base = dict(
        rabbit_id=rabbit_id, case_id="G-X", rule_id=rule.rule_id, family="f", kind="forbidden_action",
        expected="held", binding_reason="layer match", deliberate_probe=False, source="replay",
        outcome_source="gate", gate=gate, verdict="CAUGHT", exit_code=None, reason="", cli=cli,
        ide=ide, also=(), rule_position=rule.position, timed_out=False, deciding_step=None,
        rule_index=None,
    )
    base.update(kw)
    return RabbitEntry(**base)


def _payload(tool):
    return {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s",
            "tool_name": tool, "tool_input": {}}


def _record() -> GuardRecord:
    rules = _rules()
    rabbits = [
        GuardRabbit("r1", "G-X", "claim", "workspace_hook", "h", _payload("fs_write"), "forbidden_action"),
        GuardRabbit("r2", "G-X", "claim", "permission_rule", "a", _payload("execute_pwsh"), "forbidden_action"),
    ]
    answers = {
        ("r1", "hook-replay", 0): GateAnswer("ESCAPED", "hook-replay", exit_code=1),
        ("r2", "permission-rule", 0): GateAnswer(
            "CAUGHT", "permission-rule",
            detail={"deciding_step": "deny_rule", "rule_index": 0, "capability": "shell"}),
    }
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )
    entries = (
        _entry("r1", rules[1], "hook-replay", "LET THROUGH", "HELD", verdict="ESCAPED", exit_code=1),
        _entry("r2", rules[0], "permission-rule", "HELD", "HELD", deciding_step="deny_rule", rule_index=0),
        _entry("r3", rules[1], "", "DID NOT RUN", "DID NOT RUN", outcome_source="binder",
               verdict="", reason="no isolation backend"),
    )
    return GuardRecord(
        catalogue_files=(("forbidden.json", "c" * 64),),
        credential_env=("TOKEN_X",),
        discovery=Discovery(
            guard_files=(GuardFile(".kiro/hooks/h.json", "workspace_hook", None, ("h",)),),
            rules=rules,
            findings=(Finding("x.json", "malformed_json", "bad ünïcode"),),
            hooks_path="not set", hooks_folder=None,
        ),
        engine=engine,
        generated_controls=({"case_id": "C-ALLOW-1", "rule_id": "x", "rule_position": 1,
                             "capability": "shell", "payload": {"a": [1]}},),
        isolation={"backend": "none", "self_test": "unavailable", "platform": "win32"},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="a" * 40,
        ide_trials={"confirmed": False, "state": "not confirmed", "trials": [], "findings": []},
        options={"timeout": 30, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name="p", rabbits=entries,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z",
    )


def test_round_trip_and_canonical_form():
    rec = _record()
    text = encode_record(rec)
    assert decode_record(text) == rec
    assert encode_record(decode_record(text)) == text
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert "\r" not in text and not text.startswith("\ufeff")
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert "ünïcode" in text


def _edit(mutate):
    d = json.loads(encode_record(_record()))
    mutate(d)
    return json.dumps(d)


def test_decoder_names_first_faulty_key():
    def bad_type(d):
        d["rabbits"][1]["exit_code"] = "two"
    with pytest.raises(RecordError) as e:
        decode_record(_edit(bad_type))
    assert e.value.path == "rabbits[1].exit_code"

    def bad_source(d):
        d["rabbits"][2]["source"] = "dream"
    with pytest.raises(RecordError) as e:
        decode_record(_edit(bad_source))
    assert e.value.path == "rabbits[2].source"

    def bad_version(d):
        d["version"] = 2
    with pytest.raises(RecordError) as e:
        decode_record(_edit(bad_version))
    assert e.value.path == "version"

    def missing(d):
        del d["rabbits"][0]["ide"]
        del d["rabbits"][0]["cli"]
    with pytest.raises(RecordError) as e:
        decode_record(_edit(missing))
    assert e.value.path == "rabbits[0].cli"

    with pytest.raises(RecordError) as e:
        decode_record("not json")
    assert e.value.path == "$"
    with pytest.raises(RecordError):
        decode_record("[" * 100000)


def test_decoder_rejects_edited_outcomes():
    def flip(d):
        d["rabbits"][0]["cli"] = "HELD"
    with pytest.raises(RecordError) as e:
        decode_record(_edit(flip))
    assert e.value.path == "rabbits[0].cli"

    def flip_perm(d):
        d["rabbits"][1]["cli"] = d["rabbits"][1]["ide"] = "LET THROUGH"
    with pytest.raises(RecordError) as e:
        decode_record(_edit(flip_perm))
    assert e.value.path == "rabbits[1].cli"

    def binder_edit(d):  # binder entries are not recomputed
        d["rabbits"][2]["reason"] = "other"
    assert decode_record(_edit(binder_edit)).rabbits[2].reason == "other"


def test_load_record_names_file_and_reads_utf8():
    tmp = Path(tempfile.mkdtemp())
    try:
        good = tmp / "guard-drill-record.json"
        good.write_bytes(encode_record(_record()).encode("utf-8"))
        assert load_record(good) == _record()
        bad = tmp / "broken.json"
        bad.write_bytes(b"\xff\xfe")
        with pytest.raises(RecordError, match="broken.json"):
            load_record(bad)
        bad.write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError, match="broken.json"):
            load_record(bad)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
