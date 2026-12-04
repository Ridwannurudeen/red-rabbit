"""The mutation API of the cachetools drill.

The visitor never sends source code. A request names a promise, a line of its pinned function and a
rule of Red Rabbit's mutation grammar (``redrabbit.planter.mutations``) with its one argument: a whole
number or an operator word of a fixed table. Trusted code builds the edit with ``build_edit``, whose
own after-the-fact check compares the syntax tree of the edit with the pinned tree plus the one
intended change. This module adds two checks of its own: the edit leaves everything outside the body
of the chosen function as it was (the masked trees are equal), and the body differs from the pinned
body in exactly one node. A recorded rabbit is the committed diff, applied to the pinned file and
checked to stay inside its function.

``legal_proposals`` lists every ``(line, rule, index)`` that builds, with the arguments that fit.
"""

from __future__ import annotations

import ast
import copy
import difflib
import threading
from dataclasses import dataclass

from redrabbit import livespan
from redrabbit.planter import mutations
from redrabbit.planter.mutations import BEHAVIOUR_RULES, Proposal, build_edit

from livedrill import ctconfig
from livedrill.ctpin import CtPin, Promise

MAX_NUMBER = mutations.MAX_VALUE
OPERATOR_RULES = ("change_comparison_operator", "change_binary_operator", "change_boolean_operator")
INT_RULES = ("change_numeric_literal", "offset_operand")


class Refused(Exception):
    """A request that cannot be built; ``code`` is a key of ``ctconfig.MESSAGES``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Mutant:
    promise: str
    file: str
    edited: bytes
    diff: str
    recorded: bool
    line: int
    end_line: int
    rule: str = ""
    index: int = 0
    arg: object = None


# ------------------------------------------------------------------ syntax-tree comparison

def _function(tree: ast.Module, p: Promise) -> ast.FunctionDef | None:
    scope: list[ast.stmt] = tree.body
    if p.owner:
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == p.owner]
        if len(classes) != 1:
            return None
        scope = classes[0].body
    found = [n for n in scope if isinstance(n, ast.FunctionDef) and n.name == p.name]
    return found[0] if len(found) == 1 else None


def sites(a: object, b: object, path: tuple = ()) -> list[tuple]:
    """The paths of the outermost nodes (or values) at which two syntax trees differ."""
    if isinstance(a, list) or isinstance(b, list):
        if not (isinstance(a, list) and isinstance(b, list)) or len(a) != len(b):
            return [path]
        out: list[tuple] = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += sites(x, y, path + (i,))
        return out
    if isinstance(a, ast.AST) or isinstance(b, ast.AST):
        if type(a) is not type(b):
            return [path]
        out = []
        for name in a._fields:  # type: ignore[union-attr]
            out += sites(getattr(a, name, None), getattr(b, name, None), path + (name,))
        return out
    return [] if type(a) is type(b) and a == b else [path]


def compare(base: bytes, edited: bytes, p: Promise) -> list[tuple] | None:
    """The differing sites inside the body of the promise's function, or None when anything outside
    that body differs (or a tree or the function is missing)."""
    try:
        ta, tb = ast.parse(base), ast.parse(edited)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    fa, fb = _function(ta, p), _function(tb, p)
    if fa is None or fb is None:
        return None
    body_a, body_b = fa.body, fb.body
    fa.body, fb.body = [], []
    if ast.dump(ta) != ast.dump(tb):
        return None
    return sites(body_a, body_b, ("body",))


def single_site(base: bytes, edited: bytes, p: Promise) -> bool:
    """True when the edit differs from the pinned file in exactly one node of the function's body."""
    found = compare(base, edited, p)
    return found is not None and len(found) == 1


def diff_text(file: str, base: bytes, edited: bytes) -> str:
    a = base.decode("utf-8").splitlines(keepends=True)
    b = edited.decode("utf-8").splitlines(keepends=True)
    return "".join(difflib.unified_diff(a, b, "a/" + file, "b/" + file, n=3))


# ------------------------------------------------------------------ the listing

def _arg_of(rule: str, node: ast.AST, pos: int) -> dict:
    if rule == "change_numeric_literal":
        cur = node.value  # type: ignore[attr-defined]
        default = cur + 1 if isinstance(cur, int) else float(cur) + 1.0
        return {"kind": "int", "min": 0, "max": MAX_NUMBER, "default": default, "current": cur}
    if rule == "offset_operand":
        return {"kind": "int", "min": 1, "max": MAX_NUMBER, "default": 1}
    if rule == "change_comparison_operator":
        cur = mutations._COMPARE_TEXT[type(node.ops[pos])]  # type: ignore[attr-defined]
        return {"kind": "operator", "options": [w for w in mutations._COMPARE_CLASS if w != cur],
                "default": mutations._COMPARE_SWAP.get(cur, ""), "current": cur}
    if rule == "change_binary_operator":
        cur = mutations._BINARY_TEXT[type(node.op)]  # type: ignore[attr-defined]
        return {"kind": "operator", "options": [w for w in mutations._BINARY_CLASS if w != cur],
                "default": mutations._BINARY_SWAP.get(cur, ""), "current": cur}
    if rule == "change_boolean_operator":
        cur = mutations._BOOL_TEXT[type(node.op)]  # type: ignore[attr-defined]
        other = "or" if cur == "and" else "and"
        return {"kind": "operator", "options": [other], "default": other, "current": cur}
    return {"kind": "none"}


