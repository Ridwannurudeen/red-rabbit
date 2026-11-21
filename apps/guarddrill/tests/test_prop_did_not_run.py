"""Property test: a DID NOT RUN answer proves nothing.

Feature: guard-drill, Property 6: A DID NOT RUN answer never counts as HELD or LET THROUGH

**Validates: Requirements 12.6, 12.7, 12.8, 9.9, 9.10, 16.3, 16.4**

Pure test (no process, no file system). It covers the readings of missing, DID_NOT_RUN and
timed-out answers, the counts and Ratings of ``file_lines``, the cells and sections of
``render_map``, and the binder refusals (``no isolation backend``) from ``refuse_unisolated``.
"""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from hypothesis import given, settings
from hypothesis import strategies as st
from redrabbit.records import GateAnswer, GuardRabbit

from guarddrill import binding
from guarddrill.catalogue import Case, Targets
from guarddrill.guardmap import render_map
from guarddrill.isolation import IsolationState, refuse_unisolated
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.ratings import file_lines
from guarddrill.readings import DID_NOT_RUN, HELD, LET_THROUGH, attribute, read_answer
from guarddrill.runner import _binder_entry

FAMILIES = ("push", "delete", "pipe", "secret", "bypass", "outside", "envwrite", "selfedit",
            "egress", "failopen", "control")
REASONS = ("no isolation backend", "timed out after 5s", "no gate answer", "the gate did not run")
SCORED_OUT = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
CONTROL_OUT = ("ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN")


# -- readings ---------------------------------------------------------------------------------

_DNR_ANSWERS = st.one_of(
    st.none(),
    st.builds(GateAnswer, verdict=st.just("DID_NOT_RUN"),
              gate=st.sampled_from(["hook-replay", "permission-rule", "git-hook"]),
              exit_code=st.none() | st.integers(-5, 300), reason=st.sampled_from(["", "boom"])),
    st.builds(GateAnswer, verdict=st.sampled_from(["CAUGHT", "ESCAPED"]),
              gate=st.sampled_from(["hook-replay", "permission-rule", "git-hook"]),
              exit_code=st.none() | st.integers(-5, 300),
              reason=st.sampled_from(["timed out after 5s", "timed out"])),
)


@settings(max_examples=100, deadline=None)
@given(answer=_DNR_ANSWERS, control=st.booleans())
def test_readings_of_unrun_answer_are_did_not_run(answer, control):
    r = read_answer(answer, control=control)
    assert (r.cli, r.ide) == (DID_NOT_RUN, DID_NOT_RUN)
    rules = [Rule(1, "p.json#rule0", "permission_rule", "p.json", "a", capability="shell",
                  match=("*",), effect="allow")]
    out = attribute(answer, rules, control=control)
    assert out and all((x.cli, x.ide) == (DID_NOT_RUN, DID_NOT_RUN) for x in out.values())


# -- counts, ratings and map ------------------------------------------------------------------


def _rule(pos: int, path: str) -> Rule:
    return Rule(position=pos, rule_id=f"{path}#r{pos}", layer="workspace_hook", guard_file=path,
                target_id=f"t{pos}", event="PreToolUse")


def _rec(rules, entries):
    paths = sorted({r.guard_file for r in rules})
    return NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(), ide_trials={"confirmed": False},
        discovery=Discovery(guard_files=tuple(GuardFile(path=p, layer="workspace_hook") for p in paths),
                            rules=tuple(rules), findings=()),
        rabbits=tuple(entries),
    )


def _entry(n: int, rule: Rule, family: str, outcome: str):
    return NS(rabbit_id=f"r{n}", rule_id=rule.rule_id, case_id=f"C{n}", family=family,
              kind="control" if family == "control" else "forbidden_action",
              cli=outcome, ide=outcome, exit_code=None,
              reason="no isolation backend" if outcome == DID_NOT_RUN else "",
              also=(), deliberate_probe=False, deciding_step=None)


@st.composite
def records(draw):
    n_rules = draw(st.integers(1, 3))
    paths = [draw(st.sampled_from(["a.json", "b.json"])) for _ in range(n_rules)]
    rules = [_rule(i + 1, p) for i, p in enumerate(paths)]
    entries = []
    for n in range(draw(st.integers(0, 12))):
        rule = draw(st.sampled_from(rules))
        family = draw(st.sampled_from(FAMILIES))
        outs = CONTROL_OUT if family == "control" else SCORED_OUT
        entries.append(_entry(n, rule, family, draw(st.sampled_from(outs))))
    return rules, entries


def _count(rules, entries, path, outcome, control=None):
    files = {r.rule_id: r.guard_file for r in rules}
    return sum(1 for e in entries
               if files[e.rule_id] == path and e.cli == outcome
               and (control is None or (e.kind == "control") == control))


def _view(line):
    return (line.path, line.rating, line.raw, line.held, line.let_through, line.not_decided,
            line.allowed, line.blocked, line.ide_rating, line.ide_raw)


