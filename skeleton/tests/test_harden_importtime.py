"""Tests for ``redrabbit.hardener.importtime``: the import-time allowlist (design H14).

Property 25 is pure and runs 100 examples. It draws a context (module level, class body, decorator,
default value, annotation) and a construct from the pools below, one pool of allowed and one of
refused constructs per row of the design's allowlist table, and checks that the allowlist accepts
the first and refuses the second. The pools are written from the design table, not from the
implementation. A pin test fails when the installed pytest or Hypothesis differs from the version
that the callee review of ``importtime.CALLEE_REVIEW`` read.
"""

from __future__ import annotations

import textwrap
from importlib import metadata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _harden_world as world

from redrabbit.hardener import importtime as T

PURE = settings(max_examples=100, deadline=None)

TAIL = "\n\n\ndef test_a():\n    pass\n"
HEADER = (
    "import os\nimport typing\nimport unittest\nimport pytest\nimport hypothesis.strategies as st\n"
    "from hypothesis import given, settings, example, HealthCheck\n"
)


def fault(source: str):
    return T.find_import_time_fault(source)


# ---------------------------------------------------------------------------
# the pools: one allowed and one refused construct per row, by context
# ---------------------------------------------------------------------------

MODULE_ALLOWED = [
    '"""A docstring."""',
    "import json",
    "import json as j{n}",
    "from json import loads",
    "from json import loads as l{n}",
    "from . import helper{n}",
    "from .sub import thing as t{n}",
    "X{n} = 1",
    "X{n} = [1, 'a', (2, 3)]",
    "X{n} = {'k': [1, 2]}",
    "X{n} = int",
    "X{n} = os.sep",
    "X{n} = HealthCheck.too_slow",
    "X{n}: int = 2",
    "X{n}: 'int'",
    "X{n} = st.integers()",
    "X{n} = st.integers().map(lambda v: v + 1)",
    "def helper{n}(x=1):\n    return x",
    "async def helper{n}():\n    return 1",
    "from unittest import TestCase",
    "from unittest import IsolatedAsyncioTestCase",
    "class Box{n}:\n    value = 1",
    "pytestmark = [pytest.mark.slow, pytest.mark.filterwarnings('ignore')]",
    "CASES{n} = [(1, 2), (3, 4)]",
]
MODULE_REFUSED = [
    ("print(1)", "call statement"),
    ("os.getcwd()", "call statement"),
    ("1 + 1", "expression statement"),
    ("os.sep", "expression statement"),
    ("if True:\n    pass", "if statement"),
    ("for i in [1]:\n    pass", "for statement"),
    ("while False:\n    pass", "while statement"),
    ("try:\n    pass\nexcept Exception:\n    pass", "try statement"),
    ("with open('x') as f:\n    pass", "with statement"),
    ("match 1:\n    case 1:\n        pass", "match statement"),
    ("assert True", "assert statement"),
    ("y = 1\ndel y", "del statement"),
    ("global g", "global statement"),
    ("y = 1\ny += 1", "augmented assignment"),
    ("(y := 1)", "expression statement"),
    ("y = (z := 1)", "named expression"),
    ("os.x = 1", "attribute target"),
    ("d = {}\nd['a'] = 1", "subscript target"),
    ("a, b = 1, 2", "unpacking target"),
    ("a = b = 1", "chained assignment"),
    ("from os import *", "star import"),
    ("from __future__ import division", "from __future__ import division"),
    ("import json\nimport json", "second binding of json"),
    ("a = 1\na = 2", "second binding of a"),
    ("__test__ = False", "dunder name __test__"),
    ("def __getattr__(name):\n    return 1", "dunder name __getattr__"),
    ("def __dir__():\n    return []", "dunder name __dir__"),
    ("__path__ = []", "dunder name __path__"),
    ("pytest_plugins = []", "starts with pytest_"),
    ("def pytest_generate_tests(metafunc):\n    pass", "starts with pytest_"),
    ("def pytest_collection_modifyitems(items):\n    pass", "starts with pytest_"),
    ("from helper import test_x", "test name test_x bound by an import"),
    ("test_y = 1", "test name test_y bound by an assignment"),
    ("TestZ = unittest.TestCase", "test name TestZ bound by an assignment"),
    ("import os as test_os", "test name test_os bound by an import"),
    ("X = sys._getframe(1)", "call of"),
    ("X = inspect.currentframe()", "call of"),
    ("X = operator.methodcaller('update', {})", "call of"),
    ("X = pickle.loads(b'x')", "call of"),
    ("exec('x = 1')", "call statement"),
    ("X = eval('1')", "call of eval"),
    ("X = globals()", "call of globals"),
    ("X = setattr(os, 'a', 1)", "call of setattr"),
    ("X = getattr(os, 'a')", "call of getattr"),
    ("X = vars()", "call of vars"),
    ("X = open('f')", "call of open"),
    ("def helper():\n    return 1\nX = helper()", "call of helper"),
    ("class Box:\n    value = 1\nX = Box()", "call of Box"),
    ("from project import thing\nX = thing()", "call of project.thing"),
    ("X = os.sep.upper()", "call of"),
    ("def helper():\n    return 1\nX = helper", "name helper of a def used as a value"),
    ("X = undefined_name", "name undefined_name that the file does not bind"),
    ("X = [print(1)]", "call of print"),
    ("X = {**{'a': 1}}", "dictionary unpacking"),
    ("X = [*[1]]", "starred element"),
    ("X = f'{1}'", "f-string"),
    ("X = (lambda: 1)", "lambda outside"),
    ("X = [i for i in [1]]", "comprehension"),
    ("X = 10**3", "arithmetic expression"),
    ("X = ...", "ellipsis"),
    ("X = os._exit", "private attribute"),
    ("X = os.path.sep.__class__", "private attribute"),
    ("pytestmark = pytest.mark.hypothesis", "marks value that is not an allowed pytest.mark"),
    ("pytestmark = [pytest.mark.skip]", "marks value that is not an allowed pytest.mark"),
    ("pytestmark = os.sep", "marks value that is not an allowed pytest.mark"),
    ("pytestmark = pytest.mark.usefixtures(os.getcwd)", "mark argument that is not literal data"),
    ("pytestmark = pytest.mark.filterwarnings('ignore::helper.Warn')", "filterwarnings category"),
    ("import timeit\nX = timeit.timeit('1', number=1)", "which runs code given as a string"),
    ("import timeit\nX = timeit.Timer('1')", "which runs code given as a string"),
    ("import runpy\nX = runpy.run_path('x.py')", "which runs code given as a string"),
    ("import doctest\nX = doctest.testmod()", "which runs code given as a string"),
    ("import builtins\nX = builtins.exec('1')", "which runs code given as a string"),
    ("import code\nX = code.InteractiveConsole()", "which runs code given as a string"),
]

