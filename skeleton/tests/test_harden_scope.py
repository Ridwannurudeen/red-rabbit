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
import hashlib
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


def _parents(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(kid): node for node in ast.walk(tree) for kid in ast.iter_child_nodes(node)}


# ``try`` with ``except``, and ``try`` with ``except*`` (a different node class since Python 3.11)
_TRY_NODES = (ast.Try, getattr(ast, "TryStar", ast.Try))


def _handler_nodes(fn: ast.AST) -> set[int]:
    """Ids of the nodes inside an ``except``, ``except*`` or ``finally`` body of ``fn``: a retry after a failure."""
    return {id(n) for h in ast.walk(fn)
            for part in (h.body if isinstance(h, ast.ExceptHandler) else
                         h.finalbody if isinstance(h, _TRY_NODES) else [])
            for n in ast.walk(part)}


GATERUNS_MODULE = "redrabbit.hardener.gateruns"


def _dotted(node: ast.AST) -> str:
    """``a.b.c`` for a chain of names and attributes, else the empty string."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _bound_names(tree: ast.AST, skip: frozenset[int] | set[int] = frozenset()) -> list[str]:
    """Every name that ``tree`` binds, once per binding: an assignment or ``del`` target, a def, a class, a
    parameter, an ``except ... as`` name, a ``match`` capture, an import (except the alias nodes in ``skip``)."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.append(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, ast.alias) and id(node) not in skip:
            names.append((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.append(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            names.append(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.append(node.rest)
    return names


def _gateruns_run_arm_names(tree: ast.AST) -> tuple[set[str], set[str], bool]:
    """(names of the ``gateruns`` module, names of its ``run_arm``, whether ``redrabbit.hardener.gateruns``
    may be written out in full) that ``tree`` imports from the real ``redrabbit.hardener.gateruns`` and
    never rebinds in any other way (an assignment, a def, a class, a parameter, a loop or ``with`` target,
    another import of the same name). The full dotted form needs ``import redrabbit.hardener.gateruns`` and
    a ``redrabbit`` that nothing else binds."""
    modules: set[str] = set()
    direct: set[str] = set()
    legit: set[int] = set()
    dotted = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                if node.module == "redrabbit.hardener" and a.name == "gateruns":
                    modules.add(a.asname or a.name)
                    legit.add(id(a))
                elif node.module == GATERUNS_MODULE and a.name == "run_arm" and a.asname is None:
                    direct.add(a.name)
                    legit.add(id(a))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == GATERUNS_MODULE and a.asname:
                    modules.add(a.asname)
                    legit.add(id(a))
                elif a.asname is None and (a.name == "redrabbit" or a.name.startswith("redrabbit.")):
                    dotted = dotted or a.name == GATERUNS_MODULE  # binds ``redrabbit`` to the package itself
                    legit.add(id(a))
    other = set(_bound_names(tree, legit))
    return modules - other, direct - other, dotted and "redrabbit" not in other


def _is_gateruns_run_arm(func: ast.AST, modules: set[str], direct: set[str], dotted: bool) -> bool:
    """Whether ``func`` (the callee of a call) is the ``run_arm`` of the real gateruns module."""
    if isinstance(func, ast.Name):
        return func.id in direct
    return (isinstance(func, ast.Attribute) and func.attr == "run_arm"
            and (isinstance(func.value, ast.Name) and func.value.id in modules
                 or dotted and _dotted(func.value) == GATERUNS_MODULE))


def run_arm_without_boundary(tree: ast.AST) -> list[int]:
    """Lines of a ``run_arm`` use that is outside the boundary.

    A call is outside when no argument names the boundary (a ``boundary`` name, or an attribute such as
    ``world.boundary``) and it is not ``gateruns.run_arm(world, ...)`` of the real gateruns module (see
    ``gate_paths_start_the_world_boundary``, which holds for that function), or when it sits in an
    ``except`` or ``finally`` body (a retry of a Gate_Run after a failure). Any other use of the name
    ``run_arm`` (an alias, an assignment, an argument, ``getattr(x, "run_arm")``) is outside too, since a
    call through it is not seen as a ``run_arm`` call.
    """
    modules, direct, dotted = _gateruns_run_arm_names(tree)
    parents = _parents(tree)
    bad: set[int] = set()

    def visit(node: ast.AST, in_handler: bool) -> None:
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name == "run_arm":
                with_boundary = any(_mentions_boundary(a) for a in [*node.args, *(k.value for k in node.keywords)])
                with_boundary = with_boundary or bool(
                    _is_gateruns_run_arm(func, modules, direct, dotted)
                    and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "world")
                if in_handler or not with_boundary:
                    bad.add(node.lineno)
        for field, value in ast.iter_fields(node):
            handler = in_handler or (isinstance(node, _TRY_NODES) and field in ("handlers", "finalbody"))
            for kid in value if isinstance(value, list) else [value]:
                if isinstance(kid, ast.AST):
                    visit(kid, handler)

    visit(tree, False)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Name, ast.Attribute)) and (
                node.id if isinstance(node, ast.Name) else node.attr) == "run_arm":
            call = parents.get(id(node))
            if not (isinstance(call, ast.Call) and call.func is node):
                bad.add(node.lineno)
        elif isinstance(node, ast.alias) and node.name.split(".")[-1] == "run_arm" and node.asname:
            bad.add(getattr(node, "lineno", 0) or 0)
        elif isinstance(node, ast.Constant) and node.value == "run_arm":
            bad.add(node.lineno)
    return sorted(bad)


def gate_paths_start_the_world_boundary(tree: ast.AST) -> bool:
    """True when every gate path that ``run_arm`` of ``tree`` reaches starts its own boundary.

    ``run_arm`` must take ``world`` first. The functions it reaches through calls that pass ``world`` as
    the first argument, and ``run_arm`` itself, are searched for a gate (a ``SeededPytestGate`` call). There
    must be at least one, and each one is checked on its own, so a boundary start in one function never
    certifies the gate of another: the function takes ``world`` first, calls ``world.boundary.start`` outside
    any ``except``, ``except*`` or ``finally`` body, binds the answer to a name that nothing else in the
    function binds (no reassignment), and runs every gate in it with ``isolation=`` that name, after the start.
    """
    functions = {fn.name: fn for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)}

    def first_param(fn: ast.FunctionDef) -> str:
        params = fn.args.posonlyargs + fn.args.args
        return params[0].arg if params else ""

    run_arm = functions.get("run_arm")
    if run_arm is None or first_param(run_arm) != "world":
        return False
    reached = {"run_arm"}
    queue = ["run_arm"]
    while queue:
        fn = functions[queue.pop()]
        for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
            callee = call.func.id if isinstance(call.func, ast.Name) else ""
            if (callee in functions and callee not in reached and call.args
                    and isinstance(call.args[0], ast.Name) and call.args[0].id == "world"):
                reached.add(callee)
                queue.append(callee)

    def is_world_boundary_start(call: ast.AST) -> bool:
        f = call.func if isinstance(call, ast.Call) else None
        return (isinstance(f, ast.Attribute) and f.attr == "start" and isinstance(f.value, ast.Attribute)
                and f.value.attr == "boundary" and isinstance(f.value.value, ast.Name)
                and f.value.value.id == "world")

    def gate_calls(fn: ast.FunctionDef) -> list[ast.Call]:
        return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and (
            isinstance(n.func, ast.Name) and n.func.id == "SeededPytestGate"
            or isinstance(n.func, ast.Attribute) and n.func.attr == "SeededPytestGate")]

    gates = 0
    for name in sorted(reached):
        fn = functions[name]
        runs = gate_calls(fn)
        if not runs:
            continue
        gates += 1
        handled = _handler_nodes(fn)
        started: dict[str, int] = {}  # name bound to the answer of world.boundary.start -> its line
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assign) and id(node) not in handled and is_world_boundary_start(node.value)
                    and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
                started[node.targets[0].id] = node.lineno
        if first_param(fn) != "world" or not started:
            return False
        bound = _bound_names(fn)
        if any(bound.count(answer) != 1 for answer in started):  # the answer is bound once: no reassignment
            return False
        for run in runs:
            iso = next((k.value for k in run.keywords if k.arg == "isolation"), None)
            if (id(run) in handled or not isinstance(iso, ast.Name) or iso.id not in started
                    or started[iso.id] > run.lineno):
                return False
    return gates > 0



