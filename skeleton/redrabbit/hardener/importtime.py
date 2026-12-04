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
from typing import Iterator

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

# --- vocabulary of the walk --------------------------------------------------------------------

# value kinds a name can carry in a scope
_IMPORT, _DATA, _OBJECT, _LIBOBJ, _STRATEGY, _DEF, _CLASS = (
    "import", "data", "object", "libobj", "strategy", "def", "class")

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
_IMPLICIT_BUILTINS = ("object", "staticmethod", "classmethod")
_FIXTURE_KEYWORDS = ("scope", "params", "autouse", "ids", "name")
_PARAMETRIZE_KEYWORDS = ("argnames", "argvalues", "ids", "indirect", "scope")
_STRATEGY_PREFIX = "hypothesis.strategies."
_ANNOTATION_HOMES = ("typing.", "collections.abc.")


class _Refusal(Exception):
    """Raised at the first construct that the allowlist does not name."""

    def __init__(self, node: ast.AST, text: str):
        super().__init__(text)
        self.line = int(getattr(node, "lineno", 1) or 1)
        self.text = text


def _data(node: ast.AST) -> bool:
    """Literal data: accepted by ``ast.literal_eval`` and free of ``...``."""
    try:
        ast.literal_eval(node)
    except Exception:
        return False
    return all(not (isinstance(part, ast.Constant) and part.value is Ellipsis)
               for part in ast.walk(node))


def _dunder(name: str) -> bool:
    return len(name) > 4 and name[:2] == "__" and name[-2:] == "__"


def _string_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _kind_word(node: ast.AST) -> str:
    name = type(node).__name__
    return _EXPRESSION_WORDS.get(name, name)


def _spelling(node: ast.AST) -> str:
    """The dotted spelling of a name or attribute chain, for messages."""
    links = []
    while isinstance(node, ast.Attribute):
        links.append(node.attr)
        node = node.value
    links.append(node.id if isinstance(node, ast.Name) else _kind_word(node))
    return ".".join(links[::-1])


def _pairs(call: ast.Call, skip: int = 0) -> Iterator[ast.expr]:
    """Argument values of a call in order, refusing starred arguments and ``**`` keywords."""
    for position in call.args[skip:]:
        if isinstance(position, ast.Starred):
            raise _Refusal(position, "starred argument")
        yield position
    for named in call.keywords:
        if named.arg is None:
            raise _Refusal(named.value, "keyword unpacking")
        yield named.value


def _attribute_links(node: ast.expr) -> tuple[list[ast.Attribute], ast.expr]:
    """Split ``a.b.c`` into its attribute nodes, outermost first, and the expression under them."""
    links: list[ast.Attribute] = []
    while isinstance(node, ast.Attribute):
        links.append(node)
        node = node.value
    return links, node


def _callee_and_called(node: ast.expr) -> tuple[ast.expr, bool]:
    if isinstance(node, ast.Call):
        return node.func, True
    return node, False


