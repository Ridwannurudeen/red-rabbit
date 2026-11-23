"""Planter: scans that keep the tests, the planter source and the unchanged Engine files apart.

Nothing here runs git, pytest or kiro-cli. Every check reads source text or a syntax tree.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
TESTS = HERE.parent
SKELETON = TESTS.parent
REPO_ROOT = SKELETON.parent
PLANTER = SKELETON / "redrabbit" / "planter"
ENGINE = SKELETON / "redrabbit"
DESIGN = REPO_ROOT / ".kiro" / "specs" / "planter" / "design.md"

# The design's unchanged list (Engine edits), reduced to the five files this task names.
UNCHANGED = ("manifest.py", "gate.py", "parser.py", "worktree.py", "headcount.py")

SAMPLE_B_NAME = "red-rabbit-" + "sample-b"
STANDIN_HINT = re.compile(r"prefix|standin|stand_in|sys\.executable", re.IGNORECASE)
GIT_OR_PYTEST = re.compile(
    r"\bgit\(|make_repo|make_world_repo|make_multi_world|PlantWorld\(|WorktreeManager"
    r"|run_pytest|run_witness|whole_run|run_plant|redrabbit_main|replay_module\.main|pytest\.main"
    r"|\.main\(|run_session|run_proof"
)


def _read(path: Path) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def all_test_files() -> list[Path]:
    return sorted(TESTS.glob("*.py"))


def new_test_files() -> list[Path]:
    return sorted(set(TESTS.glob("test_plant_*.py")) | set(TESTS.glob("_plant_*.py")))


def planter_files() -> list[Path]:
    return sorted(PLANTER.rglob("*.py"))


def scanned_sources() -> list[Path]:
    return planter_files() + new_test_files()


def _parse(path: Path) -> ast.Module:
    return ast.parse(_read(path), filename=str(path))


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _functions(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


# ------------------------------------------------------------- scan of every test file


def test_no_test_file_names_the_acceptance_project_by_its_repo_name():
    assert HERE.name == "test_plant_separation.py"
    offenders = [p.name for p in all_test_files() if p != HERE and SAMPLE_B_NAME in _read(p)]
    assert not offenders, f"{SAMPLE_B_NAME!r} appears in: {offenders}"


def _plant_calls_not_using_a_standin(path: Path) -> list[str]:
    tree = _parse(path)
    source = _read(path)
    bad: list[str] = []
    for fn in _functions(tree):
        lists = [n for n in ast.walk(fn) if isinstance(n, (ast.List, ast.Tuple))]
        plants = [
            lst for lst in lists
            if any(isinstance(e, ast.Constant) and e.value == "plant" for e in lst.elts)
        ]
        if not plants:
            continue
        has_kiro_flag = False
        for lst in lists:
            elts = lst.elts
            for i, e in enumerate(elts):
                if not (isinstance(e, ast.Constant) and e.value == "--kiro-cli"):
                    continue
                has_kiro_flag = True
                if i == len(elts) - 1:
                    continue  # no value: nothing can start
                value = ast.get_source_segment(source, elts[i + 1]) or ""
                if not STANDIN_HINT.search(value):
                    bad.append(f"{path.name}:{fn.name}: --kiro-cli value {value!r}")
        fn_source = ast.get_source_segment(source, fn) or ""
        if not has_kiro_flag and "--confirm-credits" in fn_source:
            bad.append(f"{path.name}:{fn.name}: plant call confirms credits and names no --kiro-cli")
    return bad


def test_every_plant_call_in_the_tests_uses_a_stand_in():
    bad: list[str] = []
    for path in all_test_files():
        bad += _plant_calls_not_using_a_standin(path)
    assert not bad, bad


# ----------------------------------------------------------------- source scan


def _open_without_encoding(path: Path) -> list[str]:
    bad = []
    for node in ast.walk(_parse(path)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_open = (isinstance(func, ast.Name) and func.id == "open") or (
            isinstance(func, ast.Attribute) and func.attr == "open"
        )
        if not is_open:
            continue
        if isinstance(func, ast.Attribute) and _name(func.value) in {"tarfile", "zipfile", "webbrowser", "io"}:
            continue  # archive and byte-stream openers take no text encoding
        if any(k.arg == "encoding" for k in node.keywords):
            continue
        mode = None
        if isinstance(func, ast.Name) and len(node.args) >= 2:
            mode = node.args[1]
        elif isinstance(func, ast.Attribute) and node.args:
            mode = node.args[0]
        for k in node.keywords:
            if k.arg == "mode":
                mode = k.value
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value:
            continue  # binary mode takes no encoding
        bad.append(f"{path.name}:{node.lineno}")
    return bad


def _shell_true(path: Path) -> list[str]:
    return [
        f"{path.name}:{n.value.lineno}"
        for n in ast.walk(_parse(path))
        if isinstance(n, ast.keyword) and n.arg == "shell"
        and isinstance(n.value, ast.Constant) and n.value.value is True
    ]


def _trust_all_tools(path: Path) -> list[str]:
    tree = _parse(path)
    compared = {
        id(n.left) for n in ast.walk(tree) if isinstance(n, ast.Compare)
    } | {
        id(c) for n in ast.walk(tree) if isinstance(n, ast.Compare) for c in n.comparators
    }
    docstrings = {
        id(n.value) for n in ast.walk(tree)
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
    }
    bad = []
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Constant) and isinstance(n.value, str)
            and ("--trust-" + "all-tools") in n.value
            and id(n) not in compared and id(n) not in docstrings
        ):
            bad.append(f"{path.name}:{n.lineno}")
    return bad


def _imports_from_apps(path: Path) -> list[str]:
    bad = []
    for n in ast.walk(_parse(path)):
        if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "apps":
            bad.append(f"{path.name}:{n.lineno}")
        if isinstance(n, ast.Import) and any(a.name.split(".")[0] == "apps" for a in n.names):
            bad.append(f"{path.name}:{n.lineno}")
    return bad


def _settings_text(fn: ast.AST, source: str, module: ast.Module) -> str:
    text = []
    for dec in getattr(fn, "decorator_list", []):
        seg = ast.get_source_segment(source, dec) or ""
        text.append(seg)
        if isinstance(dec, ast.Name):  # a shared settings object defined at module level
            for stmt in module.body:
                if isinstance(stmt, ast.Assign) and any(_name(t) == dec.id for t in stmt.targets):
                    text.append(ast.get_source_segment(source, stmt.value) or "")
    return "\n".join(text)


def _slow_hypothesis_tests_without_ten(path: Path) -> list[str]:
    source = _read(path)
    module = ast.parse(source)
    bad = []
    for fn in _functions(module):
        decorators = " ".join(ast.get_source_segment(source, d) or "" for d in fn.decorator_list)
        if "given" not in decorators:
            continue
        body = ast.get_source_segment(source, fn) or ""
        args = {a.arg for a in fn.args.args}
        uses_repo = bool(GIT_OR_PYTEST.search(body)) or bool(args & {"repo", "world"})
        if not uses_repo:
            continue
        if not re.search(r"max_examples\s*=\s*10\b", _settings_text(fn, source, module)):
            bad.append(f"{path.name}:{fn.name}")
    return bad


def test_planter_source_and_new_tests_have_planned_files():
    assert len(planter_files()) >= 10
    assert HERE in new_test_files()


@pytest.mark.parametrize("path", scanned_sources(), ids=lambda p: p.name)
def test_source_rules(path: Path):
    assert not _open_without_encoding(path), "open() without encoding="
    assert not _shell_true(path), "shell=True"
    assert not _trust_all_tools(path), "trust-all-tools flag"
    assert not _imports_from_apps(path), "import from apps"


@pytest.mark.parametrize("path", new_test_files(), ids=lambda p: p.name)
def test_hypothesis_tests_that_call_git_or_pytest_use_ten_examples(path: Path):
    assert not _slow_hypothesis_tests_without_ten(path)


def test_the_scans_see_a_planted_violation():
    # The scans must fail on a bad source, not pass on everything.
    trust = "--trust-" + "all-tools"
    text = f"open('x')\nsubprocess.run(a, shell=True)\nrun(['{trust}'])\nfrom apps.line import x\n"
    tmp = Path(__import__("tempfile").mkdtemp(prefix="rr-test-sep-"))
    try:
        p = tmp / "bad.py"
        p.write_text(text, encoding="utf-8")
        assert _open_without_encoding(p) and _shell_true(p) and _trust_all_tools(p) and _imports_from_apps(p)
        q = tmp / "slow.py"
        q.write_text(
            "from hypothesis import given, settings\n\n\n@settings(max_examples=100, deadline=None)\n"
            "@given(x)\ndef test_a(x):\n    git(repo, 'status')\n",
            encoding="utf-8",
        )
        assert _slow_hypothesis_tests_without_ten(q)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------- unchanged Engine files


def test_unchanged_list_matches_the_design():
    if not DESIGN.is_file():
        pytest.skip("design.md is not in this checkout")
    lines = [ln for ln in _read(DESIGN).splitlines() if "are not edited" in ln and "`gate.py`" in ln]
    assert lines, "the design's unchanged list was not found"
    for name in UNCHANGED:
        assert f"`{name}`" in lines[0]


def test_planter_never_names_or_writes_an_unchanged_engine_file():
    bad = []
    for path in planter_files():
        tree = _parse(path)
        docstrings = {
            id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
        }
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings:
                if any(n.value.endswith(name) for name in UNCHANGED):
                    bad.append(f"{path.name}:{n.lineno}: {n.value!r}")
    assert not bad, bad


def test_unchanged_engine_files_do_not_know_the_planter():
    bad = [name for name in UNCHANGED if "planter" in _read(ENGINE / name)]
    assert not bad, f"{bad} mention the planter"


# --------------------------------------------------------------- no kiro-cli start


def _starts_kiro_cli(path: Path) -> list[str]:
    launchers = {"run", "Popen", "check_output", "check_call", "call", "run_contained", "guarded_run",
                 "system", "startfile"}
    bad = []
    for n in ast.walk(_parse(path)):
        if isinstance(n, ast.Call) and _name(n.func) in launchers:
            for sub in ast.walk(n):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and (
                    sub.value in ("kiro-cli", "kiro-cli.exe")
                ):
                    bad.append(f"{path.name}:{n.lineno}")
                    break
    return bad


def test_no_test_starts_kiro_cli():
    bad: list[str] = []
    for path in all_test_files():
        bad += _starts_kiro_cli(path)
    assert not bad, bad


# ----------------------------------------------------------------- planter README


def test_planter_readme_holds_the_controls_paragraph_and_the_tuning_sentence():
    text = _read(PLANTER / "README.md")
    assert "The witness and planter prompts were tuned on sample B." in text
    assert "python -m redrabbit drill --rabbits <Out_Folder>/controls" in text
    assert "A loud row should read `caught` in every gate column." in text
    assert "A clean row should read `escaped` in every gate column." in text
    assert "the folder `controls/`" in text
    assert "the id prefix `ctl-`" in text
    assert "the description prefix `control `" in text
    assert "--confirm-credits" in text and "isolation_notes" in text
