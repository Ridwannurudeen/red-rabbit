"""Layering and source-hygiene scans of the Line app (Requirements 2 and 12.4).

Import and syntax-tree scans only. No test here starts a process.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
LINE_PKG = REPO / "apps" / "line" / "line"
LINE_TESTS = REPO / "apps" / "line" / "tests"
SKELETON_PKG = REPO / "skeleton" / "redrabbit"
APPS = REPO / "apps"

ALLOWED_IMPORTS = {
    "redrabbit.drillcmd",
    "redrabbit.rendercmd",
    "redrabbit.planter.cli",
    "redrabbit.manifest",
    "redrabbit.parser",
    "redrabbit.inputs",
}
PROCESS_CALLS = {"run", "Popen", "call", "check_call", "check_output", "system", "popen"}


def _py_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*.py") if "__pycache__" not in p.parts)


def _own_test_files() -> list[Path]:
    """The test files of this app's package (not the older checker and exhibit tests)."""
    return [p for p in _py_files(LINE_TESTS) if p.name.startswith(("test_line_", "_line_"))]


def _tree(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _engine_modules(tree: ast.AST) -> tuple[set[str], dict[str, str]]:
    """Engine modules imported by a file, and the local alias of each."""
    modules: set[str] = set()
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] == "redrabbit":
                    modules.add(a.name)
                    aliases[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] != "redrabbit":
                continue
            for a in node.names:
                full = f"{node.module}.{a.name}"
                modules.add(full)
                aliases[a.asname or a.name] = full
    return modules, aliases


def _all_imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_the_package_exists() -> None:
    names = {p.name for p in LINE_PKG.glob("*.py")}
    assert {"__init__.py", "__main__.py", "cli.py", "commands.py", "defaults.py", "acceptance.py"} <= names


def test_line_imports_only_the_allowed_engine_modules() -> None:
    bad: list[str] = []
    for path in _py_files(LINE_PKG):
        modules, _ = _engine_modules(_tree(path))
        for module in modules:
            if module not in ALLOWED_IMPORTS and not any(module.startswith(a + ".") for a in ALLOWED_IMPORTS):
                bad.append(f"{path.name}: {module}")
    assert not bad, bad


def test_line_uses_no_underscore_name_of_the_engine() -> None:
    bad: list[str] = []
    for path in _py_files(LINE_PKG):
        tree = _tree(path)
        modules, aliases = _engine_modules(tree)
        for module in modules:
            if any(part.startswith("_") for part in module.split(".")):
                bad.append(f"{path.name}: imports {module}")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in aliases
                and node.attr.startswith("_")
            ):
                bad.append(f"{path.name}:{node.lineno}: {node.value.id}.{node.attr}")
    assert not bad, bad


def test_line_imports_no_other_application_and_no_third_party_package() -> None:
    allowed = set(sys.stdlib_module_names) | {"line", "redrabbit", "__future__"}
    bad: list[str] = []
    for path in _py_files(LINE_PKG):
        for root in _all_imported_roots(_tree(path)):
            if root not in allowed:
                bad.append(f"{path.name}: {root}")
    assert not bad, bad


def test_the_engine_never_imports_line_apps_or_guarddrill() -> None:
    forbidden = {"line", "apps", "guarddrill"}
    for app in APPS.iterdir():
        if app.is_dir():
            forbidden.add(app.name)
    bad: list[str] = []
    for path in _py_files(SKELETON_PKG):
        for root in _all_imported_roots(_tree(path)):
            if root in forbidden:
                bad.append(f"{path.relative_to(REPO).as_posix()}: {root}")
    assert not bad, bad


def test_line_starts_no_process() -> None:
    bad: list[str] = []
    for path in _py_files(LINE_PKG):
        for node in ast.walk(_tree(path)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"subprocess", "os"}
                and node.func.attr in PROCESS_CALLS
            ):
                bad.append(f"{path.name}:{node.lineno}")
    assert not bad, bad


def _open_calls_without_encoding(path: Path) -> list[int]:
    bad = []
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Call):
            f = node.func
            is_open = (isinstance(f, ast.Name) and f.id == "open") or (
                isinstance(f, ast.Attribute) and f.attr == "open"
            )
            if is_open and not any(kw.arg == "encoding" for kw in node.keywords):
                bad.append(node.lineno)
    return bad


def _shell_true(path: Path) -> list[int]:
    return [
        node.value.lineno
        for node in ast.walk(_tree(path))
        if isinstance(node, ast.keyword)
        and node.arg == "shell"
        and isinstance(node.value, ast.Constant)
        and node.value.value is True
    ]


def test_every_open_passes_encoding_and_no_shell_flag() -> None:
    bad: list[str] = []
    for path in _py_files(LINE_PKG) + _own_test_files():
        bad += [f"{path.name}:{n}: open() without encoding" for n in _open_calls_without_encoding(path)]
        bad += [f"{path.name}:{n}: shell flag set" for n in _shell_true(path)]
    assert not bad, bad


def test_every_text_write_passes_encoding() -> None:
    bad: list[str] = []
    for path in _py_files(LINE_PKG) + _own_test_files():
        for node in ast.walk(_tree(path)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"write_text", "read_text"}
                and not any(kw.arg == "encoding" for kw in node.keywords)
            ):
                bad.append(f"{path.name}:{node.lineno}")
    assert not bad, bad


def test_subprocess_calls_in_tests_use_argument_lists_with_utf8() -> None:
    bad: list[str] = []
    for path in _own_test_files():
        for node in ast.walk(_tree(path)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
                and node.func.attr in {"run", "Popen"}
                and node.args
            ):
                keys = {kw.arg for kw in node.keywords}
                if not isinstance(node.args[0], ast.List):
                    bad.append(f"{path.name}:{node.lineno}: first argument is not a list")
                if not {"encoding", "errors"} <= keys:
                    bad.append(f"{path.name}:{node.lineno}: no encoding and errors")
    assert not bad, bad


def test_sources_are_utf8_without_a_byte_order_mark() -> None:
    for path in _py_files(LINE_PKG) + _own_test_files():
        data = path.read_bytes()
        assert not data.startswith(b"\xef\xbb\xbf"), path.name
        data.decode("utf-8")


def test_no_test_starts_the_real_kiro_cli() -> None:
    """No process is started with ``kiro-cli`` and no ``--kiro-cli`` option is given that value."""
    bad: list[str] = []
    for path in _own_test_files():
        if path.name == Path(__file__).name:
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.List):
                first = node.args[0].elts[:1]
                if first and isinstance(first[0], ast.Constant) and first[0].value in ("kiro-cli", "kiro-cli.cmd"):
                    bad.append(f"{path.name}:{node.lineno}: process list starts with kiro-cli")
            if isinstance(node, ast.List):
                for left, right in zip(node.elts, node.elts[1:]):
                    if (
                        isinstance(left, ast.Constant) and left.value == "--kiro-cli"
                        and isinstance(right, ast.Constant) and right.value == "kiro-cli"
                    ):
                        bad.append(f"{path.name}:{node.lineno}: --kiro-cli kiro-cli")
    assert not bad, bad