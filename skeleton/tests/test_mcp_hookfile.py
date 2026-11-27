"""Golden test for the post-task drill hook file (wiring spec, task 5.2).

Requirements 12.1-12.5, 12.7-12.10, 12.12-12.14, 14.11.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK_FILE = ROOT / "apps" / "line" / "docs" / "post-task-drill.json"
LINE_POWER = ROOT / "apps" / "line" / "power"
GUARD_POWER = ROOT / "apps" / "guarddrill" / "power"
LINE_README = LINE_POWER / "README.md"
GUARD_POWER_README = GUARD_POWER / "README.md"
GUARD_APP_README = ROOT / "apps" / "guarddrill" / "README.md"
LINE_TRIALS = LINE_POWER / "TRIALS.md"
GUARD_TRIALS = GUARD_POWER / "TRIALS.md"

EXACT_UNAVAILABLE = "RED RABBIT: DID_NOT_RUN: task identifier unavailable"
PLACEHOLDER = "TASK_ID_SOURCE: UNPROVEN"
MARKER_UNVERIFIED = "UNVERIFIED IN A LIVE SESSION"
MARKER_BLOCKED = "BLOCKED:"


def _read(path: Path) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _hook_prompt() -> str:
    data = json.loads(_read(HOOK_FILE))
    return data["hooks"][0]["action"]["prompt"]


def _installed_server_name() -> str:
    plugin = json.loads(_read(LINE_POWER / "plugin.json"))
    servers = json.loads(_read(LINE_POWER / "mcp.json"))["mcpServers"]
    assert len(servers) == 1
    key = next(iter(servers))
    return f"power-{plugin['name']}-{key}"


def _fenced_json_after(text: str, anchor: str) -> dict:
    start = text.index(anchor)
    match = re.search(r"```json\r?\n(.*?)\r?\n```", text[start:], re.DOTALL)
    assert match, f"no fenced json after {anchor!r}"
    return json.loads(match.group(1))


def _passed_lines(trials_text: str, trial_ids: tuple[str, ...]) -> list[str]:
    found = []
    for line in trials_text.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 5 and parts[0] in trial_ids and parts[4] == "passed":
            found.append(line)
    return found


def unproven_state_problems(
    trials_text: str, readme_text: str, hook_text: str
) -> list[str]:
    """Each marker is tied to the trial that proves it.

    The placeholder and the ``BLOCKED:`` text go only when T10 (the task
    identifier) has a ``passed`` line. ``UNVERIFIED IN A LIVE SESSION`` goes only
    when T6 (the hook fires, both outcomes) has a ``passed`` line. T11 proves
    neither.
    """
    id_proven = bool(_passed_lines(trials_text, ("T10",)))
    live_proven = bool(_passed_lines(trials_text, ("T6",)))
    checks = (
        (MARKER_UNVERIFIED, MARKER_UNVERIFIED in readme_text, live_proven, "T6"),
        (MARKER_BLOCKED, MARKER_BLOCKED in readme_text, id_proven, "T10"),
        (PLACEHOLDER + " (readme)", PLACEHOLDER in readme_text, id_proven, "T10"),
        (PLACEHOLDER + " (hook)", PLACEHOLDER in hook_text, id_proven, "T10"),
    )
    problems = []
    for name, here, proven, trial in checks:
        if proven and here:
            problems.append(f"{name} left over although {trial} passed")
        if not proven and not here:
            problems.append(f"{name} missing although {trial} has no passed line")
    return problems

# ---------------------------------------------------------------- file shape


def test_hook_file_is_utf8_without_bom_and_valid_json():
    raw = HOOK_FILE.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    json.loads(raw.decode("utf-8"))


def test_hook_trigger_and_action_type():
    data = json.loads(_read(HOOK_FILE))
    assert data["version"] == "v1"
    assert len(data["hooks"]) == 1
    hook = data["hooks"][0]
    assert hook["trigger"] == "PostTaskExec"
    assert hook["action"]["type"] == "agent"
    assert isinstance(hook["action"]["prompt"], str)


def test_hook_prompt_content():
    prompt = _hook_prompt()
    for needle in (
        "task_promises",
        "drill",
        "drill_status",
        "DID_NOT_RUN",
        "RED RABBIT:",
        EXACT_UNAVAILABLE,
        "`task`",
        _installed_server_name(),
        "NOT STARTED:",
    ):
        assert needle in prompt, needle


def test_hook_prompt_spends_no_credits_and_runs_no_shell():
    prompt = _hook_prompt()
    # The only mention of confirm_credits is the instruction never to set it.
    assert "never set `confirm_credits`" in prompt
    assert "confirm_credits" not in prompt.replace("never set `confirm_credits`", "")
    # No gate list names the reviewer.
    for bracket in re.findall(r"\[[^\]]*\]", prompt):
        assert "reviewer" not in bracket, bracket
    assert '["examples", "full"]' in prompt.replace('\\"', '"')
    # The only mention of a shell is the ban.
    assert "Do not run a shell command" in prompt
    rest = prompt.replace("Do not run a shell command", "")
    assert not re.search(r"shell|powershell|bash|terminal|cmd\.exe", rest, re.I)


# ----------------------------------------------------------- README copies


@pytest.mark.parametrize(
    "path, anchor",
    [
        (LINE_README, "## Post-task hook"),
        (GUARD_POWER_README, "Reference: the Line post-task hook (copy)"),
        (GUARD_APP_README, "Reference: the Line post-task hook (copy)"),
    ],
)
def test_readme_fenced_json_equals_hook_file(path, anchor):
    assert _fenced_json_after(_read(path), anchor) == json.loads(_read(HOOK_FILE))


# ------------------------------------------------------ commit-before-mark


def test_line_readme_commit_before_mark_rule():
    text = _read(LINE_README)
    assert re.search(r"commit[^.]*before you mark the task complete", text, re.I)
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if re.search(r"\bcommit", sentence, re.I) and re.search(r"\bafter\b", sentence, re.I):
            assert re.search(r"\b(not|never|too late)\b", sentence, re.I), sentence


# --------------------------------------------------- unproven-state markers


def test_unproven_markers_match_trials_now():
    problems = unproven_state_problems(
        _read(LINE_TRIALS), _read(LINE_README), _read(HOOK_FILE)
    )
    assert problems == []
    # Guard trials hold no hook trial; the Guard README carries the placeholder
    # only as a copy of the hook, which must follow the same state.
    guard_readme = _read(GUARD_POWER_README)
    proven = bool(_passed_lines(_read(LINE_TRIALS), ("T10",)))
    assert (PLACEHOLDER in guard_readme) == (not proven)
    assert (PLACEHOLDER in _read(GUARD_APP_README)) == (not proven)
    _read(GUARD_TRIALS)


def test_unproven_check_fails_in_both_directions():
    row_open = "{} | - | - | - | not run | -\n"
    row_done = "{} | CLI V3 | 3.5.0 | 2025-11-21 | passed | log\n"
    unproven = row_open.format("T6") + row_open.format("T10") + row_open.format("T11")
    t11_only = row_open.format("T6") + row_open.format("T10") + row_done.format("T11")
    t10_only = row_open.format("T6") + row_done.format("T10")
    t6_only = row_done.format("T6") + row_open.format("T10")
    both = row_done.format("T6") + row_done.format("T10")
    all_marked = f"{MARKER_BLOCKED} {MARKER_UNVERIFIED} {PLACEHOLDER}"
    marked_hook = f"x {PLACEHOLDER} y"

    assert unproven_state_problems(unproven, all_marked, marked_hook) == []
    # A passed T11 proves neither the task id nor the live hook.
    assert unproven_state_problems(t11_only, all_marked, marked_hook) == []
    # T10 passed, T6 not: only UNVERIFIED stays.
    assert unproven_state_problems(t10_only, MARKER_UNVERIFIED, "x") == []
    assert unproven_state_problems(t10_only, all_marked, "x")
    assert unproven_state_problems(t10_only, MARKER_UNVERIFIED, marked_hook)
    assert unproven_state_problems(t10_only, "nothing here", "x")
    # T6 and T10 passed: nothing stays.
    assert unproven_state_problems(both, "nothing here", "x") == []
    assert unproven_state_problems(both, MARKER_UNVERIFIED, "x")
    # T6 alone does not prove the task id.
    assert unproven_state_problems(t6_only, f"{MARKER_BLOCKED} {PLACEHOLDER}", marked_hook) == []
    # Markers vanished while nothing passed.
    assert unproven_state_problems(unproven, "nothing here", "x")

# ------------------------------------------------------------- Guard power


def test_guard_power_holds_no_hook_file():
    offenders = []
    for path in GUARD_POWER.rglob("*"):
        rel = path.relative_to(GUARD_POWER)
        if any("hook" in part.lower() for part in rel.parts):
            offenders.append(str(rel))
        elif path.is_file() and path.suffix.lower() == ".json":
            text = _read(path)
            if "PostTaskExec" in text or '"hooks"' in text:
                offenders.append(str(rel))
    assert offenders == []
