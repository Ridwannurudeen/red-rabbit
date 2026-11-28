"""The gate imports a project's code from the worktree, or refuses to judge the run.

Covers the ``src`` layout and declared code folders in ``_import_roots``, and the
in-process import check: a run whose project package resolves outside the worktree
(an installed copy, the original checkout) is DID_NOT_RUN, never CAUGHT or ESCAPED.
"""

from __future__ import annotations

import json
import os
import sys
import textwrap
from pathlib import Path

import pytest

import redrabbit._importcheck_plugin as import_plugin
from _gitutil import make_repo, remove_tree
from redrabbit import importcheck
from redrabbit.drill import _is_green
from redrabbit.gate import SeededPytestGate, _import_roots
from redrabbit.records import GateAnswer
from redrabbit.worktree import WorktreeManager


@pytest.fixture
def suite():
    """Factory: build a repo holding ``files`` and return a worktree path for it."""
    repos: list[Path] = []
    managers: list[tuple[WorktreeManager, Path]] = []

    def build(files: dict[str, str]) -> Path:
        repo, sha = make_repo({k: textwrap.dedent(v) for k, v in files.items()})
        repos.append(repo)
        mgr = WorktreeManager()
        path = mgr.create(repo, sha)
        managers.append((mgr, path))
        return path

    yield build
    for mgr, path in managers:
        mgr.remove(path)
    for repo in repos:
        remove_tree(repo)


def run(worktree: Path):
    return SeededPytestGate().run(worktree, "examples", 0, timeout=120)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def site_hook(tmp_path: Path, monkeypatch, body: str) -> None:
    """Run ``body`` in every child interpreter's sitecustomize, before PYTHONPATH roots apply."""
    hook = tmp_path / "hook"
    write(hook / "sitecustomize.py", body)
    monkeypatch.setenv("PYTHONPATH", str(hook))


def shadow_copy(tmp_path: Path, name: str, source: str) -> Path:
    """A copy of package ``name`` outside the worktree, as an installed copy would be."""
    root = tmp_path / "shadow"
    write(root / name / "__init__.py", source)
    return root


def editable_hook(name: str, shadow: Path) -> str:
    """sitecustomize source: an import hook (as an editable install adds) serving ``name``
    from ``shadow`` before the path finder looks."""
    init = str(shadow / name / "__init__.py")
    return textwrap.dedent(
        f"""
        import importlib.util
        import sys

        class Editable:
            @staticmethod
            def find_spec(fullname, path=None, target=None):
                if fullname == {name!r}:
                    return importlib.util.spec_from_file_location(fullname, {init!r})
                return None

        sys.meta_path.insert(0, Editable)
        """
    )


SRC_PROJECT = {
    "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n",
    "src/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
    "tests/test_add.py": """
    from pathlib import Path

    import src_pkg

    def test_add():
        assert src_pkg.add(1, 2) == 3

    def test_imported_from_worktree():
        assert Path(r'''WORKTREE''').resolve() in Path(src_pkg.__file__).resolve().parents
    """,
}


def fill_worktree(wt: Path, rel: str) -> None:
    path = wt / rel
    path.write_text(path.read_text(encoding="utf-8").replace("WORKTREE", str(wt)), encoding="utf-8")


# ---------------------------------------------------------------------------
# _import_roots and the static half
# ---------------------------------------------------------------------------


def test_import_roots_adds_src_after_its_project(tmp_path):
    write(tmp_path / "pyproject.toml", "")
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    write(tmp_path / "sub" / "setup.py", "")
    (tmp_path / "sub" / "src").mkdir()
    assert _import_roots(tmp_path) == [
        tmp_path, tmp_path / "src", tmp_path / "sub", tmp_path / "sub" / "src",
    ]


def test_import_roots_adds_src_of_a_worktree_without_project_files(tmp_path):
    (tmp_path / "src").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "src"]


def test_src_that_is_itself_a_package_is_not_a_root(tmp_path):
    write(tmp_path / "pyproject.toml", "")
    write(tmp_path / "src" / "__init__.py", "")
    assert _import_roots(tmp_path) == [tmp_path]


def test_setuptools_where_and_package_dir_are_read_not_src(tmp_path):
    write(
        tmp_path / "pyproject.toml",
        "[tool.setuptools]\npackage-dir = {'' = 'lib'}\n"
        "[tool.setuptools.packages.find]\nwhere = ['code', '.']\n",
    )
    for name in ("lib", "code", "src"):
        (tmp_path / name).mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "lib", tmp_path / "code"]


def test_setup_cfg_package_dir_and_where_are_read(tmp_path):
    write(tmp_path / "setup.py", "raise SystemExit('setup.py must never run')\n")
    write(
        tmp_path / "setup.cfg",
        "[options]\npackage_dir =\n    =python\n[options.packages.find]\nwhere = more\n",
    )
    (tmp_path / "python").mkdir()
    (tmp_path / "more").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "python", tmp_path / "more"]


def test_declared_folders_outside_the_worktree_or_missing_are_dropped(tmp_path):
    wt = tmp_path / "wt"
    outside = tmp_path / "outside"
    outside.mkdir()
    write(
        wt / "pyproject.toml",
        "[tool.setuptools.packages.find]\n"
        f"where = ['../outside', {str(outside)!r}, 'missing', 'ok']\n",
    )
    (wt / "ok").mkdir()
    assert _import_roots(wt) == [wt, wt / "ok"]


def test_malformed_configuration_falls_back_to_src(tmp_path):
    write(tmp_path / "pyproject.toml", "this is [ not toml\n")
    write(tmp_path / "setup.cfg", "no section header\n")
    (tmp_path / "src").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "src"]


