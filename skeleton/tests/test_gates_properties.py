"""Property tests for the gates spec."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, strategies as st

from redrabbit.records import (
    CAPTURED_TOOL_NAMES,
    GIT_HOOK_NAMES,
    PROBE_KINDS,
    PROBE_KINDS_BY_LAYER,
    TARGET_LAYERS,
    CodeRabbit,
    GuardRabbit,
    ScratchEdit,
    rabbit_from_dict,
    rabbit_to_dict,
)

_text = st.text(max_size=20)
_line = st.text(
    alphabet=st.characters(blacklist_characters="\r\n", blacklist_categories=("Cs",)),
    max_size=30,
)
_id = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,20}", fullmatch=True)
_json_leaf = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False, allow_infinity=False), _text
)
_json = st.recursive(
    _json_leaf,
    lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(_text, c, max_size=3)),
    max_leaves=6,
)
_json_obj = st.dictionaries(_text, _json, max_size=3)

_rel_path = st.lists(st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,8}", fullmatch=True),
                     min_size=1, max_size=3).filter(lambda p: ".." not in p).map("/".join)


@st.composite
def _edits(draw):
    out = []
    for _ in range(draw(st.integers(0, 3))):
        if draw(st.booleans()):
            out.append(ScratchEdit("delete", draw(_rel_path)))
        else:
            out.append(ScratchEdit("replace_text", draw(_rel_path),
                                   draw(st.text(min_size=1, max_size=10)), draw(_text)))
    return out


code_rabbits = st.builds(
    CodeRabbit,
    rabbit_id=_id,
    promise_id=_text,
    patch=_text,
    patch_id=st.from_regex(r"[0-9a-f]{1,40}", fullmatch=True),
    claim=_line,
    situation=_text,
    status=st.sampled_from(["planted", "witnessed", "failed"]),
)


@st.composite
def guard_rabbits(draw):
    layer = draw(st.sampled_from(TARGET_LAYERS))
    probe = draw(st.sampled_from(PROBE_KINDS_BY_LAYER[layer]))
    if layer == "git_hook":
        target_id = draw(st.sampled_from(GIT_HOOK_NAMES))
        payload = {"args": draw(st.lists(_text, max_size=3)), "stdin": draw(_text)}
    else:
        target_id = draw(_text)
        if probe == "unknown_tool":
            tool = draw(st.text(min_size=1, max_size=10).filter(
                lambda s: s not in CAPTURED_TOOL_NAMES))
        else:
            tool = draw(st.sampled_from(CAPTURED_TOOL_NAMES))
        payload = draw(_json_obj)
        payload.update(hook_event_name=draw(_text), cwd=draw(_text), session_id=draw(_text),
                       tool_name=tool, tool_input=draw(_json_obj))
    return GuardRabbit(
        rabbit_id=draw(_id), promise_id=draw(_text), claim=draw(_line),
        target_layer=layer, target_id=target_id, payload=payload, probe_kind=probe,
        scratch_edits=draw(_edits()),
    )


def _roundtrip(r):
    return rabbit_from_dict(json.loads(json.dumps(rabbit_to_dict(r))))


# Feature: gates, Property 3: The rabbit codec round-trips both kinds.
@given(st.one_of(code_rabbits, guard_rabbits()))
def test_property_3_rabbit_roundtrip(r):
    """**Validates: Requirements 2.1, 2.2, 2.5**"""
    assert _roundtrip(r) == r


@given(code_rabbits)
def test_property_3_dropped_kind_loads_as_code(r):
    """**Validates: Requirements 2.2, 2.3**"""
    d = rabbit_to_dict(r)
    del d["kind"]
    assert rabbit_from_dict(d) == r


@given(guard_rabbits(), st.sampled_from(PROBE_KINDS))
def test_property_3_unaccepted_pair_raises(r, probe):
    """**Validates: Requirements 1.14, 1.15**"""
    if probe in PROBE_KINDS_BY_LAYER[r.target_layer]:
        return
    d = rabbit_to_dict(r)
    d["probe_kind"] = probe
    with pytest.raises(ValueError):
        rabbit_from_dict(d)
