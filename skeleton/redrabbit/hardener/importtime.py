"""Import-time allowlist for a New_Test_File (design H14, requirements 8.6, 8.8, 8.12, 9.3).

``find_import_time_fault(source)`` answers one question: does anything that runs while pytest
imports and collects this file fall outside the allowlist table of the design? The answer is
``None`` or the first ``(line, construct)`` that the table does not name. The code that runs at
import is the module statements, decorators, parameter defaults, annotations and class bodies.
Function bodies never run at import, so they are not read. The function is pure, total and
deterministic, and a name means only what the file's own ``import`` statements say it means.

**The allowlist is not proven sound by itself.** Each allowed callee was read in the installed
pytest and Hypothesis (``REVIEWED_VERSIONS``). ``CALLEE_REVIEW`` keeps, per callee, the version,
the files read and the finding. The reading looked for two things: a call of a value that the file
wrote (function, lambda, class or object), and a read of the caller's frame or globals. A pin test
fails when an installed version differs from the reviewed one, and a callee that calls back is
removed from the table. Where a library only stores a callable and first calls it while drawing
data in a test body, the table admits a callable in exactly that place.

The collection identity check in ``collection.py`` is the second line of defence: a collection
that the static listing did not predict refuses the Attempt. This module is an Attempt_Check
rule and is not proof isolation (requirement 22.7).

Limits of the review:

* ``just``, ``one_of``, ``sampled_from`` and ``from_type`` run their definition at the call. Their
  arguments are restricted to data, strategies and builtin type names, so no value of the file is
  called; their bodies were read only as far as ``defines_strategy`` shows.
* "Literal data" means what ``ast.literal_eval`` accepts, without ``...``. Arithmetic such as
  ``10**3`` is therefore refused.
* A mark returns its only positional argument when that argument is callable or a class, and
  Python then applies the returned value as the decorator. Every mark argument other than the
  ones ``parametrize`` takes is therefore literal data. ``pytestmark`` and ``marks=`` follow the
  same rule because pytest reads marks from them without a decorator.
* Fixtures and the xunit names are free (H14, decision of 28 Nov 2026) because the grant of an
  answer is the exit status of the one-id child run. Only what runs during import and collection
  matters here. ``pytest.fixture`` wraps a function and calls nothing, so a bare or
  literal-keyword fixture decorator is allowed. ``filterwarnings`` takes builtin warning names,
  because pytest imports the module of a dotted category when the run starts.
* ``STRING_CODE_CALLEES`` names callees that run text as code. A call of one is refused by name
  even if some other rule would admit it. A call of a ``DATA_CONSTRUCTORS`` name with literal
  arguments is a value, so ``parametrize("v", [Decimal("1")])`` is accepted.
"""

from __future__ import annotations

import ast
import itertools
from collections.abc import Iterator
from typing import NamedTuple

__all__ = [
    "ALLOWED_BASES", "ALLOWED_DECORATORS", "ALLOWED_STRATEGIES", "BUILTIN_TYPE_NAMES",
    "CALLEE_REVIEW", "DATA_CONSTRUCTORS", "FORBIDDEN_MARKS", "REVIEWED_VERSIONS", "STRATEGY_METHODS",
    "STRING_CODE_CALLEES", "TEST_BASE_IMPORTS", "find_import_time_fault",
]

REVIEWED_VERSIONS = {"pytest": "9.2.0", "hypothesis": "6.150.0"}

ALLOWED_STRATEGIES = (
    "integers", "floats", "booleans", "text", "characters", "binary", "none", "just",
    "sampled_from", "one_of", "lists", "tuples", "sets", "frozensets", "dictionaries",
    "fixed_dictionaries", "from_regex", "decimals", "fractions", "dates", "times", "datetimes",
    "timedeltas", "uuids", "from_type", "builds",
)
STRATEGY_METHODS = ("map", "filter", "flatmap")
FORBIDDEN_MARKS = ("skip", "skipif", "xfail", "hypothesis")
BUILTIN_TYPE_NAMES = (
    "int", "float", "complex", "str", "bytes", "bytearray", "bool", "list", "tuple", "dict",
    "set", "frozenset", "object", "type",
)
ALLOWED_BASES = ("builtins.object", "unittest.TestCase", "unittest.IsolatedAsyncioTestCase")
TEST_BASE_IMPORTS = ("unittest.TestCase", "unittest.IsolatedAsyncioTestCase")
ALLOWED_DECORATORS = (
    "pytest.mark.<name>", "pytest.fixture", "hypothesis.given", "hypothesis.settings",
    "hypothesis.example", "hypothesis.strategies.composite", "builtins.staticmethod",
    "builtins.classmethod",
)
DATA_CONSTRUCTORS = frozenset({
    "decimal.Decimal", "fractions.Fraction", "datetime.date", "datetime.datetime", "datetime.time",
    "datetime.timedelta", "datetime.timezone", "uuid.UUID", "pathlib.PurePath",
    "pathlib.PurePosixPath", "pathlib.PureWindowsPath", "collections.Counter",
    "collections.OrderedDict", "collections.deque",
})
STRING_CODE_CALLEES = frozenset({
    "builtins.exec", "builtins.eval", "builtins.compile", "builtins.__import__",
    "timeit.timeit", "timeit.repeat", "timeit.Timer", "code.interact",
    "code.InteractiveInterpreter", "code.InteractiveConsole", "code.compile_command",
    "codeop.compile_command", "codeop.Compile", "codeop.CommandCompiler", "runpy.run_path",
    "runpy.run_module", "doctest.run_docstring_examples", "doctest.testmod", "doctest.testfile",
    "doctest.DocTestRunner", "doctest.DocTestSuite", "doctest.DocFileSuite", "pdb.run",
    "pdb.runeval", "pdb.runctx", "cProfile.run", "cProfile.runctx", "profile.run",
    "profile.runctx", "trace.Trace", "pickle.loads", "pickle.load",
    "marshal.loads", "marshal.load",
})
_CODE_RUNNING_MODULES = ("timeit", "code", "codeop", "runpy", "doctest", "pdb", "bdb", "cProfile",
                         "profile", "trace", "pickle", "marshal", "shelve")