CLASS_ALLOWED = [
    '"""A docstring."""',
    "value{n} = 1",
    "value{n}: int = 2",
    "value{n}: 'int'",
    "value{n} = [1, 2]",
    "value{n} = st.integers()",
    "def helper{n}(self, x=1, *, y=2):\n    return x",
    "async def helper{n}(self):\n    return 1",
    "@staticmethod\ndef helper{n}():\n    return 1",
    "@classmethod\ndef helper{n}(cls):\n    return 1",
    "pytestmark = pytest.mark.slow",
    "class Inner{n}:\n    value = 1",
]
CLASS_REFUSED = [
    ("__test__ = False", "dunder name __test__"),
    ("def __init__(self):\n    pass", "def of dunder name __init__"),
    ("def __dir__(self):\n    return []", "def of dunder name __dir__"),
    ("def __del__(self):\n    pass", "def of dunder name __del__"),
    ("def __getattr__(self, n):\n    return 1", "def of dunder name __getattr__"),
    ("def __new__(cls):\n    return object.__new__(cls)", "def of dunder name __new__"),
    ("def __getattribute__(self, n):\n    return 1", "def of dunder name __getattribute__"),
    ("pass", "pass statement"),
    ("import os", "import in a class body"),
    ("print(1)", "call statement"),
    ("if True:\n    pass", "if statement"),
    ("a = b = 1", "chained assignment"),
    ("value = print(1)", "call of print"),
    ("test_value = 1", "test name test_value bound by an assignment"),
    ("pytest_value = 1", "starts with pytest_"),
    ("value = 1\nvalue = 2", "second binding of value"),
    ("pytestmark = pytest.mark.hypothesis", "marks value that is not an allowed pytest.mark"),
    ("@functools.wraps(print)\ndef helper(self):\n    pass", "decorator"),
    ("@staticmethod()\ndef helper():\n    pass", "decorator staticmethod"),
]

DECORATORS_ALLOWED = [
    "pytest.mark.slow",
    "pytest.mark.slow()",
    "pytest.mark.usefixtures('a', 'b')",
    "pytest.mark.parametrize('x', [1, 2])",
    "pytest.mark.parametrize('x,y', [(1, 2), pytest.param(3, 4, id='a', marks=pytest.mark.slow)], ids=['a', 'b'])",
    "pytest.mark.parametrize(argnames='x', argvalues=[1], indirect=False)",
    "pytest.mark.filterwarnings('ignore::DeprecationWarning')",
    "pytest.mark.parametrize('x', [pytest.param(1, marks=[pytest.mark.slow, pytest.mark.tag('a', n=1)])])",
    "given(st.integers())",
    "given(x=st.integers().map(lambda v: v + 1))",
    "given(st.lists(st.integers().filter(lambda v: v > 0)))",
    "given(st.integers().flatmap(lambda v: st.just(v)))",
    "given(st.integers().map(int))",
    "given(st.builds(dict, a=st.integers()))",
    "given(st.builds(lambda a: a, st.integers()))",
    "settings(max_examples=5, deadline=None, suppress_health_check=[HealthCheck.too_slow])",
    "example(1)",
    "example(x=1, y='a')",
]
DECORATORS_REFUSED = [
    ("pytest.mark.skip", "decorator pytest.mark.skip"),
    ("pytest.mark.skip(reason='x')", "decorator pytest.mark.skip"),
    ("pytest.mark.skipif(True, reason='x')", "decorator pytest.mark.skipif"),
    ("pytest.mark.xfail", "decorator pytest.mark.xfail"),
    ("pytest.mark.hypothesis", "decorator pytest.mark.hypothesis"),
    ("pytest.mark.parametrize('x', [1], ids=str)", "ids that is not literal data"),
    ("pytest.mark.parametrize('x', [print(1)])", "parametrize argvalue that is not literal data"),
    ("pytest.mark.parametrize(['x'], [1], bad=1)", "parametrize keyword bad"),
    ("pytest.mark.slow(print(1))", "mark argument that is not literal data"),
    ("pytest.mark.usefixtures(os.getcwd)", "mark argument that is not literal data"),
    ("pytest.mark.usefixtures(local_helper)", "mark argument that is not literal data"),
    ("pytest.mark.slow(project_decorator)", "mark argument that is not literal data"),
    ("pytest.mark.slow(HealthCheck.too_slow)", "mark argument that is not literal data"),
    ("pytest.mark.slow(key=os.sep)", "mark argument that is not literal data"),
    ("pytest.mark.parametrize('x', [os.sep])", "parametrize argvalue that is not literal data"),
    ("pytest.mark.parametrize('x', [pytest.param(os.sep)])", "pytest.param value that is not literal data"),
    ("pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.slow(os.getcwd))])", "mark argument that is not literal data"),
    ("pytest.mark.parametrize('x', Local)", "parametrize argvalues that are not literal data"),
    ("given(st.integers().map(lambda v, _=print(1): v))", "default value that is not literal data"),
    ("given(st.integers().map(lambda v, *, k=print(1): v))", "default value that is not literal data"),
    ("given(st.integers().map(print, 1))", "needs exactly one positional callable"),
    ("given(st.integers().map(lambda v: v, key=1))", "needs exactly one positional callable"),
    ("given(st.integers().map(os.getcwd))", "callable argument"),
    ("given(st.lists(lambda v: v))", "lambda outside"),
    ("given(st.just(lambda: 1))", "lambda outside"),
    ("given(...)", "ellipsis"),
    ("given(x=...)", "ellipsis"),
    ("given", "hypothesis.given without arguments"),
    ("given(st.integers(), *[1])", "starred argument"),
    ("given(**{'x': st.integers()})", "keyword unpacking"),
    ("given(st.from_type('int'))", "from_type with an argument"),
    ("given(st.from_type(Local))", "from_type with an argument"),
    ("given(os.getcwd())", "call of os.getcwd"),
    ("given(st.composite())", "call of hypothesis.strategies.composite"),
    ("given(st.recursive(st.integers(), lambda s: s))", "call of hypothesis.strategies.recursive"),
    ("given(st.deferred(lambda: st.integers()))", "call of hypothesis.strategies.deferred"),
    ("given(st.data())", "call of hypothesis.strategies.data"),
    ("given(st.shared(st.integers()))", "call of hypothesis.strategies.shared"),
    ("settings(1)", "keyword arguments only"),
    ("settings", "keyword arguments only"),
    ("settings(database=make_db())", "make_db"),
    ("example(print(1))", "not literal data"),
    ("example(x=[print(1)])", "not literal data"),
    ("example", "without arguments"),
    ("pytest.yield_fixture", "decorator pytest.yield_fixture"),
    ("pytest.fixture(scope=make())", "pytest.fixture argument that is not literal data"),
    ("pytest.fixture('x')", "positional arguments"),
    ("pytest.fixture(bogus=1)", "pytest.fixture keyword bogus"),
    ("pytest.fixture(ids=print)", "pytest.fixture argument that is not literal data"),
    ("pytest.fixture\n@pytest.mark.slow", "combined with another decorator"),
    ("pytest.fixture\n@pytest.fixture", "combined with another decorator"),
    ("pytest.mark.filterwarnings('ignore::helper.Warn')", "filterwarnings category that is not a builtin"),
    ("pytest.mark.filterwarnings('error:msg:os.Warning')", "filterwarnings category that is not a builtin"),
    ("pytest.mark.filterwarnings('ignore::Deprecation Warning')", "filterwarnings category that is not a builtin"),
    ("pytest.mark.filterwarnings(1)", "filterwarnings argument that is not a string"),
    ("st.composite()", "composite called"),
    ("functools.wraps(print)", "decorator functools.wraps"),
    ("local_decorator", "not imported from a library"),
    ("project_decorator", "decorator project.project_decorator"),
    ("unknown.deco", "not imported from a library"),
    ("os.getcwd", "decorator os.getcwd"),
    ("staticmethod", "outside a class body"),
    ("hypothesis.reproduce_failure('1', b'')", "decorator hypothesis.reproduce_failure"),
]

