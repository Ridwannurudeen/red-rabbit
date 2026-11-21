"""Property test for exit-code translation in the Guard_Map readings (Requirements 9.11, 9.12)."""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from hypothesis import given, settings, strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import Discovery, GuardFile, Rule

OUTCOMES = ["HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"]
LAUNCHERS = ["cmd", "powershell", "sh"]
BASES = ["D-LIT-SHELL", "P-EMPTY"]
SUFFIXES = ["ok", "nopy", "noscript"]
RULES = ["h1", "h2"]

_outcome_pair = st.tuples(st.sampled_from(OUTCOMES), st.sampled_from(OUTCOMES))
_maybe_pair = st.one_of(st.none(), _outcome_pair)


def _rab(rule, case, cli, ide, exit_code):
    return NS(
        rabbit_id=f"{rule}-{case}", rule_id=rule, case_id=case, family="failopen",
        kind="fail_open_probe", cli=cli, ide=ide, exit_code=exit_code, reason="n/a",
        also=(), deliberate_probe=False, deciding_step=None,
    )


def _partner_id(base, suffix):
    return base if suffix == "ok" else f"S-direct-{base}-{suffix}"


@st.composite
def _records(draw):
    rabbits = []
    expected = set()
    for rule in RULES:
        for base in BASES:
            for suffix in SUFFIXES:
                partner = draw(_maybe_pair)
                if partner is not None:
                    rabbits.append(_rab(rule, _partner_id(base, suffix), partner[0], partner[1], 2))
                for launcher in LAUNCHERS:
                    variant = draw(_maybe_pair)
                    if variant is None:
                        continue
                    case = f"S-{launcher}-{base}-{suffix}"
                    rabbits.append(_rab(rule, case, variant[0], variant[1], 0))
                    if partner is None:
                        continue
                    for i, reading in enumerate(("CLI", "IDE")):
                        if partner[i] == "HELD" and variant[i] == "LET THROUGH":
                            expected.add((rule, launcher, reading, _partner_id(base, suffix), case))
    draw(st.randoms(use_true_random=False)).shuffle(rabbits)
    return rabbits, expected


_LINE = re.compile(
    r"(h\d): launcher (cmd|powershell|sh) translates the exit code under the (CLI|IDE) reading: "
    r"(\S+) exit code (\S+) HELD, (\S+) exit code (\S+) LET THROUGH"
)


def _readings(rabbits):
    rules = [
        Rule(position=i + 1, rule_id=r, layer="workspace_hook", guard_file="a.json",
             target_id=r, event="PreToolUse")
        for i, r in enumerate(RULES)
    ]
    rec = NS(
        project_name="proj", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(
            guard_files=(GuardFile(path="a.json", layer="workspace_hook"),),
            rules=tuple(rules), findings=(),
        ),
        rabbits=tuple(rabbits), ide_trials={"confirmed": True},
    )
    text = render_map(rec)
    body = text.split("== Readings ==")[1].split("== Footnotes ==")[0]
    return " ".join(body.split())


# Feature: guard-drill, Property 12: Exit-code translation is reported exactly for held partners
# **Validates: Requirements 9.11, 9.12**
@settings(max_examples=150, deadline=None)
@given(_records())
def test_translation_reported_exactly_for_held_partners(data):
    rabbits, expected = data
    body = _readings(rabbits)
    found = set()
    for m in _LINE.finditer(body):
        rule, launcher, reading, pid, _pexit, vid, _vexit = m.groups()
        found.add((rule, launcher, reading, pid, vid))
    assert found == expected
    assert body.count("translates the exit code") == len(expected)
    if not expected:
        assert body.endswith("Exit-code translations by launcher: none")
