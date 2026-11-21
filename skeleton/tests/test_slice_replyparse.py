"""Properties 4 and 5 of the slice spec: the reply parser.

**Validates: Requirements 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.10, 10.11**
"""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.replyparse import parse_reply
from redrabbit.reviewer import parse_markers

# Characters that never act as a line break for str.splitlines().
_WORD = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=8)
_PAD = st.text(alphabet=" \t", max_size=3)
_IDS = st.from_regex(r"[a-z][a-z0-9-]{0,19}", fullmatch=True)
_PATHS = st.from_regex(r"[A-Za-z0-9_./-]{1,20}", fullmatch=True)
_LINENOS = st.from_regex(r"[0-9]{1,6}", fullmatch=True)
_REASONS = st.from_regex(r"[a-z0-9][a-z0-9 ,.]{0,30}", fullmatch=True).map(str.strip)
_PROSE = st.lists(_WORD, min_size=0, max_size=6).map(" ".join)

_MARKER_PREFIX = "AGENT: red-rabbit-reviewer"


def _marker(rabbit_id: str, verdict: str, reason: str) -> str:
    return f"{_MARKER_PREFIX} {rabbit_id} {verdict}: {reason}"


def _is_marker_line(line: str, rabbit_id: str) -> bool:
    pattern = re.escape(f"{_MARKER_PREFIX} {rabbit_id} ") + r"(CAUGHT|ESCAPED): (.*)"
    m = re.fullmatch(pattern, line)
    return m is not None and bool(m.group(2).strip())


def _is_verdict_line(line: str) -> bool:
    return line == "VERDICT: PASS" or re.fullmatch(
        r"VERDICT: BLOCK (\S+):([0-9]+) (\S.*)", line
    ) is not None


_INVALID_VERDICTS = [
    "VERDICT:",
    "VERDICT: ",
    "VERDICT: pass",
    "VERDICT: PASS extra",
    "VERDICT: BLOCK",
    "VERDICT: BLOCK a.py",
    "VERDICT: BLOCK a.py:12",
    "VERDICT: BLOCK a.py:x reason",
    "VERDICT: BLOCK :3 reason",
    "VERDICT: BLOCK a.py: reason",
    "VERDICT: block a.py:1 reason",
    "VERDICT: MAYBE",
]


@st.composite
def st_reply(draw, rabbit_id: str):
    """A reply built from marker lines, valid and invalid VERDICT lines, prose and blanks."""
    reason = draw(_REASONS)
    other = draw(_IDS.filter(lambda i: not i.startswith(rabbit_id) and not rabbit_id.startswith(i)))
    options = st.one_of(
        st.just(_marker(rabbit_id, "CAUGHT", reason)),
        st.just(_marker(rabbit_id, "ESCAPED", reason)),
        st.just(_marker(other, "CAUGHT", reason)),
        st.just(_marker(rabbit_id, "caught", reason)),
        st.just(_marker(rabbit_id, "CAUGHT", "")),
        st.just("VERDICT: PASS"),
        st.builds(lambda p, n, r: f"VERDICT: BLOCK {p}:{n} {r}", _PATHS, _LINENOS, _REASONS),
        st.sampled_from(_INVALID_VERDICTS),
        _PROSE,
        st.just(""),
    )
    lines = draw(st.lists(st.tuples(_PAD, options, _PAD), max_size=6))
    return "\n".join(f"{a}{b}{c}" for a, b, c in lines)


@settings(max_examples=100, deadline=None)
@given(rabbit_id=_IDS, data=st.data())
def test_property_4_no_answer_without_valid_verdict_line(rabbit_id, data):
    """**Property 4: The reply parser never answers without a valid verdict line**

    **Validates: Requirements 10.4, 10.5, 10.7, 10.11**
    """
    reply = data.draw(st_reply(rabbit_id))
    result = parse_reply(reply, rabbit_id)
    lines = [line.strip() for line in reply.splitlines()]
    has_marker = any(_is_marker_line(line, rabbit_id) for line in lines)
    verdict_lines = [line for line in lines if line.startswith("VERDICT:")]
    has_verdict = bool(verdict_lines) and _is_verdict_line(verdict_lines[-1])

    if result.verdict is not None:
        assert has_marker or has_verdict
    if not has_marker and not has_verdict:
        assert result.verdict is None
        assert result.form is None
        assert "missing or garbled" in result.reason or "garbled" in result.reason
    # Fail closed (open point 6): a malformed last VERDICT: line wins over a marker.
    if verdict_lines and not _is_verdict_line(verdict_lines[-1]):
        assert result.verdict is None
        assert result.form is None


