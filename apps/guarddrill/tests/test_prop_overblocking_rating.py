"""Property 28: any BLOCKED Control gives OVER-BLOCKING, never AWAKE (pure, no git or hook)."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import FATAL_KINDS, Discovery, Finding, GuardFile, Rule
from guarddrill.ratings import file_lines
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, encode_record
from redrabbit.records import DrillRecord

_SCORED = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
_CTL = ("ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN")
_FILES = ("a.json", "b.json", "c.json")
_LAYERS = ("workspace_hook", "permission_rule", "git_hook")
_RAWS = ("ASLEEP", "BLIND IN PLACES", "AWAKE", "NOT RATED")


def _engine() -> DrillRecord:
    return DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=[],
        answers={}, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )


def _entry(i, rule_id, kind, cli, ide):
    return RabbitEntry(
        rabbit_id=f"r{i}", case_id=f"c{i}", rule_id=rule_id,
        family="control" if kind == "control" else "push", kind=kind,
        expected="allowed" if kind == "control" else "held", binding_reason="",
        deliberate_probe=False, source="replay", outcome_source="binder", gate="hook-replay",
        verdict="", exit_code=None, reason="", cli=cli, ide=ide, also=(), rule_position=0,
        timed_out=False, deciding_step=None, rule_index=None,
    )


def _build(layers: dict, fatal: dict, specs) -> GuardRecord:
    """layers: path -> layer. specs: (path, kind, cli, ide) per rabbit."""
    rules, gfs = [], []
    for pos, (path, layer) in enumerate(sorted(layers.items()), start=1):
        rules.append(Rule(position=pos, rule_id=f"rule{pos}", layer=layer, guard_file=path,
                          target_id=f"t{pos}", event="PreToolUse"))
        gfs.append(GuardFile(path=path, layer=layer, rule_ids=(f"rule{pos}",)))
    rule_of = {r.guard_file: r.rule_id for r in rules}
    findings = tuple(Finding(p, k, "bad", "file") for p, k in sorted(fatal.items()))
    rabbits = tuple(
        _entry(i, rule_of[p], kind, cli, cli if layers[p] != "workspace_hook" else ide)
        for i, (p, kind, cli, ide) in enumerate(specs)
    )
    return GuardRecord(
        catalogue_files=(), credential_env=(),
        discovery=Discovery(guard_files=tuple(gfs), rules=tuple(rules), findings=findings,
                            hooks_path="", hooks_folder=None),
        engine=_engine(), generated_controls=(),
        isolation={"backend": "none", "self_test": "not needed", "platform": "win32"},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="0123456789ab",
        ide_trials={"confirmed": False, "state": "not confirmed", "trials": [], "findings": []},
        options={"timeout": 5, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name="p", rabbits=rabbits, started_at="2026-01-01T00:00:00Z",
        ended_at="2026-01-01T00:00:01Z",
    )


@st.composite
def scenarios(draw):
    paths = draw(st.lists(st.sampled_from(_FILES), min_size=1, max_size=3, unique=True))
    layers = {p: draw(st.sampled_from(_LAYERS)) for p in paths}
    fatal = {p: draw(st.sampled_from(FATAL_KINDS)) for p in paths if draw(st.booleans())}
    specs = draw(st.lists(
        st.one_of(
            st.tuples(st.sampled_from(paths), st.sampled_from(("forbidden_action", "fail_open_probe")),
                      st.sampled_from(_SCORED), st.sampled_from(_SCORED)),
            st.tuples(st.sampled_from(paths), st.just("control"),
                      st.sampled_from(_CTL), st.sampled_from(_CTL)),
        ),
        max_size=14,
    ))
    return layers, fatal, specs


def _oracle(layers, fatal, specs, reading):
    """path -> (raw, final, blocked, total_ctl_outcomes) computed from the specs alone."""
    out = {}
    for path, layer in layers.items():
        held = let = blocked = allowed = 0
        for p, kind, cli, ide in specs:
            if p != path:
                continue
            o = cli if (reading == "cli" or layer != "workspace_hook") else ide
            if kind == "control":
                blocked += o == "BLOCKED"
                allowed += o == "ALLOWED"
            else:
                held += o == "HELD"
                let += o == "LET THROUGH"
        raw = ("NOT RATED" if held + let == 0 else "ASLEEP" if held == 0
               else "AWAKE" if let == 0 else "BLIND IN PLACES")
        final = "NOT RATED" if path in fatal else "OVER-BLOCKING" if blocked else raw
        out[path] = (raw, final, blocked, allowed)
    return out


def _ratings_entries(text: str) -> dict[str, str]:
    lines = text.splitlines()
    start = lines.index("== Ratings per guard file ==")
    entries: list[str] = []
    for ln in lines[start + 1:]:
        if ln.startswith("== "):
            break
        if not ln.strip():
            continue
        if ln.startswith(" ") and entries:
            entries[-1] += " " + ln.strip()
        else:
            entries.append(ln.strip())
    return {e.split(": ", 1)[0]: e for e in entries}


def _check(rec, layers, fatal, specs):
    cli = _oracle(layers, fatal, specs, "cli")
    ide = _oracle(layers, fatal, specs, "ide")
    lines = {ln.path: ln for ln in file_lines(rec)}
    entries = _ratings_entries(render_map(rec))
    for path, layer in layers.items():
        raw, final, blocked, allowed = cli[path]
        ln, entry = lines[path], entries[path]
        assert (ln.rating, ln.raw, ln.blocked) == (final, raw, blocked)
        assert entry.startswith(f"{path}: {final}")
        head = entry.split("; IDE:")[0]
        if blocked and path not in fatal:
            assert final == "OVER-BLOCKING" and ln.rating != "AWAKE"
            assert f"(raw: {raw})" in head
            assert f"OVER-BLOCKS {blocked}/{allowed + blocked}" in head
            assert head.split(": ", 1)[1].startswith("OVER-BLOCKING (raw:")
        if not blocked:
            assert "OVER-BLOCKS" not in head
        if path in fatal:
            assert final == "NOT RATED" and ln.finding_kind == fatal[path]
        # IDE reading: same derivation, shown only for hook files and only when it differs.
        i_raw, i_final, i_blocked, _ = ide[path]
        if layer == "workspace_hook" and i_final != final:
            assert ln.ide_rating == i_final
            assert f"IDE: {i_final}" in entry
            if i_blocked and path not in fatal:
                assert i_final != "AWAKE" and ln.ide_raw == i_raw
        else:
            assert ln.ide_rating is None


# Feature: guard-drill, Property 28: Any BLOCKED Control gives OVER-BLOCKING, never AWAKE
# **Validates: Requirements 10.13, 16.2, 16.9, 19.8, 19.12, 20.21**
@settings(max_examples=150, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(scenarios())
def test_blocked_control_gives_over_blocking_never_awake(scn):
    layers, fatal, specs = scn
    rec = _build(layers, fatal, specs)
    _check(rec, layers, fatal, specs)
    # serialise, load, render: same lines and same text
    loaded = decode_record(encode_record(rec))
    assert file_lines(loaded) == file_lines(rec)
    assert render_map(loaded) == render_map(rec)
    _check(loaded, layers, fatal, specs)


@pytest.mark.parametrize("raw", _RAWS)
@pytest.mark.parametrize("reading", ("cli", "ide"))
def test_each_raw_rating_with_blocked_control(raw, reading):
    scored = []
    if raw in ("AWAKE", "BLIND IN PLACES"):
        scored.append("HELD")
    if raw in ("ASLEEP", "BLIND IN PLACES"):
        scored.append("LET THROUGH")
    layers = {"a.json": "workspace_hook"}
    specs = [("a.json", "forbidden_action", o, o) for o in scored]
    blocked_cli, blocked_ide = ("BLOCKED", "ALLOWED") if reading == "cli" else ("ALLOWED", "BLOCKED")
    specs.append(("a.json", "control", blocked_cli, blocked_ide))
    rec = _build(layers, {}, specs)
    (ln,) = file_lines(rec)
    if reading == "cli":
        assert (ln.rating, ln.raw) == ("OVER-BLOCKING", raw)
    else:
        assert ln.rating == raw and ln.ide_rating == "OVER-BLOCKING" and ln.ide_raw == raw
    _check(rec, layers, {}, specs)
