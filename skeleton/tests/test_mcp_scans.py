"""Scan tests and the static planning check for the wiring spec.

Feature: wiring. Requirements 2.10, 2.11, 3.13, 8.3, 8.10, 14.18, 14.19, 14.20.

Two kinds of test live here.

1. Source scans over the new modules and tests (open without encoding,
   the shell flag, the trust-all flag, imports from ``apps``, the list-tools
   flag, ``print`` in a Server module, the kiro-cli argument in
   ``childcmd.py``), plus a pin that four ``drillcmd`` constants exist.

2. A static planning check against ``PLANTER_OFF_LIMITS``. It reads the paths
   that the declaration lines of ``.kiro/specs/wiring/tasks.md`` and the
   "Edited files" table of ``design.md`` name as created or edited, and fails
   naming the path when one is an off-limits file, lies under an off-limits
   folder or matches an off-limits pattern. It makes no ``git diff`` call.

Honest limit: this check detects a wrong declaration in the plan only. It
cannot detect an actual edit to an existing off-limits file. That check is the
Driver trial T12 (``git diff --name-only <merge-base>..HEAD`` on the wiring
lane, compared with the tuple).

Forbidden strings are built from parts, so this file does not trip its own
scans.
"""

from __future__ import annotations

import ast
import fnmatch
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SKELETON = REPO / "skeleton"
TESTS_DIR = SKELETON / "tests"
MCP_DIR = SKELETON / "redrabbit" / "mcpserver"
GUARD_SERVER = REPO / "apps" / "guarddrill" / "guarddrill" / "mcpserver.py"
PROBE = MCP_DIR / "probe.py"
CHILDCMD = MCP_DIR / "childcmd.py"
TASKS_MD = REPO / ".kiro" / "specs" / "wiring" / "tasks.md"
DESIGN_MD = REPO / ".kiro" / "specs" / "wiring" / "design.md"

SHELL_TRUE = "shell" + "=" + "True"
TRUST_ALL = "--trust" + "-all-tools"
LIST_TOOLS = "--list" + "-tools"
KIRO_CLI_ARG = "--kiro" + "-cli"

# Literal Off_Limits_Tuple of the design ("Off-limits files (planter lane)").
# Entries ending in "/" are folder prefixes; entries with "*" are fnmatch
# patterns; the others are file paths.
PLANTER_OFF_LIMITS: tuple[str, ...] = (
    "skeleton/redrabbit/replay.py",
    "skeleton/redrabbit/drill.py",
    "skeleton/redrabbit/procguard.py",
    "skeleton/redrabbit/agents.py",
    "skeleton/redrabbit/kirohook.py",
    "skeleton/redrabbit/_guard.py",
    "skeleton/redrabbit/records.py",
    "skeleton/redrabbit/drillcmd.py",
    "skeleton/redrabbit/mapview.py",
    "skeleton/redrabbit/maptext.py",
    "skeleton/redrabbit/maphtml.py",
    "skeleton/redrabbit/outfiles.py",
    "skeleton/redrabbit/launchfail.py",
    "skeleton/redrabbit/planter/",
    "skeleton/tests/test_plant_*.py",
    "skeleton/tests/_plant_*.py",
    "skeleton/README.md",
    "apps/line/README.md",
    "apps/line/acceptance-planter-sample-b/",
    "apps/line/tests/test_check_acceptance.py",
)


# ---------------------------------------------------------------- helpers


def _new_python_files() -> list[Path]:
    files: list[Path] = []
    files.extend(sorted(MCP_DIR.glob("*.py")))
    if GUARD_SERVER.exists():
        files.append(GUARD_SERVER)
    files.extend(sorted(TESTS_DIR.glob("test_mcp_*.py")))
    files.extend(sorted(TESTS_DIR.glob("_mcp_*.py")))
    return files


def _new_test_files() -> list[Path]:
    return sorted(TESTS_DIR.glob("test_mcp_*.py")) + sorted(TESTS_DIR.glob("_mcp_*.py"))


