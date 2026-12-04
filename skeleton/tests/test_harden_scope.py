"""Static scope and scan tests for the hardener (task 5.4).

Everything here reads source text or the syntax tree. Nothing is imported from the hardener, and
nothing starts git, pytest or ``kiro-cli``. The Off_Limits check reads declarations only: it cannot
see an actual edit (the Driver's baseline check covers that).

Scans that name a module the hardener has not built yet (``pipeline.py``) skip with a reason and
start to run as soon as the file exists.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
SKELETON = TESTS.parent
REPO = SKELETON.parent
PACKAGE = SKELETON / "redrabbit"
HARDENER = PACKAGE / "hardener"
SPEC = REPO / ".kiro" / "specs" / "hardener"

# The Off_Limits_Files table of the design, as a literal. A trailing "/" is a folder entry, a "*" is a
# pattern, anything else is one file.
OFF_LIMITS: tuple[str, ...] = (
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
    "skeleton/redrabbit/mcpserver/",
    "skeleton/pyproject.toml",
    "skeleton/tests/test_mcp_*.py",
    "skeleton/tests/_mcp_*.py",
    "apps/guarddrill/guarddrill/mcpserver.py",
    "apps/guarddrill/guarddrill/isolate.py",
    "apps/guarddrill/pyproject.toml",
    "apps/guarddrill/README.md",
    "apps/guarddrill/power/",
    "apps/guarddrill/tests/test_mcpserver.py",
    "apps/guarddrill/tests/_support.py",
    "apps/guarddrill/tests/test_isolation_unit.py",
    "apps/guarddrill/tests/test_prop_catalogue_roundtrip.py",
    "apps/line/power/",
    "apps/line/docs/",
    "README.md",
    ".kiro/specs/planter/",
    ".kiro/specs/wiring/",
)

# The two rows of the Engine-file change table. A third row (``procguard.py`` or ``gateenv.py``) is the
# conditional row: it is added here and to the design first, and the file is edited after.
ENGINE_ROWS: tuple[str, ...] = (
    "skeleton/redrabbit/__main__.py",
    "skeleton/redrabbit/gate.py",
)
CONDITIONAL_ROWS = ("skeleton/redrabbit/procguard.py", "skeleton/redrabbit/gateenv.py")

DOUBLE_NAMES = ("StubBoundary", "LeakyBoundary", "test-double")
RENDERER_MODULES = ("mapview", "maptext", "maphtml", "rendercmd", "promisemap")
DRILL_RECORD_WRITERS = ("write_record", "drill_record_to_dict")
RENDERCMD_LOADERS = frozenset({"load_record"})  # what rendercmd holds besides rendering: the record loader


# --- readers ----------------------------------------------------------------------------------

def py_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts and ".egg-info" not in str(p))


def parse(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def hardener_files() -> list[Path]:
    return py_files(HARDENER)


def imported_modules(tree: ast.AST) -> list[str]:
    """Every module named by an import statement, at any depth (function bodies included)."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


def top(name: str) -> str:
    return name.split(".", 1)[0]


# --- the scans, as functions over a syntax tree, so that each can be tried on a bad source -------

def opens_without_encoding(tree: ast.AST) -> list[int]:
    """Lines of an ``open(`` call (builtin or ``Path.open``) in text mode without ``encoding=``."""
    bad: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open":
            mode_index = 1
        elif isinstance(func, ast.Attribute) and func.attr == "open" and not (
                isinstance(func.value, ast.Name) and func.value.id == "os"):
            mode_index = 0
        else:
            continue
        keywords = {k.arg for k in node.keywords}
        if "encoding" in keywords or None in keywords:  # ``**options`` may carry it
            continue
        mode = None
        if len(node.args) > mode_index:
            mode = node.args[mode_index]
        else:
            mode = next((k.value for k in node.keywords if k.arg == "mode"), None)
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value:
            continue  # binary mode takes no encoding
        bad.append(node.lineno)
    return bad


def shell_true_calls(tree: ast.AST) -> list[int]:
    return [
        kw.value.lineno for node in ast.walk(tree) if isinstance(node, ast.Call)
        for kw in node.keywords
        if kw.arg == "shell" and not (isinstance(kw.value, ast.Constant) and kw.value.value is False)
    ]


