"""An import of a held module cannot be erased by restoring its source copy."""

from __future__ import annotations

import os
import textwrap
from pathlib import Path

import pytest

from _harden_world import stand_in_is_test_path
from redrabbit.gate import SeededPytestGate
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C
from redrabbit.hardener.gateruns import PerIdRun
from redrabbit.hardener.proofs import _answer
from test_gate import JudgeIsolation
from test_harden_review_fixes import record


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, source in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(source), encoding="utf-8")
    return root


def checked_run(tmp_path, files, mode="shared", node="tests/test_add.py::test_add"):
    wt = write_tree(tmp_path / "wt", files)
    if mode == "plain":
        return SeededPytestGate().run(wt, "full", 0, timeout=120)
    base = tmp_path / "iso"
    base.mkdir()
    iso = JudgeIsolation(base)
    answer = SeededPytestGate(iso).run(
        wt, "full", 0, timeout=120, node_ids=(node,) if mode == "one" else ()
    )
    if mode == "one":
        plugin = str(iso.judge / "rr_judge_plugin.py")
        collect = C.parse_judge_record(
            answer.detail["judge"][0], plugin, answer.detail["collect_exit_code"]
        )
        run = C.parse_judge_record(answer.detail["judge"][1], plugin, answer.exit_code)
        seal = C.Seal(tuple(i for i in collect.items if i.node_id == node))
        word, detail = C.per_id_answer(node, seal, collect, run)
        assert word == "executed", detail
        assert _answer(PerIdRun(node, "full", 0, word, detail, record(answer, collect, run)), seal)[0] == "no evidence"
    return answer


PROJECT = {
    "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n",
    "src/src_pkg/__init__.py": "def add(a, b):\n    return a - b\n",
    "tests/test_add.py": "def test_add():\n    import src_pkg\n    assert src_pkg.add(1, 2) == 3\n",
}

SWAP_FIXTURE = """\
import sys
import pytest

@pytest.fixture(scope="session", autouse=True)
def _swap():
    sys.path.insert(0, {shadow!r})
    yield
    sys.path.remove({shadow!r})
    sys.modules.pop("src_pkg", None)
    import src_pkg
"""


@pytest.mark.parametrize("mode", ["plain", "shared", "one"])
def test_probe8_outside_then_source_reimport_is_refused(tmp_path, mode):
    shadow = write_tree(tmp_path / "shadow", {
        "src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
    })
    files = {**PROJECT, "conftest.py": SWAP_FIXTURE.format(shadow=str(shadow))}
    answer = checked_run(tmp_path, files, mode)
    assert answer.exit_code == 0 and answer.tests_executed == 1, answer
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and str(shadow) in answer.reason


ATTEMPT_BUILD_COPY = """\
import sys
import pytest

@pytest.fixture(scope="session", autouse=True)
def _use_build_copy():
    sys.path.insert(0, "build/lib")
    yield
    sys.path.remove("build/lib")
    sys.modules.pop("src_pkg", None)
    import src_pkg

def test_add_from_build_copy():
    import src_pkg
    assert src_pkg.add(1, 2) == 3
"""


@pytest.mark.parametrize("mode", ["plain", "shared", "one"])
def test_probe8b_build_copy_attempt_is_refused_and_its_import_cannot_erase_build_copy(tmp_path, mode):
    """Two layers, each checked on its own. The body checker refuses the attempt, because it edits
    ``sys.path``. The same files, run as they are, still cannot pass the build copy off as the source:
    the import check refuses the run in each mode."""
    path = "tests/test_new.py"
    base = A.BaseFacts(
        tests_path="tests",
        base_paths=frozenset({"pyproject.toml", "src/src_pkg/__init__.py", "build/lib/src_pkg/__init__.py"}),
        allowed_imports=frozenset({"pytest", "sys", "src_pkg"}),
        base_py={},
    )
    af = A.AttemptFile(path, ATTEMPT_BUILD_COPY.encode(), True, False)
    checked = A.check_attempt(A.Attempt((A.StatusEntry("??", path),), {path: af}), base, stand_in_is_test_path)
    assert not checked.accepted
    assert checked.reason == f"{path}:6: library name sys.path.insert is not on the body allowlist", checked.reason
    files = {k: v for k, v in PROJECT.items() if k != "tests/test_add.py"}
    files.update({
        path: ATTEMPT_BUILD_COPY,
        "build/lib/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
    })
    answer = checked_run(tmp_path, files, mode, f"{path}::test_add_from_build_copy")
    assert answer.exit_code == 0 and answer.tests_executed == 1, answer
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and "build" in answer.reason


