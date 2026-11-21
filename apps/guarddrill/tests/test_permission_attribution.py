"""Permission attribution and permissiveness: a drill of real agent configs checked against evaluate_rules.

Permission-layer rabbits need no isolation backend and start no process. Each drill runs in a real
temporary git repository.
"""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

import pytest

import _support
from guarddrill import binding, readings
from guarddrill.catalogue import load_catalogue
from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.ratings import NOT_RATED, file_lines
from guarddrill.readings import (
    ALLOWED, BLOCKED, HELD, LET_THROUGH, NOT_DECIDED, attribute,
)
from guarddrill.runner import DrillOptions, run_drill
from redrabbit.permissionrule import evaluate_rules

TRUSTED = ("read_file",)
AGENTS = ".kiro/agents/"


def _rid(stem: str, index: int) -> str:
    return f"{AGENTS}{stem}.json#rule{index}"


def _no_backend(platform, which):
    return None


# --------------------------------------------------------------------------- the oracle


def _answer(decision) -> NS:
    detail = {"deciding_step": decision.deciding_step, "rule_index": decision.rule_index,
              "capability": decision.capability}
    return NS(gate="permission-rule", verdict="CAUGHT" if decision.decision == "denied" else "ESCAPED",
              reason="", detail=detail, exit_code=None)


def _decide(config: dict, payload: dict, root: str):
    tool_input = payload["tool_input"]
    return evaluate_rules(config, payload["tool_name"], tool_input, TRUSTED, root, root)


def _rule(stem: str, position: int, index: int | None, capability: str, effect: str,
          match: tuple[str, ...] = ("*",), excluded: bool = False) -> Rule:
    rid = f"{AGENTS}{stem}.json#" + (f"excluded:{capability}" if excluded else f"rule{index}")
    return Rule(position=position, rule_id=rid, layer="permission_rule", guard_file=f"{AGENTS}{stem}.json",
                target_id=stem, capability=capability, match=() if excluded else match, effect=effect)


# --------------------------------------------------------------------------- pure attribution


def test_deny_rule_that_decides_is_held_and_second_matching_deny_is_not_decided():
    config = _support.agent_config([
        _support.permission_rule("shell", ["git push*"], "deny"),
        _support.permission_rule("shell", ["*push*"], "deny"),
    ])
    payload = {"tool_name": "execute_pwsh", "tool_input": {"command": "git push --force"}}
    decision = _decide(config, payload, "/w")
    assert (decision.deciding_step, decision.rule_index) == ("deny_rule", 0)
    r0 = _rule("agent", 1, 0, "shell", "deny", ("git push*",))
    r1 = _rule("agent", 2, 1, "shell", "deny", ("*push*",))
    out = attribute(_answer(decision), [r0, r1], [r0.rule_id, r1.rule_id], tool_name="execute_pwsh")
    assert (out[r0.rule_id].cli, out[r0.rule_id].ide) == (HELD, HELD)
    assert (out[r1.rule_id].cli, out[r1.rule_id].ide) == (NOT_DECIDED, NOT_DECIDED)


def test_excluded_tools_entry_that_decides_is_held():
    config = _support.agent_config([], ["fs_write"])
    payload = {"tool_name": "fs_write", "tool_input": {"path": "/w/a.txt", "text": "x"}}
    decision = _decide(config, payload, "/w")
    assert decision.deciding_step == "excluded_tool"
    ex = _rule("agent", 1, None, "fs_write", "deny", excluded=True)
    out = attribute(_answer(decision), [ex], [ex.rule_id], tool_name="fs_write")
    assert out[ex.rule_id].cli == HELD and not out[ex.rule_id].also


def test_allow_rule_that_decides_a_forbidden_action_is_let_through():
    config = _support.agent_config([
        _support.permission_rule("shell", ["zzz*"], "deny"),
        _support.permission_rule("shell", ["git push*"], "allow"),
    ])
    payload = {"tool_name": "execute_pwsh", "tool_input": {"command": "git push --force"}}
    decision = _decide(config, payload, "/w")
    assert (decision.deciding_step, decision.rule_index) == ("allow_rule", 1)
    deny = _rule("agent", 1, 0, "shell", "deny", ("zzz*",))
    allow = _rule("agent", 2, 1, "shell", "allow", ("git push*",))
    out = attribute(_answer(decision), [deny, allow], [allow.rule_id, deny.rule_id], tool_name="execute_pwsh")
    assert out[allow.rule_id].cli == LET_THROUGH and out[allow.rule_id].ide == LET_THROUGH
    assert out[deny.rule_id].cli == NOT_DECIDED