def string_constants_with(tree: ast.AST, needle: str) -> list[int]:
    return [n.lineno for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and needle in n.value]


def apps_imports(tree: ast.AST) -> list[str]:
    return [m for m in imported_modules(tree) if top(m) == "apps"]


def bare_gate_calls(tree: ast.AST) -> list[int]:
    """Lines where ``SeededPytestGate(...)`` is called without ``isolation=``."""
    bad: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name == "SeededPytestGate" and "isolation" not in {k.arg for k in node.keywords}:
            bad.append(node.lineno)
    return bad


def _mentions_boundary(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Name) and "boundary" in n.id.lower()
               or isinstance(n, ast.Attribute) and "boundary" in n.attr.lower() for n in ast.walk(node))


def run_arm_without_boundary(tree: ast.AST) -> list[int]:
    """Lines of a ``run_arm`` call that is outside the boundary: no argument names the boundary (a
    ``boundary`` name, or an attribute such as ``world.boundary``) and the first argument is not the
    ``world`` whose boundary ``gateruns.run_arm`` starts (see ``run_arm_starts_the_world_boundary``),
    or the call sits in an ``except`` or ``finally`` body, which is a retry of a Gate_Run after a failure."""
    bad: list[int] = []

    def visit(node: ast.AST, in_handler: bool) -> None:
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name == "run_arm":
                with_boundary = any(_mentions_boundary(a) for a in [*node.args, *(k.value for k in node.keywords)])
                with_boundary = with_boundary or bool(
                    node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "world")
                if in_handler or not with_boundary:
                    bad.append(node.lineno)
        for field, value in ast.iter_fields(node):
            kids = value if isinstance(value, list) else [value]
            handler = in_handler or (isinstance(node, ast.ExceptHandler)) or (
                isinstance(node, ast.Try) and field == "finalbody")
            for kid in kids:
                if isinstance(kid, ast.AST):
                    visit(kid, handler)

    visit(tree, False)
    return bad


def run_arm_starts_the_world_boundary(tree: ast.AST) -> bool:
    """True when the ``run_arm`` function of ``tree`` starts its work through ``world.boundary.start``:
    the delegation that a ``run_arm(world, ...)`` call relies on.

    A function starts the boundary when it calls ``world.boundary.start``, or calls a function of the same
    module that does with ``world`` as its first argument. Neither call may sit in an ``except`` or
    ``finally`` body (a retry after a failure), and ``run_arm``'s first parameter must be ``world``.
    """
    functions = {fn.name: fn for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)}
    run_arm = functions.get("run_arm")
    if run_arm is None or not (run_arm.args.posonlyargs + run_arm.args.args) or \
            (run_arm.args.posonlyargs + run_arm.args.args)[0].arg != "world":
        return False

    def calls_outside_handlers(fn: ast.FunctionDef) -> list[ast.Call]:
        handled = {id(n) for h in ast.walk(fn)
                   for part in (h.body if isinstance(h, ast.ExceptHandler) else
                                h.finalbody if isinstance(h, ast.Try) else [])
                   for n in ast.walk(part)}
        return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and id(n) not in handled]

    def is_world_boundary_start(call: ast.Call) -> bool:
        f = call.func
        return (isinstance(f, ast.Attribute) and f.attr == "start" and isinstance(f.value, ast.Attribute)
                and f.value.attr == "boundary" and isinstance(f.value.value, ast.Name)
                and f.value.value.id == "world")

    starting = {name for name, fn in functions.items()
                if any(map(is_world_boundary_start, calls_outside_handlers(fn)))}
    grew = True
    while grew:
        grew = False
        for name, fn in functions.items():
            if name in starting:
                continue
            if any(isinstance(c.func, ast.Name) and c.func.id in starting and c.args
                   and isinstance(c.args[0], ast.Name) and c.args[0].id == "world"
                   for c in calls_outside_handlers(fn)):
                starting.add(name)
                grew = True
    return "run_arm" in starting

def non_stdlib_imports(tree: ast.AST, allowed: frozenset[str]) -> list[str]:
    return [m for m in imported_modules(tree) if top(m) not in allowed]


