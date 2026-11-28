"""The import-time allowlist of a New_Test_File (pure; design H14, "The import-time allowlist").

``find_import_time_fault(source)`` walks every construct that runs when the module is imported
(module-level statements, decorators, default values, annotations and class bodies) and returns
``(line, construct)`` for the first one that the allowlist table of the design does not name, or
``None``. Function bodies are not checked: nothing in a body runs during import or collection.
The function is pure, total and deterministic. Names are resolved through the file's own
``import`` statements only, never through a project module.

**The allowlist is not proven sound by itself.** It rests on a review of each allowed callee in
the installed pytest and Hypothesis (``REVIEWED_VERSIONS``): a call at import time must not call
any value that the hardener wrote (a function, lambda, class or object of the file) and must not
read the caller's frame or globals. The result of that review is ``CALLEE_REVIEW``, one entry per
name: the version, the file read and what was found. A pin test fails when the installed pytest
or Hypothesis differs from the reviewed version, and a callee that calls back is taken off the
list. Where a callee takes a callable, the allowlist admits it only in the one place where the
review found that the library stores it and first calls it during a draw, inside a test body.

The identity check of ``collection.py`` is the second line: any collection that the static listing
did not predict refuses the Attempt. This module is an Attempt_Check rule. It is not part of the
proof isolation (Requirement 22.7).

Limits of the review, stated plainly. The eager strategy functions (``just``, ``one_of``,
``sampled_from``, ``from_type``) run their body at the call. The allowlist limits their arguments
to data, strategies and builtin type names, so no value of the file is called, but their bodies
were read only as far as ``defines_strategy`` shows (``hypothesis/strategies/_internal/utils.py``).
The literal-data rule is ``ast.literal_eval``: arithmetic such as ``10**3`` is refused.

Marks take literal data only. ``MarkDecorator.__call__`` returns its single positional argument
unchanged when that argument is callable or a class (``_pytest/mark/structures.py``), so
``@pytest.mark.<name>(<callable>)`` evaluates to the callable, which Python then applies as the
decorator: it is called with the ``def`` of the file at import. Every argument of every mark other
than ``parametrize`` must therefore be literal data, and ``parametrize`` takes literal
``argnames``, ``ids``, ``indirect`` and ``scope`` and ``argvalues`` made of literal data and
``pytest.param(<literal data>, id=<string>, marks=<marks>)``. The same rule holds for a mark in
``marks=`` and in the value of ``pytestmark``, the one name through which pytest reads marks from a
module or a class without a decorator.

Fixtures, ``setup_method``, ``setUp`` and the other xunit names are free again (design H14,
decision of 28 Nov 2026): the grant of an answer is the exit status of the one-id child process
that runs the test, so it no longer matters which Attempt code runs before the plugin's
``started`` line. What still matters here is only what runs while the file is imported and while
pytest collects it, because the collection record must be written before any Attempt code that
could change it has run. ``pytest.fixture`` is allowed as a decorator of a function, bare or with
literal keyword arguments (its ``__call__`` wraps the function and calls nothing). ``filterwarnings``
takes a category that is a builtin warning name only: pytest imports the module of a dotted
category (``_resolve_warning_category``) when the run starts. No callee that runs code given as a
string (``STRING_CODE_CALLEES``) is on the list or ever will be: a call of one at import time is
refused by name, whatever the rest of the list says. A call of a data constructor
(``DATA_CONSTRUCTORS``: ``decimal.Decimal``, ``datetime.date`` and the like) with literal
arguments is allowed as a value, so ``parametrize("v", [Decimal("1")])`` is accepted.
"""

from __future__ import annotations

import ast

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
FORBIDDEN_MARKS = ("skip", "skipif", "xfail", "hypothesis")  # Requirement 8.6; the judge's own marker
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
# Constructors of plain data in the standard library. A call with literal arguments only is a value
# (``parametrize("v", [Decimal("1")])``). Each reviewed on Python 3.12: it builds one object from
# its literal arguments and calls no value of the file and reads no frame or globals.
DATA_CONSTRUCTORS = frozenset({
    "decimal.Decimal", "fractions.Fraction", "datetime.date", "datetime.datetime", "datetime.time",
    "datetime.timedelta", "datetime.timezone", "uuid.UUID", "pathlib.PurePath",
    "pathlib.PurePosixPath", "pathlib.PureWindowsPath", "collections.Counter",
    "collections.OrderedDict", "collections.deque",
})
# Callees that run code given as a string. None is on the allowlist; a call of one is refused by
# name, so that no future entry can let one through.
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
_STRING_CODE_MODULES = ("timeit", "code", "codeop", "runpy", "doctest", "pdb", "bdb", "cProfile",
                        "profile", "trace", "pickle", "marshal", "shelve")

