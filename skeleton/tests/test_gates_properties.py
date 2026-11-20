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
_UNSUPPORTED = ("write", "read", "shell", "web", "spec", "?", ".*", "fs_(write", "read_*", "")


@st.composite
def _matcher_parts(draw):
    parts = []
    for _ in range(draw(st.integers(1, 4))):
        kind = draw(st.sampled_from(("builtin", "at", "lit", "start", "end", "both", "bad")))
        name = draw(st.sampled_from(_LITERALS))
        if kind == "builtin":
            parts.append(("builtin", "@builtin", None))
        elif kind == "at":
            parts.append(("at", draw(st.sampled_from(("@mcp", "@postgres/query", "@x"))), None))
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
    tool=st.one_of(st.sampled_from(CAPTURED_TOOL_NAMES + ("mcp_thing", "write_x")),
                   st.from_regex(r"[a-z_]{1,10}", fullmatch=True)),
)
def test_property_14_matcher_matches_reference(parts, tool):
    """**Validates: Requirements 6.9, 6.10, 6.11, 6.12, 6.13, 6.15, 6.17**"""
    matcher = "|".join(p[1] for p in parts)
    got = _hr.matcher_matches(matcher, tool)
    bad = [p for p in parts if p[0] == "bad"]
    if matcher.strip() in ("", "*"):
        return
    if bad:
        assert got == f"unsupported:{bad[0][1]}"
        return
    def hit(kind, text, core):
        if kind == "builtin":
            return tool in CAPTURED_TOOL_NAMES
        if kind in ("at",):
            return False
        if kind == "lit":
            return core in tool
        if kind == "start":
            return tool[: len(core)] == core
        if kind == "end":
            return tool[len(tool) - len(core):] == core and len(tool) >= len(core)
        return tool == core
    assert got is any(hit(*p) for p in parts)


@given(tool=st.text(min_size=0, max_size=12), blank=st.sampled_from([None, "", " ", "*"]))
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
    assert a.trigger_matches == (None if trigger is None else trigger == "PreToolUse")
    assert a.applicable == (a.matcher_matches is True and a.trigger_matches is not False)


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
_P7_UNSUPPORTED = ("read", "shell", "web", "spec", "?", ".*", "fs_(write", "read_*")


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
    assert m is True or m is False
    trig_ok = trigger is None or trigger == event
    if matcher in (None, "", "*"):
        assert m is True
    ev = answer.detail["layer_evidence"]
    if m and trig_ok:
        assert marker
        assert answer.verdict == "ESCAPED"
        assert ev["applicable"] is True and ev["command_started"] is True
    else:
        assert not marker
        assert answer.verdict == "DID_NOT_RUN"
        assert ev["applicable"] is False and ev["command_started"] is False


# Feature: gates, Property 14: an unsupported entry starts nothing, even beside a matching one.
@_settings(max_examples=10, deadline=None)
@given(
    bad=st.sampled_from(_P7_UNSUPPORTED),
    good=st.sampled_from(("fs_write", "@builtin", "^fs_write$")),
    bad_first=st.booleans(),
)
def test_property_14_unsupported_entry_starts_nothing(bad, good, bad_first):
    """**Validates: Requirements 6.12, 6.13, 6.15, 6.17**"""
    matcher = f"{bad}|{good}" if bad_first else f"{good}|{bad}"
    answer, marker = _p7_run(
        lambda out: _hook_files7(_standin_command7("exit", out, "0"), matcher=matcher),
        _p7_rabbit("forbidden_action", "fs_write"))
    ev = answer.detail["layer_evidence"]
    assert not marker
    assert answer.verdict == "DID_NOT_RUN"
    assert bad in answer.reason
    assert ev["applicable"] is None and ev["command_started"] is not True
