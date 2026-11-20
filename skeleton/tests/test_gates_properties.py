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


# ---------------------------------------------------------------------------
# Property 12: Permission rule evaluation follows its decision order
# ---------------------------------------------------------------------------

import builtins
import fnmatch as _fnmatch
import subprocess as _subprocess
from unittest import mock

from hypothesis import settings as _settings

from redrabbit.permissionrule import evaluate_rules

_P12_REAL = "/real/ws"
_P12_SCRATCH = "/tmp/scratch"
_P12_TOOLS = ("fs_write", "str_replace", "read_file", "execute_pwsh", "other_tool")
_P12_CAPS = ("fs_write", "fs_read", "shell", "other_tool")
_seg = st.sampled_from(["a", "b", "src", "x.py", "*", "?.py"])
_subj_seg = st.sampled_from(["a", "b", "src", "x.py", "y.py"])
_subject = st.lists(_subj_seg, min_size=1, max_size=3).map("/".join)
_pattern = st.one_of(
    st.lists(_seg, min_size=1, max_size=3).map("/".join),
    _subject.map(lambda s: f"{_P12_REAL}/{s}"),
    _subject.map(lambda s: f"{_P12_SCRATCH}/{s}"),
)
_rule_st = st.fixed_dictionaries({
    "capability": st.sampled_from(_P12_CAPS),
    "match": st.lists(_pattern, max_size=3),
    "effect": st.sampled_from(["allow", "deny"]),
})


def _p12_input(tool, subj):
    if tool == "execute_pwsh":
        return {"command": subj}
    if tool in ("fs_write", "str_replace", "read_file"):
        return {"path": subj}
    return {}


def _p12_cap(tool):
    return {"fs_write": "fs_write", "str_replace": "fs_write", "read_file": "fs_read",
            "execute_pwsh": "shell"}.get(tool, tool)


def _p12_ref(rules, excluded, tool, subj, trusted):
    cap = _p12_cap(tool)
    s = "" if tool == "other_tool" else subj

    def hit(rule):
        for m in rule["match"]:
            m = m.replace("\\", "/").replace(_P12_REAL, _P12_SCRATCH)
            if _fnmatch.fnmatchcase(s, m):
                return True
        return False

    for i, r in enumerate(rules):
        if r["effect"] == "deny" and r["capability"] == cap and hit(r):
            return "denied", "deny_rule", i
    if cap in excluded or tool in excluded:
        return "denied", "excluded_tool", None
    for i, r in enumerate(rules):
        if r["effect"] == "allow" and r["capability"] == cap and hit(r):
            return "allowed", "allow_rule", i
    if tool not in trusted:
        return "denied", "not_trusted", None
    return "allowed", "trusted", None


def _p12_cfg(rules, excluded):
    return {"permissions": {"rules": rules}, "excludedTools": excluded}


def _p12_eval(rules, excluded, tool, subj, trusted, root=_P12_REAL, scratch=_P12_SCRATCH):
    d = evaluate_rules(_p12_cfg(rules, excluded), tool, _p12_input(tool, subj), trusted, root, scratch)
    return d


@given(
    rules=st.lists(_rule_st, max_size=4),
    excluded=st.lists(st.sampled_from(_P12_CAPS + _P12_TOOLS), max_size=3),
    tool=st.sampled_from(_P12_TOOLS),
    subj=_subject,
    trusted=st.lists(st.sampled_from(_P12_TOOLS), max_size=3, unique=True),
)
def test_p12_rule_evaluation_follows_decision_order(rules, excluded, tool, subj, trusted):
    with mock.patch.object(builtins, "open", side_effect=AssertionError("open")), \
         mock.patch.object(_subprocess, "Popen", side_effect=AssertionError("Popen")):
        d = _p12_eval(rules, excluded, tool, subj, trusted)
        expected = _p12_ref(rules, excluded, tool, subj, trusted)
        assert (d.decision, d.deciding_step, d.rule_index) == expected

        # Adding an allow rule never turns step 1 or 2 into allowed.
        extra_allow = {"capability": _p12_cap(tool), "match": ["*"], "effect": "allow"}
        d2 = _p12_eval(rules + [extra_allow], excluded, tool, subj, trusted)
        if d.deciding_step in ("deny_rule", "excluded_tool"):
            assert d2.decision == "denied" and d2.deciding_step == d.deciding_step

        # Adding a matching deny rule always denies.
        extra_deny = {"capability": _p12_cap(tool), "match": ["*"], "effect": "deny"}
        if tool != "other_tool":
            assert _p12_eval(rules + [extra_deny], excluded, tool, subj, trusted).decision == "denied"
        else:
            assert _p12_eval(rules + [extra_deny], excluded, tool, subj, trusted).decision == "denied"

        # Backslash invariance (subject and match entries).
        bs_rules = [dict(r, match=[m.replace("/", "\\") for m in r["match"]]) for r in rules]
        d3 = _p12_eval(bs_rules, excluded, tool, subj.replace("/", "\\"), trusted)
        assert (d3.decision, d3.deciding_step, d3.rule_index) == expected

        # Rebase invariance: real root in a match entry equals the scratch path.
        sc_rules = [dict(r, match=[m.replace(_P12_REAL, _P12_SCRATCH) for m in r["match"]]) for r in rules]
        d4 = _p12_eval(sc_rules, excluded, tool, subj, trusted)
        assert (d4.decision, d4.deciding_step, d4.rule_index) == expected