_PT = "pytest 9.2.0"
_HY = "hypothesis 6.150.0"
_MARK_FILE = "_pytest/mark/structures.py"
_UTILS_FILE = "hypothesis/strategies/_internal/utils.py"
_LAZY_FILE = "hypothesis/strategies/_internal/lazy.py"
_STRATEGIES_FILE = "hypothesis/strategies/_internal/strategies.py"
_CORE_FILE = "hypothesis/core.py"

_DEFERRED = (
    "defines_strategy turns the function into a LazyStrategy, so the real definition runs at the "
    "first draw; the call at import only stores its arguments and calls none of them")
_EAGER = (
    "the definition runs at the call and only reads its arguments; those are limited to data, "
    "strategies and builtin type names, so no value of the file is ever called")

# name -> (version read, files read, finding). One row per allowed decorator and callee.
CALLEE_REVIEW: dict[str, tuple[str, str, str]] = {
    "pytest.mark.<name>": (
        _PT, _MARK_FILE,
        "MarkDecorator.__call__ calls none of its arguments and reads no frame or globals, yet a "
        "single positional argument with no keyword that is a class or a callable other than a "
        "lambda is stored as a mark and then RETURNED: the call RETURNS THE ARGUMENT ITSELF, and "
        "as a decorator Python applies it to the def of the file at import "
        "(@pytest.mark.usefixtures(timeit.timeit) runs timeit.timeit(<def>)). For that reason "
        "every mark argument is literal data, which is neither callable nor a class; literal "
        "arguments reach with_args, which builds a new MarkDecorator. parametrize takes literal "
        "argnames, ids, indirect and scope, with argvalues of literal data and pytest.param. "
        "MarkGenerator.__getattr__ only builds a MarkDecorator (and may warn). The rule is the "
        "same in marks= and in pytestmark."),
    "pytest.fixture": (
        _PT, "_pytest/fixtures.py",
        "fixture() builds a FixtureFunctionMarker from the keyword values scope, params, autouse, "
        "ids and name; its __call__ wraps the function in a FixtureFunctionDefinition and calls "
        "neither the function nor any argument. pytest would call a callable scope or ids later, "
        "so only literal keyword values pass."),
    "<DATA_CONSTRUCTORS>": (
        "python 3.12 standard library", "decimal, fractions, datetime, uuid, pathlib, collections",
        "each one builds a single object from its literal arguments and calls nothing back."),
    "pytest.param": (
        _PT, _MARK_FILE,
        "ParameterSet.param checks the types of marks and id and returns a tuple-like value; it "
        "calls nothing. Values are literal data, id is a string literal, and marks are allowed "
        "marks with literal arguments."),
    "hypothesis.given": (
        _HY, _CORE_FILE,
        "given() keeps its arguments; run_test_as_given reads the signature of the test and builds "
        "wrapped_test, calling no strategy and no test. An Ellipsis argument would make it "
        "evaluate type hints, so Ellipsis is refused. The decorator that given(...) returns is "
        "its own run_test_as_given and never one of its arguments, so it has no return-the-"
        "argument path like MarkDecorator.__call__."),
    "hypothesis.settings": (
        _HY, "hypothesis/_settings.py",
        "settings.__call__ stores the settings on the test function and takes keyword values "
        "only, literal or from the library. settings(...) is a settings object whose __call__ "
        "returns the test, never one of the keyword values."),
    "hypothesis.example": (
        _HY, _CORE_FILE,
        "example.__call__ appends an Example to the explicit examples of the test; its arguments "
        "are literal data and nothing calls them."),
    "hypothesis.strategies.composite": (
        _HY, "hypothesis/strategies/_internal/core.py",
        "composite wraps the function in a strategy factory and calls it only when a strategy "
        "built from it is drawn. Bare use only."),
    "builtins.staticmethod": (_PT, "(builtin)", "wraps the function and calls nothing."),
    "builtins.classmethod": (_PT, "(builtin)", "wraps the function and calls nothing."),
    "hypothesis.strategies.<ALLOWED_STRATEGIES>": (
        _HY, _UTILS_FILE + ", " + _LAZY_FILE,
        _DEFERRED + ". The eager ones are just, one_of, sampled_from ('try') and from_type: "
        + _EAGER + "."),
    "hypothesis.strategies.builds": (
        _HY, _UTILS_FILE,
        _DEFERRED + ". The target is a lambda, a def of the file or a builtin type name, and it "
        "is first called during a draw, inside a test body."),
    "<strategy>.map": (
        _HY, _LAZY_FILE + ", " + _STRATEGIES_FILE,
        "LazyStrategy.map keeps the callable and builds the strategy at first use; "
        "SearchStrategy.map only inspects it with is_identity_function (code inspection, no "
        "call). The lambda first runs during a draw."),
    "<strategy>.filter": (
        _HY, _LAZY_FILE + ", " + _STRATEGIES_FILE,
        "LazyStrategy.filter keeps the condition; FilteredStrategy first calls it during a draw."),
    "<strategy>.flatmap": (
        _HY, _STRATEGIES_FILE,
        "flatmap builds a FlatMapStrategy that keeps the callable and first calls it during a "
        "draw."),
}

