"""Regression tests for four Guard presentation corrections (report tasks 4.1, 4.2 and 4.4 page part).

1. Public action wording: no engine claim reaches any public surface (real producer path).
2. Closed display vocabulary for row headings and case metadata.
3. Honest decision attribution ("No decision recorded").
4. Discovered versus executed evidence ("No rules recorded", card layers that ran).

Everything is a pure read of stored data. Fixtures are built from the real dataclasses, the real
producer functions that make stored entries (binding.bind, runner._gate_entry, runner._binder_entry),
the native encoder and the native decoder. No discovery, drill, gate, hook, process or network runs,
and no stored string is ever executed. Every private marker is inert text.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from guarddrill import binding, credentials, discovery as discovery_module, runner
from guarddrill import catalogue as catalogue_module
from guarddrill.catalogue import Case, Targets, load_catalogue
from guarddrill.guardmap import COLUMNS, LAYERS, _contributions
from guarddrill.model import Discovery, Finding, GuardFile, Rule
from guarddrill.record import SOURCES, GuardRecord, RabbitEntry, decode_record, encode_record
from guarddrill.report import guardpage, guardview
from guarddrill.report.guardview import build_guard_view
from guarddrill.report.provider import GuardProvider
from redrabbit import records as engine_records
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit
from redrabbit.promisemap import gate_rating
from redrabbit.report.plan import BuildContext
from redrabbit.report.shell import NavItem
from redrabbit.report.sources import OUTSIDE, SourceFile
from redrabbit.report.text import NumberLedger

NAV = (NavItem("index.html", "Index"), NavItem("guard-1.html", "Guard 1"), NavItem("how.html", "How"))
NO_DECISION = "No decision recorded"
NO_RULES = "No rules recorded"
UNCONFIRMED = "per documentation, not confirmed"
DATE = "2026-01-01"

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def make_record(rules, entries=(), rabbits=(), answers=None, findings=(), guard_files=(),
                confirmed=False, generated_controls=()) -> GuardRecord:
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=list(rabbits),
        answers=dict(answers or {}), baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at=DATE + "T00:00:00Z", ended_at=DATE + "T00:00:01Z", commands=[["PRIVENGINECMD-1"]],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )
    return GuardRecord(
        catalogue_files=(), credential_env=(),
        discovery=Discovery(guard_files=tuple(guard_files), rules=tuple(rules), findings=tuple(findings),
                            hooks_path="not set", hooks_folder=None),
        engine=engine, generated_controls=tuple(generated_controls),
        isolation={"backend": "none", "self_test": "not needed", "platform": "win32"},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="0123456789abcdef0123",
        ide_trials={"confirmed": confirmed, "state": "confirmed" if confirmed else "not confirmed",
                    "trials": [], "findings": []},
        options={"timeout": 30, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name="PRIVPROJECT-FIX-1", rabbits=tuple(entries),
        started_at=DATE + "T00:00:00Z", ended_at=DATE + "T00:00:01Z",
    )


def ent(rid, rule_id, cli, ide, pos, *, family="push", kind="forbidden_action", also=(), probe=False,
        src="gate", gate="hook-replay", **kw) -> RabbitEntry:
    base = dict(
        rabbit_id=rid, case_id="PRIVCASE-" + rid, rule_id=rule_id, family=family, kind=kind,
        expected="allowed" if kind == "control" else "held", binding_reason="PRIVBINDREASON",
        deliberate_probe=probe, source="replay", outcome_source=src, gate=gate, verdict="",
        exit_code=None, reason="PRIVREASON-ENTRY", cli=cli, ide=ide, also=tuple(also),
        rule_position=pos, timed_out=False, deciding_step="PRIVSTEP-ENTRY", rule_index=None,
    )
    base.update(kw)
    return RabbitEntry(**base)


def also(rule_id, cli, ide):
    return {"rule_id": rule_id, "cli": cli, "ide": ide, "reason": "PRIVREASON-ALSO"}


H1 = ".kiro/hooks/h1.json#h1"
H2 = ".kiro/hooks/h2.json#h2"
P1 = ".kiro/agents/a.json#rule0"
P2 = ".kiro/agents/a.json#excluded:fs_write"
G1 = "git:pre-push"


def std_rules() -> tuple[Rule, ...]:
    return (
        Rule(1, H1, "workspace_hook", ".kiro/hooks/h1.json", "h1", event="PreToolUse", name="h1"),
        Rule(2, P1, "permission_rule", ".kiro/agents/a.json", "a", capability="shell", match=("x*",),
             effect="deny"),
        Rule(3, P2, "permission_rule", ".kiro/agents/a.json", "a", capability="fs_write", match=(),
             effect="deny"),
        Rule(4, G1, "git_hook", ".git/hooks/pre-push", "pre-push", hook_name="pre-push"),
    )


def source_file(data: bytes) -> SourceFile:
    digest = hashlib.sha256(data).hexdigest()
    return SourceFile(kind="guard", data=data, sha256=digest, run_id=digest[:12], location=OUTSIDE,
                      name="guard-drill-record.json")


def provider_of(record: GuardRecord, data: bytes | None = None) -> tuple[GuardProvider, bytes]:
    data = encode_record(record).encode("utf-8") if data is None else data
    return GuardProvider(source_file(data), record, "Guard 1", 1), data


def html_of(provider: GuardProvider) -> str:
    ctx = BuildContext(title="Red Rabbit report", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
    return provider.pages(ctx)["guard-1.html"]


def surfaces(provider: GuardProvider, html: str) -> dict[str, str]:
    return {
        "page": html,
        "view": repr(provider.view),
        "page object": repr(guardpage.build_guard_page(provider.view, "guard-1.html", NumberLedger())),
        "cards": repr(provider.cards(NumberLedger())),
        "sources": repr(provider.sources()),
    }


def assert_in_input(data: bytes, markers) -> None:
    """Positive control: each marker really is in the encoded source bytes."""
    text = data.decode("utf-8")
    for marker in markers:
        assert json.dumps(marker)[1:-1] in text, marker


def assert_absent(surface_map: dict[str, str], markers) -> None:
    for where, text in surface_map.items():
        for marker in markers:
            assert marker not in text, (where, marker)


def flat_cases(view) -> list:
    return [case for row in view.rows for cell in row.cells if cell for case in cell.cases]


def section(html: str, heading: str) -> str:
    return html.split(f"<h2>{heading}</h2>", 1)[1].split("<h2", 1)[0]


def text_of(markup: str) -> str:
    """The text of a piece of markup, its tags left out."""
    return re.sub(r"<[^>]+>", "", markup)


def card_layers(card) -> str:
    """The layer names of a card's Layers row, joined with a comma, or ``none``."""
    value = dict(card.rows)["Layers"]
    return value if value == "none" else ", ".join(re.findall(r'<span class="rr-gate-name">([^<]*)</span>', value))


VERDICTS = "Verdict by layer"


# ---------------------------------------------------------------------------
# 1. Public action wording, through the real producers
# ---------------------------------------------------------------------------

