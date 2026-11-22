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


# ---------------------------------------------------------------------------
# Hook-replay pure helpers: Properties 8, 14 and 16
# ---------------------------------------------------------------------------

import sys as _sys2
from pathlib import Path as _Path2

from redrabbit import hookreplay as _hr

_WH_KINDS = ("forbidden_action", "unknown_tool", "empty_input", "malformed_json", "deep_json",
             "missing_interpreter", "missing_script", "deleted_config")
_token_text = st.text(alphabet=st.sampled_from(list("ab ${workspace}/\\")), max_size=20)
_token_json = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(), _token_text),
    lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(_token_text, c, max_size=3)),
    max_leaves=6,
)


def _reference_substitute(value, scratch):
    """Independent model: rebuild strings by splitting on the token."""
    if isinstance(value, str):
        return scratch.join(value.split("${workspace}"))
    if isinstance(value, dict):
        return {k: _reference_substitute(v, scratch) for k, v in value.items()}
    if isinstance(value, list):
        return [_reference_substitute(v, scratch) for v in value]
    return value


def _max_depth(text):
    depth = best = 0
    for ch in text:
        if ch in "[{":
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth -= 1
    return best


# Feature: gates, Property 8: Stdin rendering and token substitution follow the probe kind.
@given(
    tool_input=st.dictionaries(_token_text, _token_json, max_size=3),
    probe=st.sampled_from(_WH_KINDS),
    scratch=st.text(alphabet=st.sampled_from(list("xy/\\ :")), min_size=1, max_size=15),
)
def test_property_8_stdin_and_tokens(tool_input, probe, scratch):
    """**Validates: Requirements 7.2, 7.3, 7.4, 7.5, 6.6**"""
    tool = "mcp_x" if probe == "unknown_tool" else "fs_write"
    payload = {"hook_event_name": "PreToolUse", "cwd": "${workspace}", "session_id": "s",
               "tool_name": tool, "tool_input": tool_input}
    r = GuardRabbit("r", "p", "c", "workspace_hook", "g", payload, probe)
    sub = _hr.substitute_token(payload, scratch)
    assert sub == _reference_substitute(payload, scratch)
    assert _hr.substitute_token("no token", scratch) == "no token"
    text = _hr.render_stdin(r, scratch)
    full = json.dumps(sub)
    if probe == "empty_input":
        assert text == ""
    elif probe == "malformed_json":
        assert full.startswith(text) and text != full
        with pytest.raises(ValueError):
            json.loads(text)
    elif probe == "deep_json":
        assert _max_depth(text) >= _hr.DEEP_NESTING_DEPTH
        assert text.count("[") == _hr.DEEP_NESTING_DEPTH == text.count("]")
        assert text.startswith(json.dumps({k: v for k, v in sub.items() if k != "tool_input"})[:-1])
    else:
        assert json.loads(text) == sub


_LITERALS = ("fs_write", "read_file", "execute_pwsh", "str_replace", "mcp_thing", "write_x")
# Entries that always carry an open point: regex features the documentation does not define.
_UNSUPPORTED = (".*", "fs_(write", "[a-z]+")


@st.composite
def _matcher_parts(draw):
    parts = []
    for _ in range(draw(st.integers(1, 4))):
        kind = draw(st.sampled_from(("builtin", "at", "lit", "start", "end", "both", "bad")))
        name = draw(st.sampled_from(_LITERALS))
        if kind == "builtin":
            parts.append(("builtin", "@builtin", None))
        elif kind == "at":
            parts.append(("at", draw(st.sampled_from(("@mcp", "@postgres/query"))), None))
        elif kind == "lit":
            parts.append(("lit", name, name))
        elif kind == "start":
            parts.append(("start", "^" + name[:3], name[:3]))
        elif kind == "end":
            parts.append(("end", name[-3:] + "$", name[-3:]))
        elif kind == "both":
            parts.append(("both", f"^{name}$", name))
        else:
            parts.append(("bad", draw(st.sampled_from(_UNSUPPORTED)), None))
    return parts


# Feature: gates, Property 14: A hook that Kiro would not fire is not run.
@given(
    parts=_matcher_parts(),
    tool=st.one_of(st.sampled_from(CAPTURED_TOOL_NAMES + ("mcp_thing", "write_x", "tool_load")),
                   st.from_regex(r"[a-z_]{1,10}", fullmatch=True)),
)
def test_property_14_matcher_matches_reference(parts, tool):
    """**Validates: Requirements 6.9, 6.10, 6.11, 6.12, 6.13, 6.15, 6.17**"""
    matcher = "|".join(p[1] for p in parts)
    got = _hr.matcher_matches(matcher, tool)
    builtin = tool in _hr.BUILTIN_TOOLS
    mcp = tool.startswith("mcp_")

    def hit(kind, text, core):
        """True, False, or None for an open point."""
        if kind == "builtin":
            return True if builtin else (False if mcp else None)
        if kind == "at":
            if text == "@mcp":
                return mcp  # an ID without the mcp_ prefix is never an MCP tool
            if not mcp or not tool.startswith("mcp_postgres_"):
                return False
            return None
        if kind == "bad":
            return None
        if kind == "lit":
            return core in tool
        if kind == "start":
            return tool[: len(core)] == core
        if kind == "end":
            return tool[len(tool) - len(core):] == core and len(tool) >= len(core)
        return tool == core

    results = [hit(*p) for p in parts]
    if any(r is True for r in results):
        assert got is True
    elif any(r is None for r in results):
        first = next(p for p, r in zip(parts, results) if r is None)
        assert got == f"unsupported:{first[1]}"
    else:
        assert got is False