# --- words and kinds -----------------------------------------------------------------------------

# The kind that a bound name carries. A value check returns one of data, object, libobj, strategy.
_IMPORT, _DATA, _OBJECT, _LIBOBJ, _STRATEGY, _DEF, _CLASS, _BUILTIN = (
    "import", "data", "object", "libobj", "strategy", "def", "class", "builtin")

# What a name of each bound kind is worth when it is read as a value; def and class are refused.
_AS_VALUE = {_IMPORT: _OBJECT, _DATA: _DATA, _OBJECT: _OBJECT, _LIBOBJ: _LIBOBJ, _STRATEGY: _STRATEGY}

_STATEMENT_WORDS: dict[str, str] = {
    "If": "if statement", "For": "for statement", "AsyncFor": "for statement",
    "While": "while statement", "Try": "try statement", "TryStar": "try statement",
    "With": "with statement", "AsyncWith": "with statement", "Match": "match statement",
    "Assert": "assert statement", "Delete": "del statement", "Global": "global statement",
    "Nonlocal": "nonlocal statement", "AugAssign": "augmented assignment",
    "Return": "return statement", "Raise": "raise statement", "Pass": "pass statement",
    "Break": "break statement", "Continue": "continue statement", "TypeAlias": "type statement",
}
_EXPRESSION_WORDS: dict[str, str] = {
    "Subscript": "subscript", "Compare": "comparison", "BoolOp": "boolean operation",
    "IfExp": "conditional expression", "NamedExpr": "named expression", "ListComp": "comprehension",
    "SetComp": "comprehension", "DictComp": "comprehension", "GeneratorExp": "generator expression",
    "Await": "await", "Yield": "yield", "YieldFrom": "yield", "FormattedValue": "f-string",
    "Slice": "slice",
}
_TARGET_WORDS: dict[str, str] = {
    "Attribute": "attribute target", "Subscript": "subscript target", "Tuple": "unpacking target",
    "List": "unpacking target",
}
# Value forms refused outright, whatever they hold.
_VALUE_REFUSALS: dict[type, str] = {
    ast.Lambda: "lambda outside map, filter, flatmap or builds", ast.JoinedStr: "f-string",
    ast.Starred: "starred element",
}
_EXPRESSION_STATEMENT_WORDS: dict[type, str] = {ast.Call: "call statement"}
_UNION_REFUSAL = "union in an annotation with a class that is not a builtin type or a typing name"
_BASE_REFUSAL = "base class that is not object, unittest.TestCase or unittest.IsolatedAsyncioTestCase"

_IMPLICIT_BUILTINS = ("object", "staticmethod", "classmethod")
_FIXTURE_KEYWORDS = ("scope", "params", "autouse", "ids", "name")
_PARAMETRIZE_KEYWORDS = ("argnames", "argvalues", "ids", "indirect", "scope")
_MARK_PREFIX = "pytest.mark."
_STRATEGY_MODULE = "hypothesis.strategies"
_ANNOTATION_HOMES = ("typing.", "collections.abc.")
_DISPLAYS = (ast.List, ast.Tuple, ast.Set, ast.Dict)


# --- argument rules ------------------------------------------------------------------------------

class _Rule(NamedTuple):
    """How the arguments of one kind of call are checked, positional ones first, then keywords.

    A check is ``(method,)`` or ``(method, refusal text)``; the method of ``_Walk`` is called with
    the scope, the argument value and the text. ``positional`` holds one check per position, the
    last one repeating. A keyword takes the check of its name in ``keywords``, else ``other``;
    with neither, it is refused with ``unknown`` formatted with the keyword (``None`` for ``**``).
    """

    positional: tuple[tuple[str, ...], ...] = ()
    starred: str | None = None          # refusal of ``*x`` before the positional check
    most: int | None = None             # most positional arguments, else ``too_many`` at the call
    too_many: str = ""
    keywords: dict[str | None, tuple[str, ...]] = {}
    other: tuple[str, ...] | None = None
    unpacking: str | None = None        # refusal of ``**x`` before the keyword check
    unknown: str = ""


_MARK_TEXT = "mark argument that is not literal data"
_EXAMPLE_TEXT = "hypothesis.example argument that is not literal data"

_VALUES = _Rule(positional=(("value",),), starred="starred argument", other=("value",),
                unpacking="keyword unpacking")
_SETTINGS = _VALUES._replace(most=0, too_many="hypothesis.settings without keyword arguments only")
_MARK = _Rule(positional=(("literal", _MARK_TEXT),), starred="starred argument",
              other=("literal", _MARK_TEXT), unpacking="keyword unpacking")
_FILTERWARNINGS = _MARK._replace(positional=(("warning_filter", _MARK_TEXT),))
_EXAMPLE = _Rule(positional=(("literal", _EXAMPLE_TEXT),), other=("literal", _EXAMPLE_TEXT),
                 unpacking=_EXAMPLE_TEXT)
_FIXTURE = _Rule(most=0, too_many="pytest.fixture with positional arguments",
                 keywords={word: ("literal", "pytest.fixture argument that is not literal data")
                           for word in _FIXTURE_KEYWORDS},
                 unknown="pytest.fixture keyword {}")
_PARAM = _Rule(positional=(("param_value", "pytest.param value that is not literal data"),),
               starred="starred argument",
               keywords={"id": ("string", "pytest.param id that is not a string literal"),
                         "marks": ("marks",)},
               unknown="pytest.param keyword {}")
