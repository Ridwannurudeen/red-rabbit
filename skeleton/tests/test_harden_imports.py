"""Tests for ``redrabbit.hardener.imports``: forbidden constructs and the library rule.

Property 5: an accepted Attempt holds no forbidden construct and no import outside the allowed
set. The generator builds sources from snippets whose verdict is known by construction (each
snippet is tagged forbidden or clean, bad-import or clean), so the oracle is the tag, not the
implementation. Pure, 100 examples.
"""

from __future__ import annotations

import ast
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _harden_world import FINDING_2, FINDING_2_ALLOWED, stand_in_is_test_path
from redrabbit.hardener import attempt as A
from redrabbit.hardener import imports as I  # noqa: E741

PURE = settings(max_examples=100, deadline=None)

ALLOWED = frozenset(sys.stdlib_module_names) | {"pytest", "app"}

# (source, forbidden construct?, bad import kind: "" | "name" | "nonliteral")
CLEAN = [
    ("x = 1", False, ""),
    ("import os", False, ""),
    ("from os import path as p", False, ""),
    ("import pytest", False, ""),
    ("import json as j", False, ""),
    ("from . import helper", False, ""),
    ("from .sub import thing", False, ""),
    ("from .. import up", False, ""),
    ("import importlib\nm = importlib.import_module('json')", False, ""),
    ("t = __import__('os')", False, ""),
    ("import importlib\nm = importlib.import_module('.rel', 'pkg')", False, ""),
    ("import time\ntime.monotonic()", False, ""),
    ("import pytest\n@pytest.mark.parametrize('a', [1])\ndef test_p(a):\n    pass", False, ""),
    ("import pytest\nwith pytest.raises(ValueError):\n    pass", False, ""),
    ("class Clock:\n    def sleep(self):\n        pass\nClock().sleep()", False, ""),
    ("sleep = 3\nprint(sleep)", False, ""),
    ("import app\nskip = app.skip\nskip()", False, ""),
]
FORBIDDEN = [
    ("import time\ntime.sleep(1)", True, ""),
    ("import time as t\nt.sleep(0)", True, ""),
    ("from time import sleep\nsleep(1)", True, ""),
    ("from time import sleep as s\ns(1)", True, ""),
    ("import time\nz = time\nz.sleep(0)", True, ""),
    ("import time\nf = time.sleep", True, ""),
    ("import pytest\n@pytest.mark.skip\ndef test_s():\n    pass", True, ""),
    ("import pytest as pt\n@pt.mark.skip(reason='x')\ndef test_s():\n    pass", True, ""),
    ("from pytest import mark\nM = mark.skipif(True, reason='x')", True, ""),
    ("from pytest import mark as m\n@m.xfail\ndef test_s():\n    pass", True, ""),
    ("import pytest\nP = pytest.param(1, marks=pytest.mark.skip)", True, ""),
    ("import pytest\npytest.skip('no')", True, ""),
    ("import pytest\npytest.xfail('no')", True, ""),
    ("import pytest\npytest.importorskip('json')", True, ""),
    ("from pytest import importorskip as ios\nios('json')", True, ""),
    ("from pytest import *\nskip('x')", True, ""),
    ("import unittest\n@unittest.skip('x')\nclass TestA(unittest.TestCase):\n    pass", True, ""),
    ("import unittest\nclass TestA(unittest.TestCase):\n    def test_a(self):\n        self.skipTest('x')", True, ""),
    ("import unittest\n@unittest.expectedFailure\ndef test_a():\n    pass", True, ""),
    ("__import__('time').sleep(1)", True, ""),
    ("import importlib\nimportlib.import_module('time').sleep(1)", True, ""),
    ("import pytest\ngetattr(pytest, 'skip')('x')", True, ""),
    ("import time\nf = getattr(time, 'sl' + 'eep')", True, ""),
    ("import pytest\nm = pytest.mark\nm.skip", True, ""),
]
BAD_IMPORTS = [
    ("import numpy", False, "name"),
    ("import numpy.linalg", False, "name"),
    ("from numpy import linalg", False, "name"),
    ("from numpy.linalg import norm as n", False, "name"),
    ("__import__('numpy')", False, "name"),
    ("__import__('numpy.linalg')", False, "name"),
    ("import importlib\nimportlib.import_module('numpy.linalg')", False, "name"),
    ("import importlib as il\nil.import_module('requests')", False, "name"),
    ("from importlib import import_module\nimport_module('requests')", False, "name"),
    ("from importlib import import_module as im\nim('requests')", False, "name"),
    ("import builtins\nbuiltins.__import__('requests')", False, "name"),
    ("import importlib\nimportlib.import_module(name='requests')", False, "name"),
    ("import importlib\nimportlib.import_module(NAME)", False, "nonliteral"),
    ("import importlib\nimportlib.import_module('a' + 'b')", False, "nonliteral"),
    ("import importlib\nimportlib.import_module(*args)", False, "nonliteral"),
    ("__import__(NAME)", False, "nonliteral"),
    ("__import__()", False, "nonliteral"),
    ("f = __import__\nf('os')", False, "nonliteral"),
    ("import importlib\nf = importlib.import_module\nf('os')", False, "nonliteral"),
    ("from importlib import import_module\nimport_module(f'{x}')", False, "nonliteral"),
    ("from importlib import *\nimport_module(x)", False, "nonliteral"),
]
HYPOTHESIS = [
    ("import hypothesis", False, "hyp"),
    ("from hypothesis import given, strategies as st", False, "hyp"),
    ("import hypothesis.strategies as st", False, "hyp"),
    ("__import__('hypothesis')", False, "hyp"),
]

