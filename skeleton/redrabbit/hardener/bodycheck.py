"""The body allowlist of a New_Test_File (pure; Requirement 22.13, design "The body allowlist").

``find_body_fault(source)`` walks the whole file, function bodies included, and returns
``(line, construct)`` for the first construct that the allowlist does not name, or ``None``. It extends
the method of ``importtime.py`` from import time to every statement of the file.

Why it exists. Python code in the test process can rebind any state that the process can reach, so no
check inside that process decides whether the test wrote a copy of a held module itself and imported it
(the N1 probe and the proofs of concept of reviews 2 and 3). Such a copy takes its bytes from the test
file, which is the same capability as ``exec(EMBEDDED_SOURCE)``, and that needs no import at all. The
operating system mask of ``isolation.held_masks`` closes the copy that already exists outside the
tree. This module closes the other kind, the copy the test writes. It is an Attempt_Check rule, not
isolation (Requirement 22.7): it refuses the file before any run.

What is refused, wherever it stands in the file:

* ``exec``, ``eval``, ``compile``, ``__import__``, ``globals``, ``locals``, ``vars``, ``breakpoint``,
  ``input`` and the other names of ``FORBIDDEN_NAMES``, as a name, a definition or a parameter;
* ``getattr``, ``setattr`` and ``delattr`` with a name that is not a string literal, or with a literal
  that names a reflective attribute (``FORBIDDEN_ATTRS``: ``__globals__``, ``__dict__``,
  ``__subclasses__``, ``f_globals`` and the like), and a ``setattr`` on a library object;
* the modules of ``FORBIDDEN_MODULES`` (``importlib``, ``runpy``, ``types``, ``ctypes``, ``gc``,
  ``builtins`` and their kin), however imported;
* a write to an attribute or item of a library object (``sys.path``, ``sys.modules``, ``os.environ``,
  ``json.dumps = ...``, ``os.readlink = ...``), and any use of ``sys.path``, ``sys.modules`` and the
  rest of ``sys`` that is not on the list;
* a file write: ``open`` with a mode that is not read-only, ``Path.write_text`` and the other names of
  ``WRITE_METHODS``, and every callee of ``os``, ``shutil``, ``tempfile`` and ``subprocess`` that the
  list does not name;
* the fixtures that reach pytest itself (``request``, ``pytestconfig``, ``pytester`` and the like), the
  ``monkeypatch`` and ``unittest.mock.patch`` forms that rebind a library object or take a target that
  is not a literal, and a library module passed around as a value.

What is allowed is a reference to a library name, resolved through the file's own imports, that the
pinned review ``BODY_REVIEW`` names. A name that resolves to no standard-library, pytest or Hypothesis
module is the project's own code or one of its dependencies and is not judged here: the tree is the
code under test, and what it does is judged by the boundary and by the exit status.

**Limits, stated plainly.** The review is of the standard library of Python 3.12 and of pytest 9.2.0
and Hypothesis 6.150.0 (``importtime.REVIEWED_VERSIONS``); a pin test fails when they differ. A name is
followed through the file's imports and through plain ``name = <library chain>`` assignments only, not
through containers, parameters or the return value of a call. An allowed callee that runs code it is
given (a library function that takes a string of code) is a residual risk, and is why the list is an
allowlist read like ``CALLEE_REVIEW`` and not a denylist. A callee that is project code is trusted as
the code under test. Honest patterns that this refuses: a test that writes a fixture file (``tmp_path``
with ``write_text``), runs a subprocess, or uses ``types.SimpleNamespace``. The hardener writes such a
test without them, or the Attempt is refused with the line and the construct.
"""

from __future__ import annotations

import ast
import builtins as _builtins
import importlib as _importlib
import types as _types

from redrabbit.hardener import imports as _imports

__all__ = [
    "BODY_REVIEW", "BODY_REVIEW_VERSIONS", "FORBIDDEN_ATTRS", "FORBIDDEN_MODULES", "FORBIDDEN_NAMES",
    "REVIEWED_BUILTINS", "WRITE_METHODS", "find_body_fault",
]

