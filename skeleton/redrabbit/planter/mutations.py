"""The mutation grammar: trusted code builds the edit from a proposal. Pure, no file or process access.

The model proposes a place and a rule: ``{"path", "line", "rule"}`` and, for some rules, one of
``index``, ``value``, ``to``, ``old`` and ``new``. This module turns the proposal and the bytes of
the base file into the edited bytes, one span replacement at a time, and refuses everything else.
Nothing here lets a proposal carry source text, a name read from the context, or a statement: the
only text that a proposal can place in the file is a non-negative integer, a fixed operator word
of the tables below, or a fresh local identifier of a rename.

Behaviour-changing rules (rabbits and loud controls):

``change_numeric_literal``  an int or float literal becomes another number (default: plus one)
``flip_boolean_literal``    ``True`` becomes ``False`` and back
``change_comparison_operator``  one comparison operator becomes another
``change_binary_operator``  one arithmetic or bit operator becomes another
``change_boolean_operator`` ``and`` becomes ``or`` and back
``drop_negation``           ``not x`` becomes ``x``
``offset_operand``          one expression ``e`` becomes ``(e + 1)`` (or ``(e - n)``)
``negate_condition``        the test of an ``if``, ``while`` or conditional expression gets ``not (...)``
``delete_raise``            a one-line ``raise`` statement becomes ``pass``

Behaviour-preserving rules (clean controls), each with checked preconditions:

``paren_wrap``   one expression gets a pair of parentheses; the syntax tree must be unchanged
``rename_local`` one local variable of one function is renamed; the syntax tree must equal the
                 base tree with the same Name nodes renamed

Every built edit is checked after the fact: the edited bytes must parse, and the syntax tree of the
edit must equal the base tree with the one intended node change applied to a copy.
"""

from __future__ import annotations

import ast
import builtins
import copy
import difflib
import functools
import io
import keyword
import re
import tokenize
from dataclasses import dataclass
from typing import Iterator

__all__ = [
    "BEHAVIOUR_RULES", "CLEAN_RULES", "RULE_SHAPE", "Proposal", "BuildResult", "build_edit", "recognise",
    "proposal_fault", "proposal_json", "ALL_RULES", "TRANSFORMATION_MODEL",
]

BEHAVIOUR_RULES = (
    "change_numeric_literal",
    "flip_boolean_literal",
    "change_comparison_operator",
    "change_binary_operator",
    "change_boolean_operator",
    "drop_negation",
    "offset_operand",
    "negate_condition",
    "delete_raise",
)
CLEAN_RULES = ("paren_wrap", "rename_local")
ALL_RULES = BEHAVIOUR_RULES + CLEAN_RULES

# The bug-shape label that each behaviour rule corresponds to.
RULE_SHAPE = {
    "change_numeric_literal": "change_numeric_literal",
    "flip_boolean_literal": "change_boolean_literal",
    "change_comparison_operator": "change_binary_operator",
    "change_binary_operator": "change_binary_operator",
    "change_boolean_operator": "change_binary_operator",
    "drop_negation": "change_unary_operator",
    "offset_operand": "change_operand",
    "negate_condition": "other",
    "delete_raise": "delete_raise",
}

TRANSFORMATION_MODEL = (
    "the edit is rebuilt by trusted code from one rule; the syntax tree of the edit equals the syntax "
    "tree of the base with that rule applied (parentheses and local names are the only differences "
    "of the two sources); behaviour is the same for every program that does not observe source text, "
    "source positions, tracebacks, frames, local variable names or code objects"
)

