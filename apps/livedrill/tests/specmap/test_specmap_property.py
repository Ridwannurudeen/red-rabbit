"""Property tests of the spec map against the real parser (spec live-spec-map)."""

from __future__ import annotations

import json
import re

from hypothesis import given, settings
from hypothesis import strategies as st

from livedrill import specmap
from redrabbit.mapview import criteria_payload, criteria_view
from redrabbit.parser import parse_requirements

_BREAK = re.compile(r"(\r\n|\r|\n)")

PIECES = st.sampled_from([
    "### Requirement 1", "### Requirement 2", "#### Acceptance Criteria", "## Acceptance Criteria",
    "## Other", "---", "", "   ", "1. one", "2. two", "1. **[AC-1] dup**", "2. **[AC-1] dup**", "3. [X] bare",
    "   continuation", "\tcontinuation", "stray line", "10. ten", "1.", "\u00e9\u4e2d\u6587 1. not a criterion",
])
TEXTS = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"), max_size=30)
LINES = st.lists(st.one_of(PIECES, TEXTS), max_size=40)
ENDINGS = st.sampled_from(["\n", "\r\n", "\r"])


@st.composite
def documents(draw):
    lines = draw(LINES)
    out = []
    for i, line in enumerate(lines):
        out.append(line)
        if i < len(lines) - 1 or draw(st.booleans()):
            out.append(draw(ENDINGS))
    return "".join(out)


def source_range(text: str, source_line: int, end_line: int) -> str:
    """The exact text of lines ``source_line``..``end_line`` with their own line endings between."""
    parts = _BREAK.split(text)
    lines, endings = parts[0::2], parts[1::2] + [""]
    chosen = range(source_line - 1, end_line)
    return "".join(lines[i] + (endings[i] if i < end_line - 1 else "") for i in chosen)


@settings(max_examples=200, deadline=None)
@given(documents())
def test_projection_matches_the_parser_and_rebuilds_every_promise_text(text):
    result = parse_requirements(text)
    payload = criteria_payload(criteria_view(result))
    assert len(payload["promises"]) == len(result.promises)
    last = len(_BREAK.split(text)[0::2])
    for n, (row, promise) in enumerate(zip(payload["promises"], result.promises), start=1):
        assert (row["ordinal"], row["id"], row["source_line"]) == (n, promise.id, promise.source_line)
        assert 1 <= row["source_line"] <= row["end_line"] <= last
        assert source_range(text, row["source_line"], row["end_line"]) == promise.text
    assert [(w["message"], w["lines"]) for w in payload["warnings"]] == [
        (w.message, w.lines) for w in result.warnings
    ]
    json.dumps(payload)


@settings(max_examples=10, deadline=None)
@given(documents())
def test_the_limited_worker_returns_what_the_real_parser_gives(text):
    reply = specmap.handle(json.dumps({"requirements": text}).encode("utf-8"), wall=30.0)
    if reply.status == 422:  # a budget of the page, never a wrong map
        assert json.loads(reply.body)["error"] == "over_limit"
        return
    assert reply.status == 200
    assert json.loads(reply.body) == criteria_payload(criteria_view(parse_requirements(text)))
