"""The development hooks committed under .kiro/hooks/ and their helper script.

Every committed hook file is loaded and checked for the hook format, for absolute
paths and user names, and for the promise that a missing tool never blocks anyone.
No test starts kiro-cli. The tests write nothing to git.
"""

from __future__ import annotations

import getpass
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS_DIR = ROOT / ".kiro" / "hooks"
HELPER = ROOT / ".kiro" / "dev-hooks" / "devhooks.py"
GUARD_FILE = "red-rabbit-guard.json"  # generated at run time, git-ignored, not ours
EXPECTED = {
    "dev-focused-tests.json",
    "dev-task-done-reminder.json",
    "dev-privacy-check.json",
    "dev-spec-links.json",
}
TRIGGERS = {
    "PreToolUse", "PermissionRequest", "PostToolUse", "SessionStart", "Stop", "SubagentStop",
    "UserPromptSubmit", "PreTaskExec", "PostTaskExec", "PreCompact", "PostCompact",
    "PostFileCreate", "PostFileSave", "PostFileDelete",
}
STRICT_GIT = "'safe.bareRepository=explicit' 'core.fsmonitor='"


def _load_helper():
    spec = importlib.util.spec_from_file_location("devhooks_under_test", HELPER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


devhooks = _load_helper()


def committed_hook_files() -> list[Path]:
    return sorted(p for p in HOOKS_DIR.glob("*.json") if p.name != GUARD_FILE)


def all_hooks() -> list[tuple[str, dict]]:
    pairs = []
    for path in committed_hook_files():
        doc = json.loads(path.read_text(encoding="utf-8"))
        pairs.extend((path.name, hook) for hook in doc["hooks"])
    return pairs


def run_helper(args: list[str], *, stdin: str = "", path_value: str | None = None,
               python_flags: tuple[str, ...] = ("-B",)) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_CONFIG_PARAMETERS"] = STRICT_GIT
    if path_value is not None:
        env["PATH"] = path_value
    return subprocess.run(
        [sys.executable, *python_flags, str(HELPER), *args],
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        cwd=ROOT,
        env=env,
        timeout=120,
        check=False,
    )


def one_line(text: str) -> bool:
    return len([ln for ln in text.splitlines() if ln.strip()]) == 1


# ------------------------------------------------------------------ hook files


def test_the_expected_hook_files_are_committed():
    names = {p.name for p in committed_hook_files()}
    assert EXPECTED <= names
    assert len(names) >= len(EXPECTED)


@pytest.mark.parametrize("path", committed_hook_files(), ids=lambda p: p.name)
def test_hook_file_has_the_installed_format(path: Path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["version"] == "v1"
    assert isinstance(doc["hooks"], list) and doc["hooks"]
    for hook in doc["hooks"]:
        assert isinstance(hook["name"], str) and hook["name"].strip()
        assert isinstance(hook["description"], str) and len(hook["description"]) > 20
        assert hook["trigger"] in TRIGGERS
        if "matcher" in hook:
            assert isinstance(hook["matcher"], str)
            re.compile(hook["matcher"])
        action = hook["action"]
        assert action["type"] in ("command", "agent")
        if action["type"] == "command":
            assert isinstance(action["command"], str) and action["command"].strip()
            if "timeout" in action:
                assert isinstance(action["timeout"], int) and action["timeout"] > 0
        else:
            assert isinstance(action["prompt"], str) and len(action["prompt"]) > 40


def test_hook_names_are_unique():
    names = [hook["name"] for _, hook in all_hooks()]
    assert len(names) == len(set(names))


def _forbidden_fragments() -> list[str]:
    names = {getpass.getuser(), Path.home().name, os.environ.get("USERNAME", ""),
             os.environ.get("USER", "")}
    return [n for n in names if len(n) >= 3]


@pytest.mark.parametrize("path", committed_hook_files() + [HELPER], ids=lambda p: p.name)
def test_no_absolute_path_and_no_user_name(path: Path):
    text = path.read_text(encoding="utf-8")
    lowered = text.lower()
    for name in _forbidden_fragments():
        assert name.lower() not in lowered, f"{path.name} contains the user name"
    assert devhooks.scan_text(text) == []
    assert "onedrive" not in lowered
    assert not re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", text), "drive-letter path"
    assert not re.search(r"\\\\\\\\[A-Za-z0-9_.-]+\\\\", text), "UNC path"


@pytest.mark.parametrize(("file", "hook"), all_hooks(), ids=lambda v: v if isinstance(v, str) else "")
def test_command_hooks_are_portable_and_safe(file: str, hook: dict):
    action = hook["action"]
    if action["type"] != "command":
        assert not re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", action["prompt"])
        return
    command = action["command"]
    # Relative script path, from the workspace root, and the script exists.
    assert ".kiro/dev-hooks/devhooks.py" in command
    assert HELPER.is_file()
    for absolute in (r"(?<![\w.])/(?:home|Users|tmp|var|usr|opt|etc)/", r"~", r"%\w+%", r"\$", "`"):
        assert not re.search(absolute, command), f"{file}: {absolute}"
    # python3 first, python second, then one plain echo, so a missing Python is a line and exit 0.
    parts = [p.strip() for p in command.split("||")]
    assert parts[0].startswith("python3 ")
    assert parts[1].startswith("python ")
    assert parts[-1].startswith("echo ")
    assert re.fullmatch(r"echo [A-Za-z0-9 \-]+( 1>&2)?", parts[-1])
    assert "&&" not in command and ";" not in command
    assert "venv" not in command.lower()


# ------------------------------------------------- a missing tool exits 0 with one line


def test_no_git_gives_one_line_and_exit_0_for_privacy(tmp_path):
    result = run_helper(["privacy"], path_value=str(tmp_path))
    assert result.returncode == 0
    assert one_line(result.stdout) and "skipped" in result.stdout and "git" in result.stdout


def test_no_git_in_stop_mode_keeps_stdout_empty(tmp_path):
    result = run_helper(["privacy", "--stop-json"], path_value=str(tmp_path))
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert one_line(result.stderr) and "skipped" in result.stderr


def test_no_git_and_no_file_in_payload_skips_focused_tests(tmp_path):
    if importlib.util.find_spec("pytest") is None or importlib.util.find_spec("hypothesis") is None:
        pytest.skip("needs pytest and hypothesis to get past the first check")
    result = run_helper(["focused-tests"], path_value=str(tmp_path))
    assert result.returncode == 0
    assert one_line(result.stdout) and "skipped" in result.stdout


def test_no_pytest_gives_one_line_and_exit_0():
    # -S leaves site-packages off, which hides pytest exactly like a bare Python install.
    result = run_helper(["focused-tests"], stdin='{"file": "skeleton/redrabbit/records.py"}',
                        python_flags=("-S", "-B"))
    assert result.returncode == 0
    assert one_line(result.stdout) and "skipped" in result.stdout and "not installed" in result.stdout


@pytest.mark.parametrize("stdin", ["", "not json", "[[[[", '{"a": ' * 5000, "null", "42",
                                   '{"file": "../../outside.py"}'])
def test_bad_stdin_never_gives_a_nonzero_exit(stdin: str, tmp_path):
    for command in (["spec-links"], ["privacy"], ["privacy", "--stop-json"]):
        result = run_helper(command, stdin=stdin, path_value=str(tmp_path))
        assert result.returncode == 0, (command, result.stderr)


def test_unknown_command_and_no_command_exit_0():
    for args in ([], ["nope"]):
        result = run_helper(args)
        assert result.returncode == 0
        assert one_line(result.stdout)


def test_spec_links_runs_without_any_tool(tmp_path):
    result = run_helper(["spec-links"], path_value=str(tmp_path))
    assert result.returncode == 0
    assert "spec-links" in result.stdout


# ------------------------------------------------------------- untrusted file names


def test_paths_outside_the_repository_are_refused():
    assert devhooks.repo_relative("../../outside.py") is None
    assert devhooks.repo_relative(str(ROOT.parent / "outside.py")) is None
    assert devhooks.repo_relative("skeleton/redrabbit/records.py") == "skeleton/redrabbit/records.py"


def test_a_hostile_file_name_is_only_ever_data():
    hostile = 'x"; echo pwned; $(id) `id` & dir | more.py'
    assert devhooks.tests_for("skeleton/redrabbit/" + hostile) == []
    assert devhooks.payload_files({"path": hostile}) == []
    assert devhooks.in_scope("skeleton/redrabbit/" + hostile) is True


def test_helper_starts_every_process_with_an_argument_list():
    source = HELPER.read_text(encoding="utf-8")
    assert "shell=True" not in source
    assert "os.system" not in source and "os.popen" not in source
    assert source.count("subprocess.run(") == 2
    for call in re.findall(r"subprocess\.run\(\s*(\S)", source):
        assert call == "["


# ------------------------------------------------------------ the three helper jobs


@pytest.mark.parametrize(("rel", "expected"), [
    ("skeleton/redrabbit/hookreplay.py", "skeleton/tests/test_hookreplay.py"),
    ("skeleton/redrabbit/kirohook.py", "skeleton/tests/test_kirohook_portable.py"),
    ("skeleton/redrabbit/mcpserver/scans.py", "skeleton/tests/test_mcp_scans.py"),
    ("apps/guarddrill/guarddrill/runner.py", "apps/guarddrill/tests/test_runner_unit.py"),
    ("skeleton/tests/test_parser.py", "skeleton/tests/test_parser.py"),
])
def test_a_saved_file_maps_to_its_own_tests(rel: str, expected: str):
    found = [p.relative_to(ROOT).as_posix() for p in devhooks.tests_for(rel)]
    assert expected in found
    assert len(found) <= devhooks.MAX_TEST_FILES


def test_a_file_with_no_tests_maps_to_nothing():
    assert devhooks.tests_for("README.md") == []
    assert devhooks.tests_for("apps/line/README.md") == []
    assert devhooks.tests_for("skeleton/redrabbit/zz_no_such_module.py") == []


def test_the_matchers_cover_the_documented_files_on_both_separators():
    save = re.compile(_matcher("dev-focused-tests.json"))
    for yes in ("skeleton/redrabbit/records.py", "skeleton\\redrabbit\\records.py",
                "apps/guarddrill/guarddrill/runner.py", "apps\\line\\tests\\test_x.py"):
        assert save.search(yes), yes
    for no in ("README.md", "skeleton/pyproject.toml", ".kiro/specs/gates/tasks.md"):
        assert not save.search(no), no
    specs = re.compile(_matcher("dev-spec-links.json"))
    for yes in (".kiro/specs/gates/tasks.md", ".kiro\\specs\\slice\\design.md",
                "C:/x/.kiro/specs/wiring/requirements.md"):
        assert specs.search(yes), yes
    for no in (".kiro/specs/gates/tasks.meta.json", ".kiro/steering/tech.md", "README.md"):
        assert not specs.search(no), no


def _matcher(file: str) -> str:
    return next(h["matcher"] for f, h in all_hooks() if f == file)


def _hit_text(*pieces: str) -> str:
    return "".join(pieces)


def test_privacy_scan_finds_user_paths_and_scratch_paths():
    windows = _hit_text("C:", "\\Users\\", "alice", "\\project\\x.py")
    windows_json = _hit_text("C:", "\\\\Users\\\\", "alice", "\\\\x")
    unix = _hit_text("/ho", "me/", "bob", "/work")
    mac = _hit_text("/Us", "ers/", "carol", "/work")
    temp = _hit_text("/t", "mp/", "scratch123")
    win_temp = _hit_text("AppData", "\\Local\\", "Temp", "\\x")
    for text in (windows, windows_json, unix, mac, temp, win_temp):
        assert devhooks.scan_text(f"path = '{text}'"), text
    assert devhooks.scan_text("a\nb\n" + windows)[0][0] == 3


def test_privacy_scan_ignores_placeholders_and_relative_paths():
    for text in (
        _hit_text("C:", "\\Users\\", "<name>", "\\"),
        _hit_text("/ho", "me/", "<name>", "/"),
        _hit_text("C:", "\\Users\\", "%USERNAME%", "\\"),
        _hit_text("C:", "\\Users\\", "Public", "\\Documents"),
        "skeleton/redrabbit/records.py",
        "use tempfile.mkdtemp() for scratch folders",
        "src/home/page.py",
    ):
        assert devhooks.scan_text(text) == [], text


@pytest.fixture
def privacy_checkout(monkeypatch, tmp_path):
    replies = {
        ("status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames"): "",
        ("ls-files", "--others", "--exclude-standard", "-z"): "",
    }

    def git(args):
        return subprocess.CompletedProcess(args, 0, replies[tuple(args)], "")

    monkeypatch.setattr(devhooks, "ROOT", tmp_path)
    monkeypatch.setattr(devhooks, "run_git", git)
    return tmp_path, replies


PRIVACY_DIFF = ("--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv",
                "--no-color", "--find-renames", "--no-prefix", "-U0", "HEAD", "--")


@pytest.mark.parametrize("stop_json", [True, False])
def test_privacy_command_reports_untracked_hits_without_blocking_twice(privacy_checkout, capsys, stop_json):
    root, replies = privacy_checkout
    leaked = root / "leak.txt"
    leaked.write_text(_hit_text("see C:", "\\Users\\", "alice", "\\x\n"), encoding="utf-8")
    clean = root / "clean.txt"
    clean.write_text("nothing here\n", encoding="utf-8")
    replies[("status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames")] = (
        "?? leak.txt\0?? clean.txt\0 D gone.txt\0")
    replies[("ls-files", "--others", "--exclude-standard", "-z")] = "leak.txt\0clean.txt\0"
    args = ["devhooks.py", "privacy", *(["--stop-json"] if stop_json else [])]
    for _ in range(2):
        assert devhooks.main(args) == 0
        captured = capsys.readouterr()
        output = captured.err if stop_json else captured.out
        assert "leak.txt:1" in output and "clean.txt" not in output
        assert '"decision"' not in captured.out + captured.err
        if stop_json:
            assert captured.out == ""


@pytest.mark.parametrize("stop_json", [True, False])
def test_privacy_command_ignores_a_preexisting_hit_in_a_touched_file(privacy_checkout, capsys, stop_json):
    root, replies = privacy_checkout
    old = _hit_text("fixture: /ho", "me/", "alice", "/work")
    (root / "touched.txt").write_text(old + "\nnew harmless line\n", encoding="utf-8")
    replies[("status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames")] = " M touched.txt\0"
    replies[(*PRIVACY_DIFF, "touched.txt")] = (
        "diff --git touched.txt touched.txt\n--- touched.txt\n+++ touched.txt\n"
        "@@ -1,0 +2 @@\n+new harmless line\n")
    devhooks.privacy(stop_json=stop_json)
    captured = capsys.readouterr()
    output = captured.err if stop_json else captured.out
    assert "clean" in output
    assert "alice" not in captured.out + captured.err
    if stop_json:
        assert captured.out == ""


@pytest.mark.parametrize("stop_json", [True, False])
def test_privacy_command_reports_only_added_lines_at_their_file_numbers(privacy_checkout, capsys, stop_json):
    root, replies = privacy_checkout
    old = _hit_text("old fixture: /ho", "me/", "alice", "/work")
    deleted = _hit_text("deleted: /ho", "me/", "bob", "/work")
    added = _hit_text("++ new: /ho", "me/", "carol", "/work")
    second = _hit_text("new: /t", "mp/", "scratch123")
    (root / "touched.txt").write_text(
        "\n".join([old, "safe", added, "four", "five", "six", "seven", second]) + "\n",
        encoding="utf-8")
    replies[("status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames")] = "MM touched.txt\0"
    replies[(*PRIVACY_DIFF, "touched.txt")] = (
        "diff --git touched.txt touched.txt\n--- touched.txt\n+++ touched.txt\n"
        f"@@ -2 +2,2 @@ {old}\n-{deleted}\n+safe\n+{added}\n"
        f"@@ -6,0 +8 @@\n+{second}\n\\ No newline at end of file\n")
    for _ in range(2):
        devhooks.privacy(stop_json=stop_json)
        captured = capsys.readouterr()
        output = captured.err if stop_json else captured.out
        assert "touched.txt:3: unix home folder" in output and "carol" in output
        assert "touched.txt:8: scratch temp folder" in output
        assert "alice" not in output and "bob" not in output
        assert '"decision"' not in captured.out + captured.err
        if stop_json:
            assert captured.out == ""


@pytest.mark.parametrize("has_addition", [False, True])
@pytest.mark.parametrize("other_section", ["before", "after"])
@pytest.mark.parametrize(("name", "header"), [
    ("renamed [draft].txt", "renamed [draft].txt"),
    ("caf\u00e9.txt", r'"caf\303\251.txt"'),
])
def test_privacy_command_preserves_rename_identity(
        privacy_checkout, capsys, has_addition, other_section, name, header):
    root, replies = privacy_checkout
    old = _hit_text("old fixture: /ho", "me/", "alice", "/work")
    new = _hit_text("new: /ho", "me/", "carol", "/work")
    (root / name).write_text(old + "\n" + (new + "\n" if has_addition else ""), encoding="utf-8")
    replies[("status", "--porcelain=v1", "-z", "--untracked-files=all", "--find-renames")] = (
        f"R  {name}\0old.txt\0")
    replies[(*PRIVACY_DIFF, name)] = (
        f"diff --git {header} {header}\n--- /dev/null\n+++ {header}\n"
        f"@@ -0,0 +1,2 @@\n+{old}\n+{new}\n")
    target = (f"diff --git old.txt {header}\nsimilarity index 90%\nrename from old.txt\n"
              f"rename to {header}\n")
    if has_addition:
        target += f"--- old.txt\n+++ {header}\n@@ -1,0 +2 @@\n+{new}\n"
    other = f"diff --git old.txt old.txt\n--- old.txt\n+++ old.txt\n@@ -0,0 +1 @@\n+{old}\n"
    replies[(*PRIVACY_DIFF, name, "old.txt")] = (
        other + target if other_section == "before" else target + other)
    devhooks.privacy(stop_json=True)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "alice" not in captured.err
    if has_addition:
        assert f"{name}:2: unix home folder" in captured.err and "carol" in captured.err
    else:
        assert "clean" in captured.err


def test_privacy_command_is_silent_for_a_clean_tree(privacy_checkout, capsys):
    devhooks.privacy(stop_json=True)
    captured = capsys.readouterr()
    assert captured.out == "" and "clean" in captured.err


def _spec(tmp_path: Path, requirements: str, design: str, tasks: str) -> Path:
    spec = tmp_path / "demo"
    spec.mkdir()
    (spec / "requirements.md").write_text(requirements, encoding="utf-8")
    (spec / "design.md").write_text(design, encoding="utf-8")
    (spec / "tasks.md").write_text(tasks, encoding="utf-8")
    return spec


REQS = (
    "# Requirements\n\n## Requirements\n\n"
    "### Requirement 1: One\n\n#### Acceptance Criteria\n\n1. THE X SHALL a.\n2. THE X SHALL b.\n\n"
    "### Requirement 2: Two\n\n#### Acceptance Criteria\n\n1. THE Y SHALL c.\n"
)


def test_spec_links_accepts_a_consistent_spec(tmp_path):
    spec = _spec(tmp_path, REQS, "Covers Requirements 1.1, 1.2 and 2.1.\n",
                 "- [ ] 1. Do it\n  - _Requirements: 1.1, 1.2, 2.1_\n")
    assert devhooks.check_spec(spec) == []


def test_spec_links_reports_a_dangling_reference(tmp_path):
    spec = _spec(tmp_path, REQS, "Covers Requirements 1.1, 1.2 and 2.1.\n",
                 "- [ ] 1. Do it\n  - _Requirements: 1.1, 1.2, 2.1, 3.1, 1.9_\n")
    problems = "\n".join(devhooks.check_spec(spec))
    assert "refers to 3.1" in problems and "refers to 1.9" in problems


def test_spec_links_reports_an_orphaned_criterion(tmp_path):
    spec = _spec(tmp_path, REQS, "Covers Requirement 1.1.\n",
                 "- [ ] 1. Do it\n  - _Requirements: 1.1_\n")
    problems = "\n".join(devhooks.check_spec(spec))
    assert "1.2" in problems and "2.1" in problems and "neither" in problems


def test_spec_links_expands_a_range(tmp_path):
    reqs = REQS.replace("2. THE X SHALL b.\n", "2. THE X SHALL b.\n3. THE X SHALL d.\n")
    spec = _spec(tmp_path, reqs, "Requirements 1.1 to 1.3 and 2.1.\n", "- [ ] 1. x\n  - _Requirements: 2.1_\n")
    assert devhooks.check_spec(spec) == []


def test_spec_links_reports_a_missing_file(tmp_path):
    spec = _spec(tmp_path, REQS, "x\n", "y\n")
    (spec / "tasks.md").unlink()
    assert any("tasks.md is missing" in p for p in devhooks.check_spec(spec))


def test_spec_links_handles_ac_labels(tmp_path):
    reqs = "# R\n\n- [AC-1] one\n- [AC-2] two\n"
    spec = _spec(tmp_path, reqs, "uses AC-1\n", "- [ ] 1. t (AC-1, AC-3)\n")
    problems = "\n".join(devhooks.check_spec(spec))
    assert "refers to AC-3" in problems and "AC-2" in problems


def test_spec_links_checks_every_committed_spec_without_crashing():
    specs = ROOT / ".kiro" / "specs"
    for spec in sorted(p for p in specs.iterdir() if p.is_dir()):
        assert isinstance(devhooks.check_spec(spec), list)