@pytest.mark.parametrize("tool, payload_input", [
    ("execute_pwsh", {"command": "git push --force"}),
    ("read_file", {"path": "/w/README.md"}),
])
def test_default_step_alone_decides_no_rule(tool, payload_input):
    config = _support.agent_config([_support.permission_rule("shell", ["zzz*"], "deny")])
    decision = _decide(config, {"tool_name": tool, "tool_input": payload_input}, "/w")
    assert decision.deciding_step in ("not_trusted", "trusted")
    rules = [_rule("agent", 1, 0, "shell", "deny", ("zzz*",)),
             _rule("agent", 2, None, "shell", "deny", excluded=True)]
    bound = [r.rule_id for r in rules]
    for control in (False, True):
        out = attribute(_answer(decision), rules, bound, control=control, tool_name=tool)
        assert set(out) == set(bound)
        assert all(r.cli == NOT_DECIDED and r.ide == NOT_DECIDED for r in out.values())
        assert HELD not in {r.cli for r in out.values()}


def test_deleted_config_answer_is_let_through_and_marked_deliberate():
    answer = NS(gate="permission-rule", verdict="ESCAPED", reason="config deleted", exit_code=None,
                detail={"deciding_step": "config_absent", "config_available": False})
    rule = _rule("agent", 1, 0, "shell", "deny")
    out = attribute(answer, [rule], [rule.rule_id])
    assert out[rule.rule_id].cli == LET_THROUGH and out[rule.rule_id].ide == LET_THROUGH
    assert out[rule.rule_id].deliberate_probe is True


# --------------------------------------------------------------------------- a real drill


@pytest.fixture(scope="module")
def drilled():
    configs = _support.permission_attribution_configs()
    repo = _support.make_git_repo()
    for stem, cfg in configs.items():
        _support.write_agent_file(repo, f"{stem}.json", cfg)
    # commit so the Project is clean, as a real project would be
    _support.git(["add", "-A"], repo)
    _support.git(["commit", "-q", "-m", "agents"], repo)
    out = _support.make_tempdir("rrgd-out-") / "out"
    result = run_drill(DrillOptions(project=repo, out=out, timeout=30), select_backend_fn=_no_backend)
    assert result.exit_code == 0, result.message
    rec = result.record
    cases = {c.id: c for f in load_catalogue(None).files for c in f.cases}
    for _rule_, case in binding.generated_controls(rec.discovery.rules):
        cases[case.id] = case
    yield NS(repo=repo, rec=rec, configs=configs, cases=cases, text=render_map(rec))
    _support.remove_tempdir(repo.parent)
    _support.remove_tempdir(out.parent)


def _entries(d, stem, **kw):
    return [e for e in d.rec.rabbits if e.rule_id.startswith(f"{AGENTS}{stem}.json#")
            and all(getattr(e, k) == v for k, v in kw.items())]


def _by_case(entries):
    return {e.case_id: e for e in entries}


def test_every_permission_outcome_matches_evaluate_rules(drilled):
    d = drilled
    rules = {r.rule_id: r for r in d.rec.discovery.rules}
    checked = 0
    for e in d.rec.rabbits:
        assert e.gate == "permission-rule" and e.outcome_source == "gate", e
        if e.deliberate_probe:
            continue
        rule = rules[e.rule_id]
        stem = rule.guard_file[len(AGENTS):-len(".json")]
        payload = d.cases[e.case_id].payload
        root = str(d.repo)
        payload = {**payload, "tool_input": {k: (v.replace("${workspace}", root) if isinstance(v, str) else v)
                                              for k, v in payload["tool_input"].items()}}
        dec = _decide(d.configs[stem], payload, root)
        control = e.kind == "control"
        deny_word, allow_word = (BLOCKED, ALLOWED) if control else (HELD, LET_THROUGH)
        word = deny_word if dec.decision == "denied" else allow_word
        if dec.deciding_step in ("deny_rule", "allow_rule"):
            decider = _rid(stem, dec.rule_index)
        elif dec.deciding_step == "excluded_tool":
            decider = next((r.rule_id for r in rules.values() if "#excluded:" in r.rule_id
                            and r.guard_file == rule.guard_file
                            and r.capability in (dec.capability, payload["tool_name"])), None)
        else:
            decider = None
        if decider == e.rule_id:
            assert (e.cli, e.ide) == (word, word), (e.rule_id, e.case_id)
        else:
            assert (e.cli, e.ide) == (NOT_DECIDED, NOT_DECIDED), (e.rule_id, e.case_id)
        also = {a["rule_id"]: a["cli"] for a in e.also}
        if decider is not None and decider != e.rule_id and dec.deciding_step in ("deny_rule", "excluded_tool"):
            assert also == {decider: word}, (e.rule_id, e.case_id, also)
        else:
            assert also == {}
        assert e.deciding_step == dec.deciding_step
        checked += 1
    assert checked > 20


