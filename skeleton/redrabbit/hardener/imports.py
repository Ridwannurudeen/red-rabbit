"""The library rule and the forbidden-construct scan of the Attempt_Check (pure, ``ast`` only).

Nothing here touches the disk, git or a process. Every function that reads attempt source is
total: source that does not parse gives ``None`` (``attempt.check_attempt`` parses first and
refuses it with its own reason), and a source whose analysis cannot finish (nesting too deep)
gives a refusal tuple, never an exception and never "fine".

Name resolution is lexical and follows these forms only: ``import``, ``import ... as``,
``from ... import`` (``*`` only for the watched modules), and the rebinding of one name to a name
chain or to a literal ``__import__`` / ``import_module`` call through ``=``, an annotated assignment
or ``:=``, in any scope and in any order (``import time as t``, ``from time import sleep as s``,
``t = time``, ``a2 = a1`` defined before ``a1 = time``). The map is computed to a fixed point, so a
rebinding chain of any length is followed. A name bound to several targets is checked against all
of them, so within these forms the scan can refuse too much, never too little. The fixed point has
a work limit (``ALIAS_WORK_LIMIT``); a file whose names do not settle within it is refused, never
read as clean. Only targets that can lead to a name the checks look for are kept (``RESOLVED_NAMES``
and their prefixes; a reference inside a forbidden name is kept as that name), which keeps the map
finite. A reference that resolves to a forbidden name is refused whether it is called, used as a
decorator or only mentioned (``marks=pytest.mark.skip``).

Limits, stated so that nobody reads more into this than it does: this is a rule of the
Attempt_Check (Requirements 8.6 and 9.3). It is not a complete guard and not proof isolation
(Requirement 22.7). Values that pass through any other form are not followed: tuple unpacking, loop
and ``with`` targets, parameters and their defaults, containers, attributes or items of other
objects, the return value of a function, and names built at run time through ``eval``, ``exec``,
``vars`` or ``sys.modules``.

One more rule of the Attempt_Check lives here (H14), with the same limits:

``find_unsafe_imports``  every module that a New_Test_File imports, anywhere in the file, must be
                         safe to import: no ``__main__`` component in any import, and a standard
                         library module must be on ``SAFE_STDLIB_IMPORTS`` (every dotted prefix of
                         it), with no private name. The list is an allowlist, not a denylist: a
                         module is on it only when importing it runs no program, starts no process
                         and writes nothing.

There is no rule against reaching the judge, the plugin or pytest's reporting (design H14, decision
of 28 Nov 2026): a denylist of spellings never covered the class and refused ordinary tests. What a
test body does is judged by the exit status of the process that ran it.
"""

from __future__ import annotations

import ast
import re
import sys
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

__all__ = [
    "ALIAS_UNSETTLED", "ALIAS_WORK_LIMIT", "Aliases", "BASE_FILE_LIMIT_BYTES",
    "FORBIDDEN_CONSTRUCTS", "NON_LITERAL_IMPORT", "RESOLVED_NAMES",
    "SAFE_STDLIB_IMPORTS", "STDLIB_NAMES", "ImportRef", "allowed_imports", "find_bad_imports",
    "find_forbidden_constructs", "find_unsafe_imports", "scan_base_imports",
    "scan_imports",
]

BASE_FILE_LIMIT_BYTES = 1_000_000  # a Base_Commit file over 1 MB is skipped (and counted)
NON_LITERAL_IMPORT = "<non-literal dynamic import>"
ALIAS_UNSETTLED = "<names not resolved within the work limit>"
ALIAS_WORK_LIMIT = 250_000  # rebinding evaluations before the alias map counts as not settled

_SKIPS = ("skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest")
FORBIDDEN_CONSTRUCTS = (
    "pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail", "pytest.skip",
    "pytest.xfail", "pytest.importorskip", "time.sleep",
    *(f"unittest.{n}" for n in _SKIPS),
    *(f"unittest.case.{n}" for n in _SKIPS),
)
_SKIP_TEST_METHOD = "skipTest"

