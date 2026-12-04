"""Import and construct rules of the Attempt_Check (Requirements 8.6 and 9.1 to 9.12).

The module is pure: it reads source text and nothing else (no disk, git or process). Each scan of
attempt source is total. Text that does not parse gives no finding, because ``attempt.check_attempt``
refuses it with its own reason. Text that is parsed but nested too deeply to analyse gives a refusal
tuple, never an exception and never a clean result.

Names are followed through imports and through rebinding (``=``, annotated assignment, ``:=``) of one
name to a name chain or to a literal ``__import__`` / ``import_module`` call. The alias map is a
fixed point under a work budget (``ALIAS_WORK_LIMIT``): a file that does not settle inside it is
refused. A name bound to several targets stands for all of them, so within these forms the scans can
refuse too much but never too little. Values that travel by any other route (tuple unpacking, loop
or ``with`` targets, parameters, containers, call results, ``eval``, ``sys.modules``) are not
followed. This is an Attempt_Check rule, not isolation (Requirement 22.7).

Rules offered here:

* ``find_forbidden_constructs``: skips, expected failures, ``importorskip`` and ``time.sleep``.
* ``find_bad_imports`` / ``scan_imports``: top-level modules outside the allowed set, and dynamic
  imports whose module name is not a string literal.
* ``find_unsafe_imports`` (H14): an import is refused when it names ``__main__``, a standard library
  module that is not on ``SAFE_STDLIB_IMPORTS``, or a private name of a standard library module.
* ``scan_base_imports`` / ``allowed_imports``: the allowed set computed from the Base_Commit.
"""

from __future__ import annotations

import ast
import os
import re
import sys
import sysconfig
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple

ALIAS_WORK_LIMIT = 250_000  # evaluations of rebindings before the alias map counts as unsettled
BASE_FILE_LIMIT_BYTES = 1_000_000  # a larger Base_Commit file is skipped and counted
ALIAS_UNSETTLED = "<names not resolved within the work limit>"
NON_LITERAL_IMPORT = "<non-literal dynamic import>"
_TOO_DEEP = "source too deeply nested to check"

__all__ = [
    "ALIAS_UNSETTLED", "ALIAS_WORK_LIMIT", "Aliases", "BASE_FILE_LIMIT_BYTES",
    "FORBIDDEN_CONSTRUCTS", "NON_LITERAL_IMPORT", "RESOLVED_NAMES",
    "SAFE_STDLIB_IMPORTS", "STDLIB_NAMES", "ImportRef", "allowed_imports", "find_bad_imports",
    "find_forbidden_constructs", "find_unsafe_imports", "scan_base_imports",
    "scan_imports",
]

_SKIPS = ("skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest")
FORBIDDEN_CONSTRUCTS = (
    "pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail", "pytest.skip",
    "pytest.xfail", "pytest.importorskip", "time.sleep",
    *(f"unittest.{n}" for n in _SKIPS),
    *(f"unittest.case.{n}" for n in _SKIPS),
)
_SKIP_METHOD = "skipTest"

_IMPORTERS = frozenset(
    {"__import__", "builtins.__import__", "importlib.import_module", "importlib.__import__"}
)
_GETATTRS = ("getattr", "builtins.getattr")
_WATCHED = frozenset(
    {"time", "pytest", "pytest.mark", "unittest", "unittest.case", "importlib", "builtins"}
)
# What ``from <module> import *`` binds, for the modules the scans watch.
_STAR_NAMES = {
    "time": ("sleep",),
    "pytest": ("skip", "xfail", "importorskip", "mark"),
    "unittest": _SKIPS,
    "unittest.case": _SKIPS,
    "importlib": ("import_module", "__import__"),
    "builtins": ("__import__",),
}

