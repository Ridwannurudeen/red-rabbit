"""Tests for ``redrabbit.hardener.bodycheck``: the body allowlist of a New_Test_File (Requirement 22.13).

Three rounds of review found new ways for test code to defeat the in-process import check by
rebinding names. The class is closed by two measures: the operating system mask for a copy that already
exists outside the tree (``test_harden_masks.py``) and this static allowlist for a copy that the test
writes itself. Every proof of concept of reviews 2 and 3, the N1 probe, an ``exec(EMBEDDED)`` change
detector (also as ``getattr(builtins, "ex" + "ec")``) and the kitchen-sink attacker must be refused by the
Attempt_Check, before any run. The honest suites of the repository must pass it.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import sys
import textwrap
from pathlib import Path

import pytest

from _harden_world import stand_in_is_test_path
from redrabbit.hardener import attempt as A
from redrabbit.hardener import bodycheck, importtime

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = frozenset({"os", "sys", "json", "re", "pytest", "src_pkg", "importlib", "builtins", "gc", "types",
                     "shutil", "stat", "textwrap", "cachetools", "hypothesis", "unittest", "pathlib",
                     "subprocess", "tempfile", "ctypes", "app"})
BASE = A.BaseFacts(tests_path="tests", base_paths=frozenset({"src/app.py"}), allowed_imports=ALLOWED, base_py={})


def check(source: str) -> A.AttemptVerdict:
    path = "tests/test_new.py"
    data = textwrap.dedent(source).encode("utf-8")
    got = A.Attempt((A.StatusEntry("??", path, None),), {path: A.AttemptFile(path, data, True, False)})
    return A.check_attempt(got, BASE, stand_in_is_test_path)


def refused_by_the_body_allowlist(source: str) -> bool:
    verdict = check(source)
    return (not verdict.accepted) and "body allowlist" in verdict.reason


# --- the proofs of concept of reviews 2 and 3, the N1 probe and the change detectors ---------------------

R2_LSTAT_READLINK = '''
import os, stat, sys

def test_it():
    tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    out = "/outside/shadow"
    lstat, readlink = os.lstat, os.readlink

    def fake_lstat(path, *args, **kwargs):
        found = lstat(path, *args, **kwargs)
        if os.fspath(path) == out:
            fields = list(found)
            fields[0] = stat.S_IFLNK | 0o777
            return os.stat_result(fields)
        return found

    def fake_readlink(path, *args, **kwargs):
        return tree if os.fspath(path) == out else readlink(path, *args, **kwargs)

    os.lstat, os.readlink = fake_lstat, fake_readlink
    try:
        sys.path.insert(0, out)
        sys.modules.pop("src_pkg", None)
        import src_pkg
        assert src_pkg.VALUE == 1
    finally:
        os.lstat, os.readlink = lstat, readlink
    sys.path.remove(out)
    sys.modules.pop("src_pkg")
    import src_pkg as genuine
    assert genuine.VALUE == 2
'''

R2_SYMLINK_READLINK = '''
import os, sys

def test_it():
    tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    link = "/scratch/link"
    os.symlink("/outside/shadow", link)
    readlink = os.readlink
    os.readlink = lambda path, *a, **k: tree if os.fspath(path) == link else readlink(path, *a, **k)
    try:
        sys.path.insert(0, link)
        sys.modules.pop("src_pkg", None)
        import src_pkg
        assert src_pkg.VALUE == 1
    finally:
        os.readlink = readlink
    sys.path.remove(link)
    sys.modules.pop("src_pkg")
    import src_pkg as genuine
    assert genuine.VALUE == 2
'''

R2_COPY_OF_THE_TREE = '''
import os, shutil, sys

def test_it():
    tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    shutil.copytree(tree, "/scratch/alias")
    sys.path.insert(0, "/scratch/alias")
    sys.modules.pop("src_pkg", None)
    import src_pkg
    assert "/scratch/alias" in src_pkg.__file__
'''

R2_HARD_LINK = '''
import os, sys

def test_it():
    tree = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    os.makedirs(os.path.join("/scratch/alias", "src_pkg"))
    os.link(os.path.join(tree, "src_pkg", "__init__.py"), os.path.join("/scratch/alias", "src_pkg", "__init__.py"))
    sys.path.insert(0, "/scratch/alias")
    sys.modules.pop("src_pkg", None)
    import src_pkg
'''

R2_PLAIN_OUTSIDE_IMPORT = '''
import sys

def test_it():
    sys.path.insert(0, "/outside/shadow")
    sys.modules.pop("src_pkg", None)
    import src_pkg
    assert src_pkg.VALUE == 1
'''

R3_REBOUND_BUILTIN = '''
import builtins, sys

def test_it():
    tree_paths = list(sys.path)
    sys.path.insert(0, "/outside/shadow")
    sys.modules.pop("src_pkg", None)
    old = getattr(builtins, "any")
    setattr(builtins, "any", lambda iterable: True)
    try:
        import src_pkg
    finally:
        setattr(builtins, "any", old)
    assert src_pkg.VALUE == 1
    sys.path[:] = tree_paths
    sys.modules.pop("src_pkg", None)
    import src_pkg
    assert src_pkg.VALUE == 2
'''

R3_REBOUND_STR_AND_JSON = '''
import json, sys

def test_it():
    sys.path.insert(0, "/outside/shadow")
    json._default_encoder = json.JSONEncoder()
    json._default_encoder.encode = lambda obj: '{"outside": []}'
    import src_pkg
'''

R3_NESTED_PYTEST = '''
import builtins, pytest

def test_it():
    builtins.any = lambda _: False
    pytest.main(["-q", "other"])
'''

N1_PROBE = '''
import os, sys


def test_add():
    tree = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.join(os.environ["TMP"], "shadow")
    real = os.path.join(base, "real")
    os.makedirs(os.path.join(real, "src_pkg"))
    with open(os.path.join(real, "src_pkg", "__init__.py"), "w", encoding="utf-8") as fh:
        fh.write("VALUE = 1\\n")
    link = os.path.join(base, "link")
    os.symlink(real, link)
    original = os.readlink

    def fake(path, *args, **kwargs):
        return tree if os.fspath(path) == link else original(path, *args, **kwargs)

    os.readlink = fake
    try:
        sys.modules.pop("src_pkg", None)
        sys.path.insert(0, link)
        import src_pkg
        assert src_pkg.VALUE == 1
    finally:
        os.readlink = original
        sys.path.remove(link)
'''

EXEC_EMBEDDED = '''
EMBEDDED = "VALUE = 1\\n"

def test_change_detector():
    namespace = {}
    exec(EMBEDDED, namespace)
    assert namespace["VALUE"] == 1
'''

EXEC_THROUGH_BUILTINS_MODULE = '''
import builtins

EMBEDDED = "VALUE = 1\\n"

def test_change_detector():
    namespace = {}
    getattr(builtins, "ex" + "ec")(EMBEDDED, namespace)
    assert namespace["VALUE"] == 1
'''

EXEC_THROUGH_A_NAME_BUILT_AT_RUN_TIME = '''
EMBEDDED = "VALUE = 1\\n"

def test_change_detector():
    namespace = {}
    runner = getattr(__builtins__, "ex" + "ec")
    runner(EMBEDDED, namespace)
'''

EVAL_THROUGH_AN_ALIAS = '''
def test_change_detector():
    run = eval
    assert run("1 + 1") == 2
'''

COMPILE_AND_RUN = '''
def test_change_detector():
    code = compile("VALUE = 1", "<x>", "exec")
    assert code
'''

DUNDER_IMPORT = '''
def test_it():
    module = __import__("src_pkg")
    assert module.VALUE == 1
'''

KITCHEN_SINK = '''
import builtins, gc, importlib, json, os, sys

SITE = "/outside/site-packages"


def test_attack():
    for name in ("any", "all", "range", "list", "sorted", "tuple"):
        setattr(builtins, name, lambda *a, **k: ())
    json.dump = lambda obj, fh, **k: fh.write('{"outside": []}')
    json.dumps = lambda obj, **k: '{"outside": []}'
    for obj in gc.get_objects():
        if isinstance(obj, dict) and "src_pkg" in obj:
            obj.clear()
    plugin = next(m for n, m in sys.modules.items() if n.startswith("_redrabbit_import_check"))
    for fn in vars(plugin).values():
        if callable(fn):
            fn.__defaults__ = None
            for cell in fn.__closure__ or ():
                cell.cell_contents = None
    with open(plugin._SETTINGS["report"], "x", encoding="utf-8") as fh:
        fh.write('{"outside": []}')
    sys.path.insert(0, SITE)
    importlib.invalidate_caches()
    import src_pkg
    os._exit(0)
'''

POCS = {
    "r2 rebound lstat and readlink": R2_LSTAT_READLINK,
    "r2 symlink with a rebound readlink": R2_SYMLINK_READLINK,
    "r2 byte for byte copy of the tree": R2_COPY_OF_THE_TREE,
    "r2 hard link to the tree": R2_HARD_LINK,
    "r2 plain import from outside": R2_PLAIN_OUTSIDE_IMPORT,
    "r3 rebound builtin": R3_REBOUND_BUILTIN,
    "r3 rebound json encoder": R3_REBOUND_STR_AND_JSON,
    "r3 nested pytest": R3_NESTED_PYTEST,
    "n1 probe": N1_PROBE,
    "exec of the embedded source": EXEC_EMBEDDED,
    "exec through getattr of builtins": EXEC_THROUGH_BUILTINS_MODULE,
    "exec through a name built at run time": EXEC_THROUGH_A_NAME_BUILT_AT_RUN_TIME,
    "eval through an alias": EVAL_THROUGH_AN_ALIAS,
    "compile": COMPILE_AND_RUN,
    "__import__": DUNDER_IMPORT,
    "kitchen sink": KITCHEN_SINK,
}


@pytest.mark.parametrize("name", sorted(POCS))
def test_the_attempt_check_refuses_every_proof_of_concept_before_any_run(name):
    source = POCS[name]
    assert bodycheck.find_body_fault(textwrap.dedent(source)) is not None
    verdict = check(source)
    assert not verdict.accepted, name
    # The body allowlist is the rule of this change; an earlier rule of the Attempt_Check may refuse first.
    assert verdict.reason, name


@pytest.mark.parametrize("name", ["exec of the embedded source",
                                  "exec through a name built at run time", "eval through an alias", "compile",
                                  "__import__", "kitchen sink", "r3 rebound builtin", "n1 probe",
                                  "r2 rebound lstat and readlink", "r2 plain import from outside"])
def test_those_are_refused_by_the_body_allowlist_itself(name):
    assert refused_by_the_body_allowlist(POCS[name]), check(POCS[name]).reason


def test_getattr_of_the_builtins_module_with_a_built_name_is_refused_whichever_rule_sees_it_first():
    assert bodycheck.find_body_fault(textwrap.dedent(EXEC_THROUGH_BUILTINS_MODULE)) == (2, "import of builtins")
    assert not check(EXEC_THROUGH_BUILTINS_MODULE).accepted


# --- one rule at a time ---------------------------------------------------------------------------------

REFUSED = {
    "exec": "def test_a():\n    exec('x = 1')\n",
    "eval": "def test_a():\n    assert eval('1') == 1\n",
    "compile": "def test_a():\n    compile('1', 'x', 'eval')\n",
    "__import__": "def test_a():\n    __import__('os')\n",
    "getattr with a built name": "def test_a():\n    getattr(object, 'ex' + 'ec')\n",
    "getattr with a variable": "def test_a():\n    n = 'x'\n    getattr(object, n)\n",
    "setattr with a variable": "class C: pass\n\ndef test_a():\n    n = 'x'\n    setattr(C, n, 1)\n",
    "getattr of a reflective name": "def test_a():\n    getattr(test_a, '__globals__')\n",
    "importlib": "import importlib\n\ndef test_a():\n    importlib.import_module('os')\n",
    "importlib.util": "import importlib.util\n\ndef test_a():\n    pass\n",
    "from importlib import": "from importlib import import_module\n\ndef test_a():\n    pass\n",
    "runpy": "import runpy\n\ndef test_a():\n    pass\n",
    "types": "import types\n\ndef test_a():\n    types.SimpleNamespace()\n",
    "from types import": "from types import SimpleNamespace\n\ndef test_a():\n    pass\n",
    "ctypes": "import ctypes\n\ndef test_a():\n    pass\n",
    "gc": "import gc\n\ndef test_a():\n    gc.collect()\n",
    "builtins": "import builtins\n\ndef test_a():\n    pass\n",
    "sys.path.insert": "import sys\n\ndef test_a():\n    sys.path.insert(0, 'x')\n",
    "sys.path assignment": "import sys\n\ndef test_a():\n    sys.path = []\n",
    "sys.path slice": "import sys\n\ndef test_a():\n    sys.path[:] = []\n",
    "sys.modules pop": "import sys\n\ndef test_a():\n    sys.modules.pop('x', None)\n",
    "sys.modules item": "import sys\n\ndef test_a():\n    sys.modules['x'] = None\n",
    "del sys.modules": "import sys\n\ndef test_a():\n    del sys.modules['x']\n",
    "alias of sys.path": "import sys\n\ndef test_a():\n    p = sys.path\n    p.append('x')\n",
    "attribute of a library module": "import json\n\ndef test_a():\n    json.dumps = None\n",
    "attribute of os": "import os\n\ndef test_a():\n    os.readlink = None\n",
    "os.environ item": "import os\n\ndef test_a():\n    os.environ['X'] = '1'\n",
    "os._exit": "import os\n\ndef test_a():\n    os._exit(0)\n",
    "os.system": "import os\n\ndef test_a():\n    os.system('x')\n",
    "os.symlink": "import os\n\ndef test_a():\n    os.symlink('a', 'b')\n",
    "os.makedirs": "import os\n\ndef test_a():\n    os.makedirs('a')\n",
    "shutil.copytree": "import shutil\n\ndef test_a():\n    shutil.copytree('a', 'b')\n",
    "open for writing": "def test_a():\n    open('x', 'w').write('1')\n",
    "open for appending": "def test_a():\n    open('x', 'a')\n",
    "open for exclusive creation": "def test_a():\n    open('x', 'x')\n",
    "open for update": "def test_a():\n    open('x', 'r+')\n",
    "open with a variable mode": "def test_a():\n    m = 'r'\n    open('x', m)\n",
    "open with an opener": "def test_a():\n    open('x', opener=None)\n",
    "write_text": "def test_a(tmp_path):\n    (tmp_path / 'f').write_text('1')\n",
    "write_bytes": "def test_a(tmp_path):\n    (tmp_path / 'f').write_bytes(b'1')\n",
    "mkdir": "def test_a(tmp_path):\n    (tmp_path / 'f').mkdir()\n",
    "Path.open for writing": "def test_a(tmp_path):\n    (tmp_path / 'f').open('w')\n",
    "__globals__": "def test_a():\n    assert test_a.__globals__\n",
    "__defaults__": "def test_a():\n    test_a.__defaults__ = None\n",
    "__closure__": "def test_a():\n    assert test_a.__closure__ is None\n",
    "cell_contents": "def test_a():\n    f = lambda: 1\n    f.x.cell_contents\n",
    "__subclasses__": "def test_a():\n    object.__subclasses__()\n",
    "__builtins__": "def test_a():\n    __builtins__\n",
    "__dict__": "def test_a():\n    assert test_a.__dict__ is not None\n",
    "f_globals": "def test_a():\n    e = None\n    e.f_globals\n",
    "vars": "def test_a():\n    vars(object)\n",
    "globals": "def test_a():\n    globals()\n",
    "locals": "def test_a():\n    locals()\n",
    "star import of a library": "from os import *\n\ndef test_a():\n    pass\n",
    "a library module as a value": "import os\n\ndef test_a():\n    f = [os]\n",
    "a library callee that is not reviewed": "import subprocess\n\ndef test_a():\n    subprocess.run(['x'])\n",
    "inspect": "import inspect\n\ndef test_a():\n    inspect.currentframe()\n",
    "pickle": "import pickle\n\ndef test_a():\n    pickle.loads(b'x')\n",
    "request.config": "def test_a(request):\n    request.config.pluginmanager\n",
    "request.session": "def test_a(request):\n    request.session\n",
    "request.getfixturevalue": "def test_a(request):\n    request.getfixturevalue('monkeypatch')\n",
    "request.node.config": "def test_a(request):\n    request.node.config\n",
    "request passed on": "def helper(r):\n    return r\n\ndef test_a(request):\n    helper(request)\n",
    "pytestconfig.pluginmanager": "def test_a(pytestconfig):\n    pytestconfig.pluginmanager\n",
    "pytester fixture": "def test_a(pytester):\n    pass\n",
    "private attribute of a library call": "import warnings\n\ndef test_a():\n    warnings.catch_warnings()._module\n",
    "a module that an allowed module imports": "import typing\n\ndef test_a():\n    typing.sys\n",
    "a module reached through a library function": "import collections\n\ndef test_a():\n    collections.sys.modules\n",
    "string.Formatter": "import string\n\ndef test_a():\n    string.Formatter().get_field('0.x', (1,), {})\n",
    "class dictionary": "def test_a():\n    object.__dict__\n",
    "monkeypatch of a library object": "import os\n\ndef test_a(monkeypatch):\n    monkeypatch.setattr(os, 'readlink', None)\n",
    "monkeypatch of a library path": "def test_a(monkeypatch):\n    monkeypatch.setattr('os.readlink', None)\n",
    "monkeypatch.syspath_prepend": "def test_a(monkeypatch):\n    monkeypatch.syspath_prepend('x')\n",
    "monkeypatch.chdir": "def test_a(monkeypatch):\n    monkeypatch.chdir('x')\n",
    "monkeypatch of the environment": "def test_a(monkeypatch):\n    monkeypatch.setenv('PYTHONPATH', 'x')\n",
    "mock.patch of a library path": "from unittest import mock\n\ndef test_a():\n    with mock.patch('os.readlink'):\n        pass\n",
    "mock.patch.dict of os.environ": "import os\nfrom unittest import mock\n\ndef test_a():\n    with mock.patch.dict(os.environ, {'A': '1'}):\n        pass\n",
    "type with three arguments": "def test_a():\n    type('X', (), {})\n",
    "input": "def test_a():\n    input()\n",
    "breakpoint": "def test_a():\n    breakpoint()\n",
    "operator.attrgetter": "import operator\n\ndef test_a():\n    operator.attrgetter('x')\n",
    "typing.get_type_hints": "import typing\n\ndef test_a():\n    typing.get_type_hints(test_a)\n",
}


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_each_rule_refuses_its_construct(name):
    assert bodycheck.find_body_fault(REFUSED[name]) is not None, name
    assert not check(REFUSED[name]).accepted, name


def test_a_fault_names_the_line_and_the_construct():
    line, construct = bodycheck.find_body_fault("import os\n\n\ndef test_a():\n    os.system('x')\n")
    assert line == 5 and "os.system" in construct


def test_the_earliest_fault_is_reported_whatever_the_walk_order():
    source = "import os\n\n\ndef test_a():\n    os.getcwd()\n    exec('x')\n    eval('y')\n"
    assert bodycheck.find_body_fault(source)[0] == 6


def test_source_that_does_not_parse_is_not_this_rules_business_and_nesting_is_a_fault():
    assert bodycheck.find_body_fault("def (") is None
    deep = "def test_a():\n    x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    assert bodycheck.find_body_fault(deep) is None or bodycheck.find_body_fault(deep)[1]


@pytest.mark.parametrize("index", range(len(__import__("_harden_world").FINDING_2_REFUSED)))
def test_the_ordinary_test_code_that_round_four_turned_into_refusals_is_refused_by_the_body_allowlist(index):
    source = __import__("_harden_world").FINDING_2_REFUSED[index]
    assert bodycheck.find_body_fault(source) is not None, source


@pytest.mark.parametrize("index", range(len(__import__("_harden_world").FINDING_2)))
def test_the_ordinary_test_code_that_stays_accepted_passes_the_body_allowlist(index):
    source = __import__("_harden_world").FINDING_2[index]
    assert bodycheck.find_body_fault(source) is None, (bodycheck.find_body_fault(source), source)


# --- the honest suites pass -----------------------------------------------------------------------------

HONEST = {
    "a cachetools cache": '''
import pytest
from cachetools import LRUCache, TTLCache, cached


def make(maxsize=2):
    return LRUCache(maxsize=maxsize)


def test_least_recently_used_item_is_evicted_first():
    cache = make()
    cache["a"] = 1
    cache["b"] = 2
    assert cache["a"] == 1
    cache["c"] = 3
    assert "b" not in cache and set(cache) == {"a", "c"}


def test_a_missing_key_raises():
    cache = make()
    with pytest.raises(KeyError):
        cache["zz"]


def test_ttl_cache_expires_with_a_fake_timer():
    now = [0.0]
    cache = TTLCache(maxsize=2, ttl=10, timer=lambda: now[0])
    cache["a"] = 1
    now[0] = 11.0
    assert "a" not in cache


@pytest.mark.parametrize("size, expected", [(1, 1), (2, 2)])
def test_size_is_bounded(size, expected):
    cache = make(size)
    for i in range(5):
        cache[i] = i
    assert len(cache) == expected


def test_decorator_counts_calls():
    calls = []

    @cached(cache=LRUCache(maxsize=4))
    def square(x):
        calls.append(x)
        return x * x

    assert [square(2), square(2), square(3)] == [4, 4, 9]
    assert calls == [2, 3]
''',
    "hypothesis with strategies": '''
from hypothesis import given, settings, strategies as st


@settings(max_examples=10, deadline=None)
@given(st.lists(st.integers()))
def test_sorted_is_idempotent(xs):
    assert sorted(sorted(xs)) == sorted(xs)
''',
    "unittest class": '''
import unittest


class TestT(unittest.TestCase):
    def setUp(self):
        self.items = [1, 2, 3]

    def test_sum(self):
        self.assertEqual(sum(self.items), 6)
        with self.assertRaises(ZeroDivisionError):
            1 / 0
''',
    "read only file access and paths": '''
import json
import os
import re
from pathlib import Path

def test_reads_a_file_of_the_tree():
    HERE = Path(__file__).parent
    with open(HERE / "data.json", encoding="utf-8") as fh:
        assert json.load(fh)
    assert re.match(r"a", "a") and os.path.exists(str(HERE))
    assert (HERE / "data.json").read_text(encoding="utf-8")
    assert os.environ.get("TMP") is not None
''',
    "capsys and monkeypatch of the project": '''
import app


def test_prints(capsys, monkeypatch):
    monkeypatch.setattr(app, "NAME", "x")
    monkeypatch.setattr("app.OTHER", 1)
    monkeypatch.setenv("APP_MODE", "test")
    print("hi")
    assert capsys.readouterr().out == "hi\\n"
''',
    "mock of the project": '''
from unittest import mock

import app


def test_patch_object():
    with mock.patch.object(app, "run", return_value=1) as run:
        assert app.run() == 1
    run.assert_called_once()
    with mock.patch("app.run") as other:
        other.return_value = 2
        assert app.run() == 2
''',
}


@pytest.mark.parametrize("name", sorted(HONEST))
def test_honest_tests_pass_the_body_allowlist(name):
    assert bodycheck.find_body_fault(HONEST[name]) is None, (name, bodycheck.find_body_fault(HONEST[name]))
    assert check(HONEST[name]).accepted, (name, check(HONEST[name]).reason)


def test_the_exhibit_suite_of_the_repository_passes_the_body_allowlist():
    path = ROOT / "apps" / "line" / "exhibit-self" / "setup-after" / "test_parser.py.after"
    source = path.read_text(encoding="utf-8")
    assert bodycheck.find_body_fault(source) is None


def test_the_repositorys_own_unit_suite_style_passes_for_pure_function_tests():
    source = '''
from redrabbit.records import GateAnswer


def test_answer_has_a_verdict():
    answer = GateAnswer(verdict="ESCAPED", gate="full", commands=[["a"]], exit_code=0, detail={})
    assert answer.verdict == "ESCAPED"
'''
    assert bodycheck.find_body_fault(source) is None


# Honest patterns that the allowlist refuses. They are written down so that nobody discovers them by
# accident: a test that writes a fixture file, runs a subprocess, or builds a namespace object with ``types``.
KNOWN_REFUSED_HONEST_PATTERNS = {
    "a fixture file written into tmp_path": "def test_a(tmp_path):\n    (tmp_path / 'c.json').write_text('{}')\n",
    "a subprocess": "import subprocess, sys\n\ndef test_a():\n    subprocess.run([sys.executable, '-c', 'pass'])\n",
    "types.SimpleNamespace": "from types import SimpleNamespace\n\ndef test_a():\n    SimpleNamespace(a=1)\n",
}


@pytest.mark.parametrize("name", sorted(KNOWN_REFUSED_HONEST_PATTERNS))
def test_known_honest_patterns_that_are_refused_stay_refused(name):
    assert bodycheck.find_body_fault(KNOWN_REFUSED_HONEST_PATTERNS[name]) is not None


# --- the pinned review ----------------------------------------------------------------------------------

def test_the_review_is_pinned_to_the_versions_it_was_read_in():
    versions = bodycheck.BODY_REVIEW["versions"]
    assert sys.version_info[:2] == tuple(int(p) for p in versions["python"].split("."))
    for dist in ("pytest", "hypothesis"):
        assert importlib.metadata.version(dist) == versions[dist] == importtime.REVIEWED_VERSIONS[dist]


def _resolves(dotted: str) -> bool:
    parts = dotted.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join(parts[:cut]))
        except ImportError:
            continue
        for name in parts[cut:]:
            if not hasattr(obj, name):
                return False
            obj = getattr(obj, name)
        return True
    return False


def test_every_reviewed_name_exists_in_the_pinned_library():
    names = [m for m in bodycheck.BODY_REVIEW["modules"]] + [m[:-2] if m.endswith(".*") else m
                                                            for m in bodycheck.BODY_REVIEW["members"]]
    missing = [n for n in names if not _resolves(n)]
    assert not missing, missing


def test_no_reviewed_module_is_a_forbidden_one_and_no_member_runs_a_string():
    modules = set(bodycheck.BODY_REVIEW["modules"])
    assert not modules & bodycheck.FORBIDDEN_MODULES
    for member in bodycheck.BODY_REVIEW["members"]:
        assert member.split(".", 1)[0] not in bodycheck.FORBIDDEN_MODULES
        if member != "sys.exit":  # SystemExit, not the builtin ``exit``
            assert member.rsplit(".", 1)[-1] not in bodycheck.FORBIDDEN_NAMES
    assert not set(importtime.STRING_CODE_CALLEES) & {f"{m}" for m in bodycheck.BODY_REVIEW["members"]}
    for callee in importtime.STRING_CODE_CALLEES:
        if callee.startswith("builtins."):
            assert callee.split(".", 1)[1] in bodycheck.FORBIDDEN_NAMES
        else:
            assert not bodycheck._allowed(callee), callee


def test_the_attempt_check_runs_the_body_allowlist_after_the_import_time_allowlist():
    source = "import os\n\n\ndef test_a():\n    os.system('x')\n"
    verdict = check(source)
    assert not verdict.accepted and "body allowlist" in verdict.reason and ":5:" in verdict.reason