DEFAULTS_ALLOWED = ["1", "'s'", "None", "True", "[1, 2]", "(1, 'a')", "{'k': 1}", "-1", "1+2j", "b'x'",
                    "{1, 2}"]
DEFAULTS_REFUSED = [
    ("print(1)", "print"), ("os.getcwd()", "os.getcwd"), ("os", "literal"), ("[print(1)]", "literal"),
    ("1 + 1", "literal"), ("...", "literal"), ("lambda: 1", "literal"), ("f'{1}'", "literal"),
    ("-print(1)", "literal"), ("[i for i in [1]]", "literal"), ("sys._getframe(1)", "literal"),
    ("int", "literal"), ("{**{}}", "literal"), ("(yield)", "literal"),
]

ANNOTATIONS_ALLOWED = [
    "int", "'int'", "None", "list[int]", "dict[str, list[int]]", "typing.Optional[int]", "int | None",
    "typing.Callable[[int], str]", "os.PathLike", "tuple[int, ...]", "typing.Literal['a', 1]",
    "'print(1)'",  # a string constant is not evaluated at import time
]
ANNOTATIONS_REFUSED = [
    ("int()", "annotation Call"), ("(lambda: int)", "annotation Lambda"), ("print(1)", "annotation Call"),
    ("Local[int]", "subscript of a class"), ("[print(1)]", "annotation List"), ("1", "not a string or None"),
    ("typing.Optional[print(1)]", "annotation Call"),
    ("int | print(1)", "annotation Call"), ("os.getcwd()", "annotation Call"),
    ("f'{1}'", "annotation JoinedStr"),
]

CLASS_STATEMENT_ALLOWED = [
    "class TestA{n}:\n    value = 1",
    "class TestA{n}(object):\n    value = 1",
    "class TestA{n}(unittest.TestCase):\n    value = 1",
    "class TestA{n}(unittest.IsolatedAsyncioTestCase):\n    value = 1",
    "@pytest.mark.slow\nclass TestA{n}:\n    value = 1",
    "@pytest.mark.parametrize('x', [1])\nclass TestA{n}:\n    value = 1",
    "class TestA{n}:\n    '''doc'''\n    class Inner:\n        value = 1",
]
CLASS_STATEMENT_REFUSED = [
    ("class Base:\n    value = 1\nclass TestA(Base):\n    value = 1", "base class"),
    ("class TestA(object, object):\n    value = 1", "more than one base"),
    ("class TestA(metaclass=type):\n    value = 1", "class keyword"),
    ("class TestA(object, x=1):\n    value = 1", "class keyword"),
    ("class TestA(os.PathLike):\n    value = 1", "base class"),
    ("class TestA(unittest.TestCase, object):\n    value = 1", "more than one base"),
    ("class TestA(project.Base):\n    value = 1", "base class"),
    ("@given(st.integers())\nclass TestA:\n    value = 1", "class decorator"),
    ("@pytest.fixture\nclass TestA:\n    value = 1", "class decorator"),
    ("@pytest.mark.skip\nclass TestA:\n    value = 1", "decorator pytest.mark.skip"),
    ("class TestA[T]:\n    value = 1", "type parameters"),
]


def numbered(snippets):
    return [s.replace("{n}", str(i)) for i, s in enumerate(snippets)]


