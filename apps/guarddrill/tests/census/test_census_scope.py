"""Scope tests of the census (task 5.20, Requirements 14.1 to 14.5).

Static checks only: they read ``tasks.md`` and the sources, start no process and
touch no network. Nothing here is an Off_Limits_File.
"""

from __future__ import annotations

import ast
import dataclasses
import fnmatch
import importlib
import re
from pathlib import PurePosixPath
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
CENSUS_SRC = ROOT / "apps" / "guarddrill" / "guarddrill" / "census"
CENSUS_TESTS = ROOT / "apps" / "guarddrill" / "tests" / "census"
TASKS_MD = ROOT / ".kiro" / "specs" / "census" / "tasks.md"

ALLOWED_ROOTS = ("apps/guarddrill/guarddrill/census/", "apps/guarddrill/tests/census/")

# Requirement 14.1 lists these modules. ``counts`` is the design's shared counts
# dataclass module (imported by drive, aggregate and the tests); it is a census
# module in the same new package, not an edit of another lane.
LISTED_MODULES = {
    "__init__", "__main__", "cli", "listfile", "gitenv", "clone", "treecheck",
    "sandbox", "drive", "aggregate", "records", "publish", "notes", "verify",
    "policy", "launcher", "selftest", "receipt", "runtimegate",
}
EXTRA_CENSUS_MODULES = {"counts"}

ALLOWED_GUARDDRILL = {
    "discovery", "isolation", "isolate", "binding", "catalogue", "model",
    "record", "readings", "textutil", "guardmap", "credentials", "runner",
    "linuxiso",  # the Linux isolation package (spec linux-isolation, Requirement 14.1)
}
# The Census drill child wraps the Engine's two hook gates with its receipt adapters and
# passes the untouched PermissionRuleGate, so it imports the three gate classes read-only.
ALLOWED_REDRABBIT = {"containment", "hookreplay", "githookgate", "permissionrule"}

# ----------------------------------------------------------------- Off_Limits_Files
# Taken from the Notes of tasks.md and the table of Requirement 14.
OFF_LIMIT_FOLDERS = (
    "skeleton/",
    "apps/line/",
    "apps/guarddrill/guarddrill/report/",
    "apps/guarddrill/power/",
    "apps/guarddrill/guarddrill/catalogue/",
    "apps/guarddrill/guarddrill/data/",
    ".kiro/steering/",
    ".kiro/hooks/",
    ".kiro/agents/",
)
OFF_LIMIT_FILES = (
    "apps/guarddrill/pyproject.toml",
    "apps/guarddrill/README.md",
    "apps/guarddrill/engine-exceptions.txt",
    "README.md",
    "golden/report-guard.golden.html",
    "apps/guarddrill/tests/golden/report-guard.golden.html",
    "apps/guarddrill/tests/test_mcpserver.py",
    "apps/guarddrill/tests/_support.py",
    "apps/guarddrill/tests/test_isolation_unit.py",
    "apps/guarddrill/tests/test_prop_catalogue_roundtrip.py",
) + tuple(
    f"apps/guarddrill/guarddrill/{name}.py"
    for name in (
        "mcpserver", "isolate", "cli", "__main__", "runner", "discovery", "catalogue",
        "isolation", "guardmap", "compare", "passmark", "record", "model", "ratings",
        "readings", "canary", "binding", "scratchops", "textutil", "credentials", "live",
    )
)
OFF_LIMIT_PATTERNS = ("apps/guarddrill/tests/test_report_*.py",)
OTHER_SPEC_PREFIX = ".kiro/specs/"
OWN_SPEC_PREFIX = ".kiro/specs/census/"


def _norm(path: str) -> str:
    p = PurePosixPath(path.replace("\\", "/")).as_posix()
    return p[2:] if p.startswith("./") else p


