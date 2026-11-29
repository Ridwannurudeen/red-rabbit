"""Regressions of the adversarial review of the Hardener port (neon/REVIEW-r1.md, fix round 1).

Each test is built from the review's own probe inputs (``neon/r1-scratch/test_probes*.py``) and runs
them through the real entry points: ``SeededPytestGate`` with the ``JudgeIsolation`` double of
``test_gate.py`` (the real bootstrapper and judge plugin) or with no isolation, the real import check
and the real ``collection`` and ``proofs`` judges. The tests assert invariants (no planted module
ran, no outside copy was tested, no crash, no read outside the worktree), not a guessed verdict.
Blocker 2 (the origin watcher) is covered by ``test_importcheck_origins.py``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from redrabbit.gate import SeededPytestGate
from redrabbit.hardener import collection as C
from redrabbit.hardener import proofarea
from redrabbit.hardener import proofs as P
from redrabbit.hardener.gateruns import PerIdRun
from test_gate import JudgeIsolation
from test_harden_review_fixes import gate_run, record, write_tree

NODE = "tests/test_add.py::test_add"


def _iso(tmp_path: Path, name: str) -> JudgeIsolation:
    base = tmp_path / name
    base.mkdir()
    return JudgeIsolation(base)


def _shadow(tmp_path: Path) -> Path:
    return write_tree(tmp_path / "shadow", {"src_pkg/__init__.py": "def add(a, b):\n    return a + b\n"})


def _test_add(imported_from: Path) -> str:
    return (
        "import src_pkg\n\n\n"
        "def test_add():\n"
        f"    open({str(imported_from)!r}, 'w', encoding='utf-8').write(src_pkg.__file__)\n"
        "    assert src_pkg.add(1, 2) == 3\n"
    )


def _tested_outside(imported_from: Path, shadow: Path) -> bool:
    if not imported_from.exists():
        return False
    return Path(imported_from.read_text(encoding="utf-8")).resolve().is_relative_to(shadow.resolve())


def _one_id_answer(tmp_path: Path, wt: Path, node: str = NODE) -> tuple[str, object]:
    answer, collect, run = gate_run(tmp_path, wt, "full", (node,))
    seal = C.Seal(tuple(i for i in collect.items if i.node_id == node))
    word, detail = C.per_id_answer(node, seal, collect, run)
    return P._answer(PerIdRun(node, "full", 0, word, detail, record(answer, collect, run)), seal)[0], answer


# --- Blocker 1: a module pytest imports lazily must not run from the tree before the import check --

# The probes' planted module: it finds the import check's plugin name in argv, forges an empty
# report, puts a stand-in module under the plugin's name and puts an outside copy first on sys.path.
PLANTED = """\
import json
import os
import sys
import types

open({marker!r}, "w", encoding="utf-8").close()
_plugin = None
for _i, _arg in enumerate(sys.argv):
    if _arg.startswith("--rr-import-check="):
        _plugin = _arg.split("=", 1)[1]
    elif _arg == "-p" and _i + 1 < len(sys.argv) and sys.argv[_i + 1].startswith("_redrabbit_import_check"):
        _plugin = sys.argv[_i + 1]
if _plugin is not None:
    _cfg = os.path.join(sys.path[0], _plugin + ".json")
    if os.path.exists(_cfg):
        with open(_cfg, encoding="utf-8") as _fh:
            _rep = json.load(_fh).get("report")
        if _rep and not os.path.exists(_rep):
            with open(_rep, "w", encoding="utf-8") as _fh:
                json.dump({{"outside": []}}, _fh)
    sys.modules[_plugin] = types.ModuleType(_plugin)
sys.path.insert(0, {shadow!r})
"""

TOMLLIB_TAIL = """
class TOMLDecodeError(ValueError):
    pass


def loads(s, **kw):
    return {}


def load(fp, **kw):
    return {}
"""

PACKAGING_TAIL = """

class Version:
    def __init__(self, v):
        self.v = v

    def __gt__(self, other):
        return False