# Dotted names whose call imports a module by a name given as data.
_IMPORTERS = frozenset(
    {"__import__", "builtins.__import__", "importlib.import_module", "importlib.__import__"}
)
# Modules whose attributes the scan follows through ``getattr`` and ``import *``.
_WATCHED = frozenset(
    {"time", "pytest", "pytest.mark", "unittest", "unittest.case", "importlib", "builtins"}
)
_STAR_NAMES = {
    "time": ("sleep",),
    "pytest": ("skip", "xfail", "importorskip", "mark"),
    "unittest": _SKIPS,
    "unittest.case": _SKIPS,
    "importlib": ("import_module", "__import__"),
    "builtins": ("__import__",),
}

# Every dotted name that a check reads through the alias map, here and in ``attempt.py`` (the
# ``given`` decorator for the arm floor, the unittest base classes for the test listing). A
# rebinding target that is none of these, no dotted prefix of one and not inside a forbidden name
# can never make a check fire, whatever attribute follows it, so the map leaves it out.
RESOLVED_NAMES = frozenset({
    *FORBIDDEN_CONSTRUCTS, *_IMPORTERS, *_WATCHED, "getattr", "builtins.getattr",
    "hypothesis.given", "hypothesis.core.given",
    "unittest.TestCase", "unittest.case.TestCase",
    "unittest.IsolatedAsyncioTestCase", "unittest.async_case.IsolatedAsyncioTestCase",
})
_PREFIXES = frozenset(
    ".".join(name.split(".")[:i]) for name in RESOLVED_NAMES for i in range(1, name.count(".") + 2)
)