def non_stdlib_imports(tree: ast.AST, allowed: frozenset[str]) -> list[str]:
    return [m for m in imported_modules(tree) if top(m) not in allowed]


def _rendercmd_only_loads(tree: ast.AST) -> bool:
    """True when the file uses the ``rendercmd`` module it imports only to read a record: every use of the
    module (its imported name, an alias of it, or ``redrabbit.rendercmd``) is an attribute named in
    ``RENDERCMD_LOADERS``, and there is at least one. A bare use (an assignment, an argument, ``getattr``,
    a second name for the module) is not a loader use."""
    parents = _parents(tree)
    names: set[str] = set()
    dotted = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "redrabbit":
            names.update(a.asname or a.name for a in node.names if a.name == "rendercmd")
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "redrabbit.rendercmd":
                    dotted = dotted or a.asname is None
                    if a.asname:
                        names.add(a.asname)
    uses: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in names:
            uses.append(node)
        elif dotted and isinstance(node, ast.Attribute) and node.attr == "rendercmd" and _dotted(node) == "redrabbit.rendercmd":
            uses.append(node)
    def loads(node: ast.AST) -> bool:
        parent = parents.get(id(node))
        return isinstance(parent, ast.Attribute) and parent.value is node and parent.attr in RENDERCMD_LOADERS
    return bool(uses) and all(loads(use) for use in uses)