_PYTEST = "pytest 9.2.0"
_HYP = "hypothesis 6.150.0"
_MARKS = "_pytest/mark/structures.py"
_UTILS = "hypothesis/strategies/_internal/utils.py"
_LAZY = "hypothesis/strategies/_internal/lazy.py"
_STRATS = "hypothesis/strategies/_internal/strategies.py"
_CORE = "hypothesis/core.py"

_LAZY_CLAIM = (
    "wrapped by defines_strategy into a LazyStrategy: the definition runs at first use; the call "
    "at import stores its arguments and calls none of them")
_EAGER_CLAIM = (
    "eager definition: runs at the call and only reads its arguments; arguments are limited to "
    "data, strategies and builtin type names, so no value of the file is called")

# name -> (version, file read, what was found). One entry per allowed decorator and callee.
CALLEE_REVIEW: dict[str, tuple[str, str, str]] = {
    "pytest.mark.<name>": (
        _PYTEST, _MARKS,
        "MarkDecorator.__call__ calls no argument and reads no frame or globals, but with exactly "
        "one positional argument, no keyword, that is callable (not a lambda) or a class, it "
        "stores the mark on that argument and RETURNS THE ARGUMENT ITSELF; as a decorator, Python "
        "then calls the returned value with the def of the file at import "
        "(@pytest.mark.usefixtures(timeit.timeit) calls timeit.timeit(<def>)). So every argument "
        "of a mark is literal data, which is never callable and never a class; with literal "
        "arguments __call__ goes to with_args, which stores them in a new MarkDecorator. "
        "parametrize takes literal argnames, ids, indirect and scope, and argvalues of literal "
        "data and pytest.param. MarkGenerator.__getattr__ only builds a MarkDecorator (and may "
        "warn). The same holds for a mark in marks= and in pytestmark."),
    "pytest.fixture": (
        _PYTEST, "_pytest/fixtures.py",
        "fixture() builds a FixtureFunctionMarker from keyword values (scope, params, autouse, ids, "
        "name), and FixtureFunctionMarker.__call__ wraps the function in a FixtureFunctionDefinition; "
        "it calls neither the function nor an argument. A callable scope or ids would be called by "
        "pytest later, so the allowlist takes literal keyword values only."),
    "<DATA_CONSTRUCTORS>": (
        "python 3.12 standard library", "decimal, fractions, datetime, uuid, pathlib, collections",
        "each builds one object from its literal arguments; nothing is called back."),
    "pytest.param": (
        _PYTEST, _MARKS,
        "ParameterSet.param checks the types of marks and id and returns a tuple-like value; "
        "it calls nothing. Values are literal data, id a string literal, marks allowed marks "
        "with literal arguments."),
    "hypothesis.given": (
        _HYP, _CORE,
        "given() stores its arguments; run_test_as_given reads the signature of the test and "
        "builds wrapped_test. It calls no strategy and no test. The Ellipsis argument makes it "
        "evaluate type hints, so the allowlist refuses Ellipsis. given(...) returns its own "
        "decorator (run_test_as_given), never one of its arguments, so it does not have the "
        "return-the-argument pattern of MarkDecorator.__call__."),
    "hypothesis.settings": (
        _HYP, "hypothesis/_settings.py",
        "settings.__call__ stores the settings on the test function; keyword values only, "
        "literal or library objects. settings(...) returns a settings object, whose __call__ "
        "returns the test, never one of the keyword values."),
    "hypothesis.example": (
        _HYP, _CORE,
        "example.__call__ appends an Example to the test's explicit examples; arguments are "
        "literal data and are not called."),
    "hypothesis.strategies.composite": (
        _HYP, "hypothesis/strategies/_internal/core.py",
        "composite wraps the function in a strategy factory; the function is called only when a "
        "strategy built from it is drawn from. Bare use only."),
    "builtins.staticmethod": (_PYTEST, "(builtin)", "wraps the function; calls nothing."),
    "builtins.classmethod": (_PYTEST, "(builtin)", "wraps the function; calls nothing."),
    "hypothesis.strategies.<ALLOWED_STRATEGIES>": (
        _HYP, _UTILS + ", " + _LAZY,
        _LAZY_CLAIM + ". Exceptions (eager): just, one_of, sampled_from ('try'), from_type: "
        + _EAGER_CLAIM + "."),
    "hypothesis.strategies.builds": (
        _HYP, _UTILS,
        _LAZY_CLAIM + ". The target is a lambda, a def of the file or a builtin type name, and "
        "is first called during a draw, inside a test body."),
    "<strategy>.map": (
        _HYP, _LAZY + ", " + _STRATS,
        "LazyStrategy.map stores the callable and builds the strategy at first use; "
        "SearchStrategy.map reads it with is_identity_function (code inspection, no call). The "
        "lambda is first called during a draw."),
    "<strategy>.filter": (
        _HYP, _LAZY + ", " + _STRATS,
        "LazyStrategy.filter stores the condition; FilteredStrategy calls it during a draw."),
    "<strategy>.flatmap": (
        _HYP, _STRATS,
        "flatmap builds a FlatMapStrategy that stores the callable; it is first called during a "
        "draw."),
}

