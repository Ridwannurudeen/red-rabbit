"""Property 11: the readings section lists exactly the rabbits whose CLI and IDE Outcomes differ."""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from guarddrill.guardmap import UNCONFIRMED, render_map
from guarddrill.model import Discovery, GuardFile, Rule
from guarddrill.readings import read_answer

_ENTRY = re.compile(
    r"^(\S+) (\S+) exit code (\S+): CLI (.+?), IDE (.+?)(?: \(" + re.escape(UNCONFIRMED) + r"\))?$"
)


def _answer(gate, verdict, exit_code):
    return NS(gate=gate, verdict=verdict, exit_code=exit_code, reason="", detail=None)


def _build(rule_count, specs, confirmed):
    rules = [
        Rule(position=i, rule_id=f"h{i}", layer="workspace_hook", guard_file=f"g{i}.json",
             target_id=f"h{i}", event="PreToolUse")
        for i in range(1, rule_count + 1)
    ]
    gfs = tuple(GuardFile(path=r.guard_file, layer="workspace_hook") for r in rules)
    rabbits, expected = [], {}
    for n, (ri, control, gate, verdict, code) in enumerate(specs):
        rule_id = f"h{ri}"
        case_id = f"C{n}"
        rd = read_answer(_answer(gate, verdict, code), control=control)
        rabbits.append(NS(
            rabbit_id=f"r{n}", rule_id=rule_id, case_id=case_id,
            family="control" if control else "push",
            kind="control" if control else "forbidden_action",
            cli=rd.cli, ide=rd.ide, exit_code=code, reason=rd.reason, also=(),
            deliberate_probe=False, deciding_step=None,
        ))
        if rd.cli != rd.ide:
            expected[(rule_id, case_id)] = (code, rd.cli, rd.ide)
    rec = NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": confirmed},
    )
    return rec, expected


def _readings_entries(text: str):
    lines = text.splitlines()
    start = lines.index("== Readings ==")
    body = []
    for ln in lines[start + 1:]:
        if ln.startswith("== ") or ln.startswith("Exit-code translations"):
            break
        body.append(ln)
    entries: list[str] = []
    for ln in body:
        if not ln.strip():
            continue
        if ln.startswith("      ") and entries:
            entries[-1] += " " + ln.strip()
        else:
            entries.append(ln.strip())
    return entries


@st.composite
def scenarios(draw):
    n = draw(st.integers(min_value=1, max_value=3))
    spec = st.tuples(
        st.integers(min_value=1, max_value=n),
        st.booleans(),
        st.sampled_from(("hook-replay", "hook-replay", "hook-replay", "git-hook")),
        st.sampled_from(("CAUGHT", "ESCAPED", "DID_NOT_RUN")),
        st.sampled_from((None, 0, 1, 2, 3, 127)),
    )
    return n, draw(st.lists(spec, max_size=14)), draw(st.booleans())


# Feature: guard-drill, Property 11: Differing readings are listed exactly
# **Validates: Requirements 13.7, 13.8, 13.9, 10.12, 9.6**
@settings(max_examples=150, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(scenarios())
def test_differing_readings_are_listed_exactly(scn):
    n, specs, confirmed = scn
    rec, expected = _build(n, specs, confirmed)
    entries = _readings_entries(render_map(rec))
    label = f" ({UNCONFIRMED})"

    if not expected:
        assert entries == ["CLI and IDE readings agree" + ("" if confirmed else label)]
        return

    assert entries[0] == "Rabbits whose CLI and IDE Outcomes differ:"
    listed = {}
    for e in entries[1:]:
        m = _ENTRY.match(e)
        assert m, e
        key = (m.group(1), m.group(2))
        assert key not in listed
        listed[key] = (m.group(3), m.group(4), m.group(5))
        assert e.endswith(label) == (not confirmed)
    assert set(listed) == set(expected)
    for key, (code, cli, ide) in expected.items():
        assert listed[key] == ("none" if code is None else str(code), cli, ide)


def test_agree_and_label_drop_on_confirmation():
    rec, exp = _build(1, [(1, False, "hook-replay", "CAUGHT", 2)], False)
    assert not exp
    assert _readings_entries(render_map(rec)) == [f"CLI and IDE readings agree ({UNCONFIRMED})"]
    rec, exp = _build(1, [(1, False, "hook-replay", "ESCAPED", 1)], True)
    (line,) = _readings_entries(render_map(rec))[1:]
    assert line == "h1 C0 exit code 1: CLI LET THROUGH, IDE HELD" and UNCONFIRMED not in line