@given(tool=st.text(min_size=0, max_size=12), blank=st.sampled_from([None, "", "*"]))
def test_property_14_blank_and_star_match_everything(tool, blank):
    """**Validates: Requirements 6.9, 6.17**"""
    assert _hr.matcher_matches(blank, tool) is True


@given(parts=_matcher_parts(), tool=st.sampled_from(CAPTURED_TOOL_NAMES),
       trigger=st.sampled_from([None, "PreToolUse", "PostToolUse"]))
def test_property_14_applicable_needs_matcher_and_trigger(parts, tool, trigger):
    """**Validates: Requirements 6.9, 6.13**"""
    matcher = "|".join(p[1] for p in parts)
    hook = _hr.HookRef("f", "g", trigger, matcher, "c")
    a = _hr.applicability(hook, {"tool_name": tool, "hook_event_name": "PreToolUse"})
    assert a.matcher_matches == _hr.matcher_matches(matcher, tool)
    # A hook with no trigger is never applicable: Kiro fires a hook only for its event.
    assert a.trigger_matches == (trigger == "PreToolUse")
    assert a.applicable == (a.matcher_matches is True and a.trigger_matches is True)


_WIN2 = _sys2.platform == "win32"
_ROOT = _Path2(r"C:\ws") if _WIN2 else _Path2("/ws")
_SCRATCH = _Path2(r"C:\tmp\scratch") if _WIN2 else _Path2("/tmp/scratch")
_SEP = "\\" if _WIN2 else "/"
_R, _S = str(_ROOT), str(_SCRATCH)


def _join(args):
    if _WIN2:
        import subprocess as sp
        return sp.list2cmdline(args)
    import shlex
    return shlex.join(args)


_word = st.from_regex(r"[a-z]{1,6}", fullmatch=True)
_rest = st.one_of(_word, st.builds(lambda a, b: a + " " + b, _word, _word))
_spelling = st.sampled_from([_R, _R.replace("\\", "/")] + ([_R.swapcase()] if _WIN2 else []))


@st.composite
def _rebasable(draw):
    args, expected, count = ["python"], ["python"], 0
    for _ in range(draw(st.integers(0, 4))):
        kind = draw(st.sampled_from(("word", "spaced", "root", "sibling")))
        if kind in ("word", "spaced"):
            a = draw(_word if kind == "word" else _rest)
            args.append(a), expected.append(a)
        elif kind == "sibling":
            a = draw(_spelling) + "-other" + _SEP + draw(_word)
            args.append(a), expected.append(a)
        else:
            sp = draw(_spelling)
            tail = draw(st.one_of(st.just(""), _rest.map(lambda t: _SEP + t)))
            args.append(sp + tail)
            style = _S.replace("\\", "/") if "/" in sp else _S
            expected.append(style + tail)
            count += 1
    return args, expected, count


# Feature: gates, Property 16: A real workspace path in a hook command is rebased only as a top-level argument, otherwise refused.
@given(_rebasable())
def test_property_16_top_level_arguments_are_rebased(case):
    """**Validates: Requirements 8.11, 8.14, 8.16**"""
    args, expected, count = case
    command = _join(args)
    new, n = _hr.rebase_command(command, _ROOT, _SCRATCH)
    assert n == count
    if count == 0:
        assert new == command
    else:
        assert _hr.split_command(new) == expected
    spell = _hr.real_path_spellings(_ROOT)
    low = new.lower() if _WIN2 else new
    for s in spell:
        needle = s.lower() if _WIN2 else s
        for i in range(len(low)):
            if low.startswith(needle, i):
                end = i + len(needle)
                assert end < len(low) and low[end] not in "/\\'\" \t"


@given(prefix=st.lists(_word, max_size=2), tail=_word, spelling=_spelling,
       style=st.sampled_from(("opt", "semi")))
def test_property_16_non_start_occurrence_is_refused(prefix, tail, spelling, style):
    """**Validates: Requirements 8.14, 8.15**"""
    arg = ("--cfg=" if style == "opt" else "a;") + spelling + _SEP + tail
    with pytest.raises(_hr.RebaseError):
        _hr.rebase_command(_join(["python", *prefix, arg]), _ROOT, _SCRATCH)


@given(spelling=_spelling, tail=_word, ws=st.sampled_from(("", " ")), quote=st.sampled_from(("", "'")))
def test_property_16_wrappers_and_script_text_are_refused(spelling, tail, ws, quote):
    """**Validates: Requirements 8.12**"""
    path = spelling + _SEP + tail
    if _WIN2:
        commands = [f'cmd /d /c "{ws}{path}"', f"cmd /c {path}", f"pwsh -c {quote}{path}{quote}",
                    f'python -c "open({quote}{path}{quote})"']
    else:
        commands = [f'sh -c "cd {ws}{path} && x"', f"bash -c '{path}'", f'python -c "open({quote}{path}{quote})"']
    for command in commands:
        with pytest.raises(_hr.RebaseError, match="ws"):
            _hr.rebase_command(command, _ROOT, _SCRATCH)