_STMT_NAMES: dict[type, str] = {
    ast.If: "if statement", ast.For: "for statement", ast.AsyncFor: "for statement",
    ast.While: "while statement", ast.Try: "try statement", ast.With: "with statement",
    ast.AsyncWith: "with statement", ast.Match: "match statement", ast.Assert: "assert statement",
    ast.Delete: "del statement", ast.Global: "global statement", ast.Nonlocal: "nonlocal statement",
    ast.AugAssign: "augmented assignment", ast.Return: "return statement",
    ast.Raise: "raise statement", ast.Pass: "pass statement", ast.Break: "break statement",
    ast.Continue: "continue statement",
}
if hasattr(ast, "TryStar"):
    _STMT_NAMES[ast.TryStar] = "try statement"
if hasattr(ast, "TypeAlias"):
    _STMT_NAMES[ast.TypeAlias] = "type statement"

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


class _Fault(Exception):
    def __init__(self, line: int, construct: str):
        super().__init__(construct)
        self.line = line
        self.construct = construct


def _fault(node: ast.AST, construct: str) -> _Fault:
    return _Fault(int(getattr(node, "lineno", 1) or 1), construct)


def _literal(node: ast.AST) -> bool:
    """Literal data: what ``ast.literal_eval`` accepts, and no Ellipsis anywhere inside."""
    try:
        ast.literal_eval(node)
    except Exception:
        return False
    return not any(isinstance(n, ast.Constant) and n.value is Ellipsis for n in ast.walk(node))


def _dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


class _Scope:
    def __init__(self, kind: str):
        self.kind = kind
        self.names: dict[str, tuple[str, str]] = {}  # name -> (kind, origin)


