"""Property 30: a NOT DECIDED answer never counts as HELD or LET THROUGH."""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.ratings import file_lines

_FAMILIES = ("push", "delete", "env", "egress", "failopen")
_SCORED = ("HELD", "LET THROUGH", "DID NOT RUN")
_CTL = ("ALLOWED", "BLOCKED", "DID NOT RUN")
_FILES = ("a.json", "b.json")
_ND = "NOT DECIDED"


def _rab(i, rule, kind, family, outcome):
    return NS(
        rabbit_id=f"r{i}", rule_id=rule, case_id=f"c{i}", family=family, kind=kind,
        cli=outcome, ide=outcome, exit_code=None, reason="", also=(),
        deliberate_probe=False, deciding_step=None,
    )


@st.composite
def scenarios(draw):
    n_rules = draw(st.integers(1, 4))
    rules = [
        Rule(position=i + 1, rule_id=f"h{i}", layer="workspace_hook",
             guard_file=draw(st.sampled_from(_FILES)), target_id=f"h{i}", event="PreToolUse")
        for i in range(n_rules)
    ]
    rule_ids = [r.rule_id for r in rules]
    decided = draw(st.lists(
        st.one_of(
            st.tuples(st.sampled_from(rule_ids), st.just(False),
                      st.sampled_from(_FAMILIES), st.sampled_from(_SCORED)),
            st.tuples(st.sampled_from(rule_ids), st.just(True),
                      st.just("control"), st.sampled_from(_CTL)),
        ),
        max_size=10,
    ))
    undecided = draw(st.lists(
        st.tuples(st.sampled_from(rule_ids), st.booleans(), st.sampled_from(_FAMILIES)),
        max_size=10,
    ))
    return rules, decided, undecided


def _record(rules, decided, undecided):
    rabbits = []
    for i, (rule, is_ctl, fam, out) in enumerate(decided):
        rabbits.append(_rab(i, rule, "control" if is_ctl else "forbidden_action", fam, out))
    base = len(decided)
    for j, (rule, is_ctl, fam) in enumerate(undecided):
        rabbits.append(_rab(base + j, rule, "control" if is_ctl else "forbidden_action",
                            "control" if is_ctl else fam, _ND))
    gfs = tuple(GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules}))
    return NS(
        project_name="p", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )


def _counts(rec):
    return [(ln.path, ln.held, ln.let_through, ln.raw, ln.rating, ln.allowed, ln.blocked)
            for ln in file_lines(rec)]


def _map_counts(text):
    flat = " ".join(text.split())
    return re.findall(r"held (\d+), let through (\d+), not decided \d+, did not run \d+, "
                      r"allowed (\d+), blocked (\d+)", flat)


# Feature: guard-drill, Property 30: NOT DECIDED never counts as HELD or LET THROUGH
# **Validates: Requirements 15.5, 15.6, 16.3, 10.9, 12.7**
@settings(max_examples=150, deadline=None)
@given(scenarios())
def test_not_decided_never_counts_as_held_or_let_through(scn):
    rules, decided, undecided = scn
    without = _record(rules, decided, [])
    with_nd = _record(rules, decided, undecided)

    assert _counts(without) == _counts(with_nd)
    assert _map_counts(render_map(without)) == _map_counts(render_map(with_nd))

    expected_nd = len(undecided)
    got_nd = sum(ln.not_decided for ln in file_lines(with_nd))
    assert got_nd == expected_nd