class _Walk:
    """One pass over a module. ``frames[0]`` is the module scope, a second frame a class body."""

    def __init__(self) -> None:
        self.frames: list[dict[str, tuple[str, str]]] = [{}]
        self.lazy_annotations = False

    # -- scopes and names -------------------------------------------------------------------

    def lookup(self, name: str) -> tuple[str, str] | None:
        entry = self.frames[-1].get(name)
        if entry is None and len(self.frames) > 1:
            entry = self.frames[0].get(name)
        return entry

    def vet_name(self, node: ast.AST, name: str, how: str, origin: str = "") -> None:
        if _dunder(name):
            raise _Refusal(node, f"dunder name {name}")
        if name.startswith("pytest_"):
            raise _Refusal(node, f"name {name} starts with pytest_")
        looks_like_test = name.startswith(("test", "Test"))
        exempt = how == "import" and origin in TEST_BASE_IMPORTS
        if how in ("import", "assignment") and looks_like_test and not exempt:
            raise _Refusal(node, f"test name {name} bound by an {how}")

    def bind(self, node: ast.AST, name: str, kind: str, how: str, origin: str = "") -> None:
        self.vet_name(node, name, how, origin)
        frame = self.frames[-1]
        if name in frame:
            raise _Refusal(node, f"second binding of {name}")
        frame[name] = (kind, origin)

    def origin(self, node: ast.AST) -> str | None:
        """Dotted library origin of a name or attribute chain, or None."""
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return None
            head = self.origin(node.value)
            return head and f"{head}.{node.attr}"
        if not isinstance(node, ast.Name):
            return None
        entry = self.lookup(node.id)
        if entry is None:
            return f"builtins.{node.id}" if node.id in _IMPLICIT_BUILTINS else None
        kind, source = entry
        return source if (kind == _IMPORT and source and source[0] != ".") else None

    def builtin_type(self, node: ast.AST) -> bool:
        """True for a bare builtin type name that the file has not rebound."""
        if not isinstance(node, ast.Name):
            return False
        return self.lookup(node.id) is None and node.id in BUILTIN_TYPE_NAMES

    # -- value expressions ------------------------------------------------------------------

    def value(self, node: ast.expr) -> str:
        """Check ``node`` as a value and return its kind."""
        handler = getattr(self, "value_" + type(node).__name__, None)
        if handler is None:
            raise _Refusal(node, _kind_word(node))
        return handler(node)

    def value_Constant(self, node: ast.Constant) -> str:
        if node.value is Ellipsis:
            raise _Refusal(node, "ellipsis")
        return _DATA

    def value_UnaryOp(self, node: ast.expr) -> str:
        if not _data(node):
            raise _Refusal(node, "arithmetic expression")
        return _DATA

    value_BinOp = value_UnaryOp

    def value_List(self, node: ast.List | ast.Tuple | ast.Set) -> str:
        for element in node.elts:
            if isinstance(element, ast.Starred):
                raise _Refusal(element, "starred element")
            self.value(element)
        return _OBJECT

    value_Tuple = value_Set = value_List

    def value_Dict(self, node: ast.Dict) -> str:
        for key, item in zip(node.keys, node.values):
            if key is None:
                raise _Refusal(item, "dictionary unpacking")
            self.value(key)
            self.value(item)
        return _OBJECT

    def value_Name(self, node: ast.Name) -> str:
        entry = self.lookup(node.id)
        if entry is None:
            if node.id not in BUILTIN_TYPE_NAMES:
                raise _Refusal(node, f"name {node.id} that the file does not bind")
            return _OBJECT
        kind = entry[0]
        if kind in (_DEF, _CLASS):
            raise _Refusal(node, f"name {node.id} of a {kind} used as a value")
        return _OBJECT if kind == _IMPORT else kind

    def value_Attribute(self, node: ast.Attribute) -> str:
        links, inner = _attribute_links(node)
        for link in links:
            if link.attr.startswith("_"):
                raise _Refusal(link, f"private attribute {link.attr}")
        if not isinstance(inner, ast.Name):
            raise _Refusal(node, "attribute of an expression")
        entry = self.lookup(inner.id)
        if entry is None:
            raise _Refusal(node, f"attribute of {inner.id}, which the file does not bind")
        if entry[0] == _LIBOBJ or (entry[0] == _IMPORT and entry[1][:1] != "."):
            return _LIBOBJ
        raise _Refusal(node, f"attribute of {inner.id}, which is not an imported library name")

    def value_Lambda(self, node: ast.Lambda) -> str:
        raise _Refusal(node, "lambda outside map, filter, flatmap or builds")

    def value_JoinedStr(self, node: ast.expr) -> str:
        raise _Refusal(node, "f-string")

    def value_Starred(self, node: ast.expr) -> str:
        raise _Refusal(node, "starred element")

    def value_Call(self, node: ast.Call) -> str:
        target = node.func
        if isinstance(target, ast.Attribute) and target.attr in STRATEGY_METHODS:
            if self.value(target.value) != _STRATEGY:
                raise _Refusal(node, f".{target.attr} on a value that is not a strategy")
            lone = node.args[0] if len(node.args) == 1 else None
            if lone is None or node.keywords or isinstance(lone, ast.Starred):
                raise _Refusal(node, f".{target.attr} needs exactly one positional callable")
            self.callable_value(lone)
            return _STRATEGY
        name = self.origin(target)
        if name is None:
            raise _Refusal(node, f"call of {_spelling(target)}")
        if name in STRING_CODE_CALLEES or name.split(".", 1)[0] in _CODE_RUNNING_MODULES:
            raise _Refusal(node, f"call of {name}, which runs code given as a string")
        if name == "pytest.param":
            self.param_call(node)
            return _OBJECT
        if name in DATA_CONSTRUCTORS:
            if not self.data_call(node):
                raise _Refusal(node, f"call of {name} with arguments that are not literal data")
            return _OBJECT
        if name.startswith(_STRATEGY_PREFIX) and name[len(_STRATEGY_PREFIX):] in ALLOWED_STRATEGIES:
            return self.strategy_call(node, name[len(_STRATEGY_PREFIX):])
        raise _Refusal(node, f"call of {name}")


    def strategy_call(self, node: ast.Call, name: str) -> str:
        if name == "from_type":
            if not (len(node.args) == 1 and not node.keywords and self.builtin_type(node.args[0])):
                raise _Refusal(node, "from_type with an argument that is not a builtin type name")
        elif name == "builds":
            first = node.args[0] if node.args else None
            if first is None or isinstance(first, ast.Starred):
                raise _Refusal(node, "builds without a positional target")
            self.callable_value(first)
            for item in _pairs(node, 1):
                self.value(item)
        else:
            for item in _pairs(node):
                self.value(item)
        return _STRATEGY

    def callable_value(self, node: ast.expr) -> None:
        """A callable argument of ``map``, ``filter``, ``flatmap`` or ``builds``."""
        if isinstance(node, ast.Lambda):
            spec = node.args
            for default in (*spec.defaults, *filter(None, spec.kw_defaults)):
                if not _data(default):
                    raise _Refusal(default, "default value that is not literal data")
            return
        if isinstance(node, ast.Name):
            entry = self.lookup(node.id)
            if (entry or ("",))[0] == _DEF or (entry is None and node.id in BUILTIN_TYPE_NAMES):
                return
        raise _Refusal(node, "callable argument that is not a lambda, a def of the file or a builtin type")

    def data_call(self, node: ast.AST) -> bool:
        """A call of a ``DATA_CONSTRUCTORS`` name whose arguments are all literal data."""
        if not isinstance(node, ast.Call) or self.origin(node.func) not in DATA_CONSTRUCTORS:
            return False
        keyword_ok = all(named.arg is not None and _data(named.value) for named in node.keywords)
        return keyword_ok and not any(isinstance(a, ast.Starred) or not _data(a) for a in node.args)

    # -- marks and parameters ---------------------------------------------------------------

    def param_call(self, node: ast.Call) -> None:
        for given in node.args:
            if isinstance(given, ast.Starred):
                raise _Refusal(given, "starred argument")
            if not (_data(given) or self.data_call(given)):
                raise _Refusal(given, "pytest.param value that is not literal data")
        for named in node.keywords:
            if named.arg == "marks":
                self.marks_value(named.value)
            elif named.arg == "id":
                if not _string_constant(named.value):
                    raise _Refusal(named.value, "pytest.param id that is not a string literal")
            else:
                raise _Refusal(named.value, f"pytest.param keyword {named.arg}")

    def marks_value(self, node: ast.expr) -> None:
        if isinstance(node, (ast.List, ast.Tuple)):
            for element in node.elts:
                self.marks_value(element)
        else:
            self.check_mark(node, may_parametrize=False)

    def mark_name(self, target: ast.AST) -> str | None:
        full = self.origin(target)
        if full is None or not full.startswith("pytest.mark."):
            return None
        short = full[12:]
        return None if ("." in short or short in FORBIDDEN_MARKS) else short

    def check_mark(self, node: ast.expr, *, may_parametrize: bool) -> None:
        callee, called = _callee_and_called(node)
        short = self.mark_name(callee)
        if short is None or (short == "parametrize" and not may_parametrize):
            raise _Refusal(node, "marks value that is not an allowed pytest.mark")
        if not called:
            return
        if short == "parametrize":
            self.parametrize_call(node)
            return
        for position in node.args:
            if isinstance(position, ast.Starred):
                raise _Refusal(position, "starred argument")
            if not _data(position):
                raise _Refusal(position, "mark argument that is not literal data")
            if short == "filterwarnings":
                self.warning_filter(position)
        for named in node.keywords:
            if named.arg is None:
                raise _Refusal(named.value, "keyword unpacking")
            if not _data(named.value):
                raise _Refusal(named.value, "mark argument that is not literal data")

    def warning_filter(self, node: ast.expr) -> None:
        if not _string_constant(node):
            raise _Refusal(node, "filterwarnings argument that is not a string")
        fields = node.value.split(":")
        category = fields[2].strip() if len(fields) > 2 else ""
        if category and not category.isidentifier():
            raise _Refusal(node, "filterwarnings category that is not a builtin warning name")

    def parametrize_call(self, node: ast.Call) -> None:
        if len(node.args) > 2:
            raise _Refusal(node, "parametrize with more than two positional arguments")
        for place, given in enumerate(node.args):
            if isinstance(given, ast.Starred):
                raise _Refusal(given, "starred argument")
            if place:
                self.argvalues(given)
            elif not _data(given):
                raise _Refusal(given, "parametrize argnames that are not literal data")
        for named in node.keywords:
            if named.arg not in _PARAMETRIZE_KEYWORDS:
                raise _Refusal(named.value, f"parametrize keyword {named.arg}")
            if named.arg == "argvalues":
                self.argvalues(named.value)
            elif not _data(named.value):
                raise _Refusal(named.value, f"parametrize {named.arg} that is not literal data")

    def argvalues(self, node: ast.expr) -> None:
        if _data(node):
            return
        if isinstance(node, ast.Name) and (self.lookup(node.id) or ("",))[0] == _DATA:
            return
        if not isinstance(node, (ast.List, ast.Tuple)):
            raise _Refusal(node, "parametrize argvalues that are not literal data")
        for element in node.elts:
            if _data(element) or self.data_call(element):
                continue
            if not (isinstance(element, ast.Call) and self.origin(element.func) == "pytest.param"):
                raise _Refusal(element, "parametrize argvalue that is not literal data or pytest.param")
            self.param_call(element)

    # -- decorators -------------------------------------------------------------------------

    def decorate(self, decorators: list[ast.expr], *, for_class: bool) -> None:
        inside_class = len(self.frames) > 1
        fixtures = [d for d in decorators if self.origin(_callee_and_called(d)[0]) == "pytest.fixture"]
        if fixtures and len(decorators) > 1:
            raise _Refusal(fixtures[0], "pytest.fixture combined with another decorator")
        for dec in decorators:
            callee, called = _callee_and_called(dec)
            full = self.origin(callee)
            if full is None:
                raise _Refusal(dec, f"decorator {_spelling(callee)} that is not imported from a library")
            if full.startswith("pytest.mark."):
                if self.mark_name(callee) is None:
                    raise _Refusal(dec, f"decorator {full}")
                self.check_mark(dec, may_parametrize=True)
            elif for_class:
                raise _Refusal(dec, f"class decorator {full}")
            else:
                self.library_decorator(dec, full, called, inside_class)

    def library_decorator(self, dec: ast.expr, full: str, called: bool, inside_class: bool) -> None:
        if full == "hypothesis.given":
            if not called:
                raise _Refusal(dec, "hypothesis.given without arguments")
            for item in _pairs(dec):
                self.value(item)
        elif full == "hypothesis.settings":
            if not called or dec.args:
                raise _Refusal(dec, "hypothesis.settings without keyword arguments only")
            for item in _pairs(dec):
                self.value(item)
        elif full == "hypothesis.example":
            if not called:
                raise _Refusal(dec, "hypothesis.example without arguments")
            for position in dec.args:
                if not _data(position):
                    raise _Refusal(position, "hypothesis.example argument that is not literal data")
            for named in dec.keywords:
                if named.arg is None or not _data(named.value):
                    raise _Refusal(named.value, "hypothesis.example argument that is not literal data")
        elif full == "hypothesis.strategies.composite":
            if called:
                raise _Refusal(dec, "hypothesis.strategies.composite called")
        elif full == "pytest.fixture":
            if called:
                self.fixture_arguments(dec)
        elif full in ("builtins.staticmethod", "builtins.classmethod"):
            if called or not inside_class:
                raise _Refusal(dec, f"decorator {full[9:]} outside a class body")
        else:
            raise _Refusal(dec, f"decorator {full}")

    def fixture_arguments(self, dec: ast.Call) -> None:
        if dec.args:
            raise _Refusal(dec, "pytest.fixture with positional arguments")
        for named in dec.keywords:
            if named.arg not in _FIXTURE_KEYWORDS:
                raise _Refusal(named.value, f"pytest.fixture keyword {named.arg}")
            if not _data(named.value):
                raise _Refusal(named.value, "pytest.fixture argument that is not literal data")

    # -- annotations and signatures ---------------------------------------------------------

    def typing_home(self, node: ast.AST) -> bool:
        full = self.origin(node)
        return full is not None and full.startswith(_ANNOTATION_HOMES)

    def annotate(self, node: ast.expr) -> None:
        if isinstance(node, ast.Name):
            return
        if isinstance(node, ast.Constant):
            if node.value is not None and not isinstance(node.value, str):
                raise _Refusal(node, "annotation that is not a string or None")
        elif isinstance(node, ast.Attribute):
            links, root = _attribute_links(node)
            hidden = next((link for link in links if link.attr.startswith("_")), None)
            if hidden is not None:
                raise _Refusal(hidden, f"private attribute {hidden.attr} in an annotation")
            if not isinstance(root, ast.Name):
                raise _Refusal(node, "annotation attribute of an expression")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            self.annotate(node.left)
            self.union_side(node.left)
            self.annotate(node.right)
            self.union_side(node.right)
        elif isinstance(node, ast.Subscript):
            if not (self.builtin_type(node.value) or self.typing_home(node.value)):
                raise _Refusal(node, "subscript of a class that is not a builtin type or a typing name")
            self.annotation_parts(node.slice)
        else:
            raise _Refusal(node, "annotation " + _kind_word(node))

    def union_side(self, side: ast.expr) -> None:
        """``|`` runs ``__or__`` at def time unless annotations are lazy."""
        if self.lazy_annotations or self.plain_operand(side):
            return
        raise _Refusal(side, "union in an annotation with a class that is not a builtin "
                             "type or a typing name")

    def plain_operand(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Constant):
            return node.value is None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.plain_operand(node.left) and self.plain_operand(node.right)
        head = node.value if isinstance(node, ast.Subscript) else node
        return self.builtin_type(head) or self.typing_home(head)

    def annotation_parts(self, node: ast.expr) -> None:
        if isinstance(node, (ast.Tuple, ast.List)):
            for element in node.elts:
                self.annotation_parts(element)
        elif not isinstance(node, ast.Constant):
            self.annotate(node)

    def signature(self, spec: ast.arguments, returns: ast.expr | None) -> None:
        for default in (*spec.defaults, *filter(None, spec.kw_defaults)):
            if not _data(default):
                raise _Refusal(default, "default value that is not literal data")
        named = [*spec.posonlyargs, *spec.args, *spec.kwonlyargs, spec.vararg, spec.kwarg]
        for parameter in named:
            if parameter is not None and parameter.annotation is not None:
                self.annotate(parameter.annotation)
        if returns is not None:
            self.annotate(returns)

    # -- statements -------------------------------------------------------------------------

    def run(self, body: list[ast.stmt]) -> None:
        for stmt in body:
            self.statement(stmt)

    def statement(self, stmt: ast.stmt) -> None:
        handler = getattr(self, "stmt_" + type(stmt).__name__, None)
        if handler is None:
            name = type(stmt).__name__
            raise _Refusal(stmt, _STATEMENT_WORDS.get(name, name))
        handler(stmt)

    def stmt_Expr(self, stmt: ast.Expr) -> None:
        if _string_constant(stmt.value):
            return
        raise _Refusal(stmt, "call statement" if isinstance(stmt.value, ast.Call) else "expression statement")

    def assignment_value(self, name: str, node: ast.expr) -> str:
        """Check the right-hand side of ``name = node`` and return the kind that ``name`` takes."""
        if name == "pytestmark":
            for mark in node.elts if isinstance(node, (ast.List, ast.Tuple)) else (node,):
                self.check_mark(mark, may_parametrize=True)
            return _OBJECT
        kind = self.value(node)
        return _DATA if _data(node) else kind

    def stmt_Assign(self, stmt: ast.Assign) -> None:
        if len(stmt.targets) != 1:
            raise _Refusal(stmt, "chained assignment")
        (target,) = stmt.targets
        if not isinstance(target, ast.Name):
            raise _Refusal(stmt, _TARGET_WORDS.get(type(target).__name__,
                                                   "assignment target " + type(target).__name__))
        kind = self.assignment_value(target.id, stmt.value)
        self.bind(stmt, target.id, kind, "assignment")

    def stmt_AnnAssign(self, stmt: ast.AnnAssign) -> None:
        target = stmt.target
        if not isinstance(target, ast.Name):
            raise _Refusal(stmt, _TARGET_WORDS.get(type(target).__name__,
                                                   "assignment target " + type(target).__name__))
        self.annotate(stmt.annotation)
        if stmt.value is None:
            self.vet_name(stmt, target.id, "annotation")
            return
        self.bind(stmt, target.id, self.assignment_value(target.id, stmt.value), "assignment")

    def stmt_Import(self, stmt: ast.Import) -> None:
        self.refuse_in_class(stmt)
        for alias in stmt.names:
            top = alias.name.split(".")[0]
            if alias.asname:
                self.bind(stmt, alias.asname, _IMPORT, "import", alias.name)
            else:
                self.bind(stmt, top, _IMPORT, "import", top)

    def stmt_ImportFrom(self, stmt: ast.ImportFrom) -> None:
        self.refuse_in_class(stmt)
        spelled = [alias.name for alias in stmt.names]
        if stmt.level == 0 and stmt.module == "__future__":
            other = [word for word in spelled if word != "annotations"]
            if other:
                raise _Refusal(stmt, f"from __future__ import {other[0]}")
            self.lazy_annotations = True
            return
        if "*" in spelled:
            raise _Refusal(stmt, "star import")
        prefix = "." * stmt.level + (stmt.module + "." if stmt.module else "")
        for alias in stmt.names:
            self.bind(stmt, alias.asname or alias.name, _IMPORT, "import", prefix + alias.name)

    def refuse_in_class(self, stmt: ast.stmt) -> None:
        if len(self.frames) > 1:
            raise _Refusal(stmt, "import in a class body")

    def stmt_FunctionDef(self, stmt: ast.FunctionDef) -> None:
        if stmt.type_params:
            raise _Refusal(stmt, "function with type parameters")
        if len(self.frames) > 1 and _dunder(stmt.name):
            raise _Refusal(stmt, f"def of dunder name {stmt.name}")
        self.decorate(stmt.decorator_list, for_class=False)
        self.signature(stmt.args, stmt.returns)
        self.bind(stmt, stmt.name, _DEF, "def")

    stmt_AsyncFunctionDef = stmt_FunctionDef

    def stmt_ClassDef(self, stmt: ast.ClassDef) -> None:
        if stmt.keywords:
            raise _Refusal(stmt, "class keyword (metaclass or class argument)")
        if stmt.type_params:
            raise _Refusal(stmt, "class with type parameters")
        if len(stmt.bases) > 1:
            raise _Refusal(stmt, "class with more than one base")
        if stmt.bases and self.origin(stmt.bases[0]) not in ALLOWED_BASES:
            raise _Refusal(stmt, "base class that is not object, unittest.TestCase or "
                                 "unittest.IsolatedAsyncioTestCase")
        self.decorate(stmt.decorator_list, for_class=True)
        self.frames.append({})
        try:
            self.run(stmt.body)
        finally:
            self.frames.pop()
        self.bind(stmt, stmt.name, _CLASS, "class")


def find_import_time_fault(source: str) -> tuple[int, str] | None:
    """Return the first import-time construct outside the allowlist as ``(line, construct)``.

    ``None`` means every construct that runs at import is allowed. The result is a refusal, never
    an exception, for source that does not parse (line 1), for nesting too deep to follow (line 1)
    and for any unexpected failure of the check (line 1).
    """
    try:
        module = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return 1, "source that does not parse"
    try:
        _Walk().run(module.body)
    except _Refusal as refusal:
        return refusal.line, refusal.text
    except Exception as exc:
        if isinstance(exc, (RecursionError, MemoryError)):
            return 1, "nesting that is too deep to check"
        return 1, f"check failed: {type(exc).__name__}"
    return None