def renderer_imports(tree: ast.AST) -> list[str]:
    """Renderer modules a file imports to render. ``rendercmd`` also holds the record loader
    (``RENDERCMD_LOADERS``): an import of it counts unless the file uses it, and uses only the loader."""
    loads_only = _rendercmd_only_loads(tree)
    found: list[str] = []
    parents = _parents(tree)
    # ``import redrabbit`` or ``import redrabbit as rr``: ``rr.maptext`` and ``rr.rendercmd.run_render`` render
    package = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
               for a in n.names if a.name == "redrabbit"}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr in RENDERER_MODULES
                and isinstance(node.value, ast.Name) and node.value.id in package):
            use = parents.get(id(node))
            if not (node.attr == "rendercmd" and isinstance(use, ast.Attribute) and use.value is node
                    and use.attr in RENDERCMD_LOADERS):
                found.append(f"redrabbit.{node.attr}")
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


def _round_trip_names(tree: ast.AST) -> tuple[set[str], set[str], bool, bool]:
    """(names of the real ``drill_record_from_dict``, names of the real ``redrabbit.records`` module, whether
    ``redrabbit.records`` may be written out in full, whether ``json`` is the real module) that ``tree``
    imports and never rebinds in any other way."""
    direct: set[str] = set()
    modules: set[str] = set()
    legit: set[int] = set()
    dotted = real_json = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                if node.module == "redrabbit.records" and a.name == "drill_record_from_dict" and a.asname is None:
                    direct.add(a.name)
                    legit.add(id(a))
                elif node.module == "redrabbit" and a.name == "records":
                    modules.add(a.asname or a.name)
                    legit.add(id(a))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "json" and a.asname is None:
                    real_json = True
                    legit.add(id(a))
                elif a.name == "redrabbit.records" and a.asname:
                    modules.add(a.asname)
                    legit.add(id(a))
                elif a.asname is None and (a.name == "redrabbit" or a.name.startswith("redrabbit.")):
                    dotted = dotted or a.name == "redrabbit.records"  # binds ``redrabbit`` to the package itself
                    legit.add(id(a))
    other = set(_bound_names(tree, legit))
    return direct - other, modules - other, dotted and "redrabbit" not in other, real_json and "json" not in other


def _in_memory_round_trip(call: ast.Call, parents: dict[int, ast.AST], names: tuple[set[str], set[str], bool, bool]) -> bool:
    """True for ``drill_record_from_dict(json.loads(json.dumps(<call>)))``: the dictionary is rebuilt as a
    record in memory, by the existing reconstruction (the one imported from ``redrabbit.records``), with the
    real ``json``, and never goes to a file."""
    direct, modules, dotted, real_json = names
    dumps = parents.get(id(call))
    loads = parents.get(id(dumps)) if dumps is not None else None
    rebuilt = parents.get(id(loads)) if loads is not None else None

    def is_json(node, name):
        return (real_json and isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == name and isinstance(node.func.value, ast.Name) and node.func.value.id == "json")

    def is_from_dict(node):
        f = node.func if isinstance(node, ast.Call) else None
        return (isinstance(f, ast.Name) and f.id in direct
                or isinstance(f, ast.Attribute) and f.attr == "drill_record_from_dict"
                and (isinstance(f.value, ast.Name) and f.value.id in modules
                     or dotted and _dotted(f.value) == "redrabbit.records"))

    return (is_json(dumps, "dumps") and dumps.args == [call] and not dumps.keywords
            and is_json(loads, "loads") and loads.args == [dumps] and not loads.keywords
            and is_from_dict(rebuilt) and rebuilt.args == [loads] and not rebuilt.keywords)