@pytest.mark.parametrize("phase", ["collection", "test"])
def test_transient_held_only_module_is_checked_at_both_finishes(tmp_path, phase):
    shadow = write_tree(tmp_path / "shadow", {"app.py": "VALUE = 'outside'\n"})
    swap = (
        "import sys\n"
        f"sys.path.insert(0, {str(shadow)!r})\n"
        "import app\n"
        "assert app.VALUE == 'outside'\n"
        f"sys.path.remove({str(shadow)!r})\n"
        "sys.modules.pop('app')\n"
        "import app\n"
        "assert app.VALUE == 'source'\n"
    )
    files = {"app.py": "VALUE = 'source'\n", "tests/test_add.py": "def test_add():\n    pass\n"}
    if phase == "collection":
        files["conftest.py"] = swap
    else:
        files["tests/test_add.py"] = "def test_add():\n" + textwrap.indent(swap, "    ")
    answer = checked_run(tmp_path, files)
    assert answer.verdict == "DID_NOT_RUN" and "'app'" in answer.reason, answer
    assert str(shadow) in answer.reason
    assert answer.detail["collect_exit_code"] == (4 if phase == "collection" else 0)


@pytest.mark.parametrize("mutation", ["clear", "globals", "settings-clear", "dict-clear", "reload"])
def test_plugin_state_changes_do_not_erase_history(tmp_path, mutation):
    attacks = {
        "clear": "\n".join([
            "try:", "    plugin._IMPORT_ORIGINS.clear()",
            "except (AttributeError, TypeError) as exc:", "    assert exc is not None",
        ]),
        "globals": "\n".join([
            "plugin._IMPORT_ORIGINS = {}", "plugin._SETTINGS = {}",
            "plugin._outside = lambda: []", "plugin._outside_at_session_finish = lambda: []",
            "plugin._held = lambda name: False", "plugin._source_location = lambda *args: True",
            "plugin.write_report = lambda *args: True",
        ]),
        "settings-clear": "plugin._SETTINGS.clear()",
        "dict-clear": "plugin.__dict__.clear()",
        "reload": "import importlib\nimportlib.reload(plugin)\nimport after_reload",
    }
    fixture = SWAP_FIXTURE.format(shadow="build/lib")
    fixture += textwrap.indent(
        "plugin = next(m for n, m in tuple(sys.modules.items()) if n.startswith('_redrabbit_import_check_'))\n"
        + attacks[mutation] + "\n", "    "
    )
    files = {**PROJECT, "conftest.py": fixture, "after_reload.py": "VALUE = 1\n",
             "build/lib/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n"}
    answer = checked_run(tmp_path, files)
    assert answer.exit_code == 0 and answer.tests_executed == 1, answer
    assert answer.verdict == "DID_NOT_RUN" and "'src_pkg'" in answer.reason, answer


@pytest.mark.parametrize("name", ["App", "Types", "CamelPkg.Sub"])
def test_held_names_keep_their_actual_import_spelling(tmp_path, name):
    rel = name.replace(".", "/") + ".py"
    shadow = write_tree(tmp_path / "shadow", {rel: "VALUE = 'outside'\n"})
    files = {rel: "VALUE = 'source'\n"}
    if "." in name:
        files["CamelPkg/__init__.py"] = ""
        arrange = (
            "import CamelPkg\n"
            f"CamelPkg.__path__.insert(0, {str(shadow / 'CamelPkg')!r})\n"
        )
        restore = f"CamelPkg.__path__.remove({str(shadow / 'CamelPkg')!r})\n"
    else:
        arrange = f"sys.path.insert(0, {str(shadow)!r})\n"
        restore = f"sys.path.remove({str(shadow)!r})\n"
    body = (
        "import importlib\nimport sys\n" + arrange
        + f"module = importlib.import_module({name!r})\nassert module.VALUE == 'outside'\n"
        + restore + f"sys.modules.pop({name!r})\nimportlib.import_module({name!r})\n"
    )
    files["tests/test_add.py"] = "def test_add():\n" + textwrap.indent(body, "    ")
    answer = checked_run(tmp_path, files)
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and repr(name) in answer.reason, answer