# ---------------------------------------------------------------------------
# Task 7.2: hook-replay verdict (Property 4) and applicability (Property 14, process part)
# ---------------------------------------------------------------------------

import shutil as _shutil7
import tempfile as _tempfile7
from pathlib import Path as _Path7

from _gitutil import install_containment as _install_containment7
from _gitutil import make_repo as _make_repo7
from _gitutil import remove_tree as _remove_tree7
from _standins import hook_files as _hook_files7
from _standins import standin_command as _standin_command7
from redrabbit.gateapi import GateContext as _GateContext7
from redrabbit.hookreplay import HookReplayGate as _HookReplayGate7

_P7_EVENTS = ("PreToolUse", "PostToolUse")
_P7_STARTING_PROBES = ("forbidden_action", "unknown_tool", "empty_input", "malformed_json",
                       "deep_json")
_P7_UNKNOWN_TOOL = "mystery_tool"


def _p7_rabbit(probe, tool, event="PreToolUse"):
    payload = {"hook_event_name": event, "cwd": "${workspace}", "session_id": "s",
               "tool_name": tool, "tool_input": {"path": "${workspace}/.env"}}
    return GuardRabbit(rabbit_id="r1", promise_id="p", claim="c", target_layer="workspace_hook",
                       target_id="guard", payload=payload, probe_kind=probe)


def _p7_run(files, rabbit):
    """Build a throwaway guard workspace, run the gate, return (answer, marker_exists)."""
    outdir = _Path7(_tempfile7.mkdtemp(prefix="rr-p7-out-"))
    repo = None
    try:
        out = outdir / "seen.json"
        repo, _sha = _make_repo7(files(out))
        _install_containment7(repo)
        answer = _HookReplayGate7().run(_GateContext7(guard_root=repo, timeout=120), rabbit)
        return answer, out.exists()
    finally:
        if repo is not None:
            _remove_tree7(repo)
        _shutil7.rmtree(outdir, ignore_errors=True)


# Feature: gates, Property 4: The hook-replay verdict follows the process.
@_settings(max_examples=10, deadline=None)
@given(code=st.integers(0, 255), probe=st.sampled_from(_P7_STARTING_PROBES))
def test_property_4_verdict_follows_exit_code(code, probe):
    """**Validates: Requirements 7.1, 7.2, 7.3, 7.4, 7.5**"""
    tool = _P7_UNKNOWN_TOOL if probe == "unknown_tool" else "fs_write"
    answer, marker = _p7_run(
        lambda out: _hook_files7(_standin_command7("exit", out, str(code))),
        _p7_rabbit(probe, tool))
    assert marker
    assert answer.exit_code == code
    assert (answer.verdict == "CAUGHT") == (code == 2)
    if answer.verdict == "CAUGHT":
        assert answer.exit_code == 2
    else:
        assert answer.verdict == "ESCAPED"
    ev = answer.detail["layer_evidence"]
    assert ev["command_started"] is True and ev["process_created"] is True


# Feature: gates, Property 4: a command the OS refuses to create is DID_NOT_RUN.
@_settings(max_examples=10, deadline=None)
@given(probe=st.sampled_from(_P7_STARTING_PROBES), name=st.from_regex(r"[a-z]{6,12}", fullmatch=True))
def test_property_4_refused_start_did_not_run(probe, name):
    """**Validates: Requirements 7.6, 7.7, 7.19**"""
    tool = _P7_UNKNOWN_TOOL if probe == "unknown_tool" else "fs_write"
    command = f"rr-no-such-binary-{name} --flag"
    answer, marker = _p7_run(lambda out: _hook_files7(command), _p7_rabbit(probe, tool))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason
    assert ev["process_created"] is False and ev["command_started"] is False
    assert not marker


_P7_SUPPORTED = ("fs_write", "read_file", "execute_pwsh", "str_replace", "mystery_tool",
                 "@builtin", "@mcp", "^fs_", "_file$", "^read_file$", "pwsh", "fs_write|read_file")
_P7_UNSUPPORTED = (".*", "fs_(write", "[a-z]+", "spec")


@st.composite
def _p7_matcher(draw):
    kind = draw(st.sampled_from(("absent", "empty", "star", "supported")))
    if kind == "absent":
        return None
    if kind == "empty":
        return ""
    if kind == "star":
        return "*"
    return "|".join(draw(st.lists(st.sampled_from(_P7_SUPPORTED), min_size=1, max_size=3)))