_PARAMETRIZE = _Rule(
    positional=(("literal", "parametrize argnames that are not literal data"), ("argvalues",)),
    starred="starred argument", most=2,
    too_many="parametrize with more than two positional arguments",
    keywords={**{word: ("literal", f"parametrize {word} that is not literal data")
                 for word in _PARAMETRIZE_KEYWORDS}, "argvalues": ("argvalues",)},
    unknown="parametrize keyword {}")
_MARK_RULES = {"parametrize": _PARAMETRIZE, "filterwarnings": _FILTERWARNINGS}


class _Row(NamedTuple):
    """One library decorator: ``called`` True (must be called), False (must be bare) or None."""

    called: bool | None
    refusal: str
    rule: _Rule | None = None
    class_only: bool = False


_DECORATOR_ROWS: dict[str, _Row] = {
    "hypothesis.given": _Row(True, "hypothesis.given without arguments", _VALUES),
    "hypothesis.settings": _Row(True, "hypothesis.settings without keyword arguments only", _SETTINGS),
    "hypothesis.example": _Row(True, "hypothesis.example without arguments", _EXAMPLE),
    "hypothesis.strategies.composite": _Row(False, "hypothesis.strategies.composite called"),
    "pytest.fixture": _Row(None, "", _FIXTURE),
    "builtins.staticmethod": _Row(False, "decorator staticmethod outside a class body", None, True),
    "builtins.classmethod": _Row(False, "decorator classmethod outside a class body", None, True),
}

# What a library call is, once its callee is known: (precheck, rule, first checked position, kind).
_PARAM_FORM = (None, _PARAM, 0, _OBJECT)
_CONSTRUCTOR_FORM = ("constructor_arguments", None, 0, _OBJECT)
_STRATEGY_FORMS = {
    "from_type": ("from_type_argument", None, 0, _STRATEGY),
    "builds": ("builds_target", _VALUES, 1, _STRATEGY),
}
_PLAIN_STRATEGY_FORM = (None, _VALUES, 0, _STRATEGY)

# Checks of a def or class before its decorators, in order: (refused?, refusal text).
_DEF_CHECKS = (
    (lambda walk, scope, node: node.type_params, "function with type parameters"),
    (lambda walk, scope, node: scope.in_class and _dunder(node.name), "def of dunder name {name}"),
)
_CLASS_CHECKS = (
    (lambda walk, scope, node: node.keywords, "class keyword (metaclass or class argument)"),
    (lambda walk, scope, node: node.type_params, "class with type parameters"),
    (lambda walk, scope, node: len(node.bases) > 1, "class with more than one base"),
    (lambda walk, scope, node: node.bases and walk.origin(scope, node.bases[0]) not in ALLOWED_BASES,
     _BASE_REFUSAL),
)

_STATEMENT_HANDLERS: dict[type, str] = {
    ast.Expr: "expression_stmt", ast.Import: "import_stmt", ast.ImportFrom: "import_stmt",
    ast.Assign: "binding_stmt", ast.AnnAssign: "binding_stmt", ast.FunctionDef: "definition",
    ast.AsyncFunctionDef: "definition", ast.ClassDef: "definition",
}
_VALUE_READERS: dict[type, str] = {
    ast.Constant: "constant_value", ast.UnaryOp: "arithmetic_value", ast.BinOp: "arithmetic_value",
    ast.Attribute: "attribute_value",
}


# --- small pure helpers --------------------------------------------------------------------------

class _Refusal(Exception):
    """The first construct that the allowlist does not name: its line and its text."""

    def __init__(self, node: object, text: str):
        super().__init__(text)
        line = getattr(node, "lineno", None)
        self.line = int(line) if line else 1
        self.text = text


def _verdict(failure: Exception) -> tuple[int, str]:
    """The result pair for an exception that stopped the walk."""
    if isinstance(failure, _Refusal):
        return failure.line, failure.text
    if isinstance(failure, (RecursionError, MemoryError)):
        return 1, "nesting that is too deep to check"
    return 1, f"check failed: {type(failure).__name__}"


def _constant_values(node: ast.AST) -> Iterator[object]:
    return (part.value for part in ast.walk(node) if isinstance(part, ast.Constant))


def _data(node: object) -> bool:
    """Literal data: what ``ast.literal_eval`` accepts, with no ``...`` anywhere inside."""
    try:
        ast.literal_eval(node)
    except Exception:
        return False
    return Ellipsis not in _constant_values(node)


def _is_text(node: object) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _dunder(name: str) -> bool:
    return len(name) > 4 and name[:2] == name[-2:] == "__"


def _word(node: object) -> str:
    kind = type(node).__name__
    return _EXPRESSION_WORDS.get(kind, kind)


def _unchain(node: ast.AST) -> tuple[ast.AST, list[ast.Attribute]]:
    """``a.b.c`` as its root ``a`` and its attribute nodes, outermost (``.c``) first."""
    chain: list[ast.Attribute] = []
    while isinstance(node, ast.Attribute):
        chain.append(node)
        node = node.value
    return node, chain


def _spelling(node: ast.AST) -> str:
    """A name or attribute chain as written, for messages; any other root by its word."""
    root, chain = _unchain(node)
    first = root.id if isinstance(root, ast.Name) else _word(root)
    return ".".join([first, *(link.attr for link in reversed(chain))])


def _chain_root(node: ast.AST, where: str) -> ast.AST:
    """The root of an attribute chain, refusing the outermost link that starts with ``_``."""
    root, chain = _unchain(node)
    hidden = next(filter(lambda link: link.attr.startswith("_"), chain), None)
    if hidden is not None:
        raise _Refusal(hidden, f"private attribute {hidden.attr}{where}")
    return root


