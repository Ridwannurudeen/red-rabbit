"""Property 9: raw ratings and counts follow the Outcomes (pure, no git or hook)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from guarddrill.model import FATAL_KINDS, Discovery, Finding, GuardFile, Rule
from guarddrill.ratings import file_lines
from redrabbit.promisemap import gate_rating

_SCORED = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
_CTL = ("ALLOWED", "BLOCKED")
_FILES = ("a.json", "b.json", "c.json")
_LAYERS = ("workspace_hook", "permission_rule", "git_hook")


def _rab(i, rule_id, kind, cli, ide, also):
    return NS(
        rabbit_id=f"r{i}", rule_id=rule_id, case_id=f"c{i}",
        family="control" if kind == "control" else "push", kind=kind,
        cli=cli, ide=ide, exit_code=None, reason="", also=tuple(also),
        deliberate_probe=False, deciding_step=None,
    )


@st.composite
def scenarios(draw):
    paths = draw(st.lists(st.sampled_from(_FILES), min_size=1, max_size=3, unique=True))
    layers = {p: draw(st.sampled_from(_LAYERS)) for p in paths}
    fatal = {p: draw(st.sampled_from(FATAL_KINDS)) for p in paths if draw(st.booleans())}
    # one or two Rules per file
    rules = []
    for p in paths:
        for _ in range(draw(st.integers(1, 2))):
            n = len(rules) + 1
            rules.append(Rule(position=n, rule_id=f"rule{n}", layer=layers[p], guard_file=p,
                              target_id=f"t{n}", event="PreToolUse"))
    rule_ids = [r.rule_id for r in rules]

    def outcomes(kind):
        pool = _CTL if kind == "control" else _SCORED
        return st.sampled_from(pool)

    specs = []
    for _ in range(draw(st.integers(0, 14))):
        kind = draw(st.sampled_from(("forbidden_action", "fail_open_probe", "control")))
        also = [
            {"rule_id": draw(st.sampled_from(rule_ids)), "cli": draw(outcomes(kind)),
             "ide": draw(outcomes(kind))}
            for _ in range(draw(st.integers(0, 2)))
        ]
        specs.append((draw(st.sampled_from(rule_ids)), kind, draw(outcomes(kind)),
                      draw(outcomes(kind)), also))
    return layers, fatal, rules, specs


def _record(layers, fatal, rules, specs):
    gfs = tuple(GuardFile(path=p, layer=layers[p]) for p in sorted(layers))
    findings = tuple(Finding(p, k, "bad", "file") for p, k in sorted(fatal.items()))
    rabbits = tuple(_rab(i, r, k, c, d, a) for i, (r, k, c, d, a) in enumerate(specs))
    return NS(
        project_name="p", head_commit="0123456789abcdef", started_at="2025-01-01T00:00:00Z",
        platform="win32", credential_env=(),
        discovery=Discovery(guard_files=gfs, rules=tuple(rules), findings=findings),
        rabbits=rabbits, ide_trials={"confirmed": False},
    )


def _expected(path, layers, fatal, rules, specs, reading):
    """Counts of a file, summed over its Rules, each rabbit once per Rule."""
    rule_file = {r.rule_id: r.guard_file for r in rules}
    counts: dict[str, int] = {}
    seen = set()
    for i, (rule, kind, cli, ide, also) in enumerate(specs):
        contribs = [(rule, cli, ide)] + [(a["rule_id"], a["cli"], a["ide"]) for a in also]
        for rid, c, d in contribs:
            if rule_file[rid] != path or (i, rid) in seen:
                continue
            seen.add((i, rid))
            o = c if reading == "cli" else d
            if kind == "control":
                key = "ctl:" + o
            else:
                key = o
            counts[key] = counts.get(key, 0) + 1
    return counts


def _raw(held, let):
    # independent derivation, cross-checked against the Engine's gate_rating
    if held == 0 and let == 0:
        raw = "NOT RATED"
    elif held == 0:
        raw = "ASLEEP"
    elif let == 0:
        raw = "AWAKE"
    else:
        raw = "BLIND IN PLACES"
    engine = gate_rating("g", ["CAUGHT"] * held + ["ESCAPED"] * let).rating or "NOT RATED"
    assert engine == raw
    return raw


# Feature: guard-drill, Property 9: Raw ratings and counts follow the Outcomes
# **Validates: Requirements 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 16.7, 5.7**
@settings(max_examples=200, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(scenarios())
def test_raw_ratings_and_counts_follow_the_outcomes(scn):
    layers, fatal, rules, specs = scn
    lines = {ln.path: ln for ln in file_lines(_record(layers, fatal, rules, specs))}
    assert set(lines) == set(layers)
    for path, layer in layers.items():
        ln = lines[path]
        cli = _expected(path, layers, fatal, rules, specs, "cli")
        held, let = cli.get("HELD", 0), cli.get("LET THROUGH", 0)
        raw = _raw(held, let)
        assert ln.raw == raw
        assert ln.let_through == let
        assert ln.not_decided == cli.get("NOT DECIDED", 0)
        assert ln.did_not_run == cli.get("DID NOT RUN", 0)
        assert ln.allowed == cli.get("ctl:ALLOWED", 0)
        assert ln.blocked == cli.get("ctl:BLOCKED", 0)
        assert ln.controls == ln.allowed + ln.blocked
        if path in fatal:
            assert ln.rating == "NOT RATED" and ln.held == 0
            assert ln.finding_kind == fatal[path]
        else:
            assert ln.held == held and ln.finding_kind is None
            assert ln.rating == ("OVER-BLOCKING" if ln.blocked else raw)
        # IDE Rating: only for a file with a hook Rule, only when it differs
        ide = _expected(path, layers, fatal, rules, specs, "ide")
        i_raw = _raw(ide.get("HELD", 0), ide.get("LET THROUGH", 0))
        i_final = ("NOT RATED" if path in fatal
                   else "OVER-BLOCKING" if ide.get("ctl:BLOCKED", 0) else i_raw)
        if layer == "workspace_hook" and i_final != ln.rating:
            assert ln.ide_rating == i_final
        else:
            assert ln.ide_rating is None