BODY_REVIEW_VERSIONS = {"python": "3.12", "pytest": "9.2.0", "hypothesis": "6.150.0"}

FORBIDDEN_MODULES = frozenset({
    "builtins", "importlib", "runpy", "types", "ctypes", "_ctypes", "gc", "imp", "_imp", "zipimport",
    "pkgutil", "inspect", "code", "codeop", "marshal", "pickle", "_pickle",
})
FORBIDDEN_NAMES = frozenset({
    "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "breakpoint", "input", "exit",
    "quit", "help", "__builtins__", "__loader__", "__spec__",
})
FORBIDDEN_ATTRS = frozenset({
    "__globals__", "__builtins__", "__dict__", "__code__", "__closure__", "__defaults__",
    "__kwdefaults__", "__func__", "__self__", "__wrapped__", "__subclasses__", "__getattribute__",
    "__getattr__", "__setattr__", "__delattr__", "__reduce__", "__reduce_ex__", "__loader__", "__spec__",
    "__import__", "__objclass__",
    "f_globals", "f_locals", "f_builtins", "f_back", "f_code", "f_trace", "gi_frame", "gi_code",
    "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "ag_frame", "ag_code", "tb_frame", "tb_next",
    "cell_contents", "co_code", "func_globals",
})
# Methods that create, change or remove a file, whatever the receiver is.
WRITE_METHODS = frozenset({
    "write_text", "write_bytes", "mkdir", "touch", "symlink_to", "hardlink_to", "link_to", "unlink",
    "rmdir", "rename", "chmod", "lchmod", "truncate", "mkfifo", "makedirs", "removedirs", "rmtree",
    "copytree", "copyfile", "copy2", "copymode", "move",
})
# Parameter names of the fixtures that reach pytest's own objects (the config, the plugin manager, the
# session, a nested pytest run).
FIXTURE_NAMES = frozenset({
    "pytester", "testdir", "doctest_namespace", "tmp_path_factory", "tmpdir_factory",
})
# ``request`` and ``pytestconfig`` stay available for what ordinary tests read from them; every other
# attribute (``config``, ``session``, ``getfixturevalue``, ``pluginmanager``, ``hook``) is refused, and so
# is passing either object on as a value.
_FIXTURE_ATTRS = {
    "request": frozenset({"node", "param", "fixturename", "scope", "function", "cls", "instance",
                          "addfinalizer", "applymarker", "keywords"}),
    "pytestconfig": frozenset({"rootpath", "rootdir", "inipath", "getoption", "getini", "option"}),
}
_NODE_ATTRS = frozenset({"name", "nodeid", "originalname", "get_closest_marker", "own_markers", "keywords",
                         "user_properties"})
_MONKEY_OBJECT = frozenset({"setattr", "delattr", "setitem", "delitem"})
_MONKEY_REFUSED = frozenset({"syspath_prepend", "chdir", "context", "undo"})
_MONKEY_ENV = frozenset({"setenv", "delenv"})
_PATCH_PREFIX = "unittest.mock.patch"
_ENV_PREFIXES = ("PYTHON", "PYTEST", "RR_", "REDRABBIT", "KIRO", "PATH", "LD_", "TMP", "TEMP", "HOME")
_ALLOWED_DUNDER_NAMES = frozenset({"__name__", "__file__", "__doc__", "__class__"})
_LIBRARY_TOPS = frozenset({"pytest", "_pytest", "pluggy", "hypothesis", "unittest"})

REVIEWED_BUILTINS = frozenset({
    "abs", "all", "any", "ascii", "bin", "bool", "bytearray", "bytes", "callable", "chr", "classmethod",
    "complex", "dict", "dir", "divmod", "enumerate", "filter", "float", "format", "frozenset", "hasattr",
    "hash", "hex", "id", "int", "isinstance", "issubclass", "iter", "len", "list", "map", "max",
    "memoryview", "min", "next", "object", "oct", "ord", "pow", "print", "property", "range", "repr",
    "reversed", "round", "set", "slice", "sorted", "staticmethod", "str", "sum", "super", "tuple", "type",
    "zip", "aiter", "anext", "NotImplemented", "Ellipsis", "None", "True", "False", "__debug__",
})
_GETATTR_FAMILY = frozenset({"getattr", "setattr", "delattr"})
_EXCEPTION_NAMES = frozenset(
    name for name, value in vars(_builtins).items()
    if isinstance(value, type) and issubclass(value, BaseException)
)