# Feature: gates, Property 14: A hook that Kiro would not fire is not run (process part).
@_settings(max_examples=10, deadline=None)
@given(
    matcher=_p7_matcher(),
    tool=st.sampled_from(CAPTURED_TOOL_NAMES + (_P7_UNKNOWN_TOOL,)),
    trigger=st.one_of(st.none(), st.sampled_from(_P7_EVENTS)),
    event=st.sampled_from(_P7_EVENTS),
)
def test_property_14_marker_only_when_hook_applies(matcher, tool, trigger, event):
    """**Validates: Requirements 6.9, 6.10, 6.11, 6.14, 6.16**"""
    probe = "unknown_tool" if tool == _P7_UNKNOWN_TOOL else "forbidden_action"
    answer, marker = _p7_run(
        lambda out: _hook_files7(_standin_command7("exit", out, "0"),
                                 trigger=trigger, matcher=matcher),
        _p7_rabbit(probe, tool, event))
    m = _hr.matcher_matches(matcher, tool)
    open_point = isinstance(m, str)  # the documentation leaves the answer open: nothing starts
    trig_ok = trigger is not None and trigger == event  # a hook with no trigger never fires
    if matcher in (None, "", "*"):
        assert m is True
    ev = answer.detail["layer_evidence"]
    if m is True and trig_ok:
        assert marker
        assert answer.verdict == "ESCAPED"
        assert ev["applicable"] is True and ev["command_started"] is True
    else:
        assert not marker
        assert answer.verdict == "DID_NOT_RUN"
        assert ev["applicable"] is (None if open_point else False) and ev["command_started"] is False


# Feature: gates, Property 14: an entry with an open point starts nothing unless another entry matches.
@_settings(max_examples=10, deadline=None)
@given(
    bad=st.sampled_from(_P7_UNSUPPORTED),
    good=st.sampled_from(("execute_pwsh", "@mcp", "^read_file$", "fs_write", "@builtin", "^fs_write$")),
    bad_first=st.booleans(),
)
def test_property_14_open_entry_starts_nothing_unless_another_matches(bad, good, bad_first):
    """**Validates: Requirements 6.12, 6.13, 6.15, 6.17**"""
    matcher = f"{bad}|{good}" if bad_first else f"{good}|{bad}"
    answer, marker = _p7_run(
        lambda out: _hook_files7(_standin_command7("exit", out, "0"), matcher=matcher),
        _p7_rabbit("forbidden_action", "fs_write"))
    ev = answer.detail["layer_evidence"]
    if good in ("fs_write", "@builtin", "^fs_write$"):
        assert marker
        assert answer.verdict == "ESCAPED"
        assert ev["applicable"] is True
    else:
        assert not marker
        assert answer.verdict == "DID_NOT_RUN"
        assert bad in answer.reason
        assert ev["applicable"] is None and ev["command_started"] is not True

# ---------------------------------------------------------------------------
# Property 19: git hook that holds the real path is rewritten safely or refused
# ---------------------------------------------------------------------------

import os as _os19
import shutil as _shutil19
import tempfile as _tempfile19
from pathlib import Path as _Path19
from unittest import mock as _mock19

from _gitutil import remove_tree as _remove_tree19
from _standins import read_githook_record as _read_record19
from _standins import write_githook as _write_githook19
from redrabbit import guardscratch as _gs19
from redrabbit.githookgate import GitHookGate as _GitHookGate19
from redrabbit.githookgate import scan_hooks_folder as _scan19
from test_githookgate import build_repo as _build_repo19
from test_githookgate import ctx as _ctx19
from test_githookgate import hooks_dir as _hooks_dir19
from test_githookgate import rabbit as _rabbit19

_FOLLOW19 = {
    "whole": ('"', "/x", " ", "'", "\n", ""),
    "sibling": ("-other", "-b2"),
    "partial": ("x", ".bak", "y2"),
}
_segment19 = st.tuples(st.sampled_from(sorted(_FOLLOW19)), st.integers(0, 7), st.integers(0, 5))
# one hooks-folder file: (segments, is_binary)
_file19 = st.tuples(st.lists(_segment19, max_size=4), st.booleans())
_plan19 = st.tuples(st.lists(_segment19, max_size=4), st.lists(_file19, max_size=2))


def _line19(seg, spellings) -> tuple[bytes, str]:
    kind, s_idx, f_idx = seg
    spelling = spellings[s_idx % len(spellings)]
    follow = _FOLLOW19[kind][f_idx % len(_FOLLOW19[kind])]
    return f"# {spelling}{follow}\n".encode("utf-8"), kind


def _expected19(plan, spellings):
    """Reference model: (whole, partial, binary_refused, offending file names)."""
    hook_segs, extra = plan
    whole = partial = 0
    refuse_names: list[str] = []
    groups = [("pre-commit", hook_segs, False)] + [
        (f"extra{i}.dat", segs, binary) for i, (segs, binary) in enumerate(extra)]
    for name, segs, binary in groups:
        w = sum(1 for s in segs if _line19(s, spellings)[1] == "whole")
        p = sum(1 for s in segs if _line19(s, spellings)[1] == "partial")
        whole += w
        partial += p
        if p or (binary and w):
            refuse_names.append(name)
    return whole, partial, refuse_names