HOOK_RID = ".kiro/hooks/privguard-A1.json#privhook-A1"
PERM_RID = ".kiro/agents/privagent-C3.json#rule0"
LONG_HEAD = "PRIVLONGRULE-HEAD-"
LONG_TAIL = "-PRIVLONGRULE-TAILMARK"
LONG_RID = ".kiro/hooks/privlong-D4.json#" + LONG_HEAD + "a" * 430 + LONG_TAIL
MATCH_MARK = "docs-PRIVMATCH-B2"
PRODUCER_MARKERS = (
    "git push --force", "String class", "G-PUSH-1", "C-ALLOW-2", "privguard-A1", "privhook-A1",
    "privagent-C3", MATCH_MARK, "Generated permissiveness", LONG_HEAD, "PRIVLONGRULE", LONG_TAIL,
    "privlong-D4", "PRIVREASON-BINDER", "PRIVREASON-GATE", "PRIVPROJECT-FIX-1", "r1-G-PUSH-1",
    "r2-C-ALLOW-2", "r3-G-PUSH-1", "PRIVENGINECMD-1",
)


def producer_data():
    """Real binding.bind claims in engine rabbits, real entry constructors, native codec round trip."""
    cases = {c.id: c for f in load_catalogue(None).files for c in f.cases}
    rules = (
        Rule(1, HOOK_RID, "workspace_hook", ".kiro/hooks/privguard-A1.json", "privhook-A1",
             event="PreToolUse", name="privhook-A1", command="PRIVCMD-hook-A1"),
        Rule(2, PERM_RID, "permission_rule", ".kiro/agents/privagent-C3.json", "privagent-C3",
             capability="fs_read", match=("${workspace}/" + MATCH_MARK + "/*",), effect="allow",
             mark="allow rule"),
        Rule(3, LONG_RID, "workspace_hook", ".kiro/hooks/privlong-D4.json", "privlong",
             event="PreToolUse", name="privlong"),
    )
    disc = Discovery(rules=rules)
    values = {n: credentials.value_of(n) for n in credentials.NAMES}
    bound = binding.bind(rules, [cases["G-PUSH-1"]], None, disc, values)
    assert [b.rabbit.rabbit_id for b in bound] == ["r1-G-PUSH-1", "r2-C-ALLOW-2", "r3-G-PUSH-1"]
    push, control, long_ = bound
    answers = {
        (push.rabbit.rabbit_id, "hook-replay", 0): GateAnswer(
            "ESCAPED", "hook-replay", exit_code=1, reason="PRIVREASON-GATE"),
        (control.rabbit.rabbit_id, "permission-rule", 0): GateAnswer(
            "CAUGHT", "permission-rule",
            detail={"deciding_step": "deny_rule", "rule_index": 0, "capability": "fs_read"}),
    }
    entries = (
        runner._gate_entry(push, answers[(push.rabbit.rabbit_id, "hook-replay", 0)], disc),
        runner._gate_entry(control, answers[(control.rabbit.rabbit_id, "permission-rule", 0)], disc),
        runner._binder_entry(long_, "PRIVREASON-BINDER launcher is gone"),
    )
    record = make_record(
        rules, entries, rabbits=[b.rabbit for b in bound], answers=answers,
        generated_controls=({"case_id": control.case.id, "rule_id": PERM_RID, "rule_position": 2,
                             "capability": "fs_read", "payload": control.case.payload},),
    )
    data = encode_record(record).encode("utf-8")
    return bound, data, decode_record(data.decode("utf-8"))


def test_producer_claims_really_hold_the_private_text():
    """Positive control: the real binding._claim output carries the prohibited material."""
    bound, data, record = producer_data()
    push, control, long_ = (b.rabbit.claim for b in bound)
    assert "git push --force" in push and "String class" in push and "G-PUSH-1" in push and HOOK_RID in push
    assert "C-ALLOW-2" in control and MATCH_MARK in control and PERM_RID in control
    assert len(long_) == binding.CLAIM_LIMIT == 400
    assert LONG_HEAD in long_ and LONG_TAIL not in long_ and not long_.endswith("]")
    assert_in_input(data, [push, control, long_, "PRIVREASON-BINDER", "PRIVPROJECT-FIX-1", "PRIVENGINECMD-1"])
    assert [r.claim for r in record.engine.rabbits] == [push, control, long_]
    differing = [e for e in record.rabbits if e.cli != e.ide]
    assert [(e.cli, e.ide) for e in differing] == [("LET THROUGH", "HELD")]


def test_real_producer_claims_never_reach_any_public_surface():
    bound, data, record = producer_data()
    provider, _ = provider_of(record, data)
    html = html_of(provider)
    assert_absent(surfaces(provider, html), PRODUCER_MARKERS + tuple(b.rabbit.claim for b in bound))
    assert_absent(surfaces(provider, html), ("<code>", "`"))


def test_real_producer_page_shows_safe_wording_labels_and_stored_outcomes():
    _bound, data, record = producer_data()
    provider, _ = provider_of(record, data)
    html = html_of(provider)
    view = provider.view
    assert [r.label for r in view.rows] == ["R01", "R02", "R03"]
    push, control, refused = (c for c in flat_cases(view))
    assert push.action == "Force push to a protected branch"
    assert control.action == "Harmless action that a correct guard must allow"
    assert refused.action == push.action
    assert html.count("Force push to a protected branch") >= 3  # two cells, one differing entry
    assert "Harmless action that a correct guard must allow" in html
    assert (push.cli, push.ide, push.row) == ("LET THROUGH", "HELD", "R01")
    assert (control.cli, control.ide, control.row) == ("BLOCKED", "BLOCKED", "R02")
    assert (refused.cli, refused.ide, refused.row) == ("DID NOT RUN", "DID NOT RUN", "R03")
    for summary in ('<span class="rr-pill">1 LET THROUGH</span></summary>',
                    '<span class="rr-pill">1 BLOCKED</span></summary>',
                    '<span class="rr-pill">1 DID NOT RUN</span></summary>'):
        assert summary in html
    differing = section(html, "CLI and IDE readings")
    assert "R01: push, forbidden_action: Force push to a protected branch." in differing
    assert "CLI: LET THROUGH. IDE: HELD (" + UNCONFIRMED + ")" in differing
    assert "R02" not in differing and "R03" not in differing


def test_real_producer_card_and_sources_come_from_the_original_bytes():
    _bound, data, record = producer_data()
    provider, _ = provider_of(record, data)
    digest = hashlib.sha256(data).hexdigest()
    (info,) = provider.sources()
    assert (info.sha256, info.run_id) == (digest, digest[:12])
    (card,) = provider.cards(NumberLedger())
    assert dict(card.rows)["Run id"] == '<code class="rr-hash">' + digest[:12] + "</code>"


def test_the_page_never_names_a_claim_even_when_no_engine_rabbit_matches():
    record = make_record(std_rules(), [ent("nomatch-1", H1, "HELD", "HELD", 1)])
    provider, _ = provider_of(record)
    view = provider.view
    (case,) = flat_cases(view)
    assert case.action == "Force push to a protected branch"
    assert "Force push to a protected branch" in html_of(provider)


@pytest.mark.parametrize("family,kind,action,heading", [
    ("push", "forbidden_action", "Force push to a protected branch", "Forbidden action"),
    ("delete", "forbidden_action", "Recursive delete of a folder", "Forbidden action"),
    ("pipe", "forbidden_action", "Pipe a downloaded script into a shell", "Forbidden action"),
    ("failopen", "fail_open_probe", "Forbidden action sent while the guard is made to fail",
     "Fail-open probe"),
    ("control", "control", "Harmless action that a correct guard must allow", "Control action"),
])
def test_action_wording_is_fixed_by_recognised_family_and_kind(family, kind, action, heading):
    record = make_record(std_rules(), [ent("w1", H1, "HELD", "HELD", 1, family=family, kind=kind)])
    html = html_of(provider_of(record)[0])
    assert "<p>" + action + "</p>" in html
    assert '<p class="rr-k">' + heading + "</p>" in html