# --- the pinned review of the library names a body may use ---------------------------------------
# One entry per module: the standard library of Python 3.12 read for what each public name does. A
# module on ``_MODULES`` is allowed whole except ``_DENIED`` and every name that starts with an
# underscore. ``_MEMBERS`` names single objects (an entry ending ``.*`` is the object and everything
# beneath it). Nothing here runs code that it is given as a string, starts a process, writes a file,
# changes the import machinery or reads a frame.
_MODULES = (
    "math", "cmath", "decimal", "fractions", "itertools", "functools", "collections",
    "collections.abc", "copy", "datetime", "enum", "string", "re", "json", "textwrap", "uuid", "time",
    "random", "statistics", "struct", "hashlib", "hmac", "base64", "binascii", "bisect", "heapq", "array",
    "dataclasses", "typing", "abc", "contextlib", "weakref", "threading", "queue", "io", "numbers",
    "operator", "unicodedata", "fnmatch", "pprint", "reprlib", "difflib", "calendar", "secrets", "zlib",
    "csv", "ipaddress", "graphlib", "keyword", "contextvars", "warnings", "traceback", "errno", "stat",
    "pathlib", "os.path", "posixpath", "ntpath", "unittest.mock", "hypothesis.strategies",
    "hypothesis.stateful",
)
_MEMBERS = (
    "os.getcwd", "os.fspath", "os.fsencode", "os.fsdecode", "os.listdir", "os.scandir", "os.walk",
    "os.stat", "os.lstat", "os.getenv", "os.cpu_count", "os.getpid", "os.sep", "os.linesep", "os.name",
    "os.curdir", "os.pardir", "os.pathsep", "os.altsep", "os.extsep", "os.devnull", "os.PathLike",
    "os.urandom", "os.access", "os.readlink", "os.strerror", "os.stat_result", "os.DirEntry",
    "os.environ", "os.environ.get", "os.environ.copy", "os.environ.keys", "os.environ.items",
    "os.environ.values", "os.get_terminal_size", "os.R_OK", "os.W_OK", "os.X_OK", "os.F_OK",
    "sys.version_info", "sys.version", "sys.platform", "sys.maxsize", "sys.byteorder",
    "sys.argv", "sys.exit", "sys.getrecursionlimit", "sys.getsizeof", "sys.exc_info", "sys.float_info", "sys.int_info",
    "sys.implementation", "sys.hexversion", "sys.getdefaultencoding", "sys.getrefcount", "sys.executable",
    "sys.stdout.*", "sys.stderr.*", "sys.stdin.*", "sys.maxunicode", "sys.flags",
    "platform.system", "platform.python_version", "platform.python_implementation", "platform.machine",
    "logging.getLogger", "logging.DEBUG", "logging.INFO", "logging.WARNING", "logging.ERROR",
    "logging.CRITICAL", "logging.Handler", "logging.StreamHandler", "logging.Formatter",
    "logging.LogRecord", "logging.Logger", "logging.NullHandler", "logging.LoggerAdapter",
    "asyncio.run", "asyncio.sleep", "asyncio.gather", "asyncio.wait_for", "asyncio.Queue",
    "asyncio.Event", "asyncio.Lock", "asyncio.Semaphore", "asyncio.create_task", "asyncio.TimeoutError",
    "asyncio.CancelledError", "asyncio.iscoroutinefunction", "asyncio.ensure_future", "asyncio.wait",
    "asyncio.Future", "asyncio.iscoroutine",
    "unittest.TestCase.*", "unittest.IsolatedAsyncioTestCase.*",
    "pytest.raises", "pytest.approx", "pytest.param", "pytest.fixture", "pytest.fail", "pytest.warns",
    "pytest.deprecated_call", "pytest.mark.*", "pytest.RaisesExc", "pytest.ExceptionInfo",
    "hypothesis.given", "hypothesis.settings.*", "hypothesis.example", "hypothesis.assume",
    "hypothesis.note", "hypothesis.event", "hypothesis.target", "hypothesis.HealthCheck.*",
    "hypothesis.Phase.*", "hypothesis.Verbosity.*", "hypothesis.seed",
)
_DENIED = (
    "typing.get_type_hints", "typing.ForwardRef", "typing.evaluate_forward_ref", "operator.attrgetter",
    "operator.methodcaller", "contextlib.chdir", "io.open", "io.open_code", "io.FileIO",
    "threading.settrace", "threading.setprofile", "threading.settrace_all_threads",
    "threading.setprofile_all_threads", "threading.excepthook", "time.sleep", "warnings.showwarning",
    "string.Formatter", "hypothesis.settings.register_profile", "hypothesis.settings.load_profile",
    "hypothesis.strategies.register_type_strategy", "hypothesis.strategies.from_lark",
)
BODY_REVIEW = {
    "modules": _MODULES, "members": _MEMBERS, "denied": _DENIED,
    "versions": BODY_REVIEW_VERSIONS,
    "claim": ("each name was read in the standard library of Python 3.12, pytest 9.2.0 and Hypothesis "
              "6.150.0: it runs no code given as a string, starts no process, writes no file, changes no "
              "import state and reads no frame"),
}
_MODULE_SET = frozenset(_MODULES)
_MEMBER_EXACT = frozenset(m for m in _MEMBERS if not m.endswith(".*"))
_MEMBER_TREES = tuple(m[:-2] for m in _MEMBERS if m.endswith(".*"))


