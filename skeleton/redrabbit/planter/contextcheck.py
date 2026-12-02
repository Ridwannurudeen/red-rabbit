"""Context-independence analysis of the code around one edit. Pure, no file or process access.

``check_context`` answers one question about the slice of an edit: does any code that the edit
can reach, or that decides whether the edit is reached, read the run context? The run context
is the process arguments, ``sys.modules``, the environment, pytest and test-runner modules,
frames and inspection, source paths, clocks and random state.

The slice is the unit that holds the edit (the outermost function of a top-level definition or
class body with its decorators, or the statement at module or class level), every unit it reaches
by an exact name, by ``self`` / ``cls`` / ``super()`` method lookup, by an attribute call that names
a unit of the same module, or by an operator the edit sits in (the repository's definitions of the
matching dunder methods), and the controlling conditions of every call site of the unit, followed
up the call sites for ``MAX_CALLER_DEPTH`` levels. A class that the slice names is reached through
its header (decorators, bases, keywords), its class-level statements, its constructors
(``__init__``, ``__new__``, ``__init_subclass__``, ``__post_init__``) and the members that the slice
names (``C.m``); its other methods are reached only when the slice calls them.

The reads come in two kinds. A read that can tell a witness run from a suite run or from
production (process arguments, ``sys.modules``, the environment, pytest and other runner modules,
frames, inspection and tracebacks, the location of the code and other paths, dynamic code and
global lookups, strings that name the runner) refuses the edit. A read of a nondeterministic
input that cannot name the runner (a clock, random state) leaves the edit unverified.

Verdicts:

``context-free``
    No unit of the slice reads the context, and every name, import and call target of the slice
    resolved. This is a statement under the model below, not a proof for arbitrary Python.
``reads context``
    A unit of the slice names a forbidden module, name, attribute or string of the first kind, or
    reads ``__dict__`` of an imported name, or calls ``getattr`` (``hasattr``, ``setattr``,
    ``delattr``) on a module of the first kind, or the edited file cannot be parsed. The edit is
    refused.
``unresolved``
    The slice reads a clock or random state, or holds something that the analysis cannot follow (a
    third-party module, an unknown name, an attribute looked up by a computed name on an object of
    unknown type, a slice over the bound, a module of the slice that does not parse, an unparsable
    module that may hold callers). The edit is kept and published as unverified.

Model. Values that reach the slice through arguments are not followed; attribute calls on
receivers of unknown type are followed only by method name inside the same module and the
base classes of the enclosing class; implicit calls (operators, ``with``, iteration) are followed
only for the operator of the edit. A finite denylist cannot prove arbitrary Python
context-independent: the verdict ``context-free`` is the claim of this model, and nothing wider.
"""

from __future__ import annotations

import ast
import builtins
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "CONTEXT_FREE", "READS_CONTEXT", "UNRESOLVED", "ContextCheck", "FORBIDDEN_MODULES", "INPUT_MODULES",
    "check_context", "reads_context_bare", "MODEL_TEXT",
]

CONTEXT_FREE = "context-free"
READS_CONTEXT = "reads context"
UNRESOLVED = "unresolved"

MODEL_TEXT = (
    "context-free means: under a finite static model, no unit of the slice of the edit reads "
    "process arguments, sys.modules, the environment, pytest or other runner modules, frames or "
    "inspection, paths, clocks or random state, and every name of the slice resolved; values passed "
    "in through arguments and attribute calls on receivers of unknown type are not followed"
)

MAX_UNITS = 400
MAX_CALLER_DEPTH = 3
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_REASONS = 5

FORBIDDEN_MODULES = frozenset({
    "sys", "os", "posix", "nt", "posixpath", "ntpath", "genericpath", "pytest", "_pytest", "pluggy",
    "py", "inspect", "traceback", "linecache", "tokenize", "dis", "code", "codeop", "pdb", "bdb",
    "gc", "builtins", "__builtin__", "importlib", "pkgutil", "pkg_resources", "runpy", "site", "sysconfig",
    "time", "datetime", "calendar", "sched", "timeit", "random", "secrets", "uuid", "pathlib", "glob",
    "shutil", "tempfile", "platform", "getpass", "locale", "ctypes", "subprocess", "socket",
    "atexit", "signal", "faulthandler", "tracemalloc", "resource", "pwd", "grp", "unittest", "doctest",
    "hypothesis", "coverage", "__main__", "argparse", "optparse", "getopt", "trace", "cProfile", "profile",
    "symtable", "marshal", "zipimport", "imp",
})

# Modules of FORBIDDEN_MODULES that read a nondeterministic input which cannot name the runner: the
# edit is kept and published unverified, not refused (a time-based cache reads a clock by design).
INPUT_MODULES = {
    "time": "a clock", "datetime": "a clock", "calendar": "a clock", "sched": "a clock", "timeit": "a clock",
    "random": "random state", "secrets": "random state", "uuid": "random state",
}

# Names of forbidden modules that read nothing of the run: sleeping is not a read of a clock, and the
# listed sys values are the same in every run of one interpreter.
_PARTIAL_ALLOWED = {
    "time": frozenset({"sleep"}),
    "sys": frozenset({
        "maxsize", "maxunicode", "byteorder", "version_info", "hexversion", "float_info", "int_info",
        "hash_info", "float_repr_style", "getsizeof", "intern", "getdefaultencoding", "implementation",
    }),
}