def _mark_suffix(origin: str | None) -> str | None:
    """``name`` of an allowed ``pytest.mark.<name>`` origin, else None."""
    if origin is None or not origin.startswith(_MARK_PREFIX):
        return None
    name = origin[len(_MARK_PREFIX):]
    return None if "." in name or name in FORBIDDEN_MARKS else name


def _typing_name(origin: str | None) -> bool:
    return origin is not None and origin.startswith(_ANNOTATION_HOMES)


def _call_form(callee: str) -> tuple | None:
    if callee == "pytest.param":
        return _PARAM_FORM
    if callee in DATA_CONSTRUCTORS:
        return _CONSTRUCTOR_FORM
    module, _, short = callee.rpartition(".")
    if module == _STRATEGY_MODULE and short in ALLOWED_STRATEGIES:
        return _STRATEGY_FORMS.get(short, _PLAIN_STRATEGY_FORM)
    return None


def _literal_arguments(call: ast.Call) -> bool:
    """Every argument is literal data, with no ``*`` and no ``**``."""
    if any(isinstance(given, ast.Starred) for given in call.args):
        return False
    if any(named.arg is None for named in call.keywords):
        return False
    return all(map(_data, [*call.args, *(named.value for named in call.keywords)]))


def _display_members(node: ast.expr) -> Iterator[ast.expr]:
    """The parts of a display in order, refusing ``*x`` and ``**x`` where they stand."""
    if not isinstance(node, ast.Dict):
        for element in node.elts:
            if isinstance(element, ast.Starred):
                raise _Refusal(element, "starred element")
            yield element
        return
    for key, item in zip(node.keys, node.values):
        if key is None:
            raise _Refusal(item, "dictionary unpacking")
        yield from (key, item)


def _from_pair(stmt: ast.ImportFrom, alias: ast.alias) -> tuple[str, str]:
    if alias.name == "*":
        raise _Refusal(stmt, "star import")
    return "." * stmt.level + (stmt.module + "." if stmt.module else "") + alias.name, alias.asname or alias.name


def _import_bindings(stmt: ast.Import | ast.ImportFrom) -> Iterator[tuple[str, str]]:
    """(origin, bound name) of each alias of an import, in source order."""
    if isinstance(stmt, ast.ImportFrom):
        for alias in stmt.names:
            yield _from_pair(stmt, alias)
        return
    for alias in stmt.names:
        yield (alias.name, alias.asname) if alias.asname else (alias.name.split(".")[0],) * 2


# --- the walk ------------------------------------------------------------------------------------

class _Scope:
    """Names bound in the module or in one class body. A class body sees the module, nothing else."""

    __slots__ = ("names", "layers", "in_class")

    def __init__(self, module: _Scope | None):
        self.names: dict[str, tuple[str, str]] = {}
        self.layers = (self.names,) if module is None else (self.names, module.names)
        self.in_class = module is not None

    def find(self, name: str) -> tuple[str, str] | None:
        """``(kind, origin)`` of ``name`` in the first layer that binds it, else None."""
        return next((layer[name] for layer in self.layers if name in layer), None)


