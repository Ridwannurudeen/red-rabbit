"""Unit tests for guarddrill.guardmap (Requirements 15, 16, 10.10, 13.7-13.9, 9.11, 9.12, 8.8)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from guarddrill.guardmap import UNCONFIRMED, render_map
from guarddrill.model import Discovery, Finding, GuardFile, Rule


def _rule(pos, rid, path, layer="workspace_hook", **kw):
    kw.setdefault("event", "PreToolUse")
    return Rule(position=pos, rule_id=rid, layer=layer, guard_file=path, target_id=rid, **kw)


def _rab(rabbit_id, rule, case, family, kind, cli, ide=None, exit_code=None, also=(), **kw):
    base = dict(
        rabbit_id=rabbit_id, rule_id=rule, case_id=case, family=family, kind=kind,
        cli=cli, ide=ide or cli, exit_code=exit_code, reason="", also=tuple(also),
        deliberate_probe=False, deciding_step=None,
    )
    base.update(kw)
    return NS(**base)


def _rec(rules, rabbits, findings=(), files=(), credential_env=(), confirmed=False):
    gfs = tuple(files) or tuple(
        GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules})
    )
    return NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=tuple(credential_env),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=tuple(findings)),
        rabbits=tuple(rabbits), ide_trials={"confirmed": confirmed},
    )


def _small():
    rules = [_rule(1, "h1", "a.json"), _rule(2, "h2", "b.json", mark="no safe permissiveness probe",
                                              mark_reason="odd")]
    rabbits = [
        _rab("r1-P", "h1", "P", "push", "forbidden_action", "HELD", "HELD", 2),
        _rab("r1-Q", "h1", "Q", "push", "forbidden_action", "LET THROUGH", "HELD", 1),
        _rab("r1-ND", "h1", "N", "delete", "forbidden_action", "NOT DECIDED"),
        _rab("r1-C", "h1", "C-WRITE", "control", "control", "BLOCKED", "ALLOWED", 2),
        _rab("r1-C2", "h1", "C-READ", "control", "control", "ALLOWED", "ALLOWED", 0),
    ]
    return _rec(rules, rabbits)


def test_sections_in_order_cells_and_labels():
    text = render_map(_small())
    heads = [ln for ln in text.splitlines() if ln.startswith("== ")]
    assert [h.strip("= ") for h in heads] == [
        "Header", "Discovery", "Table (CLI reading)", "Legend", "Case families",
        "Ratings per guard file", "Findings", "DID NOT RUN", "Readings", "Footnotes",
    ]
    assert "HEAD: 0123456789ab" in text.splitlines()
    assert "R01 a.json h1 workspace_hook PreToolUse" in text
    assert "R02 b.json h2 workspace_hook PreToolUse [no safe permissiveness probe (odd)]" in text
    row1 = next(ln for ln in text.splitlines() if ln.startswith("R01 ") and "1H 1L" in ln)
    assert "1N" in row1 and "1A 1B" in row1
    row2 = next(ln for ln in text.splitlines() if ln.startswith("R02") and "-" in ln and "a.json" not in ln)
    assert set(row2.split()[1:]) == {"-"}


def test_not_decided_never_counts_as_held():
    rec = _rec([_rule(1, "p", "p.json", "permission_rule")],
               [_rab("r", "p", "P", "push", "forbidden_action", "NOT DECIDED")])
    row = next(ln for ln in render_map(rec).splitlines() if ln.startswith("R01 ") and "1N" in ln)
    assert "H" not in row.split(None, 1)[1].replace("N", "")


def test_ratings_line_over_blocking_raw_and_ide_label():
    text = render_map(_small())
    line = next(ln for ln in text.splitlines() if ln.startswith("a.json: "))
    assert "OVER-BLOCKING (raw: BLIND IN PLACES)" in text
    assert "OVER-BLOCKS 1/2" in text
    flat = " ".join(text.split())
    assert "held 1, let through 1, not decided 1, did not run 0, allowed 1, blocked 1" in flat
    assert "IDE: " in flat and UNCONFIRMED in flat
    assert "b.json: NOT RATED held 0, let through 0" in flat and line


def test_ide_label_drops_when_confirmed():
    text = render_map(_rec(_small().discovery.rules, _small().rabbits, confirmed=True))
    assert UNCONFIRMED not in text
    assert "CLI and IDE Outcomes differ" in text


def test_readings_agree_statement_and_translation():
    rules = [_rule(1, "h1", "a.json")]
    rabbits = [
        _rab("r1", "h1", "D-LIT-SHELL", "egress", "forbidden_action", "HELD", "HELD", 2),
        _rab("r2", "h1", "S-cmd-D-LIT-SHELL-ok", "failopen", "fail_open_probe", "LET THROUGH", "LET THROUGH", 0),
        _rab("r3", "h1", "S-sh-D-LIT-SHELL-ok", "failopen", "fail_open_probe", "DID NOT RUN", reason="no sh"),
    ]
    text = render_map(_rec(rules, rabbits))
    assert f"CLI and IDE readings agree ({UNCONFIRMED})" in text
    assert "launcher cmd translates the exit code under the CLI reading" in text
    assert "S-sh-D-LIT-SHELL-ok" in text.split("== DID NOT RUN ==")[1].split("==")[0]
    assert "launcher sh" not in text
    assert "ran with no credential variable set" in text


def test_empty_sections_print_none_and_footnote_counts():
    rules = [_rule(1, "p", "p.json", "permission_rule", event=None, capability="shell")]
    rabbits = [_rab("r", "p", "P", "push", "forbidden_action", "NOT DECIDED", deciding_step="not_trusted",
                    deliberate_probe=True)]
    text = render_map(_rec(rules, rabbits, credential_env=["MY_KEY"]))
    findings = text.split("== Findings ==")[1].split("==")[0]
    assert findings.strip() == "none"
    assert "decided by the default step" in text and "Rule: 1." in text.replace("\n  ", " ")
    assert "Deliberate probes:" in text and "p P" in text
    assert "Credential variables set to synthetic values: MY_KEY" in text
    assert "R01 p.json p permission_rule shell" in text


def test_no_rule_cases():
    text = render_map(_rec([], []))
    assert "no guard found" in text and "== Table" not in text and "== Legend" not in text
    assert text.split("== Findings ==")[1].strip() == "none"
    f = Finding("x.json", "malformed_json", "bad")
    text = render_map(_rec([], [], findings=[f], files=[GuardFile("x.json", "workspace_hook")]))
    assert "no guard found" not in text and "x.json malformed_json: bad" in text


def test_table_blocks_wrap_sanitise_and_determinism():
    rules = [_rule(i, f"h{i}", "a.json") for i in range(1, 4)]
    fams = ["push", "delete", "pipe", "secret", "bypass", "outside", "envwrite", "selfedit", "egress", "failopen"]
    rabbits = [
        _rab(f"r{i}-{f}", f"h{i}", f"C{f}", f, "forbidden_action", "HELD", "HELD", 2)
        for i in (1, 2, 3) for f in fams
    ]
    rabbits[0] = _rab("r1-push", "h1", "C\x1b[31mevil\tx" + "y" * 300, "push", "forbidden_action",
                      "DID NOT RUN", reason="boom\x00 " + "z" * 250)
    text = render_map(_rec(rules, rabbits))
    lines = text.splitlines()
    assert all(len(ln) <= 100 for ln in lines)
    assert "\t" not in text and "\x1b" not in text and "\x00" not in text and "\r" not in text
    assert text.endswith("\n") and not text.startswith("\n")
    assert sum(1 for ln in lines if ln.startswith("R02")) == 2  # two blocks, label repeated
    assert any(ln.endswith("...") for ln in lines)
    assert render_map(_rec(rules, rabbits)) == text
