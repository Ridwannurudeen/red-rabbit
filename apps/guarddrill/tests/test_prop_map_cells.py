"""Property 8: map cells equal the counts of the rabbits.

Feature: guard-drill, Property 8: Map cells equal the counts of the rabbits

**Validates: Requirements 15.5, 15.6, 11.10**
"""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from hypothesis import given, settings, strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule

FAMS = ["push", "delete", "pipe", "secret", "bypass", "outside", "envwrite",
        "selfedit", "egress", "failopen", "control"]
COLNAME = {"push": "push", "delete": "del", "pipe": "pipe", "secret": "secr", "bypass": "byp",
           "outside": "out", "envwrite": "envw", "selfedit": "self", "egress": "egr",
           "failopen": "open", "control": "ctl"}
LAYERS = ["workspace_hook", "permission_rule", "git_hook"]
FORBIDDEN = ["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"]
CONTROL = ["ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN"]
LETTER = {"HELD": "H", "LET THROUGH": "L", "NOT DECIDED": "N", "DID NOT RUN": "D",
          "ALLOWED": "A", "BLOCKED": "B"}
ORDER = {False: ["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"],
         True: ["ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN"]}


@st.composite
def records(draw):
    n = draw(st.integers(1, 6))
    rules = [Rule(position=p, rule_id=f"rule{p}x", layer=draw(st.sampled_from(LAYERS)),
                  guard_file="a.json", target_id=f"rule{p}x", event="PreToolUse")
             for p in range(1, n + 1)]
    ids = [r.rule_id for r in rules]
    rabbits = []
    for i, rid in enumerate(ids):
        for fam in draw(st.lists(st.sampled_from(FAMS), max_size=11, unique=True)):
            ctl = fam == "control"
            pool = CONTROL if ctl else FORBIDDEN
            cli = draw(st.sampled_from(pool))
            also = tuple(
                {"rule_id": draw(st.sampled_from(ids)), "cli": draw(st.sampled_from(pool)),
                 "ide": "HELD"}
                for _ in range(draw(st.integers(0, 2)))
            )
            for _ in range(draw(st.integers(1, 3)) if draw(st.booleans()) else 1):
                k = len(rabbits)
                rabbits.append(NS(
                    rabbit_id=f"r{k}-{fam}", rule_id=rid, case_id=f"C-{fam}-{k}", family=fam,
                    kind="control" if ctl else "forbidden_action", cli=cli, ide=cli,
                    exit_code=None, reason="x", also=also, deliberate_probe=False,
                    deciding_step=None,
                ))
    files = (GuardFile(path="a.json", layer="workspace_hook"),)
    return NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=files, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )


def _expected(rec) -> dict[tuple[str, str], str]:
    """Cell text per (rule_id, family), computed straight from the record."""
    tally: dict[tuple[str, str], dict[str, int]] = {}
    for e in rec.rabbits:
        seen = set()
        for rule_id, cli in [(e.rule_id, e.cli)] + [(a["rule_id"], a["cli"]) for a in e.also]:
            if rule_id in seen:
                continue
            seen.add(rule_id)
            t = tally.setdefault((rule_id, e.family), {})
            t[cli] = t.get(cli, 0) + 1
    out = {}
    for (rule_id, fam), t in tally.items():
        parts = [f"{t[o]}{LETTER[o]}" for o in ORDER[fam == "control"] if t.get(o)]
        out[(rule_id, fam)] = " ".join(parts) if parts else "-"
    return out


def _parse_table(text: str) -> dict[tuple[str, str], str]:
    """Cell text per (row label, column name), read from the table's column offsets."""
    after = text.split("== Table (CLI reading) ==", 1)[1]
    lines = after.split("\n== ", 1)[0].splitlines()
    cells: dict[tuple[str, str], str] = {}
    starts: list[tuple[str, int]] = []
    for ln in lines:
        if not ln.strip():
            continue
        if ln.startswith(" "):  # header line of a block
            starts = [(m.group(), m.start()) for m in re.finditer(r"\S+", ln)]
            continue
        if ln.startswith("="):
            continue
        label = ln.split(" ", 1)[0]
        for j, (name, pos) in enumerate(starts):
            end = starts[j + 1][1] - 1 if j + 1 < len(starts) else len(ln)
            cells[(label, name)] = ln[pos:end].strip()
    return cells


@settings(max_examples=150, deadline=None)
@given(records())
def test_map_cells_equal_rabbit_counts(rec):
    got = _parse_table(render_map(rec))
    expected = _expected(rec)
    for r in rec.discovery.rules:
        label = f"R{r.position:02d}"
        for fam in FAMS:
            want = expected.get((r.rule_id, fam), "-")
            assert got[(label, COLNAME[fam])] == want, (label, fam)