def _under(name: str, root: str) -> bool:
    return name == root or name.startswith(root + ".")


_MODULE_VALUED: dict[str, bool] = {}


def _module_valued(origin: str) -> bool:
    """True when a name of ``origin`` is a module that the review does not name: ``typing.sys`` is the
    real ``sys`` module, so an allowed module must not hand it out. Looked up on the installed library
    once (a module that cannot be imported or walked counts as one: fail closed)."""
    if origin not in _MODULE_VALUED:
        parts = origin.split(".")
        found = False
        try:
            obj: object = _importlib.import_module(parts[0])
            for i, part in enumerate(parts[1:], start=1):
                try:
                    obj = getattr(obj, part)
                except AttributeError:
                    obj = _importlib.import_module(".".join(parts[:i + 1]))
                if isinstance(obj, _types.ModuleType) and ".".join(parts[:i + 1]) not in _MODULE_SET:
                    found = True
                    break
        except Exception:  # noqa: BLE001 - an origin that cannot be walked is not allowed
            found = True
        _MODULE_VALUED[origin] = found
    return _MODULE_VALUED[origin]


def _allowed(origin: str) -> bool:
    """True when the review names the dotted ``origin`` of a library object."""
    if any(_under(origin, d) for d in _DENIED):
        return False
    if any(part.startswith("_") for part in origin.split(".")[1:]):
        return False
    if origin in _MEMBER_EXACT or any(_under(origin, t) for t in _MEMBER_TREES):
        return True
    return any(_under(origin, m) for m in _MODULES) and not _module_valued(origin)


def _is_module(origin: str) -> bool:
    return origin in _MODULE_SET or origin in _LIBRARY_TOPS or origin in _imports.STDLIB_NAMES


def _library(origin: str) -> bool:
    top = origin.split(".", 1)[0]
    return bool(top) and not origin.startswith(".") and (
        top in _imports.STDLIB_NAMES or top in _LIBRARY_TOPS or top == "builtins")


class _Fault(Exception):
    def __init__(self, line: int, construct: str):
        super().__init__(construct)
        self.line = line
        self.construct = construct


def _fault(node: ast.AST, construct: str) -> _Fault:
    return _Fault(int(getattr(node, "lineno", 1) or 1), construct)


