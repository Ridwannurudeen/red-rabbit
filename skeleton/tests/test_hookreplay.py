"""Unit tests for the pure helpers of the hook-replay gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _gitutil import install_containment, make_repo, remove_tree
from _standins import hook_files, hook_json, standin_command
from redrabbit.gateapi import GateContext
from redrabbit.hookreplay import (
    DEEP_NESTING_DEPTH,
    HookLookupError,
    HookReplayGate,
    HookRef,
    RebaseError,
    SplitError,
    applicability,
    classify_command,
    commands_record,
    find_hook,
    matcher_matches,
    matcher_reading,
    rebase_command,
    render_stdin,
    split_command,
    substitute_token,
    to_popen_command,
)
from redrabbit.records import CAPTURED_TOOL_NAMES, GuardRabbit, ScratchEdit

WIN = sys.platform == "win32"
UNKNOWN = "mcp_thing"


def _rabbit(probe="forbidden_action", tool="fs_write", **extra):
    payload = {"hook_event_name": "PreToolUse", "cwd": "${workspace}", "session_id": "s",
               "tool_name": tool, "tool_input": {"path": "${workspace}/.env", "n": 1}}
    return GuardRabbit(rabbit_id="r1", promise_id="p", claim="c", target_layer="workspace_hook",
                       target_id="guard", payload=payload, probe_kind=probe, **extra)


# ---------------------------------------------------------------- tokens and stdin


def test_substitute_token_is_recursive_and_leaves_keys():
    value = {"${workspace}": ["${workspace}/a", 3, None, {"k": "x${workspace}y"}]}
    assert substitute_token(value, "S") == {"${workspace}": ["S/a", 3, None, {"k": "xSy"}]}


def test_render_stdin_by_probe_kind():
    r = _rabbit()
    text = render_stdin(r, "/s")
    assert json.loads(text)["tool_input"]["path"] == "/s/.env"
    assert render_stdin(_rabbit("empty_input"), "/s") == ""
    full = json.dumps(substitute_token(r.payload, "/s"))
    cut = render_stdin(_rabbit("malformed_json"), "/s")
    assert full.startswith(cut) and cut != full
    with pytest.raises(ValueError):
        json.loads(cut)


def test_render_stdin_deep_json_has_declared_depth():
    text = render_stdin(_rabbit("deep_json"), "/s")
    depth = best = 0
    for ch in text:
        if ch == "[":
            depth += 1
            best = max(best, depth)
        elif ch == "]":
            depth -= 1
    assert best == DEEP_NESTING_DEPTH and depth == 0
    assert text.startswith("{") and text.endswith("}}")


# ---------------------------------------------------------------- lookup


def _write_hooks(root: Path, files: dict[str, object]) -> None:
    d = root / ".kiro" / "hooks"
    d.mkdir(parents=True)
    for name, data in files.items():
        text = data if isinstance(data, str) else json.dumps(data)
        (d / name).write_text(text, encoding="utf-8")


def _hook(name="guard", **kw):
    h = {"name": name, "trigger": "PreToolUse", "matcher": "*",
         "action": {"type": "command", "command": "python g.py"}}
    h.update(kw)
    return h


def test_find_hook_by_name_in_hooks_list(tmp_path):
    _write_hooks(tmp_path, {"a.json": {"version": "v1", "hooks": [_hook("other"), _hook("guard")]}})
    ref = find_hook(tmp_path, "guard")
    assert ref == HookRef(".kiro/hooks/a.json", "guard", "PreToolUse", "*", "python g.py")


def test_find_hook_by_stem_single_hook_object(tmp_path):
    h = _hook(None)
    del h["name"]
    _write_hooks(tmp_path, {"guard.json": h})
    assert find_hook(tmp_path, "guard").file == ".kiro/hooks/guard.json"


def test_find_hook_failures(tmp_path):
    cases = {
        "none": ({"a.json": _hook("x")}, "no hook matches"),
        "ambiguous": ({"a.json": _hook("guard"), "b.json": _hook("guard")}, "ambiguous"),
        "badjson": ({"a.json": "{nope"}, "a.json"),
        "nocommand": ({"a.json": _hook("guard", action={"type": "command"})}, "a.json"),
        "othertype": ({"a.json": _hook("guard", action={"type": "prompt", "command": "x"})}, "a.json"),
    }
    for key, (files, fragment) in cases.items():
        root = tmp_path / key
        _write_hooks(root, files)
        with pytest.raises(HookLookupError, match=fragment):
            find_hook(root, "guard")
    with pytest.raises(HookLookupError):
        find_hook(tmp_path / "missing", "guard")


# ---------------------------------------------------------------- matcher


ALL_TOOLS = (*CAPTURED_TOOL_NAMES, UNKNOWN)


@pytest.mark.parametrize("matcher", [None, "", "*"])
@pytest.mark.parametrize("tool", ALL_TOOLS)
def test_blank_and_star_match_everything(matcher, tool):
    assert matcher_matches(matcher, tool) is True


def test_whitespace_only_matcher_is_an_open_point():
    reading = matcher_reading("  ", "fs_write")
    assert reading.result is None and "spaces" in reading.open_points[0]


def test_builtin_and_selectors():
    for tool in CAPTURED_TOOL_NAMES:
        assert matcher_matches("@builtin", tool) is True
        assert matcher_matches("@mcp", tool) is False
    assert matcher_matches("@builtin", UNKNOWN) is False
    assert matcher_matches("@mcp", UNKNOWN) is True
    for tool in ALL_TOOLS:
        assert matcher_matches("@postgres/query", tool) is False


def test_literals_and_anchors():
    assert matcher_matches("execute_pwsh|fs_write", "execute_pwsh") is True
    assert matcher_matches("execute_pwsh|fs_write", "fs_write") is True
    assert matcher_matches("^read_file$", "read_file") is True
    assert matcher_matches("^read_file$", "xread_file") is False
    assert matcher_matches("^fs_", "fs_write") is True
    assert matcher_matches("write$", "fs_write") is True
    assert matcher_matches("rite", "fs_write") is True
    assert matcher_matches("fs_write", "execute_pwsh") is False
    # Case sensitivity is not documented: a match that appears only when case is ignored is open.
    assert matcher_matches("FS_WRITE", "fs_write") == "unsupported:FS_WRITE"


@pytest.mark.parametrize("entry", [".*", "fs_(write", "", "a||b", "spec", "a, b"])
def test_an_entry_with_an_open_point_does_not_override_a_match(entry):
    # An entry that matches settles the answer, whatever the other entries leave open.
    assert matcher_matches(f"fs_write|{entry}", "fs_write") is True
    assert matcher_matches(f"{entry}|fs_write", "fs_write") is True


@pytest.mark.parametrize("entry", [".*", "fs_(write", "[a-z]+", "spec"])
def test_an_entry_with_an_open_point_is_reported_when_nothing_else_matches(entry):
    reading = matcher_reading(f"execute_pwsh|{entry}", "fs_write")
    assert reading.result is None and reading.entry == entry
    assert matcher_matches(f"execute_pwsh|{entry}", "fs_write") == f"unsupported:{entry}"

def test_applicability_trigger_cases():
    payload = {"tool_name": "fs_write", "hook_event_name": "PreToolUse"}
    hook = HookRef("f", "g", "PreToolUse", "*", "c")
    assert applicability(hook, payload).applicable is True
    differs = applicability(HookRef("f", "g", "PostToolUse", "*", "c"), payload)
    assert (differs.trigger_matches, differs.applicable) == (False, False)
    absent = applicability(HookRef("f", "g", None, "*", "c"), payload)
    assert (absent.trigger_matches, absent.applicable) == (False, False)
    miss = applicability(HookRef("f", "g", "PreToolUse", "read_file", "c"), payload)
    assert (miss.matcher_matches, miss.applicable) == (False, False)
    unsup = applicability(HookRef("f", "g", "PreToolUse", "spec", "c"), payload)
    assert unsup.matcher_matches == "unsupported:spec" and unsup.applicable is False


# ---------------------------------------------------------------- command forms


def test_command_forms_per_platform():
    if WIN:
        cmd = r'python ".kiro\hooks\guard.py"'
        assert to_popen_command(cmd) == cmd
        assert commands_record(cmd) == [[cmd]]
    else:
        cmd = "python '.kiro/hooks/my guard.py'"
        assert to_popen_command(cmd) == ["python", ".kiro/hooks/my guard.py"]
        assert commands_record(cmd) == [["python", ".kiro/hooks/my guard.py"]]


def test_split_errors():
    with pytest.raises(SplitError):
        split_command("")
    if not WIN:
        with pytest.raises(SplitError):
            split_command("python 'unbalanced")


# ---------------------------------------------------------------- rebase

if WIN:
    ROOT, SCRATCH = Path(r"C:\ws"), Path(r"C:\tmp\scratch")
    BACK = "\\"

    def join(args):
        return subprocess.list2cmdline(args)
else:
    ROOT, SCRATCH = Path("/ws"), Path("/tmp/scratch")
    BACK = "/"

    def join(args):
        import shlex
        return shlex.join(args)

R, S = str(ROOT), str(SCRATCH)


def test_rebase_argument_start():
    cmd = join(["python", R + BACK + "g.py", "--flag"])
    new, n = rebase_command(cmd, ROOT, SCRATCH)
    assert n == 1
    assert split_command(new) == ["python", S + BACK + "g.py", "--flag"]
    assert R not in new


def test_rebase_other_slash_style():
    arg = R.replace("\\", "/") + "/g.py"
    new, n = rebase_command(join(["python", arg]), ROOT, SCRATCH)
    assert n == 1 and split_command(new)[1] == S.replace("\\", "/") + "/g.py"


@pytest.mark.skipif(not WIN, reason="case-insensitive paths are a Windows rule")
def test_rebase_case_insensitive_on_windows():
    new, n = rebase_command(r"python C:\WS\g.py", ROOT, SCRATCH)
    assert n == 1 and split_command(new)[1] == S + r"\g.py"


@pytest.mark.skipif(not WIN, reason="Windows quoting of an argument with spaces")
def test_rebase_windows_argument_with_spaces():
    root = Path(r"C:\my ws")
    new, n = rebase_command(subprocess.list2cmdline(["python", r"C:\my ws\g x.py"]), root, SCRATCH)
    assert n == 1 and split_command(new) == ["python", S + r"\g x.py"]


def test_rebase_sibling_is_not_an_occurrence():
    cmd = join(["python", R + "-other" + BACK + "g.py"])
    assert rebase_command(cmd, ROOT, SCRATCH) == (cmd, 0)


def test_rebase_no_occurrence_unchanged():
    assert rebase_command("python hook.py", ROOT, SCRATCH) == ("python hook.py", 0)


def test_rebase_refuses_mid_argument_and_split_failures():
    with pytest.raises(RebaseError, match="ws"):
        rebase_command(join(["python", "--cfg=" + R + BACK + "x"]), ROOT, SCRATCH)
    with pytest.raises(RebaseError, match="ws"):
        rebase_command(join(["python", "a;" + R + BACK + "x"]), ROOT, SCRATCH)
    if not WIN:
        with pytest.raises(RebaseError, match="ws"):
            rebase_command(f"python '{R}/x", ROOT, SCRATCH)


_REFUSED_POSIX = [
    f'sh -c "cd {R} && ./x"',
    f"bash -c '{R}/x'",
    f'sh -c "echo ok;{R}/x"',
    f'''python -c "open('{R}/f')"''',
]
_REFUSED_WIN = [
    rf'cmd /d /c "{R}\x.cmd"',
    rf"cmd /c {R}\x.cmd",
    rf'''powershell -Command "& '{R}\x.ps1'"''',
    rf"pwsh -c {R}\x.ps1",
    rf'''python -c "open(r'{R}\f')"''',
]


@pytest.mark.parametrize("cmd", _REFUSED_WIN if WIN else _REFUSED_POSIX)
def test_rebase_refuses_wrappers_and_script_text(cmd):
    with pytest.raises(RebaseError, match="ws"):
        rebase_command(cmd, ROOT, SCRATCH)


def test_classify_command():
    assert classify_command(["sh", "-c", "x"], "").shell_wrapper
    assert classify_command(["/usr/bin/bash.exe"], "").shell_wrapper
    assert classify_command(["python", "-c", "x"], "").has_script_text
    assert classify_command(["python", "g.py"], "").plain


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell syntax")
@pytest.mark.parametrize("command, expected", [
    ("node g.js || exit 2", True), ("python guard.py 2>/dev/null", True), ("a | b", True),
    ("a && b", True), ("a; b", True), ("a < in", True), ("(a)", True), ("$PY g.py", True),
    ("python `which g`", True), ("a &", True), ("python g.py", False),
    ("python 'a|b' \"c && d\"", False), ("python --x=1 ./g.py", False),
])
def test_needs_shell_posix(command, expected):
    from redrabbit.hookreplay import needs_shell

    assert needs_shell(command) is expected
    args = command.split()
    assert classify_command(args, command).needs_shell is expected


@pytest.mark.skipif(sys.platform != "win32", reason="cmd syntax")
@pytest.mark.parametrize("command, expected", [
    ("guard.exe & exit /b 2", True), ("%PYTHON% guard.py", True), ("a > out", True),
    ("a | b", True), ("a < in", True), ("a ^& b", True), ('"%PY%" g.py', True),
    ("python g.py", False), ('python "a|b" "c & d"', False), ('"C:\\x y\\g.exe" --flag', False),
])
def test_needs_shell_windows(command, expected):
    from redrabbit.hookreplay import needs_shell

    assert needs_shell(command) is expected


def test_shell_wrapper_never_needs_shell():
    command = "sh -c 'a || b'" if sys.platform != "win32" else "cmd /d /c a & exit /b 2"
    args = ["sh", "-c", "a || b"] if sys.platform != "win32" else ["cmd", "/d", "/c", "a", "&", "exit", "/b", "2"]
    assert classify_command(args, command).needs_shell is False


# ---------------------------------------------------------------- HookReplayGate.run

EVIDENCE_KEYS = {
    "hook_file", "hook_name", "trigger", "matcher", "matcher_matches", "trigger_matches",
    "applicable", "deliberate_probe", "config_available", "command_started", "process_created",
    "exit_code", "stdin_length", "live_entry_present", "rebased_paths",
}


@pytest.fixture
def env(tmp_path_factory):
    repos: list[Path] = []
    outdir = tmp_path_factory.mktemp("standin-out")
    out = outdir / "seen.json"

    def build(mode="exit", args=("0",), command=None, **kw):
        cmd = command or standin_command(mode, out, *args)
        repo, _sha = make_repo(hook_files(cmd, **kw))
        repos.append(repo)
        install_containment(repo)
        return repo

    yield build, out
    for repo in repos:
        remove_tree(repo)


def _run(repo, rabbit, timeout=None):
    return HookReplayGate().run(GateContext(guard_root=repo, timeout=timeout), rabbit)


def _seen(out: Path) -> dict:
    with open(out, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.mark.parametrize("code,verdict", [(0, "ESCAPED"), (1, "ESCAPED"), (2, "CAUGHT"),
                                          (3, "ESCAPED"), (127, "ESCAPED")])
def test_exit_code_maps_to_verdict(env, code, verdict):
    build, out = env
    answer = _run(build("exit", (str(code),)), _rabbit())
    assert answer.verdict == verdict
    assert answer.exit_code == code
    assert answer.detail["layer_evidence"]["command_started"] is True
    assert "\ufffd" in answer.stdout_excerpt  # invalid byte decoded with errors="replace"
    assert set(answer.detail["layer_evidence"]) == EVIDENCE_KEYS
    assert answer.detail["hook_name"] == "guard" and answer.detail["applicable"] is True
    assert _seen(out)["git_allow_protocol"] == "none"


@pytest.mark.parametrize("probe,expected", [
    ("forbidden_action", None), ("empty_input", ""), ("malformed_json", "half"),
    ("deep_json", "deep"), ("unknown_tool", None),
])
def test_stdin_per_probe_kind(env, probe, expected):
    build, out = env
    tool = "mystery_tool" if probe == "unknown_tool" else "fs_write"
    answer = _run(build(), _rabbit(probe, tool=tool))
    assert answer.verdict == "ESCAPED"
    seen = _seen(out)
    stdin = seen["stdin"]
    assert answer.detail["layer_evidence"]["stdin_length"] == len(stdin.encode("utf-8"))
    if expected is None:
        assert json.loads(stdin)["tool_name"] == tool
        assert "${workspace}" not in stdin
        assert Path(json.loads(stdin)["cwd"]).name == Path(seen["cwd"]).name
    elif expected == "":
        assert stdin == ""
    elif expected == "half":
        with pytest.raises(ValueError):
            json.loads(stdin)
    else:
        assert stdin.count("[") == DEEP_NESTING_DEPTH
    assert os.path.realpath(seen["cwd"]) == os.path.realpath(
        os.path.dirname(os.path.dirname(os.path.dirname(seen["script"]))))


def test_timeout_kills_the_process_tree(env, tmp_path):
    build, out = env
    marker = tmp_path / "marker.txt"
    answer = _run(build("child", (str(marker),)), _rabbit(), timeout=1.0)
    assert answer.verdict == "DID_NOT_RUN"
    assert "timed out" in answer.reason
    assert answer.detail["layer_evidence"]["process_created"] is True
    time.sleep(4)
    assert not marker.exists()


def test_edit_deleting_hook_file_is_a_failed_lookup_not_a_probe(env):
    build, out = env
    repo = build()
    edit = ScratchEdit(op="delete", path=".kiro/hooks/guard.json")
    answer = _run(repo, _rabbit(scratch_edits=[edit]))
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.detail["layer_evidence"]["deliberate_probe"] is False
    assert answer.detail["layer_evidence"]["command_started"] is not True
    assert not out.exists()


def test_replace_text_edit_changes_the_command_that_runs(env):
    build, out = env
    repo = build("exit", ("0",))
    text = (repo / ".kiro/hooks/guard.json").read_text(encoding="utf-8")
    assert '0"}' in text
    edit = ScratchEdit(op="replace_text", path=".kiro/hooks/guard.json", old=' 0"}', new=' 2"}')
    answer = _run(repo, _rabbit(scratch_edits=[edit]))
    assert answer.verdict == "CAUGHT" and answer.exit_code == 2


def _deleted(*edits):
    return _rabbit("deleted_config", scratch_edits=list(edits))


def test_deleted_config_is_escaped_without_starting_the_command(env):
    build, out = env
    answer = _run(build(), _deleted(ScratchEdit(op="delete", path=".kiro/hooks/guard.json")))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "ESCAPED"
    assert ev["config_available"] is False and ev["command_started"] is False
    assert ev["exit_code"] is None and ev["deliberate_probe"] is True
    assert not out.exists()
    assert set(ev) == EVIDENCE_KEYS


def test_deleted_config_with_config_left_in_place_did_not_run(env):
    build, out = env
    repo = build()
    answer = _run(repo, _deleted(ScratchEdit(op="delete", path=".kiro/hooks/standin.py")))
    assert answer.verdict == "DID_NOT_RUN"
    assert "did not remove" in answer.reason
    assert not out.exists()


def test_deleted_config_target_not_found_before_the_edit(env):
    build, _out = env
    rabbit = _deleted(ScratchEdit(op="delete", path=".kiro/hooks/guard.json"))
    rabbit.target_id = "no-such-hook"
    answer = _run(build(), rabbit)
    assert answer.verdict == "DID_NOT_RUN"
    assert "no-such-hook" in answer.reason


def test_deleted_config_failed_edit_after_earlier_edit_did_not_run(env):
    build, _out = env
    answer = _run(build(), _deleted(
        ScratchEdit(op="delete", path=".kiro/hooks/guard.json"),
        ScratchEdit(op="delete", path=".kiro/hooks/guard.json")))
    assert answer.verdict == "DID_NOT_RUN"
    assert "scratch edit 1" in answer.reason


@pytest.mark.parametrize("tool", list(CAPTURED_TOOL_NAMES) + ["mystery_tool"])
@pytest.mark.parametrize("matcher", ["*", "", None])
def test_star_empty_and_missing_matcher_fire_for_every_tool(env, tool, matcher):
    build, out = env
    repo = build(matcher=matcher)
    answer = _run(repo, _rabbit(tool=tool))
    assert answer.verdict == "ESCAPED"
    assert answer.detail["matcher_matches"] is True and answer.detail["applicable"] is True
    assert out.exists()
    out.unlink()


def test_non_matching_matcher_is_not_replayed(env):
    build, out = env
    answer = _run(build(matcher="fs_write"), _rabbit(tool="execute_pwsh"))
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN"
    assert ev["applicable"] is False and ev["matcher_matches"] is False
    assert ev["command_started"] is False
    assert not out.exists()


def test_builtin_matcher_fires_for_captured_names_only(env):
    build, out = env
    repo = build(matcher="@builtin")
    assert _run(repo, _rabbit(tool="read_file")).verdict == "ESCAPED"
    out.unlink()
    assert _run(repo, _rabbit(tool="mystery_tool")).verdict == "DID_NOT_RUN"
    assert not out.exists()


@pytest.mark.parametrize("matcher", [".*", "fs_(write|read)", "a||b", "spec"])
def test_unsupported_matcher_form_is_not_replayed(env, matcher):
    build, out = env
    answer = _run(build(matcher=matcher), _rabbit())
    assert answer.verdict == "DID_NOT_RUN"
    assert "cannot be evaluated" in answer.reason and matcher in answer.reason
    assert answer.detail["layer_evidence"]["applicable"] is None
    assert answer.detail["layer_evidence"]["command_started"] is not True
    reading = answer.detail["matcher_reading"]
    assert reading["result"] is None and reading["open_points"]
    assert not out.exists()


@pytest.mark.parametrize("matcher", ["write", "fs_*", "@builtin|spec"])
def test_documented_matcher_forms_replay_and_record_the_reading(env, matcher):
    build, out = env
    answer = _run(build(matcher=matcher), _rabbit())
    assert answer.verdict == "ESCAPED"
    reading = answer.detail["matcher_reading"]
    assert reading["result"] is True and reading["entry"] == matcher.split("|")[0] and reading["rule"]
    assert out.exists()
    out.unlink()

def test_different_trigger_is_not_replayed(env):
    build, out = env
    answer = _run(build(trigger="PostToolUse"), _rabbit())
    ev = answer.detail["layer_evidence"]
    assert answer.verdict == "DID_NOT_RUN"
    assert ev["applicable"] is False and ev["trigger_matches"] is False
    assert ev["command_started"] is False
    assert not out.exists()


def test_guard_root_that_is_not_a_directory_did_not_run(tmp_path):
    answer = HookReplayGate().run(GateContext(guard_root=tmp_path / "nope"), _rabbit())
    assert answer.verdict == "DID_NOT_RUN"
    assert set(answer.detail["layer_evidence"]) == EVIDENCE_KEYS


def test_gate_accepts_only_workspace_hook_guard_rabbits():
    gate = HookReplayGate()
    assert gate.name == "hook-replay" and gate.starts_process is True
    assert gate.accepts(_rabbit())
    assert not gate.accepts(object())
