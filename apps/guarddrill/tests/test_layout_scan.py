"""Layout and isolation scans for Guard Drill.

Import and path scans only. No git diff, no whole-skeleton comparison.

Validates: Requirements 18.2, 18.3, 18.6, 18.7, 18.9
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SKELETON_PKG = REPO_ROOT / "skeleton" / "redrabbit"
SKELETON_TESTS = REPO_ROOT / "skeleton" / "tests"
APPS = REPO_ROOT / "apps"
GUARD = APPS / "guarddrill"
ALLOWED_ENGINE_FILES = {"gateapi.py", "hookreplay.py", "githookgate.py"}


def _py_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        p for p in root.rglob("*.py")
        if not any(part in {"__pycache__", ".venv", ".hypothesis"} for part in p.parts)
    )


def _imported_modules(path: Path) -> list[str]:
    """Absolute dotted module names imported by the file (relative imports skipped)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


def _top_level_names(app_dir: Path) -> set[str]:
    names: set[str] = set()
    for child in app_dir.iterdir():
        if child.is_dir() and (child / "__init__.py").exists():
            names.add(child.name)
        elif child.is_file() and child.suffix == ".py":
            names.add(child.stem)
    return names


def _other_app_packages() -> set[str]:
    out: set[str] = set()
    for app in APPS.iterdir():
        if app.is_dir() and app.name != "guarddrill":
            out |= _top_level_names(app)
            out.add(app.name)
    return out


def test_repo_root_located() -> None:
    assert SKELETON_PKG.is_dir()
    assert GUARD.is_dir()


def test_skeleton_does_not_import_apps_or_guarddrill() -> None:
    app_pkgs = {"guarddrill", "apps"}
    for app in APPS.iterdir():
        if app.is_dir():
            app_pkgs.add(app.name)
            app_pkgs |= _top_level_names(app)
    offenders = []
    for path in _py_files(SKELETON_PKG):
        for mod in _imported_modules(path):
            if mod.split(".")[0] in app_pkgs:
                offenders.append(f"{path.relative_to(REPO_ROOT)} imports {mod}")
    assert not offenders, offenders


def test_guarddrill_does_not_import_other_apps() -> None:
    others = _other_app_packages() - _top_level_names(GUARD) - {"guarddrill"}
    offenders = []
    for path in _py_files(GUARD):
        for mod in _imported_modules(path):
            parts = mod.split(".")
            if parts[0] == "apps" and (len(parts) < 2 or parts[1] != "guarddrill"):
                offenders.append(f"{path.relative_to(REPO_ROOT)} imports {mod}")
            elif parts[0] in others:
                offenders.append(f"{path.relative_to(REPO_ROOT)} imports {mod}")
    assert not offenders, offenders


def test_no_guarddrill_tests_in_skeleton_tests() -> None:
    offenders = []
    for path in _py_files(SKELETON_TESTS):
        if "guarddrill" in path.name.lower() or "guard_drill" in path.name.lower():
            offenders.append(f"{path.relative_to(REPO_ROOT)} (name)")
            continue
        if any(m.split(".")[0] == "guarddrill" for m in _imported_modules(path)):
            offenders.append(f"{path.relative_to(REPO_ROOT)} (imports guarddrill)")
    assert not offenders, offenders


def test_guarddrill_holds_its_own_tests() -> None:
    assert any(p.name.startswith("test_") for p in _py_files(GUARD / "tests"))


def test_guarddrill_sources_do_not_reference_skeleton_tests() -> None:
    pattern = re.compile(r"skeleton[/\\]+tests")
    offenders = []
    for path in _py_files(GUARD / "guarddrill"):
        if pattern.search(path.read_text(encoding="utf-8")):
            offenders.append(str(path.relative_to(REPO_ROOT)))
    assert not offenders, offenders


def test_engine_exceptions_name_only_allowed_files() -> None:
    text = (GUARD / "engine-exceptions.txt").read_text(encoding="utf-8")
    bad = []
    for raw in text.splitlines():
        line = raw.strip().replace("\\", "/")
        if not line or line.startswith("#"):
            continue
        if line.startswith("skeleton/redrabbit/"):
            if line[len("skeleton/redrabbit/"):] not in ALLOWED_ENGINE_FILES:
                bad.append(line)
    assert not bad, bad