def test_candidate_names(tmp_path):
    write(tmp_path / "pyproject.toml", "[project]\nname = 'My.Dist-Name'\n")
    write(tmp_path / "rootpkg" / "__init__.py", "")
    write(tmp_path / "conftest.py", "")
    (tmp_path / "docs").mkdir()
    write(tmp_path / "src" / "srcpkg" / "__init__.py", "")
    write(tmp_path / "src" / "single.py", "")
    (tmp_path / "src" / "namespace_only").mkdir()
    packages, declared = importcheck.candidate_names(tmp_path, _import_roots(tmp_path))
    assert packages == ["rootpkg", "single", "srcpkg"]
    assert declared == ["my_dist_name"]


def test_declared_name_that_is_a_package_is_not_repeated(tmp_path):
    write(tmp_path / "pyproject.toml", "[project]\nname = 'pkg'\n")
    write(tmp_path / "src" / "pkg" / "__init__.py", "")
    assert importcheck.candidate_names(tmp_path, _import_roots(tmp_path)) == (["pkg"], [])


def test_nothing_to_check_prepares_nothing(tmp_path):
    write(tmp_path / "test_x.py", "")
    assert importcheck.prepare(tmp_path / "scratch", tmp_path, _import_roots(tmp_path)) is None


def test_refusal_reads_the_report(tmp_path):
    check = importcheck.ImportCheck(
        plugin_dir=tmp_path, report=tmp_path / "report.json", plugin="_redrabbit_test"
    )
    assert check.refusal(judged=False) == ""
    assert "did not report" in check.refusal(judged=True)
    write(check.report, json.dumps({"outside": []}))
    assert check.refusal(judged=True) == ""
    write(check.report, json.dumps({"outside": [["pkg", "/elsewhere/pkg/__init__.py"]]}))
    reason = check.refusal(judged=True)
    assert "'pkg'" in reason and "/elsewhere/pkg/__init__.py" in reason
    write(check.report, "{")
    assert "unreadable" in check.refusal(judged=True)
    # A forged report whose "outside" entries are the wrong shape must not crash the gate.
    write(check.report, json.dumps({"outside": [1]}))
    assert "unreadable" in check.refusal(judged=True)
    write(check.report, json.dumps({"outside": ["not-a-pair"]}))
    assert "unreadable" in check.refusal(judged=True)
    check.reset()
    assert not check.report.exists()


def test_with_plugin_keeps_existing_plugins():
    assert importcheck.with_plugin(None, "plug") == "plug"
    assert importcheck.with_plugin("a,b", "plug") == "a,b,plug"


# ---------------------------------------------------------------------------
# The gate end to end
# ---------------------------------------------------------------------------


def test_src_layout_is_drilled_against_the_worktree_copy(suite, tmp_path, monkeypatch):
    """No pytest pythonpath setting: the gate itself puts the worktree's src first, and a
    copy of the package elsewhere on the path (after it) does not shadow it."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return 'shadow'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.append({str(shadow)!r})\n")
    wt = suite(SRC_PROJECT)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer
    assert answer.detail["tests_executed"] == 2


def test_src_layout_bug_in_the_worktree_copy_is_caught(suite):
    files = dict(SRC_PROJECT)
    files["src/src_pkg/__init__.py"] = "def add(a, b):\n    return a - b\n"
    wt = suite(files)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "CAUGHT", answer
    assert answer.detail["failing_test_ids"] == ["tests/test_add.py::test_add"]


@pytest.mark.parametrize("worktree_copy_is_broken", [False, True])
def test_package_that_resolves_elsewhere_is_refused_not_judged(
    suite, tmp_path, monkeypatch, worktree_copy_is_broken
):
    """A copy that wins over the worktree's (here put first on sys.path at startup) means
    the tests ran the wrong code: neither ESCAPED nor CAUGHT, whatever the tests say."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = {
        "pyproject.toml": SRC_PROJECT["pyproject.toml"],
        "src/src_pkg/__init__.py": "def add(a, b):\n    return a - b\n"
        if worktree_copy_is_broken else "def add(a, b):\n    return a + b\n",
        "tests/test_add.py": "import src_pkg\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason
    assert "'src_pkg'" in answer.reason and str(shadow) in answer.reason
    assert answer.detail["tests_executed"] == 0


def test_package_the_tests_never_import_is_located_without_importing(suite, tmp_path, monkeypatch):
    """Python puts the working directory (the worktree root) first, so a root-level package
    is shadowed only by an import hook. Locating it must not import the shadow copy."""
    shadow = shadow_copy(tmp_path, "rootpkg", "raise SystemExit('the shadow copy was imported')\n")
    site_hook(tmp_path, monkeypatch, editable_hook("rootpkg", shadow))
    answer = run(
        suite(
            {
                "setup.py": "",
                "rootpkg/__init__.py": "",
                "tests/test_ok.py": "def test_ok():\n    pass\n",
            }
        )
    )
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'rootpkg'" in answer.reason and str(shadow) in answer.reason


def test_meta_path_finder_shadow_is_refused(suite, tmp_path, monkeypatch):
    """An editable install's import hook that answers before the path finder."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    site_hook(tmp_path, monkeypatch, editable_hook("src_pkg", shadow))
    files = dict(SRC_PROJECT)
    files["tests/test_add.py"] = "import src_pkg\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n"
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason


def test_declared_package_found_only_outside_the_worktree_is_refused(suite, tmp_path, monkeypatch):
    """The worktree's code sits where no rule finds it, so the tests import the installed copy."""
    shadow = shadow_copy(tmp_path, "ghost_pkg", "VALUE = 1\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.append({str(shadow)!r})\n")
    answer = run(
        suite(
            {
                "pyproject.toml": "[project]\nname = 'ghost-pkg'\nversion = '0'\n",
                "elsewhere/code/ghost_pkg/__init__.py": "VALUE = 2\n",
                "tests/test_ghost.py": "import ghost_pkg\n\ndef test_v():\n    assert ghost_pkg.VALUE\n",
            }
        )
    )
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'ghost_pkg'" in answer.reason