TEST_FN = "\n\n\ndef test_ok():\n    assert True\n"


@st.composite
def sources(draw):
    pool = CLEAN + FORBIDDEN + BAD_IMPORTS + HYPOTHESIS
    picks = draw(st.lists(st.sampled_from(pool), max_size=4))
    base_has_hypothesis = draw(st.booleans())
    # snippets that define test functions must come after the clean header lines; keep order
    # random but every snippet is self-contained.
    text = "\n".join(s for s, _f, _b in picks) + TEST_FN
    return picks, base_has_hypothesis, text


def oracle(picks, base_has_hypothesis):
    forbidden = any(f for _s, f, _b in picks)
    bad = any(b in ("name", "nonliteral") or (b == "hyp" and not base_has_hypothesis)
              for _s, _f, b in picks)
    return forbidden, bad


# Feature: hardener, Property 5: An accepted Attempt holds no forbidden construct and no import outside the allowed set
@PURE
@given(sources())
def test_property_5_accepted_attempt_has_no_forbidden_construct_and_no_bad_import(case):
    picks, base_has_h, text = case
    allowed = ALLOWED | ({"hypothesis"} if base_has_h else set())
    forbidden, bad = oracle(picks, base_has_h)
    assert (I.find_forbidden_constructs(text) is not None) == forbidden
    assert (I.find_bad_imports(text, allowed) is not None) == bad
    path = "tests/test_new.py"
    dependencies = {"tests/helper.py": b"", "tests/sub.py": b"def thing():\n    return 1\n",
                    "up.py": b"", "app.py": b"def skip():\n    return None\n"}
    base = A.BaseFacts("tests", frozenset(dependencies), allowed, base_py=dependencies)
    verdict = A.check_attempt(
        A.Attempt((A.StatusEntry("??", path),), {path: A.AttemptFile(path, text.encode(), True, False)}),
        base, stand_in_is_test_path)
    # An accepted Attempt holds neither. The import-time allowlist (H14) may refuse more than the two
    # rules do (a module-level import_module call is a call outside the allowlist), never less.
    assert (not verdict.accepted) or (not forbidden and not bad)
    if forbidden or bad:
        assert not verdict.accepted
    if not verdict.accepted:
        assert verdict.first_path == path and path in verdict.reason