# Every dotted name that a check reads through the alias map (here and in ``attempt.py``). A
# rebinding target outside these names, their dotted prefixes and the inside of a forbidden name
# cannot make any check fire, so the alias map does not keep it.
RESOLVED_NAMES = frozenset({
    *FORBIDDEN_CONSTRUCTS, *_IMPORTERS, *_WATCHED, "getattr", "builtins.getattr",
    "hypothesis.given", "hypothesis.core.given",
    "unittest.TestCase", "unittest.case.TestCase",
    "unittest.IsolatedAsyncioTestCase", "unittest.async_case.IsolatedAsyncioTestCase",
})
_PREFIXES = frozenset(
    ".".join(name.split(".")[:i]) for name in RESOLVED_NAMES for i in range(1, name.count(".") + 2)
)

# Standard library modules that can be imported with no side effect: nothing runs, no process
# starts, nothing is written. Every public submodule of a package listed here is listed too (a pin
# test checks this against the running interpreter and imports each name under an audit hook).
# Left out on purpose: modules that run a program on import (``antigravity``, ``this``, ``idlelib``,
# ``turtledemo``, ``venv``, ``webbrowser``, ``tkinter``), modules that execute text (``code``,
# ``runpy``, ``doctest``, ``pdb``, ``profile``), and modules that reach the process (``ctypes``,
# ``multiprocessing``, ``site``, ``sysconfig``, ``pkgutil``).
SAFE_STDLIB_IMPORTS = frozenset("""
    abc argparse array ast asyncio
    asyncio.base_events asyncio.base_futures asyncio.base_subprocess asyncio.base_tasks asyncio.constants
    asyncio.coroutines asyncio.events asyncio.exceptions asyncio.format_helpers asyncio.futures
    asyncio.locks asyncio.log asyncio.mixins asyncio.proactor_events asyncio.protocols
    asyncio.queues asyncio.runners asyncio.selector_events asyncio.sslproto asyncio.staggered
    asyncio.streams asyncio.subprocess asyncio.taskgroups asyncio.tasks asyncio.threads
    asyncio.timeouts asyncio.transports asyncio.trsock asyncio.unix_events asyncio.windows_events
    asyncio.windows_utils atexit base64 binascii bisect
    builtins bz2 calendar cmath codecs
    collections collections.abc colorsys concurrent concurrent.futures
    concurrent.futures.process concurrent.futures.thread configparser contextlib contextvars
    copy copyreg csv dataclasses datetime
    decimal difflib email email.base64mime email.charset
    email.contentmanager email.encoders email.errors email.feedparser email.generator
    email.header email.headerregistry email.iterators email.message email.mime
    email.mime.application email.mime.audio email.mime.base email.mime.image email.mime.message
    email.mime.multipart email.mime.nonmultipart email.mime.text email.parser email.policy
    email.quoprimime email.utils enum errno faulthandler
    filecmp fileinput fnmatch fractions functools
    gc genericpath getopt gettext glob
    graphlib gzip hashlib heapq hmac
    html html.entities html.parser http http.client
    http.cookiejar http.cookies http.server importlib importlib.abc
    importlib.machinery importlib.metadata importlib.readers importlib.resources importlib.resources.abc
    importlib.resources.readers importlib.resources.simple importlib.simple importlib.util inspect
    io ipaddress itertools json json.decoder
    json.encoder json.scanner json.tool keyword linecache
    locale logging logging.config logging.handlers lzma
    marshal math mimetypes ntpath numbers
    operator optparse os os.path pathlib
    pickle platform plistlib posixpath pprint
    queue quopri random re reprlib
    sched secrets selectors shlex shutil
    signal socket sqlite3 sqlite3.dbapi2 sqlite3.dump
    stat statistics string struct subprocess
    sys tarfile tempfile textwrap threading
    time timeit token tokenize tomllib
    traceback tracemalloc types typing unicodedata
    unittest unittest.async_case unittest.case unittest.loader unittest.main
    unittest.mock unittest.result unittest.runner unittest.signals unittest.suite
    unittest.util urllib urllib.error urllib.parse urllib.request
    urllib.response urllib.robotparser uuid warnings weakref
    xml xml.dom xml.dom.NodeFilter xml.dom.domreg xml.dom.expatbuilder
    xml.dom.minicompat xml.dom.minidom xml.dom.pulldom xml.dom.xmlbuilder xml.etree
    xml.etree.ElementInclude xml.etree.ElementPath xml.etree.ElementTree xml.etree.cElementTree xml.parsers
    xml.parsers.expat xml.sax xml.sax.expatreader xml.sax.handler xml.sax.saxutils
    xml.sax.xmlreader zipfile zlib zoneinfo
""".split())