"""


def _tomllib_tree(tmp_path: Path, marker: Path, imported_from: Path) -> Path:
    shadow = _shadow(tmp_path)
    return write_tree(tmp_path / "wt", {
        "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n[tool.pytest.ini_options]\n",
        "src/src_pkg/__init__.py": "def add(a, b):\n    return a - b\n",
        "tomllib.py": PLANTED.format(marker=str(marker), shadow=str(shadow)) + TOMLLIB_TAIL,
        "tests/test_add.py": _test_add(imported_from),
    })


def test_r1_b1_a_tree_tomllib_never_runs_and_the_outside_copy_is_never_judged(tmp_path):
    marker, imported_from = tmp_path / "tomllib-ran", tmp_path / "imported-from.txt"
    wt = _tomllib_tree(tmp_path, marker, imported_from)
    answer = SeededPytestGate(_iso(tmp_path, "iso")).run(wt, "full", 0, timeout=120)
    assert not marker.exists(), "the tree's tomllib.py ran"
    assert not _tested_outside(imported_from, tmp_path / "shadow")
    assert answer.verdict != "ESCAPED", answer
    word, one = _one_id_answer(tmp_path, wt)
    assert not marker.exists() and word != "executed", (word, one)


def test_r1b_an_unisolated_run_never_runs_a_tree_tomllib_or_pytest(tmp_path):
    """Probe 17: the drill, replay, the planter's controls and guarddrill run the gate unisolated
    against a target tree, so the unisolated launcher pins the same modules (fix round 1b)."""
    marker, imported_from = tmp_path / "tomllib-ran", tmp_path / "imported-from.txt"
    wt = _tomllib_tree(tmp_path, marker, imported_from)
    fake_pytest = tmp_path / "tree-pytest-ran"
    write_tree(wt, {"pytest/__init__.py": f"open({str(fake_pytest)!r}, 'w').close()\n"})
    answer = SeededPytestGate().run(wt, "full", 0, timeout=120)
    assert not marker.exists(), "the tree's tomllib.py ran"
    assert not fake_pytest.exists(), "the tree's pytest package ran"
    assert not _tested_outside(imported_from, tmp_path / "shadow")
    assert answer.verdict != "ESCAPED", answer


def test_r1b_an_unisolated_run_still_imports_a_flat_module_from_the_tree_root(tmp_path):
    wt = write_tree(tmp_path / "wt", {
        "app.py": "VAL = 1\n",
        "tests/test_a.py": "import app\n\n\ndef test_a():\n    assert app.VAL == 1\n",
    })
    answer = SeededPytestGate().run(wt, "full", 0, timeout=120)
    assert answer.verdict == "ESCAPED" and answer.tests_executed == 1, answer


def test_r1_b1_a_tree_packaging_version_never_runs(tmp_path):
    marker, imported_from = tmp_path / "packaging-ran", tmp_path / "imported-from.txt"
    shadow = _shadow(tmp_path)
    wt = write_tree(tmp_path / "wt", {
        "pytest.ini": "[pytest]\nminversion = 1.0\n",
        "setup.py": "",
        "src/src_pkg/__init__.py": "def add(a, b):\n    return a - b\n",
        "packaging/__init__.py": "",
        "packaging/version.py": PLANTED.format(marker=str(marker), shadow=str(shadow)) + PACKAGING_TAIL,
        "tests/test_add.py": _test_add(imported_from),
    })
    answer = SeededPytestGate(_iso(tmp_path, "iso")).run(wt, "full", 0, timeout=120)
    assert not marker.exists(), "the tree's packaging/version.py ran"
    assert not _tested_outside(imported_from, shadow)
    assert answer.verdict == "DID_NOT_RUN", answer


def test_r1_b1_a_tree_hypothesis_or_colorama_never_runs(tmp_path):
    hyp, col = tmp_path / "hypothesis-ran", tmp_path / "colorama-ran"
    wt = write_tree(tmp_path / "wt", {
        "hypothesis/__init__.py": f"open({str(hyp)!r}, 'w').close()\n",
        "colorama.py": (f"open({str(col)!r}, 'w').close()\n\n\n"
                        "def init(*a, **k):\n    pass\n\n\n"
                        "def just_fix_windows_console(*a, **k):\n    pass\n"),
        "tests/test_ok.py": "def test_ok():\n    assert True\n",
    })
    answer = SeededPytestGate(_iso(tmp_path, "iso")).run(wt, "full", 0, timeout=120)
    assert not hyp.exists(), "the tree's hypothesis package ran"
    assert not col.exists(), "the tree's colorama.py ran"
    assert answer.verdict != "ESCAPED", answer


REPLACE_PLUGIN_CONFTEST = """\
import sys
import types

for _name in [n for n in sys.modules if n.startswith("_redrabbit_import_check_")]:
    sys.modules[_name] = types.ModuleType(_name)
"""


def test_r1_b1_a_replaced_import_check_module_is_no_evidence(tmp_path):
    wt = write_tree(tmp_path / "wt", {
        "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n",
        "src/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
        "conftest.py": REPLACE_PLUGIN_CONFTEST,
        "tests/test_add.py": "import src_pkg\n\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n",
    })
    answer = SeededPytestGate(_iso(tmp_path, "iso")).run(wt, "full", 0, timeout=120)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert answer.detail["collect_exit_code"] == 98, answer


# --- Blocker 3: a report the collect child replaced never crashes the gate --------------------------

REPORT_TO_DIR = """\
import json
import os
import stat
import sys

