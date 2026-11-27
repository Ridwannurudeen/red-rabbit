"""Golden tests for the Line_Power and the Guard_Power (task 4.3).

The tests read the power files and run the Handshake_Probe on the command of
each ``mcp.json``. The commands are console scripts that may not be installed, so
the probe runs the module that the matching ``pyproject.toml`` binds to the
script name.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest

from redrabbit.mcpserver.probe import run_probe

REPO = Path(__file__).resolve().parents[2]
LINE_APP = REPO / "apps" / "line"
GUARD_APP = REPO / "apps" / "guarddrill"
SKELETON = REPO / "skeleton"

LINE_TOOLS = {"drill", "drill_status", "task_promises", "map"}
LINE_OPTIONAL_TOOLS = {"plant"}
LINE_READ_ONLY = {"map", "task_promises", "drill_status"}
GUARD_TOOLS = {"guard_drill", "guard_drill_status", "guard_map"}
GUARD_READ_ONLY = {"guard_map", "guard_drill_status"}
ALL_TOOLS = LINE_TOOLS | LINE_OPTIONAL_TOOLS | GUARD_TOOLS

POWERS = {
    "line": {
        "folder": LINE_APP / "power",
        "pyproject": SKELETON / "pyproject.toml",
        "name": "red-rabbit-line",
        "server": "red-rabbit",
        "command": "redrabbit-mcp",
        "tools": LINE_TOOLS,
        "optional": LINE_OPTIONAL_TOOLS,
        "read_only": LINE_READ_ONLY,
        "keywords": {"red rabbit", "rabbit", "promise map", "drill",
                     "acceptance criteria", "mutation", "gate"},
        "skills": ["drill", "map"],
    },
    "guard": {
        "folder": GUARD_APP / "power",
        "pyproject": GUARD_APP / "pyproject.toml",
        "name": "red-rabbit-guard-drill",
        "server": "red-rabbit-guard",
        "command": "guarddrill-mcp",
        "tools": GUARD_TOOLS,
        "optional": set(),
        "read_only": GUARD_READ_ONLY,
        "keywords": {"red rabbit", "guard drill", "guard", "hook", "fail-open",
                     "permission rule", "kiro hook"},
        "skills": ["drill-guards"],
    },
}
POWER_KEYS = sorted(POWERS)


def _raw(path: Path) -> bytes:
    return Path(path).read_bytes()


def _text(path: Path) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _json(path: Path) -> dict:
    raw = _raw(path)
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path} has a byte order mark"
    return json.loads(raw.decode("utf-8"))


def _pyproject_version(path: Path) -> str:
    match = re.search(r'^version\s*=\s*"([^"]+)"', _text(path), re.MULTILINE)
    assert match, f"no version in {path}"
    return match.group(1)


def _script_module(pyproject: Path, script: str) -> tuple[str, str]:
    match = re.search(rf'^{re.escape(script)}\s*=\s*"([^":]+):([^"]+)"', _text(pyproject), re.MULTILINE)
    assert match, f"no script {script} in {pyproject}"
    return match.group(1), match.group(2)


def _guard_importable() -> bool:
    if importlib.util.find_spec("guarddrill") is not None:
        return True
    return importlib.machinery.PathFinder.find_spec("guarddrill", [str(GUARD_APP)]) is not None


def _all_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


def _skill_files(key: str) -> list[Path]:
    folder = POWERS[key]["folder"]
    return [folder / "skills" / s / "SKILL.md" for s in POWERS[key]["skills"]]


def _front_matter(text: str) -> dict[str, str]:
    lines = text.split("\n")
    assert lines[0].strip() == "---", "no front matter"
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def _backticked(text: str) -> set[str]:
    return set(re.findall(r"`([^`\n]+)`", text))


@pytest.fixture(scope="module")
def probe_env():
    old = os.environ.get("PYTHONPATH")
    paths = [str(SKELETON), str(GUARD_APP)]
    os.environ["PYTHONPATH"] = os.pathsep.join(paths + ([old] if old else []))
    yield
    if old is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = old


# ---------------------------------------------------------------- JSON files

@pytest.mark.parametrize("key", POWER_KEYS)
def test_plugin_json_golden(key):
    spec = POWERS[key]
    plugin = _json(spec["folder"] / "plugin.json")
    for field in ("$schema", "name", "version", "description", "author",
                  "keywords", "homepage", "repository", "license"):
        assert field in plugin, field
    assert plugin["name"] == spec["name"]
    assert plugin["version"] == _pyproject_version(spec["pyproject"])
    assert 0 < len(plugin["description"]) <= 200
    assert isinstance(plugin["author"], dict) and plugin["author"].get("name")
    assert spec["keywords"] <= set(plugin["keywords"])
    assert "hooks" not in plugin and "hook" not in plugin
    text = json.dumps(plugin)
    assert "${" not in text
    assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]", text), "absolute Windows path"
    assert "env" not in plugin
    assert _text(REPO / "LICENSE").startswith(plugin["license"])


def test_keyword_lists_share_only_red_rabbit():
    line = set(_json(POWERS["line"]["folder"] / "plugin.json")["keywords"])
    guard = set(_json(POWERS["guard"]["folder"] / "plugin.json")["keywords"])
    assert line & guard == {"red rabbit"}


@pytest.mark.parametrize("key", POWER_KEYS)
def test_mcp_json_golden(key):
    spec = POWERS[key]
    mcp = _json(spec["folder"] / "mcp.json")
    servers = mcp["mcpServers"]
    assert list(servers) == [spec["server"]]
    server = servers[spec["server"]]
    assert server["type"] == "stdio"
    assert server["command"] == spec["command"]
    assert "args" not in server and "env" not in server
    auto = server["autoApprove"]
    assert set(auto) == spec["read_only"] and len(auto) == len(set(auto))
    assert set(auto) <= spec["tools"]
    text = json.dumps(mcp)
    assert "${" not in text
    assert "/" not in server["command"] and "\\" not in server["command"]
    assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]", text)


# -------------------------------------------------------------------- skills

@pytest.mark.parametrize("key", POWER_KEYS)
def test_skill_files_golden(key):
    spec = POWERS[key]
    for path in _skill_files(key):
        assert path.is_file(), path
        assert not _raw(path).startswith(b"\xef\xbb\xbf")
        text = _text(path)
        meta = _front_matter(text)
        assert meta["name"] == path.parent.name
        assert meta["description"]
        assert re.search(r"^1\. ", text, re.MULTILINE), "no numbered steps"
        assert re.search(r"^2\. ", text, re.MULTILINE), "no second numbered step"
        named = {t for t in _backticked(text) if t in ALL_TOOLS}
        assert named, f"{path} names no tool"
        allowed = spec["tools"] | spec["optional"]
        assert named <= allowed, f"{path} names tools of another server: {named - allowed}"
        lowered = text.lower()
        assert "shell" in lowered and "never run" in lowered
        for banned in ("kiro-cli", "git worktree"):
            assert banned in text  # named only to forbid it
        assert "--list" + "-tools" not in text


@pytest.mark.parametrize("key", POWER_KEYS)
def test_no_scripts_folder(key):
    folder = POWERS[key]["folder"]
    assert not any(p.is_dir() and p.name == "scripts" for p in folder.rglob("*"))


def test_drill_skill_holds_commit_before_mark_step():
    text = _text(POWERS["line"]["folder"] / "skills" / "drill" / "SKILL.md")
    assert re.search(r"^\d+\. Commit the implementation changes of the task before the task is marked complete",
                     text, re.MULTILINE)
    assert not re.search(r"commit after (the task is )?(complet|mark)", text, re.IGNORECASE) or \
        "Never tell the user to commit after completion" in text


def test_drill_guards_skill_holds_verdict_rules():
    text = _text(GUARD_APP / "power" / "skills" / "drill-guards" / "SKILL.md")
    for word in ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN"):
        assert f"`{word}`" in text, word
    assert "`DID NOT RUN` is not a pass" in text
    assert re.search(r"Name the layer that held only when the stored result of that rule has a layer", text)
    assert "Never invent a layer" in text
    assert "`guard_drill`" in text and "`guard_drill_status`" in text
    assert "offline replay" in text and "no Kiro login and no credits" in text


# ----------------------------------------------------------------- READMEs

@pytest.mark.parametrize("key", POWER_KEYS)
def test_readme_golden(key):
    spec = POWERS[key]
    readme = _text(spec["folder"] / "README.md")
    assert "python -m redrabbit.mcpserver.probe" in readme
    assert f"python -m redrabbit.mcpserver.probe {spec['command']}" in readme
    assert "python -m pip install --user" in readme
    assert "starts nothing until a tool is called" in readme
    installed = f"power-{spec['name']}-{spec['server']}"
    plugin = _json(spec["folder"] / "plugin.json")
    mcp = _json(spec["folder"] / "mcp.json")
    derived = f"power-{plugin['name']}-{next(iter(mcp['mcpServers']))}"
    assert derived == installed
    assert derived in readme
    for tool in spec["tools"]:
        assert f"`{tool}`" in readme
    assert "--list" + "-tools" not in readme
    assert "confirm_credits" in readme


def test_line_readme_documents_ide_only_github_install():
    readme = _text(POWERS["line"]["folder"] / "README.md")
    assert "GitHub-URL install is documented for the IDE only" in readme


def test_guard_readme_ships_no_hook():
    readme = _text(POWERS["guard"]["folder"] / "README.md")
    assert "ships no Post_Task_Hook" in readme
    assert "Reference: the Line post-task hook (copy)" in readme
    assert "apps/line/docs/post-task-drill.json" in readme or '"PostTaskExec"' in readme


def _validate_trials(text: str) -> list[str]:
    """Return the problems of a TRIALS file. One row per trial and surface, any number of surfaces."""
    problems: list[str] = []
    for n in range(1, 14):
        rows = re.findall(rf"^T{n} \| .*$", text, re.MULTILINE)
        if not rows:
            problems.append(f"T{n}: no row")
        seen: set[str] = set()
        for row in rows:
            fields = [f.strip() for f in row.split("|")]
            if len(fields) != 6:
                problems.append(f"T{n}: not a six-field line")
                continue
            surface, version, date, status, evidence = fields[1:]
            if status not in {"not run", "passed", "failed"}:
                problems.append(f"T{n}: status {status!r}")
            elif status == "not run":
                if evidence != "-":
                    problems.append(f"T{n}: a trial that did not run holds no evidence")
            else:
                if evidence in {"", "-"}:
                    problems.append(f"T{n}: {status} needs evidence")
                if any(f in {"", "-"} for f in (surface, version, date)):
                    problems.append(f"T{n}: {status} needs surface, version and date")
            if surface in seen:
                problems.append(f"T{n}: surface {surface!r} appears twice")
            seen.add(surface)
    return problems

@pytest.mark.parametrize("key", POWER_KEYS)
def test_trials_file_lists_t1_to_t13(key):
    text = _text(POWERS[key]["folder"] / "TRIALS.md")
    assert "--list" + "-tools" not in text
    assert _validate_trials(text) == []


_T4_CLI = "T4 | CLI V3 | 3.5.0 | 2026-11-25 | passed | hold 150s survived: held 150, elapsed 151s"
_T4_IDE = "T4 | IDE | 1.2.3 | 2026-11-25 | failed | hold 150s did not survive: chat showed a timeout"


def _fixture_trials(*t4_rows: str) -> str:
    rows = [f"T{n} | - | - | - | not run | -" for n in range(1, 14) if n != 4]
    return "\n".join(rows + list(t4_rows)) + "\n"


def test_trials_validation_accepts_t4_for_cli_pass_and_ide_fail():
    assert _validate_trials(_fixture_trials(_T4_CLI, _T4_IDE)) == []


def test_trials_validation_rejects_a_duplicate_trial_and_surface():
    dup = _T4_CLI.replace("3.5.0", "3.6.0")
    problems = _validate_trials(_fixture_trials(_T4_CLI, dup))
    assert any("T4" in p and "CLI V3" in p and "twice" in p for p in problems)


def test_trials_validation_rejects_bad_status_missing_evidence_and_missing_trial():
    assert _validate_trials(_fixture_trials("T4 | CLI V3 | 3.5.0 | 2026-11-25 | passed | -"))
    assert _validate_trials(_fixture_trials("T4 | CLI V3 | 3.5.0 | 2026-11-25 | maybe | x"))
    assert _validate_trials(_fixture_trials("T4 | - | - | - | not run | something"))
    assert _validate_trials(_fixture_trials())


def test_no_file_mentions_list_tools():
    needle = "--list" + "-tools"
    for key in POWER_KEYS:
        for path in _all_files(POWERS[key]["folder"]):
            assert needle not in _text(path), path
    assert needle not in _text(Path(__file__))


# ------------------------------------------------------- folder composition

@pytest.mark.parametrize("key", POWER_KEYS)
def test_folder_holds_no_hook_or_steering_file(key):
    folder = POWERS[key]["folder"]
    files = [p.relative_to(folder).as_posix() for p in _all_files(folder)]
    allowed_json = {"plugin.json", "mcp.json"}
    for rel in files:
        lowered = rel.lower()
        assert not (lowered.endswith(".json") and rel not in allowed_json), f"extra json {rel}"
        assert "hook" not in Path(rel).name.lower(), rel
        assert "steering" not in lowered, rel
        assert ".kiro" not in lowered, rel
    expected = {"plugin.json", "mcp.json", "README.md", "TRIALS.md"} | {
        f"skills/{s}/SKILL.md" for s in POWERS[key]["skills"]
    }
    assert set(files) == expected


# -------------------------------------------------------------------- probes

def _probe_argv(key: str) -> list[str]:
    spec = POWERS[key]
    module, func = _script_module(spec["pyproject"], spec["command"])
    code = f"import sys; from {module} import {func}; sys.exit({func}())"
    return [sys.executable, "-c", code]


def test_line_probe_lists_exactly_the_line_tools(probe_env):
    result = run_probe(_probe_argv("line"))
    assert result.ok, result.problems
    names = set(result.tool_names)
    assert len(names) == len(result.tool_names)
    assert LINE_TOOLS <= names <= (LINE_TOOLS | LINE_OPTIONAL_TOOLS)
    assert not names & GUARD_TOOLS


def test_guard_probe_lists_exactly_the_guard_tools(probe_env):
    if not _guard_importable():
        pytest.skip("guarddrill is not importable in this environment")
    result = run_probe(_probe_argv("guard"))
    assert result.ok, result.problems
    assert set(result.tool_names) == GUARD_TOOLS
    assert len(result.tool_names) == len(GUARD_TOOLS)
    assert not set(result.tool_names) & (LINE_TOOLS | LINE_OPTIONAL_TOOLS)