MAX_LINE = 10_000_000
MAX_VALUE = 1_000_000
MAX_INDEX = 999
MAX_NUM_HINTS = 16
MAX_BUILD_CALLS = 256
MAX_LINE_GROWTH = 80
_NEWLINE_RE = re.compile(rb"\r\n|\r|\n")
_COMPARE_TEXT = {
    ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
    ast.Is: "is", ast.IsNot: "is not", ast.In: "in", ast.NotIn: "not in",
}
_COMPARE_CLASS = {v: k for k, v in _COMPARE_TEXT.items()}
_COMPARE_SWAP = {
    "<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "==", "is": "is not", "is not": "is",
    "in": "not in", "not in": "in",
}
_BINARY_TEXT = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
    ast.LShift: "<<", ast.RShift: ">>", ast.BitAnd: "&", ast.BitOr: "|",
}
_BINARY_CLASS = {v: k for k, v in _BINARY_TEXT.items()}
_BINARY_SWAP = {
    "+": "-", "-": "+", "*": "+", "/": "//", "//": "/", "%": "*", "<<": ">>", ">>": "<<", "&": "|", "|": "&",
}
_BOOL_TEXT = {ast.And: "and", ast.Or: "or"}
_BOOL_CLASS = {v: k for k, v in _BOOL_TEXT.items()}
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_DYNAMIC_NAMES = frozenset({"locals", "vars", "eval", "exec", "globals", "dir", "__import__", "compile", "open"})
_FRAME_ATTRS = frozenset({"_getframe", "currentframe", "f_locals", "f_back", "f_globals", "co_varnames", "stack"})


@dataclass(frozen=True)
class Proposal:
    """One proposed mutation: a place and a rule. It holds no source text."""

    path: str
    line: int
    rule: str
    index: int = 0
    value: int | None = None
    to: str = ""
    old: str = ""
    new: str = ""


@dataclass(frozen=True)
class BuildResult:
    ok: bool
    reason: str
    edited: bytes = b""
    line: int = 0
    end_line: int = 0
    rule: str = ""
    clean: bool = False  # a behaviour-preserving rule whose preconditions held


def proposal_json(p: Proposal) -> dict:
    """The proposal as the JSON object that the records keep: the fields that are set."""
    out: dict = {"path": p.path, "line": p.line, "rule": p.rule}
    if p.index:
        out["index"] = p.index
    if p.value is not None:
        out["value"] = p.value
    for key in ("to", "old", "new"):
        if getattr(p, key):
            out[key] = getattr(p, key)
    return out


def proposal_fault(p: Proposal) -> str | None:
    """A fault of the shape of a proposal, or None. Pure."""
    if p.rule not in ALL_RULES:
        return "unknown mutation rule"
    if not isinstance(p.path, str) or not p.path:
        return "mutation path is missing"
    if type(p.line) is not int or not 1 <= p.line <= MAX_LINE:
        return "mutation line is not a positive integer"
    if type(p.index) is not int or not 0 <= p.index <= MAX_INDEX:
        return "mutation index is out of range"
    if p.value is not None and (type(p.value) is not int or not 0 <= p.value <= MAX_VALUE):
        return "mutation value is not an integer from 0 to 1000000"
    if p.rule == "rename_local":
        if not (_IDENT_RE.match(p.old) and _IDENT_RE.match(p.new)):
            return "rename_local needs plain ASCII identifiers old and new"
        if p.old == p.new or keyword.iskeyword(p.new) or keyword.issoftkeyword(p.new):
            return "rename_local needs a new name that is not a keyword and differs from old"
        if any(n.startswith("__") and n.endswith("__") for n in (p.old, p.new)):
            return "rename_local does not touch names that start and end with two underscores"
    return None


# ------------------------------------------------------------------ source geometry

def _utf8_source(data: bytes) -> str | None:
    try:
        enc = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    except (SyntaxError, ValueError):
        return "source encoding cannot be read"
    if enc not in ("utf-8", "utf-8-sig"):
        return f"source encoding is {enc}, not UTF-8"
    return None


def _starts(data: bytes) -> list[int]:
    starts = [3 if data.startswith(b"\xef\xbb\xbf") else 0]
    for m in _NEWLINE_RE.finditer(data):
        starts.append(m.end())
    return starts


class _Geometry:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.starts = _starts(data)

    def at(self, line: int, col: int) -> int:
        return self.starts[line - 1] + col

    def start(self, node: ast.AST) -> int:
        return self.at(node.lineno, node.col_offset)  # type: ignore[attr-defined]

    def end(self, node: ast.AST) -> int:
        return self.at(node.end_lineno, node.end_col_offset)  # type: ignore[attr-defined]


def _parse(data: bytes) -> ast.Module | None:
    try:
        return ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError, UnicodeError):
        return None


