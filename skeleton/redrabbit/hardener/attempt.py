"""The Attempt_Check (pure): what the hardener agent wrote, and whether it may be proposed.

The Attempt is read from ``git status --porcelain=v1 -z --untracked-files=all`` of the
Hardener_Worktree. ``parse_status_z`` turns those bytes into entries, ``check_attempt`` judges
the entries and the file bytes, ``check_diff_paths`` judges the diff that git computed from
them, and ``listed_tests`` is the static listing of the tests that the accepted files must hold
(one side of the identity check of ``collection.py``, design H14).

Every function here is total (it returns a refusal, never raises) and deterministic. Nothing
touches the disk, git or a process. The planter's ``is_test_path`` is injected; when it is not,
``check_attempt`` imports ``redrabbit.planter.rules`` at call time and refuses (never accepts)
if that import fails.

The folder and file names that the strip of ``forbidden.py`` deletes are pinned below. They are
owned by ``forbidden.py`` (task 3.1, not built yet); a pin test compares the two once it exists.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from redrabbit.hardener import bodycheck as _bodycheck
from redrabbit.hardener import importtime as _importtime
from redrabbit.hardener import imports as _imports

__all__ = [
    "FORBIDDEN_DIR_NAMES", "FORBIDDEN_FILE_NAMES", "FORBIDDEN_TREES", "MAX_FILES",
    "MAX_FILE_BYTES", "Attempt", "AttemptFile", "AttemptVerdict", "BaseFacts", "ListedTest",
    "StatusEntry", "check_attempt", "check_diff_paths", "listed_tests", "new_test_file_path_ok",
    "parse_status_z",
]

MAX_FILES = 5
MAX_FILE_BYTES = 65_536

# Pinned copy of the names that ``forbidden.py`` strips (design, "forbidden.py").
FORBIDDEN_FILE_NAMES = (
    "drill-record.json", "planter-record.json", "harden-record.json",
    "rabbits.json", "promise-map.txt", "promise-map.html",
)
FORBIDDEN_DIR_NAMES = ("witnesses", "rejected", "controls")
FORBIDDEN_TREES = (".kiro/red-rabbit", ".kiro/hooks")

_NAME_RE = re.compile(r"test_[A-Za-z0-9_]+\.py")
_BAD_COMPONENT_CHARS = set('<>:"|?*')
_RESERVED_DEVICES = frozenset(
    {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
     *(f"lpt{i}" for i in range(1, 10))}
)
_HEADER_INDEX_RE = re.compile(r"index [0-9a-f]+\.\.[0-9a-f]+")


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StatusEntry:
    code: str  # "??" untracked, " M", " D", "R ", ... ; "H" is the synthetic recreated-hidden entry
    path: str  # POSIX, as git printed it
    orig_path: str | None = None


@dataclass(frozen=True)
class AttemptFile:
    path: str
    data: bytes | None  # None when it could not be read or is not a regular file
    is_regular: bool
    is_symlink: bool


@dataclass(frozen=True)
class Attempt:
    entries: tuple[StatusEntry, ...]
    files: Mapping[str, AttemptFile]


@dataclass(frozen=True)
class BaseFacts:
    tests_path: str
    base_paths: frozenset[str]  # casefolded POSIX paths of the Base_Commit
    allowed_imports: frozenset[str]
    base_py: Mapping[str, bytes] | None = None  # dependency source: bytes of every Base_Commit .py
    #   file (H14); None means "not produced" and refuses the Attempt


@dataclass(frozen=True)
class ListedTest:
    """One test that the static listing says the collection must hold (H14)."""

    node_id: str  # path::name or path::Class::name, no parameter part
    file: str  # the New_Test_File that defines it (POSIX, repo-relative)
    line: int  # 1-based first line of the definition as the code object records it
    given: bool  # a decorator resolves to hypothesis.given


@dataclass(frozen=True)
class AttemptVerdict:
    accepted: bool
    empty: bool  # True only for "no test written"
    reason: str  # "" when accepted
    first_path: str | None
    new_files: tuple[str, ...] = ()  # accepted paths, status order
    listed: tuple[ListedTest, ...] = ()  # the static listing (H14); arm_floor and the added ids
    #   now come from the seal, after the identity check


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _show(text: object) -> str:
    """Printable, always encodable spelling of a path for a reason string."""
    s = text if isinstance(text, str) else repr(text)
    return s.encode("utf-8", "backslashreplace").decode("utf-8")


def _unsafe_component(comp: str) -> bool:
    if comp in ("", ".", ".."):
        return True
    if comp.endswith((".", " ")):  # Windows folds "tests." and "tests " onto "tests"
        return True
    if any(c in _BAD_COMPONENT_CHARS for c in comp):
        return True
    return comp.split(".")[0].casefold() in _RESERVED_DEVICES


def _unsafe_path(path: object) -> bool:
    if not isinstance(path, str) or not path:
        return True
    if "\\" in path or path.startswith("/"):
        return True
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        return True
    return any(_unsafe_component(c) for c in path.split("/"))


def _path_fault(path: object, base: BaseFacts, folded_base: frozenset[str],
                is_test_path: Callable[[str], bool]) -> str:
    """The reason a path is not a New_Test_File path, or ``""`` when it is one."""
    if _unsafe_path(path):
        return "unsafe path"
    assert isinstance(path, str)
    tests = base.tests_path
    if (not isinstance(tests, str) or _unsafe_path(tests) or tests.endswith("/")):
        return "tests path is not usable"
    if not path.startswith(tests + "/"):
        return f"outside the tests folder {_show(tests)}/"
    try:
        is_test = bool(is_test_path(path))
    except Exception:  # an injected rule must never make the check raise
        return "test path rule failed"
    if not is_test:
        return "not a test path"
    comps = path.split("/")
    name = comps[-1]
    if name in ("conftest.py", "__init__.py"):
        return f"{name} is not allowed"
    if not _NAME_RE.fullmatch(name):
        return "file name does not match test_<words>.py"
    folded = path.casefold()
    if (any(c.casefold() in FORBIDDEN_DIR_NAMES for c in comps[:-1])
            or name.casefold() in FORBIDDEN_FILE_NAMES
            or any(folded.startswith(t + "/") for t in FORBIDDEN_TREES)):
        return "forbidden folder or file name"
    ancestors = ["/".join(folded.split("/")[:i]) for i in range(1, len(comps))]
    if (folded in folded_base or any(a in folded_base for a in ancestors)
            or any(p.startswith(folded + "/") for p in folded_base)):
        return "exists in the base commit"
    return ""


def _fold_base(base: BaseFacts) -> frozenset[str]:
    try:
        return frozenset(p.casefold() for p in base.base_paths if isinstance(p, str))
    except TypeError:
        return frozenset()


def _default_is_test_path() -> Callable[[str], bool] | None:
    try:
        from redrabbit.planter import rules  # imported at call time only (Req 18.5)
        return rules.is_test_path
    except Exception:
        return None


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _decode(data: object) -> str | None:
    if not isinstance(data, (bytes, bytearray)):
        return None
    try:
        return bytes(data).decode("utf-8")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

MALFORMED = "MALFORMED"


def parse_status_z(data: bytes) -> list[StatusEntry]:
    """Read ``git status --porcelain=v1 -z`` output. Pure; never raises.

    Each record is ``XY<space>PATH``; a rename or copy (``R`` or ``C`` in either column) is
    followed by one more record, the original path. Path bytes are decoded as UTF-8 with
    ``surrogateescape`` so that no byte is lost. A record that does not have the form is not
    dropped: it comes back with the code ``MALFORMED`` so that the Attempt_Check refuses it.
    """
    if not isinstance(data, (bytes, bytearray)) or not data:
        return []
    parts = bytes(data).split(b"\0")
    if parts and parts[-1] == b"":
        parts.pop()
    entries: list[StatusEntry] = []
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if len(rec) < 4 or rec[2:3] != b" ":
            entries.append(StatusEntry(MALFORMED, rec.decode("utf-8", "surrogateescape")))
            continue
        code = rec[:2].decode("ascii", "replace")
        path = rec[3:].decode("utf-8", "surrogateescape")
        orig: str | None = None
        if "R" in code or "C" in code:
            if i < len(parts):
                orig = parts[i].decode("utf-8", "surrogateescape")
                i += 1
            else:
                entries.append(StatusEntry(MALFORMED, path))
                continue
        entries.append(StatusEntry(code, path, orig))
    return entries


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------


def new_test_file_path_ok(path: str, base: BaseFacts,
                          is_test_path: Callable[[str], bool]) -> bool:
    """True only for a path that may be a New_Test_File (Requirement 8.2). Never raises."""
    try:
        return _path_fault(path, base, _fold_base(base), is_test_path) == ""
    except Exception:
        return False


def check_diff_paths(diff_text: str, base: BaseFacts,
                     is_test_path: Callable[[str], bool] | None = None) -> str | None:
    """Judge the headers of a computed diff. ``None`` when fine, else the reason.

    Each file needs ``diff --git a/<p> b/<p>`` (the same two tokens, no quoting) and the line
    ``new file mode 100644``, and ``<p>`` must pass ``new_test_file_path_ok``. A diff with any
    other header kind (rename, copy, delete, mode change, binary) is refused.
    """
    try:
        rule = is_test_path or _default_is_test_path()
        if rule is None:
            return "test path rule not available"
        if not isinstance(diff_text, str) or not diff_text.strip():
            return "no file in the diff"
        folded_base = _fold_base(base)
        sections: list[tuple[str, list[str]]] = []
        for line in diff_text.split("\n"):
            if line.startswith("diff --git "):
                sections.append((line, []))
            elif sections:
                sections[-1][1].append(line)
            elif line.strip():
                return "text before the first diff header"
        if not sections:
            return "no file in the diff"
        seen: set[str] = set()
        for header, body in sections:
            fault = _check_section(header, body, base, folded_base, rule, seen)
            if fault:
                return fault
        return None
    except Exception as exc:  # the check must never raise
        return f"diff check failed: {type(exc).__name__}"


def _check_section(header: str, body: list[str], base: BaseFacts, folded_base: frozenset[str],
                   rule: Callable[[str], bool], seen: set[str]) -> str:
    tokens = header[len("diff --git "):].split(" ")
    if len(tokens) != 2 or not tokens[0].startswith("a/") or not tokens[1].startswith("b/"):
        return f"unexpected diff header: {_show(header)}"
    path = tokens[1][2:]
    if tokens[0][2:] != path:
        return f"{_show(path)}: rename or copy is not allowed"
    fault = _path_fault(path, base, folded_base, rule)
    if fault:
        return f"{_show(path)}: {fault}"
    if path.casefold() in seen:
        return f"{_show(path)}: path repeated in the diff"
    seen.add(path.casefold())
    saw_mode = False
    body = list(body)
    while body and body[-1] == "":
        body.pop()
    for line in body:
        if line.startswith("@@"):
            break
        if line == "new file mode 100644":
            saw_mode = True
        elif line == "--- /dev/null" or line == f"+++ b/{path}":
            continue
        elif _HEADER_INDEX_RE.fullmatch(line):
            continue
        else:
            return f"{_show(path)}: unexpected header line: {_show(line)}"
    if not saw_mode:
        return f"{_show(path)}: missing 'new file mode 100644'"
    return ""


# ---------------------------------------------------------------------------
# the static listing (H14)
# ---------------------------------------------------------------------------


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_UNIT_BASES = frozenset({"unittest.TestCase", "unittest.IsolatedAsyncioTestCase"})


def _origins(tree: ast.Module) -> dict[str, str]:
    """Dotted origin of every name that a module-level ``import`` binds (the file's own imports)."""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    out[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    out[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
            for alias in node.names:
                out[alias.asname or alias.name] = (
                    "." * node.level + (node.module + "." if node.module else "") + alias.name)
    return out


def _qualify(node: ast.AST | None, origins: Mapping[str, str]) -> str:
    """Dotted name of a name or attribute chain through the file's imports, else ``""``."""
    attrs: list[str] = []
    while isinstance(node, ast.Attribute):
        attrs.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    if node.id in origins:
        root = origins[node.id]
    elif node.id in ("object", "staticmethod", "classmethod"):
        root = "builtins." + node.id
    else:
        return ""
    return ".".join([root, *reversed(attrs)])


def _decorator_names(node: ast.FunctionDef | ast.AsyncFunctionDef,
                     origins: Mapping[str, str]) -> list[str]:
    return [_qualify(d.func if isinstance(d, ast.Call) else d, origins) for d in node.decorator_list]


def _first_line(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """The code object's ``co_firstlineno``: the first decorator's line, else the ``def`` line."""
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def _class_kind(node: ast.ClassDef, origins: Mapping[str, str]) -> str:
    """``"unit"`` (one base, unittest.TestCase or IsolatedAsyncioTestCase), ``"plain"`` (a ``Test*``
    class with no base, or ``object``), else ``""`` (pytest does not collect it from a definition here)."""
    if node.keywords:
        return ""
    if len(node.bases) == 1 and _qualify(node.bases[0], origins) in _UNIT_BASES:
        return "unit"
    plain_base = not node.bases or (len(node.bases) == 1
                                    and _qualify(node.bases[0], origins) == "builtins.object")
    return "plain" if plain_base and node.name.startswith("Test") else ""


def listed_tests(files: Mapping[str, bytes]) -> tuple[ListedTest, ...] | str:
    """The static listing (H14): what pytest's collection must hold. A tuple, or a refusal reason.

    For each file, every test that pytest's default rules (``python_classes = Test``,
    ``python_functions = test``) collect from a definition in that file: each top-level ``def test*``
    and ``async def test*`` (a fixture is not a test and is not listed); each ``test*`` method of a top-level or
    nested ``class Test*`` that has no base and no ``__init__`` or ``__new__``; and each ``test*``
    method of a class whose single base resolves to ``unittest.TestCase`` or
    ``unittest.IsolatedAsyncioTestCase`` (``runTest`` when the class has no ``test*`` method).

    The listing never decides alone: pytest's own collection is the other side of the identity
    check. The import-time allowlist is what lets a direct reading of the definitions be complete.
    """
    out: list[ListedTest] = []
    for path, data in files.items():
        text = _decode(data)
        if text is None:
            return f"{_show(path)}: not valid UTF-8"
        tree = _parse(text)
        if tree is None:
            return f"{_show(path)}: does not parse"
        origins = _origins(tree)

        def fixture(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
            # pytest never collects a fixture, whatever its name (``getfixturemarker`` is not None)
            return "pytest.fixture" in _decorator_names(node, origins)

        def entry(node: ast.FunctionDef | ast.AsyncFunctionDef, local: str) -> ListedTest:
            return ListedTest(
                node_id=f"{path}::{local}", file=path, line=_first_line(node),
                given=any(n in ("hypothesis.given", "hypothesis.core.given")
                          for n in _decorator_names(node, origins)))

        def methods(body: list[ast.stmt], prefix: str, unit: bool) -> None:
            funcs = [n for n in body if isinstance(n, _FUNCTIONS)]
            named = [n for n in funcs if n.name.startswith("test") and not fixture(n)]
            if unit and not named:
                named = [n for n in funcs if n.name == "runTest"]
            out.extend(entry(n, prefix + n.name) for n in named)

        def classes(body: list[ast.stmt], prefix: str) -> None:
            for node in body:
                if not isinstance(node, ast.ClassDef):
                    continue
                kind = _class_kind(node, origins)
                if kind == "unit":
                    methods(node.body, prefix + node.name + "::", True)
                elif kind == "plain" and not any(
                        isinstance(n, _FUNCTIONS) and n.name in ("__init__", "__new__")
                        for n in node.body):
                    methods(node.body, prefix + node.name + "::", False)
                    classes(node.body, prefix + node.name + "::")

        out.extend(entry(n, n.name) for n in tree.body
                   if isinstance(n, _FUNCTIONS) and n.name.startswith("test") and not fixture(n))
        classes(tree.body, "")
    return tuple(out)


# ---------------------------------------------------------------------------
# the check
# ---------------------------------------------------------------------------


def _refuse(reason: str, first_path: str | None = None, *, empty: bool = False) -> AttemptVerdict:
    return AttemptVerdict(accepted=False, empty=empty, reason=reason, first_path=first_path)


def check_attempt(attempt: Attempt, base: BaseFacts,
                  is_test_path: Callable[[str], bool] | None = None) -> AttemptVerdict:
    """Judge an Attempt. Pure, total, deterministic. Accepts only new test files (Req 8.2-8.9).

    First fault wins, walking the entries in status order: empty, then every entry (status
    code, path rule, file kind), then the file count, then per file the content checks, then
    the forbidden constructs, then the library rule, then the safe-import rule, then
    the import-time allowlist (H14), then the body allowlist of the whole file (Requirement 22.13).
    """
    try:
        return _check(attempt, base, is_test_path)
    except Exception as exc:  # the check never raises and never accepts on a fault
        return _refuse(f"attempt check could not finish: {type(exc).__name__}")


def _check(attempt: Attempt, base: BaseFacts,
           is_test_path: Callable[[str], bool] | None) -> AttemptVerdict:
    entries = tuple(attempt.entries)
    if not entries:
        return _refuse("no test written", empty=True)
    if base.base_py is None:
        return _refuse("dependency source not available")  # never read as "imports nothing"
    rule = is_test_path or _default_is_test_path()
    if rule is None:
        return _refuse("test path rule not available: planter not merged")
    folded_base = _fold_base(base)
    files = attempt.files if isinstance(attempt.files, Mapping) else {}

    paths: list[str] = []
    folded_seen: set[str] = set()
    for entry in entries:
        path = entry.path
        shown = _show(path)
        if entry.code == "H":
            return _refuse(f"recreated a deleted path: {shown}", path)
        if entry.code != "??":
            return _refuse(f"{shown}: not a new untracked file (status {entry.code!r})", path)
        if entry.orig_path is not None:
            return _refuse(f"{shown}: rename or copy is not allowed", path)
        fault = _path_fault(path, base, folded_base, rule)
        if fault:
            return _refuse(f"{shown}: {fault}", path)
        if path.casefold() in folded_seen:
            return _refuse(f"{shown}: path repeated or differs only in case", path)
        folded_seen.add(path.casefold())
        f = files.get(path)
        if f is None or not f.is_regular or f.is_symlink or not isinstance(f.data, (bytes, bytearray)):
            kind = "symbolic link" if f is not None and f.is_symlink else "not a readable regular file"
            return _refuse(f"{shown}: {kind}", path)
        paths.append(path)

    if len(paths) > MAX_FILES:
        return _refuse(f"{len(paths)} files, more than {MAX_FILES}", paths[0])

    texts: dict[str, str] = {}
    for path in paths:
        data = bytes(files[path].data)  # type: ignore[arg-type]
        shown = _show(path)
        if len(data) > MAX_FILE_BYTES:
            return _refuse(f"{shown}: larger than {MAX_FILE_BYTES} bytes", path)
        text = _decode(data)
        if text is None:
            return _refuse(f"{shown}: not valid UTF-8", path)
        tree = _parse(text)
        if tree is None:
            return _refuse(f"{shown}: does not parse", path)
        if not any(
            (isinstance(n, _FUNCTIONS) and n.name.startswith("test"))
            or (isinstance(n, ast.ClassDef) and n.name.startswith("Test"))
            for n in tree.body
        ):
            return _refuse(f"{shown}: holds no top-level test_ function or Test class", path)
        texts[path] = text

    for path in paths:
        hit = _imports.find_forbidden_constructs(texts[path])
        if hit:
            return _refuse(f"{_show(path)}:{hit[0]}: forbidden construct {hit[1]}", path)

    for path in paths:
        bad = _imports.find_bad_imports(texts[path], base.allowed_imports)
        if bad:
            line, name = bad
            if name == _imports.NON_LITERAL_IMPORT:
                return _refuse(f"{_show(path)}:{line}: dynamic import with a non-literal name", path)
            return _refuse(f"{_show(path)}:{line}: import of {_show(name)} is not allowed", path)

    for path in paths:
        bad = _imports.find_unsafe_imports(texts[path])
        if bad:
            return _refuse(f"{_show(path)}:{bad[0]}: import of {_show(bad[1])} is not on the list of "
                           "modules that are safe to import", path)

    for path in paths:
        hit = _importtime.find_import_time_fault(texts[path])
        if hit:
            return _refuse(f"{_show(path)}:{hit[0]}: {_show(hit[1])} is not on the import-time allowlist", path)

    for path in paths:
        hit = _bodycheck.find_body_fault(texts[path])
        if hit:
            return _refuse(f"{_show(path)}:{hit[0]}: {_show(hit[1])} is not on the body allowlist", path)

    raw = {p: bytes(files[p].data) for p in paths}  # type: ignore[arg-type]
    listed = listed_tests(raw)
    if isinstance(listed, str):
        return _refuse(listed, paths[0])
    if not listed:
        return _refuse("no test listed", paths[0])
    return AttemptVerdict(
        accepted=True, empty=False, reason="", first_path=None, new_files=tuple(paths),
        listed=listed,
    )