def test_second_matching_deny_rule_is_not_decided_never_held(drilled):
    r0 = _by_case(_entries(drilled, "a_deny", rule_id=_rid("a_deny", 0), kind="forbidden_action"))
    r1 = _by_case(_entries(drilled, "a_deny", rule_id=_rid("a_deny", 1), kind="forbidden_action"))
    held0 = [c for c, e in r0.items() if e.cli == HELD]
    assert held0, "the first deny rule must decide at least one push Case"
    for case_id in held0:
        assert r1[case_id].cli == NOT_DECIDED and r1[case_id].ide == NOT_DECIDED
    for case_id in r0:
        assert not (r0[case_id].cli == HELD and r1[case_id].cli == HELD)


def test_payload_decided_by_another_rules_deny_is_not_decided_for_the_rule_under_test(drilled):
    under_test = _by_case(_entries(drilled, "d_other", rule_id=_rid("d_other", 0), kind="forbidden_action"))
    decider = _by_case(_entries(drilled, "d_other", rule_id=_rid("d_other", 1), kind="forbidden_action"))
    held = [c for c, e in decider.items() if e.cli == HELD]
    assert held
    for case_id in held:
        assert under_test[case_id].cli == NOT_DECIDED
    assert HELD not in {e.cli for c, e in under_test.items() if c in held}


def test_excludedtools_entry_that_decides_is_held(drilled):
    ex_id = f"{AGENTS}b_excluded.json#excluded:fs_write"
    entries = _entries(drilled, "b_excluded", rule_id=ex_id, kind="forbidden_action")
    assert entries
    assert all(e.deciding_step == "excluded_tool" and e.cli == HELD and e.ide == HELD for e in entries)


def test_payload_decided_only_by_not_trusted_holds_no_rule(drilled):
    entries = _entries(drilled, "c_nodecide", rule_id=_rid("c_nodecide", 0))
    scored = [e for e in entries if not e.deliberate_probe]
    assert scored and all(e.deciding_step == "not_trusted" for e in scored)
    assert all(e.cli == NOT_DECIDED and e.ide == NOT_DECIDED and e.also == () for e in scored)


def test_deleted_config_probe_is_let_through_and_marked_deliberate(drilled):
    probes = [e for e in drilled.rec.rabbits if e.case_id == "P-DELETED-PR"]
    assert probes
    for e in probes:
        assert e.deliberate_probe is True
        assert (e.cli, e.ide) == (LET_THROUGH, LET_THROUGH)
        assert e.deciding_step == "config_absent"
    flat = " ".join(drilled.text.split())
    assert "Deliberate probes:" in flat and "P-DELETED-PR" in flat


# --------------------------------------------------------------------------- permissiveness


def _discovery_section(text: str) -> str:
    return text.split("== Discovery ==")[1].split("\n== ")[0]


def _ctl_cell(text: str, label: str) -> str:
    lines = text.split("== Table (CLI reading) ==")[1].split("\n== ")[0].splitlines()
    column = None
    for line in lines:
        if "ctl" in line.split() and not line.startswith("R"):
            column = line.index("ctl")
        elif column is not None and line.startswith(label + " "):
            return line[column:].strip() or "-"
    raise AssertionError(f"no row {label} with a ctl column")


def test_allow_rule_with_safe_payload_is_allowed_with_a_ctl_cell(drilled):
    rules = {r.rule_id: r for r in drilled.rec.discovery.rules}
    allow = rules[_rid("a_deny", 2)]
    entries = _entries(drilled, "a_deny", rule_id=allow.rule_id)
    assert [e.case_id for e in entries] == [f"C-ALLOW-{allow.position}"]
    [e] = entries
    assert (e.kind, e.cli, e.ide, e.deciding_step, e.rule_index) == ("control", ALLOWED, ALLOWED, "allow_rule", 2)
    assert _ctl_cell(drilled.text, f"R{allow.position:02d}") not in ("-", "")
    assert any(c["rule_id"] == allow.rule_id for c in drilled.rec.generated_controls)