def _in_string_or_pattern(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    cur = parents.get(node)
    while cur is not None:
        if isinstance(cur, (ast.JoinedStr, ast.FormattedValue, ast.pattern)):
            return True
        cur = parents.get(cur)
    return False


def _is_docstring_node(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    if not (isinstance(parent, ast.Expr) and parent.value is node and isinstance(node, ast.Constant)
            and isinstance(node.value, str)):
        return False
    grand = parents.get(parent)
    body = getattr(grand, "body", None)
    return isinstance(body, list) and bool(body) and body[0] is parent


def _sorted(nodes: list, key=None):  # noqa: ANN001
    return sorted(nodes, key=key or (lambda n: (n.lineno, n.col_offset)))


# ------------------------------------------------------------------ targets

def _targets(tree: ast.Module, parents: dict[ast.AST, ast.AST], p: Proposal) -> list[tuple[ast.AST, int]]:
    """The ``(node, operator position)`` pairs that the rule can change on the proposal's line."""
    out: list[tuple[ast.AST, int]] = []
    walk = [n for n in ast.walk(tree) if getattr(n, "lineno", None) == p.line]
    walk = _sorted(walk)
    for node in walk:
        if p.rule == "change_numeric_literal":
            if (isinstance(node, ast.Constant) and type(node.value) in (int, float)
                    and not _in_string_or_pattern(node, parents)):
                out.append((node, 0))
        elif p.rule == "flip_boolean_literal":
            if isinstance(node, ast.Constant) and type(node.value) is bool and not _in_string_or_pattern(node, parents):
                out.append((node, 0))
        elif p.rule == "change_comparison_operator":
            if isinstance(node, ast.Compare):
                out.extend((node, i) for i in range(len(node.ops)))
        elif p.rule == "change_binary_operator":
            if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_TEXT:
                out.append((node, 0))
        elif p.rule == "change_boolean_operator":
            if isinstance(node, ast.BoolOp):
                out.extend((node, i) for i in range(len(node.values) - 1))
        elif p.rule == "drop_negation":
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                out.append((node, 0))
        elif p.rule == "offset_operand":
            parent = parents.get(node)
            if (isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.BinOp))
                    and node.end_lineno == node.lineno  # type: ignore[attr-defined]
                    and not _in_string_or_pattern(node, parents)
                    and getattr(node, "ctx", ast.Load()).__class__ is ast.Load
                    and not (isinstance(parent, ast.Call) and parent.func is node)
                    and not (isinstance(parent, (ast.Attribute, ast.Subscript)) and parent.value is node)
                    and not isinstance(parent, (ast.Starred, ast.keyword, ast.Delete))
                    and not (isinstance(parent, ast.AugAssign) and parent.target is node)
                    and node not in getattr(parent, "decorator_list", ())):
                out.append((node, 0))
        elif p.rule == "negate_condition":
            if isinstance(node, (ast.If, ast.While, ast.IfExp)):
                out.append((node, 0))
        elif p.rule == "delete_raise":
            if isinstance(node, ast.Raise) and node.end_lineno == node.lineno:  # type: ignore[attr-defined]
                out.append((node, 0))
        elif p.rule == "paren_wrap":
            ok_kind = isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript, ast.Constant))
            if (ok_kind and node.end_lineno == node.lineno  # type: ignore[attr-defined]
                    and not _in_string_or_pattern(node, parents) and not _is_docstring_node(node, parents)
                    and getattr(node, "ctx", ast.Load()).__class__ is ast.Load
                    and not isinstance(parents.get(node), ast.Starred)
                    and not (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)))):
                out.append((node, 0))
    return out