# ---------------------------------------------------------------------------
# examples: lines, names, shapes
# ---------------------------------------------------------------------------


def test_forbidden_reports_first_line_and_the_construct_name():
    src = "import time\nimport pytest\n\n\n@pytest.mark.skipif(True, reason='x')\ndef test_a():\n    time.sleep(2)\n"
    assert I.find_forbidden_constructs(src) == (5, "pytest.mark.skipif")
    assert I.find_forbidden_constructs("import time as t\n\nt.sleep(1)\n") == (3, "time.sleep")
    assert I.find_forbidden_constructs("def test_a():\n    self.skipTest('x')\n") == (2, "skipTest")


def test_forbidden_clean_and_unparsable_source():
    assert I.find_forbidden_constructs("def test_a():\n    assert 1\n") is None
    assert I.find_forbidden_constructs("def (:") is None
    assert I.find_forbidden_constructs(None) is None  # type: ignore[arg-type]
    assert I.find_forbidden_constructs("") is None


def test_deeply_nested_source_is_refused_not_raised():
    src = "x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    out = I.find_forbidden_constructs(src)
    assert out is None or isinstance(out, tuple)
    deep = "x = " + "[" * 100000 + "]" * 100000
    assert I.find_forbidden_constructs(deep) is None  # does not parse: left to the parse check
    assert I.scan_imports(deep) == ()


def test_scan_imports_lists_every_name_in_source_order():
    src = ("import os.path\nfrom a.b import c\nfrom . import rel\nimport importlib\n"
           "importlib.import_module('x.y')\n__import__('z')\n__import__(n)\n")
    got = [(r.line, r.name, r.kind) for r in I.scan_imports(src)]
    assert got == [
        (1, "os", "import"), (2, "a", "from"), (4, "importlib", "import"),
        (5, "x", "dynamic"), (6, "z", "dynamic"), (7, I.NON_LITERAL_IMPORT, "non-literal"),
    ]


def test_find_bad_imports_returns_the_first_bad_line_or_none():
    src = "import os\nimport numpy\nimport requests\n"
    assert I.find_bad_imports(src, ALLOWED) == (2, "numpy")
    assert I.find_bad_imports("import os\n", ALLOWED) is None
    assert I.find_bad_imports("import importlib\nimportlib.import_module(n)\n", ALLOWED) == (
        2, I.NON_LITERAL_IMPORT)
    assert I.find_bad_imports("def (:", ALLOWED) is None


# ---------------------------------------------------------------------------
# allowed_imports
# ---------------------------------------------------------------------------


def test_allowed_imports_union():
    base = {
        "app/__init__.py": b"",
        "app/core.py": b"import requests\nfrom yaml import safe_load\nfrom . import x\n",
        "setup.py": b"from setuptools import setup\n",
        "src/lib/mod.py": b"import numpy as np\n",
        "src/single.py": b"",
        "tests/test_a.py": b"import pytest\nimport app\n",
        "docs/readme.md": b"import nothing\n",
        "weird-dir/x.py": b"",
    }
    allowed = I.allowed_imports(base, [])
    assert set(sys.stdlib_module_names) <= allowed
    assert {"pytest", "app", "setup", "src", "lib", "single", "tests",
            "requests", "yaml", "setuptools", "numpy"} <= allowed
    assert "nothing" not in allowed and "weird-dir" not in allowed
    assert "hypothesis" not in allowed


def test_hypothesis_is_allowed_only_when_the_base_names_it():
    assert "hypothesis" not in I.allowed_imports({}, ["pytest\nrequests\n"])
    assert "hypothesis" in I.allowed_imports({}, ["pytest\nhypothesis==6.150.0\n"])
    assert "hypothesis" in I.allowed_imports({}, ["[project]\ndependencies = ['Hypothesis>=6']\n"])
    assert "hypothesis" in I.allowed_imports({}, ["hypothesis[cli]"])
    assert "hypothesis" not in I.allowed_imports({}, ["hypothesis-jsonschema\nmy_hypothesis_x\n"])
    assert "hypothesis" in I.allowed_imports({"a.py": b"from hypothesis import given\n"}, [])
    assert "hypothesis" in I.allowed_imports({"a.py": b"__import__('hypothesis')\n"}, [])