def stdlib_folder_names() -> frozenset[str]:
    """Top-level names that the interpreter's own library folders hold.

    The folders are the ``stdlib`` and ``platstdlib`` entries of ``sysconfig.get_paths()`` (read on
    every call), each one's ``lib-dynload`` child, and ``<base_prefix>/DLLs``. A folder that cannot be
    listed adds nothing. ``site-packages``, ``__pycache__`` and hidden entries never count.
    """
    configured = sysconfig.get_paths()
    roots = [configured[k] for k in ("stdlib", "platstdlib") if configured.get(k)]
    folders = sorted({*roots, *(os.path.join(r, "lib-dynload") for r in roots),
                      os.path.join(sys.base_prefix, "DLLs")})
    names: set[str] = set()
    for folder in folders:
        try:
            names.update(filter(None, (_library_name(folder, e) for e in os.listdir(folder))))
        except OSError:
            continue
    return frozenset(names)


def _library_name(folder: str, entry: str) -> str | None:
    """The module name that one entry of a library folder provides, or ``None``."""
    if entry in ("site-packages", "__pycache__") or entry.startswith("."):
        return None
    if os.path.isdir(os.path.join(folder, entry)):
        return entry if entry.isidentifier() else None
    stem = entry.split(".", 1)[0]
    ok = entry.endswith((".py", ".pyd", ".so")) and stem not in ("", "__init__")
    return stem if ok else None

# ``sys.stdlib_module_names`` omits the regression-test package (whose ``test.autotest`` runs the
# whole suite), the frozen hello modules and the C test extensions; distributions add more modules
# to the library folder, and the folder listing picks those up.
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


# ---------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------


def _tree_of(source: object) -> ast.AST | None:
    """The parse tree of ``source``, or ``None`` for a non-string or text that does not parse."""
    try:
        return ast.parse(source) if isinstance(source, str) else None
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _run_scan(source: object, scan: Callable[[ast.AST], Any], unparsed: Any, too_deep: Any) -> Any:
    """Apply ``scan`` to the tree of ``source`` with the totality rules every scan shares."""
    tree = _tree_of(source)
    if tree is None:
        return unparsed
    try:
        return scan(tree)
    except (RecursionError, MemoryError):
        return too_deep


def _positioned(tree: ast.AST) -> Iterator[ast.AST]:
    """Breadth-first nodes of ``tree`` that carry a source position."""
    return (node for node in ast.walk(tree) if hasattr(node, "lineno"))


def _forbidden_prefix(dotted: str) -> str | None:
    """The forbidden construct that ``dotted`` is or lies inside, else ``None``."""
    parts = dotted.split(".")
    for size in range(1, len(parts) + 1):
        head = ".".join(parts[:size])
        if head in FORBIDDEN_CONSTRUCTS:
            return head
    return None


def _retained(target: str) -> str | None:
    """How a rebinding target is stored in the alias map, or ``None`` when it is dropped."""
    inside = _forbidden_prefix(target)
    if inside is not None:
        return inside
    return target if target in _PREFIXES else None


def _str_const(node: ast.AST | None) -> str | None:
    value = node.value if isinstance(node, ast.Constant) else None
    return value if isinstance(value, str) else None


def _unwind(node: ast.AST | None) -> tuple[ast.AST | None, list[str]]:
    """Split an attribute chain into its root expression and its attribute names, outermost last."""
    names: list[str] = []
    while True:
        if not isinstance(node, ast.Attribute):
            return node, names[::-1]
        names.append(node.attr)
        node = node.value