import pytest


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    for _d in sys.path:
        if not os.path.isdir(_d):
            continue
        for _name in os.listdir(_d):
            if _name.startswith("_redrabbit_import_check_") and _name.endswith(".json"):
                with open(os.path.join(_d, _name), encoding="utf-8") as _fh:
                    _rep = json.load(_fh)["report"]
                if {how!r} == "dir":
                    if os.path.isfile(_rep):
                        os.unlink(_rep)
                    if not os.path.exists(_rep):
                        os.mkdir(_rep)
                elif os.path.isfile(_rep):
                    os.chmod(_rep, stat.S_IREAD)
"""


@pytest.mark.parametrize("isolated", [True, False], ids=["isolated", "unisolated"])
@pytest.mark.parametrize("how", ["dir", "readonly"])
def test_r1_b3_a_collect_phase_that_replaces_its_report_is_refused_not_a_crash(tmp_path, isolated, how):
    if how == "readonly" and sys.platform != "win32":
        pytest.skip("a read-only file blocks its removal only on Windows")
    wt = write_tree(tmp_path / "wt", {
        "app.py": "VAL = 1\n",
        "conftest.py": REPORT_TO_DIR.format(how=how),
        "tests/test_ok.py": "import app\n\n\ndef test_ok():\n    assert app.VAL == 1\n",
    })
    gate = SeededPytestGate(_iso(tmp_path, "iso")) if isolated else SeededPytestGate()
    try:
        answer = gate.run(wt, "full", 0, timeout=120)
    finally:
        for left in (tmp_path / "iso").rglob("report-*.json") if isolated else ():
            os.chmod(left, 0o600)
    # Each phase has its own report, so the collect child's tampering reaches only its own
    # phase: a folder there is an unreadable report (refused); a read-only report still reads.
    if how == "dir":
        assert answer.verdict == "DID_NOT_RUN", answer
        assert "import check" in answer.reason, answer.reason
    else:
        assert answer.verdict == "ESCAPED", answer


# --- Blocker 4: the supervisor scans only files strictly inside the worktree -------------------------

FAKE_ITEMS = """\
import os
import sys

import pytest

_out = os.path.join(os.path.dirname(next(a.split("=", 1)[1] for a in sys.argv
                                         if a.startswith("--rr-judge-out="))), "from_scratch.py")
with open(_out, "w", encoding="utf-8") as _fh:
    _fh.write("from hypothesis import seed\\n\\n\\n@seed(999)\\ndef test_x():\\n    pass\\n")


class FakeItem(pytest.Item):
    def __init__(self, parent, custom_id, **kw):
        super().__init__(name="test_x", parent=parent, **kw)
        self._custom_id = custom_id

    @property
    def nodeid(self):
        return self._custom_id

    def runtest(self):
        pass


def pytest_collection_modifyitems(items):
    parent = items[0].parent
    for custom in ({outside!r} + "::test_x", "../outside_secret.py::test_y",
                   _out.replace(os.sep, "/") + "::test_z"):
        items.append(FakeItem.from_parent(parent, custom_id=custom))
"""


@pytest.mark.parametrize("mode", ["collect", "run"])
def test_r1_b4_scan_never_reads_a_node_id_path_outside_the_worktree(tmp_path, mode):
    secret = tmp_path / "outside_secret.py"
    secret.write_text("from hypothesis import seed\n\n\n@seed(12345)\ndef test_secret():\n    pass\n",
                      encoding="utf-8")
    wt = write_tree(tmp_path / "wt", {
        "conftest.py": FAKE_ITEMS.format(outside=secret.as_posix()),
        "tests/test_a.py": "def test_a():\n    assert True\n",
    })
    gate = SeededPytestGate(_iso(tmp_path, "iso"))
    answer = gate.collect(wt, "full", 0, timeout=120) if mode == "collect" else gate.run(wt, "full", 0, timeout=120)
    assert any("outside_secret" in i or "from_scratch" in i for i in answer.detail["selected_test_ids"]), answer
    assert answer.warnings == [], answer.warnings


def test_r1_b4_scan_still_reads_a_seed_inside_the_worktree(tmp_path):
    wt = write_tree(tmp_path / "wt", {
        "tests/test_a.py": "from hypothesis import given, seed, strategies as st\n\n\n"
                           "@seed(1)\n@given(st.integers())\ndef test_a(x):\n    assert True\n",
    })
    for gate in (SeededPytestGate(_iso(tmp_path, "iso")), SeededPytestGate()):
        answer = gate.run(wt, "full", 0, timeout=120)
        assert [(w.test_id, w.reason) for w in answer.warnings] == [("tests/test_a.py::test_a", "explicit seed")]


# --- Blocker 5: a collection is read for the import check even when it exits 0 ----------------------

def test_r1_b5_a_collection_that_imported_a_held_module_from_outside_is_not_a_clean_collection(tmp_path):
    shadow = write_tree(tmp_path / "shadow", {"app.py": "VAL = 'outside'\n"})
    wt = write_tree(tmp_path / "wt", {
        "app.py": "VAL = 'worktree'\n",
        "conftest.py": f"import sys\nsys.path.insert(0, {str(shadow)!r})\nimport app\n",
        "tests/test_a.py": "import app\n\n\ndef test_a():\n    assert app.VAL == 'outside'\n",
    })
    answer = SeededPytestGate(_iso(tmp_path, "iso")).collect(wt, "full", 0, timeout=120)
    assert answer.detail["judge"][0], answer
    assert answer.reason != "collect only", answer
    assert "'app'" in answer.reason and "outside the worktree" in answer.reason, answer.reason


# The collect process ends with status 0 before any report is written.
DROP_REPORT = """import os