@st.composite
def allowed_sources(draw):
    """A source that mixes allowed constructs of every row; the allowlist must accept it."""
    context = draw(st.sampled_from(["module", "class", "decorator", "default", "annotation", "class-stmt"]))
    n = draw(st.integers(0, 5))
    if context == "module":
        picks = draw(st.lists(st.sampled_from(MODULE_ALLOWED), min_size=1, max_size=4, unique=True))
        body = "\n".join(p.replace("{n}", str(i)) for i, p in enumerate(picks))
        return HEADER + body + TAIL
    if context == "class":
        picks = draw(st.lists(st.sampled_from(CLASS_ALLOWED), min_size=1, max_size=4, unique=True))
        body = "\n".join(p.replace("{n}", str(i)) for i, p in enumerate(picks))
        return HEADER + "class TestA:\n" + textwrap.indent(body, "    ") + "\n    def test_a(self):\n        pass\n"
    if context == "decorator":
        picks = draw(st.lists(st.sampled_from(DECORATORS_ALLOWED), min_size=1, max_size=3, unique=True))
        return HEADER + "\n".join("@" + p for p in picks) + "\ndef test_a(x=1, y=2):\n    pass\n"
    if context == "default":
        picks = draw(st.lists(st.sampled_from(DEFAULTS_ALLOWED), min_size=1, max_size=3))
        args = ", ".join(f"p{i}={p}" for i, p in enumerate(picks))
        return HEADER + f"def test_a({args}, *, k={draw(st.sampled_from(DEFAULTS_ALLOWED))}):\n    pass\n"
    if context == "annotation":
        picks = draw(st.lists(st.sampled_from(ANNOTATIONS_ALLOWED), min_size=1, max_size=3))
        args = ", ".join(f"p{i}: {p}" for i, p in enumerate(picks))
        return HEADER + f"def test_a({args}) -> {draw(st.sampled_from(ANNOTATIONS_ALLOWED))}:\n    pass\n"
    pick = draw(st.sampled_from(CLASS_STATEMENT_ALLOWED)).replace("{n}", str(n))
    return HEADER + pick + "\n\n\ndef test_a():\n    pass\n"


@st.composite
def refused_sources(draw):
    """A source with exactly one refused construct (and the text its reason must hold)."""
    context = draw(st.sampled_from(["module", "class", "decorator", "default", "annotation", "class-stmt"]))
    prefix = "from unittest import TestCase\n"  # a harmless allowed statement before the fault
    if context == "module":
        snippet, words = draw(st.sampled_from(MODULE_REFUSED))
        header = HEADER + "import sys\nimport inspect\nimport operator\nimport pickle\nimport functools\n"
        if snippet.startswith("from __future__"):
            return snippet + "\n" + TAIL, words
        return header + snippet + TAIL, words
    if context == "class":
        snippet, words = draw(st.sampled_from(CLASS_REFUSED))
        return (HEADER + "import functools\nclass TestA:\n" + textwrap.indent(snippet, "    ")
                + "\n    def test_a(self):\n        pass\n"), words
    if context == "decorator":
        snippet, words = draw(st.sampled_from(DECORATORS_REFUSED))
        extra = ("import functools\nimport hypothesis\ndef local_helper(v):\n    return v\n"
                 "def local_decorator(f):\n    return f\nclass Local:\n    value = 1\n"
                 "from project import project_decorator, make, make_db\n")
        return HEADER + extra + f"@{snippet}\ndef test_a(x=1):\n    pass\n", words
    if context == "default":
        snippet, _words = draw(st.sampled_from(DEFAULTS_REFUSED))
        form = draw(st.sampled_from(["positional", "keyword-only", "lambda"]))
        if form == "positional":
            return HEADER + "import sys\n" + f"def test_a(x={snippet}):\n    pass\n", "default value"
        if form == "keyword-only":
            return HEADER + "import sys\n" + f"def test_a(*, x={snippet}):\n    pass\n", "default value"
        return (HEADER + "import sys\n" + f"S = st.integers().map(lambda v, _={snippet}: v)\n" + TAIL,
                "default value")
    if context == "annotation":
        snippet, words = draw(st.sampled_from(ANNOTATIONS_REFUSED))
        target = draw(st.sampled_from(["arg", "return", "module"]))
        local = "class Local:\n    value = 1\n"
        if target == "arg":
            return HEADER + local + f"def test_a(x: {snippet}):\n    pass\n", words
        if target == "return":
            return HEADER + local + f"def test_a() -> {snippet}:\n    pass\n", words
        return HEADER + local + f"Y: {snippet} = 1\n" + TAIL, words
    snippet, words = draw(st.sampled_from(CLASS_STATEMENT_REFUSED))
    return HEADER + snippet + "\n\n\ndef test_a():\n    pass\n", words


# Feature: hardener, Property 25: The import-time allowlist accepts only the constructs it names
@PURE
@given(allowed_sources())
def test_property_25_every_allowed_construct_is_accepted(source):
    assert fault(source) is None, source


# Feature: hardener, Property 25: The import-time allowlist accepts only the constructs it names
@PURE
@given(refused_sources())
def test_property_25_every_refused_construct_is_refused_and_named(case):
    source, words = case
    found = fault(source)
    assert found is not None, source
    line, construct = found
    assert 1 <= line <= len(source.splitlines()) + 1 and isinstance(construct, str)
    assert words in construct, (found, source)


# Feature: hardener, Property 25: The import-time allowlist accepts only the constructs it names
@PURE
@given(st.text(max_size=300))
def test_property_25_is_total_and_deterministic_on_any_text(text):
    first = fault(text)
    assert first == fault(text)
    assert first is None or (isinstance(first[0], int) and isinstance(first[1], str))


# Feature: hardener, Property 25: The import-time allowlist accepts only the constructs it names
@PURE
@given(st.sampled_from(MODULE_REFUSED),
       st.sampled_from(["", "x = 1\n", "import os\n"]))
def test_property_25_a_function_body_may_hold_every_refused_module_construct(row, before):
    snippet, _words = row
    body = textwrap.indent(snippet, "    ")
    source = before + "def test_a():\n" + body + "\n"
    try:
        compile(source, "<t>", "exec")
    except SyntaxError:
        return  # e.g. a bare ``global`` or ``del`` fragment that is not valid inside a function
    assert fault(source) is None, source


# ---------------------------------------------------------------------------
# examples
# ---------------------------------------------------------------------------


def test_every_name_of_allowed_strategies_has_an_accepted_call():
    calls = {
        "integers": "st.integers()", "floats": "st.floats(allow_nan=False)", "booleans": "st.booleans()",
        "text": "st.text(max_size=5)", "characters": "st.characters()", "binary": "st.binary()",
        "none": "st.none()", "just": "st.just(1)", "sampled_from": "st.sampled_from([1, 2])",
        "one_of": "st.one_of(st.integers(), st.none())", "lists": "st.lists(st.integers(), max_size=3)",
        "tuples": "st.tuples(st.integers(), st.text())", "sets": "st.sets(st.integers())",
        "frozensets": "st.frozensets(st.integers())",
        "dictionaries": "st.dictionaries(st.text(), st.integers())",
        "fixed_dictionaries": "st.fixed_dictionaries({'a': st.integers()})",
        "from_regex": "st.from_regex('a+')", "decimals": "st.decimals()", "fractions": "st.fractions()",
        "dates": "st.dates()", "times": "st.times()", "datetimes": "st.datetimes()",
        "timedeltas": "st.timedeltas()", "uuids": "st.uuids()", "from_type": "st.from_type(int)",
        "builds": "st.builds(dict, a=st.integers())",
    }
    assert set(calls) == set(T.ALLOWED_STRATEGIES) and len(T.ALLOWED_STRATEGIES) == 26
    for name, call in calls.items():
        assert fault(HEADER + f"X = {call}\n" + TAIL) is None, name


