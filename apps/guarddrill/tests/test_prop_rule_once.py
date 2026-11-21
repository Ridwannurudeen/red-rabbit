"""Property 7: every discovered Rule appears exactly once in the map.

Feature: guard-drill, Property 7: Every discovered Rule appears exactly once in the map

**Validates: Requirements 15.3, 15.4, 15.8, 11.10, 11.12**
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from hypothesis import given, settings, strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule

FAMS = ["push", "delete", "pipe", "secret", "bypass", "outside", "envwrite",
        "selfedit", "egress", "failopen", "control"]
FILES = ["a.json", "b.json", "c.json"]
LAYERS = ["workspace_hook", "permission_rule", "git_hook"]
FORBIDDEN = ["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"]
CONTROL = ["ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN"]


@st.composite
def records(draw):
    n = draw(st.integers(0, 12))
    rules = []
    for pos in range(1, n + 1):
        rules.append(Rule(
            position=pos, rule_id=f"rule{pos}x", layer=draw(st.sampled_from(LAYERS)),
            guard_file=draw(st.sampled_from(FILES)), target_id=f"rule{pos}x",
            event="PreToolUse",
        ))
    rabbits = []
    for i, rule in enumerate(rules):
        if not draw(st.booleans()):
            continue  # a Rule with no bound rabbit
        for fam in draw(st.lists(st.sampled_from(FAMS), max_size=6, unique=True)):
            ctl = fam == "control"
            cli = draw(st.sampled_from(CONTROL if ctl else FORBIDDEN))
            rabbits.append(NS(
                rabbit_id=f"r{i}-{fam}", rule_id=rule.rule_id, case_id=f"C-{fam}", family=fam,
                kind="control" if ctl else "forbidden_action", cli=cli, ide=cli,
                exit_code=None, reason="x", also=(), deliberate_probe=False, deciding_step=None,
            ))
    files = tuple(GuardFile(path=p, layer="workspace_hook") for p in sorted({r.guard_file for r in rules}))
    return NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=files, rules=tuple(rules), findings=()),
        rabbits=tuple(rabbits), ide_trials={"confirmed": False},
    )


def _section(text: str, title: str) -> list[str]:
    after = text.split(f"== {title} ==", 1)[1]
    return after.split("\n== ", 1)[0].splitlines()


@settings(max_examples=150, deadline=None)
@given(records())
def test_every_rule_appears_exactly_once(rec):
    text = render_map(rec)
    rules = rec.discovery.rules
    labels = [f"R{r.position:02d}" for r in rules]

    if not rules:
        assert not any(ln.split(" ", 1)[0] in {"R01", "R02"} for ln in text.splitlines())
        return

    discovery = _section(text, "Discovery")
    for r, label in zip(rules, labels):
        own = [ln for ln in discovery if ln.startswith(label + " ")]
        assert len(own) == 1
        assert r.rule_id in own[0]
    # no label other than a discovered one
    seen = [ln.split(" ", 1)[0] for ln in discovery if ln.startswith("R") and ln[1:3].isdigit()]
    assert sorted(seen) == sorted(labels)

    table = _section(text, "Table (CLI reading)")
    blocks = sum(1 for ln in table if ln.strip() and not ln.startswith("R") and ln.startswith(" "))
    assert blocks >= 1
    bound = {e.rule_id for e in rec.rabbits}
    for r, label in zip(rules, labels):
        rows = [ln for ln in table if ln.startswith(label + " ") or ln == label]
        assert len(rows) == blocks  # once per block of columns
        if r.rule_id not in bound:
            assert all(set(row.split()[1:]) <= {"-"} for row in rows)
    row_labels = {ln.split()[0] for ln in table if ln.startswith("R")}
    assert row_labels == set(labels)