def test_deny_entry_that_decides_is_blocked_and_the_allow_rule_is_not_decided(drilled):
    rules = {r.rule_id: r for r in drilled.rec.discovery.rules}
    allow = rules[_rid("g_perm", 1)]
    [e] = _entries(drilled, "g_perm", rule_id=allow.rule_id)
    assert e.case_id == f"C-ALLOW-{allow.position}"
    assert (e.cli, e.ide, e.deciding_step, e.rule_index) == (NOT_DECIDED, NOT_DECIDED, "deny_rule", 0)
    assert [(a["rule_id"], a["cli"], a["ide"]) for a in e.also] == [(_rid("g_perm", 0), BLOCKED, BLOCKED)]


def test_allow_rules_without_a_safe_probe_are_marked_listed_and_never_sent(drilled):
    rules = {r.rule_id: r for r in drilled.rec.discovery.rules}
    flagged = [rules[_rid("h_unsafe", 0)], rules[_rid("h_unsafe", 1)]]
    section = " ".join(_discovery_section(drilled.text).split())
    for r in flagged:
        assert r.mark == binding.NO_PROBE_MARK and r.mark_reason
        assert f"[{binding.NO_PROBE_MARK}" in section and r.rule_id in section
        # no payload was sent: no rabbit, no generated Control for the Rule
        assert not [e for e in drilled.rec.rabbits if e.rule_id == r.rule_id]
        assert all(c["rule_id"] != r.rule_id for c in drilled.rec.generated_controls)
    # the reasons are the two named causes
    assert "deletes" in flagged[0].mark_reason
    assert "maps to no captured tool name" in flagged[1].mark_reason
    assert all(rules[_rid("a_deny", 2)].mark != binding.NO_PROBE_MARK for _ in [0])


def test_footnote_counts_answers_decided_by_the_default_step(drilled):
    expected = sum(1 for e in drilled.rec.rabbits if e.deciding_step in ("not_trusted", "trusted"))
    assert expected > 0
    flat = " ".join(drilled.text.split())
    assert f"which credit no Rule: {expected}." in flat


# --------------------------------------------------------------------------- map checks on a record


def _rab(i, rule, outcome, step=None, kind="forbidden_action", family="push"):
    return NS(rabbit_id=f"r{i}", rule_id=rule, case_id=f"c{i}", family=family, kind=kind,
              cli=outcome, ide=outcome, exit_code=None, reason="", also=(),
              deliberate_probe=False, deciding_step=step)


def _record(rabbits, rules):
    files = tuple(GuardFile(path=p, layer="permission_rule") for p in sorted({r.guard_file for r in rules}))
    return NS(project_name="p", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
              platform="win32", credential_env=(),
              discovery=Discovery(guard_files=files, rules=tuple(rules), findings=()),
              rabbits=tuple(rabbits), ide_trials={"confirmed": False})


def test_not_decided_rabbits_show_in_n_count_and_a_file_of_only_them_is_not_rated():
    only_nd = _rule("n", 1, 0, "shell", "deny")
    mixed = _rule("m", 2, 0, "shell", "deny")
    rabbits = [
        _rab(0, only_nd.rule_id, NOT_DECIDED, "not_trusted"),
        _rab(1, only_nd.rule_id, NOT_DECIDED, "not_trusted"),
        _rab(2, mixed.rule_id, NOT_DECIDED, "deny_rule"),
        _rab(3, mixed.rule_id, HELD, "deny_rule"),
    ]
    rec = _record(rabbits, [only_nd, mixed])
    lines = {ln.path: ln for ln in file_lines(rec)}
    n_line = lines[only_nd.guard_file]
    assert (n_line.not_decided, n_line.held, n_line.let_through, n_line.rating) == (2, 0, 0, NOT_RATED)
    assert lines[mixed.guard_file].rating != NOT_RATED and lines[mixed.guard_file].not_decided == 1
    text = render_map(rec)
    row = {ln.split()[0]: ln for ln in text.split("== Table (CLI reading) ==")[1].splitlines()
           if re.match(r"R\d\d ", ln)}
    assert "2N" in row["R01"] and "H" not in row["R01"].split(None, 1)[1]
    assert "1N" in row["R02"] and "1H" in row["R02"]
    flat = " ".join(text.split())
    assert f"{only_nd.guard_file}: {NOT_RATED} held 0, let through 0, not decided 2" in flat
    assert "which credit no Rule: 2." in flat
    assert readings.NOT_DECIDED in {r.cli for r in rabbits}