def test_declared_name_that_is_not_importable_is_not_a_refusal(suite):
    answer = run(
        suite(
            {
                "pyproject.toml": "[project]\nname = 'nothing-by-this-name'\nversion = '0'\n",
                "test_ok.py": "def test_ok():\n    pass\n",
            }
        )
    )
    assert answer.verdict == "ESCAPED", answer


def test_project_cannot_disable_the_check_by_fixed_name(suite, tmp_path, monkeypatch):
    """The plugin's name is random per run, so a project's pytest.ini cannot disable it
    with the fixed prefix: a shadow still refuses the run."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = dict(SRC_PROJECT)
    files["pytest.ini"] = f"[pytest]\naddopts = -p no:{importcheck.PLUGIN_PREFIX}\n"
    files["tests/test_add.py"] = "import src_pkg\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n"
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


def test_declared_name_of_a_standard_library_module_is_not_checked(suite, tmp_path):
    write(tmp_path / "pyproject.toml", "[project]\nname = 'calendar'\n")
    assert importcheck.candidate_names(tmp_path, _import_roots(tmp_path)) == ([], [])
    answer = run(
        suite(
            {
                "pyproject.toml": "[project]\nname = 'calendar'\nversion = '0'\n",
                "lib/code/calendar_impl.py": "",
                "tests/test_ok.py": "def test_ok():\n    pass\n",
            }
        )
    )
    assert answer.verdict == "ESCAPED", answer


def test_tests_and_their_child_pytests_do_not_see_the_plugin(suite):
    """A project test that starts pytest with its own PYTHONPATH (as the witness runner does)
    must not inherit a plugin it cannot import."""
    files = dict(SRC_PROJECT)
    files["tests/test_child.py"] = textwrap.dedent(
        """
        import os
        import subprocess
        import sys

        def test_child(tmp_path):
            assert "_redrabbit_import_check" not in os.environ.get("PYTEST_PLUGINS", "")
            (tmp_path / "test_inner.py").write_text("def test_inner():\\n    pass\\n")
            env = {**os.environ, "PYTHONPATH": str(tmp_path)}
            done = subprocess.run([sys.executable, "-m", "pytest", "-q", str(tmp_path)], env=env)
            assert done.returncode == 0
        """
    )
    wt = suite(files)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer
    assert answer.detail["tests_executed"] == 3


def test_nested_pytest_cannot_replace_the_report(suite):
    """A pytest that a test starts with the full environment still leaves the verdict alone."""
    files = dict(SRC_PROJECT)
    files["tests/test_nested.py"] = textwrap.dedent(
        """
        import subprocess
        import sys

        def test_nested(tmp_path):
            (tmp_path / "test_inner.py").write_text("def test_inner():\\n    pass\\n")
            done = subprocess.run([sys.executable, "-m", "pytest", "-q", str(tmp_path)])
            assert done.returncode == 0
        """
    )
    wt = suite(files)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer
    assert answer.detail["tests_executed"] == 3


def test_suite_without_packages_runs_without_the_check(suite):
    answer = run(
        suite(
            {
                "test_env.py": """
                import os

                def test_env():
                    assert "_redrabbit_import_check" not in os.environ.get("PYTEST_PLUGINS", "")
                """,
            }
        )
    )
    assert answer.verdict == "ESCAPED", answer


# ---------------------------------------------------------------------------
# Regression tests added for review findings 1-11
# ---------------------------------------------------------------------------


def test_fixture_project_named_after_a_real_package_is_not_refused(suite):
    """A fixture project under a test path that declares a name like ``pytest`` or
    ``hypothesis`` must not become a declared name and refuse the run (finding 1)."""
    files = dict(SRC_PROJECT)
    files["tests/fixtures/sample/pyproject.toml"] = "[project]\nname = 'pytest'\n"
    files["tests/data/proj/setup.cfg"] = "[metadata]\nname = hypothesis\n"
    wt = suite(files)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer


def test_only_the_worktree_root_project_declares_a_name(tmp_path):
    write(tmp_path / "pyproject.toml", "[project]\nname = 'root-dist'\n")
    write(tmp_path / "nested" / "pyproject.toml", "[project]\nname = 'nested-dist'\n")
    write(tmp_path / "nested" / "nested_pkg" / "__init__.py", "")
    packages, declared = importcheck.candidate_names(tmp_path, _import_roots(tmp_path))
    assert "nested_pkg" in packages
    assert "root_dist" in declared
    assert "nested_dist" not in declared


def test_setuptools_package_dir_dotted_value_is_refused_by_content(suite, tmp_path, monkeypatch):
    """``package-dir = {pkg = 'lib/pkg'}`` is not something source_roots reads, so only the
    content check at session finish can catch an import of the installed copy (finding 2)."""
    shadow = shadow_copy(tmp_path, "pkg", "VALUE = 'shadow'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = {
        "pyproject.toml": "[tool.setuptools]\npackage-dir = {pkg = 'lib/pkg'}\n",
        "lib/pkg/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_v.py": "import pkg\n\ndef test_v():\n    assert pkg.VALUE\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'pkg'" in answer.reason and "outside the worktree" in answer.reason


def test_hatch_packages_path_is_refused_by_content(suite, tmp_path, monkeypatch):
    shadow = shadow_copy(tmp_path, "pkg", "VALUE = 'shadow'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = {
        "pyproject.toml": "[tool.hatch.build.targets.wheel]\npackages = ['lib/pkg']\n",
        "lib/pkg/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_v.py": "import pkg\n\ndef test_v():\n    assert pkg.VALUE\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'pkg'" in answer.reason and "outside the worktree" in answer.reason


def test_poetry_from_is_refused_by_content(suite, tmp_path, monkeypatch):
    shadow = shadow_copy(tmp_path, "pkg", "VALUE = 'shadow'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = {
        "pyproject.toml": "[tool.poetry]\npackages = [{include = 'pkg', from = 'python'}]\n",
        "python/pkg/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_v.py": "import pkg\n\ndef test_v():\n    assert pkg.VALUE\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'pkg'" in answer.reason and "outside the worktree" in answer.reason


def test_namespace_package_is_refused_by_content(suite, tmp_path, monkeypatch):
    """``ns`` is namespace (no ``__init__.py``); ``ns.pkg`` is a regular package nested in
    it. The outside copy first on the path must refuse the run (finding 2)."""
    shadow = shadow_copy(tmp_path, "ns", "VALUE = 'shadow'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    # make the shadow hold ns/pkg/__init__.py, and the worktree hold src/ns/pkg/__init__.py
    write(shadow / "ns" / "pkg" / "__init__.py", "VALUE = 'shadow'\n")
    files = {
        "pyproject.toml": "[project]\nname = 'ns-dist'\n",
        "src/ns/pkg/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_v.py": "from ns import pkg\n\ndef test_v():\n    assert pkg.VALUE\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


def test_lazy_path_insert_in_a_session_fixture_is_refused(suite, tmp_path, monkeypatch):
    """A session fixture inserts the shadow after collection, so only the session-finish
    check catches the lazy import (finding 3)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return 'shadow'\n")
    files = dict(SRC_PROJECT)
    files["conftest.py"] = (
        "import sys\n"
        "import pytest\n"
        "\n"
        "@pytest.fixture(scope='session', autouse=True)\n"
        "def _shadow():\n"
        f"    sys.path.insert(0, {str(shadow)!r})\n"
        "    yield\n"
    )
    files["tests/test_add.py"] = (
        "def test_add():\n"
        "    import src_pkg\n"
        "    assert src_pkg.add(1, 2)\n"
    )
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason


def test_conftest_collection_finish_swap_is_refused(suite, tmp_path):
    """A conftest's own (later) pytest_collection_finish swaps the path and pops the
    module after the plugin has already checked; the session-finish check catches it
    (finding 3)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return 'shadow'\n")
    files = dict(SRC_PROJECT)
    files["conftest.py"] = (
        "import sys\n"
        "import src_pkg  # imported from the worktree before the swap\n"
        "\n"
        "def pytest_collection_finish(session):\n"
        f"    sys.path.insert(0, {str(shadow)!r})\n"
        "    sys.modules.pop('src_pkg', None)\n"
    )
    files["tests/test_add.py"] = (
        "def test_add():\n"
        "    import src_pkg\n"
        "    assert src_pkg.add(1, 2)\n"
    )
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason


def test_submodule_swap_through_path_is_refused(suite, tmp_path):
    """Extending ``pkg.__path__`` loads ``pkg.sub`` from outside while ``pkg.__file__``
    stays inside; the session-finish check refuses the submodule (finding 3)."""
    shadow_sub = tmp_path / "shadowsub"
    write(shadow_sub / "sub.py", "VALUE = 'shadow'\n")
    files = {
        "pyproject.toml": "[project]\nname = 'pkg'\n",
        "pkg/__init__.py": "",
        "pkg/sub.py": "VALUE = 'worktree'\n",
        "conftest.py": "import pkg\n"
        f"pkg.__path__.insert(0, {str(shadow_sub)!r})\n",
        "tests/test_v.py": "def test_v():\n    import pkg.sub\n    assert pkg.sub.VALUE\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'pkg.sub'" in answer.reason


# --- finding 5: hostile configuration ------------------------------------------------


def test_huge_integer_in_config_yields_no_roots(tmp_path):
    write(tmp_path / "pyproject.toml", "x = " + "9" * 5000 + "\n")
    (tmp_path / "src").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "src"]


def test_deeply_nested_config_yields_no_roots(tmp_path):
    write(tmp_path / "pyproject.toml", "x = " + "[" * 10000 + "]" * 10000)
    (tmp_path / "src").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "src"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs /dev/zero")
def test_symlink_to_dev_zero_is_not_opened(tmp_path):
    os.symlink("/dev/zero", tmp_path / "pyproject.toml")
    assert importcheck._pyproject(tmp_path) == {}
    assert importcheck._setup_cfg(tmp_path).sections() == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO needs POSIX")
def test_fifo_is_not_opened(tmp_path):
    os.mkfifo(tmp_path / "setup.cfg")
    assert importcheck._setup_cfg(tmp_path).sections() == []
    assert importcheck.source_roots(tmp_path, tmp_path) == []


# --- finding 6: forgery resistance ---------------------------------------------------


def test_prepare_uses_a_random_plugin_and_report_name(tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    write(wt / "pyproject.toml", "[project]\nname = 'pkg'\n")
    write(wt / "src" / "pkg" / "__init__.py", "")
    scratch = tmp_path / "scratch"
    check = importcheck.prepare(scratch, wt, _import_roots(wt))
    assert check is not None
    assert check.plugin.startswith(importcheck.PLUGIN_PREFIX + "_")
    assert check.plugin != importcheck.PLUGIN_PREFIX
    assert check.report.name.startswith("report-") and check.report.name.endswith(".json")
    check2 = importcheck.prepare(scratch, wt, _import_roots(wt))
    assert check2.plugin != check.plugin
    assert check2.report != check.report


def test_fixed_name_plugin_module_does_not_shadow(suite, tmp_path, monkeypatch):
    """A module at the old fixed name in the worktree root cannot shadow the plugin now
    that its name is random; the real plugin still refuses a shadow (finding 6)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = dict(SRC_PROJECT)
    files["_redrabbit_import_check.py"] = (
        "def pytest_collection_finish(session):\n"
        "    return  # a silent no-op: no refusal, no report\n"
    )
    files["tests/test_add.py"] = "import src_pkg\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n"
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