def _rendercmd_attributes(tree: ast.AST) -> set[str]:
    """The attributes read from the ``rendercmd`` module (``rendercmd.x`` or ``redrabbit.rendercmd.x``)."""
    return {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and (
        isinstance(n.value, ast.Name) and n.value.id == "rendercmd"
        or isinstance(n.value, ast.Attribute) and n.value.attr == "rendercmd")}


def renderer_imports(tree: ast.AST) -> list[str]:
    """Renderer modules a file imports to render. ``rendercmd`` also holds the record loader
    (``RENDERCMD_LOADERS``): an import of it counts unless the file uses it, and uses only the loader."""
    loads_only = bool(_rendercmd_attributes(tree)) and _rendercmd_attributes(tree) <= RENDERCMD_LOADERS
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            parts = node.module.split(".")
            if parts[0] == "redrabbit":
                if len(parts) > 1 and parts[1] in RENDERER_MODULES:
                    if not (parts[1:] == ["rendercmd"] and {a.name for a in node.names} <= RENDERCMD_LOADERS):
                        found.append(node.module)
                elif len(parts) == 1:
                    found.extend(f"redrabbit.{a.name}" for a in node.names if a.name in RENDERER_MODULES
                                 and not (a.name == "rendercmd" and loads_only))
        elif isinstance(node, ast.Import):
            found.extend(a.name for a in node.names
                         if a.name.split(".")[:1] == ["redrabbit"] and a.name.split(".")[1:2] and
                         a.name.split(".")[1] in RENDERER_MODULES
                         and not (a.name == "redrabbit.rendercmd" and loads_only))
    return found


def _in_memory_round_trip(call: ast.Call, parents: dict[int, ast.AST]) -> bool:
    """True for ``json.loads(json.dumps(<call>))``: the dictionary goes back into memory, never to a file."""
    dumps = parents.get(id(call))
    loads = parents.get(id(dumps)) if dumps is not None else None

    def is_json(node, name):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == name
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "json")

    return (is_json(dumps, "dumps") and dumps.args == [call] and not dumps.keywords
            and is_json(loads, "loads") and loads.args == [dumps])


def drill_record_writer_uses(tree: ast.AST) -> list[str]:
    """Uses of a drill record writer. ``write_record`` counts wherever it is named. ``drill_record_to_dict``
    counts unless it is called and the dictionary only goes back into memory (``_in_memory_round_trip``);
    importing it writes nothing."""
    parents = {id(kid): node for node in ast.walk(tree) for kid in ast.iter_child_nodes(node)}
    found: list[str] = []
    for node in ast.walk(tree):
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else (
            node.name if isinstance(node, ast.alias) else "")
        if name not in DRILL_RECORD_WRITERS:
            continue
        if name == "drill_record_to_dict":
            if isinstance(node, ast.alias):
                continue
            call = parents.get(id(node))
            if isinstance(call, ast.Call) and call.func is node and _in_memory_round_trip(call, parents):
                continue
        found.append(name)
    return found


# --- the Off_Limits matcher --------------------------------------------------------------------

def off_limits_hit(path: str, table: tuple[str, ...] = OFF_LIMITS) -> str | None:
    """The table entry that ``path`` equals, lies under, or matches. ``None`` when it hits none."""
    clean = path.strip().replace("\\", "/")
    for entry in table:
        if entry.endswith("/"):
            if clean.startswith(entry) or clean == entry.rstrip("/"):
                return entry
        elif "*" in entry:
            if fnmatch.fnmatchcase(clean, entry):
                return entry
        elif clean == entry:
            return entry
    return None


_PATH_PREFIXES = ("skeleton/", "apps/", ".kiro/")


def declared_paths(text: str) -> list[str]:
    """The repository paths that a markdown file names in backticks (``skeleton/...``, ``apps/...``,
    ``.kiro/...``), without spaces. A bare file name in prose is not a declaration."""
    found = re.findall(r"`([^`\n]+)`", text)
    return sorted({t for t in found if t.startswith(_PATH_PREFIXES) and not re.search(r"\s", t)})


def engine_rows(design_text: str) -> list[str]:
    """The first-column paths of the Engine-file change table of the design."""
    start = design_text.index("### Engine-file change table")
    section = design_text[start:]
    end = re.search(r"^(###? |\*\*)", section[len("### Engine-file change table"):], re.MULTILINE)
    if end:
        section = section[: len("### Engine-file change table") + end.start()]
    rows: list[str] = []
    for line in section.splitlines():
        match = re.match(r"\|\s*`([^`]+)`\s*\|", line)
        if match and match.group(1).startswith("skeleton/"):
            rows.append(match.group(1))
    return rows


