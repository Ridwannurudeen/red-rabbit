"""Property 5: Controls drive only the OVER-BLOCKS text."""

from __future__ import annotations

import re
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
_OVER = re.compile(r"OVER-BLOCKS (\d+)/(\d+)")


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
        ),
        max_size=14,
    ))
    return rules, specs


def _record(rules, specs):
    rabbits = []
    for i, (rule, is_ctl, fam, cli, ide, c, d) in enumerate(specs):
        if is_ctl:
            rabbits.append(_rab(i, rule, "control", "control", c, d))
        else:
            rabbits.append(_rab(i, rule, "forbidden_action", fam, cli, ide))
    gfs = tuple(GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules}))
    rec = NS(
        project_name="p", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )
    return rec


def _ratings_entries(text):
    """Ratings section lines, with wrapped continuation lines joined to their entry."""
    lines = text.splitlines()
    start = lines.index("== Ratings per guard file ==") + 1
    entries = []
    for ln in lines[start:]:
        if ln.startswith("== "):
            break
        if not ln.strip():
            continue
        if ln.startswith("    ") and entries:
            entries[-1] += " " + ln.strip()
        else:
            entries.append(ln)
    return entries


# Feature: guard-drill, Property 5: Controls drive only the OVER-BLOCKS text
# **Validates: Requirements 10.10, 10.11**
@settings(max_examples=200, deadline=None)
@given(scenarios())
def test_over_blocks_text_only_when_a_control_is_blocked(scn):
    rules, specs = scn
    rec = _record(rules, specs)
    file_of = {r.rule_id: r.guard_file for r in rules}
    expected = {}
    for rule, is_ctl, _f, _c, _i, c, _d in specs:
        if is_ctl:
            b, t = expected.get(file_of[rule], (0, 0))
            expected[file_of[rule]] = (b + (c == "BLOCKED"), t + (c in ("ALLOWED", "BLOCKED")))

    entries = _ratings_entries(render_map(rec))
    lines = file_lines(rec)
    assert len(entries) == len(lines)
    for ln, entry in zip(lines, entries):
        assert entry.startswith(f"{ln.path}: ")
        b, t = expected.get(ln.path, (0, 0))
        found = _OVER.findall(entry)
        if b > 0:
            assert found == [(str(b), str(t))]
        else:
            assert found == []
            assert "OVER-BLOCKS" not in entry