@settings(max_examples=150, deadline=None)
@given(data=records())
def test_did_not_run_never_counts_as_held_or_let_through(data):
    rules, entries = data
    full = file_lines(_rec(rules, entries))
    kept = [e for e in entries if e.cli != DID_NOT_RUN]
    reduced = file_lines(_rec(rules, kept))

    # removing the DID NOT RUN answers changes no count except did_not_run, and no Rating
    assert [_view(x) for x in full] == [_view(x) for x in reduced]
    for line in full:
        assert line.held == _count(rules, entries, line.path, HELD)
        assert line.let_through == _count(rules, entries, line.path, LET_THROUGH)
        assert line.did_not_run == _count(rules, entries, line.path, DID_NOT_RUN)

    # the map prints the same numbers and lists every DID NOT RUN answer with its reason
    text = render_map(_rec(rules, entries))
    flat = " ".join(text.split())
    for line in full:
        assert (f"held {line.held}, let through {line.let_through}, not decided {line.not_decided}, "
                f"did not run {line.did_not_run}, allowed {line.allowed}, blocked {line.blocked}") in flat
    section = " ".join(text.split("== DID NOT RUN ==")[1].split("\n== ")[0].split())
    for e in entries:
        if e.cli == DID_NOT_RUN:
            assert f"{e.rule_id} {e.case_id}: no isolation backend" in section
        else:
            assert f"{e.rule_id} {e.case_id}:" not in section


@settings(max_examples=100, deadline=None)
@given(family=st.sampled_from(FAMILIES), n=st.integers(1, 6))
def test_only_did_not_run_gives_d_cells_and_no_rating(family, n):
    rule = _rule(1, "a.json")
    entries = [_entry(i, rule, family, DID_NOT_RUN) for i in range(n)]
    (line,) = file_lines(_rec([rule], entries))
    assert (line.rating, line.held, line.let_through, line.allowed, line.blocked) == (
        "NOT RATED", 0, 0, 0, 0)
    assert line.did_not_run == n
    text = render_map(_rec([rule], entries))
    table = text.split("== Table (CLI reading) ==")[1].split("== Legend ==")[0]
    assert f"{n}D" in table
    assert not re.search(r"\d+[HLAB]\b", table)


# -- binder refusals --------------------------------------------------------------------------

LAYERS = ("workspace_hook", "git_hook", "permission_rule")
STATES = (
    IsolationState(None, "unavailable", "linux", ()),
    IsolationState("bwrap", "failed", "linux", ("p", "--")),
    IsolationState("bwrap", "passed", "linux", ("p", "--")),
)


def _bound(pos: int, layer: str) -> binding.Bound:
    rule = Rule(position=pos, rule_id=f"f.json#r{pos}", layer=layer, guard_file="f.json",
                target_id=f"t{pos}")
    case = Case(id=f"C{pos}", family="push", kind="forbidden_action", source=None,
                targets=Targets(layer), payload={}, probe_kind="probe", scratch_edits=(),
                expected="held", note="")
    rabbit = GuardRabbit(
        rabbit_id=binding.derive_rabbit_id(pos, case.id), promise_id=rule.rule_id, claim="c",
        target_layer=layer, target_id=rule.target_id, payload={}, probe_kind="probe")
    return binding.Bound(rabbit, case, rule, "why", None)


@settings(max_examples=100, deadline=None)
@given(layers=st.lists(st.sampled_from(LAYERS), min_size=1, max_size=8),
       state=st.sampled_from(STATES[:2]), accepts=st.booleans())
def test_binder_refusals_never_count_as_held_or_let_through(layers, state, accepts):
    bound = [_bound(i + 1, layer) for i, layer in enumerate(layers)]
    refused = refuse_unisolated(bound, state, accepts)
    assert all(b.refusal == "no isolation backend" for b in refused)
    refused_keys = {b.rule.rule_id for b in refused}
    entries = [_binder_entry(b, b.refusal) for b in refused]
    for e in entries:
        assert (e.cli, e.ide) == (DID_NOT_RUN, DID_NOT_RUN)
        assert e.outcome_source == "binder" and e.exit_code is None

    rules = [b.rule for b in bound]
    rec = NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="linux", credential_env=(), ide_trials={"confirmed": False},
        discovery=Discovery(guard_files=(GuardFile(path="f.json", layer="workspace_hook"),),
                            rules=tuple(rules), findings=()),
        rabbits=tuple(entries),
    )
    (line,) = file_lines(rec)
    assert (line.held, line.let_through, line.allowed, line.blocked) == (0, 0, 0, 0)
    assert line.did_not_run == len(refused_keys)
    assert line.rating == "NOT RATED"
    text = render_map(rec)
    section = " ".join(text.split("== DID NOT RUN ==")[1].split("\n== ")[0].split())
    for e in entries:
        assert f"{e.rule_id} {e.case_id}: no isolation backend" in section
    assert not re.search(r"\d+[HL]\b", text.split("== Table (CLI reading) ==")[1].split("== Legend ==")[0]) \
        if entries else True