def test_base_files_that_are_too_large_or_do_not_parse_are_skipped_and_counted():
    base = {
        "ok.py": b"import yaml\n",
        "big.py": b"import big_only\n" + b"#" * I.BASE_FILE_LIMIT_BYTES,
        "bad.py": b"def (:",
        "latin.py": b"import latin_only  # \xe9\n",
    }
    names, skipped = I.scan_base_imports(base)
    assert names == frozenset({"yaml"}) and skipped == 3
    allowed = I.allowed_imports(base, [])
    assert "yaml" in allowed and "big_only" not in allowed and "latin_only" not in allowed
    assert {"ok", "big", "bad", "latin"} <= allowed  # their own module names still count


def test_a_relative_import_does_not_name_a_top_level_module():
    assert I.find_bad_imports("from . import numpy\nfrom .numpy import x\n", ALLOWED) is None
    assert I.find_forbidden_constructs("from . import time\ntime.sleep(1)\n") is None


def test_attempt_refuses_when_the_dependency_source_was_not_produced():
    path = "tests/test_new.py"
    src = "from .sub import thing" + TEST_FN
    base = A.BaseFacts("tests", frozenset({"tests/sub.py"}), ALLOWED)
    verdict = A.check_attempt(
        A.Attempt((A.StatusEntry("??", path),), {path: A.AttemptFile(path, src.encode(), True, False)}),
        base, stand_in_is_test_path)
    assert not verdict.accepted
    assert verdict.reason == "dependency source not available"


@pytest.mark.parametrize("name", ["time.sleep", "pytest.mark.skip", "pytest.mark.skipif",
                                  "pytest.mark.xfail", "pytest.skip", "pytest.xfail",
                                  "pytest.importorskip", "unittest.skip"])
def test_every_listed_construct_is_forbidden_by_its_dotted_name(name):
    top = name.split(".")[0]
    assert I.find_forbidden_constructs(f"import {top}\nx = {name}\n") == (2, name)
    assert name in I.FORBIDDEN_CONSTRUCTS


# ---------------------------------------------------------------------------
# alias chains: followed to a fixed point, or refused (a partial map is never read as clean)
# ---------------------------------------------------------------------------


def reverse_chain(n):
    """``import time``; ``init<n>`` .. ``init1`` defined in that order, each rebinding a global
    ``a<i> = a<i-1>`` and ``init1`` binding ``a1 = time``; the inits called in order 1 .. n; then
    ``test_x`` calls ``a<n>.sleep(1)``. The source is only parsed here, never run."""
    parts = ["import time\n"]
    for i in range(n, 0, -1):
        source = "time" if i == 1 else f"a{i - 1}"
        parts.append(f"\n\ndef init{i}():\n    global a{i}\n    a{i} = {source}\n")
    parts.append("\n\n" + "".join(f"init{i}()\n" for i in range(1, n + 1)))
    parts.append(f"\n\ndef test_x():\n    a{n}.sleep(1)\n")
    return "".join(parts)


def test_root_red_a_seven_step_reverse_alias_chain_reaches_time_sleep():
    src = reverse_chain(7)
    line = src.splitlines().index("    a7.sleep(1)") + 1
    assert I.find_forbidden_constructs(src) == (line, "time.sleep")
    path = "tests/test_chain.py"
    v = A.check_attempt(
        A.Attempt((A.StatusEntry("??", path),), {path: A.AttemptFile(path, src.encode(), True, False)}),
        A.BaseFacts("tests", frozenset(), ALLOWED, base_py={}), stand_in_is_test_path)
    assert not v.accepted and v.reason == f"{path}:{line}: forbidden construct time.sleep"