def test_a_strategy_that_the_table_does_not_name_is_refused():
    for name in ("recursive", "deferred", "data", "shared", "composite", "randoms", "functions",
                 "permutations", "emails", "iterables", "runner", "register_type_strategy"):
        assert fault(HEADER + f"X = st.{name}()\n" + TAIL) is not None, name


def test_strategy_methods_take_exactly_one_callable_and_only_on_a_strategy():
    library_callable = (HEADER + "def f(v):\n    return v\n"
                        "S = st.integers().map(f).filter(lambda v: v).flatmap(st.just)\n" + TAIL)
    assert fault(library_callable) is not None  # st.just is a library function, not an admitted callable
    ok = HEADER + "def f(v):\n    return v\nS = st.integers().map(f).filter(lambda v: v).map(str)\n" + TAIL
    assert fault(ok) is None
    for bad in ("X = [1].map(lambda v: v)", "X = os.sep.map(lambda v: v)", "X = (1).filter(print)"):
        assert fault(HEADER + bad + "\n" + TAIL) is not None, bad
    chained = HEADER + "S = st.integers()\nT = S.map(lambda v: v)\n" + TAIL
    assert fault(chained) is None  # a name bound to a strategy is a strategy


def test_the_forms_that_the_review_rounds_found_are_each_refused_by_their_row():
    cases = {
        "sys._getframe write": "import sys\nsys._getframe(1).f_globals['test_x'] = 1\n",
        "f_locals write": "import sys\nsys._getframe(1).f_locals['test_x'] = 1\n",
        "inspect.currentframe": "import inspect\nF = inspect.currentframe()\n",
        "dict.update(frame.f_globals)": "import sys\ndict.update(sys._getframe(0).f_globals, {})\n",
        "methodcaller": "import operator\nX = operator.methodcaller('update', {})\n",
        "keyword-only default": "def test_a(*, x=print('side effect')):\n    pass\n",
        "generator using _getframe(1)": ("import sys\n\n\ndef gen():\n    sys._getframe(1)\n    yield 1\n\n\n"
                                         "X = list(gen())\n"),
        "pickle.loads": "import pickle\nX = pickle.loads(b'cos\\nsystem\\n.')\n",
        "module __getattr__": "def __getattr__(name):\n    raise AttributeError(name)\n",
    }
    for label, body in cases.items():
        assert fault(body + TAIL) is not None, label


def test_an_imported_class_under_a_new_name_is_the_identity_checks_to_refuse():
    # No row of the table refuses ``Alias = helper.OldCase`` (the name does not start with test and
    # the value is an attribute chain on an imported module). H14 leaves it to the identity check
    # (``compare_collection``), which sees ``tests/test_new.py::Alias::test_old`` in the collection.
    assert fault("import helper\nAlias = helper.OldCase\n" + TAIL) is None
    assert fault("import helper\nTestAlias = helper.OldCase\n" + TAIL) is not None


def test_a_def_of_the_file_is_an_allowed_callable_argument_and_a_future_import_is_first():
    helper = HEADER + "def helper(v):\n    return v\n\n\n@given(st.integers().map(helper))\ndef test_a(x):\n    pass\n"
    assert fault(helper) is None
    assert fault("from __future__ import annotations\n" + HEADER + TAIL) is None


def test_function_bodies_are_free():
    body = ("import sys\n\n\ndef test_a():\n    sys._getframe(1).f_globals['x'] = 1\n    exec('1')\n"
            "    globals()['y'] = 2\n    if True:\n        pass\n")
    assert fault(body) is None


def test_source_that_does_not_parse_is_a_fault_at_line_one():
    assert fault("def (:") == (1, "source that does not parse")
    assert fault("\x00") is not None
    assert fault("") is None


def test_the_first_fault_in_source_order_is_the_one_returned():
    source = "import os\nx = print(1)\ny = eval('1')\n"
    assert fault(source) == (2, "call of print")


def test_a_relative_import_binds_a_name_but_never_a_library_chain_or_callee():
    assert fault("from . import helper\nX = helper\n" + TAIL) is None
    assert fault("from . import helper\nX = helper.attr\n" + TAIL) is not None
    assert fault("from . import helper\nX = helper()\n" + TAIL) is not None
    assert fault("from . import helper\n@helper\ndef test_a():\n    pass\n") is not None


def test_a_dunder_or_pytest_hook_name_is_refused_for_every_binding_kind():
    for name in ("__all__", "__x__", "__test__"):
        assert fault(f"{name} = 1\n" + TAIL) is not None
        assert fault(f"def {name}():\n    pass\n" + TAIL) is not None
        assert fault(f"class {name}:\n    value = 1\n" + TAIL) is not None
    for name in ("pytest_plugins", "pytest_runtest_call", "pytest_x"):
        assert fault(f"{name} = 1\n" + TAIL) is not None
        assert fault(f"class {name}:\n    value = 1\n" + TAIL) is not None
    assert fault("class TestA:\n    pytest_generate_tests = 1\n    def test_a(self):\n        pass\n") is not None
    assert fault("class TestA:\n    def pytest_generate_tests(self, metafunc):\n        pass\n"
                 "    def test_a(self):\n        pass\n") is not None


def test_the_unittest_base_names_may_bind_but_no_other_test_named_import_may():
    assert fault("from unittest import TestCase\n" + TAIL) is None
    assert fault("from unittest import TestCase as TestBase\n" + TAIL) is None
    assert fault("from unittest.mock import TestCase\n" + TAIL) is not None
    assert fault("from unittest import TestLoader\n" + TAIL) is not None
    assert fault("from unittest import skip as test_skip\n" + TAIL) is not None


# ---------------------------------------------------------------------------
# the callee review and the version pin
# ---------------------------------------------------------------------------


def test_the_installed_pytest_and_hypothesis_are_the_versions_that_the_review_read():
    for package, version in T.REVIEWED_VERSIONS.items():
        assert metadata.version(package) == version, (
            f"{package} {metadata.version(package)} is installed but importtime.CALLEE_REVIEW "
            f"was read against {version}: review each allowed callee again, then update the pin")


