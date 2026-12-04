"""Properties of the whole check through the real worker (spec live-redaction-check, R-2, R-3, R-11).

Each example starts a subprocess, so every test here uses ``max_examples=10``. The engine-level properties (many
more examples, no process) are in the two ``trace`` files.
"""

from __future__ import annotations

import json

from hypothesis import given, settings
from hypothesis import strategies as st

import rcsupport  # noqa: F401
from livedrill import redactioncheck as rc

WALL = 30.0
PIECES = ["hello", "README.md", "/etc/hosts", "a@b.example", "credits", "12", "3.5", "<path>", "[x]", "fixtureuser", "Grace",
          "Hopper", "zqxvjkwp", "password:", "(", ")", ",", "\t", "\u00e9", "\U0001F600", "src/a.py", "Dr.", "van"]


@st.composite
def requests(draw):
    parts = draw(st.lists(st.sampled_from(PIECES) | st.text(max_size=5).filter(lambda s: "\ud800" not in s), max_size=12))
    seps = draw(st.lists(st.sampled_from([" ", " ", "\n", "\r\n", "  ", "\n\n", ""]), min_size=len(parts), max_size=len(parts)))
    return draw(st.sampled_from(rc.PROFILES)), "".join(p + s for p, s in zip(parts, seps))


def answer(profile, text):
    reply = rc.handle(json.dumps({"profile": profile, "text": text}).encode("utf-8"), wall=WALL)
    return reply, json.loads(reply.body)


@settings(max_examples=10, deadline=None)
@given(requests())
def test_every_range_is_inside_the_text_and_the_output_and_ordered(request):
    profile, text = request
    reply, payload = answer(profile, text)
    assert reply.status == 200 and payload["ok"] is True
    output = payload["output"]
    assert (output is None) == (not payload["publishable"])
    source_edge = output_edge = 0
    for change in payload["changes"]:
        a, b = change["source_range"]
        assert 0 <= a <= b <= len(text)
        if change["kind"] == "refusal":
            assert output is None and change["output_range"] is None and (a, b) == (0, len(text))
            continue
        assert source_edge <= a and (a < b or change["kind"] == "truncation")
        c, d = change["output_range"]
        assert output_edge <= c <= d <= len(output)
        source_edge, output_edge = b, d


@settings(max_examples=10, deadline=None)
@given(requests())
def test_the_site_output_outside_the_changes_is_the_text_outside_the_spans(request):
    _, text = request
    reply, payload = answer("site-report", text)
    assert reply.status == 200
    if not payload["publishable"]:
        return
    output, kept_source, kept_output, s_edge, o_edge = payload["output"], [], [], 0, 0
    for change in payload["changes"]:
        (a, b), (c, d) = change["source_range"], change["output_range"]
        kept_source.append(text[s_edge:a])
        kept_output.append(output[o_edge:c])
        s_edge, o_edge = b, d
    kept_source.append(text[s_edge:])
    kept_output.append(output[o_edge:])
    assert kept_source == kept_output


@settings(max_examples=10, deadline=None)
@given(requests())
def test_a_published_site_output_is_a_fixed_point_of_the_site_check(request):
    _, text = request
    reply, payload = answer("site-report", text)
    if payload["publishable"]:
        again, second = answer("site-report", payload["output"])
        assert again.status == 200 and second["output"] == payload["output"] and second["changes"] == []


@settings(max_examples=10, deadline=None)
@given(requests())
def test_the_whole_answer_holds_no_text_but_the_verified_output(request):
    profile, text = request
    _, payload = answer(profile, text)
    body = dict(payload)
    output = body.pop("output")
    assert output is None or isinstance(output, str)
    for change in body["changes"]:
        assert set(change) == {"kind", "source_range", "output_range"}
        assert all(isinstance(n, int) for n in change["source_range"])
    assert all(finding in rc.SHIFT_FINDINGS or rc._CONSTRUCT.fullmatch(finding) for finding in body["findings"])
    # findings and change kinds are the fixed vocabulary, so a long distinctive text never appears in them
    assert not any(len(part) > 40 for part in body["findings"])
