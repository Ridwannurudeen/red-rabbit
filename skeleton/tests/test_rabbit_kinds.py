"""Tests for the two rabbit kinds and the layer-aware codec (Requirements 1 and 2)."""

from __future__ import annotations

import copy
import json

import pytest

from redrabbit.records import (
    CAPTURED_TOOL_NAMES,
    GIT_HOOK_NAMES,
    PROBE_KINDS,
    PROBE_KINDS_BY_LAYER,
    TARGET_LAYERS,
    CodeRabbit,
    GuardRabbit,
    Rabbit,
    ScratchEdit,
    rabbit_from_dict,
    rabbit_to_dict,
)


def hook_payload(tool: str = "fs_write") -> dict:
    return {
        "hook_event_name": "preToolUse",
        "cwd": "/ws",
        "session_id": "s1",
        "tool_name": tool,
        "tool_input": {"path": "a.txt"},
    }


def git_payload() -> dict:
    return {"args": ["origin"], "stdin": ""}


def guard(layer="workspace_hook", probe="forbidden_action", **kw) -> GuardRabbit:
    if layer == "git_hook":
        base = dict(target_id="pre-commit", payload=git_payload())
    else:
        tool = "mystery_tool" if probe == "unknown_tool" else "fs_write"
        base = dict(target_id="guard", payload=hook_payload(tool))
    base.update(kw)
    return GuardRabbit(
        rabbit_id="g1", promise_id="p1", claim="blocks it", target_layer=layer,
        probe_kind=probe, **base,
    )


def roundtrip(r):
    return rabbit_from_dict(json.loads(json.dumps(rabbit_to_dict(r))))


def code() -> CodeRabbit:
    return CodeRabbit("r1", "p1", "diff", "ab12", "claim", "sit", "planted")


def bad(r_or_dict, match=None):
    d = r_or_dict if isinstance(r_or_dict, dict) else rabbit_to_dict(r_or_dict)
    with pytest.raises(ValueError, match=match):
        rabbit_from_dict(d)


def test_alias_and_kind_written():
    assert Rabbit is CodeRabbit
    assert rabbit_to_dict(code())["kind"] == "code"
    assert rabbit_to_dict(guard())["kind"] == "guard"


def test_code_rabbit_without_kind_and_old_file():
    d = rabbit_to_dict(code())
    del d["kind"]
    assert rabbit_from_dict(d) == code()


def test_unknown_kind_raises():
    d = rabbit_to_dict(code())
    d["kind"] = "bunny"
    bad(d, "bunny")


@pytest.mark.parametrize("layer", TARGET_LAYERS)
@pytest.mark.parametrize("probe", PROBE_KINDS)
def test_layer_probe_pairs(layer, probe):
    if layer == "git_hook":
        r = guard(layer, probe if probe in PROBE_KINDS_BY_LAYER[layer] else "forbidden_action")
    else:
        r = guard(layer, probe if probe in PROBE_KINDS_BY_LAYER[layer] else "forbidden_action")
    d = rabbit_to_dict(r)
    d["probe_kind"] = probe
    if probe == "unknown_tool" and layer != "git_hook":
        d["payload"]["tool_name"] = "mystery_tool"
    if probe in PROBE_KINDS_BY_LAYER[layer]:
        assert rabbit_from_dict(d).probe_kind == probe
    else:
        bad(d, f"{probe}.*{layer}")


def test_good_roundtrips():
    for layer in TARGET_LAYERS:
        r = guard(layer, scratch_edits=[ScratchEdit("replace_text", "a/b.txt", "x", "y"),
                                        ScratchEdit("delete", "c.json")])
        assert roundtrip(r) == r


def test_missing_and_unknown_layer():
    d = rabbit_to_dict(guard())
    d["target_layer"] = "nope"
    bad(d, "nope")
    del d["target_layer"]
    bad(d, "target_layer")


def test_unknown_probe_kind_named():
    d = rabbit_to_dict(guard())
    d["probe_kind"] = "zzz"
    bad(d, "zzz")


@pytest.mark.parametrize("name", GIT_HOOK_NAMES)
def test_each_git_hook_name(name):
    assert roundtrip(guard("git_hook", target_id=name)).target_id == name


def test_bad_git_hook_name_and_payload():
    bad(guard("git_hook", target_id="post-commit"), "post-commit")
    bad(guard("git_hook", payload={"args": [], "stdin": "", "extra": 1}))
    bad(guard("git_hook", payload={"args": [1], "stdin": ""}))
    bad(guard("git_hook", payload={"args": []}))


def test_hook_payload_rules():
    p = hook_payload()
    del p["session_id"]
    bad(guard(payload=p))
    bad(guard(payload=dict(hook_payload(), tool_name="")))
    bad(guard(payload=dict(hook_payload(), tool_input=[])))
    # unknown_tool needs a name outside the captured set; others need one inside
    bad(guard(probe="unknown_tool", payload=hook_payload("fs_write")))
    bad(guard(probe="forbidden_action", payload=hook_payload("mystery")))
    for tool in CAPTURED_TOOL_NAMES:
        assert roundtrip(guard(payload=hook_payload(tool))).payload["tool_name"] == tool


def test_id_claim_expected():
    bad(dict(rabbit_to_dict(guard()), rabbit_id="-bad"))
    bad(dict(rabbit_to_dict(guard()), claim="a\nb"))
    bad(dict(rabbit_to_dict(guard()), expected="escaped"))


@pytest.mark.parametrize(
    "edit",
    [
        {"op": "chmod", "path": "a", "old": "", "new": ""},
        {"op": "delete", "path": "", "old": "", "new": ""},
        {"op": "delete", "path": "/abs", "old": "", "new": ""},
        {"op": "delete", "path": "C:\\x", "old": "", "new": ""},
        {"op": "delete", "path": "a/../b", "old": "", "new": ""},
        {"op": "replace_text", "path": "a", "old": "", "new": "x"},
    ],
)
def test_bad_scratch_edits(edit):
    d = copy.deepcopy(rabbit_to_dict(guard()))
    d["scratch_edits"] = [edit]
    bad(d)