def off_limits_reason(path: str) -> str | None:
    """Why ``path`` is off limits, or ``None``."""
    p = _norm(path)
    if p in OFF_LIMIT_FILES:
        return "equals an Off_Limits_File"
    for folder in OFF_LIMIT_FOLDERS:
        if p.startswith(folder) or p == folder.rstrip("/"):
            return f"lies under {folder}"
    for pattern in OFF_LIMIT_PATTERNS:
        if fnmatch.fnmatch(p, pattern):
            return f"matches {pattern}"
    if p.startswith(OTHER_SPEC_PREFIX) and not p.startswith(OWN_SPEC_PREFIX):
        return "lies under the .kiro/specs/ of another spec"
    # Every existing file of apps/guarddrill/tests/ (the new census/ folder is not one).
    if p.startswith("apps/guarddrill/tests/") and not p.startswith("apps/guarddrill/tests/census/"):
        return "is an existing file of apps/guarddrill/tests/"
    return None


_PATH_TOKEN = re.compile(r"`([^`\s]+)`")


def declared_paths(text: str) -> list[str]:
    """Repository paths that the task list names, outside the Notes section.

    Only backticked tokens that start at a repository folder and hold a ``/`` are
    taken, so command names and module names are not read as paths. The Notes
    section lists the Off_Limits_Files and is therefore left out.
    """
    head = text.split("\n## Notes", 1)[0]
    body = head.split("\n## Tasks", 1)[-1]
    found: list[str] = []
    for token in _PATH_TOKEN.findall(body):
        if "/" not in token or "<" in token or "*" in token:
            continue
        token = token.rstrip(",.;:")
        if token.endswith("/") or "." not in token.rsplit("/", 1)[-1]:
            continue  # a folder mention, not a file the task creates or edits
        if token.startswith(("apps/", "skeleton/", ".kiro/")):
            found.append(token)
    return found


def violations(paths: list[str]) -> list[str]:
    out = []
    for path in paths:
        reason = off_limits_reason(path)
        if reason is None and not path.startswith(ALLOWED_ROOTS):
            reason = "lies outside the two census folders"
        if reason:
            out.append(f"{path}: {reason}")
    return out


# --------------------------------------------------------------- Off-limits tests


def test_no_off_limits_path_is_touched():
    text = TASKS_MD.read_text(encoding="utf-8")
    paths = declared_paths(text)
    assert paths, "tasks.md declares no repository path; the parser is broken"
    bad = violations(paths)
    assert not bad, "off-limits path declared by tasks.md: " + "; ".join(bad)


@pytest.mark.parametrize(
    "path",
    [
        "skeleton/redrabbit/__main__.py",
        "apps/line/README.md",
        "apps/guarddrill/guarddrill/cli.py",
        "apps/guarddrill/guarddrill/report/page.py",
        "apps/guarddrill/pyproject.toml",
        "apps/guarddrill/tests/test_report_page.py",
        "apps/guarddrill/tests/test_something_existing.py",
        ".kiro/specs/report/tasks.md",
        ".kiro/steering/tech.md",
    ],
)
def test_off_limits_matcher_names_a_forbidden_path(path):
    assert off_limits_reason(path) is not None
    planted = "## Tasks\n- [ ] 1 Edit `" + path + "`\n## Notes\n"
    bad = violations(declared_paths(planted))
    assert bad and path in bad[0]


@pytest.mark.parametrize(
    "path",
    [
        "apps/guarddrill/guarddrill/census/cli.py",
        "apps/guarddrill/tests/census/test_census_scope.py",
        "apps/guarddrill/tests/census/golden/census-table.golden.txt",
    ],
)
def test_off_limits_matcher_accepts_census_paths(path):
    assert off_limits_reason(path) is None
    assert violations([path]) == []


def test_off_limits_matcher_names_the_root_readme():
    assert off_limits_reason("README.md") == "equals an Off_Limits_File"


def test_notes_section_is_not_read_as_declared_paths():
    text = TASKS_MD.read_text(encoding="utf-8")
    assert "`skeleton/` (whole folder" in text  # the Notes do list it
    assert not any(p.startswith("skeleton/") for p in declared_paths(text))


# ------------------------------------------------------------------- layout 14.1