# =============================================================================================
# the scans over the real tree
# =============================================================================================

def test_hardener_package_is_found():
    assert (HARDENER / "__init__.py").is_file()
    assert len(hardener_files()) >= 10


def test_every_open_call_has_an_encoding():
    bad = {rel(p): lines for p in hardener_files() if (lines := opens_without_encoding(parse(p)))}
    assert not bad, f"open() without encoding= at {bad}"


def test_no_shell_true():
    bad = {rel(p): lines for p in hardener_files() if (lines := shell_true_calls(parse(p)))}
    assert not bad, f"shell= other than False at {bad}"


def test_no_trust_all_tools_flag():
    bad = {rel(p): lines for p in hardener_files() if (lines := string_constants_with(parse(p), "--trust-all-tools"))}
    assert not bad, f"--trust-all-tools in {bad}"


def test_no_import_from_apps_under_skeleton():
    bad = {rel(p): found for p in py_files(SKELETON) if (found := apps_imports(parse(p)))}
    assert not bad, f"import from apps in {bad}"


def test_gateruns_never_builds_a_gate_without_isolation():
    path = HARDENER / "gateruns.py"
    tree = parse(path)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name) and n.func.id == "SeededPytestGate"]
    assert calls, "gateruns.py no longer constructs SeededPytestGate; update this scan"
    assert bare_gate_calls(tree) == []


def test_pipeline_never_retries_run_arm_outside_the_boundary():
    path = HARDENER / "pipeline.py"
    if not path.is_file():
        pytest.skip("pipeline.py is not built yet")
    assert run_arm_without_boundary(parse(path)) == []
    # a run_arm(world, ...) call counts as inside the boundary only because run_arm starts world.boundary
    assert run_arm_starts_the_world_boundary(parse(HARDENER / "gateruns.py"))