_LISTED: dict[tuple[int, str], tuple[CtPin, list[dict]]] = {}
_LISTED_LOCK = threading.Lock()


def legal_proposals(pin: CtPin, promise: str) -> list[dict]:
    """Every proposal of the grammar that builds inside the body of the promise's function: line,
    rule, index (the place on the line) and the argument that fits. Each default is built here.
    The listing of a loaded pin is computed once (a copy is returned)."""
    if promise not in pin.promises:
        raise Refused("bad_promise")
    key = (id(pin), promise)
    with _LISTED_LOCK:
        hit = _LISTED.get(key)
    if hit is None or hit[0] is not pin:
        hit = (pin, _list(pin, promise))
        with _LISTED_LOCK:
            _LISTED[key] = hit
    return copy.deepcopy(hit[1])


def _list(pin: CtPin, promise: str) -> list[dict]:
    p = pin.promises[promise]
    base = pin.files[p.file]
    prepared = mutations._prepared(base)
    if isinstance(prepared, str):
        return []
    tree, parents, _geometry = prepared
    out: list[dict] = []
    for line in range(p.body_line, p.end_line + 1):
        for rule in BEHAVIOUR_RULES:
            targets = mutations._targets(tree, parents, Proposal(p.file, line, rule))
            for index, (node, pos) in enumerate(targets[:ctconfig.MAX_INDEX_PROBE]):
                got = build_edit(base, Proposal(p.file, line, rule, index=index), allowed=BEHAVIOUR_RULES)
                if got.ok and not got.clean and p.body_line <= got.line and got.end_line <= p.end_line \
                        and single_site(base, got.edited, p):
                    out.append({"line": line, "rule": rule, "index": index, "arg": _arg_of(rule, node, pos)})
    return out


def pinned_lines(pin: CtPin, promise: str) -> list[dict]:
    """The pinned function as numbered lines, for the page."""
    p = pin.promises[promise]
    rows = pin.files[p.file].decode("utf-8").splitlines()
    return [{"n": n, "text": rows[n - 1]} for n in range(p.first_line, p.end_line + 1)]


# ------------------------------------------------------------------ the build

def _number(value: object, low: int) -> int:
    if type(value) is not int or not low <= value <= MAX_NUMBER:
        raise Refused("bad_arg")
    return value


def build_mutant(pin: CtPin, promise: object, line: object, rule: object, arg: object = None, index: object = 0) -> Mutant:
    """The edit of one request, built by trusted code, or ``Refused``."""
    if not isinstance(promise, str) or promise not in pin.promises:
        raise Refused("bad_promise")
    if not isinstance(rule, str) or rule not in BEHAVIOUR_RULES:
        raise Refused("bad_rule")
    p = pin.promises[promise]
    if type(line) is not int or not p.body_line <= line <= p.end_line:
        raise Refused("bad_line")
    if type(index) is not int or not 0 <= index < 100:
        raise Refused("bad_json")
    if rule in OPERATOR_RULES:
        if arg is not None and (not isinstance(arg, str) or not arg or len(arg) > 6):
            raise Refused("bad_arg")
        prop = Proposal(p.file, line, rule, index=index, to=arg or "")
    elif rule in INT_RULES:
        value = None if arg is None else _number(arg, 0 if rule == "change_numeric_literal" else 1)
        prop = Proposal(p.file, line, rule, index=index, value=value)
    else:
        if arg is not None:
            raise Refused("bad_arg")
        prop = Proposal(p.file, line, rule, index=index)
    base = pin.files[p.file]
    got = build_edit(base, prop, allowed=BEHAVIOUR_RULES)
    if not got.ok or got.clean or not (p.body_line <= got.line and got.end_line <= p.end_line) \
            or not single_site(base, got.edited, p):
        raise Refused("no_place")
    return Mutant(promise, p.file, got.edited, diff_text(p.file, base, got.edited), False, got.line, got.end_line,
                  rule, index, arg)


def recorded_mutant(pin: CtPin, promise: object) -> Mutant:
    """The committed rabbit of the promise: its diff applied to the pinned file, kept inside its function."""
    if not isinstance(promise, str) or promise not in pin.recorded or promise not in pin.promises:
        raise Refused("bad_promise")
    p, row = pin.promises[promise], pin.recorded[promise]
    base = pin.files[p.file]
    text = pin.diffs[row["diff"]]
    try:
        edited = livespan.apply_unified_diff(base.decode("utf-8"), text).encode("utf-8")
    except (livespan.SpanError, UnicodeError):
        raise Refused("no_place") from None
    found = compare(base, edited, p)
    if not found:
        raise Refused("no_place")
    return Mutant(promise, p.file, edited, text, True, p.body_line, p.end_line)