def _gap_replace(g: _Geometry, left: ast.AST, right: ast.AST, current: str, new: str) -> tuple[int, int] | str:
    """The byte span of the operator ``current`` between two operands, or a refusal text."""
    lo, hi = g.end(left), g.start(right)
    if hi < lo:
        return "operator span cannot be located"
    gap = g.data[lo:hi]
    if b"#" in gap:
        return "a comment sits next to the operator"
    try:
        text = gap.decode("utf-8")
    except UnicodeDecodeError:
        return "operator span is not UTF-8"
    stripped = re.sub(r"[()\s\\]+", " ", text).strip()
    if stripped != current:
        return "operator span cannot be located"
    words = current.split()
    pattern = r"\s+".join(re.escape(w) for w in words)
    if current[0].isalpha():
        pattern = r"(?<![A-Za-z0-9_])" + pattern + r"(?![A-Za-z0-9_])"
    m = re.search(pattern, text)
    if m is None:
        return "operator span cannot be located"
    return lo + len(text[: m.start()].encode("utf-8")), lo + len(text[: m.end()].encode("utf-8"))


# ------------------------------------------------------------------ the checked build

def _replace_node(tree: ast.AST, old: ast.AST, new: ast.AST) -> bool:
    for parent in ast.walk(tree):
        for field, value in ast.iter_fields(parent):
            if value is old:
                setattr(parent, field, new)
                return True
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if item is old:
                        value[i] = new
                        return True
    return False


def _expected(tree: ast.Module, node: ast.AST, pos: int, p: Proposal, new_value: object, new_text: str) -> ast.Module:
    """A copy of ``tree`` with the one intended node change, for the after-the-fact check."""
    nodes = list(ast.walk(tree))
    index = nodes.index(node)
    clone = copy.deepcopy(tree)
    target = list(ast.walk(clone))[index]
    if p.rule in ("change_numeric_literal", "flip_boolean_literal"):
        target.value = new_value  # type: ignore[attr-defined]
    elif p.rule == "change_comparison_operator":
        target.ops[pos] = _COMPARE_CLASS[new_text]()  # type: ignore[attr-defined]
    elif p.rule == "change_binary_operator":
        target.op = _BINARY_CLASS[new_text]()  # type: ignore[attr-defined]
    elif p.rule == "change_boolean_operator":
        # a chain a and b and c: the operator is shared, so a change of one position needs a split
        values = target.values  # type: ignore[attr-defined]
        if len(values) == 2:
            target.op = _BOOL_CLASS[new_text]()  # type: ignore[attr-defined]
        else:
            raise ValueError("chained boolean operator")
    elif p.rule == "drop_negation":
        _replace_node(clone, target, target.operand)  # type: ignore[attr-defined]
    elif p.rule == "offset_operand":
        op = ast.Sub() if p.to == "-" else ast.Add()
        count = 1 if p.value is None else p.value
        _replace_node(clone, target, ast.BinOp(left=target, op=op, right=ast.Constant(value=count)))
    elif p.rule == "negate_condition":
        target.test = ast.UnaryOp(op=ast.Not(), operand=target.test)  # type: ignore[attr-defined]
    elif p.rule == "delete_raise":
        _replace_node(clone, target, ast.Pass())
    return clone


@functools.lru_cache(maxsize=8)
def _prepared(base: bytes) -> "tuple[ast.Module, dict[ast.AST, ast.AST], _Geometry] | str":
    enc = _utf8_source(base)
    if enc is not None:
        return enc
    tree = _parse(base)
    if tree is None:
        return "the base file does not parse"
    parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    return tree, parents, _Geometry(base)


def _fail(reason: str) -> BuildResult:
    return BuildResult(False, reason)


def build_edit(base: bytes, p: Proposal, *, allowed: tuple[str, ...] = ALL_RULES) -> BuildResult:
    """Build the edited bytes of ``base`` from a proposal, or refuse. Total: never raises."""
    try:
        return _build(base, p, allowed)
    except Exception as exc:  # fail closed
        return _fail(f"the mutation could not be built ({type(exc).__name__})")