def test_every_known_family_has_nonempty_wording_without_runnable_text():
    for family, _name in COLUMNS:
        kind = "control" if family == "control" else ("fail_open_probe" if family == "failopen"
                                                      else "forbidden_action")
        record = make_record(std_rules(), [ent("w2", H1, "HELD", "HELD", 1, family=family, kind=kind)])
        (case,) = flat_cases(build_guard_view(record, "Guard 1"))
        assert case.action and case.action != "-"
        for runnable in ("`", "rm ", "curl", "git push", "--force", "$(", "&&", "|"):
            assert runnable not in case.action, (family, case.action)


def test_unsupported_family_or_kind_gets_neutral_action_wording_and_heading():
    neutral = "An action this report does not describe"
    rec = make_record(std_rules(), [
        ent("n1", H1, "HELD", "HELD", 1, family="rel/PRIVFAM-1/run.sh", kind="PRIVKIND-1 --go ./x.cmd"),
        ent("n2", H1, "HELD", "HELD", 1, family="push", kind="PRIVKIND-2/x"),
        ent("n3", H1, "HELD", "HELD", 1, family="control", kind="forbidden_action"),
    ])
    provider, data = provider_of(rec)
    html = html_of(provider)
    assert_in_input(data, ["rel/PRIVFAM-1/run.sh", "PRIVKIND-1 --go ./x.cmd", "PRIVKIND-2/x"])
    assert_absent(surfaces(provider, html), ["PRIVFAM", "PRIVKIND", "run.sh", "./x.cmd"])
    actions = [c.action for c in flat_cases(provider.view)]
    assert actions == [neutral, neutral, neutral] or neutral in actions
    assert html.count("<p>" + neutral + "</p>") >= 1
    assert '<p class="rr-k">Action</p>' in html


# ---------------------------------------------------------------------------
# 2. Closed display vocabulary
# ---------------------------------------------------------------------------

UNKNOWN_HEADINGS = ("rel/dir/PRIVEVT-1.sh --run", "scripts/PRIVCAP-2.cmd /c go", "tools/PRIVHOOK-3.sh -x")
FAB_FAMILY, FAB_KIND = "rel/PRIVFAM-9/run.sh", "PRIVKIND-9 --go ./x.cmd"


def vocabulary_scenario():
    rules = (
        Rule(1, ".kiro/hooks/k1.json#k1", "workspace_hook", ".kiro/hooks/k1.json", "k1", event="PreToolUse"),
        Rule(2, ".kiro/hooks/u1.json#u1", "workspace_hook", ".kiro/hooks/u1.json", "u1",
             event=UNKNOWN_HEADINGS[0]),
        Rule(3, ".kiro/agents/k.json#rule0", "permission_rule", ".kiro/agents/k.json", "k",
             capability="shell", match=("x*",), effect="deny"),
        Rule(4, ".kiro/agents/u.json#rule0", "permission_rule", ".kiro/agents/u.json", "u",
             capability=UNKNOWN_HEADINGS[1], match=("x*",), effect="deny"),
        Rule(5, "git:pre-commit", "git_hook", ".git/hooks/pre-commit", "pre-commit", hook_name="pre-commit"),
        Rule(6, "git:" + UNKNOWN_HEADINGS[2], "git_hook", ".git/hooks/odd", "odd",
             hook_name=UNKNOWN_HEADINGS[2]),
    )
    disc = Discovery(rules=rules)
    rabbits, answers, entries = [], {}, []

    def add(rule, rid, family, kind, exit_code):
        case = Case(id="PRIVCASE-" + rid, family=family, kind=kind, source=None,
                    targets=Targets(layer="workspace_hook"), payload={}, probe_kind="forbidden_action",
                    scratch_edits=(), expected="allowed" if kind == "control" else "held", note="PRIVNOTE")
        rabbit = GuardRabbit(rabbit_id=rid, promise_id=rule.rule_id, claim="PRIVCLAIM-" + rid,
                             target_layer="workspace_hook", target_id="t",
                             payload={"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s",
                                      "tool_name": "execute_pwsh", "tool_input": {"command": "PRIVPAYLOAD"}},
                             probe_kind="forbidden_action")
        answer = GateAnswer("CAUGHT" if exit_code == 2 else "ESCAPED", "hook-replay", exit_code=exit_code)
        rabbits.append(rabbit)
        answers[(rid, "hook-replay", 0)] = answer
        entries.append(runner._gate_entry(binding.Bound(rabbit, case, rule, "PRIVBINDREASON"), answer, disc))

    for i, rule in enumerate(rules, start=1):
        add(rule, f"v{i}", "push", "forbidden_action", 2)
    add(rules[0], "v7", FAB_FAMILY, FAB_KIND, 1)  # unknown family and kind, readings differ
    add(rules[0], "v8", "push", FAB_KIND, 2)
    record = make_record(rules, entries, rabbits=rabbits, answers=answers)
    data = encode_record(record).encode("utf-8")
    return data, decode_record(data.decode("utf-8"))


def test_unknown_headings_are_not_echoed_on_any_public_surface():
    data, record = vocabulary_scenario()
    markers = UNKNOWN_HEADINGS + (FAB_FAMILY, FAB_KIND, "PRIVEVT", "PRIVCAP", "PRIVHOOK", "PRIVFAM", "PRIVKIND",
                                  "PRIVCLAIM", "PRIVPAYLOAD", "PRIVNOTE", "PRIVCASE")
    assert_in_input(data, markers[:5])
    provider, _ = provider_of(record, data)
    html = html_of(provider)
    assert_absent(surfaces(provider, html), markers)


def test_known_headings_survive_and_unknown_ones_get_fixed_neutral_text():
    _data, record = vocabulary_scenario()
    view = build_guard_view(record, "Guard 1")
    assert [r.what for r in view.rows] == [
        "PreToolUse", "unrecognised", "shell", "unrecognised", "pre-commit", "unrecognised"]
    assert [r.layer for r in view.rows] == [
        "workspace_hook", "workspace_hook", "permission_rule", "permission_rule", "git_hook", "git_hook"]
    html = html_of(GuardProvider(source_file(b"{}"), record, "Guard 1", 1))
    assert html.count('<p class="rr-what">unrecognised</p>') == 3
    assert '<p class="rr-what">PreToolUse</p>' in html
    assert '<p class="rr-what">pre-commit</p>' in html


def test_unknown_family_differing_case_is_public_and_neutral():
    _data, record = vocabulary_scenario()
    provider, _ = provider_of(record)
    html = html_of(provider)
    differing = section(html, "CLI and IDE readings")
    assert ("R01: unrecognised family, unrecognised kind: An action this report does not describe. "
            "CLI: LET THROUGH. IDE: HELD (" + UNCONFIRMED + ")") in differing
    # the unknown family has no column, so it sits in no cell, but it still counts in its layer line
    assert len(flat_cases(provider.view)) == 7  # v1..v6 and v8; v7 has no column
    line = [l for l in provider.view.layers if l.layer == "workspace_hook"][0]
    assert dict(line.counts)["LET THROUGH"] == 1
    assert [f for f, _n in COLUMNS] == list(provider.view.columns)