def test_every_allowed_decorator_and_callee_has_a_review_note_with_version_file_and_finding():
    wanted = {
        "pytest.mark.<name>", "pytest.param", "pytest.fixture", "<DATA_CONSTRUCTORS>", "hypothesis.given",
        "hypothesis.settings", "hypothesis.example", "hypothesis.strategies.composite",
        "builtins.staticmethod", "builtins.classmethod", "hypothesis.strategies.<ALLOWED_STRATEGIES>",
        "hypothesis.strategies.builds", "<strategy>.map", "<strategy>.filter", "<strategy>.flatmap",
    }
    assert wanted <= set(T.CALLEE_REVIEW)
    for name, (version, file, finding) in T.CALLEE_REVIEW.items():
        if version.startswith("python "):
            assert name == "<DATA_CONSTRUCTORS>", name
        else:
            assert version.split()[1] in T.REVIEWED_VERSIONS.values(), name
        assert file and len(finding) > 20, name
    assert set(T.ALLOWED_DECORATORS) <= set(T.CALLEE_REVIEW) | {"pytest.mark.<name>"}


def test_the_module_docstring_states_that_the_allowlist_is_not_proven_sound_by_itself():
    assert "not proven sound by itself" in T.__doc__


def test_the_reviewed_files_exist_in_the_installed_packages():
    import hypothesis
    import pytest as _pytest

    from pathlib import Path

    roots = {"pytest 9.2.0": Path(_pytest.__file__).parent.parent,
             "hypothesis 6.150.0": Path(hypothesis.__file__).parent.parent}
    for name, (version, files, _finding) in T.CALLEE_REVIEW.items():
        if files.startswith("(") or version not in roots:
            continue
        for rel in files.split(", "):
            assert (roots[version] / rel).is_file(), (name, rel)


# ---------------------------------------------------------------------------
# B1: a mark returns a single callable argument, which Python then applies as the decorator
# ---------------------------------------------------------------------------

B1_FORMS = [
    # the reviewer's gadget: usefixtures(timeit.timeit) evaluates to timeit.timeit, called with the def
    "import timeit\n\nimport pytest\n\n\n@pytest.mark.usefixtures(timeit.timeit)\ndef payload():\n    pass\n",
    # a project decorator applied through the same path
    "import pytest\n\nimport helper\n\n\n@pytest.mark.usefixtures(helper.deco)\ndef test_a():\n    pass\n",
    "import pytest\n\nimport helper\n\n\n@pytest.mark.slow(helper.deco)\nclass TestA:\n    def test_a(self):\n        pass\n",
    "import pytest\n\nimport helper\n\n\n@pytest.mark.anything(x=helper.deco)\ndef test_a():\n    pass\n",
    # the marks= form of pytest.param
    "import timeit\n\nimport pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.slow(timeit.timeit))])\n"
    "def test_a(x):\n    pass\n",
    "import timeit\n\nimport pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(1, marks=[pytest.mark.slow(timeit.timeit)])])\n"
    "def test_a(x):\n    pass\n",
    # pytestmark, the mark binding without a decorator
    "import timeit\n\nimport pytest\n\npytestmark = pytest.mark.usefixtures(timeit.timeit)\n",
    "import timeit\n\nimport pytest\n\n\nclass TestA:\n    pytestmark = [pytest.mark.slow(timeit.timeit)]\n\n    def test_a(self):\n        pass\n",
]


@pytest.mark.parametrize("source", B1_FORMS)
def test_b1_a_mark_with_an_argument_that_is_not_literal_data_is_refused_in_every_form(source):
    found = fault(source)
    assert found is not None and found[1] == "mark argument that is not literal data", (found, source)


def test_b1_a_mark_with_literal_arguments_is_still_accepted_in_every_form():
    for source in [
        "import pytest\n\n\n@pytest.mark.usefixtures('tmp_path', 'monkeypatch')\ndef test_a(tmp_path):\n    pass\n",
        "import pytest\n\n\n@pytest.mark.filterwarnings('ignore::DeprecationWarning')\nclass TestA:\n"
        "    def test_a(self):\n        pass\n",
        "import pytest\n\n\n@pytest.mark.timeout(5, method='thread')\ndef test_a():\n    pass\n",
        "import pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(1, marks=[pytest.mark.slow, pytest.mark.tag('a')])])\n"
        "def test_a(x):\n    pass\n",
        "import pytest\n\npytestmark = [pytest.mark.slow, pytest.mark.filterwarnings('ignore')]\n\n\ndef test_a():\n    pass\n",
        "import pytest\n\npytestmark = pytest.mark.parametrize('x', [1, 2])\n\n\ndef test_a(x):\n    pass\n",
    ]:
        assert fault(source) is None, source


@pytest.mark.parametrize("source,words", [
    # parametrize argvalues: literal data and pytest.param only, never an object of a library or the file
    ("import os\nimport pytest\n\n\n@pytest.mark.parametrize('x', [os.sep])\ndef test_a(x):\n    pass\n",
     "parametrize argvalue that is not literal data or pytest.param"),
    ("import timeit\nimport pytest\n\n\n@pytest.mark.parametrize('x', [timeit.timeit])\ndef test_a(x):\n    pass\n",
     "parametrize argvalue that is not literal data or pytest.param"),
    ("import helper\nimport pytest\n\n\n@pytest.mark.parametrize('x', helper.CASES)\ndef test_a(x):\n    pass\n",
     "parametrize argvalues that are not literal data"),
    ("import pytest\nimport hypothesis.strategies as st\n\nS = st.integers()\n\n\n"
     "@pytest.mark.parametrize('x', S)\ndef test_a(x):\n    pass\n", "parametrize argvalues that are not literal data"),
    ("import os\nimport pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(os.sep)])\ndef test_a(x):\n    pass\n",
     "pytest.param value that is not literal data"),
    ("import pytest\n\n\n@pytest.mark.parametrize(*['x', [1]])\ndef test_a(x):\n    pass\n", "starred argument"),
    ("import pytest\n\npytestmark = pytest.mark.parametrize('x', [print])\n", "parametrize argvalue"),
])
def test_b1_parametrize_takes_only_fully_allowlisted_arguments(source, words):
    found = fault(source)
    assert found is not None and words in found[1], (found, source)