def _build(base: bytes, p: Proposal, allowed: tuple[str, ...]) -> BuildResult:
    fault = proposal_fault(p)
    if fault is not None:
        return _fail(fault)
    if p.rule not in allowed:
        return _fail(f"rule {p.rule} is not allowed here")
    prepared = _prepared(base)
    if isinstance(prepared, str):
        return _fail(prepared)
    tree, parents, g = prepared
    if p.rule == "rename_local":
        return _rename_local(base, tree, parents, g, p)
    found = _targets(tree, parents, p)
    if not found:
        return _fail(f"no place for {p.rule} on line {p.line}")
    if p.index >= len(found):
        return _fail(f"index {p.index} is past the {len(found)} place(s) for {p.rule} on line {p.line}")
    node, pos = found[p.index]
    start, end = g.start(node), g.end(node)
    new_value: object = None
    new_text = ""
    if p.rule == "change_numeric_literal":
        cur = node.value  # type: ignore[attr-defined]
        if isinstance(cur, int):
            new_value = cur + 1 if p.value is None else p.value
            if new_value == cur or not 0 <= new_value <= MAX_VALUE + 1:  # type: ignore[operator]
                return _fail("the new number equals the old or is out of range")
            new_text = str(new_value)
        else:
            new_value = float(cur) + 1.0 if p.value is None else float(p.value)
            if new_value == cur:
                return _fail("the new number equals the old")
            new_text = repr(new_value)
        edited = base[:start] + new_text.encode() + base[end:]
    elif p.rule == "flip_boolean_literal":
        cur = node.value  # type: ignore[attr-defined]
        if base[start:end] != (b"True" if cur else b"False"):
            return _fail("boolean literal span cannot be located")
        new_value = not cur
        new_text = "True" if new_value else "False"
        edited = base[:start] + new_text.encode() + base[end:]
    elif p.rule in ("change_comparison_operator", "change_binary_operator", "change_boolean_operator"):
        if p.rule == "change_comparison_operator":
            cur_text = _COMPARE_TEXT[type(node.ops[pos])]  # type: ignore[attr-defined]
            left = node.left if pos == 0 else node.comparators[pos - 1]  # type: ignore[attr-defined]
            right = node.comparators[pos]  # type: ignore[attr-defined]
            table = _COMPARE_SWAP
            options = _COMPARE_CLASS
        elif p.rule == "change_binary_operator":
            cur_text = _BINARY_TEXT[type(node.op)]  # type: ignore[attr-defined]
            left, right = node.left, node.right  # type: ignore[attr-defined]
            table = _BINARY_SWAP
            options = _BINARY_CLASS
        else:
            cur_text = _BOOL_TEXT[type(node.op)]  # type: ignore[attr-defined]
            if len(node.values) != 2:  # type: ignore[attr-defined]
                return _fail("a chained boolean operator is not changed")
            left, right = node.values  # type: ignore[attr-defined]
            table = {"and": "or", "or": "and"}
            options = _BOOL_CLASS
        new_text = p.to or table.get(cur_text, "")
        if not new_text or new_text not in options or new_text == cur_text:
            return _fail(f"no change of the operator {cur_text}")
        span = _gap_replace(g, left, right, cur_text, new_text)
        if isinstance(span, str):
            return _fail(span)
        edited = base[: span[0]] + new_text.encode() + base[span[1]:]
    elif p.rule == "drop_negation":
        if base[start:start + 3] != b"not" or base[start + 3:start + 4].isalnum() or base[start + 3:start + 4] == b"_":
            return _fail("negation span cannot be located")
        stop = start + 3
        while stop < end and base[stop:stop + 1] in (b" ", b"\t"):
            stop += 1
        edited = base[:start] + base[stop:]
    elif p.rule == "offset_operand":
        if p.to not in ("", "+", "-"):
            return _fail("offset_operand takes to + or -")
        count = 1 if p.value is None else p.value
        if count < 1:
            return _fail("offset_operand needs a value of at least 1")
        sign = "-" if p.to == "-" else "+"
        edited = base[:start] + b"(" + base[start:end] + f" {sign} {count})".encode() + base[end:]
    elif p.rule == "negate_condition":
        test = node.test  # type: ignore[attr-defined]
        if test.lineno < node.lineno:  # type: ignore[attr-defined]
            return _fail("condition span cannot be located")
        ts, te = g.start(test), g.end(test)
        edited = base[:ts] + b"not (" + base[ts:te] + b")" + base[te:]
    elif p.rule == "delete_raise":
        edited = base[:start] + b"pass" + base[end:]
    elif p.rule == "paren_wrap":
        edited = base[:start] + b"(" + base[start:end] + b")" + base[end:]
    else:
        return _fail("unknown mutation rule")
    mutant = _parse(edited)
    if mutant is None:
        return _fail("the edit does not parse")
    if p.rule == "paren_wrap":
        if ast.dump(mutant) != ast.dump(tree):
            return _fail("the parentheses changed the syntax tree")
        return BuildResult(True, "", edited, node.lineno, node.end_lineno, p.rule, True)  # type: ignore[attr-defined]
    try:
        want = _expected(tree, node, pos, p, new_value, new_text)
    except ValueError as exc:
        return _fail(str(exc))
    if ast.dump(want) != ast.dump(mutant):
        return _fail("the edit differs from the intended change of the syntax tree")
    last = node.test.end_lineno if p.rule == "negate_condition" else getattr(node, "end_lineno", node.lineno)  # type: ignore[attr-defined]
    return BuildResult(True, "", edited, node.lineno, last, p.rule, False)  # type: ignore[attr-defined]