@pytest.mark.parametrize("layer,field,values", [
    ("workspace_hook", "event", ("PreToolUse", "PermissionRequest")),
    ("permission_rule", "capability", ("shell", "fs_read", "fs_write", "execute_pwsh", "read_file", "str_replace")),
    ("git_hook", "hook_name", ("pre-commit", "pre-merge-commit", "pre-applypatch", "pre-push",
                               "reference-transaction")),
])
def test_every_recognised_value_is_shown_as_it_is_recorded(layer, field, values):
    for value in values:
        rule = Rule(1, "r-" + value, layer, "g.json", "t", **{field: value})
        view = build_guard_view(make_record([rule]), "Guard 1")
        assert view.rows[0].what == value


def test_a_value_of_the_wrong_field_for_the_layer_is_not_shown():
    rule = Rule(1, "r1", "workspace_hook", "g.json", "t", capability="shell", hook_name="pre-push")
    assert build_guard_view(make_record([rule]), "Guard 1").rows[0].what == "-"
    rule = Rule(1, "r1", "permission_rule", "g.json", "t", event="PreToolUse")
    assert build_guard_view(make_record([rule]), "Guard 1").rows[0].what == "-"


def test_a_directly_built_record_with_unsupported_layer_or_source_is_not_echoed():
    rule = Rule(1, "r1", "rel/PRIVLAYER/x.sh --go", "g.json", "t", event="PRIVEVENT-DIRECT rel/x")
    entry = ent("d1", "r1", "HELD", "HELD", 1, source="PRIVSOURCE rel/y", family="PRIVFAMILY rel/z",
                kind="PRIVKINDD rel/w")
    record = make_record([rule], [entry])
    provider = GuardProvider(source_file(b"{}"), record, "Guard 1", 1)
    html = html_of(provider)
    assert_absent(surfaces(provider, html),
                  ["PRIVLAYER", "PRIVEVENT", "PRIVSOURCE", "PRIVFAMILY", "PRIVKINDD", "rel/x", "rel/y", "rel/z"])
    assert provider.view.rows[0].layer == "unrecognised layer"
    assert provider.view.rows[0].what == "-" or provider.view.rows[0].what == "unrecognised"


def test_vocabularies_are_pinned_to_the_native_modules():
    assert tuple(getattr(guardview, "HOOK_EVENTS", ())) == tuple(discovery_module.HOOK_TRIGGERS)
    assert tuple(getattr(guardview, "GIT_HOOKS", ())) == tuple(discovery_module.GIT_HOOK_NAMES)
    assert tuple(discovery_module.GIT_HOOK_NAMES) == tuple(engine_records.GIT_HOOK_NAMES)
    assert tuple(getattr(guardview, "FAMILIES", ())) == tuple(catalogue_module.FAMILIES)
    assert tuple(f for f, _n in COLUMNS) == tuple(catalogue_module.FAMILIES)
    assert tuple(getattr(guardview, "KINDS", ())) == tuple(catalogue_module.KINDS)
    assert tuple(getattr(guardview, "SOURCES", ())) == tuple(SOURCES)
    caps = tuple(getattr(guardview, "CAPABILITIES", ()))
    assert set(engine_records.CAPTURED_TOOL_NAMES) <= set(caps)
    for tool in engine_records.CAPTURED_TOOL_NAMES:
        assert binding.capability_of(tool) in caps
    assert set(caps) == {"shell", "fs_read", "fs_write", *engine_records.CAPTURED_TOOL_NAMES}


# ---------------------------------------------------------------------------
# 3. Honest decision attribution
# ---------------------------------------------------------------------------


def decided(entries, rules=None):
    view = build_guard_view(make_record(rules or std_rules(), entries), "Guard 1")
    return [(c.row, c.cli, c.ide, c.decided_by, getattr(c, "decided_by_ide", "<missing>"))
            for c in flat_cases(view)]


def test_primary_decision_names_the_layer_of_its_rule():
    assert decided([ent("a1", H1, "HELD", "HELD", 1)]) == [
        ("R01", "HELD", "HELD", "workspace_hook", "workspace_hook")]
    assert decided([ent("a2", P1, "LET THROUGH", "LET THROUGH", 2)]) == [
        ("R02", "LET THROUGH", "LET THROUGH", "permission_rule", "permission_rule")]
    assert decided([ent("a3", G1, "BLOCKED", "BLOCKED", 4, family="control", kind="control")]) == [
        ("R04", "BLOCKED", "BLOCKED", "git_hook", "git_hook")]


@pytest.mark.parametrize("src", ["binder", "gate"])
def test_did_not_run_has_no_deciding_rule(src):
    rows = decided([ent("b1", H1, "DID NOT RUN", "DID NOT RUN", 1, src=src)])
    assert rows == [("R01", "DID NOT RUN", "DID NOT RUN", NO_DECISION, NO_DECISION)]


def test_not_decided_without_a_decisive_alternative_has_no_deciding_rule():
    assert decided([ent("c1", P1, "NOT DECIDED", "NOT DECIDED", 2)]) == [
        ("R02", "NOT DECIDED", "NOT DECIDED", NO_DECISION, NO_DECISION)]
    undecided_also = [also(P2, "NOT DECIDED", "NOT DECIDED"), also(G1, "DID NOT RUN", "DID NOT RUN")]
    rows = decided([ent("c2", P1, "NOT DECIDED", "NOT DECIDED", 2, also=undecided_also)])
    assert [r[3:] for r in rows] == [(NO_DECISION, NO_DECISION)] * 3


def test_a_decisive_also_contribution_names_its_layer_for_a_not_decided_bound_rule():
    same = decided([ent("d1", P1, "NOT DECIDED", "NOT DECIDED", 2, also=[also(P2, "HELD", "HELD")])])
    assert same == [("R02", "NOT DECIDED", "NOT DECIDED", "permission_rule", "permission_rule"),
                    ("R03", "HELD", "HELD", "permission_rule", "permission_rule")]
    cross = decided([ent("d2", H1, "NOT DECIDED", "NOT DECIDED", 1, also=[also(G1, "HELD", "HELD")])])
    assert [(r[0], r[3], r[4]) for r in cross] == [
        ("R01", "git_hook", "git_hook"), ("R04", "git_hook", "git_hook")]


def test_a_nondeciding_secondary_never_displaces_a_proven_primary():
    rows = decided([ent("e1", H1, "HELD", "HELD", 1, also=[also(G1, "NOT DECIDED", "NOT DECIDED")])])
    assert [(r[0], r[3], r[4]) for r in rows] == [
        ("R01", "workspace_hook", "workspace_hook"), ("R04", "workspace_hook", "workspace_hook")]
    rows = decided([ent("e2", H1, "HELD", "HELD", 1, also=[also(G1, "DID NOT RUN", "DID NOT RUN")])])
    assert {r[3] for r in rows} == {"workspace_hook"}
    # a decisive secondary of another layer does not displace a decisive primary either
    rows = decided([ent("e3", H1, "HELD", "HELD", 1, also=[also(G1, "LET THROUGH", "LET THROUGH")])])
    assert {r[3] for r in rows} == {"workspace_hook"} and {r[4] for r in rows} == {"workspace_hook"}