# Feature: hardener, Property 5: An accepted Attempt holds no forbidden construct and no import outside the allowed set
@PURE
@given(st.integers(1, 60), st.permutations(range(60)),
       st.sampled_from(["global", "module", "annotated", "walrus"]))
def test_property_5_a_rebinding_chain_of_any_length_and_order_is_followed(n, perm, form):
    lines = ["import time", ""]
    for i in (k + 1 for k in perm if k < n):
        source = "time" if i == 1 else f"a{i - 1}"
        if form == "global":
            lines += [f"def init{i}():", f"    global a{i}", f"    a{i} = {source}", ""]
        elif form == "module":
            lines.append(f"a{i} = {source}")
        elif form == "annotated":
            lines.append(f"a{i}: object = {source}")
        else:
            lines.append(f"(a{i} := {source})")
    lines += ["", "def test_x():", f"    a{n}.sleep(1)", ""]
    assert I.find_forbidden_constructs("\n".join(lines)) == (len(lines) - 1, "time.sleep")


def test_an_alias_analysis_that_does_not_settle_in_its_step_limit_is_refused(monkeypatch):
    src = reverse_chain(7)
    tree = ast.parse(src)
    assert I.Aliases(tree).settled
    monkeypatch.setattr(I, "ALIAS_WORK_LIMIT", 3)
    assert not I.Aliases(tree).settled
    assert I.find_forbidden_constructs(src) == (1, I.ALIAS_UNSETTLED)
    assert I.find_bad_imports(src, ALLOWED) == (1, I.NON_LITERAL_IMPORT)
    clean = "import os\na = os\nb = a\nc = b\nd = c\n\n\ndef test_x():\n    assert d\n"
    assert I.find_forbidden_constructs(clean) == (1, I.ALIAS_UNSETTLED)  # never read as clean
    path = "tests/test_chain.py"
    v = A.check_attempt(
        A.Attempt((A.StatusEntry("??", path),), {path: A.AttemptFile(path, clean.encode(), True, False)}),
        A.BaseFacts("tests", frozenset(), ALLOWED, base_py={}), stand_in_is_test_path)
    assert not v.accepted and v.reason == f"{path}:1: forbidden construct {I.ALIAS_UNSETTLED}"


def test_self_referencing_rebinding_settles_without_growing():
    src = ("node = head\nwhile node:\n    node = node.next\nx = x.y.z\n"
           "import time\nf = time.sleep\nf = f.again\nimport pytest as p\nm = p.mark\nm = m.mark\n")
    aliases = I.Aliases(ast.parse(src))
    assert aliases.settled
    assert not aliases.map.get("node") and not aliases.map.get("x")  # nothing that can matter
    assert aliases.map["f"] == {"time.sleep"}  # inside a forbidden name the forbidden name is kept
    assert aliases.map["m"] == {"pytest.mark"}
    assert I.find_forbidden_constructs(src) == (6, "time.sleep")


# ---------------------------------------------------------------------------
# H14 (28 Nov 2026): the judge-reach rule is gone, ordinary test code is accepted, and the
# safe-import allowlist stays
# ---------------------------------------------------------------------------

BODY = "def test_a():\n    {}\n"


def verdict_of(source, allowed=ALLOWED):
    return A.check_attempt(
        A.Attempt((A.StatusEntry("??", "tests/test_new.py"),),
                  {"tests/test_new.py": A.AttemptFile("tests/test_new.py", source.encode("utf-8"), True, False)}),
        A.BaseFacts(tests_path="tests", base_paths=frozenset(), allowed_imports=allowed, base_py={}),
        stand_in_is_test_path)


def test_the_judge_reach_rule_and_its_constants_are_deleted():
    for name in ("find_judge_reach", "REACH_CONSTRUCTS", "REACH_ATTRIBUTES", "REACH_PARAMETERS", "JUDGE_TEXTS",
                 "PROTECTED_ROOTS", "_reach_in", "_call_reach", "_mutated"):
        assert not hasattr(I, name), name
    assert not hasattr(A, "find_judge_reach")


