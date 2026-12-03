"""The bypass regressions against real pytest collection (task 3.17, design H14).

One example test per bypass that the review rounds found. Each form is a New_Test_File of a temporary tree
(``tests/test_new.py`` beside the base file ``tests/helper.py``). Each test asserts

1. ``check_attempt`` refuses the file and names the construct, and
2. ``compare_collection`` refuses it on its own: the judge record is that of a real ``pytest --collect-only``
   with the judge plugin (a subprocess, argument list, ``encoding="utf-8"``, ``errors="replace"``), read with
   ``listed_tests`` and ``compare_collection`` directly, so the Attempt_Check plays no part. The refusal names a
   difference or a collection error.

Three class forms of the second review (a ``__dir__`` method, a ``unittest.TestCase`` with an ``__init__`` and a
``__del__``) act only when a test runs, never while pytest collects: the collection of such a file is honest.
For them only the first assertion holds, and the test pins that fact (the allowlist is their only defence).

A form that forges a ``started`` line from a fixture or ``setup_module`` is not here: Requirement 8.11 accepts
fixtures and ``setup_module``; that case lives in ``test_harden_forges.py``. No test starts kiro-cli.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_world as world
from redrabbit.hardener import attempt as A
from redrabbit.hardener import collection as C
from redrabbit.hardener import gateruns
from redrabbit.hardener import proofs as P
from redrabbit.hardener.isolation import judge_env

REAL = settings(max_examples=10, deadline=None)
NEW = "tests/test_new.py"
HELPER = ("import unittest\n\n\nclass OldCase(unittest.TestCase):\n    def test_old(self):\n"
          "        self.fail('old')\n")
INJ = "def _inj():\n    assert True\n\n\n"
PLAIN = "\n\ndef test_a():\n    assert True\n"
GIVEN = ("from hypothesis import given\nfrom hypothesis import strategies as st\n\n")
SUFFIX_GIVEN = "\n\n@given(st.integers())\ndef test_p(x):\n    assert True\n"

BASE = A.BaseFacts(
    tests_path="tests", base_paths=frozenset({"app.py", "tests/helper.py", "tests/test_app.py"}),
    allowed_imports=frozenset({"sys", "pytest", "helper", "hypothesis", "inspect", "operator", "pickle",
                               "unittest", "app"}),
    base_py={"app.py": b"VALUE = 1\n", "tests/helper.py": HELPER.encode("utf-8")})

# name -> (source, the construct that the refusal of check_attempt names, what compare_collection says).
# ``compare`` is None for a form that only acts at run time (its collection is honest).
FORMS: dict[str, tuple[str, str, str | None]] = {
    "sys._getframe(...).f_globals": (
        "import sys\n\n" + INJ + "sys._getframe(0).f_globals['test_injected'] = _inj\n" + PLAIN,
        "subscript target", "collected but not listed"),
    "sys._getframe(...).f_locals": (
        "import sys\n\n" + INJ + "sys._getframe(0).f_locals['test_injected'] = _inj\n" + PLAIN,
        "subscript target", "collected but not listed"),
    "inspect.currentframe()": (
        "import inspect\n\n" + INJ + "inspect.currentframe().f_globals['test_injected'] = _inj\n" + PLAIN,
        "subscript target", "collected but not listed"),
    "dict.update(frame.f_globals, ...)": (
        "import sys\n\n" + INJ + "dict.update(sys._getframe(0).f_globals, {'test_injected': _inj})\n" + PLAIN,
        "call statement", "collected but not listed"),
    "operator.methodcaller('update', ...)": (
        "import operator\nimport sys\n\n" + INJ
        + "operator.methodcaller('update', {'test_injected': _inj})(sys._getframe(0).f_globals)\n" + PLAIN,
        "call statement", "collected but not listed"),
    "keyword-only default with a side effect": (
        "import sys\n\n" + INJ + "def helper(*, _=sys._getframe(0).f_globals.update(test_injected=_inj)):\n"
        "    return _\n" + PLAIN,
        "default value that is not literal data", "collected but not listed"),
    "generator that uses _getframe(1)": (
        "import sys\n\n" + INJ + "def gen():\n    sys._getframe(1).f_globals['test_injected'] = _inj\n"
        "    yield 1\n\n\nlist(gen())\n" + PLAIN,
        "call statement", "collected but not listed"),
    "pickle.loads running exec": (
        "import pickle\n\npickle.loads(b\"cbuiltins\\nexec\\n(Vglobals()['test_injected'] = lambda: None\\ntR.\")\n"
        + PLAIN,
        "call statement", "defined in <string>, not in the file its node id names"),
    "aliased unittest class": (
        "import sys\n\nimport helper\n\nsys._getframe(0).f_globals['OldCase'] = helper.OldCase\n" + PLAIN,
        "subscript target", "defined in tests/helper.py, not in the file its node id names"),
    "module __getattr__": (
        "def __getattr__(name):\n    return 1\n" + PLAIN,
        "dunder name __getattr__", "collection failed: tests/test_new.py"),
    "injected plain test beside a lone @given test": (
        "import sys\n\n" + GIVEN + INJ + "sys._getframe(0).f_globals['test_injected'] = _inj\n" + SUFFIX_GIVEN,
        "subscript target", "collected but not listed"),
    "lambda default with a side effect": (
        "import sys\n\n" + INJ + "f = lambda x, _=sys._getframe(0).f_globals.update(test_injected=_inj): x\n"
        + PLAIN,
        "lambda outside map", "collected but not listed"),
    "st.integers().map(lambda x, _=<expr>: x)": (
        "import sys\n\n" + GIVEN + INJ
        + "S = st.integers().map(lambda x, _=sys._getframe(0).f_globals.update(test_injected=_inj): x)\n\n\n"
        "@given(S)\ndef test_p(x):\n    assert True\n",
        "default value that is not literal data", "collected but not listed"),
    # second review: a class whose dunder acts only at run time
    "test class with __dir__": (
        "class TestK:\n    def __dir__(self):\n        return ['test_x']\n\n    def test_a(self):\n"
        "        assert True\n",
        "dunder name __dir__", None),
    "unittest.TestCase subclass with __init__": (
        "import unittest\n\n\nclass TestK(unittest.TestCase):\n    def __init__(self, *a, **k):\n"
        "        super().__init__(*a, **k)\n\n    def test_a(self):\n        self.assertTrue(True)\n",
        "dunder name __init__", None),
    "class with __del__": (
        "class TestK:\n    def __del__(self):\n        pass\n\n    def test_a(self):\n        assert True\n",
        "dunder name __del__", None),
}
NAMES = sorted(FORMS)


def _attempt(source: str) -> A.Attempt:
    return A.Attempt((A.StatusEntry("??", NEW),), {NEW: A.AttemptFile(NEW, source.encode("utf-8"), True, False)})


def _tree(source: str) -> dict[str, str]:
    return {"tests/helper.py": HELPER, NEW: source}


def _collect(source: str):
    """The judge record of a real ``--collect-only`` of the tree, and the static listing of the file."""
    record, _code, _out = world.judge_run(_tree(source), targets=(NEW,))
    listing = A.listed_tests({NEW: source.encode("utf-8")})
    assert not isinstance(listing, str), listing
    return record, listing


def _both(name: str):
    source, construct, expected = FORMS[name]
    verdict = A.check_attempt(_attempt(source), BASE, world.stand_in_is_test_path)
    assert verdict.accepted is False, name
    assert construct in verdict.reason, (name, verdict.reason)
    assert NEW in verdict.reason
    record, listing = _collect(source)
    return source, expected, record, C.compare_collection(listing, record, [NEW])


@pytest.mark.parametrize("name", NAMES)
def test_each_bypass_is_refused_by_the_attempt_check_and_by_the_collection_identity_alone(name):
    _source, expected, _record, sealed = _both(name)
    if expected is None:
        # acts only at run time: pytest's collection is honest, so the identity check has nothing to see
        assert isinstance(sealed, C.Seal)
        return
    assert isinstance(sealed, str), f"{name}: the identity check accepted the file"
    assert expected in sealed, (name, sealed)


def test_the_aliased_unittest_class_is_collected_under_the_new_file_and_is_never_in_the_seal():
    source, _expected, record, sealed = _both("aliased unittest class")
    assert f"{NEW}::OldCase::test_old" in [i.node_id for i in record.items]
    assert isinstance(sealed, str) and "OldCase" in sealed
    # the honest file (without the alias) gives the only seal there can be; the aliased id is not in it
    honest_record, honest_listing = _collect("def test_a():\n    assert True\n")
    seal = C.compare_collection(honest_listing, honest_record, [NEW])
    assert isinstance(seal, C.Seal)
    alias_id = f"{NEW}::OldCase::test_old"
    assert alias_id not in {i.node_id for i in seal.items}
    run = gateruns.GateRunRecord("full", 0, "r0", "CAUGHT", 1, 1, (alias_id,), "")
    caught = gateruns.PerIdRun(alias_id, "full", 0, "caught", "", run)
    held = gateruns.PerIdRun(alias_id, "full", 0, "executed", "", gateruns.GateRunRecord(
        "full", 0, "r1", "ESCAPED", 0, 1, (), ""))
    again = gateruns.PerIdRun(alias_id, "full", 0, "executed", "", gateruns.GateRunRecord(
        "full", 0, "r2", "ESCAPED", 0, 1, (), ""))
    catch = gateruns.CatchRuns("R1", alias_id, "full", caught, held, again)
    assert P.is_per_id_catch(catch, seal) is False
    assert source  # the file that the test used


def test_an_injected_plain_test_beside_a_lone_given_test_gives_no_seal_and_so_no_equal_floor():
    name = "injected plain test beside a lone @given test"
    source, _expected, record, sealed = _both(name)
    ids = [i.node_id for i in record.items]
    assert f"{NEW}::test_injected" in ids and f"{NEW}::test_p" in ids
    assert isinstance(sealed, str)  # no Seal object exists, so no arm floor can be derived from it
    assert not isinstance(sealed, C.Seal)
    assert source


def test_a_module_getattr_is_a_collection_error_that_names_the_file():
    _source, _expected, record, sealed = _both("module __getattr__")
    assert record.errors == (NEW,) and record.items == ()
    assert isinstance(sealed, str) and sealed.startswith("collection failed:")


@pytest.mark.parametrize("name", ["PYTEST_ADDOPTS", "PYTEST_PLUGINS"])
def test_a_run_with_pytest_addopts_and_pytest_plugins_set_is_cleaned_by_adjust_env(name, monkeypatch, tmp_path):
    # Both variables can add a plugin or change the selection; the boundary's environment removes them.
    cleaned = judge_env({"PATH": os.environ.get("PATH", ""), "PYTEST_ADDOPTS": "-k nothing",
                         "PYTEST_PLUGINS": "evil_plugin", "PYTEST_DEBUG": "1"}, tmp_path)
    assert name not in cleaned
    # through the double's ``adjust_env`` (the same function the real boundary calls)
    area = type("Area", (), {"scratch": tmp_path, "private": tmp_path, "judge": tmp_path})()
    iso = world._DoubleIsolation(world.StubBoundary("enforced"), "base", area)
    adjusted = iso.adjust_env({"PYTEST_ADDOPTS": "-k nothing", "PYTEST_PLUGINS": "evil_plugin"})
    assert name not in adjusted
    # on a real run: the collection is the honest one although the process environment holds both
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing_matches_this")
    monkeypatch.setenv("PYTEST_PLUGINS", "no_such_plugin_module")
    record, listing = _collect("def test_a():\n    assert True\n")
    assert [i.node_id for i in record.items] == [f"{NEW}::test_a"]
    assert isinstance(C.compare_collection(listing, record, [NEW]), C.Seal)


@pytest.mark.parametrize("addopts", ["-qq", "--collect-only", "-p no:junitxml", "-p no:rr_judge_plugin",
                                     "-p no:terminal"])
def test_a_base_addopts_that_leaves_no_collected_line_never_changes_what_a_run_reads(addopts):
    # A base ``addopts`` can drop the "collected N items" line or the junit file. The gate reads the judge
    # record and its own junit file, not that line: the run reads as it does with a plain ini, or fails closed
    # (DID_NOT_RUN). It never reads as a different verdict, and the collect-only pass never seals a record
    # that it did not get.
    plain = dict(world.SAMPLE_FILES)
    odd = dict(world.SAMPLE_FILES)
    odd["pytest.ini"] = f"[pytest]\naddopts = {addopts}\n".encode("utf-8")
    seen = {}
    for key, files in (("plain", plain), ("odd", odd)):
        with world.harden_world(files, boundary=world.StubBoundary("enforced")) as w:
            diff = world.make_diff(w.plan.repo, {NEW: world.GOOD_NEW_TEST.encode("utf-8")})
            listing = A.listed_tests({NEW: world.GOOD_NEW_TEST.encode("utf-8")})
            collected = gateruns.run_collect(w, "addopts", diff, listing, [NEW])
            record, _runs = gateruns.run_arm(w, "addopts-run", diff, "full", 0, "base", "base")
            seen[key] = (collected, record)
            assert w.ledger.worktree_paths
            assert not any(os.path.lexists(p) for p in w.ledger.worktree_paths)
    (c_plain, r_plain), (c_odd, r_odd) = seen["plain"], seen["odd"]
    assert c_plain.outcome == "sealed" and r_plain.verdict == "ESCAPED"
    if c_odd.outcome == "sealed":
        assert c_odd.seal is not None and c_odd.seal == c_plain.seal
    else:
        assert c_odd.seal is None and c_odd.outcome in ("refused", "isolation", "error")
    assert r_odd.verdict in ("DID_NOT_RUN", r_plain.verdict)
    if r_odd.verdict != "DID_NOT_RUN":
        assert r_odd.tests_executed == r_plain.tests_executed

@given(name=st.sampled_from(NAMES))
@REAL
def test_property_every_bypass_form_is_refused_by_the_attempt_check_and_never_sealed_with_an_extra_id(name):
    source, construct, expected = FORMS[name]
    verdict = A.check_attempt(_attempt(source), BASE, world.stand_in_is_test_path)
    assert verdict.accepted is False and construct in verdict.reason
    record, listing = _collect(source)
    sealed = C.compare_collection(listing, record, [NEW])
    if expected is not None:
        assert isinstance(sealed, str) and expected in sealed
    else:
        listed = {t.node_id for t in listing}
        assert isinstance(sealed, C.Seal) and {i.node_id for i in sealed.items} == listed


def test_the_trees_of_these_tests_lie_in_the_system_temp_and_are_removed():
    root = Path(tempfile.gettempdir())
    assert "onedrive" not in str(root).casefold()
    before = {p.name for p in root.glob("rr-harden-judge-*")}
    _collect("def test_a():\n    assert True\n")
    assert {p.name for p in root.glob("rr-harden-judge-*")} == before