# ------------------------------------------------------------------ rename_local

def _scope_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """Nodes of one function body, not entering nested functions, lambdas or classes."""
    stack = list(fn.body)  # type: ignore[attr-defined]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        stack.extend(ast.iter_child_nodes(node))


def _rename_local(base: bytes, tree: ast.Module, parents: dict[ast.AST, ast.AST], g: _Geometry, p: Proposal) -> BuildResult:
    fn: ast.AST | None = None
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= p.line <= node.end_lineno:  # type: ignore[attr-defined]
            span = node.end_lineno - node.lineno  # type: ignore[attr-defined]
            if best is None or span < best:
                fn, best = node, span
    if fn is None:
        return _fail(f"line {p.line} is not inside a function")
    args = fn.args  # type: ignore[attr-defined]
    param_names = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    if args.vararg:
        param_names.add(args.vararg.arg)
    if args.kwarg:
        param_names.add(args.kwarg.arg)
    if p.old in param_names:
        return _fail("a parameter is not renamed: callers may pass it by keyword")
    if p.new in param_names:
        return _fail("the new name is a parameter")
    names: list[ast.Name] = []
    stores = 0
    used: set[str] = set()
    for node in _scope_nodes(fn):
        if isinstance(node, ast.Name):
            used.add(node.id)
            if node.id == p.old:
                names.append(node)
                stores += isinstance(node.ctx, (ast.Store, ast.Del))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            used.update(node.names)
            if p.old in node.names:
                return _fail("the name is declared global or nonlocal")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            used.add(node.name)
            if node.name == p.old:
                return _fail("the name is also a nested definition")
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Name) and sub.id in (p.old, p.new)) or (
                        isinstance(sub, ast.arg) and sub.arg in (p.old, p.new)):
                    return _fail("a nested scope mentions the name")
        elif isinstance(node, ast.Lambda):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Name) and sub.id in (p.old, p.new)) or (
                        isinstance(sub, ast.arg) and sub.arg in (p.old, p.new)):
                    return _fail("a nested scope mentions the name")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                alias = a.asname or a.name.split(".")[0]
                used.add(alias)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            used.add(node.name)
            if node.name == p.old:
                return _fail("the name is bound by an except clause")
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            used.add(node.name)
            if node.name == p.old:
                return _fail("the name is bound by a pattern")
        elif isinstance(node, ast.MatchMapping) and node.rest:
            used.add(node.rest)
            if node.rest == p.old:
                return _fail("the name is bound by a pattern")
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            for gen in node.generators:
                for sub in ast.walk(gen.target):
                    if isinstance(sub, ast.Name) and sub.id in (p.old, p.new):
                        return _fail("a comprehension binds the name")
        if isinstance(node, ast.Attribute) and node.attr in _FRAME_ATTRS:
            return _fail("the function reads frames")
    if not names or not stores:
        return _fail("the old name is not a local variable of the function")
    if p.new in used or p.new in param_names or p.new in builtins.__dict__:
        return _fail("the new name is already in use")
    if (used & _DYNAMIC_NAMES) or any(isinstance(n, ast.Name) and n.id in _DYNAMIC_NAMES for n in ast.walk(fn)):
        return _fail("the function looks names up dynamically")
    module_names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    module_names |= {a.arg for a in ast.walk(tree) if isinstance(a, ast.arg)}
    if p.new in module_names:
        return _fail("the new name is already in use in the module")
    spans = sorted((g.start(n), g.end(n)) for n in names)
    for (s, e) in spans:
        if base[s:e] != p.old.encode():
            return _fail("a name span cannot be located")
    edited = base
    for s, e in reversed(spans):
        edited = edited[:s] + p.new.encode() + edited[e:]
    mutant = _parse(edited)
    if mutant is None:
        return _fail("the edit does not parse")
    clone = copy.deepcopy(tree)
    index = {id(n): i for i, n in enumerate(ast.walk(tree))}
    chosen = {index[id(n)] for n in names}
    for i, n in enumerate(ast.walk(clone)):
        if i in chosen:
            n.id = p.new  # type: ignore[attr-defined]
    if ast.dump(clone) != ast.dump(mutant):
        return _fail("the edit differs from the base tree with the name renamed")
    return BuildResult(True, "", edited, fn.lineno, fn.end_lineno, p.rule, True)  # type: ignore[attr-defined]