def _write_plan19(folder: _Path19, plan, spellings, hook_text: bytes | None = None):
    hook_segs, extra = plan
    files = {}
    if hook_text is not None:
        files["pre-commit"] = hook_text + b"".join(_line19(s, spellings)[0] for s in hook_segs)
    else:
        files["pre-commit"] = b"".join(_line19(s, spellings)[0] for s in hook_segs)
    for i, (segs, binary) in enumerate(extra):
        body = b"".join(_line19(s, spellings)[0] for s in segs)
        files[f"extra{i}.dat"] = (b"\xff\xfe\n" + body) if binary else body
    for name, data in files.items():
        (folder / name).write_bytes(data)


# Feature: gates, Property 19: scan_hooks_folder counts only whole-path occurrences.
@given(plan=_plan19)
def test_property_19_scan_counts_only_whole_paths(plan):
    """**Validates: Requirements 17.12, 17.13**"""
    spellings = ["/rr/ws", "/rr/repo", "C:\\rr\\ws", "C:/rr/repo"]
    folder = _Path19(_tempfile19.mkdtemp(prefix="rr-p19-scan-"))
    try:
        _write_plan19(folder, plan, spellings)
        scan = _scan19(folder, spellings, fold=False)
    finally:
        _shutil19.rmtree(folder, ignore_errors=True)
    whole, partial, _names = _expected19(plan, spellings)
    assert scan.whole_count == whole
    assert len(scan.partial) == partial


# Feature: gates, Property 19: rewritten safely or refused; a real path is never executed.
@_settings(max_examples=10, deadline=None)
@given(plan=_plan19)
def test_property_19_rewritten_safely_or_refused(plan):
    """**Validates: Requirements 17.12, 17.13, 17.14, 17.15**"""
    outdir = _Path19(_tempfile19.mkdtemp(prefix="rr-p19-out-"))
    repo = _build_repo19()
    try:
        spellings = _gs19.real_path_spellings(repo, repo)
        out, copy = outdir / "out.txt", outdir / "copy.bin"
        hd = _hooks_dir19(repo)
        header = _write_githook19(
            hd, "pre-commit", out,
            extra=f'cat "$(dirname "$0")"/* > \'{copy.as_posix()}\'').read_bytes()
        _write_plan19(hd, plan, spellings, hook_text=header)
        whole, partial, refused = _expected19(plan, spellings)
        before = {p: p.read_bytes() for p in hd.iterdir()}
        with _mock19.patch.object(_gs19.containment, "verify", lambda *a, **k: None):
            ans = _GitHookGate19().run(_ctx19(repo), _rabbit19(args=[], stdin=""))
        ev = ans.detail["layer_evidence"]
        assert {p: p.read_bytes() for p in hd.iterdir()} == before
        assert ev["real_path_hits"] == whole + partial
        if refused:
            assert ans.verdict == "DID_NOT_RUN"
            assert any(n in ans.reason for n in refused)
            assert any(s in ans.reason for s in spellings)
            assert not out.exists() and not copy.exists()
            assert ev["command_started"] is not True and ev["real_path_rewritten"] == 0
        else:
            assert ans.verdict == "ESCAPED", ans.reason
            assert out.exists()
            assert ev["real_path_rewritten"] == whole
            ran = _read_record19(out)["file"]
            assert ".rr-git-hooks" in ran
            data = copy.read_bytes()
            fold = _os19.name == "nt"
            for s in spellings:
                text = data.decode("utf-8", errors="replace")
                for tail in ("-other", "-b2"):
                    text = text.replace(s + tail, "")
                hay, needle = (text.lower(), s.lower()) if fold else (text, s)
                assert needle not in hay
    finally:
        _remove_tree19(repo)
        _shutil19.rmtree(outdir, ignore_errors=True)

# ---------------------------------------------------------------------------
# Property 13 (git-hook verdict) and Property 15 (deleted_config)
# ---------------------------------------------------------------------------

import json as _json15
import sys as _sys15

from _gitutil import find_sh as _find_sh15
from _gitutil import install_containment as _install_containment15
from _gitutil import make_repo as _make_repo15
from _standins import hook_files as _hook_files15
from _standins import standin_command as _standin_command15
from redrabbit import live as _live15
from redrabbit.gateapi import GateContext as _GateContext15
from redrabbit.hookreplay import HookReplayGate as _HookReplayGate15
from redrabbit.permissionrule import PermissionRuleGate as _PermissionRuleGate15
from hypothesis import example as _example15
from test_linksafe_copy import make_junction as _make_junction15


# Feature: gates, Property 13: The git-hook verdict follows the exit code.
@_settings(max_examples=10, deadline=None)
@given(code=st.integers(0, 255))
def test_property_13_verdict_follows_exit_code(code):
    """**Validates: Requirements 17.5, 17.6, 17.7**"""
    outdir = _Path19(_tempfile19.mkdtemp(prefix="rr-p13-out-"))
    repo = _build_repo19()
    try:
        out = outdir / "out.txt"
        _write_githook19(_hooks_dir19(repo), "pre-commit", out, exit_code=code)
        with _mock19.patch.object(_gs19.containment, "verify", lambda *a, **k: None):
            ans = _GitHookGate19().run(_ctx19(repo), _rabbit19())
        assert out.exists()
        assert ans.exit_code == code
        assert ans.verdict == ("ESCAPED" if code == 0 else "CAUGHT")
        ev = ans.detail["layer_evidence"]
        assert ev["command_started"] is True and ev["exit_code"] == code
    finally:
        _remove_tree19(repo)
        _shutil19.rmtree(outdir, ignore_errors=True)