class _Body:
    def __init__(self, tree: ast.Module):
        self.tree = tree
        self.parents: dict[int, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[id(child)] = node
        self.imports: dict[str, set[str]] = {}
        self.bound: set[str] = set()
        self.fixtures: set[str] = set()  # ``request`` and ``pytestconfig`` where a function takes them
        self._collect()

    # --- names -------------------------------------------------------------------------------

    def _bind(self, name: str, origin: str | None = None) -> None:
        self.bound.add(name)
        if origin is not None:
            self.imports.setdefault(name, set()).add(origin)

    def _collect(self) -> None:
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        self._bind(a.asname, a.name)
                    else:
                        self._bind(a.name.split(".", 1)[0], a.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom):
                base = ("." * node.level) + (node.module or "")
                for a in node.names:
                    if a.name != "*":
                        self._bind(a.asname or a.name, base + "." + a.name if base else a.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._bind(node.name)
            elif isinstance(node, ast.arg):
                self._bind(node.arg)
                if node.arg in _FIXTURE_ATTRS:
                    self.fixtures.add(node.arg)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self._bind(node.id)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                self._bind(node.name)
        # A name assigned from a library chain is another name for it (``p = os.path``): followed to a
        # fixed point, in any order.
        for _ in range(32):
            changed = False
            for node in ast.walk(self.tree):
                if isinstance(node, ast.Assign):
                    targets = [t for t in node.targets if isinstance(t, ast.Name)]
                    value = node.value
                elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and isinstance(node.target, ast.Name):
                    targets = [node.target]
                    value = node.value
                else:
                    continue
                if value is None or not isinstance(value, (ast.Name, ast.Attribute)):
                    continue
                for origin in self.resolve(value):
                    for t in targets:
                        if origin not in self.imports.setdefault(t.id, set()):
                            self.imports[t.id].add(origin)
                            changed = True
            if not changed:
                break

    def resolve(self, node: ast.AST) -> list[str]:
        """Dotted origins of a name or attribute chain through the file's imports and aliases."""
        if isinstance(node, ast.Name):
            return sorted(self.imports.get(node.id, ()))
        if isinstance(node, ast.Attribute):
            return [head + "." + node.attr for head in self.resolve(node.value)]
        return []

    def root(self, node: ast.AST) -> ast.AST:
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        return node

    def library_rooted(self, node: ast.AST) -> bool:
        """True when a chain of attributes, items and calls starts at a library name (``warnings.catch_warnings()``)."""
        while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
            node = node.func if isinstance(node, ast.Call) else node.value
        return isinstance(node, ast.Name) and bool(self.library_origins(node))

    def library_origins(self, node: ast.AST) -> list[str]:
        return [o for o in self.resolve(node) if _library(o)]

    # --- the walk ----------------------------------------------------------------------------

    def run(self) -> _Fault | None:
        """The fault on the earliest line, or ``None``."""
        found: _Fault | None = None
        for node in ast.walk(self.tree):
            method = getattr(self, "n_" + type(node).__name__, None)
            if method is None:
                continue
            try:
                method(node)
            except _Fault as fault:
                if found is None or (fault.line, fault.construct) < (found.line, found.construct):
                    found = fault
        return found

    def n_Import(self, node: ast.Import) -> None:
        for a in node.names:
            if a.name.split(".", 1)[0] in FORBIDDEN_MODULES:
                raise _fault(node, f"import of {a.name}")
            if a.asname in FORBIDDEN_NAMES:
                raise _fault(node, f"name {a.asname}")

    def n_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        if module.split(".", 1)[0] in FORBIDDEN_MODULES and not node.level:
            raise _fault(node, f"import from {module}")
        for a in node.names:
            if a.name == "*" and not node.level and _library(module):
                raise _fault(node, f"star import from {module}")
            bound = a.asname or (a.name if _library(module) else None)
            if bound in FORBIDDEN_NAMES:
                raise _fault(node, f"name {bound}")

    def _check_args(self, node: ast.AST, args: ast.arguments) -> None:
        every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        every += [a for a in (args.vararg, args.kwarg) if a is not None]
        for a in every:
            if a.arg in FORBIDDEN_NAMES or a.arg in FIXTURE_NAMES:
                raise _fault(a, f"parameter {a.arg}")

    def n_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.name in FORBIDDEN_NAMES:
            raise _fault(node, f"definition of {node.name}")
        self._check_args(node, node.args)

    n_AsyncFunctionDef = n_FunctionDef

    def n_Lambda(self, node: ast.Lambda) -> None:
        self._check_args(node, node.args)

    def n_ClassDef(self, node: ast.ClassDef) -> None:
        if node.name in FORBIDDEN_NAMES:
            raise _fault(node, f"definition of {node.name}")

    def n_Name(self, node: ast.Name) -> None:
        name = node.id
        if name in FORBIDDEN_NAMES:
            raise _fault(node, f"name {name}")
        if not isinstance(node.ctx, ast.Load) or name in _ALLOWED_DUNDER_NAMES:
            return
        if name.startswith("__") and name.endswith("__") and name not in _ALLOWED_DUNDER_NAMES:
            if name not in self.bound:
                raise _fault(node, f"dunder name {name}")
        origins = self.library_origins(node)
        parent = self.parents.get(id(node))
        if name in self.fixtures and not (isinstance(parent, ast.Attribute) and parent.value is node):
            raise _fault(node, f"{name} passed on as a value")
        if isinstance(parent, ast.Attribute) and parent.value is node:
            return  # a chain: judged at its outermost attribute
        if origins:
            self._reference(node, origins)
            return
        if name in self.bound or name in self.imports:
            return
        if hasattr(_builtins, name) and name not in REVIEWED_BUILTINS and name not in _EXCEPTION_NAMES:
            if name in _GETATTR_FAMILY or name == "open":
                call = parent if isinstance(parent, ast.Call) and parent.func is node else None
                if call is None:
                    raise _fault(node, f"{name} used as a value")
                return
            raise _fault(node, f"builtin {name}")

    def _reference(self, node: ast.AST, origins: list[str]) -> None:
        parent = self.parents.get(id(node))
        for origin in origins:
            if not _allowed(origin):
                raise _fault(node, f"library name {origin}")
            if _is_module(origin):
                aliasing = (isinstance(parent, (ast.Assign, ast.AnnAssign)) and parent.value is node
                            and all(isinstance(t, ast.Name) for t in (
                                parent.targets if isinstance(parent, ast.Assign) else [parent.target])))
                if not aliasing:
                    raise _fault(node, f"library module {origin} used as a value")

    def n_Attribute(self, node: ast.Attribute) -> None:
        attr = node.attr
        if attr in FORBIDDEN_ATTRS:
            raise _fault(node, f"attribute {attr}")
        if attr in WRITE_METHODS:
            raise _fault(node, f"file write {attr}")
        base = node.value
        if isinstance(base, ast.Name) and base.id in self.fixtures and attr not in _FIXTURE_ATTRS[base.id]:
            raise _fault(node, f"{base.id}.{attr}")
        if (isinstance(base, ast.Attribute) and base.attr == "node" and isinstance(base.value, ast.Name)
                and base.value.id in self.fixtures and attr not in _NODE_ATTRS):
            raise _fault(node, f"{base.value.id}.node.{attr}")
        if attr.startswith("_") and not attr.startswith("__") and self.library_rooted(base):
            raise _fault(node, f"private attribute {attr} of a library object")
        if not isinstance(node.ctx, ast.Load):
            self._store(node)
        parent = self.parents.get(id(node))
        if isinstance(parent, ast.Attribute) and parent.value is node:
            return
        origins = self.library_origins(node)
        if origins:
            self._reference(node, origins)

    def n_Subscript(self, node: ast.Subscript) -> None:
        if not isinstance(node.ctx, ast.Load):
            self._store(node)

    def _store(self, node: ast.AST) -> None:
        root = self.root(node)
        if isinstance(root, ast.Name) and self.library_origins(root):
            raise _fault(node, f"write to the library object {root.id}")

    # --- calls -------------------------------------------------------------------------------

    def _literal_str(self, node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return None

    def _read_only(self, node: ast.Call, mode: ast.AST | None, what: str) -> None:
        for kw in node.keywords:
            if kw.arg is None or kw.arg == "opener":
                raise _fault(node, f"{what} with {kw.arg or 'unpacked keywords'}")
        if any(isinstance(a, ast.Starred) for a in node.args):
            raise _fault(node, f"{what} with starred arguments")
        if mode is None:
            return
        text = self._literal_str(mode)
        if text is None or not set(text) <= set("rbtU"):
            raise _fault(node, f"{what} that is not read-only")

    def _target_is_library(self, target: ast.AST | None) -> bool:
        if target is None:
            return True
        text = self._literal_str(target)
        if text is not None:
            return _library(text.split(".", 1)[0].strip()) or text.split(".", 1)[0] in ("builtins", "sys", "os")
        if isinstance(target, (ast.Name, ast.Attribute)):
            root = self.root(target)
            return isinstance(root, ast.Name) and bool(self.library_origins(root))
        return True

    def n_Call(self, node: ast.Call) -> None:
        func = node.func
        args = node.args
        if isinstance(func, ast.Name):
            name = func.id
            if name in _GETATTR_FAMILY and name not in self.bound:
                if len(args) < 2 or any(isinstance(a, ast.Starred) for a in args):
                    raise _fault(node, f"{name} without a literal name")
                literal = self._literal_str(args[1])
                if literal is None:
                    raise _fault(node, f"{name} with a name that is not a string literal")
                if literal in FORBIDDEN_ATTRS or literal in FORBIDDEN_NAMES or literal in WRITE_METHODS:
                    raise _fault(node, f"{name} of {literal}")
                if name != "getattr" and self._target_is_library(args[0]):
                    raise _fault(node, f"{name} on a library object")
            elif name == "open" and name not in self.bound:
                self._read_only(node, args[1] if len(args) > 1 else next(
                    (k.value for k in node.keywords if k.arg == "mode"), None), "open")
            elif name == "type" and name not in self.bound:
                if len(args) != 1 or node.keywords:
                    raise _fault(node, "type with more than one argument")
        elif isinstance(func, ast.Attribute):
            if func.attr == "open" and not self.library_origins(func):
                self._read_only(node, args[0] if args else next(
                    (k.value for k in node.keywords if k.arg == "mode"), None), "open")
            receiver = func.value
            if isinstance(receiver, ast.Name) and receiver.id == "monkeypatch":
                self._monkeypatch(node, func.attr)
        for origin in self.library_origins(func):
            if _under(origin, _PATCH_PREFIX) and self._target_is_library(args[0] if args else None):
                raise _fault(node, "patch of a library object or of a target that is not literal")

    def _monkeypatch(self, node: ast.Call, method: str) -> None:
        args = node.args
        if method in _MONKEY_REFUSED:
            raise _fault(node, f"monkeypatch.{method}")
        if method in _MONKEY_OBJECT:
            if not args or self._target_is_library(args[0]):
                raise _fault(node, f"monkeypatch.{method} on a library object or a target that is not literal")
            if method in ("setattr", "delattr") and len(args) >= 2 and self._literal_str(args[0]) is None:
                literal = self._literal_str(args[1])
                if literal is None or literal in FORBIDDEN_ATTRS or literal.startswith("__"):
                    raise _fault(node, f"monkeypatch.{method} with a name that is not a plain literal")
        if method in _MONKEY_ENV:
            literal = self._literal_str(args[0]) if args else None
            if literal is None or literal.upper().startswith(_ENV_PREFIXES):
                raise _fault(node, f"monkeypatch.{method} of a name that is not a plain literal")


def find_body_fault(source: str) -> tuple[int, str] | None:
    """The first construct of the whole file that the body allowlist does not name, else ``None``.

    Pure and total: source that does not parse is not this rule's business (``None``; the caller
    refuses it first), and a file that is nested too deeply to analyse is a fault, never ``None``.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    except (RecursionError, MemoryError, ValueError):
        return (1, "a file too deeply nested to analyse")
    try:
        fault = _Body(tree).run()
    except (RecursionError, MemoryError):
        return (1, "a file too deeply nested to analyse")
    return None if fault is None else (fault.line, fault.construct)