def test_relative_origin_is_classified_before_the_working_directory_changes(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "VALUE = 'outside'\n"})
    body = (
        "import os\nimport sys\nimport types\n"
        "module = types.ModuleType('src_pkg')\n"
        "module.__file__ = 'src_pkg/__init__.py'\n"
        "sys.modules['src_pkg'] = module\n"
        "previous = os.getcwd()\n"
        f"os.chdir({str(shadow)!r})\n"
        "import src_pkg\nos.chdir(previous)\n"
        "sys.modules.pop('src_pkg')\nimport src_pkg\n"
    )
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")})
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


@pytest.mark.parametrize("style", ["from", "star", "relative-spec", "relative-name"])
def test_imported_package_attributes_are_observed_without_a_sys_modules_entry(tmp_path, style):
    shadow = write_tree(tmp_path / "shadow", {"pkg/sub.py": "VALUE = 'outside'\n"})
    statements = {
        "from": "from pkg import sub",
        "star": "exec('from pkg import *', {})",
        "relative-spec": "__import__('', {'__package__': None, '__spec__': importlib.machinery.ModuleSpec('pkg.consumer', None)}, fromlist=['sub'], level=1)",
        "relative-name": "__import__('', {'__name__': 'pkg.consumer'}, fromlist=['sub'], level=1)",
    }
    body = (
        "import importlib.machinery\nimport sys\nimport types\nimport pkg\n"
        "module = types.ModuleType('pkg.sub')\n"
        f"module.__file__ = {str(shadow / 'pkg' / 'sub.py')!r}\n"
        "module.VALUE = 'outside'\npkg.sub = module\npkg.__all__ = ['sub']\n"
        "sys.modules['pkg.sub'] = module\n"
        + statements[style] + "\n"
        "sys.modules.pop('pkg.sub')\ndel pkg.sub\n"
    )
    # A normal from-import also returns cached package attributes with no registry entry.
    if style in ("from", "star"):
        body = body.replace("sys.modules['pkg.sub'] = module\n", "").replace("sys.modules.pop('pkg.sub')\n", "")
    files = {"pkg/__init__.py": "", "pkg/sub.py": "VALUE = 'source'\n",
             "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files)
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and "'pkg.sub'" in answer.reason, answer


@pytest.mark.parametrize("outside_afterwards", [False, True])
def test_nested_pytest_cannot_finish_the_outer_origin_history(tmp_path, outside_afterwards):
    body = (
        "import os\nfrom pathlib import Path\nimport pytest\nimport sys\n"
        "inner = Path('inner')\ninner.mkdir()\n"
        "(inner / 'test_inner.py').write_text('def test_inner():\\n    pass\\n')\n"
        "plugin = next(m for n, m in tuple(sys.modules.items()) if n.startswith('_redrabbit_import_check_'))\n"
        "assert pytest.main(['-q', '-p', 'no:cacheprovider', '--rootdir=' + str(inner.resolve()), '--confcutdir=' + str(inner.resolve()), str(inner)], plugins=[plugin]) == 0\n"
    )
    if outside_afterwards:
        body += (
            "sys.path.insert(0, 'build/lib')\nimport src_pkg\n"
            "assert src_pkg.add(1, 2) == 3\n"
            "sys.path.remove('build/lib')\nsys.modules.pop('src_pkg')\nimport src_pkg\n"
        )
    files = {**PROJECT, "build/lib/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
             "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files, "plain")
    assert answer.exit_code == 0, answer
    assert answer.verdict == ("DID_NOT_RUN" if outside_afterwards else "ESCAPED"), answer


@pytest.mark.parametrize("api", ["statement", "import_module", "importlib-dunder"])
def test_injected_module_is_observed_when_imported_without_a_finder(tmp_path, api):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "VALUE = 'outside'\n"})
    imported = {
        "statement": "import src_pkg",
        "import_module": "src_pkg = importlib.import_module('src_pkg')",
        "importlib-dunder": "src_pkg = importlib.__import__('src_pkg')",
    }[api]
    body = (
        "import importlib\nimport sys\nimport types\n"
        "module = types.ModuleType('src_pkg')\n"
        f"module.__file__ = {str(shadow / 'src_pkg' / '__init__.py')!r}\n"
        "module.VALUE = 'outside'\n"
        "sys.modules['src_pkg'] = module\n" + imported + "\n"
        "assert src_pkg.VALUE == 'outside'\n"
        "sys.modules.pop('src_pkg')\nimport src_pkg\n"
    )
    files = {**PROJECT, "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files)
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


def test_a_forged_file_does_not_hide_an_injected_modules_spec(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "VALUE = 'outside'\n"})
    body = (
        "import importlib.util\nimport os\nimport sys\nimport types\n"
        "module = types.ModuleType('src_pkg')\n"
        "module.__file__ = os.path.join(os.getcwd(), 'src', 'src_pkg', '__init__.py')\n"
        f"module.__spec__ = importlib.util.spec_from_file_location('src_pkg', {str(shadow / 'src_pkg' / '__init__.py')!r})\n"
        "module.VALUE = 'outside'\nsys.modules['src_pkg'] = module\n"
        "import src_pkg\nassert src_pkg.VALUE == 'outside'\n"
    )
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")})
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