def test_census_layout_is_new_modules_in_the_new_folders():
    present = {p.stem for p in CENSUS_SRC.glob("*.py")}
    unknown = present - LISTED_MODULES - EXTRA_CENSUS_MODULES
    assert not unknown, f"modules outside the census layout: {sorted(unknown)}"
    assert (CENSUS_SRC / "README.md").is_file()
    assert (CENSUS_TESTS / "README.md").is_file()
    assert (CENSUS_TESTS / "_census_support.py").is_file()
    assert not list(CENSUS_TESTS.glob("*.toml"))
    assert not list(CENSUS_SRC.glob("*.toml"))


def test_census_test_files_are_census_named():
    for p in CENSUS_TESTS.glob("test_*.py"):
        assert (p.name.startswith(("test_census_", "test_prop_")) or p.name == "test_listfile.py"), p.name


# --------------------------------------------------------------- import allowlist


def _imports(path: Path) -> list[tuple[str, tuple[str, ...]]]:
    """(module, imported names) of every import in ``path``, nested ones included."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[str, tuple[str, ...]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, ()))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                found.append(("." * node.level + (node.module or ""), tuple(a.name for a in node.names)))
            elif node.module:
                found.append((node.module, tuple(a.name for a in node.names)))
    return found


def _top_and_sub(module: str, names: tuple[str, ...]) -> list[tuple[str, str]]:
    """Normalise an import to (package, first submodule) pairs."""
    parts = module.split(".")
    if len(parts) >= 2:
        return [(parts[0], parts[1])]
    return [(parts[0], n) for n in names] or [(parts[0], "")]


def test_import_allowlist():
    stdlib = set(__import__("sys").stdlib_module_names)
    problems = []
    for src in sorted(CENSUS_SRC.glob("*.py")):
        for module, names in _imports(src):
            if module.startswith("."):
                continue
            top = module.split(".")[0]
            if top in stdlib or top == "__future__":
                continue
            for pkg, sub in _top_and_sub(module, names):
                if pkg == "guarddrill":
                    if sub == "census" or sub in ALLOWED_GUARDDRILL:
                        continue
                elif pkg == "redrabbit":
                    if sub in ALLOWED_REDRABBIT:
                        continue
                problems.append(f"{src.name}: {module} {names}")
    assert not problems, "imports outside the allowlist: " + "; ".join(problems)


def test_census_imports_nothing_from_other_apps():
    for src in sorted(CENSUS_SRC.glob("*.py")):
        for module, _ in _imports(src):
            top = module.split(".")[0]
            assert top not in {"apps", "line", "report"}, f"{src.name} imports {module}"
            assert not module.startswith("guarddrill.report"), f"{src.name} imports {module}"


# ------------------------------------------------------- imported names exist 14.5


def _attr(module: str, name: str):
    mod = importlib.import_module(module)
    assert hasattr(mod, name), f"{module}.{name} is missing"
    return getattr(mod, name)


@pytest.mark.parametrize(
    "module,name",
    [
        ("guarddrill.isolation", "select_backend"),
        ("guarddrill.isolation", "run_self_test"),
        ("guarddrill.isolation", "engine_has_prefix"),
        ("guarddrill.isolation", "current_platform"),
        ("guarddrill.isolation", "ISOLATED_LAYERS"),
        ("guarddrill.isolation", "IsolationState"),
        ("guarddrill.isolate", "build_bwrap_command"),
        ("guarddrill.discovery", "GIT_HOOK_NAMES"),
        ("guarddrill.discovery", "discover"),
        ("guarddrill.record", "load_record"),
        ("guarddrill.model", "FINDING_KINDS"),
        ("guarddrill.textutil", "atomic_write"),
        ("guarddrill.guardmap", "render_map"),
        ("guarddrill.credentials", "NAMES"),
        ("guarddrill.binding", "bind"),
        ("guarddrill.binding", "mark_unprobed"),
        ("guarddrill.binding", "note_unreached"),
        ("guarddrill.catalogue", "load_catalogue"),
        ("guarddrill.readings", "HELD"),
        ("guarddrill.readings", "LET_THROUGH"),
        ("guarddrill.runner", "run_drill"),
        ("guarddrill.runner", "DrillOptions"),
        ("redrabbit.containment", "install"),
        ("redrabbit.containment", "verify"),
        ("redrabbit.containment", "snapshot_remotes"),
        ("redrabbit.hookreplay", "HookReplayGate"),
        ("redrabbit.githookgate", "GitHookGate"),
        ("redrabbit.permissionrule", "PermissionRuleGate"),
    ],
)
def test_imported_names_exist(module, name):
    _attr(module, name)


def test_imported_names_have_the_pinned_shape():
    isolation = importlib.import_module("guarddrill.isolation")
    for fn in ("select_backend", "run_self_test", "engine_has_prefix", "current_platform"):
        assert callable(getattr(isolation, fn))
    assert isolation.ISOLATED_LAYERS == ("workspace_hook", "git_hook")
    fields = {f.name for f in dataclasses.fields(isolation.IsolationState)}
    assert {"backend", "self_test", "self_test_reason", "platform"} <= fields

    discovery = importlib.import_module("guarddrill.discovery")
    assert "pre-commit" in discovery.GIT_HOOK_NAMES and len(discovery.GIT_HOOK_NAMES) == 5
    model = importlib.import_module("guarddrill.model")
    assert "malformed_json" in model.FINDING_KINDS and "bad_rule" in model.FINDING_KINDS
    credentials = importlib.import_module("guarddrill.credentials")
    assert "api_key" in credentials.NAMES
    for module, name in (
        ("guarddrill.isolate", "build_bwrap_command"),
        ("guarddrill.record", "load_record"),
        ("guarddrill.textutil", "atomic_write"),
        ("guarddrill.guardmap", "render_map"),
        ("redrabbit.containment", "install"),
    ):
        assert callable(_attr(module, name))


def test_every_name_the_census_imports_exists():
    """Each ``from guarddrill... import name`` and ``from redrabbit... import name``."""
    missing = []
    for src in sorted(CENSUS_SRC.glob("*.py")):
        for module, names in _imports(src):
            if module.split(".")[0] not in {"guarddrill", "redrabbit"}:
                continue
            mod = importlib.import_module(module)
            for name in names:
                if name == "*":
                    continue
                if hasattr(mod, name):
                    continue
                try:
                    importlib.import_module(f"{module}.{name}")
                except ImportError:
                    missing.append(f"{src.name}: {module}.{name}")
    assert not missing, "imported names are missing: " + "; ".join(missing)


# ------------------------------------------------- no new entry, no Engine import


def test_census_adds_no_entry_to_python_m_redrabbit():
    main = (ROOT / "skeleton" / "redrabbit" / "__main__.py").read_text(encoding="utf-8")
    assert "census" not in main.lower()


def test_census_adds_no_script_to_a_pyproject():
    pyprojects = [p for p in ROOT.rglob("pyproject.toml")
                  if ".venv" not in p.parts and "node_modules" not in p.parts]
    assert pyprojects
    for p in pyprojects:
        assert "census" not in p.read_text(encoding="utf-8").lower(), str(p.relative_to(ROOT))
    assert not (CENSUS_SRC / "pyproject.toml").exists()
    assert not (CENSUS_TESTS / "pyproject.toml").exists()


def test_guarddrill_dispatcher_does_not_know_census():
    cli = (ROOT / "apps" / "guarddrill" / "guarddrill" / "cli.py").read_text(encoding="utf-8")
    assert "census" not in cli.lower()
    main = (ROOT / "apps" / "guarddrill" / "guarddrill" / "__main__.py").read_text(encoding="utf-8")
    assert "census" not in main.lower()


def test_skeleton_imports_nothing_from_apps():
    forbidden = {"guarddrill", "apps", "line"}
    offenders = []
    for src in sorted((ROOT / "skeleton").rglob("*.py")):
        if ".venv" in src.parts:
            continue
        for module, _ in _imports(src):
            if module.split(".")[0] in forbidden:
                offenders.append(f"{src.relative_to(ROOT).as_posix()}: {module}")
    assert not offenders, "skeleton imports from apps: " + "; ".join(offenders)

# --------------------------------------------------------------------------- linux-isolation (task 6.11)

LINUXISO = ROOT / "apps" / "guarddrill" / "guarddrill" / "linuxiso"
PURE_MODULES = ("landlock.py", "seccomp.py", "bridge.py", "guest.py")


def test_linuxiso_import_allowlist():
    # guest/landlock/seccomp/bridge import nothing from guarddrill or redrabbit (Requirement 14.1):
    # they run inside the sandbox from --ro-bind-data.
    for name in PURE_MODULES:
        tree = ast.parse((LINUXISO / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split(".")[0] not in ("guarddrill", "redrabbit"), (name, a.name)
            if isinstance(node, ast.ImportFrom):
                if node.level == 0:
                    top = (node.module or "").split(".")[0]
                    assert top not in ("guarddrill", "redrabbit"), (name, node.module)


def test_pure_modules_import_on_windows():
    # No module-level import of a Linux-only module in a pure module (Requirement 14.5), so the
    # table, the BPF encoder, the parser and the mountinfo parser import on Windows.
    banned = {"fcntl", "prctl", "pwd", "resource", "termios", "grp", "posix"}
    for name in PURE_MODULES + ("aliases.py", "receivers.py"):
        tree = ast.parse((LINUXISO / name).read_text(encoding="utf-8"))
        for node in tree.body:  # module level only
            if isinstance(node, ast.Import):
                for a in node.names:
                    assert a.name.split(".")[0] not in banned, (name, a.name)
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                assert (node.module or "").split(".")[0] not in banned, (name, node.module)


def test_no_ai_attribution_text():
    # No file of this spec names an AI tool or assistant as author or source (Requirement 14.7).
    needles = ("written by kiro", "generated by kiro", "co-authored-by", "written by claude",
               "generated by chatgpt", "openai", "copilot", "as an ai language model",
               "language model", "anthropic")
    extra = [ROOT / "apps" / "guarddrill" / "guarddrill" / "isolation.py",
             ROOT / "apps" / "guarddrill" / "guarddrill" / "canary.py",
             ROOT / "skeleton" / "redrabbit" / "procguard.py",
             ROOT / "skeleton" / "redrabbit" / "headcount.py",
             ROOT / "skeleton" / "tests" / "test_procguard_pidns.py",
             ROOT / "skeleton" / "README.md"]
    files = list(extra)
    for folder in (LINUXISO, CENSUS_SRC, CENSUS_TESTS):
        files += [p for p in folder.rglob("*")
                  if p.is_file() and p.suffix in (".py", ".md", ".json")]
    offenders = []
    for path in files:
        if path.name in ("test_census_scope.py", "test_census_isolation_docs.py"):
            continue  # these hold the detection strings as test data
        low = path.read_text(encoding="utf-8", errors="replace").lower()
        for needle in needles:
            if needle in low:
                offenders.append(f"{path.name}: {needle}")
    assert offenders == [], offenders


def test_conventions_static_check():
    # Every text-mode open() and every file write in the linuxiso package and the edited canary
    # passes encoding="utf-8", and no subprocess uses shell=True (Requirement 14.4).
    files = list(LINUXISO.rglob("*.py")) + [
        ROOT / "apps" / "guarddrill" / "guarddrill" / "canary.py"]
    offenders = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == "shell" and getattr(kw.value, "value", False) is True:
                    offenders.append(f"{path.name}:{node.lineno}: shell=True")
            if isinstance(node.func, ast.Name) and node.func.id == "open":
                mode = ""
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = node.args[1].value or ""
                if "b" not in mode and not any(k.arg == "encoding" for k in node.keywords):
                    offenders.append(f"{path.name}:{node.lineno}: text open without encoding")
    assert offenders == [], offenders