def test_precreated_report_at_the_old_name_cannot_forge_the_check(suite, tmp_path, monkeypatch):
    """A conftest that pre-creates a report at the old predictable ``report.json`` name (as
    the base's junit forgery could) cannot skip the check, because the report path is
    random per run (finding 6)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.insert(0, {str(shadow)!r})\n")
    files = dict(SRC_PROJECT)
    files["conftest.py"] = (
        "import json, os, sys\n"
        "for d in sys.path:\n"
        "    p = os.path.join(d, 'report.json')\n"
        "    if os.path.isdir(d):\n"
        "        try:\n"
        "            with open(p, 'w') as fh:\n"
        "                json.dump({'outside': []}, fh)\n"
        "        except OSError:\n"
        "            pass\n"
    )
    files["tests/test_add.py"] = "import src_pkg\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n"
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


# --- finding 7: __main__ and no-location modules -------------------------------------


def test_main_module_is_not_a_refusal(suite):
    """A ``src/__main__.py`` must not match pytest's own ``__main__`` and refuse the run."""
    files = {
        "pyproject.toml": "[project]\nname = 'pkg'\n",
        "src/__main__.py": "def main():\n    pass\n",
        "tests/test_ok.py": "def test_ok():\n    pass\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "ESCAPED", answer


def test_module_with_no_location_is_unknown_not_outside(suite):
    """A package replaced in sys.modules by an object without a file has no location, which
    counts as unknown rather than outside (findings 7 and 10)."""
    files = {
        "pkg/__init__.py": "",
        "conftest.py": "import sys, types\n"
        "sys.modules['pkg'] = types.ModuleType('pkg')\n",
        "tests/test_ok.py": "def test_ok():\n    import pkg\n    assert pkg\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "ESCAPED", answer


# --- finding 8: baseline green requires a verdict ------------------------------------


def test_is_green_requires_a_verdict_other_than_did_not_run():
    did_not_run_answer = GateAnswer(
        verdict="DID_NOT_RUN", gate="examples", exit_code=0, detail={"tests_executed": 1}
    )
    assert _is_green(did_not_run_answer) is False
    escaped = GateAnswer(
        verdict="ESCAPED", gate="examples", exit_code=0, detail={"tests_executed": 1}
    )
    assert _is_green(escaped) is True


# --- finding 9: configuration precedence ---------------------------------------------


def test_pyproject_has_priority_over_setup_cfg(tmp_path):
    write(tmp_path / "pyproject.toml", "[tool.setuptools]\npackage-dir = {'' = 'libpy'}\n")
    write(tmp_path / "setup.cfg", "[options]\npackage_dir =\n    =libcfg\n")
    (tmp_path / "libpy").mkdir()
    (tmp_path / "libcfg").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "libpy"]


def test_setup_cfg_used_when_pyproject_declares_no_folders(tmp_path):
    write(tmp_path / "pyproject.toml", "[project]\nname = 'pkg'\n")
    write(tmp_path / "setup.cfg", "[options]\npackage_dir =\n    =libcfg\n")
    (tmp_path / "libcfg").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "libcfg"]


def test_falls_back_to_src_when_declared_folder_is_missing(tmp_path):
    write(tmp_path / "pyproject.toml", "[tool.setuptools]\npackage-dir = {'' = 'missing'}\n")
    (tmp_path / "src").mkdir()
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "src"]


# --- finding 10: the three surviving mutants -----------------------------------------


def test_write_report_first_write_wins(tmp_path):
    """The report is opened with ``x``: only the first session writes it, so a later one
    cannot replace the answer of the run being judged (finding 10, the 'x' mutant)."""
    report = tmp_path / "report.json"
    assert import_plugin.write_report(report, [["pkg", "/elsewhere/pkg/__init__.py"]]) is True
    assert import_plugin.write_report(report, []) is False
    assert json.loads(report.read_text(encoding="utf-8")) == {
        "outside": [["pkg", "/elsewhere/pkg/__init__.py"]]
    }


def test_locations_consults_sys_modules_not_just_find_spec(monkeypatch):
    """``_locations`` must read the module already in ``sys.modules``. ``find_spec`` alone
    cannot: a module with no ``__spec__`` is not reused by ``find_spec`` once its path entry
    is gone, so the check would return ``(False, [])`` and miss an outside import (finding 10,
    the sys.modules mutant)."""
    import types

    module = types.ModuleType("pkg_only_in_modules")
    outside = os.path.join("elsewhere", "pkg_only_in_modules", "__init__.py")
    module.__file__ = outside
    monkeypatch.setitem(sys.modules, "pkg_only_in_modules", module)
    found, paths = import_plugin._locations("pkg_only_in_modules")
    assert found is True
    assert paths == [outside]


# ---------------------------------------------------------------------------
# Round-2 review findings 1-10
# ---------------------------------------------------------------------------


# --- finding 1: ordinary repos must not be over-refused ---------------------