def test_b1_a_wrapped_attribute_spoof_cannot_be_written_at_import():
    # Pytest's location and the judge's code object both follow ``__wrapped__``; no allowed
    # construct can set it, and the gadget that could (B1) is refused.
    spoofs = [
        "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n\n\ntest_b.__wrapped__ = test_a\n",
        "import timeit\nimport sys\n\nimport pytest\n\n\n@pytest.mark.usefixtures(timeit.timeit)\ndef payload():\n"
        "    module = sys.modules[__name__]\n    module.test_b.__wrapped__ = module.test_a\n",
    ]
    assert fault(spoofs[0]) == (9, "attribute target")
    assert fault(spoofs[1]) == (7, "mark argument that is not literal data")


def test_the_review_note_of_the_marks_names_the_return_the_argument_path():
    note = T.CALLEE_REVIEW["pytest.mark.<name>"][2]
    assert "RETURNS THE ARGUMENT ITSELF" in note and "literal data" in note
    assert "it calls no argument and reads no frame" not in note  # the first note, which missed it
    assert "never one of its arguments" in T.CALLEE_REVIEW["hypothesis.given"][2]
    assert "never one of the keyword values" in T.CALLEE_REVIEW["hypothesis.settings"][2]


# ---------------------------------------------------------------------------
# m1: pytestmark is read by pytest, so it takes only allowed marks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", [
    "import pytest\n\npytestmark = pytest.mark.hypothesis\n",
    "import pytest\n\npytestmark = [pytest.mark.slow, pytest.mark.hypothesis]\n",
    "import pytest\n\npytestmark = (pytest.mark.skip,)\n",
    "import pytest\n\npytestmark = pytest.mark.xfail(reason='x')\n",
    "import pytest\n\npytestmark: list = [pytest.mark.skipif(True, reason='x')]\n",
    "import pytest\n\n\nclass TestA:\n    pytestmark = pytest.mark.hypothesis\n\n    def test_a(self):\n        pass\n",
    "import os\nimport pytest\n\npytestmark = os.sep\n",
    "import pytest\n\nm = pytest.mark.hypothesis\npytestmark = m\n",
    "import pytest\n\npytestmark = 1\n",
])
def test_m1_pytestmark_takes_only_marks_of_the_allowlist(source):
    found = fault(source)
    assert found is not None and found[1] == "marks value that is not an allowed pytest.mark", (found, source)


# ---------------------------------------------------------------------------
# M2: accepted sources run under a profiler: no def, async def or lambda of the file runs
# ---------------------------------------------------------------------------

EXEC_HEADER = (
    "import typing\nimport unittest\n\nimport pytest\nimport hypothesis.strategies as st\n"
    "from hypothesis import HealthCheck, example, given, settings\n\n"
)
HAND_SOURCES = {
    "tests/test_hand_one.py": EXEC_HEADER + '''pytestmark = [pytest.mark.slow, pytest.mark.filterwarnings("ignore")]
CASES = [(1, 2), (3, 4)]
NUMBERS = st.integers(0, 9).map(lambda v: v * 2).filter(lambda v: v < 100)


def double(v):
    return v * 2


@st.composite
def pairs(draw):
    return (draw(st.integers()), draw(st.integers()))


@pytest.mark.parametrize("a,b", CASES)
def test_cases(a, b):
    assert a < b


@pytest.mark.parametrize("number", [1, 2], ids=["a", "b"])
@pytest.mark.parametrize("x", [1, pytest.param(2, id="two", marks=[pytest.mark.slow])])
def test_params(x: int, number: int) -> None:
    assert x and number


@settings(max_examples=3, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(NUMBERS, st.builds(double, st.integers()), st.builds(lambda a: a, st.text()))
@example(2, 4, "x")
def test_given(n, d, t):
    assert n % 2 == 0


@given(st.integers().flatmap(lambda v: st.just(v)), st.lists(st.integers().map(int), max_size=2))
def test_flat(v, xs):
    assert isinstance(xs, list)


async def test_async_plain():
    assert True
''',
    "tests/test_hand_two.py": EXEC_HEADER + '''@pytest.mark.usefixtures("tmp_path")
class TestBox:
    """A test class with every allowed class-body row."""
    pytestmark = pytest.mark.slow
    size: int = 3
    label: "str"
    strategy = st.sampled_from([1, 2]).map(lambda v: v + 1)

    @staticmethod
    def helper(x=1):
        return x

    @classmethod
    def make(cls, *, y=2):
        return y

    def test_one(self, tmp_path: typing.Optional[str]) -> None:
        assert tmp_path is not None

    class TestInner:
        def test_inner(self):
            assert True


class CaseTests(unittest.TestCase):
    value = [1, 2]

    def test_case(self):
        self.assertTrue(True)

    def helper(self, z=(1, "a")):
        return z
''',
}


def with_sentinel(source: str, marker) -> str:
    """``source`` with a def whose body writes ``marker``: it must never run during collection."""
    return source + f"\n\ndef rr_sentinel():\n    open({str(marker)!r}, 'w').close()\n"


def test_m2_hand_examples_run_no_code_of_the_file_during_import_and_collection(tmp_path):
    marker = tmp_path / "sentinel-ran"
    files = {rel: with_sentinel(text, marker) for rel, text in HAND_SOURCES.items()}
    for rel, text in files.items():
        assert fault(text) is None, rel
    trace, record = world.traced_collect(files, tuple(files))
    assert trace["exit"] == 0, trace
    assert trace["imported"] == sorted(rel.rsplit("/", 1)[1] for rel in files)
    assert trace["calls"] == [], trace["calls"]
    assert trace["code"] == [], trace["code"]
    assert not marker.exists()
    from redrabbit.hardener import attempt as A
    from redrabbit.hardener import collection as C

    listing = A.listed_tests({rel: text.encode("utf-8") for rel, text in files.items()})
    assert isinstance(C.compare_collection(listing, record, list(files)), C.Seal)


def test_m2_the_profiler_sees_a_def_of_the_file_that_runs_at_import(tmp_path):
    # The positive control: the B1 gadget (refused by the allowlist) runs ``payload`` at import,
    # and the profiler of the executable property records it.
    marker = tmp_path / "sentinel-ran"
    source = with_sentinel(B1_FORMS[0].replace("    pass\n", "    return 1\n"), marker)
    trace, _record = world.traced_collect({"tests/test_b1.py": source}, ("tests/test_b1.py",))
    assert ["test_b1.py", "payload", 6] in trace["calls"]  # co_firstlineno: the decorator line
    assert not marker.exists()