def test_isolate_launcher_imports_nothing_of_redrabbit():
    source = (HARDENER / "isolate_launcher.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    bad = [m for m in imported_modules(tree) if top(m) == "redrabbit"]
    assert bad == []



def test_judge_plugin_imports_only_the_standard_library_and_pytest():
    allowed = frozenset(sys.stdlib_module_names) | {"pytest", "_pytest"}  # _pytest is pytest's own package
    tree = parse(HARDENER / "judge_plugin.py")
    assert non_stdlib_imports(tree, allowed) == []
    assert "pytest" in {top(m) for m in imported_modules(tree)}


def _text_files_outside_tests() -> list[Path]:
    roots = [PACKAGE, REPO / "apps", SKELETON / "README.md", REPO / "README.md"]
    files: list[Path] = []
    for root in roots:
        if root.is_file():
            files.append(root)
            continue
        files.extend(p for p in root.rglob("*")
                     if p.is_file() and p.suffix in {".py", ".md", ".json", ".toml", ".txt"}
                     and "__pycache__" not in p.parts and ".venv" not in p.parts)
    return files


def _without_sidecar_identifiers(path: Path, text: str) -> str:
    """The text of ``path`` to scan. A report privacy sidecar (``*.privacy.json``) lists the public
    identifiers of the tracked source, the test doubles among them; that list names, it runs nothing.
    Its other keys are still scanned, and a sidecar that is not that JSON object is scanned whole."""
    if not path.name.endswith(".privacy.json"):
        return text
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if not isinstance(data, dict) or not isinstance(data.get("identifiers"), list):
        return text
    return json.dumps({key: value for key, value in data.items() if key != "identifiers"})


def test_boundary_doubles_and_test_double_string_live_only_under_skeleton_tests():
    bad: dict[str, list[str]] = {}
    for path in _text_files_outside_tests():
        text = _without_sidecar_identifiers(path, path.read_text(encoding="utf-8", errors="replace"))
        hits = [name for name in DOUBLE_NAMES if name in text]
        if hits:
            bad[rel(path)] = hits
    assert not bad, f"test doubles named outside skeleton/tests/: {bad}"
    # and they do exist under skeleton/tests, so the scan above is looking for something real
    world = (TESTS / "_harden_world.py").read_text(encoding="utf-8")
    assert all(name in world for name in DOUBLE_NAMES)


def test_no_hardener_module_imports_a_map_renderer():
    bad = {rel(p): found for p in hardener_files() if (found := renderer_imports(parse(p)))}
    assert not bad, f"promise map renderer imported in {bad}"


def test_no_hardener_module_writes_a_drill_record():
    bad = {rel(p): found for p in hardener_files() if (found := drill_record_writer_uses(parse(p)))}
    assert not bad, f"drill record writer used in {bad}"


# =============================================================================================
# the declarations: Off_Limits and the Engine-file change table
# =============================================================================================

def test_engine_file_change_table_has_exactly_the_two_rows():
    rows = engine_rows((SPEC / "design.md").read_text(encoding="utf-8"))
    assert rows == list(ENGINE_ROWS)
    assert not set(rows) & set(CONDITIONAL_ROWS)


def test_tasks_declare_no_path_of_procguard_or_gateenv():
    declared = declared_paths((SPEC / "tasks.md").read_text(encoding="utf-8"))
    present = [p for p in declared if p in CONDITIONAL_ROWS]
    allowed = [p for p in present if p in ENGINE_ROWS]  # only with the conditional row added to the table
    assert present == allowed, f"declared without a conditional row: {sorted(set(present) - set(allowed))}"


def test_no_declared_path_is_off_limits():
    tasks = declared_paths((SPEC / "tasks.md").read_text(encoding="utf-8"))
    declared = {*tasks, *ENGINE_ROWS}
    assert declared, "no declared paths were read"
    hits = {path: entry for path in sorted(declared) if (entry := off_limits_hit(path))}
    assert not hits, "; ".join(f"{path} is Off_Limits ({entry})" for path, entry in hits.items())


def test_off_limits_table_matches_the_design():
    text = (SPEC / "design.md").read_text(encoding="utf-8")
    start = text.index("### Off_Limits_Files table")
    end = text.index("The hardener's own new paths", start)
    paths: list[str] = []
    for line in text[start:end].splitlines():
        match = re.match(r"\|\s*(`[^|]+?)\s*\|", line)
        if match:
            cell = re.findall(r"`([^`]+)`", match.group(1))
            folder = cell[0].rpartition("/")[0]  # a bare name in a cell shares the first path's folder
            paths.extend(p if "/" in p or not folder else folder + "/" + p for p in cell)
    assert paths, "the design table was not read"
    assert sorted(paths) == sorted(OFF_LIMITS)
    assert all(off_limits_hit(p) for p in paths)


def test_the_hardeners_own_paths_are_not_off_limits():
    own = [
        "skeleton/redrabbit/hardener/",
        "skeleton/redrabbit/hardener/pipeline.py",
        "skeleton/tests/test_harden_scope.py",
        "skeleton/tests/_harden_world.py",
        "apps/line/acceptance-hardener-sample-b/check_acceptance.py",
        "apps/line/tests/test_check_acceptance_hardener.py",
        "skeleton/redrabbit/__main__.py",
        "skeleton/redrabbit/gate.py",
        ".kiro/specs/hardener/tasks.md",
    ]
    assert {p: off_limits_hit(p) for p in own if off_limits_hit(p)} == {}


# =============================================================================================
# the checkers catch what they are meant to catch
# =============================================================================================

@pytest.mark.parametrize("path, entry", [
    ("skeleton/redrabbit/replay.py", "skeleton/redrabbit/replay.py"),                 # equal
    ("skeleton/redrabbit/planter/new.py", "skeleton/redrabbit/planter/"),             # under a folder entry
    ("skeleton/redrabbit/planter/", "skeleton/redrabbit/planter/"),                   # the folder itself
    ("apps/line/power/x/y.md", "apps/line/power/"),
    ("skeleton/tests/test_plant_extra.py", "skeleton/tests/test_plant_*.py"),         # a pattern
    ("skeleton/tests/_mcp_support.py", "skeleton/tests/_mcp_*.py"),
])
def test_off_limits_matcher_catches(path, entry):
    assert off_limits_hit(path) == entry


@pytest.mark.parametrize("path", [
    "skeleton/redrabbit/hardener/pipeline.py", "skeleton/redrabbit/planter_extra.py",
    "skeleton/tests/test_harden_x.py", "skeleton/redrabbit/replay.pyc",
])
def test_off_limits_matcher_lets_other_paths_pass(path):
    assert off_limits_hit(path) is None


def test_off_limits_failure_names_the_path(monkeypatch):
    text = "Edit `skeleton/redrabbit/replay.py` and add `skeleton/redrabbit/planter/x.py`."
    hits = {p: off_limits_hit(p) for p in declared_paths(text) if off_limits_hit(p)}
    assert set(hits) == {"skeleton/redrabbit/replay.py", "skeleton/redrabbit/planter/x.py"}


def test_declared_paths_ignores_bare_names_and_prose():
    text = "`procguard.py` and `gateenv.py` stay; `skeleton/redrabbit/gate.py` and `tests/test_new.py::A` too."
    assert declared_paths(text) == ["skeleton/redrabbit/gate.py"]


def test_engine_rows_reads_a_table_and_sees_a_third_row():
    design = ("### Engine-file change table\n\n| File | Change |\n|---|---|\n"
              "| `skeleton/redrabbit/__main__.py` | x |\n| `skeleton/redrabbit/gate.py` | y |\n"
              "| `skeleton/redrabbit/procguard.py` | z |\n\n**after**\n| `skeleton/redrabbit/other.py` | no |\n")
    assert engine_rows(design) == ["skeleton/redrabbit/__main__.py", "skeleton/redrabbit/gate.py",
                                   "skeleton/redrabbit/procguard.py"]


def test_open_scan_catches_a_missing_encoding():
    bad = ast.parse(
        "open('a')\nopen('a', 'w')\nopen('a', mode='r')\npath.open('r')\n"
        "open('a', encoding='utf-8')\nopen('a', 'rb')\nopen('a', 'wb')\nos.open('a', 0)\nopen('a', **kw)\n"
        "open('a', mode='rb')\n")
    assert opens_without_encoding(bad) == [1, 2, 3, 4]


def test_shell_scan_catches_shell_true():
    tree = ast.parse("run(a, shell=True)\nrun(a, shell=False)\nrun(a)\nrun(a, shell=flag)\n")
    assert shell_true_calls(tree) == [1, 4]


def test_flag_scan_catches_the_flag_in_a_string():
    tree = ast.parse("x = ['kiro-cli', '--trust-all-tools']\ny = 'fine'\n")
    assert string_constants_with(tree, "--trust-all-tools") == [1]


def test_apps_import_scan():
    tree = ast.parse("import apps.line\nfrom apps import x\nfrom apps.guarddrill.a import b\nimport redrabbit\n"
                     "from appsly import q\n")
    assert apps_imports(tree) == ["apps.line", "apps", "apps.guarddrill.a"]


def test_bare_gate_scan():
    tree = ast.parse("SeededPytestGate()\nSeededPytestGate(isolation=iso)\ngate.SeededPytestGate(x)\n"
                     "gate.SeededPytestGate(isolation=None)\n")
    assert bare_gate_calls(tree) == [1, 3]


def test_run_arm_scan_names_a_retry_and_a_call_without_the_boundary():
    good = ast.parse("for i in range(6):\n    run_arm(world, boundary, a)\n")
    assert run_arm_without_boundary(good) == []
    also_good = ast.parse("run_arm(world, label, None, 'full', 0, role='base', boundary=world.boundary)\n")
    assert run_arm_without_boundary(also_good) == []
    retry = ast.parse("try:\n    run_arm(world, boundary, a)\nexcept OSError:\n    run_arm(world, boundary, a)\n")
    assert run_arm_without_boundary(retry) == [4]
    in_finally = ast.parse("try:\n    pass\nfinally:\n    run_arm(world, boundary, a)\n")
    assert run_arm_without_boundary(in_finally) == [4]
    no_boundary = ast.parse("run_arm(other, label, patch)\n")
    assert run_arm_without_boundary(no_boundary) == [1]
    delegated = ast.parse("run_arm(world, label, patch)\n")  # run_arm starts world.boundary itself
    assert run_arm_without_boundary(delegated) == []
    retry_delegated = ast.parse("try:\n    run_arm(world, a)\nexcept OSError:\n    run_arm(world, a)\n")
    assert run_arm_without_boundary(retry_delegated) == [4]


def test_the_boundary_start_scan_needs_world_boundary_start_outside_a_handler():
    good = ast.parse("def run_arm(world, label):\n    iso = world.boundary.start('base', area)\n")
    assert run_arm_starts_the_world_boundary(good)
    other = ast.parse("def run_arm(world, label):\n    iso = stub.start('base', area)\n")
    assert not run_arm_starts_the_world_boundary(other)
    only_retry = ast.parse("def run_arm(world, label):\n    try:\n        pass\n"
                           "    except OSError:\n        world.boundary.start('base', area)\n")
    assert not run_arm_starts_the_world_boundary(only_retry)
    assert not run_arm_starts_the_world_boundary(ast.parse("def other(world):\n    world.boundary.start()\n"))
    through = ast.parse("def run_arm(world, a):\n    return _inner(world, a)\n\n\n"
                        "def _inner(world, a):\n    return world.boundary.start('base', a)\n")
    assert run_arm_starts_the_world_boundary(through)
    other_world = ast.parse("def run_arm(world, a):\n    return _inner(stub, a)\n\n\n"
                            "def _inner(world, a):\n    return world.boundary.start('base', a)\n")
    assert not run_arm_starts_the_world_boundary(other_world)


def test_import_scans_see_function_level_imports():
    tree = ast.parse("def f():\n    import redrabbit.x\n    from os import path\n    import numpy\n")
    assert [m for m in imported_modules(tree) if top(m) == "redrabbit"] == ["redrabbit.x"]
    assert non_stdlib_imports(tree, frozenset(sys.stdlib_module_names)) == ["redrabbit.x", "numpy"]


def test_renderer_and_record_writer_scans():
    tree = ast.parse("from redrabbit import maptext\nfrom redrabbit.mapview import build_map_view\n"
                     "import redrabbit.rendercmd\nfrom redrabbit.records import CodeRabbit\n"
                     "outfiles.write_record(p, r)\nx = drill_record_to_dict(r)\n")
    assert renderer_imports(tree) == ["redrabbit.maptext", "redrabbit.mapview", "redrabbit.rendercmd"]
    assert drill_record_writer_uses(tree) == ["write_record", "drill_record_to_dict"]


def test_the_record_loader_of_rendercmd_and_an_in_memory_round_trip_are_no_rendering_or_writing():
    loader = ast.parse("from redrabbit import rendercmd\nrecord = rendercmd.load_record(p)\n")
    assert renderer_imports(loader) == []
    assert renderer_imports(ast.parse("from redrabbit.rendercmd import load_record\n")) == []
    renders = ast.parse("from redrabbit import rendercmd\nrendercmd.load_record(p)\nrendercmd.run_render(a)\n")
    assert renderer_imports(renders) == ["redrabbit.rendercmd"]
    assert renderer_imports(ast.parse("from redrabbit.rendercmd import load_record, run_render\n")) == [
        "redrabbit.rendercmd"]
    trip = ast.parse("from redrabbit.records import drill_record_to_dict\n"
                     "r = drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))\n")
    assert drill_record_writer_uses(trip) == []
    to_file = ast.parse("path.write_text(json.dumps(drill_record_to_dict(record)), encoding='utf-8')\n")
    assert drill_record_writer_uses(to_file) == ["drill_record_to_dict"]
    passed_on = ast.parse("save(drill_record_to_dict)\n")
    assert drill_record_writer_uses(passed_on) == ["drill_record_to_dict"]


def test_the_double_scan_skips_only_the_identifier_list_of_a_privacy_sidecar(tmp_path):
    sidecar = tmp_path / "r.json.0123456789ab.privacy.json"
    text = json.dumps({"format": "rr-privacy/1", "identifiers": ["StubBoundary"], "tracked_paths": []})
    assert not any(name in _without_sidecar_identifiers(sidecar, text) for name in DOUBLE_NAMES)
    leaked = json.dumps({"format": "rr-privacy/1", "identifiers": [], "tracked_paths": ["StubBoundary.py"]})
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, leaked)
    assert "StubBoundary" in _without_sidecar_identifiers(tmp_path / "notes.json", text)
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, "StubBoundary {")
