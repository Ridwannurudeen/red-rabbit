"""Property 4: a Control never counts toward a held or let-through count."""

from __future__ import annotations

from types import SimpleNamespace as NS

from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.ratings import file_lines

_CTL_OUTCOMES = ("ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN")
_SCORED = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
_FAMILIES = ("push", "delete", "env", "egress", "failopen")
_FILES = ("a.json", "b.json")


def _rab(i, rule, kind, family, cli, ide):
    return NS(
        rabbit_id=f"r{i}", rule_id=rule, case_id=f"c{i}", family=family, kind=kind,
        cli=cli, ide=ide, exit_code=None, reason="", also=(),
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
    specs = draw(st.lists(
        st.tuples(
            st.sampled_from(rule_ids),
            st.booleans(),
            st.sampled_from(_FAMILIES),
            st.sampled_from(_SCORED), st.sampled_from(_SCORED),
            st.sampled_from(_CTL_OUTCOMES), st.sampled_from(_CTL_OUTCOMES),
            st.sampled_from(_CTL_OUTCOMES), st.sampled_from(_CTL_OUTCOMES),
        ),
        max_size=12,
    ))
    return rules, specs


def _record(rules, specs, alt):
    rabbits = []
    for i, (rule, is_ctl, fam, cli, ide, c1, i1, c2, i2) in enumerate(specs):
        if is_ctl:
            c, d = (c2, i2) if alt else (c1, i1)
            rabbits.append(_rab(i, rule, "control", "control", c, d))
        else:
            rabbits.append(_rab(i, rule, "forbidden_action", fam, cli, ide))
    gfs = tuple(GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules}))
    return NS(
        project_name="p", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )


def _table_without_ctl(text):
    lines = text.splitlines()
    start = lines.index("== Table (CLI reading) ==") if "== Table (CLI reading) ==" in lines else None
    if start is None:
        start = next(i for i, ln in enumerate(lines) if ln.startswith("== Table"))
    out, cut = [], None
    for ln in lines[start + 1:]:
        if ln.startswith("== "):
            break
        if not ln.strip():
            cut = None
            out.append(ln)
            continue
        if "ctl" in ln and ln.strip().split()[-1] == "ctl":
            cut = ln.rindex("ctl")
            out.append(ln[:cut].rstrip())
            continue
        out.append(ln[:cut].rstrip() if cut is not None else ln)
    return out


def _counts(rec):
    return [(ln.path, ln.held, ln.let_through, ln.raw) for ln in file_lines(rec)]


# Feature: guard-drill, Property 4: A Control never counts toward a held or let-through count
# **Validates: Requirements 10.9, 16.2, 16.3, 15.5, 15.6**
@settings(max_examples=200, deadline=None)
@given(scenarios())
def test_control_outcomes_never_change_held_or_let_through(scn):
    rules, specs = scn
    a, b = _record(rules, specs, False), _record(rules, specs, True)
    assert _counts(a) == _counts(b)
    assert _table_without_ctl(render_map(a)) == _table_without_ctl(render_map(b))