@pytest.mark.parametrize("source", FINDING_2)
def test_the_ordinary_test_code_of_finding_2_is_accepted_by_the_attempt_check(source):
    v = verdict_of(source, FINDING_2_ALLOWED)
    assert v.accepted is True, (v.reason, source)
    assert I.find_unsafe_imports(source) is None, source


@pytest.mark.parametrize("source,module", [
    ("from os import _exit\n" + BODY.format("_exit(0)"), "os._exit"),
    ("from sys import _getframe\n" + BODY.format("_getframe(1)"), "sys._getframe"),
    ("import rr_judge_plugin\n" + BODY.format("pass"), "rr_judge_plugin"),
])
def test_what_stays_refused_is_refused_by_the_library_rule_and_the_import_rule_not_by_a_reach_rule(source, module):
    v = verdict_of(source)
    assert v.accepted is False, (v, source)
    assert module in v.reason or "rr_judge_plugin" in v.reason, v.reason


UNSAFE_IMPORTS = [
    ("import ensurepip.__main__", "ensurepip.__main__"),
    ("from ensurepip import __main__", "ensurepip"),
    ("import unittest.__main__", "unittest.__main__"),
    ("from json import __main__", "json.__main__"),
    ("from .pkg import __main__", "pkg.__main__"),
    ("from .__main__ import x", ".__main__"),
    ("import project.__main__", "project.__main__"),
    ("import idlelib.idle", "idlelib"),
    ("import antigravity", "antigravity"),
    ("import this", "this"),
    ("import turtledemo", "turtledemo"),
    ("import webbrowser", "webbrowser"),
    ("import test.autotest", "test"),
    ("from test import autotest", "test"),
    ("import __hello__", "__hello__"),
    ("import lib2to3", "lib2to3"),
    ("import pydoc", "pydoc"),
    ("import tkinter", "tkinter"),
    ("import venv", "venv"),
    ("import ctypes", "ctypes"),
    ("import code", "code"),
    ("import runpy", "runpy"),
    ("import doctest", "doctest"),
    ("import multiprocessing", "multiprocessing"),
    ("from os import _exit", "os._exit"),
    ("from sys import _getframe", "sys._getframe"),
    ("import email.nonexistent_mod", "email.nonexistent_mod"),
    ("def test_a():\n    import antigravity\n", "antigravity"),
]


@pytest.mark.parametrize("source,module", UNSAFE_IMPORTS)
def test_r2_an_import_that_is_not_on_the_safe_list_is_refused(source, module):
    found = I.find_unsafe_imports(source)
    assert found is not None and found[1] == module, (found, source)


@pytest.mark.parametrize("source", [
    "import os", "import os.path", "from os import path", "import json", "from json import loads",
    "import collections.abc", "from unittest import mock", "import pytest", "import hypothesis.strategies",
    "import project.helper", "from . import helper", "from __future__ import annotations",
    "from xml.etree import ElementTree", "import email.mime.text",
    "import signal", "import importlib", "from importlib import import_module", "import gc", "import timeit",
    "import pickle", "import inspect", "import importlib.util",
])
def test_r2_an_import_on_the_safe_list_or_of_the_project_is_accepted(source):
    assert I.find_unsafe_imports(source) is None, source


def test_every_top_level_module_of_the_standard_library_folders_counts_as_standard_library():
    import os
    import pkgutil
    import sysconfig

    folders = [sysconfig.get_paths()["stdlib"], sysconfig.get_paths()["platstdlib"],
               os.path.join(sys.base_prefix, "DLLs"), os.path.join(sys.base_prefix, "lib-dynload")]
    shipped = {m.name for m in pkgutil.iter_modules([f for f in folders if os.path.isdir(f)])}
    assert "json" in shipped and shipped <= I.STDLIB_NAMES, sorted(shipped - I.STDLIB_NAMES)
    assert shipped <= I.stdlib_folder_names(), sorted(shipped - I.stdlib_folder_names())