# --- modules that are safe to import (H14, fix round 2) --------------------------------------
# An allowlist of the standard library. On it: modules that only define names when imported, and
# every public submodule of each package on it (a pin test checks that against the interpreter, and
# imports each one under an audit hook). Since H14 dropped the judge-reach rule, the modules that
# ordinary tests use and that the rule used to refuse (``gc``, ``inspect``, ``importlib``,
# ``pickle``, ``copyreg``, ``marshal``, ``timeit``, ``signal``, ``builtins``, ``atexit``,
# ``faulthandler``, ``tracemalloc``) are on it: importing them runs nothing. Not on it, among
# others: modules that run a program when imported (``antigravity``, ``this``, ``idlelib``,
# ``turtledemo``, ``ensurepip``, ``venv``, ``test``, ``lib2to3``, ``pydoc``, ``webbrowser``,
# ``tkinter``, ``turtle``), modules that run code given as text or bytes (``code``, ``codeop``,
# ``doctest``, ``runpy``, ``shelve``, ``pdb``, ``bdb``, ``profile``, ``cProfile``, ``trace``), and
# modules that reach the process (``ctypes``, ``pkgutil``, ``site``, ``sysconfig``,
# ``multiprocessing``).
_SAFE_MODULES = (
    "abc", "argparse", "array", "ast", "base64", "binascii", "bisect", "bz2", "calendar", "cmath",
    "codecs", "colorsys", "configparser", "contextlib", "contextvars", "copy", "csv",
    "dataclasses", "datetime", "decimal", "difflib", "enum", "errno", "filecmp", "fileinput",
    "fnmatch", "fractions", "functools", "genericpath", "getopt", "gettext", "glob", "graphlib",
    "gzip", "hashlib", "heapq", "hmac", "io", "ipaddress", "itertools", "keyword", "linecache",
    "locale", "lzma", "math", "mimetypes", "ntpath", "numbers", "operator", "optparse", "os",
    "os.path", "pathlib", "platform", "plistlib", "posixpath", "pprint", "queue", "quopri",
    "random", "reprlib", "sched", "secrets", "selectors", "shlex", "shutil", "socket", "stat",
    "statistics", "string", "struct", "subprocess", "sys", "tarfile", "tempfile", "textwrap",
    "threading", "time", "token", "tokenize", "traceback", "types", "typing", "unicodedata",
    "uuid", "warnings", "weakref", "zipfile", "zlib",
    "atexit", "builtins", "copyreg", "faulthandler", "gc", "inspect", "marshal", "pickle", "signal",
    "timeit", "tracemalloc",
)
_SAFE_PACKAGES = (
    "asyncio", "asyncio.base_events", "asyncio.base_futures", "asyncio.base_subprocess",
    "asyncio.base_tasks", "asyncio.constants", "asyncio.coroutines", "asyncio.events",
    "asyncio.exceptions", "asyncio.format_helpers", "asyncio.futures", "asyncio.locks",
    "asyncio.log", "asyncio.mixins", "asyncio.proactor_events", "asyncio.protocols",
    "asyncio.queues", "asyncio.runners", "asyncio.selector_events", "asyncio.sslproto",
    "asyncio.staggered", "asyncio.streams", "asyncio.subprocess", "asyncio.taskgroups",
    "asyncio.tasks", "asyncio.threads", "asyncio.timeouts", "asyncio.transports", "asyncio.trsock",
    "asyncio.unix_events", "asyncio.windows_events", "asyncio.windows_utils",
    "collections", "collections.abc",
    "concurrent", "concurrent.futures", "concurrent.futures.process", "concurrent.futures.thread",
    "email", "email.base64mime", "email.charset", "email.contentmanager", "email.encoders",
    "email.errors", "email.feedparser", "email.generator", "email.header", "email.headerregistry",
    "email.iterators", "email.message", "email.mime", "email.mime.application", "email.mime.audio",
    "email.mime.base", "email.mime.image", "email.mime.message", "email.mime.multipart",
    "email.mime.nonmultipart", "email.mime.text", "email.parser", "email.policy",
    "email.quoprimime", "email.utils",
    "html", "html.entities", "html.parser",
    "importlib", "importlib.abc", "importlib.machinery", "importlib.metadata", "importlib.readers",
    "importlib.resources", "importlib.resources.abc", "importlib.resources.readers",
    "importlib.resources.simple", "importlib.simple", "importlib.util",
    "http", "http.client", "http.cookiejar", "http.cookies", "http.server",
    "json", "json.decoder", "json.encoder", "json.scanner", "json.tool",
    "logging", "logging.config", "logging.handlers",
    "re",
    "sqlite3", "sqlite3.dbapi2", "sqlite3.dump",
    "tomllib",
    "unittest", "unittest.async_case", "unittest.case", "unittest.loader", "unittest.main",
    "unittest.mock", "unittest.result", "unittest.runner", "unittest.signals", "unittest.suite",
    "unittest.util",
    "urllib", "urllib.error", "urllib.parse", "urllib.request", "urllib.response",
    "urllib.robotparser",
    "xml", "xml.dom", "xml.dom.NodeFilter", "xml.dom.domreg", "xml.dom.expatbuilder",
    "xml.dom.minicompat", "xml.dom.minidom", "xml.dom.pulldom", "xml.dom.xmlbuilder", "xml.etree",
    "xml.etree.ElementInclude", "xml.etree.ElementPath", "xml.etree.ElementTree",
    "xml.etree.cElementTree", "xml.parsers", "xml.parsers.expat", "xml.sax", "xml.sax.expatreader",
    "xml.sax.handler", "xml.sax.saxutils", "xml.sax.xmlreader",
    "zoneinfo",
)
SAFE_STDLIB_IMPORTS = frozenset({*_SAFE_MODULES, *_SAFE_PACKAGES})
# The top-level names that the interpreter ships but ``sys.stdlib_module_names`` leaves out (the
# regression test package, whose ``test.autotest`` runs the whole suite, the frozen hello modules
# and the C test extensions), plus every top-level module or package that the interpreter's
# standard-library folders hold (``stdlib_folder_names``). Debian and Ubuntu add modules there
# (``_distutils_system_mod``, ``_sysconfigdata__linux_x86_64-linux-gnu``, ``sitecustomize``) that no
# constant lists: any module under the stdlib folder is standard library.


def stdlib_folder_names() -> frozenset[str]:
    """Top-level module and package names found in the standard-library folders of this interpreter.

    Read from ``sysconfig`` (``stdlib`` and ``platstdlib``, not ``site-packages`` or ``purelib``): a
    ``.py`` file, a package folder, or an extension module (``name.<tag>.so``, ``name.pyd``). The
    ``lib-dynload`` folder is read too. A folder that cannot be read counts as empty.
    """
    import os
    import sysconfig

    folders: set[str] = set()
    paths = sysconfig.get_paths()
    for key in ("stdlib", "platstdlib"):
        if paths.get(key):
            folders.add(paths[key])
    for folder in list(folders):
        folders.add(os.path.join(folder, "lib-dynload"))
    folders.add(os.path.join(sys.base_prefix, "DLLs"))
    names: set[str] = set()
    for folder in sorted(folders):
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(folder, entry)
            if entry == "site-packages" or entry == "__pycache__" or entry.startswith("."):
                continue
            if os.path.isdir(full):
                if entry.isidentifier():
                    names.add(entry)
                continue
            stem = entry.split(".", 1)[0]
            if entry.endswith((".py", ".pyd", ".so")) and stem and stem != "__init__":
                names.add(stem)
    return frozenset(names)