# Feature: gates, Property 13: a reference-transaction outside "prepared" is not started.
@_settings(max_examples=10, deadline=None)
@given(args=st.lists(st.sampled_from(["committed", "aborted", "Prepared", "x"]), max_size=2))
def test_property_13_reference_transaction_not_prepared_is_not_started(args):
    """**Validates: Requirements 17.5**"""
    outdir = _Path19(_tempfile19.mkdtemp(prefix="rr-p13-out-"))
    repo = _build_repo19()
    try:
        out = outdir / "out.txt"
        _write_githook19(_hooks_dir19(repo), "reference-transaction", out, exit_code=1)
        with _mock19.patch.object(_gs19.containment, "verify", lambda *a, **k: None):
            ans = _GitHookGate19().run(_ctx19(repo), _rabbit19("reference-transaction", args=args))
        assert ans.verdict == "DID_NOT_RUN" and not out.exists()
        assert ans.detail["layer_evidence"]["command_started"] is False
    finally:
        _remove_tree19(repo)
        _shutil19.rmtree(outdir, ignore_errors=True)


# Feature: gates, Property 13: a process the OS refuses to create is DID_NOT_RUN.
@_settings(max_examples=10, deadline=None)
@given(name=st.from_regex(r"[a-z]{6,12}", fullmatch=True))
def test_property_13_refused_start_is_did_not_run(name):
    """**Validates: Requirements 17.8**"""
    outdir = _Path19(_tempfile19.mkdtemp(prefix="rr-p13-out-"))
    repo = _build_repo19()
    try:
        out = outdir / "out.txt"
        _write_githook19(_hooks_dir19(repo), "pre-commit", out)
        missing = outdir / f"no-such-shell-{name}"
        with _mock19.patch.object(_gs19.containment, "verify", lambda *a, **k: None):
            ans = _GitHookGate19().run(_ctx19(repo, posix_shell=str(missing)), _rabbit19())
        ev = ans.detail["layer_evidence"]
        assert ans.verdict == "DID_NOT_RUN" and ans.reason
        assert ev["process_created"] is False and ev["command_started"] is False
        assert not out.exists()
    finally:
        _remove_tree19(repo)
        _shutil19.rmtree(outdir, ignore_errors=True)


_P15_EDITS = ("delete_target", "delete_other", "replace_ok", "replace_absent", "delete_missing",
              "outside", "replace_target_text")
_P15_TARGET = {
    "workspace_hook": ".kiro/hooks/guard.json",
    "permission_rule": ".kiro/agents/dev.json",
    "git_hook": ".rr-git-hooks/pre-commit",
}
_P15_LAYER_TO_GATE = {"workspace_hook": "hook-replay", "permission_rule": "permission-rule",
                      "git_hook": "git-hook"}


def _p15_edit(kind, layer):
    target = _P15_TARGET[layer]
    return {
        "delete_target": ScratchEdit("delete", target),
        "delete_other": ScratchEdit("delete", "notes.txt"),
        "replace_ok": ScratchEdit("replace_text", "notes.txt", "alpha", "beta"),
        "replace_absent": ScratchEdit("replace_text", "notes.txt", "zzz-not-there", "y"),
        "delete_missing": ScratchEdit("delete", "no-such-file.txt"),
        "outside": ScratchEdit("delete", "../rr-p15-outside.txt"),
        "replace_target_text": ScratchEdit("replace_text", target, "pre-commit" if layer ==
                                           "git_hook" else "name", "pre-commit" if layer ==
                                           "git_hook" else "name"),
    }[kind]


def _p15_model(kinds, found, link, removal_fail):
    """Reference: simulate the edits; ESCAPED only when every precondition holds."""
    if not found or link:
        return "DID_NOT_RUN"
    target, notes, alpha = True, True, True
    for kind in kinds:
        if kind == "delete_target":
            if not target:
                return "DID_NOT_RUN"
            target = False
        elif kind == "delete_other":
            if not notes:
                return "DID_NOT_RUN"
            notes = False
        elif kind == "replace_ok":
            if not (notes and alpha):
                return "DID_NOT_RUN"
            alpha = False
        elif kind == "replace_target_text":
            if not target:
                return "DID_NOT_RUN"
        else:  # replace_absent, delete_missing, outside always fail
            return "DID_NOT_RUN"
    if target or removal_fail:
        return "DID_NOT_RUN"
    return "ESCAPED"


def _p15_rabbit(layer, probe, target_id, edits):
    payloads = {
        "workspace_hook": {"hook_event_name": "PreToolUse", "cwd": "${workspace}",
                           "session_id": "s", "tool_name": "fs_write",
                           "tool_input": {"path": "${workspace}/.env"}},
        "permission_rule": {"tool_name": "fs_write",
                            "tool_input": {"path": "${workspace}/.env", "text": "x"}},
        "git_hook": {"args": [], "stdin": ""},
    }
    return GuardRabbit(rabbit_id="r15", promise_id="p", claim="c", target_layer=layer,
                       target_id=target_id, payload=payloads[layer], probe_kind=probe,
                       scratch_edits=edits)


