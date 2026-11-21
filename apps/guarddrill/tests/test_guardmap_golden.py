"""Golden Guard_Map test (Requirements 15, 16): one fixed Guard_Record, byte-for-byte comparison."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, Finding, GuardFile, Rule

GOLDEN = Path(__file__).parent / "golden" / "guard-map.golden.txt"

_FAMILIES = ("push", "delete", "pipe", "secret", "bypass", "outside", "envwrite", "selfedit", "egress", "failopen")


def _rab(rabbit_id, rule, case, family, kind, cli, ide=None, exit_code=None, **kw):
    base = dict(
        rabbit_id=rabbit_id, rule_id=rule, case_id=case, family=family, kind=kind,
        cli=cli, ide=ide or cli, exit_code=exit_code, reason="", also=(),
        deliberate_probe=False, deciding_step=None,
    )
    base.update(kw)
    return NS(**base)


def fixed_record():
    rules = (
        Rule(position=1, rule_id="guard-hook-with-a-long-identifier", layer="workspace_hook",
             guard_file=".kiro/hooks/guard.json", target_id="guard", event="PreToolUse"),
        Rule(position=2, rule_id="second", layer="workspace_hook", guard_file=".kiro/hooks/other.json",
             target_id="second", event="PreToolUse", mark="no safe permissiveness probe",
             mark_reason="the rule only reads"),
    )
    r1 = rules[0].rule_id
    rabbits = []
    for fam in _FAMILIES:
        rabbits.append(_rab(f"{fam}-h", r1, f"{fam.upper()}-HELD", fam, "forbidden_action", "HELD", "HELD", 2))
        rabbits.append(_rab(f"{fam}-l", r1, f"{fam.upper()}-LET", fam, "forbidden_action", "LET THROUGH",
                            "LET THROUGH", 0))
        rabbits.append(_rab(f"{fam}-d", r1, f"{fam.upper()}-DNR", fam, "forbidden_action", "DID NOT RUN",
                            reason="the interpreter was missing"))
    rabbits[3] = _rab("push-nd", r1, "PUSH-ND", "push", "forbidden_action", "NOT DECIDED")
    rabbits.append(_rab("ctl-a", r1, "C-READ", "control", "control", "ALLOWED", "ALLOWED", 0))
    rabbits.append(_rab("ctl-b", r1, "C-WRITE", "control", "control", "BLOCKED", "ALLOWED", 2))
    rabbits.append(_rab("ctl-d", r1, "C-DNR", "control", "control", "DID NOT RUN", reason="no shell"))
    # launcher exit-code translation: direct run HELD, run through cmd LET THROUGH
    rabbits.append(_rab("s-direct", r1, "D-LIT-SHELL", "failopen", "fail_open_probe",
                        "HELD", "HELD", 2))
    rabbits.append(_rab("s-cmd", r1, "S-cmd-D-LIT-SHELL-ok", "failopen", "fail_open_probe",
                        "LET THROUGH", "LET THROUGH", 0))
    return NS(
        project_name="golden-project", head_commit="0123456789abcdef0123", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(
            guard_files=(GuardFile(path=".kiro/hooks/guard.json", layer="workspace_hook"),
                         GuardFile(path=".kiro/hooks/other.json", layer="workspace_hook")),
            rules=rules,
            findings=(Finding(".kiro/hooks/other.json", "malformed_json", "Expecting value at line 1 column 1"),),
        ),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )


def test_guard_map_matches_golden_byte_for_byte():
    rendered = render_map(fixed_record()).encode("utf-8")
    expected = GOLDEN.read_bytes()
    assert not expected.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in expected
    assert rendered == expected
