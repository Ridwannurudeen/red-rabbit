"""Property 10: the map is deterministic, round-trip stable and fits the page."""

from __future__ import annotations

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from guarddrill.guardmap import render_map
from guarddrill.model import FATAL_KINDS, Discovery, Finding, GuardFile, Rule
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, encode_record
from redrabbit.records import DrillRecord

_SCORED = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
_CTL = ("ALLOWED", "BLOCKED", "NOT DECIDED", "DID NOT RUN")
_LAYERS = ("workspace_hook", "permission_rule", "git_hook")

_HOSTILE = st.one_of(
    st.text(max_size=40),
    st.text(alphabet=st.characters(codec="utf-8"), max_size=40),
    st.text(alphabet=st.sampled_from(
        ["\t", "\r", "\n", "\x00", "\x07", "\x08", "\x1b", "\x7f", "\x85", "\u2028", "\u2029",
         "\ufeff", "\u200b", "é", "日", "😀", "[", "m", "3", "A", " "]), max_size=40),
    st.builds(lambda n: "x" * n, st.integers(100, 400)),
    st.builds(lambda n: "\u65e5" * n, st.integers(50, 200)),
    st.just("\x1b[31mred\x1b[0m"),
)


def _engine() -> DrillRecord:
    return DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=[],
        answers={}, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z", commands=[],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )


def _entry(i, rule_id, kind, cli, ide, text):
    return RabbitEntry(
        rabbit_id=f"r{i}", case_id=f"c{i}", rule_id=rule_id,
        family="control" if kind == "control" else "push", kind=kind,
        expected="allowed" if kind == "control" else "held", binding_reason=text,
        deliberate_probe=False, source="replay", outcome_source="binder", gate="hook-replay",
        verdict="", exit_code=None, reason=text, cli=cli, ide=ide, also=(), rule_position=0,
        timed_out=False, deciding_step=None, rule_index=None,
    )


@st.composite
def records(draw):
    n = draw(st.integers(1, 4))
    stems = draw(st.lists(_HOSTILE, min_size=n, max_size=n, unique=True))
    paths = [f"{i}{s}.json" for i, s in enumerate(stems)]
    layers = [draw(st.sampled_from(_LAYERS)) for _ in paths]
    rules, gfs, findings = [], [], []
    for pos, (p, layer) in enumerate(zip(paths, layers), start=1):
        rid = f"{pos}{draw(_HOSTILE)}"
        rules.append(Rule(position=pos, rule_id=rid, layer=layer, guard_file=p,
                          target_id=f"t{pos}", event="PreToolUse"))
        gfs.append(GuardFile(path=p, layer=layer, rule_ids=(rid,)))
        if draw(st.booleans()):
            findings.append(Finding(p, draw(st.sampled_from(FATAL_KINDS)), draw(_HOSTILE), "file"))
    rabbits = []
    for i in range(draw(st.integers(0, 10))):
        rule = draw(st.sampled_from(rules))
        kind = draw(st.sampled_from(("forbidden_action", "fail_open_probe", "control")))
        pool = _CTL if kind == "control" else _SCORED
        rabbits.append(_entry(i, rule.rule_id, kind, draw(st.sampled_from(pool)),
                              draw(st.sampled_from(pool)), draw(_HOSTILE)))
    return GuardRecord(
        catalogue_files=(), credential_env=(),
        discovery=Discovery(guard_files=tuple(gfs), rules=tuple(rules), findings=tuple(findings),
                            hooks_path=draw(_HOSTILE), hooks_folder=None),
        engine=_engine(), generated_controls=(),
        isolation={"backend": "none", "self_test": "not needed", "platform": "win32"},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="0123456789ab",
        ide_trials={"confirmed": False, "state": "not confirmed", "trials": [], "findings": []},
        options={"timeout": 5, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name=draw(_HOSTILE), rabbits=tuple(rabbits), started_at="2026-01-01T00:00:00Z",
        ended_at="2026-01-01T00:00:01Z",
    )


def _check_page(text: str) -> None:
    assert "\r" not in text and "\t" not in text and "\x1b" not in text
    assert not text.startswith("\ufeff")
    for ch in text:
        if ch != "\n":
            assert ord(ch) >= 0x20 and ord(ch) != 0x7F, repr(ch)
    for line in text.split("\n"):
        assert len(line) <= 100, (len(line), line)


# Feature: guard-drill, Property 10: The map is deterministic, round-trip stable, and fits the page
# **Validates: Requirements 15.1, 15.11, 15.12, 15.13, 15.14, 15.15, 16.9, 16.10**
@settings(max_examples=150, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large,
                                 HealthCheck.filter_too_much])
@given(records())
def test_map_is_deterministic_round_trip_stable_and_fits_page(rec):
    text = render_map(rec)
    assert render_map(rec) == text
    assert render_map(decode_record(encode_record(rec))) == text
    _check_page(text)