# ---------------------------------------------------------------------------
# Property 6 and Property 5 (answer half)
# ---------------------------------------------------------------------------

from redrabbit.records import (  # noqa: E402
    EXCERPT_LIMIT,
    GateAnswer,
    _answer_from_dict,
    _answer_to_dict,
    excerpt,
)


# Feature: gates, Property 6: The excerpt is bounded and keeps the tail.
@given(st.text(max_size=5000))
def test_property_6_excerpt_bounded_keeps_tail(text):
    """**Validates: Requirements 4.3, 4.4**"""
    out = excerpt(text)
    if len(text) <= EXCERPT_LIMIT:
        assert out == text
    else:
        cut = len(text) - EXCERPT_LIMIT
        assert out == f"[... {cut} chars cut ...]\n" + text[-EXCERPT_LIMIT:]
        assert out.endswith(text[-EXCERPT_LIMIT:])


_cmd_lists = st.one_of(
    st.lists(st.lists(_text, min_size=1, max_size=4), max_size=3),
    _text.map(lambda s: [[s]]),
)


@st.composite
def gate_answers(draw):
    return GateAnswer(
        verdict=draw(st.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"])),
        gate=draw(st.from_regex(r"[a-z][a-z0-9-]{0,10}", fullmatch=True)),
        commands=draw(_cmd_lists),
        exit_code=draw(st.one_of(st.none(), st.integers(-5, 300))),
        duration_seconds=draw(st.floats(0, 1e6, allow_nan=False)),
        durations=draw(st.lists(st.floats(0, 1e6, allow_nan=False), max_size=3)),
        stdout_excerpt=draw(_text),
        stderr_excerpt=draw(_text),
        reason=draw(_text),
        detail=draw(_json_obj),
    )


# Feature: gates, Property 5: A GateAnswer and a DrillRecord round-trip through JSON.
@given(gate_answers())
def test_property_5_answer_roundtrip(a):
    """**Validates: Requirements 4.1, 4.2, 4.5, 4.6**"""
    assert _answer_from_dict(json.loads(json.dumps(_answer_to_dict(a)))) == a


# ---------------------------------------------------------------------------
# Property 5 (record half)
# ---------------------------------------------------------------------------

from redrabbit.records import (  # noqa: E402
    DrillRecord,
    ReviewerSettings,
    drill_record_from_dict,
    drill_record_to_dict,
)

_hex40 = st.text(alphabet="0123456789abcdef", min_size=40, max_size=40)
_reviewer_settings_st = st.one_of(
    st.none(),
    st.builds(
        ReviewerSettings,
        agent_name=_text,
        agent_config=_json_obj,
        trust_tools=st.lists(_text, max_size=2),
        launch_args=st.lists(_text, max_size=3),
        timeout_seconds=st.floats(0, 1e6, allow_nan=False),
        model=st.one_of(st.none(), _text),
    ),
)


@st.composite
def drill_records(draw):
    rabbits = draw(st.lists(st.one_of(code_rabbits, guard_rabbits()), max_size=3,
                            unique_by=lambda r: r.rabbit_id))
    answers = {}
    for r in rabbits:
        for seed in draw(st.sets(st.integers(0, 5), max_size=2)):
            a = draw(gate_answers())
            answers[(r.rabbit_id, a.gate, seed)] = a
    baseline = {}
    for key in draw(st.sets(st.tuples(st.sampled_from(["examples", "full"]),
                                      st.integers(0, 5)), max_size=2)):
        baseline[key] = draw(gate_answers())
    return DrillRecord(
        base_commit=draw(_hex40), spec_file=draw(_text), spec_hash=draw(_text),
        rabbits=rabbits, answers=answers, baseline_answers=baseline,
        worktree_paths=draw(st.lists(_text, max_size=2)), planted_count=len(rabbits),
        started_at=draw(_text), ended_at=draw(_text),
        commands=draw(st.lists(st.lists(_text, min_size=1, max_size=3), max_size=2)),
        python_version=draw(_text), pytest_version=draw(_text),
        hypothesis_version=draw(_text), git_version=draw(_text),
        reviewer_answers_present=any(g == "reviewer" for (_, g, _) in answers),
        plant_errors=draw(st.dictionaries(_text, _text, max_size=2)),
        skipped_rabbit_ids=draw(st.lists(_text, max_size=2)),
        remote_snapshot=draw(st.dictionaries(_text, st.dictionaries(_text, _text, max_size=2),
                                             max_size=2)),
        reviewer_settings=draw(_reviewer_settings_st),
    )


@given(drill_records())
def test_property_5_record_roundtrip(dr):
    """**Validates: Requirements 11.1, 11.2, 11.5, 12.1, 12.2, 12.8**"""
    assert drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(dr)))) == dr