# ------------------------------------------------------------------ recognition of a given edit

_IDENT_FIND = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
_NUM_FIND = re.compile(rb"\d+")


def recognise(base: bytes, edit: bytes, allowed: tuple[str, ...]) -> tuple[Proposal, BuildResult] | None:
    """The proposal whose trusted construction equals ``edit`` byte for byte, or None.

    Only edits that keep the line count and change whole lines in place are tried. The path is not
    known here: the caller sets it on the returned proposal.
    """
    if base == edit:
        return None
    a = _NEWLINE_RE.split(base)
    b = _NEWLINE_RE.split(edit)
    if len(a) != len(b):
        return None
    changed: list[int] = []
    new_lines: list[bytes] = []
    for i, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        if len(y) > len(x) + MAX_LINE_GROWTH:
            return None
        changed.append(i + 1)
        new_lines.append(y)
        if len(changed) > 12:
            return None
    if not changed:
        return None
    old_ids = {m.group().decode() for ln in changed for m in _IDENT_FIND.finditer(a[ln - 1])}
    all_new = {m.group().decode() for ln in new_lines for m in _IDENT_FIND.finditer(ln)}
    new_ids = all_new - old_ids
    gone = old_ids - all_new
    nums = list(dict.fromkeys(
        int(m.group()) for ln in new_lines for m in _NUM_FIND.finditer(ln) if len(m.group()) <= 7
    ))[:MAX_NUM_HINTS]
    budget = [MAX_BUILD_CALLS]

    def try_build(hint: Proposal) -> BuildResult | None:
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        return build_edit(base, hint, allowed=allowed)

    for rule in allowed:
        for line in changed:
            if budget[0] <= 0:
                return None
            if rule == "rename_local":
                if len(new_ids) != 1:
                    continue
                n = next(iter(new_ids))
                for o in sorted(gone):
                    hint = Proposal("-", line, rule, 0, old=o, new=n)
                    got = try_build(hint)
                    if got is not None and got.ok and got.edited == edit:
                        return hint, got
                continue
            for index in range(0, 8):
                if rule in ("change_numeric_literal", "offset_operand"):
                    hints = [Proposal("-", line, rule, index)] + [Proposal("-", line, rule, index, value=v) for v in nums]
                elif rule in ("change_comparison_operator", "change_binary_operator"):
                    options = _COMPARE_CLASS if rule == "change_comparison_operator" else _BINARY_CLASS
                    hints = [Proposal("-", line, rule, index)] + [Proposal("-", line, rule, index, to=t) for t in options]
                else:
                    hints = [Proposal("-", line, rule, index)]
                exhausted = False
                for hint in hints:
                    got = try_build(hint)
                    if got is None:
                        return None
                    if got.ok and got.edited == edit:
                        return hint, got
                    if not got.ok and (got.reason.startswith("no place") or got.reason.startswith("index ")):
                        exhausted = True
                        break
                if exhausted:
                    break
    return None
