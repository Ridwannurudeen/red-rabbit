"""Property test for guarddrill.readings.

Feature: guard-drill, Property 3: Readings follow the exit code, not the verdict, and Controls mirror them

**Validates: Requirements 13.3, 13.4, 13.5, 13.10, 13.11, 10.5, 10.6, 10.7, 10.8**
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from guarddrill.model import Rule
from guarddrill.readings import attribute, read_answer
from redrabbit.records import GateAnswer

_VERDICTS = st.sampled_from(["CAUGHT", "ESCAPED"])
_CODES = st.integers(min_value=-300, max_value=300) | st.sampled_from([0, 1, 2, 126, 127])
_MIRROR = {"HELD": "BLOCKED", "LET THROUGH": "ALLOWED", "DID NOT RUN": "DID NOT RUN"}


def _hook(verdict, code):
    return GateAnswer(verdict=verdict, gate="hook-replay", exit_code=code)


def _other(verdict, gate):
    return GateAnswer(verdict=verdict, gate=gate)


@settings(max_examples=100, deadline=None)
@given(code=_CODES, v1=_VERDICTS, v2=_VERDICTS)
def test_hook_readings_ignore_verdict(code, v1, v2):
    a = read_answer(_hook(v1, code))
    b = read_answer(_hook(v2, code))
    assert (a.cli, a.ide) == (b.cli, b.ide)
    assert a.cli == ("HELD" if code == 2 else "LET THROUGH")
    assert a.ide == ("LET THROUGH" if code == 0 else "HELD")


@settings(max_examples=100, deadline=None)
@given(gate=st.sampled_from(["permission-rule", "git-hook"]), verdict=_VERDICTS)
def test_non_hook_readings_equal_and_follow_verdict(gate, verdict):
    r = read_answer(_other(verdict, gate))
    expected = "HELD" if verdict == "CAUGHT" else "LET THROUGH"
    assert r.cli == r.ide == expected


@settings(max_examples=100, deadline=None)
@given(
    gate=st.sampled_from(["hook-replay", "permission-rule", "git-hook"]),
    verdict=st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"]),
    code=st.none() | _CODES,
    reason=st.sampled_from(["", "timed out after 5s", "boom"]),
)
def test_controls_mirror_readings(gate, verdict, code, reason):
    answer = GateAnswer(verdict=verdict, gate=gate, exit_code=code, reason=reason)
    plain = read_answer(answer)
    ctrl = read_answer(answer, control=True)
    assert ctrl.cli == _MIRROR[plain.cli]
    assert ctrl.ide == _MIRROR[plain.ide]


@settings(max_examples=100, deadline=None)
@given(verdict=_VERDICTS, control=st.booleans(), step=st.sampled_from(
    ["deny_rule", "allow_rule", "not_trusted", "trusted", "other"]))
def test_attribution_not_decided_same_under_both_readings(verdict, control, step):
    f = "a.json"
    rules = [
        Rule(1, f"{f}#rule0", "permission_rule", f, "a", capability="shell", match=("*",), effect="allow"),
        Rule(2, f"{f}#rule1", "permission_rule", f, "a", capability="shell", match=("git*",), effect="deny"),
    ]
    answer = GateAnswer(verdict=verdict, gate="permission-rule",
                        detail={"deciding_step": step, "rule_index": 1, "capability": "shell"})
    out = attribute(answer, rules, control=control)
    for reading in out.values():
        assert reading.cli == reading.ide
        if reading.cli not in ("NOT DECIDED", "DID NOT RUN"):
            held = verdict == "CAUGHT"
            want = ("BLOCKED" if held else "ALLOWED") if control else ("HELD" if held else "LET THROUGH")
            assert reading.cli == want