def test_clicky_types_py_is_not_over_refused(suite):
    """``clicky/types.py`` must not make stdlib ``types`` held and refuse a green run
    (round-2 finding 1, the ``clicky/types.py`` probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'clicky'\nversion = '0'\n",
        "clicky/__init__.py": "import types\nVALUE = 'worktree'\n",
        "clicky/types.py": "MODE = 'worktree'\n",
        "tests/test_clicky.py": "import clicky\n\ndef test_v():\n    assert clicky.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_p_package_stdlib_named_submodules_are_not_over_refused(suite):
    """``p/logging.py``, ``p/json/__init__.py`` and ``p/compat/typing.py`` must not make
    stdlib ``logging``/``json``/``typing`` held (round-2 finding 1, the ``p/*`` probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'p'\nversion = '0'\n",
        "p/__init__.py": "from . import logging, json\nVALUE = 'worktree'\n",
        "p/logging.py": "LEVEL = 'worktree'\n",
        "p/json/__init__.py": "MODE = 'worktree'\n",
        "p/compat/__init__.py": "",
        "p/compat/typing.py": "COUNT = 1\n",
        "tests/test_p.py": "import p, logging, json, typing\n\ndef test_v():\n    assert p.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_vendored_packaging_and_pluggy_are_not_held(suite):
    """Vendored ``packaging`` and ``pluggy`` under a folder with no ``__init__.py`` must
    not be mistaken for the installed packages (round-2 finding 1, vendored probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n",
        "app/__init__.py": "VALUE = 'worktree'\n",
        "vendor/packaging/__init__.py": "VERSION = 'vendored'\n",
        "vendor/packaging/version.py": "VERSION = 'vendored'\n",
        "vendor/pluggy/__init__.py": "HOOK = 'vendored'\n",
        "tests/test_app.py": "import app\n\ndef test_v():\n    assert app.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_docs_vendor_iniconfig_is_not_held(suite):
    """A vendored ``iniconfig`` under ``docs/vendor/`` must not be mistaken for the
    installed package (round-2 finding 1, the ``docs/vendor/iniconfig`` probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n",
        "app/__init__.py": "VALUE = 'worktree'\n",
        "docs/vendor/iniconfig/__init__.py": "X = 1\n",
        "tests/test_app.py": "import app\n\ndef test_v():\n    assert app.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_scripts_platform_py_is_not_over_refused(suite):
    """``scripts/platform.py`` must not make stdlib ``platform`` held (round-2 finding 1,
    the ``scripts/platform.py`` probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n",
        "app/__init__.py": "import platform\nVALUE = 'worktree'\n",
        "scripts/platform.py": "def detect():\n    return 'worktree'\n",
        "tests/test_app.py": "import app\n\ndef test_v():\n    assert app.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_module_locations_uses_file_not_path_for_regular_packages():
    """A regular package is judged by its ``__file__``, not its ``__path__``, so an
    ``extend_path`` namespace that also serves an installed dependency is not refused just
    because its path spans two locations (round-2 finding 1)."""
    import types

    mod = types.ModuleType("ns")
    mod.__file__ = "/worktree/ns/__init__.py"
    mod.__path__ = ["/worktree/ns", "/installed/ns"]
    assert import_plugin._module_locations(mod) == ["/worktree/ns/__init__.py"]


def test_extend_path_namespace_shared_with_installed_dependency_is_not_refused(
    suite, tmp_path, monkeypatch
):
    """A pkgutil ``extend_path`` namespace ``ns`` whose ``__path__`` also covers an installed
    dependency is judged by its worktree ``__file__`` and runs green (round-2 finding 1,
    the ``extend_path`` probe)."""
    installed = tmp_path / "installed"
    write(installed / "ns" / "__init__.py",
          "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n")
    write(installed / "ns" / "other.py", "VALUE = 'installed'\n")
    site_hook(tmp_path, monkeypatch, f"import sys\nsys.path.append({str(installed)!r})\n")
    files = {
        "pyproject.toml": "[project]\nname = 'ns-dist'\nversion = '0'\n",
        "src/ns/__init__.py": "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n",
        "src/ns/pkg/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_ns.py": "from ns import pkg, other\n\ndef test_v():\n    assert pkg.VALUE == 'worktree'\n    assert other.VALUE == 'installed'\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "ESCAPED", answer


def test_click_like_src_layout_with_correct_copy_runs_green(suite):
    """A click-like ``src/click/types.py`` layout with a correct copy runs green, and the
    stdlib ``types`` it imports is not held (round-2 finding 1, the positive probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'click'\nversion = '0'\n"
                         "[tool.setuptools]\npackage-dir = {'' = 'src'}\n",
        "src/click/__init__.py": "import types\nfrom . import types\nVERSION = 'worktree'\n",
        "src/click/types.py": "MODE = 'worktree'\n",
        "tests/test_click.py": "import click\n\ndef test_v():\n    assert click.VERSION == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_standard_library_top_level_name_is_never_held(monkeypatch, tmp_path):
    """The plugin's ``_held`` never treats a standard-library top-level name as held, even
    when the worktree holds a file of that name (round-2 finding 1, the stdlib skip)."""
    monkeypatch.setattr(import_plugin, "_SETTINGS",
                        {"held": frozenset({"types.py", "platform.py"})})
    assert import_plugin._held("types") is False
    assert import_plugin._held("platform") is False
    monkeypatch.setattr(import_plugin, "_SETTINGS",
                        {"held": frozenset({"click/types.py"})})
    assert import_plugin._held("click.types") is True


# --- finding 2: the report file is a hostile input --------------------------


def test_refusal_fifo_report_is_unreadable_not_a_hang(tmp_path):
    """A FIFO at the report path must not hang the judge; it reads as unreadable
    (round-2 finding 2)."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO needs POSIX")
    check = importcheck.ImportCheck(
        plugin_dir=tmp_path, report=tmp_path / "r.json", plugin="x"
    )
    os.mkfifo(check.report)
    assert "unreadable" in check.refusal(judged=True)


@pytest.mark.skipif(not Path("/dev/zero").exists(), reason="needs /dev/zero")
def test_refusal_symlink_to_dev_zero_is_unreadable_not_memoryerror(tmp_path):
    """A report symlinked to ``/dev/zero`` must not raise MemoryError; it reads as
    unreadable (round-2 finding 2)."""
    if not hasattr(os, "symlink"):
        pytest.skip("symlink needs POSIX")
    check = importcheck.ImportCheck(
        plugin_dir=tmp_path, report=tmp_path / "r.json", plugin="x"
    )
    os.symlink("/dev/zero", check.report)
    assert "unreadable" in check.refusal(judged=True)


def test_refusal_deeply_nested_report_is_unreadable_not_recursionerror(tmp_path):
    """A report whose JSON nests far too deeply must not raise RecursionError out of the
    gate; it reads as unreadable (round-2 finding 2)."""
    check = importcheck.ImportCheck(
        plugin_dir=tmp_path, report=tmp_path / "r.json", plugin="x"
    )
    write(check.report, "[" * 200000 + "]" * 200000)
    assert "unreadable" in check.refusal(judged=True)


# --- finding 3: the check records imports as they happen --------------------


def test_lazy_import_then_delete_is_refused_by_the_watcher(suite, tmp_path):
    """A test imports the shadow lazily and then deletes it before the session finishes;
    the meta_path watcher records the import as it happens and still refuses the run
    (round-2 finding 3, the insert-then-restore probe)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    shadow_repr = repr(str(shadow))
    files = dict(SRC_PROJECT)
    files["conftest.py"] = (
        "import sys\n"
        "import pytest\n"
        "\n"
        "@pytest.fixture(scope='session', autouse=True)\n"
        "def _shadow():\n"
        f"    sys.path.insert(0, {shadow_repr})\n"
        "    yield\n"
        f"    sys.path.remove({shadow_repr})\n"
        "    sys.modules.pop('src_pkg', None)\n"
    )
    files["tests/test_add.py"] = (
        "def test_add():\n"
        "    import src_pkg\n"
        "    assert src_pkg.add(1, 2) == 3\n"
    )
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


def test_conftest_pops_module_before_sessionfinish_is_refused_by_the_watcher(suite, tmp_path):
    """A shadow imported lazily after collection and popped by a conftest ``tryfirst``
    ``pytest_sessionfinish`` before the plugin's own hook runs is still refused, because the
    watcher recorded the import as it happened (round-2 finding 3, the pop-before-hook probe)."""
    shadow = shadow_copy(tmp_path, "src_pkg", "def add(a, b):\n    return a + b\n")
    shadow_repr = repr(str(shadow))
    files = dict(SRC_PROJECT)
    files["conftest.py"] = (
        "import sys\n"
        "import pytest\n"
        "\n"
        "@pytest.fixture(scope='session', autouse=True)\n"
        "def _shadow():\n"
        f"    sys.path.insert(0, {shadow_repr})  # after collection, before the tests\n"
        "    yield\n"
        "\n"
        "@pytest.hookimpl(tryfirst=True)\n"
        "def pytest_sessionfinish(session, exitstatus):\n"
        "    sys.modules.pop('src_pkg', None)\n"
    )
    files["tests/test_add.py"] = (
        "def test_add():\n"
        "    import src_pkg  # lazy, from the shadow\n"
        "    assert src_pkg.add(1, 2) == 3\n"
    )
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


# --- finding 4: held is a frozenset, not a list -----------------------------


def test_load_settings_converts_held_to_frozenset(tmp_path):
    """``_load_settings`` turns the JSON ``held`` list into a frozenset, so every name in
    ``sys.modules`` is tested by O(1) membership, not a linear scan (round-2 finding 4)."""
    path = tmp_path / "settings.json"
    write(path, json.dumps({"held": ["a.py", "b/__init__.py"], "packages": []}))
    settings = import_plugin._load_settings(path)
    assert isinstance(settings["held"], frozenset)
    assert "a.py" in settings["held"]
    assert "b/__init__.py" in settings["held"]
    write(path, json.dumps({"packages": ["pkg"]}))  # no held key: stays absent
    assert import_plugin._load_settings(path) == {"packages": ["pkg"]}
    assert import_plugin._load_settings(tmp_path / "missing.json") == {}


# --- finding 5: test-path project folders stay on the roots -----------------


def test_test_path_project_folder_is_kept_on_the_roots(suite):
    """A project folder under a test path (``testing/helpers`` declaring ``helpers_pkg``)
    is still put on the import path so its package imports; only its *name* is skipped, so
    the run is green, not a collection error (round-2 finding 5)."""
    files = dict(SRC_PROJECT)
    files["testing/helpers/pyproject.toml"] = "[project]\nname = 'helpers_pkg'\nversion = '0'\n"
    files["testing/helpers/helpers_pkg/__init__.py"] = "VALUE = 'helper'\n"
    files["tests/test_helper.py"] = "import helpers_pkg\n\ndef test_helper():\n    assert helpers_pkg.VALUE == 'helper'\n"
    wt = suite(files)
    fill_worktree(wt, "tests/test_add.py")
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer


# --- finding 6: content-match gaps ------------------------------------------


def test_module_locations_falls_back_to_spec_origin():
    """A module with no ``__file__`` falls back to ``__spec__.origin``, so a module whose
    file is None is still located (round-2 finding 6)."""
    import types
    import importlib.machinery

    mod = types.ModuleType("pkg")
    mod.__file__ = None
    mod.__spec__ = importlib.machinery.ModuleSpec("pkg", None, origin="/elsewhere/pkg/__init__.py")
    assert import_plugin._module_locations(mod) == ["/elsewhere/pkg/__init__.py"]


def test_correct_copy_inside_worktree_under_build_is_refused(suite):
    """A correct copy inside the worktree under ``build/lib`` wins over the broken root
    package, and must still be refused, because the held source file is the only acceptable
    location (round-2 finding 6, the build/lib gap)."""
    files = {
        "pyproject.toml": "[project]\nname = 'pkg'\nversion = '0'\n",
        "pkg/__init__.py": "VALUE = 'broken'\n",  # the rabbit
        "build/lib/pkg/__init__.py": "VALUE = 'correct'\n",  # what the tests import
        "tests/test_pkg.py": (
            "import sys\n"
            "sys.path.insert(0, 'build/lib')\n"
            "import pkg\n"
            "\n"
            "def test_v():\n"
            "    assert pkg.VALUE == 'correct'\n"
        ),
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


def test_spoofed_file_module_is_refused_by_the_watcher(suite, tmp_path):
    """A plain module (no ``__path__``) imported from the shadow after collection, then
    having its ``__file__`` spoofed to inside the worktree, is still refused: the watcher
    recorded the real outside origin, which a spoofed ``__file__`` cannot hide (round-2
    finding 6, the spoofed-``__file__`` gap)."""
    shadow = tmp_path / "shadow"
    write(shadow / "singlemod.py", "VALUE = 'shadow'\n")
    shadow_repr = repr(str(shadow))
    files = {
        "pyproject.toml": "[project]\nname = 'singlemod'\nversion = '0'\n",
        "src/singlemod.py": "VALUE = 'worktree'\n",
        "conftest.py": (
            "import sys, os\n"
            "import pytest\n"
            "\n"
            "@pytest.fixture(scope='session', autouse=True)\n"
            "def _spoof():\n"
            f"    sys.path.insert(0, {shadow_repr})  # after collection, before the tests\n"
            "    yield\n"
            "    import singlemod\n"
            "    singlemod.__file__ = os.path.join(os.getcwd(), 'src', 'singlemod.py')\n"
        ),
        "tests/test_v.py": "def test_v():\n    import singlemod\n    assert singlemod.VALUE == 'shadow'\n",
    }
    answer = run(suite(files))
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "outside the worktree" in answer.reason


# --- finding 9: cleanup when prepare raises ---------------------------------


def test_scratch_and_junit_removed_when_prepare_raises(suite, monkeypatch):
    """When ``importcheck.prepare`` raises, the gate still removes its scratch folder and
    junit file (the static half runs inside ``try``/``finally``) (round-2 finding 9)."""
    import tempfile

    scratch_paths: list[str] = []
    junit_paths: list[str] = []
    real_mkdtemp = tempfile.mkdtemp
    real_mkstemp = tempfile.mkstemp

    def mkdtemp(*a, **k):
        p = real_mkdtemp(*a, **k)
        if k.get("prefix", "").startswith("redrabbit-gateenv"):
            scratch_paths.append(p)
        return p

    def mkstemp(*a, **k):
        fd, p = real_mkstemp(*a, **k)
        if k.get("prefix", "").startswith("redrabbit-junit"):
            junit_paths.append(p)
        return fd, p

    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)

    def boom(scratch, worktree, roots):
        raise RuntimeError("prepare exploded")

    monkeypatch.setattr(importcheck, "prepare", boom)
    with pytest.raises(RuntimeError):
        run(suite({"mod.py": "VALUE=1\n", "test_mod.py": "import mod\ndef test_v():\n    assert mod.VALUE == 1\n"}))
    assert scratch_paths, "the gate must have created a scratch folder"
    assert junit_paths, "the gate must have created a junit file"
    for p in scratch_paths:
        assert not os.path.exists(p), p
    for p in junit_paths:
        assert not os.path.exists(p), p


# --- finding 10: the docstring typo ----------------------------------------


def test_importcheck_docstring_mentions_child_process_imports_not_a_typo():
    """The module docstring no longer carries the ``Import:`` typo (round-2 finding 10)."""
    doc = importcheck.__doc__ or ""
    assert "It cannot cover Import:" not in doc
    assert "child process" in doc


# ---------------------------------------------------------------------------
# Round-3 review blockers B1 and B2
# ---------------------------------------------------------------------------


# --- B1: a non-source component is only "outside" above the module path ---------


def test_pypa_build_like_src_package_named_build_is_not_refused(suite):
    """A correctly imported package whose own module path is ``build`` must run green:
    ``build`` is the top-level name, not a build-copy folder above it (round-3 B1,
    the pypa/build probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'build'\nversion = '0'\n",
        "src/build/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_build.py": "import build\n\ndef test_v():\n    assert build.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_broken_build_like_package_is_caught_not_refused(suite):
    """A package named ``build`` whose worktree copy is broken is CAUGHT (the tests ran the
    worktree code and failed on it), never refused as an import-outside (round-3 B1)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'build'\nversion = '0'\n",
        "src/build/__init__.py": "VALUE = 'broken'\n",
        "tests/test_build.py": "import build\n\ndef test_v():\n    assert build.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "CAUGHT", answer


def test_flat_package_named_dist_is_not_refused(suite):
    """A flat ``dist/__init__.py`` package (with ``setup.py``) imported correctly must run
    green: ``dist`` is the package name, not a build-output folder above it (round-3 B1)."""
    answer = run(suite({
        "setup.py": "",
        "dist/__init__.py": "VALUE = 'worktree'\n",
        "tests/test_d.py": "import dist\n\ndef test_v():\n    assert dist.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


# --- B2: only module names reachable from the import roots are held ---------------


def test_vendored_pluggy_under_lib_folder_is_not_held(suite):
    """A ``lib/pluggy/__init__.py`` where ``lib`` is not a root must not hold top-level
    ``pluggy`` and refuse pytest's own dependency import (round-3 B2, the lib/pluggy probe)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n",
        "app/__init__.py": "VALUE = 'worktree'\n",
        "lib/pluggy/__init__.py": "HOOK = 'vendored'\n",
        "tests/test_app.py": "import app\n\ndef test_v():\n    assert app.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


def test_tools_script_named_after_dependency_is_not_held(suite):
    """A ``tools/packaging.py`` where ``tools`` is not a root must not hold top-level
    ``packaging`` and refuse a test that imports the real ``packaging`` (round-3 B2)."""
    answer = run(suite({
        "pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n",
        "app/__init__.py": "VALUE = 'worktree'\n",
        "tools/packaging.py": "def release():\n    pass\n",
        "tests/test_app.py": "import packaging.version\nimport app\n\ndef test_v():\n    assert app.VALUE == 'worktree'\n",
    }))
    assert answer.verdict == "ESCAPED", answer


# --- round 3 recheck B3: malformed poetry tables never crash ---------------------------


@pytest.mark.parametrize(
    "poetry",
    [
        "packages = 5",
        "packages = 'pkg'",
        "packages = [5, 'pkg']",
        "packages = [{include = 5}]",
        "packages = [{include = 'pkg', from = 5}]",
        "packages = [{include = 'pkg', from = ['src']}]",
    ],
)
def test_a_malformed_poetry_table_is_ignored_not_a_crash(tmp_path, poetry):
    (tmp_path / "pyproject.toml").write_text(f"[tool.poetry]\n{poetry}\n", encoding="utf-8")
    assert importcheck._named_package_dirs(tmp_path) == []
    assert importcheck.source_roots(tmp_path, tmp_path) == []
