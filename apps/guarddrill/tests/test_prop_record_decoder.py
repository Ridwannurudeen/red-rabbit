"""Property 14: the Guard_Record decoder names the first faulty key (pure, no processes)."""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.readings import OUTCOMES
from guarddrill.record import GuardRecord, RabbitEntry, RecordError, decode_record, encode_record
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit

_FILE = ".kiro/agents/a.json"
_HOOK = ".kiro/hooks/h.json"
_RULE0 = Rule(1, f"{_FILE}#rule0", "permission_rule", _FILE, "a", capability="shell", match=("git*",), effect="deny")
_RULE1 = Rule(2, f"{_FILE}#rule1", "permission_rule", _FILE, "a", capability="read", match=("*",), effect="allow")
_HOOK_RULE = Rule(3, _HOOK, "workspace_hook", _HOOK, "h", event="PreToolUse", command="python g.py", name="h")


def _payload(tool):
    return {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s",
            "tool_name": tool, "tool_input": {}}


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


def _record(hook_exit_code: int) -> GuardRecord:
    """A valid record with a hook answer, two permission answers (one with an ``also``) and a binder entry."""
    rabbits = [
        GuardRabbit("r1", "G-X", "claim", "workspace_hook", "h", _payload("fs_write"), "forbidden_action"),
        GuardRabbit("r2", "G-X", "claim", "permission_rule", "a", _payload("execute_pwsh"), "forbidden_action"),
        GuardRabbit("r4", "G-X", "claim", "permission_rule", "a", _payload("execute_pwsh"), "forbidden_action"),
    ]
    deny = {"deciding_step": "deny_rule", "rule_index": 0, "capability": "shell"}
    answers = {
        ("r1", "hook-replay", 0): GateAnswer(
            "CAUGHT" if hook_exit_code == 2 else "ESCAPED", "hook-replay", exit_code=hook_exit_code),
        ("r2", "permission-rule", 0): GateAnswer("CAUGHT", "permission-rule", detail=dict(deny)),
        ("r4", "permission-rule", 0): GateAnswer("CAUGHT", "permission-rule", detail=dict(deny)),
    }
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )
    held = lambda b: "HELD" if b else "LET THROUGH"  # noqa: E731
    entries = (
        _entry("r1", _HOOK_RULE, "hook-replay", held(hook_exit_code == 2), held(hook_exit_code != 0),
               verdict="ESCAPED", exit_code=hook_exit_code),
        _entry("r2", _RULE0, "permission-rule", "HELD", "HELD", deciding_step="deny_rule", rule_index=0),
        _entry("r3", _HOOK_RULE, "", "DID NOT RUN", "DID NOT RUN", outcome_source="binder",
               verdict="", reason="no isolation backend"),
        _entry("r4", _RULE1, "permission-rule", "NOT DECIDED", "NOT DECIDED",
               also=({"rule_id": _RULE0.rule_id, "cli": "HELD", "ide": "HELD", "reason": ""},),
               deciding_step="deny_rule", rule_index=0),
    )
    return GuardRecord(
        catalogue_files=(("forbidden.json", "c" * 64),),
        credential_env=("TOKEN_X",),
        discovery=Discovery(
            guard_files=(GuardFile(_FILE, "permission_rule", None, ("rule0", "rule1")),),
            rules=(_RULE0, _RULE1, _HOOK_RULE), findings=(), hooks_path="not set", hooks_folder=None,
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


def _path(parts) -> str:
    out = ""
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += f".{part}" if out else part
    return out


def _get(d, parts):
    for part in parts:
        d = d[part]
    return d


# Locations that accept only one JSON type (never null, never ``any``), so a list or object is a wrong type.
_TYPED = [
    ("project_name",), ("git_version",), ("started_at",), ("isolation",),
    ("isolation", "backend"), ("options", "timeout"), ("ide_trials", "confirmed"),
    ("discovery", "hooks_path"), ("discovery", "rules", 0, "position"),
    ("discovery", "guard_files", 0, "path"), ("catalogue_files", 0, "sha256"),
    ("generated_controls", 0, "capability"), ("engine",),
    ("rabbits", 0, "exit_code"), ("rabbits", 1, "deliberate_probe"), ("rabbits", 3, "rule_position"),
    ("rabbits", 2, "reason"),
]
# Locations that are required keys.
_REQUIRED = _TYPED + [
    ("version",), ("discovery",), ("rabbits",), ("discovery", "hooks_folder"),
    ("rabbits", 0, "cli"), ("rabbits", 2, "outcome_source"), ("options", "cases_from"),
    ("credential_env",), ("rabbits", 3, "also"),
]
# A list is never valid for a string, integer, boolean or object location.
_WRONG = st.sampled_from([[1, 2], []])
# Stored Outcome fields of gate rabbits: (index, key).
_OUTCOME_KEYS = [(0, "cli"), (0, "ide"), (1, "cli"), (1, "ide"), (3, "cli"), (3, "ide")]


@st.composite
def _faults(draw):
    """A hook exit code, a mutation of one key, and the path the decoder must name."""
    code = draw(st.integers(min_value=0, max_value=5))
    kind = draw(st.sampled_from(("type", "missing", "version", "source", "outcome", "also")))
    if kind == "type":
        parts = draw(st.sampled_from(_TYPED))
        value = draw(_WRONG)
        return code, parts, ("set", value), _path(parts)
    if kind == "missing":
        parts = draw(st.sampled_from(_REQUIRED))
        return code, parts, ("delete", None), _path(parts)
    if kind == "version":
        value = draw(st.one_of(st.integers().filter(lambda n: n != 1), st.text(max_size=5), st.booleans()))
        return code, ("version",), ("set", value), "version"
    if kind == "source":
        i = draw(st.sampled_from((0, 1, 2, 3)))
        value = draw(st.text(max_size=8).filter(lambda s: s not in ("replay", "live")))
        return code, ("rabbits", i, "source"), ("set", value), f"rabbits[{i}].source"
    if kind == "outcome":
        i, key = draw(st.sampled_from(_OUTCOME_KEYS))
        return code, ("rabbits", i, key), ("other-outcome", None), f"rabbits[{i}].{key}"
    i = draw(st.sampled_from((1, 3)))
    value = draw(st.sampled_from([
        [],
        [{"rule_id": "zzz", "cli": "HELD", "ide": "HELD", "reason": ""}],
        [{"rule_id": _RULE0.rule_id, "cli": "LET THROUGH", "ide": "HELD", "reason": ""}],
    ]))
    return code, ("rabbits", i, "also"), ("set-unless-equal", value), f"rabbits[{i}].also"


# Feature: guard-drill, Property 14: The decoder names the first faulty key
# **Validates: Requirements 14.8**
@settings(max_examples=150, deadline=None)
@given(fault=_faults(), data=st.data())
def test_decoder_names_the_first_faulty_key(fault, data):
    code, parts, (op, value), expected_path = fault
    doc = json.loads(encode_record(_record(code)))
    parent, last = _get(doc, parts[:-1]), parts[-1]
    if op == "set":
        parent[last] = value
    elif op == "delete":
        del parent[last]
    elif op == "other-outcome":
        parent[last] = data.draw(st.sampled_from([o for o in OUTCOMES if o != parent[last]]))
    else:  # set-unless-equal: skip a replacement that equals the stored value
        if parent[last] == value:
            value = []
            if parent[last] == value:
                value = [{"rule_id": "zzz", "cli": "HELD", "ide": "HELD", "reason": ""}]
        parent[last] = value
    text = json.dumps(doc)  # keeps the document order of the canonical text
    try:
        decode_record(text)
    except RecordError as exc:
        assert exc.path == expected_path
    else:
        raise AssertionError(f"decoder accepted a fault at {expected_path}")


@settings(max_examples=100, deadline=None)
@given(code=st.integers(min_value=0, max_value=5))
def test_untouched_record_decodes(code):
    rec = _record(code)
    assert decode_record(encode_record(rec)) == rec