def test_r2_the_audit_hook_sees_code_given_as_a_string_that_runs_at_import(tmp_path):
    # The positive control of the audit hook (fix round 2): timeit compiles and runs its string in
    # timeit's own frames, so the profiler of the file's functions sees nothing; the audit hook
    # sees the compile and exec events that the module code of the file caused, and the write.
    marker = tmp_path / "string-ran"
    source = ("import timeit\n\nRAN = timeit.timeit(\"open(MARKER, 'w').close()\", number=1, "
              f"globals={{'MARKER': {str(marker)!r}}})\n\n\ndef test_a():\n    assert True\n")
    assert fault(source) == (3, "call of timeit.timeit, which runs code given as a string")
    trace, _record = world.traced_collect({"tests/test_timeit.py": source}, ("tests/test_timeit.py",))
    assert trace["calls"] == []
    events = {(event, caller) for event, _what, caller, _name in trace["code"]}
    assert {("compile", "timeit.py"), ("exec", "timeit.py")} <= events, trace["code"]
    assert any(e == "open" and what == str(marker) for e, what, _c, _n in trace["code"]), trace["code"]
    assert marker.exists()  # it did run: only the allowlist keeps such a file out


GEN_PACKAGE = {
    "tests/__init__.py": "",
    "tests/sub.py": "thing = 1\n",
    **{f"tests/helper{n}.py": "value = 1\n" for n in range(6)},
}


# Feature: hardener, Property 25: The import-time allowlist accepts only the constructs it names
@settings(max_examples=12, deadline=None)
@given(st.lists(allowed_sources(), min_size=1, max_size=5))
def test_property_25_an_accepted_source_runs_no_code_of_its_own_under_real_collection(sources):
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(prefix="rr-harden-sentinel-") as folder:
        marker = Path(folder) / "sentinel-ran"
        new = {f"tests/test_gen_{i}.py": with_sentinel(text, marker) for i, text in enumerate(sources)}
        for rel, text in new.items():
            assert fault(text) is None, (rel, text)
        trace, _record = world.traced_collect({**GEN_PACKAGE, **new}, tuple(new))
        assert trace["imported"] == sorted(rel.rsplit("/", 1)[1] for rel in new), trace
        assert trace["calls"] == [], (trace["calls"], sources)
        assert trace["code"] == [], (trace["code"], sources)
        assert not marker.exists()


# ---------------------------------------------------------------------------
# H14 (28 Nov 2026): fixtures, xunit names and data constructors are accepted again
# ---------------------------------------------------------------------------

ACCEPTED_AGAIN = [
    "import pytest\n\n\n@pytest.fixture\ndef fx():\n    return 1\n\n\ndef test_a(fx):\n    assert fx\n",
    "import pytest\n\n\n@pytest.fixture(autouse=True, scope='module')\ndef fx():\n    yield\n\n\ndef test_a():\n    pass\n",
    "import pytest\n\n\n@pytest.fixture(params=[1, 2], ids=['one', 'two'])\ndef fx(request):\n    return request.param\n\n\n"
    "def test_a(fx):\n    assert fx\n",
    "import pytest\n\n\nclass TestA:\n    @pytest.fixture\n    def fx(self):\n        return 1\n\n"
    "    def test_a(self, fx):\n        assert fx\n",
    "def setup_module(module):\n    pass\n\n\ndef teardown_module(module):\n    pass\n\n\ndef test_a():\n    pass\n",
    "def setup_function(function):\n    pass\n\n\ndef test_a():\n    pass\n",
    "class TestA:\n    def setup_method(self, method):\n        self.x = 1\n\n    def teardown_method(self, method):\n"
    "        pass\n\n    @classmethod\n    def setup_class(cls):\n        pass\n\n    def test_a(self):\n"
    "        assert self.x\n",
    "import unittest\n\n\nclass A(unittest.TestCase):\n    def setUp(self):\n        self.x = 1\n\n"
    "    def tearDown(self):\n        pass\n\n    @classmethod\n    def setUpClass(cls):\n        pass\n\n"
    "    def test_a(self):\n        self.assertTrue(self.x)\n",
    "import pytest\nfrom decimal import Decimal\n\n\n@pytest.mark.parametrize('v', [Decimal('1'), Decimal('2.5')])\n"
    "def test_a(v):\n    assert v\n",
    "import pytest\nimport datetime\nfrom fractions import Fraction\n\n\n@pytest.mark.parametrize('v', [pytest.param("
    "datetime.date(2020, 1, 1), id='d'), Fraction(1, 3)])\ndef test_a(v):\n    assert v\n",
]


@pytest.mark.parametrize("source", ACCEPTED_AGAIN)
def test_fixtures_xunit_names_and_data_constructors_are_accepted(source):
    assert fault(source) is None, (fault(source), source)


@pytest.mark.parametrize("source,words", [
    ("import pytest\nfrom decimal import Decimal\n\n\n@pytest.mark.parametrize('v', [Decimal(print)])\ndef test_a(v):\n    pass\n",
     "not literal data"),
    ("import pytest\nfrom decimal import Decimal\n\n\n@pytest.mark.parametrize('v', [Decimal(*[1])])\ndef test_a(v):\n    pass\n",
     "not literal data"),
    ("import os\nX = os.system('x')\n", "call of os.system"),
    ("import pickle\nX = pickle.loads(b'x')\n", "runs code given as a string"),
    ("from decimal import Decimal\nX = Decimal(open)\n", "not literal data"),
])
def test_a_data_constructor_takes_literal_arguments_only_and_other_calls_stay_refused(source, words):
    found = fault(source)
    assert found is not None and words in found[1], (found, source)


def test_a_fixture_is_the_only_decorator_of_its_function():
    # pytest raises at import for a fixture that carries a mark or a second fixture decorator.
    for stacked in ("@pytest.mark.slow\n@pytest.fixture", "@pytest.fixture\n@pytest.mark.slow",
                    "@pytest.fixture\n@pytest.fixture"):
        source = f"import pytest\n\n\n{stacked}\ndef fx():\n    return 1\n"
        found = fault(source)
        assert found is not None and "another decorator" in found[1], (found, stacked)


def test_the_xunit_name_list_is_gone():
    assert not hasattr(T, "XUNIT_NAMES")