# Bare names that are never part of a context-free slice.
_FORBIDDEN_BARE = frozenset({
    "__file__", "__builtins__", "__loader__", "__spec__", "__name__", "__package__", "__path__",
    "__cached__", "__import__", "globals", "locals", "vars", "dir", "eval", "exec", "compile", "open",
    "input", "breakpoint", "help", "exit", "quit", "copyright", "credits", "license",
})
_DYNAMIC_ATTR_CALLS = frozenset({"getattr", "setattr", "delattr", "hasattr"})
# The methods that a bare reference to a class reaches (a call constructs it).
_CONSTRUCTORS = ("__init__", "__new__", "__init_subclass__", "__post_init__")
_FORBIDDEN_ATTRS = frozenset({
    "argv", "orig_argv", "environ", "environb", "_getframe", "_current_frames", "_current_exceptions",
    "currentframe", "getframeinfo", "getouterframes", "getinnerframes", "format_stack", "extract_stack",
    "extract_tb", "f_back", "f_globals", "f_locals", "f_code", "f_builtins", "tb_frame", "tb_next",
    "gi_frame", "cr_frame", "ag_frame", "co_filename", "exc_info", "gettrace", "settrace", "setprofile",
})
_SAFE_DUNDER_ATTRS = frozenset({
    "__init__", "__new__", "__class__", "__name__", "__qualname__", "__doc__", "__len__", "__iter__",
    "__next__", "__getitem__", "__setitem__", "__delitem__", "__contains__", "__missing__", "__enter__",
    "__exit__", "__call__", "__repr__", "__str__", "__hash__", "__eq__", "__ne__", "__lt__", "__le__",
    "__gt__", "__ge__", "__bool__", "__add__", "__sub__", "__mul__", "__radd__", "__rsub__", "__rmul__",
    "__neg__", "__pos__", "__abs__", "__getattr__", "__setattr__", "__delattr__", "__reversed__",
    "__class_getitem__", "__set_name__", "__get__", "__set__", "__delete__", "__slots__", "__wrapped__",
    "__self__", "__func__", "__weakref__", "__copy__", "__deepcopy__", "__getstate__", "__setstate__",
    "__reduce__", "__sizeof__", "__index__", "__int__", "__float__", "__format__", "__bytes__",
})
_STRING_SUBSTRINGS = ("pytest", "rr-witness", "conftest")
_STRING_WORDS = frozenset({"sys", "argv", "environ", "modules", "__main__", "PYTEST_CURRENT_TEST"})
_COMPARE_DUNDERS = ("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__contains__", "__bool__",
                    "__hash__")
_ARITH_DUNDERS = tuple(
    f"__{r}{n}__" for n in ("add", "sub", "mul", "truediv", "floordiv", "mod", "pow", "lshift", "rshift",
                            "and", "or", "xor", "matmul") for r in ("", "r", "i")
)
_UNARY_DUNDERS = ("__neg__", "__pos__", "__invert__", "__bool__", "__abs__")
_SUBSCRIPT_DUNDERS = ("__getitem__", "__setitem__", "__delitem__", "__missing__", "__len__", "__contains__")
_BUILTIN_NAMES = frozenset(n for n in dir(builtins) if not n.startswith("_")) | frozenset(
    {"__debug__", "__class__"}
)
_STDLIB = frozenset(getattr(sys, "stdlib_module_names", ())) | {"__future__"}


@dataclass(frozen=True)
class ContextCheck:
    status: Literal["context-free", "reads context", "unresolved"]
    reason: str
    reasons: tuple[str, ...]
    units: int

    @property
    def ok(self) -> bool:
        """True when the edit may go on to the proof (not refused)."""
        return self.status != READS_CONTEXT

    @property
    def verified(self) -> bool:
        return self.status == CONTEXT_FREE


def reads_context_bare(name: str) -> bool:
    """Whether a bare name is on the denylist (for tests and other trusted code)."""
    return name in _FORBIDDEN_BARE