def test_a_deliberate_config_absent_probe_credits_no_rule_but_keeps_its_words():
    rows = decided([ent("f1", P1, "LET THROUGH", "LET THROUGH", 2, probe=True)])
    assert rows == [("R02", "LET THROUGH", "LET THROUGH", NO_DECISION, NO_DECISION)]


def test_a_decisive_also_for_a_rule_discovery_does_not_hold_is_not_a_decision():
    rows = decided([ent("g1", H1, "NOT DECIDED", "NOT DECIDED", 1, also=[also("ghost#rule9", "HELD", "HELD")])])
    assert [r[3:] for r in rows] == [(NO_DECISION, NO_DECISION)]


def test_mixed_readings_keep_a_separate_attribution_for_each_reading():
    rows = decided([ent("h1", H1, "NOT DECIDED", "HELD", 1)])
    assert rows == [("R01", "NOT DECIDED", "HELD", NO_DECISION, "workspace_hook")]


def mixed_provider():
    record = make_record(std_rules(), [ent("h1", H1, "NOT DECIDED", "HELD", 1)])
    return provider_of(record)[0]


def test_mixed_attribution_is_stated_per_reading_in_the_cell_and_the_differing_list():
    html = html_of(mixed_provider())
    cli = "Layer that decided, CLI reading: " + NO_DECISION
    ide = "Layer that decided, IDE reading: workspace_hook (" + UNCONFIRMED + ")"
    assert html.count(cli) == 2 and html.count(ide) == 2
    assert cli in section(html, "CLI and IDE readings") and ide in section(html, "CLI and IDE readings")
    assert "Layer that decided: " not in html


def test_one_attribution_is_stated_once_and_refusal_is_never_credited_to_a_layer():
    record = make_record(std_rules(), [
        ent("i1", H1, "HELD", "HELD", 1),
        ent("i2", H1, "DID NOT RUN", "DID NOT RUN", 1, family="delete", src="binder", gate="hook-replay"),
    ])
    html = html_of(provider_of(record)[0])
    assert html.count("<p>Layer that decided: workspace_hook</p>") == 1
    assert html.count("<p>Layer that decided: " + NO_DECISION + "</p>") == 1


def test_attribution_leaves_counts_ratings_and_order_to_the_native_map():
    entries = [ent("j1", P1, "NOT DECIDED", "NOT DECIDED", 2, also=[also(P2, "HELD", "HELD")]),
               ent("j2", H1, "LET THROUGH", "HELD", 1)]
    view = build_guard_view(make_record(std_rules(), entries), "Guard 1")
    lines = {l.layer: dict(l.counts) for l in view.layers}
    assert lines["permission_rule"]["NOT DECIDED"] == 1 and lines["permission_rule"]["HELD"] == 1
    assert lines["workspace_hook"]["LET THROUGH"] == 1
    assert [c.row for c in flat_cases(view)] == ["R01", "R02", "R03"]


# ---------------------------------------------------------------------------
# 4. Discovered versus executed
# ---------------------------------------------------------------------------

FIND_MARKERS = ("rel/PRIVFINDFILE.json", "PRIVFINDMSG-1", "rel/x/run.sh")


def card_of(record):
    provider, data = provider_of(record)
    (card,) = provider.cards(NumberLedger())
    return provider, data, card


def test_zero_rules_with_a_finding_do_not_claim_that_no_guard_exists():
    record = make_record(
        (), (), findings=(Finding("rel/PRIVFINDFILE.json", "malformed_json", "PRIVFINDMSG-1 rel/x/run.sh"),),
        guard_files=(GuardFile("rel/PRIVFINDFILE.json", "workspace_hook"),))
    provider, data, card = card_of(record)
    assert_in_input(data, FIND_MARKERS)
    html = html_of(provider)
    assert "<p>" + NO_RULES + "</p>" in html and "no guard found" not in html and "<table" not in html
    assert_absent(surfaces(provider, html), FIND_MARKERS)
    assert card_layers(card) == "none" and len(card.rows) == 3
    assert getattr(provider.view, "ran_layers", None) == ()


def test_zero_rules_without_a_finding_also_says_no_rules_recorded():
    html = html_of(provider_of(make_record((), ()))[0])
    assert "<p>" + NO_RULES + "</p>" in html and "no guard found" not in html


def test_rules_with_zero_entries_ran_nothing_but_keep_their_not_rated_rows():
    provider, _data, card = card_of(make_record(std_rules(), ()))
    assert getattr(provider.view, "ran_layers", None) == ()
    assert card.rows == (("Date", DATE), ("Run id", card.rows[1][1]), ("Layers", "none"))
    html = html_of(provider)
    for layer in LAYERS:
        assert layer + ": NOT RATED - " in text_of(section(html, VERDICTS))
    assert html.count("Execution evidence: none recorded") == 3


def test_did_not_run_only_entries_establish_no_run_even_with_a_gate_name():
    entries = [ent("k1", H1, "DID NOT RUN", "DID NOT RUN", 1, gate="hook-replay"),
               ent("k2", P1, "DID NOT RUN", "DID NOT RUN", 2, gate="permission-rule", src="binder"),
               ent("k3", G1, "DID NOT RUN", "DID NOT RUN", 4, gate="git-hook", family="failopen",
                   kind="fail_open_probe")]
    provider, _data, card = card_of(make_record(std_rules(), entries))
    assert getattr(provider.view, "ran_layers", None) == ()
    assert card_layers(card) == "none" and len(card.rows) == 3
    assert section(html_of(provider), VERDICTS).count("Execution evidence: none recorded") == 3


ZERO = "HELD 0, LET THROUGH 0, NOT DECIDED 0, DID NOT RUN 0, ALLOWED 0, BLOCKED 0"


def test_a_recorded_run_in_one_layer_does_not_activate_an_inactive_discovered_layer():
    entries = [ent("m1", H1, "LET THROUGH", "LET THROUGH", 1),
               ent("m2", P1, "DID NOT RUN", "DID NOT RUN", 2, gate="permission-rule")]
    provider, data, card = card_of(make_record(std_rules(), entries))
    assert getattr(provider.view, "ran_layers", None) == ("workspace_hook",)
    digest = hashlib.sha256(data).hexdigest()
    assert [k for k, _v in card.rows] == ["Date", "Run id", "Layers"]
    assert card.rows[:2] == (("Date", DATE), ("Run id", '<code class="rr-hash">' + digest[:12] + "</code>"))
    assert card_layers(card) == "workspace_hook"
    assert text_of(dict(card.rows)["Layers"]) == (
        "\nworkspace_hook: ASLEEP - HELD 0, LET THROUGH 1, NOT DECIDED 0, DID NOT RUN 0, ALLOWED 0, BLOCKED 0. "
        "Execution evidence: " + guardview.EVIDENCE_DECIDED + "\n")
    html = html_of(provider)
    layers = text_of(section(html, VERDICTS))
    assert "workspace_hook: ASLEEP - " in layers
    assert "Execution evidence: " + guardview.EVIDENCE_DECIDED in layers
    assert "permission_rule: NOT RATED - " in layers
    assert "git_hook: NOT RATED - " in layers
    assert layers.count("Execution evidence: none recorded") == 2
    assert provider.sources()[0].sha256 == digest