@pytest.mark.parametrize("outside", [True, False])
def test_namespace_search_locations_are_remembered_after_reimport(tmp_path, outside):
    shadow = tmp_path / "shadow" if outside else tmp_path / "wt" / "extra"
    write_tree(shadow, {"ns_pkg/piece.py": "VALUE = 'namespace portion'\n"})
    body = (
        "import os\nimport sys\n"
        "source = os.path.join(os.getcwd(), 'src')\nsys.path.remove(source)\n"
        f"sys.path.insert(0, {str(shadow)!r})\n"
        "import ns_pkg\nassert ns_pkg.__spec__.origin is None\n"
        f"assert {str(shadow / 'ns_pkg')!r} in ns_pkg.__path__\n"
        f"sys.path.remove({str(shadow)!r})\n"
        "sys.path.insert(0, source)\n"
        "sys.modules.pop('ns_pkg')\nimport ns_pkg\n"
    )
    files = {"src/ns_pkg.py": "VALUE = 'source'\n",
             "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files)
    assert answer.exit_code == 0, answer
    if outside:
        assert answer.verdict == "DID_NOT_RUN" and "'ns_pkg'" in answer.reason, answer
        assert str(shadow) in answer.reason
    else:
        assert answer.verdict == "ESCAPED", answer


def test_a_genuine_namespace_can_share_an_unheld_dependency_portion(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"ns/other.py": "VALUE = 'dependency'\n"})
    body = (
        "import sys\n"
        f"sys.path.insert(0, {str(shadow)!r})\n"
        "from ns import owned, other\n"
        "assert owned.VALUE == 'source' and other.VALUE == 'dependency'\n"
    )
    files = {"src/ns/owned.py": "VALUE = 'source'\n",
             "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files)
    assert answer.verdict == "ESCAPED" and answer.exit_code == 0, answer


def test_a_lazy_loader_stays_lazy_when_import_module_loads_a_module(tmp_path):
    body = (
        "import importlib.util\nimport os\nimport sys\n"
        "spec = importlib.util.spec_from_file_location('lazy_mod', os.path.join(os.getcwd(), 'src', 'lazy_mod.py'))\n"
        "spec.loader = importlib.util.LazyLoader(spec.loader)\n"
        "class Finder:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'lazy_mod':\n            return spec\n"
        "finder = Finder()\nsys.meta_path.insert(1, finder)\n"
        "module = importlib.import_module('lazy_mod')\n"
        "assert sys.modules['lazy_mod'] is module\nsys.meta_path.remove(finder)\n"
    )
    files = {"src/lazy_mod.py": "raise AssertionError('the lazy body must not execute')\n",
             "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")}
    answer = checked_run(tmp_path, files)
    assert answer.verdict == "ESCAPED" and answer.exit_code == 0, answer