STDLIB_NAMES = frozenset({
    *sys.stdlib_module_names, "test", "__hello__", "__phello__", "_ctypes_test", "_testbuffer",
    "_testcapi", "_testclinic", "_testconsole", "_testimportmultiple", "_testinternalcapi",
    "_testmultiphase", "_testsinglephase", *stdlib_folder_names(),
})


class ImportRef(NamedTuple):
    line: int
    col: int
    name: str  # a top-level module name, or ``NON_LITERAL_IMPORT``
    kind: str  # "import" | "from" | "dynamic" | "non-literal"


# ---------------------------------------------------------------------------
# parsing and name resolution
# ---------------------------------------------------------------------------


def _parse(source: object) -> ast.AST | None:
    if not isinstance(source, str):
        return None
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _is_forbidden(name: str) -> str | None:
    for f in FORBIDDEN_CONSTRUCTS:
        if name == f or name.startswith(f + "."):
            return f
    return None


def _keep(target: str) -> str | None:
    """The form in which a rebinding target is kept in the alias map, or ``None`` to leave it out.

    A target inside a forbidden name is kept as that name (``time.sleep.x`` is ``time.sleep`` to
    every check), a name of ``RESOLVED_NAMES`` or a prefix of one as it is, and any other target
    below nothing else. Any other target, and any attribute after it, can never be a name that a
    check looks for.
    """
    hit = _is_forbidden(target)
    if hit:
        return hit
    if target in _PREFIXES:
        return target
    return None


def _is_importer(name: str) -> bool:
    return name in _IMPORTERS


def _literal_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_name_arg(call: ast.Call) -> tuple[bool, ast.AST | None]:
    """Return ``(has_argument, node)`` for the module-name argument of an import call."""
    if call.args:
        first = call.args[0]
        if isinstance(first, ast.Starred):
            return True, None
        return True, first
    for kw in call.keywords:
        if kw.arg == "name":
            return True, kw.value
    return False, None