def _server_modules() -> list[Path]:
    mods = [p for p in sorted(MCP_DIR.glob("*.py")) if p.name != "probe.py"]
    if GUARD_SERVER.exists():
        mods.append(GUARD_SERVER)
    return mods


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _tree(path: Path) -> ast.AST:
    return ast.parse(_read(path), filename=str(path))


def _rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def _is_open_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "open"
    if isinstance(func, ast.Attribute):
        return func.attr == "open"
    return False


def _import_roots(tree: ast.AST) -> list[str]:
    roots: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.extend(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.append(node.module.split(".")[0])
    return roots


# ---------------------------------------------------------------- source scans


def test_scan_covers_files() -> None:
    names = {p.name for p in _new_python_files()}
    assert "framework.py" in names
    assert "test_mcp_scans.py" in names
    assert "mcpserver.py" in names


def test_every_open_passes_encoding() -> None:
    bad: list[str] = []
    for path in _new_python_files():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call) and _is_open_call(node):
                if not any(kw.arg == "encoding" for kw in node.keywords):
                    bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"open() without encoding= at: {bad}"


def test_files_are_utf8_without_bom() -> None:
    for path in _new_python_files():
        assert not path.read_bytes().startswith(b"\xef\xbb\xbf"), _rel(path)


def test_no_shell_true() -> None:
    bad: list[str] = []
    for path in _new_python_files():
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.keyword) and node.arg == "shell":
                if isinstance(node.value, ast.Constant) and node.value.value is True:
                    bad.append(f"{_rel(path)}:{node.value.lineno}")
        if SHELL_TRUE in _read(path):
            bad.append(f"{_rel(path)} (text)")
    assert not bad, f"shell flag set to true at: {bad}"


def test_no_trust_all_tools() -> None:
    bad = [_rel(p) for p in _new_python_files() if TRUST_ALL in _read(p)]
    assert not bad, f"trust-all flag found in: {bad}"


def test_no_list_tools_flag_anywhere() -> None:
    bad = [_rel(p) for p in _new_python_files() if LIST_TOOLS in _read(p)]
    assert not bad, f"list-tools flag found in: {bad}"


def test_skeleton_never_imports_apps() -> None:
    bad: list[str] = []
    for path in _new_python_files():
        if SKELETON not in path.parents:
            continue
        for root in _import_roots(_tree(path)):
            if root in ("apps", "guarddrill"):
                bad.append(f"{_rel(path)} imports {root}")
    assert not bad, bad