class _Checker:
    def __init__(self) -> None:
        self.module = _Scope("module")
        self.scopes: list[_Scope] = [self.module]
        self.lazy_annotations = False  # ``from __future__ import annotations``: none is evaluated

    # --- names ---------------------------------------------------------------------

    @property
    def scope(self) -> _Scope:
        return self.scopes[-1]

    def lookup(self, name: str) -> tuple[str, str] | None:
        found = self.scope.names.get(name)
        if found is None and self.scope is not self.module:
            found = self.module.names.get(name)
        return found

    def check_name(self, node: ast.AST, name: str, by: str, origin: str = "") -> None:
        if _dunder(name):
            raise _fault(node, f"dunder name {name}")
        if name.startswith("pytest_"):
            raise _fault(node, f"name {name} starts with pytest_")
        if by in ("import", "assignment") and name.startswith(("test", "Test")):
            if not (by == "import" and origin in TEST_BASE_IMPORTS):
                raise _fault(node, f"test name {name} bound by an {by}")

    def bind(self, node: ast.AST, name: str, kind: str, by: str, origin: str = "") -> None:
        self.check_name(node, name, by, origin)
        if name in self.scope.names:
            raise _fault(node, f"second binding of {name}")
        self.scope.names[name] = (kind, origin)

    def qualify(self, node: ast.AST) -> str | None:
        """Dotted origin of a name or an attribute chain through the file's imports, else ``None``."""
        if isinstance(node, ast.Name):
            found = self.lookup(node.id)
            if found is None:
                if node.id in ("object", "staticmethod", "classmethod"):
                    return "builtins." + node.id
                return None
            kind, origin = found
            if kind == "import" and origin and not origin.startswith("."):
                return origin
            return None
        if isinstance(node, ast.Attribute) and not node.attr.startswith("_"):
            head = self.qualify(node.value)
            return None if head is None else head + "." + node.attr
        return None

    def builtin_type(self, node: ast.AST) -> bool:
        return (isinstance(node, ast.Name) and node.id in BUILTIN_TYPE_NAMES
                and self.lookup(node.id) is None)

    # --- values --------------------------------------------------------------------

    def expr(self, node: ast.AST) -> str:
        """Check a value expression. Returns its kind: data, object, libobj or strategy."""
        if isinstance(node, ast.Constant):
            if node.value is Ellipsis:
                raise _fault(node, "ellipsis")
            return "data"
        if isinstance(node, (ast.UnaryOp, ast.BinOp)):
            if _literal(node):
                return "data"
            raise _fault(node, "arithmetic expression")
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            for elt in node.elts:
                if isinstance(elt, ast.Starred):
                    raise _fault(elt, "starred element")
                self.expr(elt)
            return "object"
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is None:
                    raise _fault(value, "dictionary unpacking")
                self.expr(key)
                self.expr(value)
            return "object"
        if isinstance(node, ast.Name):
            found = self.lookup(node.id)
            if found is None:
                if node.id in BUILTIN_TYPE_NAMES:
                    return "object"
                raise _fault(node, f"name {node.id} that the file does not bind")
            kind = found[0]
            if kind in ("def", "class"):
                raise _fault(node, f"name {node.id} of a {kind} used as a value")
            return "object" if kind == "import" else kind
        if isinstance(node, ast.Attribute):
            return self.chain(node)
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Lambda):
            raise _fault(node, "lambda outside map, filter, flatmap or builds")
        if isinstance(node, ast.JoinedStr):
            raise _fault(node, "f-string")
        if isinstance(node, ast.Starred):
            raise _fault(node, "starred element")
        raise _fault(node, _expr_name(node))

    def chain(self, node: ast.Attribute) -> str:
        root: ast.AST = node
        while isinstance(root, ast.Attribute):
            if root.attr.startswith("_"):
                raise _fault(root, f"private attribute {root.attr}")
            root = root.value
        if not isinstance(root, ast.Name):
            raise _fault(node, "attribute of an expression")
        found = self.lookup(root.id)
        if found is None:
            raise _fault(node, f"attribute of {root.id}, which the file does not bind")
        kind, origin = found
        if kind == "import" and not origin.startswith("."):
            return "libobj"
        if kind == "libobj":
            return "libobj"
        raise _fault(node, f"attribute of {root.id}, which is not an imported library name")

    def values(self, call: ast.Call, *, skip: int = 0) -> None:
        for arg in call.args[skip:]:
            if isinstance(arg, ast.Starred):
                raise _fault(arg, "starred argument")
            self.expr(arg)
        for kw in call.keywords:
            if kw.arg is None:
                raise _fault(kw.value, "keyword unpacking")
            self.expr(kw.value)

    def callable_arg(self, node: ast.AST) -> None:
        if isinstance(node, ast.Lambda):
            args = node.args
            for default in [*args.defaults, *(d for d in args.kw_defaults if d is not None)]:
                if not _literal(default):
                    raise _fault(default, "default value that is not literal data")
            return
        if isinstance(node, ast.Name):
            found = self.lookup(node.id)
            if found is not None and found[0] == "def":
                return
            if found is None and node.id in BUILTIN_TYPE_NAMES:
                return
        raise _fault(node, "callable argument that is not a lambda, a def of the file or a builtin type")

    def call(self, node: ast.Call) -> str:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in STRATEGY_METHODS:
            if self.expr(func.value) != "strategy":
                raise _fault(node, f".{func.attr} on a value that is not a strategy")
            if len(node.args) != 1 or node.keywords or isinstance(node.args[0], ast.Starred):
                raise _fault(node, f".{func.attr} needs exactly one positional callable")
            self.callable_arg(node.args[0])
            return "strategy"
        q = self.qualify(func)
        if q is None:
            raise _fault(node, f"call of {_dotted(func)}")
        if q in STRING_CODE_CALLEES or q.split(".", 1)[0] in _STRING_CODE_MODULES:
            raise _fault(node, f"call of {q}, which runs code given as a string")
        if q == "pytest.param":
            self.param(node)
            return "object"
        if q in DATA_CONSTRUCTORS:
            if not self.data_call(node):
                raise _fault(node, f"call of {q} with arguments that are not literal data")
            return "object"
        prefix = "hypothesis.strategies."
        if q.startswith(prefix) and q[len(prefix):] in ALLOWED_STRATEGIES:
            name = q[len(prefix):]
            if name == "from_type":
                if len(node.args) != 1 or node.keywords or not self.builtin_type(node.args[0]):
                    raise _fault(node, "from_type with an argument that is not a builtin type name")
            elif name == "builds":
                if not node.args or isinstance(node.args[0], ast.Starred):
                    raise _fault(node, "builds without a positional target")
                self.callable_arg(node.args[0])
                self.values(node, skip=1)
            else:
                self.values(node)
            return "strategy"
        raise _fault(node, f"call of {q}")

    def data_call(self, node: ast.AST) -> bool:
        """A call of a ``DATA_CONSTRUCTORS`` name with literal data arguments only."""
        if not isinstance(node, ast.Call) or self.qualify(node.func) not in DATA_CONSTRUCTORS:
            return False
        return (all(not isinstance(a, ast.Starred) and _literal(a) for a in node.args)
                and all(k.arg is not None and _literal(k.value) for k in node.keywords))

    def param(self, node: ast.Call) -> None:
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                raise _fault(arg, "starred argument")
            if not _literal(arg) and not self.data_call(arg):
                raise _fault(arg, "pytest.param value that is not literal data")
        for kw in node.keywords:
            if kw.arg == "id":
                if not (isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)):
                    raise _fault(kw.value, "pytest.param id that is not a string literal")
            elif kw.arg == "marks":
                self.marks(kw.value)
            else:
                raise _fault(kw.value, f"pytest.param keyword {kw.arg}")

    def marks(self, node: ast.AST) -> None:
        if isinstance(node, (ast.List, ast.Tuple)):
            for elt in node.elts:
                self.marks(elt)
            return
        self.mark(node, parametrize=False)

    def mark(self, node: ast.AST, *, parametrize: bool) -> None:
        """One mark: ``pytest.mark.<name>`` bare or called, outside ``FORBIDDEN_MARKS``, every
        argument literal data; ``parametrize`` (where allowed) with its own allowlisted arguments."""
        target = node.func if isinstance(node, ast.Call) else node
        name = self.mark_name(target)
        if name is None or (name == "parametrize" and not parametrize):
            raise _fault(node, "marks value that is not an allowed pytest.mark")
        if not isinstance(node, ast.Call):
            return
        if name == "parametrize":
            self.parametrize(node)
            return
        for arg in node.args:
            if isinstance(arg, ast.Starred):
                raise _fault(arg, "starred argument")
            if not _literal(arg):
                raise _fault(arg, "mark argument that is not literal data")
            if name == "filterwarnings":
                self.warning_filter(arg)
        for kw in node.keywords:
            if kw.arg is None:
                raise _fault(kw.value, "keyword unpacking")
            if not _literal(kw.value):
                raise _fault(kw.value, "mark argument that is not literal data")

    def warning_filter(self, arg: ast.AST) -> None:
        """A ``filterwarnings`` argument: a string whose category field (the third, after
        ``action:message:``) is empty or a builtin warning name, never a dotted name."""
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            raise _fault(arg, "filterwarnings argument that is not a string")
        parts = arg.value.split(":")
        category = parts[2].strip() if len(parts) > 2 else ""
        if category and not category.isidentifier():
            raise _fault(arg, "filterwarnings category that is not a builtin warning name")

    def mark_name(self, target: ast.AST) -> str | None:
        q = self.qualify(target)
        if q is None or not q.startswith("pytest.mark."):
            return None
        name = q[len("pytest.mark."):]
        if "." in name or name in FORBIDDEN_MARKS:
            return None
        return name

    # --- annotations, defaults, decorators ----------------------------------------

    def annotation(self, node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            if node.value is None or isinstance(node.value, str):
                return
            raise _fault(node, "annotation that is not a string or None")
        if isinstance(node, ast.Name):
            return
        if isinstance(node, ast.Attribute):
            root: ast.AST = node
            while isinstance(root, ast.Attribute):
                if root.attr.startswith("_"):
                    raise _fault(root, f"private attribute {root.attr} in an annotation")
                root = root.value
            if isinstance(root, ast.Name):
                return
            raise _fault(node, "annotation attribute of an expression")
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            # Evaluated at def time unless annotations are lazy: ``|`` calls the operands'
            # ``__or__``, so without ``from __future__ import annotations`` each side must be None,
            # a builtin type, a typing or collections.abc name, or a subscript or union of those.
            for side in (node.left, node.right):
                self.annotation(side)
                if not self.lazy_annotations and not self.union_operand(side):
                    raise _fault(side, "union in an annotation with a class that is not a builtin "
                                       "type or a typing name")
            return
        if isinstance(node, ast.Subscript):
            head = node.value
            ok = self.builtin_type(head)
            if not ok:
                q = self.qualify(head)
                ok = q is not None and (q.startswith("typing.") or q.startswith("collections.abc."))
            if not ok:
                raise _fault(node, "subscript of a class that is not a builtin type or a typing name")
            self.annotation_args(node.slice)
            return
        raise _fault(node, "annotation " + _expr_name(node))

    def union_operand(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Constant):
            return node.value is None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.union_operand(node.left) and self.union_operand(node.right)
        head = node.value if isinstance(node, ast.Subscript) else node
        if self.builtin_type(head):
            return True
        q = self.qualify(head)
        return q is not None and (q.startswith("typing.") or q.startswith("collections.abc."))

    def annotation_args(self, node: ast.AST) -> None:
        if isinstance(node, ast.Tuple):
            for elt in node.elts:
                self.annotation_args(elt)
        elif isinstance(node, ast.List):
            for elt in node.elts:
                self.annotation_args(elt)
        elif isinstance(node, ast.Constant):
            return
        else:
            self.annotation(node)

    def signature(self, args: ast.arguments, returns: ast.AST | None) -> None:
        for default in [*args.defaults, *(d for d in args.kw_defaults if d is not None)]:
            if not _literal(default):
                raise _fault(default, "default value that is not literal data")
        every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if args.vararg is not None:
            every.append(args.vararg)
        if args.kwarg is not None:
            every.append(args.kwarg)
        for arg in every:
            if arg.annotation is not None:
                self.annotation(arg.annotation)
        if returns is not None:
            self.annotation(returns)

    def decorators(self, node: ast.AST, decorators: list[ast.expr], *, is_class: bool) -> None:
        in_class_body = self.scope.kind == "class"
        fixtures = [d for d in decorators if self.qualify(d.func if isinstance(d, ast.Call) else d)
                    == "pytest.fixture"]
        if fixtures and len(decorators) > 1:
            # pytest raises at import for a fixture that carries a mark or a second fixture decorator
            raise _fault(fixtures[0], "pytest.fixture combined with another decorator")
        for dec in decorators:
            target = dec.func if isinstance(dec, ast.Call) else dec
            q = self.qualify(target)
            if q is None:
                raise _fault(dec, f"decorator {_dotted(target)} that is not imported from a library")
            if q.startswith("pytest.mark."):
                if self.mark_name(target) is None:
                    raise _fault(dec, f"decorator {q}")
                self.mark(dec, parametrize=True)
                continue
            if is_class:
                raise _fault(dec, f"class decorator {q}")
            if q == "hypothesis.given":
                if not isinstance(dec, ast.Call):
                    raise _fault(dec, "hypothesis.given without arguments")
                self.values(dec)
            elif q == "hypothesis.settings":
                if not isinstance(dec, ast.Call) or dec.args:
                    raise _fault(dec, "hypothesis.settings without keyword arguments only")
                self.values(dec)
            elif q == "hypothesis.example":
                if not isinstance(dec, ast.Call):
                    raise _fault(dec, "hypothesis.example without arguments")
                for arg in dec.args:
                    if not _literal(arg):
                        raise _fault(arg, "hypothesis.example argument that is not literal data")
                for kw in dec.keywords:
                    if kw.arg is None or not _literal(kw.value):
                        raise _fault(kw.value, "hypothesis.example argument that is not literal data")
            elif q == "hypothesis.strategies.composite":
                if isinstance(dec, ast.Call):
                    raise _fault(dec, "hypothesis.strategies.composite called")
            elif q == "pytest.fixture":
                if isinstance(dec, ast.Call):
                    if dec.args:
                        raise _fault(dec, "pytest.fixture with positional arguments")
                    for kw in dec.keywords:
                        if kw.arg not in ("scope", "params", "autouse", "ids", "name"):
                            raise _fault(kw.value, f"pytest.fixture keyword {kw.arg}")
                        if not _literal(kw.value):
                            raise _fault(kw.value, "pytest.fixture argument that is not literal data")
            elif q in ("builtins.staticmethod", "builtins.classmethod"):
                if isinstance(dec, ast.Call) or not in_class_body:
                    raise _fault(dec, f"decorator {q[len('builtins.'):]} outside a class body")
            else:
                raise _fault(dec, f"decorator {q}")

    def parametrize(self, dec: ast.Call) -> None:
        names = ("argnames", "argvalues", "ids", "indirect", "scope")
        if len(dec.args) > 2:
            raise _fault(dec, "parametrize with more than two positional arguments")
        for i, arg in enumerate(dec.args):
            if isinstance(arg, ast.Starred):
                raise _fault(arg, "starred argument")
            if i == 0:
                if not _literal(arg):
                    raise _fault(arg, "parametrize argnames that are not literal data")
            else:
                self.argvalues(arg)
        for kw in dec.keywords:
            if kw.arg not in names:
                raise _fault(kw.value, f"parametrize keyword {kw.arg}")
            if kw.arg == "argvalues":
                self.argvalues(kw.value)
            elif not _literal(kw.value):
                raise _fault(kw.value, f"parametrize {kw.arg} that is not literal data")

    def argvalues(self, node: ast.AST) -> None:
        """``argvalues`` of ``parametrize``: literal data, a name bound to literal data, or a list
        or tuple display of literal data and ``pytest.param`` calls. Nothing else, so pytest never
        iterates, compares or names an object of the file or of a library during collection."""
        if _literal(node):
            return
        if isinstance(node, ast.Name):
            found = self.lookup(node.id)
            if found is not None and found[0] == "data":
                return
            raise _fault(node, "parametrize argvalues that are not literal data")
        if not isinstance(node, (ast.List, ast.Tuple)):
            raise _fault(node, "parametrize argvalues that are not literal data")
        for elt in node.elts:
            if _literal(elt) or self.data_call(elt):
                continue
            if isinstance(elt, ast.Call) and self.qualify(elt.func) == "pytest.param":
                self.param(elt)
                continue
            raise _fault(elt, "parametrize argvalue that is not literal data or pytest.param")

    # --- statements ----------------------------------------------------------------

    def assigned(self, name: str, value: ast.AST) -> str:
        """Check the value of ``name = value`` and return the kind that the name binds.

        ``pytestmark`` is read by pytest as marks of the module or the class, so its value must
        be marks of the mark rows (a mark, or a list or tuple of marks), never any other value.
        Literal data binds the kind ``data``, which ``parametrize`` may take as ``argvalues``.
        """
        if name == "pytestmark":
            for elt in value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]:
                self.mark(elt, parametrize=True)
            return "object"
        kind = self.expr(value)
        return "data" if _literal(value) else kind

    def body(self, statements: list[ast.stmt], *, in_class: bool) -> None:
        for stmt in statements:
            self.statement(stmt, in_class=in_class)

    def statement(self, stmt: ast.stmt, *, in_class: bool) -> None:
        if isinstance(stmt, ast.Expr):
            if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                return
            raise _fault(stmt, "call statement" if isinstance(stmt.value, ast.Call)
                         else "expression statement")
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if in_class:
                raise _fault(stmt, "import in a class body")
            self.import_(stmt)
        elif isinstance(stmt, ast.Assign):
            if len(stmt.targets) != 1:
                raise _fault(stmt, "chained assignment")
            target = stmt.targets[0]
            if not isinstance(target, ast.Name):
                raise _fault(stmt, _target_name(target))
            self.bind(stmt, target.id, self.assigned(target.id, stmt.value), "assignment")
        elif isinstance(stmt, ast.AnnAssign):
            if not isinstance(stmt.target, ast.Name):
                raise _fault(stmt, _target_name(stmt.target))
            self.annotation(stmt.annotation)
            if stmt.value is None:
                self.check_name(stmt, stmt.target.id, "annotation")
            else:
                self.bind(stmt, stmt.target.id, self.assigned(stmt.target.id, stmt.value), "assignment")
        elif isinstance(stmt, _FUNCTIONS):
            if stmt.type_params:
                raise _fault(stmt, "function with type parameters")
            if in_class and _dunder(stmt.name):
                raise _fault(stmt, f"def of dunder name {stmt.name}")
            self.decorators(stmt, stmt.decorator_list, is_class=False)
            self.signature(stmt.args, stmt.returns)
            self.bind(stmt, stmt.name, "def", "def")
        elif isinstance(stmt, ast.ClassDef):
            self.class_(stmt)
        else:
            raise _fault(stmt, _STMT_NAMES.get(type(stmt), type(stmt).__name__))

    def import_(self, stmt: ast.Import | ast.ImportFrom) -> None:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.asname:
                    self.bind(stmt, alias.asname, "import", "import", alias.name)
                else:
                    top = alias.name.split(".")[0]
                    self.bind(stmt, top, "import", "import", top)
            return
        if stmt.module == "__future__" and stmt.level == 0:
            for alias in stmt.names:
                if alias.name != "annotations":
                    raise _fault(stmt, f"from __future__ import {alias.name}")
            self.lazy_annotations = True
            return
        for alias in stmt.names:
            if alias.name == "*":
                raise _fault(stmt, "star import")
            origin = "." * stmt.level + (stmt.module + "." if stmt.module else "") + alias.name
            self.bind(stmt, alias.asname or alias.name, "import", "import", origin)

    def class_(self, node: ast.ClassDef) -> None:
        if node.keywords:
            raise _fault(node, "class keyword (metaclass or class argument)")
        if node.type_params:
            raise _fault(node, "class with type parameters")
        if len(node.bases) > 1:
            raise _fault(node, "class with more than one base")
        if node.bases:
            base = self.qualify(node.bases[0])
            if base not in ALLOWED_BASES:
                raise _fault(node, "base class that is not object, unittest.TestCase or "
                                   "unittest.IsolatedAsyncioTestCase")
        self.decorators(node, node.decorator_list, is_class=True)
        inner = _Scope("class")
        self.scopes.append(inner)
        try:
            self.body(node.body, in_class=True)
        finally:
            self.scopes.pop()
        self.bind(node, node.name, "class", "class")


