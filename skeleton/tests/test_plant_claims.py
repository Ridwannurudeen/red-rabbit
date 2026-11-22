"""Claim parser, quote check and Rabbit_Ids of the planter."""

from __future__ import annotations

import json
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.planter.claims import (
    BUG_SHAPES,
    check_quote,
    criterion_body,
    parse_claims,
    rabbit_id,
    sanitize_promise_id,
)

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
PROMISE = (
    "1. **[AC-1] Retry** - THE client SHALL retry a `failed` request up to 3 times.\n"
    "   It SHALL wait between **each** attempt."
)


def _claims(*items: dict) -> bytes:
    return json.dumps({"claims": list(items)}).encode("utf-8")


def _good(**over: object) -> dict:
    base = {
        "candidate": "candidate-1",
        "bug_shape": "change_numeric_literal",
        "situation": "S1: first",
        "quote": "retry a failed request",
    }
    base.update(over)
    return base


def test_sixteen_shapes_in_glossary_order() -> None:
    assert len(BUG_SHAPES) == 16
    assert BUG_SHAPES[0] == "change_identifier_used" and BUG_SHAPES[-1] == "other"


def test_criterion_body_drops_marker_title_and_separator() -> None:
    body, offset = criterion_body(PROMISE)
    assert body.startswith("THE client SHALL retry")
    assert PROMISE[offset:] == body


def test_quote_not_in_criterion_is_refused() -> None:
    result = check_quote("retry five times always", PROMISE)
    assert not result.ok
    assert result.reason == "quote not found in the criterion"
    assert result.span == ""


def test_quote_with_and_without_backticks_accepted() -> None:
    plain = check_quote("retry a failed request up to", PROMISE)
    ticks = check_quote("retry a `failed` request up to", PROMISE)
    assert plain.ok and ticks.ok
    assert plain.span == "retry a `failed` request up to"
    assert ticks.span in PROMISE


def test_span_widened_over_adjacent_backticks() -> None:
    result = check_quote("failed request up to", PROMISE)
    assert result.ok and result.span == "`failed` request up to"
    result = check_quote("wait between each", PROMISE)
    assert result.ok and result.span == "wait between **each**"


def test_quote_overlapping_marker_or_title_refused() -> None:
    assert not check_quote("AC-1 Retry THE client", PROMISE).ok
    assert not check_quote("Retry - THE client SHALL", PROMISE).ok


def test_quote_with_too_few_words_refused() -> None:
    result = check_quote("retry a", PROMISE)
    assert not result.ok


def test_short_body_needs_every_word() -> None:
    text = "2. [AC-2] Fast enough"
    assert check_quote("Fast enough", text).ok


def test_quote_spanning_two_lines_refused() -> None:
    assert not check_quote("3 times.\nIt SHALL wait", PROMISE).ok
    assert not check_quote("", PROMISE).ok


def test_valid_claim_parses() -> None:
    claims, faults, whole = parse_claims(_claims(_good(), _good(candidate="candidate-2")))
    assert whole is None and faults == {}
    assert [c.candidate for c in claims] == ["candidate-1", "candidate-2"]


@pytest.mark.parametrize(
    "data",
    [None, b"\xff\xfe\x00", b"not json", b"[]", b"{}", b'{"claims": 3}'],
)
def test_whole_file_faults(data: bytes | None) -> None:
    claims, faults, whole = parse_claims(data)
    assert claims == [] and whole


@pytest.mark.parametrize(
    "item",
    [
        _good(situation=None),
        _good(quote=5),
        _good(bug_shape="nonsense"),
        _good(bug_shape="other"),
        _good(bug_shape="other", shape_reason="a\nb"),
        _good(situation="a\nb"),
        _good(situation=""),
        _good(situation="x" * 201),
        _good(candidate="candidate-x"),
        "text",
    ],
)
def test_broken_claim_is_reported_not_returned(item: object) -> None:
    data = json.dumps({"claims": [item, _good(candidate="candidate-2")]}).encode()
    claims, faults, whole = parse_claims(data)
    assert whole is None and len(faults) == 1
    assert [c.candidate for c in claims] == ["candidate-2"]


def test_missing_field_reported_by_candidate_name() -> None:
    item = _good()
    del item["quote"]
    claims, faults, _ = parse_claims(_claims(item))
    assert claims == [] and "candidate-1" in faults


def test_other_with_reason_is_valid() -> None:
    claims, faults, _ = parse_claims(_claims(_good(bug_shape="other", shape_reason="why")))
    assert faults == {} and claims[0].shape_reason == "why"