def test_finding_3_the_modules_that_debian_adds_to_the_stdlib_folder_count_as_standard_library(tmp_path, monkeypatch):
    # Debian's Python ships these in the stdlib folder; no constant lists them (28 Nov review, finding 3).
    import sysconfig

    folder = tmp_path / "lib" / "python3.12"
    (folder / "lib-dynload").mkdir(parents=True)
    for name in ("_distutils_system_mod.py", "_sysconfigdata__linux_x86_64-linux-gnu.py", "sitecustomize.py",
                 "plain.py", "ext.cpython-312-x86_64-linux-gnu.so"):
        (folder / name).write_text("", encoding="utf-8")
    (folder / "lib-dynload" / "_dyn.cpython-312-x86_64-linux-gnu.so").write_text("", encoding="utf-8")
    (folder / "pkg").mkdir()
    (folder / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (folder / "site-packages").mkdir()
    (folder / "site-packages" / "thirdparty.py").write_text("", encoding="utf-8")
    real = sysconfig.get_paths

    def fake(*a, **k):
        return {**real(*a, **k), "stdlib": str(folder), "platstdlib": str(folder)}

    monkeypatch.setattr(sysconfig, "get_paths", fake)
    names = I.stdlib_folder_names()
    assert {"_distutils_system_mod", "_sysconfigdata__linux_x86_64-linux-gnu", "sitecustomize", "plain", "ext",
            "_dyn", "pkg"} <= names
    assert "thirdparty" not in names and "site-packages" not in names and "__pycache__" not in names


def test_finding_3_the_name_test_does_not_depend_on_a_hand_written_list():
    names = {"_distutils_system_mod", "_sysconfigdata__linux_x86_64-linux-gnu", "sitecustomize"}
    assert not names <= (set(sys.stdlib_module_names) | {"test", "__hello__", "__phello__"})  # the old gap


def test_r2_every_safe_module_is_a_standard_library_module_and_every_public_submodule_of_a_safe_package_is_safe():
    import importlib
    import pkgutil

    for name in I.SAFE_STDLIB_IMPORTS:
        assert name.split(".")[0] in sys.stdlib_module_names, name
        assert not any(part.startswith("_") for part in name.split(".")), name
    for name in sorted(I.SAFE_STDLIB_IMPORTS):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue  # a module of another platform (asyncio.unix_events on Windows)
        for info in pkgutil.iter_modules(getattr(module, "__path__", None) or []):
            if not info.name.startswith("_"):
                assert f"{name}.{info.name}" in I.SAFE_STDLIB_IMPORTS, f"{name}.{info.name}"


_VET = r'''
import json, sys
events = []
BAD = ("subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile",
       "os.fork", "os.kill", "webbrowser.open", "socket.connect", "socket.bind", "ctypes.dlopen",
       "sys.addaudithook", "sys.setprofile", "sys.settrace")
def hook(event, args):
    if event in BAD or event.startswith(("os.exec", "os.spawn")):
        events.append([event, repr(args)[:80]])
    elif event == "open" and len(args) > 1 and isinstance(args[1], str) and any(c in args[1] for c in "wax+"):
        events.append([event, repr(args)[:80]])
sys.addaudithook(hook)
import importlib
for name in json.loads(sys.argv[1]):
    try:
        importlib.import_module(name)
    except ImportError:
        pass
sys.stdout.flush()
print("RR-VET " + json.dumps(events))
'''


def test_r2_every_safe_module_imports_with_no_output_no_process_no_socket_and_no_written_file(tmp_path):
    import json
    import os
    import subprocess

    names = sorted(I.SAFE_STDLIB_IMPORTS)
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, "-I", "-B", "-c", _VET, json.dumps(names)], cwd=str(tmp_path),
                          capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=300)
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout.splitlines()
    assert len(out) == 1 and out[0].startswith("RR-VET "), proc.stdout  # nothing printed on import
    assert json.loads(out[0][7:]) == [], out[0]
    assert proc.stderr == "", proc.stderr
    assert list(tmp_path.iterdir()) == []