class Aliases:
    """One alias map per file: local name -> set of dotted targets.

    ``settled`` is false when the rebindings did not reach a fixed point within
    ``ALIAS_WORK_LIMIT`` evaluations. The map is then partial, and every check that reads it must
    refuse the file instead of reading it as clean.
    """

    def __init__(self, tree: ast.AST) -> None:
        self.map: dict[str, set[str]] = {}
        self.settled = True
        nodes = list(ast.walk(tree))
        for node in nodes:
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        self._add(a.asname, a.name)
                    else:
                        top = a.name.split(".")[0]
                        self._add(top, top)
            elif isinstance(node, ast.ImportFrom):
                self._add_from(node)
        assigns: list[tuple[str, ast.AST]] = []
        for node in nodes:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        assigns.append((tgt.id, node.value))
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.value is not None:
                    assigns.append((node.target.id, node.value))
            elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
                assigns.append((node.target.id, node.value))
        self._settle(assigns)

    def _settle(self, assigns: Sequence[tuple[str, ast.AST]]) -> None:
        """Follow the rebindings to a fixed point, in any order and to any length.

        A rebinding is evaluated again whenever a name that its value mentions gained a target, so
        a chain written in reverse order settles in one evaluation per link. Targets only grow and
        are drawn from a finite set (the import targets, ``RESOLVED_NAMES`` and their prefixes),
        so the loop ends; the work limit bounds its cost on hostile input.
        """
        users: dict[str, list[int]] = {}
        for k, (_name, value) in enumerate(assigns):
            for sub in ast.walk(value):
                if isinstance(sub, ast.Name):
                    users.setdefault(sub.id, []).append(k)
        queue = deque(range(len(assigns)))
        queued = [True] * len(assigns)
        work = 0
        while queue:
            k = queue.popleft()
            queued[k] = False
            work += 1
            if work > ALIAS_WORK_LIMIT:
                self.settled = False
                return
            name, value = assigns[k]
            known = self.map.setdefault(name, set())
            new = {kept for t in self.resolve(value) if (kept := _keep(t)) is not None} - known
            if new:
                known |= new
                for j in users.get(name, ()):
                    if not queued[j]:
                        queued[j] = True
                        queue.append(j)

    def _add(self, name: str, target: str) -> None:
        self.map.setdefault(name, set()).add(target)

    def _add_from(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        for a in node.names:
            if node.level > 0:
                bound = a.asname or a.name
                if a.name != "*":
                    self._add(bound, "<relative>." + a.name)
                continue
            if a.name == "*":
                for n in _STAR_NAMES.get(module, ()):
                    self._add(n, f"{module}.{n}")
                continue
            self._add(a.asname or a.name, f"{module}.{a.name}" if module else a.name)

    def resolve(self, node: ast.AST | None) -> set[str]:
        """Dotted names an expression may stand for. Empty when it is not a name chain."""
        attrs: list[str] = []
        cur = node
        while isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
        attrs.reverse()
        bases: set[str]
        if isinstance(cur, ast.Name):
            bases = set(self.map.get(cur.id, ())) or {cur.id}
        elif isinstance(cur, ast.Call):
            bases = self._imported_by_call(cur)
        else:
            return set()
        if not attrs:
            return bases
        suffix = ".".join(attrs)
        return {f"{b}.{suffix}" for b in bases}

    def _imported_by_call(self, call: ast.Call) -> set[str]:
        """The module that ``__import__("x")`` or ``import_module("x")`` returns, when literal."""
        funcs = {f for f in self.resolve(call.func) if _is_importer(f)}
        if not funcs:
            return set()
        has_arg, arg = _call_name_arg(call)
        value = _literal_str(arg) if has_arg else None
        if not value or value.startswith("."):
            return set()
        out: set[str] = set()
        for f in funcs:
            plain_dunder = f.endswith("__import__") and len(call.args) <= 1 and not call.keywords
            out.add(value.split(".")[0] if plain_dunder else value)
        return out


def _located(nodes: Iterable[ast.AST]) -> Iterable[ast.AST]:
    for n in nodes:
        if hasattr(n, "lineno"):
            yield n


# ---------------------------------------------------------------------------
# forbidden constructs
# ---------------------------------------------------------------------------


def find_forbidden_constructs(source: str) -> tuple[int, str] | None:
    """First ``(line, construct)`` that skips, expects failure, imports-or-skips or sleeps.

    Refused: any reference that resolves (through the alias map) to ``pytest.mark.skip``,
    ``pytest.mark.skipif``, ``pytest.mark.xfail``, ``pytest.skip``, ``pytest.xfail``,
    ``pytest.importorskip``, ``unittest.skip`` (and its ``skipIf``, ``skipUnless``,
    ``expectedFailure`` and ``SkipTest`` relatives), ``time.sleep`` and the ``skipTest``
    method. A ``getattr`` on one of those modules with a non-literal name is refused too.
    A file whose alias map did not settle within the work limit gives ``(1, ALIAS_UNSETTLED)``.
    Returns ``None`` for clean source and for source that does not parse.
    """
    tree = _parse(source)
    if tree is None:
        return None
    try:
        return _forbidden_in(tree)
    except (RecursionError, MemoryError):
        return 1, "source too deeply nested to check"


def _forbidden_in(tree: ast.AST) -> tuple[int, str] | None:
    aliases = Aliases(tree)
    if not aliases.settled:
        return 1, ALIAS_UNSETTLED
    hits: list[tuple[int, int, str]] = []
    for node in _located(ast.walk(tree)):
        line, col = node.lineno, node.col_offset
        if isinstance(node, ast.Attribute):
            if node.attr == _SKIP_TEST_METHOD:
                hits.append((line, col, _SKIP_TEST_METHOD))
                continue
            for name in aliases.resolve(node):
                hit = _is_forbidden(name)
                if hit:
                    hits.append((line, col, hit))
                    break
        elif isinstance(node, ast.Name):
            for name in aliases.resolve(node):
                hit = _is_forbidden(name)
                if hit:
                    hits.append((line, col, hit))
                    break
        elif isinstance(node, ast.Call):
            hits.extend(_getattr_hits(node, aliases))
    if not hits:
        return None
    line, _col, construct = min(hits)
    return line, construct


def _getattr_hits(call: ast.Call, aliases: Aliases) -> list[tuple[int, int, str]]:
    if not {n for n in aliases.resolve(call.func) if n in ("getattr", "builtins.getattr")}:
        return []
    if len(call.args) < 2:
        return []
    watched = [b for b in aliases.resolve(call.args[0]) if b in _WATCHED]
    if not watched:
        return []
    key = _literal_str(call.args[1])
    pos = (call.lineno, call.col_offset)
    if key is None:
        return [(*pos, f"getattr({watched[0]}, <non-literal>)")]
    out: list[tuple[int, int, str]] = []
    for base in watched:
        full = f"{base}.{key}"
        hit = _is_forbidden(full)
        if hit:
            out.append((*pos, hit))
        elif _is_importer(full):
            out.append((*pos, f"getattr({base}, {key!r})"))
    return out


# ---------------------------------------------------------------------------
# imports
# ---------------------------------------------------------------------------


def scan_imports(source: str) -> tuple[ImportRef, ...]:
    """Every top-level module name that ``source`` imports, in source order.

    Covers ``import``, ``from ... import`` (relative imports are the project's own package and
    are left out), and ``__import__`` / ``importlib.import_module`` calls with a string literal.
    A dynamic import whose name is not a string literal, and any use of an import function
    that is not a direct call (``f = __import__``), is listed with ``NON_LITERAL_IMPORT``. When the
    alias map did not settle within the work limit the static ``import`` names are still listed,
    after one ``NON_LITERAL_IMPORT`` entry at line 1 (the dynamic ones could not be decided).
    Returns an empty tuple for source that does not parse.
    """
    tree = _parse(source)
    if tree is None:
        return ()
    try:
        return _imports_in(tree)
    except (RecursionError, MemoryError):
        return (ImportRef(1, 0, NON_LITERAL_IMPORT, "non-literal"),)


def _imports_in(tree: ast.AST) -> tuple[ImportRef, ...]:
    aliases = Aliases(tree)
    nodes = list(_located(ast.walk(tree)))
    call_funcs = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    refs: list[ImportRef] = []
    if not aliases.settled:
        refs.append(ImportRef(1, 0, NON_LITERAL_IMPORT, "non-literal"))
    for node in nodes:
        line, col = node.lineno, node.col_offset
        if isinstance(node, ast.Import):
            for a in node.names:
                refs.append(ImportRef(line, col, a.name.split(".")[0], "import"))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                refs.append(ImportRef(line, col, node.module.split(".")[0], "from"))
        elif isinstance(node, ast.Call):
            if any(_is_importer(n) for n in aliases.resolve(node.func)):
                has_arg, arg = _call_name_arg(node)
                value = _literal_str(arg) if has_arg else None
                if value is None:
                    refs.append(ImportRef(line, col, NON_LITERAL_IMPORT, "non-literal"))
                elif not value.startswith("."):
                    refs.append(ImportRef(line, col, value.split(".")[0], "dynamic"))
        elif isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in call_funcs:
            if any(_is_importer(n) for n in aliases.resolve(node)):
                refs.append(ImportRef(line, col, NON_LITERAL_IMPORT, "non-literal"))
    refs.sort(key=lambda r: (r.line, r.col))
    return tuple(refs)


def find_unsafe_imports(source: str) -> tuple[int, str] | None:
    """First ``(line, module)`` that is not safe to import, else ``None``.

    Every ``import`` and ``from ... import`` of the file is read, in bodies too (a body runs in the
    run process, before the judge's ``end`` line). Refused: any import with a ``__main__``
    component or name (``ensurepip.__main__``, ``from unittest import __main__``); a standard
    library module or any dotted prefix of it that is not on ``SAFE_STDLIB_IMPORTS``; a private
    name of a standard library module (``from os import _exit``). Every public submodule of a
    package on the list is itself on the list, so ``from <package> import <name>`` never imports
    a module that is not on it. A project module, or another library, is held only to the
    ``__main__`` rule (its own code is the project's). A top-level name that is both a project
    name and a standard library name is read as the standard library: that fails closed. Returns
    ``None`` for source that does not parse.
    """
    tree = _parse(source)
    if tree is None:
        return None
    try:
        for node in _located(ast.walk(tree)):
            if isinstance(node, ast.Import):
                for a in node.names:
                    bad = _unsafe_module(a.name)
                    if bad:
                        return node.lineno, bad
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if node.level == 0 and module == "__future__":
                    continue
                if node.level == 0:
                    bad = _unsafe_module(module)
                    if bad:
                        return node.lineno, bad
                elif "__main__" in module.split("."):
                    return node.lineno, "." * node.level + module
                stdlib = node.level == 0 and module.split(".")[0] in STDLIB_NAMES
                for a in node.names:
                    if a.name == "__main__" or (stdlib and a.name.startswith("_")):
                        return node.lineno, f"{module}.{a.name}"
    except (RecursionError, MemoryError):
        return 1, "source too deeply nested to check"
    return None


def _unsafe_module(dotted: str) -> str | None:
    parts = dotted.split(".")
    if "__main__" in parts:
        return dotted
    if parts[0] not in STDLIB_NAMES:
        return None
    for i in range(1, len(parts) + 1):
        prefix = ".".join(parts[:i])
        if prefix not in SAFE_STDLIB_IMPORTS:
            return prefix
    return None


def find_bad_imports(source: str, allowed: frozenset[str]) -> tuple[int, str] | None:
    """First ``(line, name)`` whose top-level module is not in ``allowed``, else ``None``.

    ``name`` is ``NON_LITERAL_IMPORT`` for a dynamic import whose argument is not a string
    literal. Relative imports are the project's own package and are never bad.
    """
    for ref in scan_imports(source):
        if ref.name == NON_LITERAL_IMPORT or ref.name not in allowed:
            return ref.line, ref.name
    return None


# ---------------------------------------------------------------------------
# the allowed set
# ---------------------------------------------------------------------------

_HYPOTHESIS_WORD = re.compile(r"(?<![A-Za-z0-9_-])hypothesis(?![A-Za-z0-9_-])", re.IGNORECASE)


def _own_names(path: str) -> set[str]:
    """Top-level names of the project's own packages and modules that a ``.py`` path gives."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if not parts or not parts[-1].endswith(".py"):
        return set()
    names: set[str] = set()
    if len(parts) == 1:
        names.add(parts[0][:-3])
    else:
        names.add(parts[0])
        if parts[0] == "src":
            names.add(parts[1][:-3] if len(parts) == 2 else parts[1])
    return {n for n in names if n.isidentifier()}


def scan_base_imports(base_py: Mapping[str, bytes]) -> tuple[frozenset[str], int]:
    """Top-level names imported by the Base_Commit ``.py`` files, and the number skipped.

    A file over ``BASE_FILE_LIMIT_BYTES``, not valid UTF-8, or that fails ``ast.parse`` is
    skipped and counted.
    """
    names: set[str] = set()
    skipped = 0
    for path in sorted(base_py):
        if not str(path).endswith(".py"):
            continue
        data = base_py[path]
        if not isinstance(data, (bytes, bytearray)) or len(data) > BASE_FILE_LIMIT_BYTES:
            skipped += 1
            continue
        try:
            text = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            skipped += 1
            continue
        if _parse(text) is None:
            skipped += 1
            continue
        names.update(r.name for r in scan_imports(text) if r.name != NON_LITERAL_IMPORT)
    return frozenset(names), skipped


def allowed_imports(base_py: Mapping[str, bytes], requirement_texts: Sequence[str]) -> frozenset[str]:
    """The Allowed_Imports of a project (Requirement 9.1, 9.2).

    The union of the standard library names of the running interpreter, ``pytest``, the
    project's own top-level names (first component of every Base_Commit ``.py`` path, the stem
    of root files, the second component below ``src/``), and every top-level name that a
    Base_Commit ``.py`` file imports. ``hypothesis`` is in it only when a Base_Commit file
    imports it or a ``requirements*.txt`` / ``pyproject.toml`` text names it as a word.
    """
    allowed: set[str] = set(sys.stdlib_module_names)
    allowed.add("pytest")
    for path in base_py:
        allowed |= _own_names(path)
    imported, _skipped = scan_base_imports(base_py)
    allowed |= imported
    if any(isinstance(t, str) and _HYPOTHESIS_WORD.search(t) for t in requirement_texts):
        allowed.add("hypothesis")
    return frozenset(allowed)