def _module_argument(call: ast.Call) -> tuple[bool, ast.AST | None]:
    """``(given, node)``: whether an import call names its module, and the expression that does."""
    if call.args:
        lead = call.args[0]
        return True, (None if isinstance(lead, ast.Starred) else lead)
    keyed = [kw.value for kw in call.keywords if kw.arg == "name"]
    return (True, keyed[0]) if keyed else (False, None)


# ---------------------------------------------------------------------------------------------
# the alias map
# ---------------------------------------------------------------------------------------------


class Aliases:
    """Per-file map from a local name to the dotted names it may stand for.

    ``settled`` turns false when the map did not reach its fixed point inside ``ALIAS_WORK_LIMIT``
    evaluations. A partial map must never be read as clean, so every scan refuses such a file.
    """

    def __init__(self, tree: ast.AST) -> None:
        self.map: dict[str, set[str]] = {}
        self.settled = True
        self._settle(self._read_bindings(tree))

    def _bind(self, name: str, target: str) -> None:
        bucket = self.map.get(name)
        if bucket is None:
            self.map[name] = {target}
        else:
            bucket.add(target)

    def _read_bindings(self, tree: ast.AST) -> list[tuple[str, ast.AST]]:
        """Record the import statements in the map; return every plain-name rebinding in order."""
        rebinds: list[tuple[str, ast.AST]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self._bind_import(node)
            elif isinstance(node, ast.ImportFrom):
                self._bind_from(node)
            elif isinstance(node, ast.Assign):
                rebinds.extend((t.id, node.value) for t in node.targets if isinstance(t, ast.Name))
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                if isinstance(node.target, ast.Name) and node.value is not None:
                    rebinds.append((node.target.id, node.value))
        return rebinds

    def _bind_import(self, stmt: ast.Import) -> None:
        for item in stmt.names:
            head = item.name.split(".")[0]
            # ``import a.b as c`` binds c to a.b; ``import a.b`` binds only ``a``.
            self._bind(item.asname or head, item.name if item.asname else head)

    def _bind_from(self, stmt: ast.ImportFrom) -> None:
        source = stmt.module or ""
        for item in stmt.names:
            if stmt.level:
                if item.name != "*":
                    self._bind(item.asname or item.name, "<relative>." + item.name)
            elif item.name == "*":
                for exported in _STAR_NAMES.get(source, ()):
                    self._bind(exported, f"{source}.{exported}")
            else:
                self._bind(item.asname or item.name, f"{source}.{item.name}" if source else item.name)

    def _settle(self, rebinds: Sequence[tuple[str, ast.AST]]) -> None:
        """Evaluate rebindings from a queue until no name gains a target.

        A rebinding goes back on the queue when a name its value mentions gained a target. Targets
        only grow, and they come from a finite set, so the queue empties; ``ALIAS_WORK_LIMIT`` caps
        the number of evaluations on hostile input.
        """
        readers: dict[str, list[int]] = {}
        for index, (_target, value) in enumerate(rebinds):
            for mentioned in {n.id for n in ast.walk(value) if isinstance(n, ast.Name)}:
                readers.setdefault(mentioned, []).append(index)
        order = deque(range(len(rebinds)))
        queued = set(order)
        budget = ALIAS_WORK_LIMIT
        while order:
            if budget <= 0:
                self.settled = False
                return
            budget -= 1
            index = order.popleft()
            queued.discard(index)
            target, value = rebinds[index]
            held = self.map.setdefault(target, set())
            gained = {kept for kept in map(_retained, self.resolve(value)) if kept is not None} - held
            held |= gained
            for reader in readers.get(target, ()) if gained else ():
                if reader not in queued:
                    queued.add(reader)
                    order.append(reader)

    def resolve(self, node: ast.AST | None) -> set[str]:
        """Dotted names that an expression may stand for; empty unless it is a name chain."""
        root, tail = _unwind(node)
        if isinstance(root, ast.Name):
            starts = set(self.map.get(root.id) or ()) or {root.id}
        elif isinstance(root, ast.Call):
            starts = self._import_result(root)
        else:
            return set()
        return {".".join([start, *tail]) for start in starts} if tail else starts
    def _import_result(self, call: ast.Call) -> set[str]:
        """Module(s) that a call to an import function returns, when its name is a literal."""
        callees = {name for name in self.resolve(call.func) if name in _IMPORTERS}
        if not callees:
            return set()
        given, expr = _module_argument(call)
        text = _str_const(expr) if given else None
        if not text or text[0] == ".":
            return set()
        bare = len(call.args) < 2 and not call.keywords
        return {text.split(".")[0] if bare and name.endswith("__import__") else text for name in callees}


# ---------------------------------------------------------------------------------------------
# forbidden constructs
# ---------------------------------------------------------------------------------------------


def find_forbidden_constructs(source: str) -> tuple[int, str] | None:
    """The first ``(line, construct)`` that skips, expects a failure or sleeps, else ``None``.

    A reference counts when the alias map resolves it to a name of ``FORBIDDEN_CONSTRUCTS`` (or
    something inside one), whether it is called, applied as a decorator or only mentioned. A
    ``skipTest`` attribute counts. So does ``getattr`` on a watched module with a name that is not
    a literal, or with a literal that reaches a forbidden construct or an import function. A file
    whose aliases do not settle gives ``(1, ALIAS_UNSETTLED)``. Source that does not parse gives
    ``None``.
    """
    return _run_scan(source, _earliest_forbidden, None, (1, _TOO_DEEP))


def _earliest_forbidden(tree: ast.AST) -> tuple[int, str] | None:
    aliases = Aliases(tree)
    if not aliases.settled:
        return 1, ALIAS_UNSETTLED
    first = min(_forbidden_findings(tree, aliases), default=None)
    return None if first is None else (first[0], first[2])


def _forbidden_findings(tree: ast.AST, aliases: Aliases) -> Iterator[tuple[int, int, str]]:
    """``(line, col, construct)`` for every node of the tree that names a forbidden construct."""
    for node in _positioned(tree):
        where = (node.lineno, node.col_offset)
        if isinstance(node, ast.Call):
            yield from _getattr_findings(node, aliases)
        elif isinstance(node, ast.Attribute) and node.attr == _SKIP_METHOD:
            yield (*where, _SKIP_METHOD)
        elif isinstance(node, (ast.Attribute, ast.Name)):
            reached = {c for c in map(_forbidden_prefix, aliases.resolve(node)) if c}
            if reached:
                yield (*where, min(reached))


def _getattr_label(module: str, key: str) -> str | None:
    """What ``getattr(<module>, <key>)`` reaches that a check refuses, or ``None``."""
    target = f"{module}.{key}"
    hit = _forbidden_prefix(target)
    if hit:
        return hit
    return f"getattr({module}, {key!r})" if target in _IMPORTERS else None


def _getattr_findings(call: ast.Call, aliases: Aliases) -> list[tuple[int, int, str]]:
    """Findings for ``getattr(<watched module>, <key>)`` at one call node."""
    if len(call.args) < 2 or not aliases.resolve(call.func) & set(_GETATTRS):
        return []
    modules = sorted(aliases.resolve(call.args[0]) & _WATCHED)
    where = (call.lineno, call.col_offset)
    key = _str_const(call.args[1])
    if not modules:
        return []
    if key is None:
        return [(*where, f"getattr({modules[0]}, <non-literal>)")]
    labels = (_getattr_label(module, key) for module in modules)
    return [(*where, label) for label in labels if label]


# ---------------------------------------------------------------------------------------------
# imports
# ---------------------------------------------------------------------------------------------


def scan_imports(source: str) -> tuple[ImportRef, ...]:
    """Every top-level module name that ``source`` imports, in source order.

    Covers ``import``, absolute ``from ... import`` (a relative import is the project's own package
    and is left out) and ``__import__`` / ``importlib.import_module`` calls whose name is a string
    literal. A dynamic import whose name is not a literal, and any mention of an import function
    that is not the callee of a call, is listed as ``NON_LITERAL_IMPORT``. When the aliases do not
    settle, one such entry at line 1 comes first and the static imports are still listed. Source that
    does not parse gives ``()``.
    """
    return _run_scan(source, _imports_in, (), (ImportRef(1, 0, NON_LITERAL_IMPORT, "non-literal"),))


def _imports_in(tree: ast.AST) -> tuple[ImportRef, ...]:
    aliases = Aliases(tree)
    nodes = list(_positioned(tree))
    callees = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    undecided = ImportRef(1, 0, NON_LITERAL_IMPORT, "non-literal")
    refs = [] if aliases.settled else [undecided]
    for node in nodes:
        refs.extend(_refs_of(node, aliases, id(node) in callees))
    return tuple(sorted(refs, key=lambda ref: ref[:2]))


def _refs_of(node: ast.AST, aliases: Aliases, is_callee: bool) -> list[ImportRef]:
    """The ``ImportRef`` entries that one syntax node contributes."""
    line, col = node.lineno, node.col_offset
    if isinstance(node, ast.Import):
        return [ImportRef(line, col, item.name.split(".")[0], "import") for item in node.names]
    if isinstance(node, ast.ImportFrom):
        wanted = node.module and not node.level
        return [ImportRef(line, col, node.module.split(".")[0], "from")] if wanted else []
    reaches_importer = isinstance(node, (ast.Call, ast.Name, ast.Attribute)) and any(
        name in _IMPORTERS for name in aliases.resolve(node.func if isinstance(node, ast.Call) else node))
    if not reaches_importer or (is_callee and not isinstance(node, ast.Call)):
        return []
    if not isinstance(node, ast.Call):
        return [ImportRef(line, col, NON_LITERAL_IMPORT, "non-literal")]
    given, expr = _module_argument(node)
    text = _str_const(expr) if given else None
    if text is None:
        return [ImportRef(line, col, NON_LITERAL_IMPORT, "non-literal")]
    return [] if text.startswith(".") else [ImportRef(line, col, text.split(".")[0], "dynamic")]


def find_bad_imports(source: str, allowed: frozenset[str]) -> tuple[int, str] | None:
    """The first ``(line, name)`` of ``scan_imports`` whose module is not in ``allowed``.

    A non-literal dynamic import always counts as bad (its name is ``NON_LITERAL_IMPORT``).
    """
    refused = (ref for ref in scan_imports(source) if ref.name == NON_LITERAL_IMPORT or ref.name not in allowed)
    return next(((ref.line, ref.name) for ref in refused), None)


def _unsafe_module(dotted: str) -> str | None:
    """The part of a dotted module name that makes it unsafe to import, else ``None``."""
    parts = dotted.split(".")
    if "__main__" not in parts:
        prefixes = (".".join(parts[:size]) for size in range(1, len(parts) + 1))
        outside = next((p for p in prefixes if p not in SAFE_STDLIB_IMPORTS), None)
        return outside if parts[0] in STDLIB_NAMES else None
    return dotted


def _unsafe_from(stmt: ast.ImportFrom) -> str | None:
    """The module text ``find_unsafe_imports`` reports for one ``from`` statement, else ``None``."""
    module = stmt.module or ""
    if not stmt.level:
        if module == "__future__":
            return None
        hit = _unsafe_module(module)
        if hit:
            return hit
    elif "__main__" in module.split("."):
        return "." * stmt.level + module
    guarded = not stmt.level and module.split(".")[0] in STDLIB_NAMES
    odd = (i.name for i in stmt.names if i.name == "__main__" or (guarded and i.name.startswith("_")))
    name = next(odd, None)
    return None if name is None else f"{module}.{name}"


def _unsafe_import_of(node: ast.AST) -> tuple[int, str] | None:
    if isinstance(node, ast.Import):
        found = next(filter(None, (_unsafe_module(item.name) for item in node.names)), None)
    elif isinstance(node, ast.ImportFrom):
        found = _unsafe_from(node)
    else:
        return None
    return None if found is None else (node.lineno, found)


def _first_unsafe_import(tree: ast.AST) -> tuple[int, str] | None:
    return next(filter(None, map(_unsafe_import_of, _positioned(tree))), None)


def find_unsafe_imports(source: str) -> tuple[int, str] | None:
    """The first ``(line, module)`` of the file that is not safe to import, else ``None``.

    All imports count, function bodies too, in breadth-first order of the syntax tree. Refused: a
    ``__main__`` component or name, a standard library module (or one of its dotted prefixes) that is
    not on ``SAFE_STDLIB_IMPORTS``, and a name with a leading underscore taken with ``from`` out of a
    standard library module. Modules of the project or of other libraries are held to the
    ``__main__`` rule only. A name that is both a project name and a standard library name is read
    as the standard library. Source that does not parse gives ``None``.
    """
    return _run_scan(source, _first_unsafe_import, None, (1, _TOO_DEEP))


# ---------------------------------------------------------------------------------------------
# the allowed set
# ---------------------------------------------------------------------------------------------

_HYPOTHESIS_WORD = re.compile(r"(?<![A-Za-z0-9_-])hypothesis(?![A-Za-z0-9_-])", re.IGNORECASE)


def _own_names(path: str) -> set[str]:
    """Top-level project names that one Base_Commit ``.py`` path introduces."""
    pieces = [piece for piece in path.replace("\\", "/").split("/") if piece]
    if not pieces or not pieces[-1].endswith(".py"):
        return set()
    names = {pieces[0][:-3]} if len(pieces) == 1 else {pieces[0]}
    if len(pieces) > 1 and pieces[0] == "src":
        names.add(pieces[1][:-3] if len(pieces) == 2 else pieces[1])
    return {name for name in names if name.isidentifier()}


def _names_in_base_file(raw: object) -> set[str] | None:
    """Top-level names one Base_Commit file imports, or ``None`` when the file must be skipped."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > BASE_FILE_LIMIT_BYTES:
        return None
    try:
        text = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return None
    if _tree_of(text) is None:
        return None
    return {ref.name for ref in scan_imports(text) if ref.name != NON_LITERAL_IMPORT}


def scan_base_imports(base_py: Mapping[str, bytes]) -> tuple[frozenset[str], int]:
    """Top-level names that the Base_Commit ``.py`` files import, and how many files were skipped.

    A file is skipped (and counted) when it is not bytes, is larger than ``BASE_FILE_LIMIT_BYTES``,
    is not valid UTF-8, or does not parse. Paths that do not end in ``.py`` are ignored.
    """
    imported: set[str] = set()
    skipped = 0
    for path in sorted(base_py):
        if str(path).endswith(".py"):
            names = _names_in_base_file(base_py[path])
            if names is None:
                skipped += 1
            else:
                imported |= names
    return frozenset(imported), skipped


def allowed_imports(base_py: Mapping[str, bytes], requirement_texts: Sequence[str]) -> frozenset[str]:
    """The Allowed_Imports of a project (Requirements 9.1 and 9.2).

    The union of: the running interpreter's standard library names, ``pytest``, the project's own
    top-level names (``_own_names`` of every Base_Commit path), and every top-level name that a
    Base_Commit ``.py`` file imports. ``hypothesis`` is added only when a Base_Commit file imports
    it or one of ``requirement_texts`` names it as a whole word.
    """
    allowed = {*sys.stdlib_module_names, "pytest"}
    for path in base_py:
        allowed |= _own_names(path)
    allowed |= scan_base_imports(base_py)[0]
    if any(isinstance(text, str) and _HYPOTHESIS_WORD.search(text) for text in requirement_texts):
        allowed.add("hypothesis")
    return frozenset(allowed)