def _expr_name(node: ast.AST) -> str:
    names = {
        ast.Subscript: "subscript", ast.Compare: "comparison", ast.BoolOp: "boolean operation",
        ast.IfExp: "conditional expression", ast.NamedExpr: "named expression",
        ast.ListComp: "comprehension", ast.SetComp: "comprehension", ast.DictComp: "comprehension",
        ast.GeneratorExp: "generator expression", ast.Await: "await", ast.Yield: "yield",
        ast.YieldFrom: "yield", ast.FormattedValue: "f-string", ast.Slice: "slice",
    }
    return names.get(type(node), type(node).__name__)


def _target_name(target: ast.AST) -> str:
    if isinstance(target, ast.Attribute):
        return "attribute target"
    if isinstance(target, ast.Subscript):
        return "subscript target"
    if isinstance(target, (ast.Tuple, ast.List)):
        return "unpacking target"
    return "assignment target " + type(target).__name__


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else _expr_name(node))
    return ".".join(reversed(parts))


def find_import_time_fault(source: str) -> tuple[int, str] | None:
    """The first construct that runs at import and is not on the allowlist, or ``None``.

    Returns ``(line, construct)``. Pure, total and deterministic. A source that does not parse
    is a fault at line 1. Function bodies are not checked.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return 1, "source that does not parse"
    try:
        _Checker().body(tree.body, in_class=False)
    except _Fault as fault:
        return fault.line, fault.construct
    except (RecursionError, MemoryError):
        return 1, "nesting that is too deep to check"
    except Exception as exc:  # total: an unexpected shape is a refusal, never an acceptance
        return 1, f"check failed: {type(exc).__name__}"
    return None