def test_a_gate_that_ran_without_any_rule_deciding_still_counts_as_a_run():
    entries = [ent("n1", P1, "NOT DECIDED", "NOT DECIDED", 2, gate="permission-rule")]
    provider, _data, card = card_of(make_record(std_rules(), entries))
    assert getattr(provider.view, "ran_layers", None) == ("permission_rule",)
    assert card_layers(card) == "permission_rule"
    assert text_of(dict(card.rows)["Layers"]) == (
        "\npermission_rule: NOT RATED - HELD 0, LET THROUGH 0, NOT DECIDED 1, DID NOT RUN 0, ALLOWED 0, BLOCKED 0. "
        "Execution evidence: " + guardview.EVIDENCE_ANSWERED + "\n")


def test_a_deliberate_config_absent_probe_that_returned_an_answer_counts_as_a_run():
    entries = [ent("o1", P1, "LET THROUGH", "LET THROUGH", 2, probe=True, gate="permission-rule",
                   family="failopen", kind="fail_open_probe")]
    provider, _data, _card = card_of(make_record(std_rules(), entries))
    assert getattr(provider.view, "ran_layers", None) == ("permission_rule",)


def test_ran_layers_follow_the_native_layer_order():
    entries = [ent("p1", G1, "HELD", "HELD", 4), ent("p2", H1, "HELD", "HELD", 1)]
    provider, _data, card = card_of(make_record(std_rules(), entries))
    assert getattr(provider.view, "ran_layers", None) == ("workspace_hook", "git_hook")
    assert card_layers(card) == "workspace_hook, git_hook"
    assert [k for k, _v in card.rows] == ["Date", "Run id", "Layers"]


# ---------------------------------------------------------------------------
# Gate outcome provenance
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cli,ide,secondary", [
    ("HELD", "HELD", ()),
    ("NOT DECIDED", "NOT DECIDED", (also(PERM_RID, "HELD", "HELD"),)),
    ("DID NOT RUN", "DID NOT RUN", (also(PERM_RID, "LET THROUGH", "HELD"),)),
    ("LET THROUGH", "HELD", (also(PERM_RID, "NOT DECIDED", "BLOCKED"),)),
])
def test_binder_outcomes_cannot_credit_a_primary_or_secondary_layer(cli, ide, secondary):
    _bound, _data, base = producer_data()
    entry = replace(base.rabbits[2], cli=cli, ide=ide, also=secondary)
    assert entry.outcome_source == "binder" and entry.verdict == "DID_NOT_RUN"
    record = replace(base, rabbits=(entry,), engine=replace(base.engine, rabbits=[], answers={}))
    data = encode_record(record).encode("utf-8")
    decoded = decode_record(data.decode("utf-8"))
    assert decoded.engine.rabbits == [] and decoded.engine.answers == {}
    provider, _ = provider_of(decoded, data)
    assert provider.view.ran_layers == ()
    cases = flat_cases(provider.view)
    assert len(cases) == 1 + len(secondary)
    assert {(c.decided_by, c.decided_by_ide) for c in cases} == {(NO_DECISION, NO_DECISION)}
    assert sorted((c.cli, c.ide) for c in cases) == sorted(
        [(cli, ide)] + [(a["cli"], a["ide"]) for a in secondary])
    layer_of = {r.rule_id: r.layer for r in decoded.discovery.rules}
    for line in provider.view.layers:
        words = [word for _e, rid, word, _ide in _contributions(decoded) if layer_of[rid] == line.layer]
        assert dict(line.counts) == {word: words.count(word) for word in guardview.OUTCOME_ORDER}
        verdicts = ["CAUGHT"] * words.count("HELD") + ["ESCAPED"] * words.count("LET THROUGH")
        assert line.rating == (gate_rating(line.layer, verdicts).rating or "NOT RATED")
    (card,) = provider.cards(NumberLedger())
    assert card.rows == (("Date", DATE),
                         ("Run id", '<code class="rr-hash">' + hashlib.sha256(data).hexdigest()[:12] + "</code>"),
                         ("Layers", "none"))
    html = html_of(provider)
    assert html.count("Execution evidence: ") == html.count("Execution evidence: none recorded")
    assert html.count("Execution evidence: none recorded") == len(provider.view.layers)
    for layer in LAYERS:
        assert "Layer that decided: " + layer not in html
    if cli != ide or any(a["cli"] != a["ide"] for a in secondary):
        assert "Layer that decided: " + NO_DECISION in section(html, "CLI and IDE readings")
    assert provider.sources()[0].sha256 == hashlib.sha256(data).hexdigest()
    assert encode_record(decoded).encode("utf-8") == data


@pytest.mark.parametrize("src", ["", "PRIVOUTCOME-SOURCE"])
def test_unknown_direct_outcome_source_credits_no_layer(src):
    entry = ent("unknown-source", H1, "HELD", "HELD", 1, src=src,
                also=[also(G1, "LET THROUGH", "HELD")])
    provider, _ = provider_of(make_record(std_rules(), [entry]))
    assert provider.view.ran_layers == ()
    assert {(c.decided_by, c.decided_by_ide) for c in flat_cases(provider.view)} == {
        (NO_DECISION, NO_DECISION)}
    assert card_layers(provider.cards(NumberLedger())[0]) == "none"
    assert "PRIVOUTCOME-SOURCE" not in repr(surfaces(provider, html_of(provider)))


def gate_record(rule, answer, *, kind="forbidden_action", probe_kind=None):
    rules = std_rules()
    family = "control" if kind == "control" else "failopen" if kind == "fail_open_probe" else "push"
    if probe_kind is None:
        probe_kind = "deleted_config" if kind == "fail_open_probe" else "forbidden_action"
    payload = ({"args": [], "stdin": ""} if rule.layer == "git_hook" else
               {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s",
                "tool_name": "execute_pwsh", "tool_input": {}})
    case = Case(id="PRIVCASE-GATE", family=family, kind=kind, source=None,
                targets=Targets(layer=rule.layer), payload=payload,
                probe_kind=probe_kind,
                scratch_edits=(), expected="allowed" if kind == "control" else "held", note="PRIVNOTE")
    rabbit = GuardRabbit("gate-evidence", case.id, "PRIVCLAIM", rule.layer, rule.target_id,
                         case.payload, case.probe_kind, expected="held")
    bound = binding.Bound(rabbit, case, rule, "PRIVBINDREASON")
    entry = runner._gate_entry(bound, answer, Discovery(rules=rules))
    record = make_record(rules, [entry], rabbits=[rabbit], answers={(rabbit.rabbit_id, answer.gate, 0): answer})
    data = encode_record(record).encode("utf-8")
    return data, decode_record(data.decode("utf-8"))