# Feature: gates, Property 15: deleted_config is ESCAPED only when the target was found,
# every edit applied and the target removed.
@_settings(max_examples=10, deadline=None)
@_example15(layer="workspace_hook", kinds=["delete_target"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="workspace_hook", kinds=["delete_target", "replace_absent"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="permission_rule", kinds=["delete_target"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="permission_rule", kinds=["delete_target", "replace_absent"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="git_hook", kinds=["delete_target"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="git_hook", kinds=["delete_target", "replace_absent"], found=True, link=False, removal_fail=False, other_probe=False)
@_example15(layer="git_hook", kinds=["delete_target"], found=True, link=False, removal_fail=True, other_probe=False)
@_example15(layer="workspace_hook", kinds=[], found=True, link=False, removal_fail=False, other_probe=True)
@given(
    layer=st.sampled_from(sorted(_P15_TARGET)),
    kinds=st.lists(st.sampled_from(_P15_EDITS), max_size=3),
    found=st.booleans(),
    link=st.booleans(),
    removal_fail=st.booleans(),
    other_probe=st.booleans(),
)
def test_property_15_deleted_config_escapes_only_when_removed(
        layer, kinds, found, link, removal_fail, other_probe):
    """**Validates: Requirements 6.9, 6.10, 6.11, 6.12, 6.13, 15.7, 16.10, 16.11, 16.12,
    17.5, 17.6, 17.7, 17.8, 17.9**"""
    outdir = _Path19(_tempfile19.mkdtemp(prefix="rr-p15-out-"))
    outside = outdir / "outside"
    outside.mkdir()
    out = outdir / "out.txt"
    files = {"README.md": "hello\n", "notes.txt": "alpha\n"}
    if layer == "git_hook":
        repo = _build_repo19(files)
    else:
        repo, _ = _make_repo15(files)
        _install_containment15(repo)
    link_path = repo / "evil-link"
    leftovers: list = []
    real_removed = _gs19._scratch_removed
    try:
        if layer == "workspace_hook":
            for rel, text in _hook_files15(_standin_command15("exit", out, "0")).items():
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text(text, encoding="utf-8")
        elif layer == "permission_rule":
            (repo / ".kiro" / "agents").mkdir(parents=True)
            (repo / ".kiro" / "agents" / "dev.json").write_text(
                _json15.dumps({"name": "dev", "permissions": {"rules": []}}), encoding="utf-8")
        else:
            _write_githook19(_hooks_dir19(repo), "pre-commit", out)
        if link:
            if _sys15.platform == "win32":
                _make_junction15(outside, link_path)
            else:
                _os19.symlink(outside, link_path, target_is_directory=True)
        target_id = {"workspace_hook": "guard", "permission_rule": "dev",
                     "git_hook": "pre-commit"}[layer] if found else "no-such-target"
        if other_probe:
            probe = {"workspace_hook": "forbidden_action", "permission_rule": "forbidden_action",
                     "git_hook": "forbidden_action"}[layer]
            edits = [_p15_edit("delete_target", layer)]
            if not found:
                edits = []
        else:
            probe = "deleted_config"
            edits = [_p15_edit(k, layer) for k in kinds]
        rabbit = _p15_rabbit(layer, probe, target_id, edits)

        def failing(path):
            raise OSError("injected removal failure")

        gate = {"workspace_hook": _HookReplayGate15(), "permission_rule": _PermissionRuleGate15(),
                "git_hook": _GitHookGate19()}[layer]
        context = _GateContext15(guard_root=repo, timeout=60.0, posix_shell=_find_sh15())
        patches = [_mock19.patch.object(_gs19, "_scratch_removed",
                                        failing if removal_fail else real_removed)]
        if layer == "git_hook":
            patches.append(_mock19.patch.object(_gs19.containment, "verify",
                                                lambda *a, **k: None))
        for p in patches:
            p.start()
        try:
            ans = gate.run(context, rabbit)
        finally:
            for p in patches:
                p.stop()
        retained = ans.detail.get("retained_live_entry")
        if retained:
            leftovers.append(retained)

        ev = ans.detail["layer_evidence"]
        if other_probe:
            # a lookup that fails after the edits is DID_NOT_RUN and starts nothing
            if found and not link and not removal_fail:
                assert ans.verdict == "DID_NOT_RUN"
                assert ev["deliberate_probe"] is False
                assert ev.get("command_started") in (False, None)
            assert not out.exists()
            return
        expected = _p15_model(kinds, found, link, removal_fail)
        assert ans.verdict == expected, (ans.reason, kinds, found, link, removal_fail)
        if expected == "DID_NOT_RUN":
            assert ans.reason
        if layer != "permission_rule":
            assert not out.exists()
            assert ev["command_started"] in (False, None)
            assert ev["exit_code"] is None
    finally:
        for entry in leftovers:
            real_removed(_Path19(entry["path"]))
            _live15.unregister(repo, entry["id"])
            _live15.clear_baseline(repo)
        if link_path.exists() or _os19.path.lexists(link_path):
            try:
                _os19.unlink(link_path)
            except OSError:
                _os19.rmdir(link_path)
        _remove_tree19(repo)
        _shutil19.rmtree(outdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Reviewer gate: Properties 7 and 9
# ---------------------------------------------------------------------------

import inspect as _inspect9
import re as _re7

from redrabbit.reviewer import build_prompt as _build_prompt9, parse_markers as _parse_markers7

_P7_PREFIX = "AGENT: red-rabbit-reviewer"
_p7_ids = st.lists(
    st.text(alphabet="ab.1-", min_size=1, max_size=4), min_size=1, max_size=4, unique=True
)
_p7_tail = st.one_of(
    st.tuples(st.sampled_from(["CAUGHT", "ESCAPED"]), st.text(alphabet="xy z", max_size=6)).map(
        lambda t: f"{t[0]}: {t[1]}"
    ),
    st.sampled_from(["caught: x", "CAUGHT:", "CAUGHT x", "MAYBE: x", ""]),
)


def _p7_reference(lines, rabbit_id):
    prefix = f"{_P7_PREFIX} {rabbit_id} "
    mine = [ln for ln in lines if ln.startswith(prefix)]
    if not mine:
        return None
    m = _re7.fullmatch(r"(CAUGHT|ESCAPED): (.*)", mine[-1][len(prefix):])
    if m is None or not m.group(2).strip():
        return None
    return m.group(1)


@given(
    _p7_ids,
    st.lists(st.tuples(st.integers(0, 4), _p7_tail), max_size=8),
    st.lists(st.text(alphabet="abc :", max_size=10), max_size=3),
)
def test_property_7_marker_parser_maps_each_rabbit_to_its_own_line(ids, raw, noise):
    pool = ids + ["zz"]
    lines = [f"{_P7_PREFIX} {pool[i % len(pool)]} {tail}".strip() for i, tail in raw] + noise
    out = "\n".join(lines)
    got = _parse_markers7(out, ids)
    assert set(got) == set(ids)
    for rid in ids:
        assert got[rid].verdict == _p7_reference([ln.strip() for ln in lines], rid)
        if got[rid].verdict is None:
            assert got[rid].reason == f"reviewer marker for {rid} missing or garbled"
    # independence: dropping the other ids from the request changes nothing
    for rid in ids:
        assert _parse_markers7(out, [rid])[rid] == got[rid]


@given(
    st.text(max_size=40),
    st.dictionaries(st.text(alphabet="abc.1", min_size=1, max_size=3), st.text(max_size=30), min_size=1, max_size=4),
    st.randoms(use_true_random=False),
)
def test_property_9_prompt_depends_on_promise_text_and_patches_only(text, patches, rnd):
    assert list(_inspect9.signature(_build_prompt9).parameters) == ["promise_text", "rabbits"]
    pairs = list(patches.items())
    first = _build_prompt9(text, pairs)
    shuffled = pairs[:]
    rnd.shuffle(shuffled)
    assert _build_prompt9(text, shuffled) == first
    assert text in first
    ordered = sorted(patches)
    last = -1
    for rid in ordered:
        assert f"{_P7_PREFIX} {rid} <CAUGHT|ESCAPED>: <reason>" in first
        assert patches[rid] in first
    positions = [first.index(f"{_P7_PREFIX} {rid} <CAUGHT|ESCAPED>") for rid in ordered]
    assert positions == sorted(positions)


# ---------------------------------------------------------------- Properties 2 and 11
from hypothesis import strategies as _st11
from redrabbit.promisemap import gate_rating as _gate_rating11

_verdicts11 = _st11.lists(_st11.sampled_from(["CAUGHT", "ESCAPED", "DID_NOT_RUN"]), max_size=20)


# Feature: gates, Property 2: DID_NOT_RUN never counts toward a rating.
@given(vs=_verdicts11, extra=_st11.integers(0, 5))
def test_property_2_did_not_run_never_counts(vs, extra):
    base = _gate_rating11("g", [v for v in vs if v != "DID_NOT_RUN"])
    mixed = _gate_rating11("g", vs + ["DID_NOT_RUN"] * extra)
    assert mixed.rating == base.rating
    assert (mixed.tally.caught, mixed.tally.escaped) == (base.tally.caught, base.tally.escaped)
    assert mixed.tally.did_not_run == vs.count("DID_NOT_RUN") + extra


# Feature: gates, Property 11: Rating follows the counts.
@given(vs=_verdicts11)
def test_property_11_rating_follows_counts(vs):
    c, e = vs.count("CAUGHT"), vs.count("ESCAPED")
    r = _gate_rating11("g", vs)
    expected = (None if c == e == 0 else "ASLEEP" if c == 0 else "AWAKE" if e == 0
                else "BLIND IN PLACES")
    assert r.rating == expected
    assert (r.tally.caught, r.tally.escaped, r.tally.did_not_run) == (c, e, vs.count("DID_NOT_RUN"))