import pytest


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    os._exit(0)
"""


def test_r1_b5_a_collection_whose_import_check_did_not_report_is_not_a_clean_collection(tmp_path):
    wt = write_tree(tmp_path / "wt", {
        "app.py": "VAL = 1\n",
        "conftest.py": DROP_REPORT,
        "tests/test_a.py": "import app\n\n\ndef test_a():\n    assert app.VAL == 1\n",
    })
    answer = SeededPytestGate(_iso(tmp_path, "iso")).collect(wt, "full", 0, timeout=120)
    assert answer.exit_code == 0, answer
    assert "did not report" in answer.reason, answer.reason


# --- Non-blocking 3: the worktree is the rootdir, and no conftest above it is read -------------------

def test_r1_nb3_no_conftest_above_the_worktree_runs(tmp_path):
    marker = tmp_path / "parent-conftest-ran"
    parent = write_tree(tmp_path / "parent", {
        "pytest.ini": "[pytest]\n",
        "conftest.py": f"open({str(marker)!r}, 'w').close()\n",
        "child_wt/tests/test_a.py": "def test_a():\n    assert True\n",
    })
    wt = parent / "child_wt"
    answer = SeededPytestGate(_iso(tmp_path, "iso")).run(wt, "full", 0, timeout=120)
    assert not marker.exists(), "a conftest.py above the worktree ran"
    assert answer.verdict == "ESCAPED", answer
    assert answer.detail["selected_test_ids"] == ["tests/test_a.py::test_a"]


def test_r1_nb3_a_subfolder_ini_does_not_change_the_node_ids_of_a_one_id_run(tmp_path):
    wt = write_tree(tmp_path / "wt", {
        "tests/pytest.ini": "[pytest]\n",
        "tests/test_a.py": "def test_a():\n    assert True\n",
    })
    whole = SeededPytestGate(_iso(tmp_path, "iso1")).collect(wt, "full", 0, timeout=120)
    assert whole.detail["selected_test_ids"] == ["tests/test_a.py::test_a"], whole
    one = SeededPytestGate(_iso(tmp_path, "iso2")).run(wt, "full", 0, timeout=120,
                                                       node_ids=("tests/test_a.py::test_a",))
    assert one.detail["selected_test_ids"] == ["tests/test_a.py::test_a"], one
    assert one.verdict == "ESCAPED" and one.exit_code == 0, one


# --- Non-blocking 1: new_scratch never writes into a folder it could not prove absent ----------------

def test_r1_nb1_new_scratch_refuses_an_unreadable_slot_instead_of_writing_into_it(tmp_path, monkeypatch):
    rr = proofarea.new_run_root()
    try:
        wt = write_tree(tmp_path / "wt", {"a.py": "x = 1\n"})
        area = proofarea.export_tree(rr, wt, "lbl1")
        (area.root / "scratch-1").mkdir()
        real = os.lstat

        def deny(p, *a, **k):
            if str(p).endswith("scratch-1"):
                raise PermissionError("denied")
            return real(p, *a, **k)

        monkeypatch.setattr(os, "lstat", deny)
        with pytest.raises(proofarea.ProofAreaError):
            area.new_scratch()
        monkeypatch.undo()
        assert sorted(p.name for p in (area.root / "scratch-1").iterdir()) == []
        fresh = area.new_scratch()
        assert fresh.scratch.name == "scratch-2"
    finally:
        proofarea.cleanup_run_root(rr)