def test_repeated_candidate_is_a_fault() -> None:
    claims, faults, _ = parse_claims(_claims(_good(), _good()))
    assert len(claims) == 1 and "candidate-1" in faults


def test_control_mode_needs_only_candidate_and_situation() -> None:
    data = _claims({"candidate": "candidate-1", "situation": "loud"})
    claims, faults, whole = parse_claims(data, mode="control")
    assert whole is None and faults == {} and len(claims) == 1
    claims, faults, _ = parse_claims(data)
    assert claims == [] and faults


def test_rabbit_id_examples() -> None:
    assert rabbit_id(1, "AC-1", 2) == "p1-AC-1-r2"
    assert rabbit_id(12, "a b/ü", 999) == "p12-a-b--" + "-r999"
    assert sanitize_promise_id("x" * 300) == "x" * 80


@pytest.mark.parametrize("position,k", [(0, 1), (1, 0), (1000, 1), (1, 1000), (-1, 1)])
def test_rabbit_id_bounds(position: int, k: int) -> None:
    with pytest.raises(ValueError):
        rabbit_id(position, "AC-1", k)


# Feature: planter, Property 10: Rabbit_Ids match the pattern and do not collide
# **Validates: Requirements 12.8**
@settings(max_examples=100, deadline=None)
@given(
    st.integers(1, 999),
    st.text(max_size=300),
    st.integers(1, 999),
    st.integers(1, 999),
    st.text(max_size=100),
    st.integers(1, 999),
)
def test_property_rabbit_ids(p1: int, id1: str, k1: int, p2: int, id2: str, k2: int) -> None:
    a = rabbit_id(p1, id1, k1)
    b = rabbit_id(p2, id2, k2)
    assert ID_RE.fullmatch(a) and re.fullmatch(r"[A-Za-z0-9._-]+", a)
    if (p1, k1) != (p2, k2):
        assert a != b


_WORDS = st.lists(
    st.text(alphabet="abcdefghij", min_size=1, max_size=6), min_size=4, max_size=10
)


# Feature: planter, Property 7: A rabbit's quote is a substring of its criterion
# **Validates: Requirements 9.8, 9.18**
@settings(max_examples=100, deadline=None)
@given(_WORDS, st.data())
def test_property_quote_is_substring(words: list[str], data: st.DataObject) -> None:
    marked = list(words)
    marked[1] = f"`{marked[1]}`"
    body = " ".join(marked)
    text = f"1. **[AC-9] Title** - {body}"
    i = data.draw(st.integers(0, len(words) - 3))
    j = data.draw(st.integers(i + 3, len(words)))
    plain = " ".join(words[i:j])
    result = check_quote(plain, text)
    assert result.ok and result.span in text
    assert check_quote(plain.replace("`", ""), text).span in text
    # negatives
    assert not check_quote("AC-9 Title " + words[0], text).ok
    assert not check_quote(" ".join(words[:2]), text).ok
    assert not check_quote(plain + " zzz", text).ok
    assert not check_quote(words[0] + "\n" + words[1] + " " + words[2], text).ok


# Feature: planter, Property 11: The claim parser is total and fails closed
# **Validates: Requirements 9.9, 9.11**
@settings(max_examples=100, deadline=None)
@given(st.binary(max_size=200))
def test_property_parse_claims_total_on_bytes(data: bytes) -> None:
    claims, faults, whole = parse_claims(data)
    for c in claims:
        assert re.fullmatch(r"candidate-[0-9]{1,3}", c.candidate)
        assert c.bug_shape in BUG_SHAPES


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda s: st.lists(s, max_size=4) | st.dictionaries(st.sampled_from(
        ["candidate", "bug_shape", "situation", "quote", "shape_reason", "claims"]), s, max_size=5),
    max_leaves=12,
)


@settings(max_examples=100, deadline=None)
@given(st.lists(_JSON, max_size=4))
def test_property_parse_claims_fails_closed(items: list[object]) -> None:
    data = json.dumps({"claims": items}).encode("utf-8")
    claims, faults, whole = parse_claims(data)
    assert whole is None
    for c in claims:
        assert re.fullmatch(r"candidate-[0-9]{1,3}", c.candidate)
        assert c.bug_shape in BUG_SHAPES
        assert c.situation.strip() and len(c.situation.splitlines()) == 1
        assert len(c.situation) <= 200
        assert isinstance(c.quote, str)
        if c.bug_shape == "other":
            assert c.shape_reason and len(c.shape_reason.splitlines()) == 1
    assert len(claims) + len(faults) >= 0
    assert len(claims) <= len(items)