class _Walk:
    """One pass over the statements that run at import. Every check gets the scope it runs in."""

    def __init__(self) -> None:
        self.module = _Scope(None)
        self.lazy = False  # ``from __future__ import annotations`` was seen

    # names ---------------------------------------------------------------------------------------

    def vet_name(self, node: ast.AST, name: str, how: str, origin: str = "") -> None:
        """The dunder, ``pytest_`` and collected-test rules; the first that breaks is refused."""
        rules = (
            (_dunder(name), "dunder name {}"),
            (name.startswith("pytest_"), "name {} starts with pytest_"),
            (how in ("import", "assignment") and name.startswith(("test", "Test"))
             and not (how == "import" and origin in TEST_BASE_IMPORTS), "test name {} bound by an " + how),
        )
        for broken, text in rules:
            if broken:
                raise _Refusal(node, text.format(name))

    def bind(self, scope: _Scope, node: ast.AST, name: str, kind: str, how: str,
             origin: str = "") -> None:
        self.vet_name(node, name, how, origin)
        entry = (kind, origin)
        if scope.names.setdefault(name, entry) is not entry:
            raise _Refusal(node, f"second binding of {name}")

    def origin(self, scope: _Scope, node: ast.AST) -> str | None:
        """The dotted library origin of a name or attribute chain, through the file's imports."""
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return None
            base = self.origin(scope, node.value)
            return None if base is None else base + "." + node.attr
        if not isinstance(node, ast.Name):
            return None
        found = scope.find(node.id)
        if found is None:
            return "builtins." + node.id if node.id in _IMPLICIT_BUILTINS else None
        kind, home = found
        return home if kind == _IMPORT and home and not home.startswith(".") else None

    def builtin_type(self, scope: _Scope, node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id in BUILTIN_TYPE_NAMES and scope.find(node.id) is None

    # values --------------------------------------------------------------------------------------

    def value(self, scope: _Scope, node: ast.AST) -> str:
        """Check ``node`` as a value; the result is its kind (data, object, libobj, strategy)."""
        if isinstance(node, _DISPLAYS):
            for member in _display_members(node):
                self.value(scope, member)
            return _OBJECT
        if isinstance(node, ast.Call):
            func = node.func
            on_strategy = isinstance(func, ast.Attribute) and func.attr in STRATEGY_METHODS
            return (self.strategy_method if on_strategy else self.library_call)(scope, node)
        if isinstance(node, ast.Name):
            found = scope.find(node.id)
            if found is not None:
                kind = found[0]
            elif node.id in BUILTIN_TYPE_NAMES:
                kind = _OBJECT
            else:
                raise _Refusal(node, f"name {node.id} that the file does not bind")
            worth = _AS_VALUE.get(kind)
            if worth is None:
                raise _Refusal(node, f"name {node.id} of a {kind} used as a value")
            return worth
        reader = _VALUE_READERS.get(type(node))
        if reader is None:
            raise _Refusal(node, _VALUE_REFUSALS.get(type(node)) or _word(node))
        return getattr(self, reader)(scope, node)

    def constant_value(self, scope: _Scope, node: ast.Constant) -> str:
        if node.value is Ellipsis:
            raise _Refusal(node, "ellipsis")
        return _DATA

    def arithmetic_value(self, scope: _Scope, node: ast.expr) -> str:
        if _data(node):
            return _DATA
        raise _Refusal(node, "arithmetic expression")

    def attribute_value(self, scope: _Scope, node: ast.Attribute) -> str:
        root = _chain_root(node, "")
        if not isinstance(root, ast.Name):
            raise _Refusal(node, "attribute of an expression")
        found = scope.find(root.id)
        if found is None:
            raise _Refusal(node, f"attribute of {root.id}, which the file does not bind")
        kind, home = found
        library = kind == _LIBOBJ or (kind == _IMPORT and not home.startswith("."))
        if not library:
            raise _Refusal(node, f"attribute of {root.id}, which is not an imported library name")
        return _LIBOBJ

    def strategy_method(self, scope: _Scope, node: ast.Call) -> str:
        """``<strategy>.map/.filter/.flatmap(<one callable>)``."""
        method = node.func.attr
        if self.value(scope, node.func.value) != _STRATEGY:
            raise _Refusal(node, f".{method} on a value that is not a strategy")
        given = node.args
        if node.keywords or len(given) != 1 or isinstance(given[0], ast.Starred):
            raise _Refusal(node, f".{method} needs exactly one positional callable")
        self.callable_arg(scope, given[0])
        return _STRATEGY

    def library_call(self, scope: _Scope, node: ast.Call) -> str:
        """A call of a library name: refused by name, or checked by the form of its callee."""
        callee = self.origin(scope, node.func)
        if callee is None:
            raise _Refusal(node, f"call of {_spelling(node.func)}")
        if callee in STRING_CODE_CALLEES or callee.partition(".")[0] in _CODE_RUNNING_MODULES:
            raise _Refusal(node, f"call of {callee}, which runs code given as a string")
        form = _call_form(callee)
        if form is None:
            raise _Refusal(node, f"call of {callee}")
        precheck, rule, start, kind = form
        if precheck is not None:
            getattr(self, precheck)(scope, node, callee)
        if rule is not None:
            self.apply(scope, rule, node, start)
        return kind

    def constructor_arguments(self, scope: _Scope, node: ast.Call, callee: str) -> None:
        if not _literal_arguments(node):
            raise _Refusal(node, f"call of {callee} with arguments that are not literal data")

    def from_type_argument(self, scope: _Scope, node: ast.Call, callee: str) -> None:
        lone = len(node.args) == 1 and not node.keywords
        if not (lone and self.builtin_type(scope, node.args[0])):
            raise _Refusal(node, "from_type with an argument that is not a builtin type name")

    def builds_target(self, scope: _Scope, node: ast.Call, callee: str) -> None:
        target = next(iter(node.args), None)
        if target is None or isinstance(target, ast.Starred):
            raise _Refusal(node, "builds without a positional target")
        self.callable_arg(scope, target)

    def callable_arg(self, scope: _Scope, node: ast.AST) -> None:
        """The callable of ``map``, ``filter``, ``flatmap`` or ``builds``."""
        if isinstance(node, ast.Lambda):
            self.literal_defaults(node.args)
            return
        if isinstance(node, ast.Name):
            found = scope.find(node.id)
            if found is None:
                kind = _BUILTIN if node.id in BUILTIN_TYPE_NAMES else None
            else:
                kind = found[0]
            if kind in (_DEF, _BUILTIN):
                return
        raise _Refusal(node, "callable argument that is not a lambda, a def of the file or a builtin type")

    def data_call(self, scope: _Scope, node: ast.AST) -> bool:
        """A call of a ``DATA_CONSTRUCTORS`` name with literal arguments only."""
        return (isinstance(node, ast.Call) and self.origin(scope, node.func) in DATA_CONSTRUCTORS
                and _literal_arguments(node))

    # arguments -----------------------------------------------------------------------------------

    def apply(self, scope: _Scope, rule: _Rule, call: ast.Call, start: int = 0) -> None:
        """Check the arguments of ``call`` by ``rule``; positions before ``start`` are skipped."""
        if rule.most is not None and len(call.args) > rule.most:
            raise _Refusal(call, rule.too_many)
        last = len(rule.positional) - 1
        for index, given in enumerate(call.args[start:], start):
            if rule.starred is not None and isinstance(given, ast.Starred):
                raise _Refusal(given, rule.starred)
            method, *text = rule.positional[min(index, last)]
            getattr(self, method)(scope, given, *text)
        for named in call.keywords:
            if named.arg is None and rule.unpacking is not None:
                raise _Refusal(named.value, rule.unpacking)
            check = rule.keywords.get(named.arg, rule.other)
            if check is None:
                raise _Refusal(named.value, rule.unknown.format(named.arg))
            method, *text = check
            getattr(self, method)(scope, named.value, *text)

    def literal(self, scope: _Scope, node: ast.AST, text: str) -> None:
        if not _data(node):
            raise _Refusal(node, text)

    def string(self, scope: _Scope, node: ast.AST, text: str) -> None:
        if not _is_text(node):
            raise _Refusal(node, text)

    def param_value(self, scope: _Scope, node: ast.AST, text: str) -> None:
        if not (_data(node) or self.data_call(scope, node)):
            raise _Refusal(node, text)

    def warning_filter(self, scope: _Scope, node: ast.AST, text: str) -> None:
        """A ``filterwarnings`` argument: literal, a string, and a category field (the third,
        after ``action:message:``) that is empty or one identifier, never a dotted name."""
        self.literal(scope, node, text)
        if not _is_text(node):
            raise _Refusal(node, "filterwarnings argument that is not a string")
        category = (node.value.split(":") + ["", ""])[2].strip()
        if category and not category.isidentifier():
            raise _Refusal(node, "filterwarnings category that is not a builtin warning name")

    def argvalues(self, scope: _Scope, node: ast.AST) -> None:
        """``argvalues``: literal data, a name bound to literal data, or a list or tuple display
        of literal data, data-constructor calls and ``pytest.param`` calls."""
        if _data(node):
            return
        if isinstance(node, (ast.List, ast.Tuple)):
            for item in node.elts:
                self.argvalue(scope, item)
            return
        found = scope.find(node.id) if isinstance(node, ast.Name) else None
        if found is None or found[0] != _DATA:
            raise _Refusal(node, "parametrize argvalues that are not literal data")

    def argvalue(self, scope: _Scope, item: ast.AST) -> None:
        if _data(item):
            return
        callee = self.origin(scope, item.func) if isinstance(item, ast.Call) else None
        if callee == "pytest.param":
            self.apply(scope, _PARAM, item)
        elif callee not in DATA_CONSTRUCTORS or not _literal_arguments(item):
            raise _Refusal(item, "parametrize argvalue that is not literal data or pytest.param")

    # marks ---------------------------------------------------------------------------------------

    def marks(self, scope: _Scope, node: ast.AST) -> None:
        """``marks=`` of ``pytest.param``: a mark, or lists and tuples of marks at any depth."""
        if isinstance(node, (ast.List, ast.Tuple)):
            for inner in node.elts:
                self.marks(scope, inner)
        else:
            self.mark(scope, node, False)

    def mark(self, scope: _Scope, node: ast.AST, parametrize_allowed: bool) -> None:
        """One ``pytest.mark.<name>``, bare or called; a call is checked by the rule of its name."""
        name = _mark_suffix(self.origin(scope, node.func if isinstance(node, ast.Call) else node))
        if name is None or (name == "parametrize" and not parametrize_allowed):
            raise _Refusal(node, "marks value that is not an allowed pytest.mark")
        if isinstance(node, ast.Call):
            self.apply(scope, _MARK_RULES.get(name, _MARK), node)

    # decorators ----------------------------------------------------------------------------------

    def decorate(self, scope: _Scope, decorators: list[ast.expr], is_class: bool) -> None:
        targets = [dec.func if isinstance(dec, ast.Call) else dec for dec in decorators]
        origins = [self.origin(scope, target) for target in targets]
        if len(decorators) > 1 and "pytest.fixture" in origins:
            # pytest raises at import for a fixture with a mark or a second decorator
            raise _Refusal(decorators[origins.index("pytest.fixture")],
                           "pytest.fixture combined with another decorator")
        for dec, target, origin in zip(decorators, targets, origins):
            if origin is None:
                raise _Refusal(dec, f"decorator {_spelling(target)} that is not imported from a library")
            if origin.startswith(_MARK_PREFIX):
                if _mark_suffix(origin) is None:
                    raise _Refusal(dec, f"decorator {origin}")
                self.mark(scope, dec, True)
                continue
            row = None if is_class else _DECORATOR_ROWS.get(origin)
            if row is None:
                raise _Refusal(dec, ("class decorator " if is_class else "decorator ") + origin)
            called = isinstance(dec, ast.Call)
            misshapen = row.called is not None and called is not row.called
            if misshapen or (row.class_only and not scope.in_class):
                raise _Refusal(dec, row.refusal)
            if called and row.rule is not None:
                self.apply(scope, row.rule, dec)

    # annotations and signatures ------------------------------------------------------------------

    def annotate(self, scope: _Scope, node: ast.AST) -> None:
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            # ``|`` runs the operands' ``__or__`` at def time unless annotations are lazy
            for side in (node.left, node.right):
                self.annotate(scope, side)
                if not (self.lazy or self.union_operand(scope, side)):
                    raise _Refusal(side, _UNION_REFUSAL)
        elif isinstance(node, ast.Subscript):
            head = node.value
            if not (self.builtin_type(scope, head) or _typing_name(self.origin(scope, head))):
                raise _Refusal(node, "subscript of a class that is not a builtin type or a typing name")
            self.subscript_parts(scope, node.slice)
        elif isinstance(node, ast.Attribute):
            if not isinstance(_chain_root(node, " in an annotation"), ast.Name):
                raise _Refusal(node, "annotation attribute of an expression")
        elif isinstance(node, ast.Constant):
            if not (node.value is None or isinstance(node.value, str)):
                raise _Refusal(node, "annotation that is not a string or None")
        elif not isinstance(node, ast.Name):
            raise _Refusal(node, "annotation " + _word(node))

    def union_operand(self, scope: _Scope, node: ast.AST) -> bool:
        """``None``, a builtin type, a typing name, or a subscript or union of those."""
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.union_operand(scope, node.left) and self.union_operand(scope, node.right)
        if isinstance(node, ast.Constant):
            return node.value is None
        head = node.value if isinstance(node, ast.Subscript) else node
        return self.builtin_type(scope, head) or _typing_name(self.origin(scope, head))

    def subscript_parts(self, scope: _Scope, node: ast.AST) -> None:
        """Inside ``X[...]``: any constant, nested tuples and lists, else an annotation."""
        if isinstance(node, (ast.Tuple, ast.List)):
            for part in node.elts:
                self.subscript_parts(scope, part)
        elif not isinstance(node, ast.Constant):
            self.annotate(scope, node)

    def literal_defaults(self, args: ast.arguments) -> None:
        given = itertools.chain(args.defaults, (default for default in args.kw_defaults if default is not None))
        for default in given:
            if not _data(default):
                raise _Refusal(default, "default value that is not literal data")

    def signature(self, scope: _Scope, args: ast.arguments, returns: ast.expr | None) -> None:
        """Defaults, then parameter annotations (positional-only, positional, keyword-only,
        ``*args``, ``**kwargs``), then the return annotation."""
        self.literal_defaults(args)
        params = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
        notes = itertools.chain((param.annotation for param in params if param is not None), (returns,))
        for note in notes:
            if note is not None:
                self.annotate(scope, note)

    # statements ----------------------------------------------------------------------------------

    def block(self, scope: _Scope, body: list[ast.stmt]) -> None:
        """Each statement by the handler of its kind; a kind without one is refused by its word."""
        for stmt in body:
            kind = type(stmt)
            handler = _STATEMENT_HANDLERS.get(kind)
            if handler is None:
                raise _Refusal(stmt, _STATEMENT_WORDS.get(kind.__name__, kind.__name__))
            getattr(self, handler)(scope, stmt)

    def expression_stmt(self, scope: _Scope, stmt: ast.Expr) -> None:
        if not _is_text(stmt.value):
            raise _Refusal(stmt, _EXPRESSION_STATEMENT_WORDS.get(type(stmt.value), "expression statement"))

    def import_stmt(self, scope: _Scope, stmt: ast.Import | ast.ImportFrom) -> None:
        if scope.in_class:
            raise _Refusal(stmt, "import in a class body")
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__" and stmt.level == 0:
            self.future_import(stmt)
            return
        for origin, name in _import_bindings(stmt):
            self.bind(scope, stmt, name, _IMPORT, "import", origin)

    def future_import(self, stmt: ast.ImportFrom) -> None:
        for feature in (alias.name for alias in stmt.names if alias.name != "annotations"):
            raise _Refusal(stmt, f"from __future__ import {feature}")
        self.lazy = True

    def binding_stmt(self, scope: _Scope, stmt: ast.Assign | ast.AnnAssign) -> None:
        """``name = value`` and ``name: annotation [= value]``."""
        annotated = isinstance(stmt, ast.AnnAssign)
        targets = [stmt.target] if annotated else stmt.targets
        if len(targets) != 1:
            raise _Refusal(stmt, "chained assignment")
        target = targets[0]
        if not isinstance(target, ast.Name):
            kind = type(target).__name__
            raise _Refusal(stmt, _TARGET_WORDS.get(kind, "assignment target " + kind))
        if annotated:
            self.annotate(scope, stmt.annotation)
            if stmt.value is None:
                self.vet_name(stmt, target.id, "annotation")
                return
        self.bind(scope, stmt, target.id, self.assigned(scope, target.id, stmt.value), "assignment")

    def assigned(self, scope: _Scope, name: str, node: ast.AST) -> str:
        """The kind that ``name = node`` binds. ``pytestmark`` holds marks only, as pytest reads
        it as the marks of the module or class; literal data binds ``data`` for ``argvalues``."""
        if name != "pytestmark":
            kind = self.value(scope, node)
            return _DATA if _data(node) else kind
        for member in node.elts if isinstance(node, (ast.List, ast.Tuple)) else (node,):
            self.mark(scope, member, True)
        return _OBJECT

    def definition(self, scope: _Scope, stmt: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        """A def or class: its own checks in order, decorators, then signature or body, then the
        binding of its name."""
        is_class = isinstance(stmt, ast.ClassDef)
        for refused, text in _CLASS_CHECKS if is_class else _DEF_CHECKS:
            if refused(self, scope, stmt):
                raise _Refusal(stmt, text.format(name=stmt.name))
        if is_class:
            self.class_parts(scope, stmt)
            return
        self.decorate(scope, stmt.decorator_list, False)
        self.signature(scope, stmt.args, stmt.returns)
        self.bind(scope, stmt, stmt.name, _DEF, "def")

    def class_parts(self, scope: _Scope, stmt: ast.ClassDef) -> None:
        """Decorators, the body in a scope of its own (which sees the module), then the name."""
        self.decorate(scope, stmt.decorator_list, True)
        self.block(_Scope(self.module), stmt.body)
        self.bind(scope, stmt, stmt.name, _CLASS, "class")


def find_import_time_fault(source: str) -> tuple[int, str] | None:
    """Return the first import-time construct outside the allowlist as ``(line, construct)``.

    ``None`` means every construct that runs at import is allowed. The result is a refusal, never
    an exception, for source that does not parse (line 1), for nesting too deep to follow (line 1)
    and for any unexpected failure of the check (line 1).
    """
    try:
        parsed = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return 1, "source that does not parse"
    walk = _Walk()
    try:
        walk.block(walk.module, parsed.body)
    except Exception as failure:  # total: an unexpected shape is a refusal, never an acceptance
        return _verdict(failure)
    return None