class _Stop(Exception):
    """The analysis found a forbidden read and stops."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Unparsable(Exception):
    def __init__(self, path: str, detail: str) -> None:
        super().__init__(path)
        self.path = path
        self.detail = detail


@dataclass(frozen=True)
class _ImportRef:
    module: str
    name: str | None
    level: int


class _Module:
    def __init__(self, path: str, tree: ast.Module) -> None:
        self.path = path
        self.tree = tree
        self.parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                self.parents[child] = parent
        self.imports: dict[str, list[_ImportRef]] = {}
        self.defs: dict[str, list[ast.stmt]] = {}
        self.star_imports: list[_ImportRef] = []
        self._scan(tree.body)

    def _scan(self, body: Iterable[ast.stmt]) -> None:
        for stmt in body:
            if isinstance(stmt, ast.Import):
                for a in stmt.names:
                    alias = a.asname or a.name.split(".")[0]
                    target = a.name if a.asname else a.name.split(".")[0]
                    self.imports.setdefault(alias, []).append(_ImportRef(target, None, 0))
            elif isinstance(stmt, ast.ImportFrom):
                for a in stmt.names:
                    ref = _ImportRef(stmt.module or "", a.name, stmt.level or 0)
                    if a.name == "*":
                        self.star_imports.append(ref)
                    else:
                        self.imports.setdefault(a.asname or a.name, []).append(ref)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defs.setdefault(stmt.name, []).append(stmt)
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                for t in targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                            self.defs.setdefault(n.id, []).append(stmt)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                for n in ast.walk(stmt.target):
                    if isinstance(n, ast.Name):
                        self.defs.setdefault(n.id, []).append(stmt)
                self._scan(stmt.body + stmt.orelse)
            elif isinstance(stmt, (ast.If, ast.While)):
                self._scan(stmt.body + stmt.orelse)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    if item.optional_vars is not None:
                        for n in ast.walk(item.optional_vars):
                            if isinstance(n, ast.Name):
                                self.defs.setdefault(n.id, []).append(stmt)
                self._scan(stmt.body)
            elif isinstance(stmt, ast.Try) or stmt.__class__.__name__ == "TryStar":
                self._scan(stmt.body)  # type: ignore[attr-defined]
                for h in stmt.handlers:  # type: ignore[attr-defined]
                    self._scan(h.body)
                self._scan(stmt.orelse + stmt.finalbody)  # type: ignore[attr-defined]


def _is_docstring(node: ast.AST, parent: ast.AST | None) -> bool:
    if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
        return False
    body = getattr(parent, "body", None)
    return isinstance(body, list) and bool(body) and body[0] is node and isinstance(
        parent, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    )


def _forbidden_string(value: object) -> str | None:
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8", errors="replace")
        except Exception:
            return None
    if not isinstance(value, str):
        return None
    low = value.casefold()
    for part in _STRING_SUBSTRINGS:
        if part in low:
            return f"the string {value[:40]!r} names the test runner"
    if value in _STRING_WORDS or low in _STRING_WORDS:
        return f"the string {value[:40]!r} names the run context"
    return None


def _stmt_bound(body: Iterable[ast.AST]) -> set[str]:
    """Names bound in one function scope, not entering nested scopes."""
    bound: set[str] = set()
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            continue  # decorators and bases evaluate outside; the body is a nested scope
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            for sub in ast.walk(node):
                if isinstance(sub, ast.NamedExpr) and isinstance(sub.target, ast.Name):
                    bound.add(sub.target.id)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                bound.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            bound.add(node.rest)
        stack.extend(ast.iter_child_nodes(node))
    return bound


def _assigned(stmt: ast.Assign | ast.AnnAssign) -> set[str]:
    """The plain names that an assignment statement binds."""
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
    return {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


def _declared_global(body: Iterable[ast.AST]) -> set[str]:
    names: set[str] = set()
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
        stack.extend(ast.iter_child_nodes(node))
    return names


def _function_locals(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    a = fn.args
    args = [*a.posonlyargs, *a.args, *a.kwonlyargs]
    if a.vararg:
        args.append(a.vararg)
    if a.kwarg:
        args.append(a.kwarg)
    bound = {x.arg for x in args} | _stmt_bound(fn.body)
    return frozenset(bound - _declared_global(fn.body))


class _Analyzer:
    def __init__(self, sources: Mapping[str, bytes]) -> None:
        self.sources = {p: b for p, b in sources.items() if p.endswith(".py")}
        self.mods: dict[str, _Module | _Unparsable] = {}
        self.visited: set[tuple[str, int, str]] = set()
        self._refs_seen: set[tuple[str, _ImportRef, str | None]] = set()
        self._refs_open: set[tuple[str, _ImportRef, str | None]] = set()
        self.reasons: list[str] = []
        self.units = 0
        self._suffix: dict[str, str] | None = None
        self._site_index: dict[str, list[tuple[str, ast.Call]]] | None = None
        self._reader_index: dict[str, list[tuple[str, ast.AST, str]]] | None = None
        self._unparsable_other: list[str] = []
        self._class_stack: list[tuple[_Module, ast.ClassDef]] = []

    # ---- modules
    def module(self, path: str) -> _Module:
        got = self.mods.get(path)
        if got is None:
            data = self.sources.get(path)
            if data is None:
                raise _Unparsable(path, "not a source file")
            try:
                got = _Module(path, ast.parse(data))
            except (SyntaxError, ValueError, RecursionError, MemoryError, UnicodeError) as exc:
                got = _Unparsable(path, f"{type(exc).__name__}")
            self.mods[path] = got
        if isinstance(got, _Unparsable):
            raise got
        return got

    def note(self, reason: str) -> None:
        if reason not in self.reasons and len(self.reasons) < MAX_REASONS:
            self.reasons.append(reason)

    # ---- import resolution
    def _dotted_index(self) -> dict[str, str]:
        if self._suffix is None:
            index: dict[str, str] = {}
            for path in sorted(self.sources):
                parts = path[:-3].split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                if not parts:
                    continue
                for i in range(len(parts)):
                    index.setdefault(".".join(parts[i:]), path)
            self._suffix = index
        return self._suffix

    def _relative(self, path: str, ref: _ImportRef) -> str | None:
        parts = path.split("/")[:-1]
        up = ref.level - 1
        if up > len(parts):
            return None
        base = parts[: len(parts) - up] if up else parts
        rest = ref.module.split(".") if ref.module else []
        target = [*base, *rest]
        for cand in ("/".join([*target, "__init__.py"]), "/".join(target) + ".py"):
            if target and cand in self.sources:
                return cand
            if not target and cand.endswith("__init__.py") and cand.lstrip("/") in self.sources:
                return cand
        if not target:
            return "__init__.py" if "__init__.py" in self.sources else None
        return None

    def resolve_ref(self, path: str, ref: _ImportRef) -> tuple[str, str]:
        """``(kind, value)``: forbidden / repo / stdlib / external / unknown."""
        if ref.level:
            target = self._relative(path, ref)
            if ref.name:
                sub = self._relative(path, _ImportRef((ref.module + "." if ref.module else "") + ref.name, None, ref.level))
                if sub is not None and (target is None or self._defines(target, ref.name) is False):
                    return "repo", sub
            if target is None:
                return "unknown", ref.module or "."
            return "repo", target
        root = ref.module.split(".")[0]
        if root in FORBIDDEN_MODULES:
            return "forbidden", ref.module
        index = self._dotted_index()
        if ref.module in index or root in index:
            module = index.get(ref.module)
            if module is None:
                return "unknown", ref.module
            if ref.name:
                sub = index.get(f"{ref.module}.{ref.name}")
                if sub is not None and self._defines(module, ref.name) is False:
                    return "repo", sub
            return "repo", module
        if root in _STDLIB:
            return "stdlib", ref.module
        return "external", ref.module

    def _defines(self, path: str, name: str) -> bool | None:
        """Whether the module binds ``name`` itself (``from . import name`` of its own submodule does not)."""
        mod = self.mods.get(path)
        if mod is None:
            try:
                mod = self.module(path)
            except _Unparsable:
                return None
        if isinstance(mod, _Unparsable):
            return None
        if name in mod.defs:
            return True
        return any(not (r.level == 1 and not r.module and r.name == name) for r in mod.imports.get(name, []))

    # ---- unit traversal
    def _enter(self, mod: _Module, node: ast.AST, tag: str = "") -> bool:
        key = (mod.path, id(node), tag)
        if key in self.visited:
            return False
        self.units += 1
        if self.units > MAX_UNITS:
            raise _Stop("")  # replaced by the caller: the bound is not a forbidden read
        self.visited.add(key)
        return True

    def check_unit(self, mod: _Module, node: ast.AST, scopes: tuple[frozenset[str], ...] = ()) -> None:
        """Check a definition or statement whole, following what it reaches."""
        if not self._enter(mod, node):
            return
        owner = mod.parents.get(node)
        classes: list[ast.ClassDef] = []
        cur = owner
        while cur is not None:
            if isinstance(cur, ast.ClassDef):
                classes.append(cur)
            cur = mod.parents.get(cur)
        saved = self._class_stack
        self._class_stack = [(mod, c) for c in reversed(classes)]
        try:
            if isinstance(owner, ast.ClassDef):
                bound = (frozenset(_stmt_bound(owner.body)),)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self._walk(mod, node, scopes, owner, bound)  # the decorators see the class scope
                else:
                    self._walk(mod, node, (*scopes, *bound), owner)  # a class-level statement
            else:
                self._walk(mod, node, scopes, owner, None)
        finally:
            self._class_stack = saved

    def _walk(self, mod: _Module, node: ast.AST, scopes: tuple[frozenset[str], ...], parent: ast.AST | None,
              decor: tuple[frozenset[str], ...] | None = None) -> None:
        if isinstance(node, ast.Expr) and _is_docstring(node, parent):
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            outer = decor if decor is not None else scopes
            for deco in node.decorator_list:
                self._walk(mod, deco, outer, node)
            a = node.args
            for d in [*a.defaults, *[k for k in a.kw_defaults if k is not None]]:
                self._walk(mod, d, outer, node)
            inner = (*scopes, _function_locals(node))
            for stmt in node.body:
                self._walk(mod, stmt, inner, node)
            return
        if isinstance(node, ast.Lambda):
            a = node.args
            for d in [*a.defaults, *[k for k in a.kw_defaults if k is not None]]:
                self._walk(mod, d, scopes, node)
            names = {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs]}
            if a.vararg:
                names.add(a.vararg.arg)
            if a.kwarg:
                names.add(a.kwarg.arg)
            self._walk(mod, node.body, (*scopes, frozenset(names)), node)
            return
        if isinstance(node, ast.ClassDef):
            for e in [*node.decorator_list, *node.bases, *[k.value for k in node.keywords]]:
                self._walk(mod, e, scopes, node)
            inner = (*scopes, frozenset(_stmt_bound(node.body)))
            self._class_stack.append((mod, node))
            try:
                for stmt in node.body:
                    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self._walk(mod, stmt, scopes, node, inner)
                    else:
                        self._walk(mod, stmt, inner, node)
            finally:
                self._class_stack.pop()
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            targets: set[str] = set()
            for gen in node.generators:
                for n in ast.walk(gen.target):
                    if isinstance(n, ast.Name):
                        targets.add(n.id)
            inner = (*scopes, frozenset(targets))
            for child in ast.iter_child_nodes(node):
                self._walk(mod, child, inner, node)
            return
        if isinstance(node, ast.Name):
            self._name(mod, node, scopes)
            return
        if isinstance(node, ast.Attribute):
            self._attribute(mod, node, scopes)
            return
        if isinstance(node, ast.Call):
            self._call(mod, node, scopes)
        if isinstance(node, ast.Constant):
            why = _forbidden_string(node.value)
            if why:
                raise _Stop(why)
            return
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            self._import_stmt(mod, node)
            return
        if isinstance(node, ast.Global) or isinstance(node, ast.Nonlocal):
            return
        for child in ast.iter_child_nodes(node):
            self._walk(mod, child, scopes, node)

    def _import_stmt(self, mod: _Module, node: ast.Import | ast.ImportFrom) -> None:
        refs: list[_ImportRef] = []
        if isinstance(node, ast.Import):
            refs = [_ImportRef(a.name, None, 0) for a in node.names]
        else:
            refs = [_ImportRef(node.module or "", a.name, node.level or 0) for a in node.names]
        for ref in refs:
            if ref.name == "*":
                self.note("star import in the slice")
                continue
            self._follow_ref(mod, ref, None)

    def _is_local(self, name: str, scopes: tuple[frozenset[str], ...]) -> bool:
        return any(name in s for s in scopes)

    def _name(self, mod: _Module, node: ast.Name, scopes: tuple[frozenset[str], ...]) -> None:
        name = node.id
        if not isinstance(node.ctx, ast.Load) or self._is_local(name, scopes):
            return
        if name in _FORBIDDEN_BARE:
            raise _Stop(f"the slice uses the name {name}")
        if name in mod.imports:
            for ref in mod.imports[name]:
                self._follow_ref(mod, ref, name)
            return
        if name in mod.defs:
            self._def_ref(mod, mod.defs[name])
            return
        if name in _BUILTIN_NAMES:
            return
        if mod.star_imports:
            self.note(f"name {name} may come from a star import")
            return
        self.note(f"name {name} is not resolved")

    # ---- definitions and classes that the slice names
    def _def_ref(self, mod: _Module, stmts: list[ast.stmt], attr: str | None = None) -> None:
        """A module-level name of ``mod`` (bound by ``stmts``), or its attribute ``attr``.

        A class is reached through ``_class_ref`` (the bare name) or ``_class_member`` (``C.attr``),
        never as a whole; any other binding statement is checked whole.
        """
        for stmt in stmts[:8]:
            if isinstance(stmt, ast.ClassDef):
                if attr is None:
                    self._class_ref(mod, stmt)
                else:
                    self._class_member(mod, stmt, attr)
            else:
                self.check_unit(mod, stmt)

    def _class_header(self, mod: _Module, cls: ast.ClassDef) -> bool:
        """The decorators, bases, keywords and class-level statements of ``cls``; False when seen.

        A base that names a class of the repository is reached through its own header only: a class
        statement evaluates its bases, it does not construct them.
        """
        if not self._enter(mod, cls, "header"):
            return False
        outer = self._scopes_of(mod, cls)
        for e in [*cls.decorator_list, *[k.value for k in cls.keywords]]:
            self._walk(mod, e, outer, cls)
        for base in cls.bases:
            found = self._class_of(mod, base, outer)
            if found is not None:
                self._class_header(*found)
            else:
                self._walk(mod, base, outer, cls)
        inner = (*outer, frozenset(_stmt_bound(cls.body)))
        saved = self._class_stack
        self._class_stack = [*saved, (mod, cls)]
        try:
            for stmt in cls.body:
                if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self._walk(mod, stmt, inner, cls)
        finally:
            self._class_stack = saved
        return True

    def _class_of(self, mod: _Module, expr: ast.AST, scopes: tuple[frozenset[str], ...]) -> tuple[_Module, ast.ClassDef] | None:
        """The repository class that a base expression names (``C`` or an imported ``C``), or None."""
        if not isinstance(expr, ast.Name) or self._is_local(expr.id, scopes) or expr.id in _FORBIDDEN_BARE:
            return None
        for stmt in mod.defs.get(expr.id, []):
            if isinstance(stmt, ast.ClassDef):
                return mod, stmt
        for ref in mod.imports.get(expr.id, [])[:2]:
            kind, value = self.resolve_ref(mod.path, ref)
            if kind == "repo" and ref.name and not self._is_submodule(value, ref.name):
                other = self.module(value)
                for stmt in other.defs.get(ref.name, []):
                    if isinstance(stmt, ast.ClassDef):
                        return other, stmt
        return None

    def _class_ref(self, mod: _Module, cls: ast.ClassDef) -> None:
        """A bare reference to a class (a call, a base, a value): its header and its constructors."""
        if self._class_header(mod, cls):
            for name in _CONSTRUCTORS:
                self._methods_of_class(mod, cls, name, 0)

    def _class_member(self, mod: _Module, cls: ast.ClassDef, attr: str) -> None:
        """``C.attr``: the header of ``C`` and the members named ``attr`` of ``C`` and its bases."""
        self._class_header(mod, cls)
        self._methods_of_class(mod, cls, attr, 0)

    # ---- imports
    def _is_submodule(self, path: str, name: str) -> bool:
        return path == f"{name}.py" or path.endswith((f"/{name}.py", f"/{name}/__init__.py")) or (
            path == f"{name}/__init__.py")

    def _submodule(self, path: str, name: str) -> str | None:
        """The repository module ``<package of path>.<name>``, when ``path`` is a package."""
        if not (path == "__init__.py" or path.endswith("/__init__.py")):
            return None
        folder = path[: -len("__init__.py")]
        for cand in (f"{folder}{name}.py", f"{folder}{name}/__init__.py"):
            if cand in self.sources:
                return cand
        return None

    def _follow_ref(self, mod: _Module, ref: _ImportRef, alias: str | None, attr: str | None = None) -> None:
        """An imported name, or its attribute ``attr``."""
        key = (mod.path, ref, attr)
        if key in self._refs_open:
            self.note(f"the import of {ref.name or ref.module} in {mod.path} is a re-export cycle")
            return
        if key in self._refs_seen:
            return  # already followed from another place of the slice
        self._refs_open.add(key)
        try:
            self._follow_ref_once(mod, ref, attr)
        finally:
            self._refs_open.discard(key)
            self._refs_seen.add(key)

    def _follow_ref_once(self, mod: _Module, ref: _ImportRef, attr: str | None) -> None:
        kind, value = self.resolve_ref(mod.path, ref)
        if kind == "forbidden":
            root = value.split(".")[0]
            allowed = _PARTIAL_ALLOWED.get(root)
            if allowed is not None and value == root and (
                    (ref.name is not None and ref.name in allowed) or (ref.name is None and attr in allowed)):
                return
            what = INPUT_MODULES.get(root)
            if what is not None:
                member = ref.name or attr
                self.note(f"the slice reads {what} ({value}.{member})" if member else f"the slice reads {what} ({value})")
                return
            raise _Stop(f"the slice imports {value}")
        if kind == "stdlib":
            return
        if kind == "external":
            self.note(f"the slice uses the third-party module {value.split('.')[0]}")
            return
        if kind == "unknown":
            self.note(f"import {value or '.'} is not resolved")
            return
        target = self.module(value)
        if ref.name and ref.name != "*" and not self._is_submodule(value, ref.name):
            # ``from m import name``: the object ``name`` of m, or its attribute
            found = target.defs.get(ref.name)
            if found:
                self._def_ref(target, found, attr)
                return
            again = [r for r in target.imports.get(ref.name, []) if not (target.path == mod.path and r == ref)]
            if again:
                for r in again[:4]:
                    self._follow_ref(target, r, ref.name, attr)
                return
            if target.star_imports:
                self.note(f"name {ref.name} of {value} may come from a star import")
            else:
                self.note(f"name {ref.name} of {value} is not resolved")
            return
        # a module (``import m``, ``from p import submodule``): its attribute
        if attr is not None:
            self._module_member(target, [attr])

    def _module_member(self, target: _Module, parts: list[str]) -> None:
        """``m.a.b...`` of the repository module ``target``: a definition, an import or a submodule."""
        for i, part in enumerate(parts):
            rest = parts[i + 1:]
            if part in target.defs:
                self._def_ref(target, target.defs[part], rest[0] if rest else None)
                return
            if part in target.imports:
                for r in target.imports[part][:4]:
                    self._follow_ref(target, r, part, rest[0] if rest else None)
                return
            sub = self._submodule(target.path, part)
            if sub is None:
                if target.star_imports:
                    self.note(f"name {part} of {target.path} may come from a star import")
                else:
                    self.note(f"name {part} of {target.path} is not resolved")
                return
            target = self.module(sub)

    def _check_attr_name(self, attr: str, of_import: bool) -> None:
        if attr in _FORBIDDEN_ATTRS:
            raise _Stop(f"the slice reads the attribute {attr}")
        if attr == "__dict__":
            if of_import:
                raise _Stop("the slice reads the attribute __dict__ of an imported name")
        elif attr.startswith("__") and attr.endswith("__") and attr not in _SAFE_DUNDER_ATTRS:
            raise _Stop(f"the slice reads the attribute {attr}")

    def _attribute(self, mod: _Module, node: ast.Attribute, scopes: tuple[frozenset[str], ...]) -> None:
        parts: list[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        parts.reverse()
        root = cur if isinstance(cur, ast.Name) and not self._is_local(cur.id, scopes) else None
        if root is not None and root.id in mod.imports and root.id not in _FORBIDDEN_BARE:
            # a dotted name rooted at an import: ``m.f``, ``pkg.mod.f``, ``C.method`` of an imported class
            for i, part in enumerate(parts):
                self._check_attr_name(part, True)
            for ref in mod.imports[root.id]:
                kind, value = self.resolve_ref(mod.path, ref)
                if kind == "repo" and not (ref.name and ref.name != "*" and not self._is_submodule(value, ref.name)):
                    self._module_member(self.module(value), parts)
                else:
                    self._follow_ref(mod, ref, root.id, parts[0])
            return
        self._check_attr_name(node.attr, False)
        value = node.value
        if (isinstance(value, ast.Name) and not self._is_local(value.id, scopes) and value.id in mod.defs
                and value.id not in _FORBIDDEN_BARE):
            self._def_ref(mod, mod.defs[value.id], node.attr)
            return
        self._walk(mod, value, scopes, node)

    def _call(self, mod: _Module, node: ast.Call, scopes: tuple[frozenset[str], ...]) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in _DYNAMIC_ATTR_CALLS and not self._is_local(func.id, scopes):
            arg = node.args[1] if len(node.args) > 1 else None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self._check_attr_name(arg.value, False)
            else:
                # The receiver is walked with the arguments: a module of the first kind refuses the
                # edit there. On an object of unknown type the lookup cannot be followed.
                self.note(f"the slice looks an attribute up by a computed name ({func.id})")
        if isinstance(func, ast.Attribute):
            self._follow_method(mod, func.attr, func.value, scopes)
        elif not isinstance(func, (ast.Name, ast.Attribute)):
            if not isinstance(func, ast.Call):
                self.note("the slice calls a computed expression")
            # a call of a call (``super().m()`` handled above, ``f()()``) is followed through its parts

    def _follow_method(self, mod: _Module, name: str, receiver: ast.AST, scopes: tuple[frozenset[str], ...]) -> None:
        """Follow ``receiver.name(...)``.

        ``self``, ``cls`` and ``super()`` reach the enclosing class, its bases and the subclasses of
        the same module. A class name reaches that class and its bases. Any other receiver reaches
        the non-dunder methods of that name in the same module.
        """
        is_self = isinstance(receiver, ast.Name) and receiver.id in ("self", "cls", "mcs")
        is_super = (isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Name)
                    and receiver.func.id == "super")
        if (is_self or is_super) and self._class_stack:
            cmod, cls = self._class_stack[-1]
            self._methods_of_class(cmod, cls, name, 0)
            for sub in self._subclasses(cmod, cls):
                self._methods_of_class(cmod, sub, name, 0, bases=False)
            return
        if isinstance(receiver, ast.Name) and not self._is_local(receiver.id, scopes):
            for stmt in mod.defs.get(receiver.id, []):
                if isinstance(stmt, ast.ClassDef):
                    self._methods_of_class(mod, stmt, name, 0)
                    return
            for ref in mod.imports.get(receiver.id, [])[:2]:
                kind, value = self.resolve_ref(mod.path, ref)
                if kind == "repo" and ref.name:
                    other = self.module(value)
                    for stmt in other.defs.get(ref.name, []):
                        if isinstance(stmt, ast.ClassDef):
                            self._methods_of_class(other, stmt, name, 0)
                            return
        if name.startswith("__") and name.endswith("__"):
            return
        count = 0
        for stmts in list(mod.defs.values()):
            for stmt in stmts:
                if isinstance(stmt, ast.ClassDef):
                    for item in stmt.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                            count += 1
                            if count <= 12:
                                self.check_unit(mod, item)

    def _methods_of_class(self, mod: _Module, cls: ast.ClassDef, name: str, depth: int, *, bases: bool = True) -> None:
        """The members named ``name`` of ``cls`` (methods, nested classes, class-level bindings) and of its bases."""
        for item in cls.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                self.check_unit(mod, item)
            elif isinstance(item, ast.ClassDef) and item.name == name:
                self._class_ref(mod, item)
            elif isinstance(item, (ast.Assign, ast.AnnAssign)) and name in _assigned(item):
                self.check_unit(mod, item)
        if not bases or depth > 5:
            return
        for base in cls.bases:
            if not isinstance(base, ast.Name):
                continue
            for stmt in mod.defs.get(base.id, []):
                if isinstance(stmt, ast.ClassDef):
                    self._methods_of_class(mod, stmt, name, depth + 1)
            for ref in mod.imports.get(base.id, [])[:2]:
                kind, value = self.resolve_ref(mod.path, ref)
                if kind != "repo" or not ref.name:
                    continue
                other = self.module(value)
                for stmt in other.defs.get(ref.name, []):
                    if isinstance(stmt, ast.ClassDef):
                        self._methods_of_class(other, stmt, name, depth + 1)

    def _subclasses(self, mod: _Module, cls: ast.ClassDef) -> list[ast.ClassDef]:
        found: list[ast.ClassDef] = []
        wanted = {cls.name}
        changed = True
        while changed and len(found) < 24:
            changed = False
            for stmts in list(mod.defs.values()):
                for stmt in stmts:
                    if (isinstance(stmt, ast.ClassDef) and stmt not in found and stmt is not cls
                            and any(isinstance(b, ast.Name) and b.id in wanted for b in stmt.bases)):
                        found.append(stmt)
                        wanted.add(stmt.name)
                        changed = True
        return found

    # ---- callers
    def _unparsable(self, path: str, detail: str) -> None:
        text = f"{path} ({detail})"
        if text not in self._unparsable_other:
            self._unparsable_other.append(text)

    def call_sites(self) -> dict[str, list[tuple[str, ast.Call]]]:
        """Every call of the repository by the name that it spells (a Name or the attribute)."""
        if self._site_index is None:
            index: dict[str, list[tuple[str, ast.Call]]] = {}
            for path in sorted(self.sources):
                try:
                    mod = self.module(path)
                except _Unparsable as exc:
                    self._unparsable(path, exc.detail)
                    continue
                for node in ast.walk(mod.tree):
                    if isinstance(node, ast.Call):
                        f = node.func
                        key = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
                        if key is not None:
                            index.setdefault(key, []).append((path, node))
            self._site_index = index
        return self._site_index

    def reader_index(self) -> dict[str, list[tuple[str, ast.AST, str]]]:
        """Every unit of the repository by the names that it loads.

        The kind is ``name`` (a name that is not local to the unit), ``modattr`` (an attribute of an
        imported name, ``m.X``) or ``attr`` (any other attribute, ``self.X``).
        """
        if self._reader_index is None:
            index: dict[str, list[tuple[str, ast.AST, str]]] = {}
            for path in sorted(self.sources):
                try:
                    mod = self.module(path)
                except _Unparsable as exc:
                    self._unparsable(path, exc.detail)
                    continue
                for unit in _units(mod):
                    local = _function_locals(unit) if isinstance(unit, (ast.FunctionDef, ast.AsyncFunctionDef)) else frozenset()
                    seen: set[tuple[str, str]] = set()
                    for n in ast.walk(unit):
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in local:
                            key = (n.id, "name")
                        elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
                            imported = isinstance(n.value, ast.Name) and n.value.id in mod.imports
                            key = (n.attr, "modattr" if imported else "attr")
                        else:
                            continue
                        if key not in seen:
                            seen.add(key)
                            index.setdefault(key[0], []).append((path, unit, key[1]))
            self._reader_index = index
        return self._reader_index

    def check_readers(self, mod: _Module, unit: ast.AST, depth: int) -> None:
        """A binding at module or class level: the units that read the names it binds, and their callers.

        This is the data analog of the call sites of a function: a constant changed outside a
        test-aware branch and read only inside it is a mutation of that branch.
        """
        if depth > MAX_CALLER_DEPTH or isinstance(unit, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        owner = mod.parents.get(unit)
        at_class = isinstance(owner, ast.ClassDef)
        count = 0
        for name in sorted(_stmt_bound([unit])):
            for path, reader, kind in self.reader_index().get(name, []):
                if reader is unit:
                    continue
                rmod = self.module(path)
                if at_class:
                    # a class attribute: read as an attribute, or by name in its own class body
                    if kind == "name" and mod.parents.get(reader) is not owner:
                        continue
                elif kind == "attr":
                    continue
                elif kind == "name" and rmod is not mod and name not in rmod.imports and not rmod.star_imports:
                    continue
                count += 1
                if count > 60:
                    self.note(f"the edit binds {name}, which has more than 60 readers")
                    return
                self.check_unit(rmod, reader)
                if isinstance(reader, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.check_callers(rmod, reader, 1)
                else:
                    self.check_readers(rmod, reader, depth + 1)

    def check_callers(self, mod: _Module, unit: ast.AST, depth: int) -> None:
        """The controlling conditions of every call site of ``unit``."""
        if depth > MAX_CALLER_DEPTH:
            return
        names: list[str] = []
        if isinstance(unit, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(unit.name)
            parent = mod.parents.get(unit)
            if unit.name == "__init__" and isinstance(parent, ast.ClassDef):
                names.append(parent.name)
            if isinstance(parent, ast.ClassDef) and unit.name in ("__call__",):
                names.append(parent.name)
        for name in names:
            for path, call in self.call_sites().get(name, [])[:60]:
                try:
                    site_mod = self.module(path)
                except _Unparsable:
                    continue
                self._check_site(site_mod, call, depth)

    def _check_site(self, mod: _Module, call: ast.Call, depth: int) -> None:
        # Walk up from the call: every test that decides whether it runs must be context-free.
        node: ast.AST = call
        scopes_chain: list[ast.AST] = []
        parent = mod.parents.get(node)
        top_unit: ast.AST | None = None
        while parent is not None:
            tests: list[ast.AST] = []
            if isinstance(parent, (ast.If, ast.While, ast.IfExp)):
                tests.append(parent.test)
            elif isinstance(parent, ast.BoolOp):
                idx = parent.values.index(node) if node in parent.values else 0
                tests.extend(parent.values[:idx])
            elif isinstance(parent, ast.comprehension):
                tests.extend(parent.ifs)
                tests.append(parent.iter)
            elif isinstance(parent, ast.Match):
                tests.append(parent.subject)
            elif isinstance(parent, ast.match_case) and parent.guard is not None:
                tests.append(parent.guard)
            elif isinstance(parent, (ast.For, ast.AsyncFor)):
                tests.append(parent.iter)
            elif isinstance(parent, (ast.With, ast.AsyncWith)):
                tests.extend(i.context_expr for i in parent.items)
            elif isinstance(parent, ast.Try) and node in parent.body:
                pass
            for t in tests:
                if _is_main_guard(t):
                    continue  # a script entry point runs under neither the suite nor a witness
                scopes = self._scopes_of(mod, t)
                self._walk(mod, t, scopes, parent)
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes_chain.append(parent)
                grand = mod.parents.get(parent)
                if isinstance(grand, (ast.Module, ast.ClassDef)):
                    top_unit = parent
            node, parent = parent, mod.parents.get(parent)
        if top_unit is not None and depth < MAX_CALLER_DEPTH:
            self.check_callers(mod, top_unit, depth + 1)

    def _scopes_of(self, mod: _Module, node: ast.AST) -> tuple[frozenset[str], ...]:
        chain: list[frozenset[str]] = []
        cur = mod.parents.get(node)
        while cur is not None:
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                chain.append(_function_locals(cur))
            cur = mod.parents.get(cur)
        return tuple(reversed(chain))

    # ---- dunders of the edit's operators
    def check_dunders(self, names: Iterable[str]) -> None:
        wanted = set(names)
        if not wanted:
            return
        for path in sorted(self.sources):
            try:
                mod = self.module(path)
            except _Unparsable:
                continue
            for node in ast.walk(mod.tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
                    self.check_unit(mod, node)


def _is_main_guard(test: ast.AST) -> bool:
    return (
        isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
        and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq) and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == "__main__"
    )


def _units(mod: _Module) -> Iterator[ast.AST]:
    """The units of a module, as ``_unit_of`` cuts them: each function, method or statement at module
    or class level (a class itself is not a unit; its methods and class-level statements are)."""
    for node in ast.walk(mod.tree):
        if (isinstance(node, ast.stmt) and not isinstance(node, ast.ClassDef)
                and isinstance(mod.parents.get(node), (ast.Module, ast.ClassDef))):
            yield node


def _unit_of(mod: _Module, line: int) -> ast.AST | None:
    """The unit that holds ``line``: the outermost function under a module or class, else the statement.

    The decorators of a definition belong to it.
    """
    best: ast.AST | None = None
    best_span = None
    for node in ast.walk(mod.tree):
        if not isinstance(node, ast.stmt):
            continue
        end = getattr(node, "end_lineno", None) or node.lineno
        start = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", ()))])
        if start <= line <= end:
            span = end - start
            if best is None or span < best_span:  # type: ignore[operator]
                best, best_span = node, span
    if best is None:
        return None
    cur: ast.AST = best
    chain: list[ast.AST] = []
    while cur is not None:
        chain.append(cur)
        cur = mod.parents.get(cur)  # type: ignore[assignment]
    outer_fn: ast.AST | None = None
    for node in chain:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            parent = mod.parents.get(node)
            if isinstance(parent, (ast.Module, ast.ClassDef)):
                outer_fn = node
    if outer_fn is not None:
        return outer_fn
    # a statement at module or class level: climb to the child of the Module or ClassDef
    for node in chain:
        if isinstance(mod.parents.get(node), (ast.Module, ast.ClassDef)) and not isinstance(node, ast.ClassDef):
            return node
    for node in chain:
        if isinstance(mod.parents.get(node), ast.Module):
            return node
    return best


def _operator_dunders(mod: _Module, lo: int, hi: int) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(mod.tree):
        ln = getattr(node, "lineno", None)
        if ln is None or not lo <= ln <= hi:
            continue
        if isinstance(node, ast.Compare):
            out.update(_COMPARE_DUNDERS)
        elif isinstance(node, (ast.BinOp, ast.AugAssign)):
            out.update(_ARITH_DUNDERS)
        elif isinstance(node, ast.UnaryOp):
            out.update(_UNARY_DUNDERS)
        elif isinstance(node, ast.Subscript):
            out.update(_SUBSCRIPT_DUNDERS)
        elif isinstance(node, (ast.If, ast.While, ast.IfExp, ast.BoolOp, ast.Assert)):
            out.add("__bool__")
    return out


def check_context(
    sources: Mapping[str, bytes], path: str, line: int, end_line: int | None = None
) -> ContextCheck:
    """The context-independence verdict of an edit at ``path:line`` of the (edited) ``sources``.

    ``sources`` maps repository paths to the bytes of every source file, with the edit applied.
    Total: any internal failure is a refusal (``reads context``) with the reason named.
    """
    try:
        return _check(sources, path, line, end_line if end_line is not None else line)
    except RecursionError:
        return ContextCheck(READS_CONTEXT, "the source is nested too deeply to analyse", ("nested too deeply",), 0)
    except Exception as exc:  # fail closed
        text = f"the analysis failed: {type(exc).__name__}"
        return ContextCheck(READS_CONTEXT, text, (text,), 0)


def _check(sources: Mapping[str, bytes], path: str, line: int, end_line: int) -> ContextCheck:
    total = sum(len(v) for v in sources.values())
    if path not in sources:
        text = f"{path} is not a source file of the analysis"
        return ContextCheck(READS_CONTEXT, text, (text,), 0)
    if total > MAX_SOURCE_BYTES:
        text = "the sources are over the analysis bound"
        return ContextCheck(UNRESOLVED, text, (text,), 0)
    an = _Analyzer(sources)
    try:
        mod = an.module(path)
    except _Unparsable as exc:
        text = f"{path} does not parse ({exc.detail})"
        return ContextCheck(READS_CONTEXT, text, (text,), 0)
    unit = _unit_of(mod, line)
    if unit is None:
        text = f"line {line} of {path} is outside every statement"
        return ContextCheck(READS_CONTEXT, text, (text,), 0)
    try:
        an.check_unit(mod, unit)
        an.check_dunders(_operator_dunders(mod, line, end_line))
        an.check_callers(mod, unit, 1)
        an.check_readers(mod, unit, 1)
        if an._unparsable_other:
            an.note("a module that does not parse may hold callers: " + an._unparsable_other[0])
    except _Stop as stop:
        if not stop.reason:
            text = f"the slice is over {MAX_UNITS} units"
            return ContextCheck(UNRESOLVED, text, (text,), an.units)
        return ContextCheck(READS_CONTEXT, stop.reason, (stop.reason,), an.units)
    except _Unparsable as exc:
        text = f"{exc.path} is reached by the slice and does not parse ({exc.detail})"
        return ContextCheck(READS_CONTEXT, text, (text,), an.units)
    if an.reasons:
        return ContextCheck(UNRESOLVED, an.reasons[0], tuple(an.reasons), an.units)
    return ContextCheck(CONTEXT_FREE, "", (), an.units)