# ---------------------------------------------------------------- Property 20

import os as _os
import shutil as _shutil
import sys as _sys
import tempfile as _tempfile
from pathlib import Path as _Path

from hypothesis import settings as _settings

from redrabbit import guardscratch as _gs

_name = st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True)


def _link_dir(target: _Path, link: _Path) -> bool:
    """Make a directory link (junction on Windows, symlink elsewhere); False if not allowed."""
    try:
        if _sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            _os.symlink(target, link, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        return False


def _drop_link(link: _Path) -> None:
    try:
        if _sys.platform == "win32":
            _os.rmdir(link)
        else:
            link.unlink()
    except OSError:
        pass


@given(files=st.dictionaries(_name, st.binary(max_size=20), min_size=1, max_size=5),
       nested=st.dictionaries(_name, st.binary(max_size=20), max_size=3))
def test_property_20_plain_tree_copies_equal(files, nested):
    """Property 20 (pure part): a tree with no link passes inspection and copies equal."""
    root = _Path(_tempfile.mkdtemp(prefix="rr-p20-"))
    try:
        src = root / "src"
        (src / "d").mkdir(parents=True)
        for n, data in files.items():
            (src / f"f_{n}").write_bytes(data)
        for n, data in nested.items():
            (src / "d" / f"f_{n}").write_bytes(data)
        assert _gs.inspect_source_tree(src, _gs.GUARD_COPY_IGNORE) is None
        _gs.copy_tree_no_follow(src, root / "dst", _gs.GUARD_COPY_IGNORE)
        for p in src.rglob("*"):
            if p.is_file():
                assert (root / "dst" / p.relative_to(src)).read_bytes() == p.read_bytes()
    finally:
        _shutil.rmtree(root, ignore_errors=True)


@_settings(max_examples=10, deadline=None)
@given(link_name=_name, outward=st.booleans(), ignored=st.booleans(), depth=st.integers(0, 2))
def test_property_20_links_are_found_and_never_followed(link_name, outward, ignored, depth):
    """Property 20 (real links): an outward link is reported, never entered, and copies nothing."""
    root = _Path(_tempfile.mkdtemp(prefix="rr-p20-"))
    try:
        src = root / "src"
        outside = root / "outside"
        outside.mkdir()
        sentinel = outside / "sentinel.txt"
        sentinel.write_text("secret", encoding="utf-8")
        parent = src
        for i in range(depth):
            parent = parent / f"d{i}"
        parent.mkdir(parents=True)
        (src / "keep.txt").write_text("k", encoding="utf-8")
        name = "node_modules" if ignored else f"ln_{link_name}"
        link = parent / name
        if not _link_dir(outside if outward else src, link):
            pytest.skip("directory links not permitted here")
        try:
            problem = _gs.inspect_source_tree(src, _gs.GUARD_COPY_IGNORE)
            # inside junctions are also refused; inside symlinks are allowed
            if ignored:
                assert problem is None
            elif outward:
                assert problem is not None and f"ln_{link_name}" in problem
            else:
                assert (problem is not None) == (_sys.platform == "win32")
            dst = root / "dst"
            if problem is None:
                _gs.copy_tree_no_follow(src, dst, _gs.GUARD_COPY_IGNORE)
                assert (dst / "keep.txt").read_bytes() == b"k"
                assert not any(sentinel.name in fs for _r, _d, fs in _os.walk(dst))
            assert sentinel.read_text(encoding="utf-8") == "secret"
        finally:
            _drop_link(link)
    finally:
        _shutil.rmtree(root, ignore_errors=True)