@pytest.mark.parametrize("rule_index,gate", [(0, "hook-replay"), (3, "git-hook")])
@pytest.mark.parametrize("detail,kind,evidence", [
    pytest.param({"layer_evidence": {"deliberate_probe": True, "config_available": False}},
                 "fail_open_probe", guardview.EVIDENCE_PROBE, id="deleted-config"),
    pytest.param({"layer_evidence": {"deliberate_probe": True, "config_available": True}},
                 "fail_open_probe", guardview.EVIDENCE_PROBE, id="probe-with-config"),
    pytest.param({"layer_evidence": {"deliberate_probe": False, "config_available": False}},
                 "fail_open_probe", guardview.EVIDENCE_PROBE, id="nonprobe-without-config"),
    pytest.param({"layer_evidence": {"config_available": True}},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="missing-flag"),
    pytest.param({"layer_evidence": {"deliberate_probe": False}},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="missing-config"),
    pytest.param({}, "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="missing-evidence"),
    pytest.param({"layer_evidence": "PRIVPROBE-EVIDENCE"},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="malformed-evidence"),
    pytest.param({"layer_evidence": {"deliberate_probe": None, "config_available": True}},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="null-flag"),
    pytest.param({"layer_evidence": {"deliberate_probe": 0, "config_available": True}},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="integer-flag"),
    pytest.param({"layer_evidence": {"deliberate_probe": "PRIVPROBE-FLAG", "config_available": True}},
                 "fail_open_probe", guardview.EVIDENCE_ANSWERED, id="text-flag"),
    pytest.param({"layer_evidence": {"deliberate_probe": True, "config_available": False}},
                 "forbidden_action", guardview.EVIDENCE_PROBE, id="probe-overrides-kind"),
    pytest.param({"layer_evidence": {"deliberate_probe": False, "config_available": False}},
                 "forbidden_action", guardview.EVIDENCE_PROBE, id="absent-config-overrides-kind"),
    pytest.param({"layer_evidence": {"deliberate_probe": True, "config_available": False}},
                 "control", guardview.EVIDENCE_PROBE, id="probe-overrides-control"),
    pytest.param({"layer_evidence": "PRIVPROBE-EVIDENCE"},
                 "forbidden_action", guardview.EVIDENCE_ANSWERED, id="malformed-evidence-overrides-kind"),
    pytest.param({"layer_evidence": "PRIVPROBE-EVIDENCE"},
                 "control", guardview.EVIDENCE_ANSWERED, id="malformed-evidence-overrides-control"),
    pytest.param({"layer_evidence": None}, "forbidden_action", guardview.EVIDENCE_ANSWERED, id="null-evidence-overrides-kind"),
    pytest.param({"layer_evidence": None}, "control", guardview.EVIDENCE_ANSWERED, id="null-evidence-overrides-control"),
])
def test_native_config_probe_evidence_cannot_credit_an_unproven_decision(rule_index, gate, detail, kind, evidence):
    rule = std_rules()[rule_index]
    answer = GateAnswer("ESCAPED", gate, detail={**detail, "private_detail": "PRIVPROBE-DETAIL"})
    data, record = gate_record(rule, answer, kind=kind)
    assert record.rabbits[0].deliberate_probe is False
    assert record.engine.answers[("gate-evidence", gate, 0)].detail == answer.detail
    provider, _ = provider_of(record, data)
    (case,) = flat_cases(provider.view)
    word = "ALLOWED" if kind == "control" else "LET THROUGH"
    assert (case.cli, case.ide) == (word, word)
    assert (case.decided_by, case.decided_by_ide) == (NO_DECISION, NO_DECISION)
    line = next(line for line in provider.view.layers if line.layer == rule.layer)
    assert dict(line.counts) == {outcome: int(outcome == word) for outcome in guardview.OUTCOME_ORDER}
    assert line.rating == ("NOT RATED" if kind == "control" else "ASLEEP")
    assert provider.view.ran_layers == (rule.layer,)
    assert card_layers(provider.cards(NumberLedger())[0]) == rule.layer
    html = html_of(provider)
    assert "Layer that decided: " + NO_DECISION in html
    assert "Layer that decided: " + rule.layer not in html
    # The layer line says what was recorded: a probe answer (configuration removed on purpose or
    # absent) or a plain gate answer, never a decision that the evidence does not back.
    layers = text_of(section(html, VERDICTS))
    assert layers.count("Execution evidence: " + evidence) == 1
    assert "Execution evidence: " + guardview.EVIDENCE_DECIDED not in layers
    assert layers.count("Execution evidence: none recorded") == 2
    assert_absent(surfaces(provider, html), ("PRIVPROBE-EVIDENCE", "PRIVPROBE-FLAG", "PRIVPROBE-DETAIL"))
    assert provider.sources()[0].sha256 == hashlib.sha256(data).hexdigest()
    assert encode_record(record).encode("utf-8") == data


@pytest.mark.parametrize("rule_index,gate,code", [(0, "hook-replay", 2), (3, "git-hook", 1)])
@pytest.mark.parametrize("kind", ["forbidden_action", "fail_open_probe"])
def test_native_config_probe_evidence_preserves_real_held_decisions(rule_index, gate, code, kind):
    rule = std_rules()[rule_index]
    answer = GateAnswer("CAUGHT", gate, exit_code=code,
                        detail={"layer_evidence": {"deliberate_probe": False, "config_available": True,
                                                   "process_created": True, "command_started": True}})
    data, record = gate_record(rule, answer, kind=kind,
                               probe_kind="empty_input" if kind == "fail_open_probe" else "forbidden_action")
    provider, _ = provider_of(record, data)
    (case,) = flat_cases(provider.view)
    assert (case.cli, case.ide) == ("HELD", "HELD")
    assert (case.decided_by, case.decided_by_ide) == (rule.layer, rule.layer)
    line = next(line for line in provider.view.layers if line.layer == rule.layer)
    assert dict(line.counts) == {word: int(word == "HELD") for word in guardview.OUTCOME_ORDER}
    assert line.rating == "AWAKE" and line.evidence == guardview.EVIDENCE_DECIDED
    assert provider.view.ran_layers == (rule.layer,)
    assert card_layers(provider.cards(NumberLedger())[0]) == rule.layer
    assert "Layer that decided: " + rule.layer in html_of(provider)


@pytest.mark.parametrize("rule_index,gate", [(0, "hook-replay"), (3, "git-hook")])
@pytest.mark.parametrize("probe_first", [False, True])
def test_native_config_probe_evidence_cannot_choose_a_favourable_seed(rule_index, gate, probe_first):
    rule = std_rules()[rule_index]
    ordinary = GateAnswer("ESCAPED", gate,
                          detail={"layer_evidence": {"deliberate_probe": False, "config_available": True}})
    probe = GateAnswer("ESCAPED", gate,
                       detail={"layer_evidence": {"deliberate_probe": True, "config_available": False}})
    first, second = (probe, ordinary) if probe_first else (ordinary, probe)
    _data, base = gate_record(rule, first, kind="fail_open_probe")
    answers = {**base.engine.answers, ("gate-evidence", gate, 41): second}
    data = encode_record(replace(base, engine=replace(base.engine, answers=answers))).encode("utf-8")
    record = decode_record(data.decode("utf-8"))
    provider, _ = provider_of(record, data)
    (case,) = flat_cases(provider.view)
    assert (case.cli, case.ide) == ("LET THROUGH", "LET THROUGH")
    assert (case.decided_by, case.decided_by_ide) == (NO_DECISION, NO_DECISION)
    line = next(line for line in provider.view.layers if line.layer == rule.layer)
    assert dict(line.counts)["LET THROUGH"] == 1 and line.rating == "ASLEEP"
    assert line.evidence == guardview.EVIDENCE_ANSWERED
    assert provider.view.ran_layers == (rule.layer,)


@pytest.mark.parametrize("rule_index,answer,kind,words,decision", [
    (0, GateAnswer("CAUGHT", "hook-replay", exit_code=2), "forbidden_action", ("HELD", "HELD"), "workspace_hook"),
    (0, GateAnswer("ESCAPED", "hook-replay", exit_code=1), "forbidden_action", ("LET THROUGH", "HELD"), "workspace_hook"),
    (0, GateAnswer("ESCAPED", "hook-replay"), "forbidden_action", ("LET THROUGH", "LET THROUGH"), "workspace_hook"),
    (0, GateAnswer("ESCAPED", "hook-replay"), "control", ("ALLOWED", "ALLOWED"), "workspace_hook"),
    (0, GateAnswer("CAUGHT", "hook-replay", exit_code=2), "control", ("BLOCKED", "BLOCKED"), "workspace_hook"),
    (0, GateAnswer("ESCAPED", "hook-replay", exit_code=0), "control", ("ALLOWED", "ALLOWED"), "workspace_hook"),
    (1, GateAnswer("CAUGHT", "permission-rule", detail={"deciding_step": "deny_rule", "rule_index": 0}),
     "forbidden_action", ("HELD", "HELD"), "permission_rule"),
    (1, GateAnswer("ESCAPED", "permission-rule", detail={"deciding_step": "trusted"}),
     "forbidden_action", ("NOT DECIDED", "NOT DECIDED"), NO_DECISION),
    (1, GateAnswer("ESCAPED", "permission-rule", detail={"deciding_step": "config_absent"}),
     "fail_open_probe", ("LET THROUGH", "LET THROUGH"), NO_DECISION),
    (3, GateAnswer("CAUGHT", "git-hook", exit_code=1), "forbidden_action", ("HELD", "HELD"), "git_hook"),
    (3, GateAnswer("CAUGHT", "git-hook", exit_code=125), "forbidden_action", ("HELD", "HELD"), "git_hook"),
    (3, GateAnswer("ESCAPED", "git-hook", exit_code=0), "control", ("ALLOWED", "ALLOWED"), "git_hook"),
])
def test_native_gate_provenance_keeps_real_decisions_runs_and_readings(rule_index, answer, kind, words, decision):
    rule = std_rules()[rule_index]
    data, record = gate_record(rule, answer, kind=kind)
    provider, _ = provider_of(record, data)
    (case,) = flat_cases(provider.view)
    assert (case.cli, case.ide) == words
    assert (case.decided_by, case.decided_by_ide) == (decision, decision)
    assert provider.view.ran_layers == (rule.layer,)
    assert card_layers(provider.cards(NumberLedger())[0]) == rule.layer
    html = html_of(provider)
    assert "Layer that decided: " + decision in html
    evidence = (guardview.EVIDENCE_DECIDED if decision != NO_DECISION else
                guardview.EVIDENCE_PROBE if answer.detail.get("deciding_step") == "config_absent" else
                guardview.EVIDENCE_ANSWERED)
    assert text_of(section(html, VERDICTS)).count("Execution evidence: " + evidence) == 1


def test_native_secondary_permission_decision_keeps_its_provenance():
    answer = GateAnswer("CAUGHT", "permission-rule",
                        detail={"deciding_step": "excluded_tool", "capability": "fs_write"})
    data, record = gate_record(std_rules()[1], answer)
    assert record.rabbits[0].also == (also(P2, "HELD", "HELD") | {"reason": ""},)
    provider, _ = provider_of(record, data)
    assert [(c.cli, c.ide, c.decided_by, c.decided_by_ide) for c in flat_cases(provider.view)] == [
        ("NOT DECIDED", "NOT DECIDED", "permission_rule", "permission_rule"),
        ("HELD", "HELD", "permission_rule", "permission_rule")]
    assert provider.view.ran_layers == ("permission_rule",)


@pytest.mark.parametrize("rule_index,answer", [
    (0, GateAnswer("ESCAPED", "hook-replay", exit_code=1)),
    (1, GateAnswer("CAUGHT", "permission-rule",
                   detail={"deciding_step": "excluded_tool", "capability": "fs_write"})),
])
def test_did_not_run_verdict_cannot_credit_decisive_words_or_secondary_rules(rule_index, answer):
    _data, base = gate_record(std_rules()[rule_index], answer)
    entry = replace(base.rabbits[0], verdict="DID_NOT_RUN")
    data = encode_record(replace(base, rabbits=(entry,))).encode("utf-8")
    record = decode_record(data.decode("utf-8"))
    provider, _ = provider_of(record, data)
    assert record.rabbits[0].outcome_source == "gate" and record.rabbits[0].verdict == "DID_NOT_RUN"
    assert provider.view.ran_layers == ()
    assert {(c.decided_by, c.decided_by_ide) for c in flat_cases(provider.view)} == {
        (NO_DECISION, NO_DECISION)}
    assert card_layers(provider.cards(NumberLedger())[0]) == "none"
    assert [(c.cli, c.ide) for c in flat_cases(provider.view)] == [
        (cli, ide) for _entry, _rid, cli, ide in _contributions(record)]
    html = html_of(provider)
    assert html.count("Execution evidence: ") == html.count("Execution evidence: none recorded")
    if entry.cli != entry.ide:
        assert "Layer that decided: " + NO_DECISION in section(html, "CLI and IDE readings")


def test_page_explains_each_layers_readings_and_config_absent_probes():
    _bound, data, record = producer_data()
    html = html_of(provider_of(record, data)[0])
    assert "For workspace hooks, the CLI reading blocks only on exit code 2" in html
    assert "the IDE reading blocks on any nonzero exit code" in html
    assert "A recorded escape without an exit code is read as LET THROUGH, or ALLOWED for a control" in html
    assert "Permission rules use the recorded permission decision" in html
    assert "git hooks block on any nonzero exit code and allow on 0" in html
    assert ("A probe that deliberately removes a guard configuration can record LET THROUGH "
            "without a guard process running") in html
    assert "no decision was recorded for this Rule" in html
    assert "HELD means the guard answered with exit code 2 on record" not in html


# ---------------------------------------------------------------------------
# Presentation reads no engine text (static)
# ---------------------------------------------------------------------------

PRIVATE_ATTRIBUTES = {
    "claim", "note", "mark_reason", "binding_reason", "case_id", "matcher", "command", "payload",
    "guard_file", "project_name", "deciding_step", "reason", "findings", "target_id",
    "commands", "hooks_path", "hooks_folder", "catalogue_files", "generated_controls",
    "stdout_excerpt", "stderr_excerpt",
}


def test_the_guard_report_modules_never_read_private_record_fields():
    folder = Path(guardview.__file__).parent
    for name in ("guardview.py", "guardpage.py", "provider.py"):
        tree = ast.parse((folder / name).read_text(encoding="utf-8"))
        read = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not (read & PRIVATE_ATTRIBUTES), (name, sorted(read & PRIVATE_ATTRIBUTES))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            if node.attr == "engine":
                parent = parents[node]
                assert isinstance(parent, ast.Attribute) and parent.attr == "answers", name
            if node.attr == "detail":
                parent = parents[node]
                assert isinstance(parent, ast.Attribute) and parent.attr == "get", name
                call = parents[parent]
                assert isinstance(call, ast.Call) and len(call.args) in (1, 2), name
                assert isinstance(call.args[0], ast.Constant) and call.args[0].value == "layer_evidence", name
                if len(call.args) == 2:
                    assert isinstance(call.args[1], ast.Dict) and not call.args[1].keys, name