def drill_record_writer_uses(tree: ast.AST) -> list[str]:
    """Uses of a drill record writer. ``write_record`` counts wherever it is named. ``drill_record_to_dict``
    counts unless it is called and the dictionary only goes back into memory (``_in_memory_round_trip``);
    importing it under its own name writes nothing, importing it under another name hides later calls. A
    string equal to a writer name (``getattr(module, "write_record")``) counts."""
    parents = _parents(tree)
    names = _round_trip_names(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else (
            node.name if isinstance(node, ast.alias) else node.value if isinstance(node, ast.Constant)
            and isinstance(node.value, str) else "")
        if name not in DRILL_RECORD_WRITERS:
            continue
        if name == "drill_record_to_dict":
            if isinstance(node, ast.alias) and node.asname is None:
                continue
            call = parents.get(id(node))
            if isinstance(call, ast.Call) and call.func is node and _in_memory_round_trip(call, parents, names):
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
    # a gateruns.run_arm(world, ...) call counts as inside the boundary only because every gate path that
    # run_arm reaches starts world.boundary itself
    assert gate_paths_start_the_world_boundary(parse(HARDENER / "gateruns.py"))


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


SIDECAR_KEYS = frozenset({"format", "identifiers", "record_sha256", "tracked_paths"})


def _is_privacy_sidecar(path: Path, data: object) -> bool:
    """Whether ``data`` is the report privacy sidecar of a record that sits beside ``path``: the exact keys,
    the format word, lists of strings, and the ``record_sha256`` of that record (``<record>.<12 hex>.privacy.json``)."""
    match = re.fullmatch(r"(?P<record>.+)\.[0-9a-f]{12}\.privacy\.json", path.name)
    if match is None or not isinstance(data, dict) or set(data) != SIDECAR_KEYS:
        return False
    if data["format"] != "rr-privacy/1":
        return False
    if not all(isinstance(data[key], list) and all(isinstance(x, str) for x in data[key])
               for key in ("identifiers", "tracked_paths")):
        return False
    record = path.with_name(match.group("record"))
    try:
        return hashlib.sha256(record.read_bytes()).hexdigest() == data["record_sha256"]
    except OSError:
        return False


def _without_sidecar_identifiers(path: Path, text: str) -> str:
    """The text of ``path`` to scan. A report privacy sidecar (``*.privacy.json``) lists the public
    identifiers of the tracked source, the test doubles among them; that list names, it runs nothing.
    Only a file of the sidecar's exact shape, keyed to the record beside it, is exempted, and only its
    ``identifiers``: its other keys are still scanned. Anything else is scanned whole."""
    if not path.name.endswith(".privacy.json"):
        return text
    def members(pairs: list[tuple[str, object]]) -> dict[str, object]:
        keys = [key for key, _ in pairs]
        if len(set(keys)) != len(keys):
            raise ValueError("a key appears twice")  # json would keep the last and hide the first
        return dict(pairs)

    try:
        data = json.loads(text, object_pairs_hook=members)
    except ValueError:
        return text
    if not _is_privacy_sidecar(path, data):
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


GATERUNS = "from redrabbit.hardener import gateruns\n"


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
    assert run_arm_without_boundary(ast.parse("run_arm(world, label, patch)\n")) == [1]  # no import of gateruns
    delegated = ast.parse(GATERUNS + "gateruns.run_arm(world, label, patch)\n")  # run_arm starts world.boundary
    assert run_arm_without_boundary(delegated) == []
    direct = ast.parse("from redrabbit.hardener.gateruns import run_arm\nrun_arm(world, label, patch)\n")
    assert run_arm_without_boundary(direct) == []
    retry_delegated = ast.parse(GATERUNS + "try:\n    gateruns.run_arm(world, a)\nexcept OSError:\n"
                                "    gateruns.run_arm(world, a)\n")
    assert run_arm_without_boundary(retry_delegated) == [5]


def test_run_arm_scan_binds_the_exception_to_the_real_gateruns_function():
    # evasion: another module's, a local, a rebound or a differently imported run_arm named like it
    other_module = "from elsewhere import run_arm\nrun_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(other_module)) == [2]
    other_gateruns = "from elsewhere import gateruns\ngateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(other_gateruns)) == [2]
    local = GATERUNS + "def run_arm(world, *a):\n    return None\n\nrun_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(local)) == [5]
    rebound = GATERUNS + "gateruns = stub\ngateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(rebound)) == [3]
    method = GATERUNS + "obj.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(method)) == [2]
    aliased_import = "from redrabbit.hardener.gateruns import run_arm as go\ngo(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(aliased_import)) == [1]
    # evasion: a name for run_arm that the call scan cannot see as a call
    alias = GATERUNS + "go = gateruns.run_arm\ngo(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(alias)) == [2]
    passed = GATERUNS + "for fn in (gateruns.run_arm,):\n    fn(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(passed)) == [2]
    by_name = GATERUNS + "getattr(gateruns, 'run_arm')(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(by_name)) == [2]


GATE_PATH = (
    "def run_arm(world, label):\n    return _run(world, label)\n\n\n"
    "def _run(world, label):\n    iso = world.boundary.start('base', area)\n"
    "    return SeededPytestGate(isolation=iso).run(tree)\n"
)


def test_the_gate_path_scan_needs_each_reached_gate_to_start_its_own_boundary():
    assert gate_paths_start_the_world_boundary(ast.parse(GATE_PATH))
    both = ast.parse(GATE_PATH + "\n\ndef _more(world, label):\n    iso = world.boundary.start('base', a)\n"
                     "    return SeededPytestGate(isolation=iso).run(tree)\n"
                     "\n\ndef _tail(world, label):\n    return _more(world, label)\n")
    assert gate_paths_start_the_world_boundary(both)
    # evasion: one gate path starts a boundary, another reachable gate path starts none
    other_path = ("def run_arm(world, label):\n    _one(world, label)\n    return _two(world, label)\n\n\n"
                  "def _one(world, label):\n    iso = world.boundary.start('base', area)\n"
                  "    return SeededPytestGate(isolation=iso).run(tree)\n\n\n"
                  "def _two(world, label):\n    return SeededPytestGate(isolation=None).run(tree)\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(other_path))
    borrowed = ("def run_arm(world, label):\n    iso = world.boundary.start('base', area)\n    _two(world, label)\n"
                "    return SeededPytestGate(isolation=iso).run(tree)\n\n\n"
                "def _two(world, label):\n    iso = None\n    return SeededPytestGate(isolation=iso).run(tree)\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(borrowed))
    # a gate in the function that starts, but run with an isolation that the start did not give
    foreign = GATE_PATH.replace("isolation=iso", "isolation=other")
    assert not gate_paths_start_the_world_boundary(ast.parse(foreign))
    late = GATE_PATH.replace("    iso = world.boundary.start('base', area)\n    return SeededPytestGate(isolation=iso).run(tree)\n",
                             "    answer = SeededPytestGate(isolation=iso).run(tree)\n"
                             "    iso = world.boundary.start('base', area)\n    return answer\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(late))
    other = GATE_PATH.replace("world.boundary.start", "stub.start")
    assert not gate_paths_start_the_world_boundary(ast.parse(other))
    only_retry = ("def run_arm(world, label):\n    try:\n        pass\n    except OSError:\n"
                  "        iso = world.boundary.start('base', area)\n"
                  "        return SeededPytestGate(isolation=iso).run(tree)\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(only_retry))
    assert not gate_paths_start_the_world_boundary(ast.parse(GATE_PATH.replace("def run_arm(world,", "def run_arm(stub,")))
    unreached = GATE_PATH.replace("_run(world, label)\n\n", "None\n\n", 1)
    assert not gate_paths_start_the_world_boundary(ast.parse(unreached))  # no gate reached at all
    assert not gate_paths_start_the_world_boundary(ast.parse("def other(world):\n    world.boundary.start()\n"))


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
    trip = ast.parse("import json\nfrom redrabbit.records import drill_record_from_dict, drill_record_to_dict\n"
                     "r = drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))\n")
    assert drill_record_writer_uses(trip) == []
    to_file = ast.parse("path.write_text(json.dumps(drill_record_to_dict(record)), encoding='utf-8')\n")
    assert drill_record_writer_uses(to_file) == ["drill_record_to_dict"]
    passed_on = ast.parse("save(drill_record_to_dict)\n")
    assert drill_record_writer_uses(passed_on) == ["drill_record_to_dict"]


def test_the_renderer_scan_sees_an_alias_of_rendercmd_beside_a_loader_use():
    rendering = ("import redrabbit.rendercmd as rc\nrc.run_render(a)\n",
                 "from redrabbit import rendercmd\nrendercmd.load_record(p)\nrc = rendercmd\nrc.run_render(a)\n",
                 "from redrabbit import rendercmd as rc\nrc.load_record(p)\nrender = rc.run_render\nrender(a)\n",
                 "from redrabbit import rendercmd\nrendercmd.load_record(p)\ngetattr(rendercmd, 'run_render')(a)\n",
                 "from redrabbit import rendercmd\nrendercmd.load_record(p)\nuse(rendercmd)\n",
                 "import redrabbit.rendercmd\nredrabbit.rendercmd.load_record(p)\nredrabbit.rendercmd.run_render(a)\n",
                 "from redrabbit.rendercmd import *\n",
                 "from redrabbit import rendercmd\n")
    for source in rendering:
        assert renderer_imports(ast.parse(source)), source
    loading = ("import redrabbit.rendercmd\nredrabbit.rendercmd.load_record(p)\n",
               "from redrabbit import rendercmd as rc\nrc.load_record(p)\n")
    for source in loading:
        assert renderer_imports(ast.parse(source)) == [], source


def test_the_record_writer_scan_sees_aliases_strings_and_a_round_trip_written_to_disk():
    for source in ("from redrabbit.records import drill_record_to_dict as dump\nx = dump(record)\n",
                   "from redrabbit.outfiles import write_record as save\nsave(p, r)\n",
                   "dump = records.drill_record_to_dict\nx = dump(record)\n",
                   "getattr(records, 'drill_record_to_dict')(record)\n",
                   "getattr(outfiles, 'write_record')(p, r)\n",
                   "path.write_text(json.dumps(json.loads(json.dumps(drill_record_to_dict(record)))))\n",
                   "json.dump(json.loads(json.dumps(drill_record_to_dict(record))), handle)\n",
                   "path.write_text(json.dumps(drill_record_to_dict(record)))\n",
                   "other(json.loads(json.dumps(drill_record_to_dict(record))))\n",
                   "drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record), indent=2)))\n",
                   "drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))), path)\n"):
        assert drill_record_writer_uses(ast.parse(source)), source
    assert drill_record_writer_uses(ast.parse(
        "import json\nfrom redrabbit import records\n"
        "x = records.drill_record_from_dict(json.loads(json.dumps(records.drill_record_to_dict(r))))\n")) == []


def _sidecar_beside_a_record(folder, **changes):
    record = folder / "drill-record.json"
    record.write_text("{}", encoding="utf-8")
    data = {"format": "rr-privacy/1", "identifiers": ["StubBoundary"], "tracked_paths": [],
            "record_sha256": hashlib.sha256(record.read_bytes()).hexdigest()}
    data.update(changes)
    return folder / "drill-record.json.0123456789ab.privacy.json", data


def test_the_double_scan_skips_only_the_identifier_list_of_a_privacy_sidecar(tmp_path):
    sidecar, data = _sidecar_beside_a_record(tmp_path)
    text = json.dumps(data)
    assert not any(name in _without_sidecar_identifiers(sidecar, text) for name in DOUBLE_NAMES)
    leaked = json.dumps({**data, "identifiers": [], "tracked_paths": ["StubBoundary.py"]})
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, leaked)
    assert "StubBoundary" in _without_sidecar_identifiers(tmp_path / "notes.json", text)
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, "StubBoundary {")


def test_the_double_scan_exempts_no_file_that_only_looks_like_a_privacy_sidecar(tmp_path):
    sidecar, data = _sidecar_beside_a_record(tmp_path)
    shapes = {
        "an extra key": {**data, "notes": "StubBoundary"},
        "a missing key": {k: v for k, v in data.items() if k != "tracked_paths"},
        "another format": {**data, "format": "other/1"},
        "an identifier that is no string": {**data, "identifiers": [{"x": "StubBoundary"}]},
        "a nested list": {**data, "identifiers": [["StubBoundary"]]},
        "identifiers that are no list": {**data, "identifiers": "StubBoundary"},
        "another record's digest": {**data, "record_sha256": "0" * 64},
        "tracked paths that are no strings": {**data, "tracked_paths": [3]},
    }
    for label, shape in shapes.items():
        assert "StubBoundary" in _without_sidecar_identifiers(sidecar, json.dumps(shape)), label
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, json.dumps([data]))
    assert "StubBoundary" in _without_sidecar_identifiers(tmp_path / "x.privacy.json", json.dumps(data))  # no record
    (tmp_path / "drill-record.json").unlink()
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, json.dumps(data))


def test_the_scans_see_a_retry_in_an_except_star_body():
    retry = ast.parse("try:\n    run_arm(world, boundary, a)\nexcept* OSError:\n    run_arm(world, boundary, a)\n")
    assert run_arm_without_boundary(retry) == [4]
    in_finally = ast.parse("try:\n    pass\nexcept* OSError:\n    pass\nfinally:\n    run_arm(world, boundary, a)\n")
    assert run_arm_without_boundary(in_finally) == [6]
    only_retry = ("def run_arm(world, label):\n    try:\n        pass\n    except* OSError:\n"
                  "        iso = world.boundary.start('base', area)\n"
                  "        return SeededPytestGate(isolation=iso).run(tree)\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(only_retry))
    start_in_finally = ("def run_arm(world, label):\n    try:\n        pass\n    except* OSError:\n        pass\n"
                        "    finally:\n        iso = world.boundary.start('base', area)\n"
                        "    return SeededPytestGate(isolation=iso).run(tree)\n")
    assert not gate_paths_start_the_world_boundary(ast.parse(start_in_finally))


def test_the_run_arm_exception_needs_a_verified_import_of_the_package_name():
    full = "import redrabbit.hardener.gateruns\nredrabbit.hardener.gateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(full)) == []
    no_import = "redrabbit.hardener.gateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(no_import)) == [1]
    shadowed = "redrabbit = stub\nredrabbit.hardener.gateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(shadowed)) == [2]
    rebound = ("import redrabbit.hardener.gateruns\nredrabbit = stub\n"
               "redrabbit.hardener.gateruns.run_arm(world, label, patch)\n")
    assert run_arm_without_boundary(ast.parse(rebound)) == [3]
    other_package = ("import elsewhere as redrabbit\n"
                     "redrabbit.hardener.gateruns.run_arm(world, label, patch)\n")
    assert run_arm_without_boundary(ast.parse(other_package)) == [2]
    in_a_function = ("import redrabbit.hardener.gateruns\n\n\ndef go(redrabbit):\n"
                     "    redrabbit.hardener.gateruns.run_arm(world, label, patch)\n")
    assert run_arm_without_boundary(ast.parse(in_a_function)) == [5]
    wrong_module = "import redrabbit.hardener.other\nredrabbit.hardener.gateruns.run_arm(world, label, patch)\n"
    assert run_arm_without_boundary(ast.parse(wrong_module)) == [2]


def test_the_boundary_answer_must_reach_each_gate_with_no_reassignment():
    assert gate_paths_start_the_world_boundary(ast.parse(GATE_PATH))
    start = "    iso = world.boundary.start('base', area)\n"
    gate = "    return SeededPytestGate(isolation=iso).run(tree)\n"
    for between in ("    iso = None\n", "    iso = other\n", "    iso += 1\n", "    del iso\n",
                    "    for iso in options:\n        pass\n", "    with make() as iso:\n        pass\n",
                    "    (iso := None)\n", "    import iso\n", "    def iso():\n        pass\n",
                    "    try:\n        pass\n    except OSError as iso:\n        pass\n",
                    "    match options:\n        case iso:\n            pass\n"):
        assert not gate_paths_start_the_world_boundary(ast.parse(GATE_PATH.replace(start + gate, start + between + gate))), between
    before = GATE_PATH.replace(start + gate, "    iso = None\n" + start + gate)
    assert not gate_paths_start_the_world_boundary(ast.parse(before))
    as_parameter = GATE_PATH.replace("def _run(world, label):", "def _run(world, label, iso):")
    assert not gate_paths_start_the_world_boundary(ast.parse(as_parameter))


def test_the_renderer_scan_sees_a_renderer_through_an_alias_of_the_package():
    rendering = ("import redrabbit as rr\nrr.rendercmd.run_render(a)\n",
                 "import redrabbit as rr\nrr.maptext.render(a)\n",
                 "import redrabbit as rr\nrr.mapview.build_map_view(a)\n",
                 "import redrabbit\nredrabbit.maphtml.render(a)\n",
                 "import redrabbit as rr\nrr.rendercmd.load_record(p)\nuse(rr.rendercmd)\n",
                 "import redrabbit as rr\nrender = rr.rendercmd.run_render\nrender(a)\n",
                 "import redrabbit as rr\nrr.promisemap.build(a)\n")
    for source in rendering:
        assert renderer_imports(ast.parse(source)), source
    quiet = ("import redrabbit as rr\nrr.rendercmd.load_record(p)\n",
             "import redrabbit as rr\nrr.records.drill_record_from_dict(d)\nrr.hardener.fresh.x()\n")
    for source in quiet:
        assert renderer_imports(ast.parse(source)) == [], source


ROUND_TRIP = ("import json\nfrom redrabbit.records import drill_record_from_dict, drill_record_to_dict\n"
              "r = drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))\n")


def test_the_round_trip_needs_the_real_reconstruction_and_the_real_json():
    assert drill_record_writer_uses(ast.parse(ROUND_TRIP)) == []
    assert drill_record_writer_uses(ast.parse(
        "import json\nfrom redrabbit import records\n"
        "records.drill_record_from_dict(json.loads(json.dumps(records.drill_record_to_dict(r))))\n")) == []
    assert drill_record_writer_uses(ast.parse(
        "import json\nimport redrabbit.records as rec\n"
        "rec.drill_record_from_dict(json.loads(json.dumps(rec.drill_record_to_dict(r))))\n")) == []
    assert drill_record_writer_uses(ast.parse(
        "import json\nimport redrabbit.records\n"
        "redrabbit.records.drill_record_from_dict(json.loads(json.dumps(redrabbit.records.drill_record_to_dict(r))))\n")) == []
    unrelated = ("import json\nfrom redrabbit.records import drill_record_to_dict\n\n\n"
                 "def drill_record_from_dict(data):\n    open('out.json', 'w').write(json.dumps(data))\n\n\n"
                 "drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))\n")
    assert drill_record_writer_uses(ast.parse(unrelated)) == ["drill_record_to_dict"]
    sources = (
        ROUND_TRIP.replace("from redrabbit.records import drill_record_from_dict, drill_record_to_dict",
                           "from redrabbit.records import drill_record_to_dict\n"
                           "from elsewhere import drill_record_from_dict"),
        ROUND_TRIP.replace("from redrabbit.records import drill_record_from_dict, drill_record_to_dict",
                           "from redrabbit.records import drill_record_to_dict\n"
                           "from redrabbit.other import drill_record_from_dict"),
        ROUND_TRIP + "drill_record_from_dict = save\n",
        ROUND_TRIP.replace("import json\n", "import json\nimport sneaky as json\n"),
        ROUND_TRIP.replace("import json\n", ""),
        ROUND_TRIP.replace("import json\n", "import json as json2\njson = json2\n"),
        ROUND_TRIP.replace("import json\n", "json = Spy()\n"),
        ROUND_TRIP.replace("from redrabbit.records import drill_record_from_dict, drill_record_to_dict",
                           "from redrabbit.records import drill_record_from_dict as drill_record_from_dict, "
                           "drill_record_to_dict\ndef drill_record_from_dict(d):\n    return save(d)\n"),
        "import json\nfrom elsewhere import records\n"
        "records.drill_record_from_dict(json.loads(json.dumps(records.drill_record_to_dict(r))))\n",
        "import json\nrecords.drill_record_from_dict(json.loads(json.dumps(records.drill_record_to_dict(r))))\n",
        "import json\nredrabbit = stub\n"
        "redrabbit.records.drill_record_from_dict(json.loads(json.dumps(redrabbit.records.drill_record_to_dict(r))))\n",
    )
    for source in sources:
        assert drill_record_writer_uses(ast.parse(source)), source


def test_the_double_scan_exempts_no_sidecar_with_a_repeated_key(tmp_path):
    sidecar, data = _sidecar_beside_a_record(tmp_path)
    body = {k: json.dumps(v) for k, v in data.items()}
    members = ", ".join(f'"{k}": {v}' for k, v in body.items())
    assert not any(name in _without_sidecar_identifiers(sidecar, "{" + members + "}") for name in DOUBLE_NAMES)
    marker = json.dumps(["StubBoundary.py"])
    for key in ("tracked_paths", "format", "record_sha256"):
        first = members.replace(f'"{key}": {body[key]}', f'"{key}": {marker}, "{key}": {body[key]}')
        assert first != members
        assert "StubBoundary" in _without_sidecar_identifiers(sidecar, "{" + first + "}"), key
    leaked_first = members + ', "tracked_paths": []'
    leaked_first = leaked_first.replace('"tracked_paths": []', f'"tracked_paths": {marker}', 1)
    assert "StubBoundary" in _without_sidecar_identifiers(sidecar, "{" + leaked_first + "}")