def test_a_blocked_audit_observer_fails_closed(tmp_path, monkeypatch):
    hook = write_tree(tmp_path / "hook", {"sitecustomize.py": """\
        import sys

        def veto(event, args):
            if event == 'sys.addaudithook':
                raise RuntimeError('audit registration disabled')

        sys.addaudithook(veto)
    """})
    monkeypatch.setenv("PYTHONPATH", str(hook) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    files = {**PROJECT, "tests/test_add.py": "def test_add():\n    pass\n"}
    answer = checked_run(tmp_path, files, "plain")
    assert answer.verdict == "DID_NOT_RUN" and "audit" in answer.reason, answer


def test_a_loader_cannot_hide_its_outside_file_with_a_source_spec(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "def add(a, b):\n    return a + b\n"})
    body = f"""\
import importlib.abc
import importlib.util
import os
import sys

class Loader(importlib.abc.Loader):
    def create_module(self, spec):
        return None

    def exec_module(self, module):
        module.__file__ = {str(shadow / 'src_pkg' / '__init__.py')!r}
        exec(compile(open(module.__file__, encoding='utf-8').read(), module.__file__, 'exec'), module.__dict__)

class Finder:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'src_pkg':
            return importlib.util.spec_from_file_location(fullname, os.path.join(os.getcwd(), 'src', 'src_pkg', '__init__.py'), loader=Loader())

def test_add():
    finder = Finder()
    sys.meta_path.insert(1, finder)
    import src_pkg
    assert src_pkg.add(1, 2) == 3
    src_pkg.__file__ = os.path.join(os.getcwd(), 'src', 'src_pkg', '__init__.py')
    sys.meta_path.remove(finder)
    sys.modules.pop('src_pkg')
    import src_pkg
"""
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": body})
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


def test_a_file_loader_cannot_forge_both_file_and_spec_origin(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "def add(a, b):\n    return a + b\n"})
    body = f"""\
import importlib.machinery
import importlib.util
import os
import sys

class Finder:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'src_pkg':
            loader = importlib.machinery.SourceFileLoader(fullname, {str(shadow / 'src_pkg' / '__init__.py')!r})
            return importlib.util.spec_from_file_location(fullname, os.path.join(os.getcwd(), 'src', 'src_pkg', '__init__.py'), loader=loader)

def test_add():
    finder = Finder()
    sys.meta_path.insert(1, finder)
    import src_pkg
    assert src_pkg.add(1, 2) == 3
    sys.meta_path.remove(finder)
    sys.modules.pop('src_pkg')
    import src_pkg
"""
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": body})
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


def test_namespace_metadata_cannot_erase_a_concrete_origin(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "VALUE = 'outside'\n"})
    origin = str(shadow / "src_pkg" / "__init__.py")
    body = (
        "import importlib.machinery\nimport sys\nimport types\n"
        "module = types.ModuleType('src_pkg')\n"
        f"module.__file__ = {origin!r}\n"
        f"module.__spec__ = importlib.machinery.ModuleSpec('src_pkg', None, origin={origin!r}, is_package=True)\n"
        f"module.__spec__.submodule_search_locations = [{origin!r}]\n"
        "module.VALUE = 'outside'\nsys.modules['src_pkg'] = module\n"
        "import src_pkg\nassert src_pkg.VALUE == 'outside'\n"
        "sys.modules.pop('src_pkg')\nimport src_pkg\n"
    )
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")})
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


def test_rebinding_a_shared_path_helper_cannot_launder_an_origin(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "VALUE = 'outside'\n"})
    body = (
        "import os\nimport sys\nimport types\n"
        "module = types.ModuleType('src_pkg')\n"
        f"module.__file__ = {str(shadow / 'src_pkg' / '__init__.py')!r}\n"
        "module.VALUE = 'outside'\nsys.modules['src_pkg'] = module\n"
        "original = os.path.realpath\n"
        "source = os.path.join(os.getcwd(), 'src', 'src_pkg', '__init__.py')\n"
        "os.path.realpath = lambda path: source\n"
        "import src_pkg\nassert src_pkg.VALUE == 'outside'\n"
        "os.path.realpath = original\nsys.modules.pop('src_pkg')\nimport src_pkg\n"
    )
    answer = checked_run(tmp_path, {**PROJECT, "tests/test_add.py": "def test_add():\n" + textwrap.indent(body, "    ")})
    assert answer.exit_code == 0, answer
    assert answer.verdict == "DID_NOT_RUN" and str(shadow) in answer.reason, answer


def test_a_reexported_stdlib_module_is_not_an_import_of_a_held_submodule(tmp_path):
    files = {
        "pkg/__init__.py": "import types\nfrom . import types\nVALUE = 'source'\n",
        "pkg/types.py": "VALUE = 'unused submodule'\n",
        "tests/test_add.py": "def test_add():\n    import pkg\n    assert pkg.VALUE == 'source'\n",
    }
    answer = checked_run(tmp_path, files)
    assert answer.verdict == "ESCAPED", answer.reason