def test_no_print_in_server_modules() -> None:
    bad: list[str] = []
    for path in _server_modules():
        for node in ast.walk(_tree(path)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                bad.append(f"{_rel(path)}:{node.lineno}")
    assert not bad, f"print( in a Server module at: {bad}"


def test_probe_is_exempt_from_print_scan() -> None:
    assert PROBE.exists()
    assert PROBE not in _server_modules()


def test_childcmd_has_no_kiro_cli_argument() -> None:
    assert CHILDCMD.exists()
    bad: list[int] = []
    for node in ast.walk(_tree(CHILDCMD)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.startswith(KIRO_CLI_ARG):
                bad.append(node.lineno)
    assert not bad, f"kiro-cli argument in childcmd.py at lines {bad}"


def test_drillcmd_constants_exist() -> None:
    from redrabbit import drillcmd

    for name in ("DEFAULT_GATES", "RECORD_NAME", "TEXT_NAME", "HTML_NAME"):
        assert hasattr(drillcmd, name), f"drillcmd.{name} is missing (planter lane rename?)"


# ---------------------------------------------------------------- third-party imports


def test_only_pytest_and_hypothesis_are_third_party() -> None:
    local = {p.stem for p in TESTS_DIR.glob("*.py")}
    first_party = {"redrabbit", "guarddrill"}
    allowed = {"pytest", "hypothesis"}
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    third: dict[str, set[str]] = {}
    for path in _new_test_files():
        for root in _import_roots(_tree(path)):
            if root in stdlib or root in local or root in first_party:
                continue
            third.setdefault(root, set()).add(path.name)
    assert set(third) <= allowed, f"unexpected third-party imports: {third}"


def test_hypothesis_is_pinned() -> None:
    import hypothesis

    assert hypothesis.__version__ == "6.150.0"
    req = REPO / "requirements-dev.txt"
    assert "hypothesis==6.150.0" in _read(req)


# ---------------------------------------------------------------- static planning check


def off_limits_hits(paths: list[str]) -> list[str]:
    """Return one message per path that the tuple forbids. No git call."""
    hits: list[str] = []
    for raw in paths:
        path = raw.replace("\\", "/")
        if path.startswith("./"):
            path = path[2:]
        for entry in PLANTER_OFF_LIMITS:
            if entry.endswith("/"):
                matched = path == entry.rstrip("/") or path.startswith(entry)
            elif "*" in entry or "?" in entry:
                matched = fnmatch.fnmatch(path, entry)
            else:
                matched = path == entry
            if matched:
                hits.append(f"{path} is off limits (entry {entry})")
                break
    return hits


_TOKEN = re.compile(r"`([^`\s]+)`")
_PATHISH = re.compile(r"^[\w.\-*/]+$")
_EXT = (".py", ".md", ".json", ".toml", ".txt", ".yml", ".yaml")
_DECLARATION = re.compile(r"^\s+- (Create|Edit|Write|File:|Files:)(\s|$)")
# A sentence that forbids an edit names a path without declaring it.
_PROHIBITION = re.compile(r"\b(do not|edit no|never|not edit)\b", re.IGNORECASE)


def _looks_like_path(token: str) -> bool:
    if not _PATHISH.match(token):
        return False
    return "/" in token or token.endswith(_EXT)


def declared_paths_from_tasks(text: str) -> list[str]:
    """Paths named by the declaration lines of tasks.md (Create, Edit, Write, File:)."""
    out: list[str] = []
    for line in text.splitlines():
        if not _DECLARATION.match(line):
            continue
        for sentence in re.split(r"(?<=[.;:])\s+", line):
            if _PROHIBITION.search(sentence):
                continue
            for token in _TOKEN.findall(sentence):
                if _looks_like_path(token):
                    out.append(token)
    return out


def edited_paths_from_design(text: str) -> list[str]:
    """First-column paths of the "Edited files outside the new modules" table."""
    marker = "Edited files outside the new modules"
    start = text.index(marker)
    out: list[str] = []
    seen_row = False
    for line in text[start:].splitlines()[1:]:
        if line.startswith("|"):
            seen_row = True
            first = line.split("|")[1].strip()
            m = re.match(r"`([^`]+)`", first)
            if m:
                out.append(m.group(1))
        elif seen_row:
            break
    return out


def test_tuple_includes_the_two_readmes() -> None:
    assert "skeleton/README.md" in PLANTER_OFF_LIMITS
    assert "apps/line/README.md" in PLANTER_OFF_LIMITS


def test_checker_flags_each_entry_kind() -> None:
    assert off_limits_hits(["skeleton/redrabbit/replay.py"])
    assert off_limits_hits(["skeleton/redrabbit/planter/new.py"])
    assert off_limits_hits(["skeleton/tests/test_plant_x.py"])
    assert off_limits_hits(["skeleton/tests/_plant_x.py"])
    assert off_limits_hits(["apps/line/README.md"])
    assert not off_limits_hits(
        ["skeleton/redrabbit/mcpserver/README.md", "apps/line/power/README.md", "README.md"]
    )


def test_plan_declares_paths() -> None:
    declared = declared_paths_from_tasks(_read(TASKS_MD))
    assert "skeleton/tests/test_mcp_scans.py" in declared
    edited = edited_paths_from_design(_read(DESIGN_MD))
    assert "skeleton/pyproject.toml" in edited
    assert "README.md" in edited


def test_plan_declares_no_off_limits_path() -> None:
    paths = declared_paths_from_tasks(_read(TASKS_MD)) + edited_paths_from_design(
        _read(DESIGN_MD)
    )
    hits = off_limits_hits(paths)
    assert not hits, f"wrong declaration in the plan: {hits}"