@settings(max_examples=100, deadline=None)
@given(rabbit_id=_IDS, bad=st.sampled_from(_INVALID_VERDICTS), verdict=st.sampled_from(["CAUGHT", "ESCAPED"]), reason=_REASONS)
def test_property_4_malformed_last_verdict_beats_valid_marker(rabbit_id, bad, verdict, reason):
    """**Property 4** fail-closed case of open point 6.

    **Validates: Requirements 10.5, 10.11**
    """
    reply = f"{_marker(rabbit_id, verdict, reason)}\n{bad}\n"
    result = parse_reply(reply, rabbit_id)
    assert result.verdict is None
    assert result.form is None


@settings(max_examples=100, deadline=None)
@given(rabbit_id=_IDS, reply=st.sampled_from([None, "", "   \n\t\n", "prose only", "agent: red-rabbit-reviewer x CAUGHT: r"]))
def test_property_4_empty_and_prose_give_no_verdict(rabbit_id, reply):
    """**Property 4** examples: empty text, prose, wrong case.

    **Validates: Requirements 10.4, 10.7**
    """
    result = parse_reply(reply, rabbit_id)
    assert result.verdict is None
    assert result.form is None
    assert "missing or garbled" in result.reason


def _surround(draw, core: list[str]) -> str:
    """Put ``core`` lines among prose and whitespace without adding verdict or marker lines."""
    out: list[str] = []
    for line in core:
        out.append(draw(_PROSE))
        out.append(draw(_PAD) + line + draw(_PAD))
    out.append(draw(_PROSE))
    return "\n".join(out)


@settings(max_examples=100, deadline=None)
@given(data=st.data(), rabbit_id=_IDS, path=_PATHS, lineno=_LINENOS, reason=_REASONS, passes=st.booleans())
def test_property_5_verdict_form(data, rabbit_id, path, lineno, reason, passes):
    """**Property 5** verdict form: PASS is ESCAPED, BLOCK is CAUGHT with path, line and reason.

    **Validates: Requirements 10.1, 10.2, 10.3**
    """
    final = "VERDICT: PASS" if passes else f"VERDICT: BLOCK {path}:{lineno} {reason}"
    same = "VERDICT: PASS" if passes else f"VERDICT: BLOCK {path}:{lineno} x"
    earlier = data.draw(st.sampled_from([same, "VERDICT: nonsense"]))
    core = [earlier, final] if data.draw(st.booleans()) else [final]
    reply = _surround(data.draw, core)
    result = parse_reply(reply, rabbit_id)
    assert result.form == "verdict"
    assert result.line == final
    if passes:
        assert result.verdict == "ESCAPED"
    else:
        assert result.verdict == "CAUGHT"
        assert result.reason == f"{path}:{lineno} {reason}"


@settings(max_examples=100, deadline=None)
@given(data=st.data(), rabbit_id=_IDS, verdict=st.sampled_from(["CAUGHT", "ESCAPED"]), reason=_REASONS)
def test_property_5_marker_form_matches_parse_markers(data, rabbit_id, verdict, reason):
    """**Property 5** marker form gives what ``parse_markers`` gives.

    **Validates: Requirements 10.6**
    """
    marker = _marker(rabbit_id, verdict, reason)
    reply = _surround(data.draw, [marker])
    expected = parse_markers(reply, [rabbit_id])[rabbit_id]
    result = parse_reply(reply, rabbit_id)
    assert result.verdict == expected.verdict == verdict
    assert result.reason == expected.reason
    assert result.form == "marker"
    assert result.line == expected.line


@settings(max_examples=100, deadline=None)
@given(
    data=st.data(),
    rabbit_id=_IDS,
    marker_verdict=st.sampled_from(["CAUGHT", "ESCAPED"]),
    reason=_REASONS,
    path=_PATHS,
    lineno=_LINENOS,
    passes=st.booleans(),
)
def test_property_5_both_forms(data, rabbit_id, marker_verdict, reason, path, lineno, passes):
    """**Property 5** both forms: agree gives the marker form, differ gives no verdict.

    **Validates: Requirements 10.10**
    """
    marker = _marker(rabbit_id, marker_verdict, reason)
    verdict_line = "VERDICT: PASS" if passes else f"VERDICT: BLOCK {path}:{lineno} {reason}"
    verdict_value = "ESCAPED" if passes else "CAUGHT"
    core = [marker, verdict_line] if data.draw(st.booleans()) else [verdict_line, marker]
    reply = _surround(data.draw, core)
    first = parse_reply(reply, rabbit_id)
    assert first == parse_reply(reply, rabbit_id)
    if marker_verdict == verdict_value:
        assert first.verdict == marker_verdict
        assert first.form == "marker"
        assert first.line == marker
        assert first.reason == reason
    else:
        assert first.verdict is None
        assert first.form is None

# Example tests: conflict shapes and line endings.
_ID = "r1"
_M_CAUGHT = _marker(_ID, "CAUGHT", "breaks it")
_M_ESCAPED = _marker(_ID, "ESCAPED", "fine")
_V_PASS = "VERDICT: PASS"
_V_BLOCK = "VERDICT: BLOCK a.py:3 wrong value"


def _assert_conflict(reply: str) -> None:
    result = parse_reply(reply, _ID)
    assert result.verdict is None
    assert result.form is None
    assert result.conflict is True
    assert "conflicting verdicts" in result.reason


def test_conflict_marker_caught_verdict_pass():
    _assert_conflict(f"{_M_CAUGHT}\n{_V_PASS}\n")


def test_conflict_marker_escaped_verdict_block():
    _assert_conflict(f"{_V_BLOCK}\n{_M_ESCAPED}\n")


def test_conflict_two_verdict_lines():
    _assert_conflict(f"{_V_PASS}\nnotes\n{_V_BLOCK}\n")


def test_conflict_two_marker_lines():
    _assert_conflict(f"{_M_ESCAPED}\nmore\n{_M_CAUGHT}\n")


def test_conflict_marker_not_on_last_lines():
    _assert_conflict(f"{_M_CAUGHT}\n" + "prose\n" * 5 + f"{_V_PASS}\n" + "prose\n" * 5)


def test_conflict_with_trailing_whitespace():
    _assert_conflict(f"  {_M_CAUGHT} \t\n\t{_V_PASS}   \n")


def test_agreeing_duplicates_are_not_a_conflict():
    result = parse_reply(f"{_V_PASS}\n{_V_PASS}\n{_M_ESCAPED}\n", _ID)
    assert (result.verdict, result.form, result.conflict) == ("ESCAPED", "marker", False)


def test_other_rabbit_marker_is_not_a_conflict():
    other = _marker("r2", "CAUGHT", "x")
    assert parse_reply(f"{other}\n{_V_PASS}\n", _ID).verdict == "ESCAPED"


def test_crlf_and_lf_give_the_same_verdict():
    replies = [
        f"working...\n{_V_PASS}\n",
        f"{_V_BLOCK}\n{_M_CAUGHT}\n",
        f"{_M_CAUGHT}\n{_V_PASS}\n",
        f"{_V_PASS}\n{_V_BLOCK}\n",
        f"{_V_BLOCK} \nVERDICT: BLOCK\n",
        "no verdict here\n",
    ]
    for lf in replies:
        crlf = lf.replace("\n", "\r\n")
        cr = lf.replace("\n", "\r")
        assert parse_reply(crlf, _ID) == parse_reply(lf, _ID) == parse_reply(cr, _ID)
        assert parse_reply(lf.rstrip("\n"), _ID) == parse_reply(lf, _ID)
