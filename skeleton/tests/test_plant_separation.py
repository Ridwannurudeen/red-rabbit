"""Planter: scans that keep the tests, the planter source and the unchanged Engine files apart.

Nothing here runs git, pytest or kiro-cli. Every check reads source text or a syntax tree.
"""

from __future__ import annotations

import ast
import re
import shutil
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
TESTS = HERE.parent
SKELETON = TESTS.parent
REPO_ROOT = SKELETON.parent
PLANTER = SKELETON / "redrabbit" / "planter"
ENGINE = SKELETON / "redrabbit"
DESIGN = REPO_ROOT / ".kiro" / "specs" / "planter" / "design.md"

# The design's unchanged list (Engine edits), reduced to the five files this task names.
UNCHANGED = ("manifest.py", "gate.py", "parser.py", "worktree.py", "headcount.py")

SAMPLE_B_NAME = "red-rabbit-" + "sample-b"
STANDIN_HINT = re.compile(r"prefix|standin|stand_in|sys\.executable", re.IGNORECASE)
# What a plant command may reach without being taken for a launch. Anything else that receives
# it (an alias, an imported name, a helper, a method, a callable made at run time, a caller
# through return) might start it, so the scan reports it. A false alarm is the safe side.
# Builtins that only report on a value:
INSPECTING_BUILTINS = frozenset({"isinstance", "len", "all", "any", "bool"})
# Builtins whose result still holds the command, so the result is followed further:
COPYING_BUILTINS = frozenset({"list", "tuple", "enumerate", "zip", "reversed", "str", "repr"})
# List methods called on the command itself. Looking in it is an inspection. Adding to it or
# changing it is refused, whether the command is the receiver or an argument, because the scan
# has no heap model to say which other name then holds it. `copy` returns a copy, which is followed.
COMMAND_INSPECTIONS = frozenset({"index", "count"})
COMMAND_MUTATORS = frozenset({"append", "extend", "insert"})
COMMAND_METHODS = COMMAND_INSPECTIONS | COMMAND_MUTATORS
COPYING_METHODS = frozenset({"copy"})
# Container reads. The result holds items of the receiver, so the origin scan follows the
# receiver. The consumer scan still refuses the call itself, which is not an inspection.
CONTAINER_READS = frozenset({"pop", "get", "setdefault", "popitem", "values", "items", "keys"})
# Forms whose origin the scan cannot read. A tracked name bound from one is refused, never
# taken for a copy. A call is not one of these: what a builder or helper returns is the producer
# boundary, and what it was given is not a command.
_UNREADABLE = (ast.Attribute, ast.Lambda, ast.Await, ast.Yield, ast.YieldFrom)
# Nodes whose value carries the command on to their parent, and nodes that only look at it.
_CARRIERS = (
    ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Starred, ast.BinOp, ast.BoolOp, ast.UnaryOp,
    ast.IfExp, ast.Slice, ast.JoinedStr, ast.FormattedValue, ast.ListComp, ast.SetComp,
    ast.GeneratorExp, ast.DictComp, ast.keyword,
)
_LOOKS = (ast.Compare, ast.Expr, ast.Assert, ast.If, ast.While)
GIT_OR_PYTEST = re.compile(
    r"\bgit\(|make_repo|make_world_repo|make_multi_world|PlantWorld\(|WorktreeManager"
    r"|run_pytest|run_witness|whole_run|run_plant|redrabbit_main|replay_module\.main|pytest\.main"
    r"|\.main\(|run_session|run_proof"
)


def _read(path: Path) -> str:
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def all_test_files() -> list[Path]:
    return sorted(TESTS.glob("*.py"))


def new_test_files() -> list[Path]:
    return sorted(set(TESTS.glob("test_plant_*.py")) | set(TESTS.glob("_plant_*.py")))


def planter_files() -> list[Path]:
    return sorted(PLANTER.rglob("*.py"))


def scanned_sources() -> list[Path]:
    return planter_files() + new_test_files()


def _parse(path: Path) -> ast.Module:
    return ast.parse(_read(path), filename=str(path))


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _functions(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


# ------------------------------------------------------------- scan of every test file


def test_no_test_file_names_the_acceptance_project_by_its_repo_name():
    assert HERE.name == "test_plant_separation.py"
    offenders = [p.name for p in all_test_files() if p != HERE and SAMPLE_B_NAME in _read(p)]
    assert not offenders, f"{SAMPLE_B_NAME!r} appears in: {offenders}"


def _trusted_builtins(tree: ast.Module) -> frozenset[str]:
    """The inspecting and copying builtins that this module leaves as Python's own.

    A name the module binds itself (assignment, import alias, def, parameter) is not trusted.
    A star import or any use of the builtins module trusts none of them.
    """
    bound: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name):
            if n.id in ("builtins", "__builtins__"):
                return frozenset()
            if not isinstance(n.ctx, ast.Load):
                bound.add(n.id)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("builtins."):
            return frozenset()
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "builtins":
                return frozenset()
            for alias in n.names:
                if alias.name == "*":
                    return frozenset()
                bound.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bound.update(n.names)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            bound.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            bound.add(n.rest)
    return (INSPECTING_BUILTINS | COPYING_BUILTINS) - bound


def _plain_names(targets: list[ast.expr]) -> set[str] | None:
    """The local names these assignment targets bind, or None when one is not a plain name."""
    names: set[str] = set()
    todo = list(targets)
    while todo:
        target = todo.pop()
        if isinstance(target, ast.Name):
            names.add(target.id)
        elif isinstance(target, ast.Starred):
            todo.append(target.value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            todo.extend(target.elts)
        else:
            return None
    return names


def _bound_names(target: ast.AST) -> set[str]:
    """Every local name an assignment-like target binds. Items and attributes bind no name."""
    names: set[str] = set()
    todo = [target]
    while todo:
        t = todo.pop()
        if isinstance(t, ast.Name):
            names.add(t.id)
        elif isinstance(t, ast.Starred):
            todo.append(t.value)
        elif isinstance(t, (ast.Tuple, ast.List)):
            todo.extend(t.elts)
    return names


def _copy_sources(node: ast.AST, trusted: frozenset[str], unreadable: list | None = None) -> set[str]:
    """The names whose value ``node`` holds, aliases, slices, copies or unpacks, without changing it.

    This covers names, literal lists, tuples, sets and dicts (items, and keys too), starred items,
    any index or slice (the receiver stands for its items), comprehension elements, operators,
    conditionals, f-strings, walrus values, the trusted copying builtins, ``.copy()`` and the
    container reads in CONTAINER_READS. A call to anything else is the producer boundary: its
    result has no sources, and what it was given is never one of them. A form in _UNREADABLE adds
    (line, form) to ``unreadable`` and has no sources.
    """

    def go(n: ast.AST) -> set[str]:
        return _copy_sources(n, trusted, unreadable)

    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, _UNREADABLE):
        if unreadable is not None:
            unreadable.append((getattr(node, "lineno", 0), type(node).__name__))
        return set()
    if isinstance(node, (ast.NamedExpr, ast.Starred, ast.Subscript, ast.FormattedValue)):
        return go(node.value)
    if isinstance(node, ast.UnaryOp):
        return go(node.operand)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return set().union(*(go(e) for e in node.elts))
    if isinstance(node, ast.Dict):
        return set().union(*(go(e) for e in node.keys + node.values if e is not None))
    if isinstance(node, ast.IfExp):
        return go(node.body) | go(node.orelse)
    if isinstance(node, ast.BoolOp):
        return set().union(*(go(v) for v in node.values))
    if isinstance(node, ast.BinOp):
        return go(node.left) | go(node.right)
    if isinstance(node, ast.JoinedStr):
        return set().union(*(go(v) for v in node.values))
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        return go(node.elt)
    if isinstance(node, ast.DictComp):
        return go(node.key) | go(node.value)
    if isinstance(node, ast.Call):
        func = node.func
        args = list(node.args) + [k.value for k in node.keywords]
        if isinstance(func, ast.Lambda):
            return go(func)  # a lambda called on the spot: its body is not read
        if isinstance(func, ast.Name):
            if func.id in COPYING_BUILTINS and func.id in trusted:
                return set().union(*(go(a) for a in args))
            return set()
        if isinstance(func, ast.Attribute) and func.attr in COPYING_METHODS | CONTAINER_READS:
            if isinstance(func.value, ast.Name) and func.value.id in ("list", "tuple") and func.value.id in trusted:
                return set().union(*(go(a) for a in args))  # list.copy(x), list.pop(x), ...
            return go(func.value)
    return set()


Edge = tuple[int, set[str], set[str], list[tuple[int, str]]]


def _alias_edges(fn: ast.AST, trusted: frozenset[str]) -> list[Edge]:
    """(line, local names bound, names their value holds, unreadable forms in that value) for
    every binding in ``fn``: assignment, annotated and augmented assignment, walrus, ``for`` and
    ``async for``, and comprehension targets.

    A target binds every plain name in it, tuple, list and star targets included. Tuples are
    paired element by element when both sides are tuples of the same size and neither has a star.
    Every other unpacking, loop or comprehension binds all its names from all the sources of its
    value, which over-reports and is the safe side. Items and attributes bind no name.
    """

    def pairs(target, value):
        if (
            isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List))
            and len(target.elts) == len(value.elts)
            and not any(isinstance(e, ast.Starred) for e in target.elts + value.elts)
        ):
            for t, v in zip(target.elts, value.elts):
                yield from pairs(t, v)
        else:
            yield target, value

    edges: list[Edge] = []

    def add(target: ast.AST, value: ast.AST, line: int) -> None:
        bound = _bound_names(target)
        if bound:
            unreadable: list[tuple[int, str]] = []
            edges.append((line, bound, _copy_sources(value, trusted, unreadable), unreadable))

    for n in ast.walk(fn):
        if isinstance(n, ast.Assign):
            for target in n.targets:
                for t, v in pairs(target, n.value):
                    add(t, v, n.lineno)
        elif isinstance(n, ast.AnnAssign) and n.value is not None:
            add(n.target, n.value, n.lineno)
        elif isinstance(n, (ast.AugAssign, ast.NamedExpr)):
            add(n.target, n.value, n.lineno)
        elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
            add(n.target, n.iter, getattr(n, "lineno", n.iter.lineno))
    return edges


def _is_list_expr(node: ast.AST, known: set[str], trusted: frozenset[str]) -> bool:
    """True when ``node`` is certainly a builtin list or tuple, so its methods are Python's own."""
    if isinstance(node, (ast.List, ast.Tuple, ast.ListComp)):
        return True
    if isinstance(node, ast.Name):
        return node.id in known
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Slice) and _is_list_expr(node.value, known, trusted)
    if isinstance(node, ast.BinOp):
        return (
            isinstance(node.op, ast.Add)
            and _is_list_expr(node.left, known, trusted) and _is_list_expr(node.right, known, trusted)
        )
    if isinstance(node, ast.Call) and not node.keywords:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id in ("list", "tuple") and func.id in trusted
        if isinstance(func, ast.Attribute) and func.attr in COPYING_METHODS and not node.args:
            return _is_list_expr(func.value, known, trusted)
    return False


def _known_lists(fn: ast.AST, parents: dict, trusted: frozenset[str]) -> set[str]:
    """The local names of ``fn`` that are a builtin list or tuple wherever they are read.

    Every binding of the name must be a plain assignment of a list, a tuple, a copy or slice of a
    known list, or an ``+=``. A parameter, loop target, unpacking, walrus, import, ``with`` target,
    ``global``/``nonlocal`` or ``del`` makes the name unknown. A marker tuple proves a name is a
    command. It proves nothing about what the name is, and this is what does.
    """
    values: dict[str, list[ast.AST]] = {}
    unknown: set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            p = parents.get(n)
            if isinstance(p, ast.Assign) and n in p.targets:
                values.setdefault(n.id, []).append(p.value)
            elif isinstance(p, ast.AnnAssign) and p.target is n and p.value is not None:
                values.setdefault(n.id, []).append(p.value)
            elif isinstance(p, ast.AugAssign) and p.target is n and isinstance(p.op, ast.Add):
                pass  # still a list when it was one; a name with only this binding is not known
            else:
                unknown.add(n.id)
        elif isinstance(n, ast.arg):
            unknown.add(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            unknown.add(n.name)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            unknown.update(a.asname or a.name.split(".")[0] for a in n.names)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            unknown.update(n.names)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and n.name:
            unknown.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            unknown.add(n.rest)
    known = {name for name in values if name not in unknown}
    while True:
        drop = {
            name for name in known
            if not all(_is_list_expr(v, known, trusted) for v in values[name])
        }
        if not drop:
            return known
        known -= drop


def _follow(node, parents, is_list, trusted) -> tuple[set[str], tuple[int, str] | None]:
    """Follow one appearance of a plant command up to where its value ends.

    Returns the local names it ends in, and None when it ends in an inspection, in local names
    or in the command itself. Otherwise the second item is (line, what receives the command).
    An instance method counts as an inspection only when ``is_list`` proves its receiver is a
    builtin list. A marker tuple naming the receiver proves nothing. The builtin descriptor
    ``list.index(command, x)`` runs Python's own code whatever the command is, so it needs no proof.
    """
    names: set[str] = set()
    line = getattr(node, "lineno", 0)
    while True:
        parent = parents.get(node)
        line = getattr(parent, "lineno", line)
        if parent is None or isinstance(parent, _LOOKS):
            return names, None if parent is not None else (line, "the command leaves the function")
        if isinstance(parent, ast.NamedExpr):  # (x := command) binds x and carries the value on
            names.add(parent.target.id)
        elif isinstance(parent, ast.Subscript):
            if not isinstance(parent.ctx, ast.Load):
                if node is parent.value:
                    return names, (line, "an item of the command is set or deleted")
                return names, (line, "the command is used as a key")
        elif isinstance(parent, ast.Attribute):
            call = parents.get(parent)
            if not (isinstance(call, ast.Call) and call.func is parent):
                return names, (line, f"the command's .{parent.attr} is used")
            if parent.attr not in COMMAND_METHODS | COPYING_METHODS or not is_list(node):
                return names, (line, f".{parent.attr}() is called on the command")
            if parent.attr in COMMAND_MUTATORS:
                return names, (line, f".{parent.attr}() changes the command in place")
            if parent.attr in COMMAND_INSPECTIONS:
                return names, None
            parent = call
        elif isinstance(parent, ast.Call):
            callee = parent.func
            if node is callee:
                return names, (line, "the command itself is called")
            if isinstance(callee, ast.Name) and callee.id in trusted:
                if callee.id in INSPECTING_BUILTINS:
                    return names, None
            elif (
                isinstance(callee, ast.Attribute)
                and callee.attr in COMMAND_METHODS | COPYING_METHODS
                and (
                    is_list(callee.value)
                    or (isinstance(callee.value, ast.Name) and callee.value.id == "list" and "list" in trusted)
                )
            ):
                if callee.attr in COMMAND_MUTATORS:
                    return names, (line, f"the command is added into a list by {ast.unparse(callee)}()")
                if callee.attr in COMMAND_INSPECTIONS:
                    return names, None  # looked up in a list
            else:
                return names, (line, f"the command is passed to {ast.unparse(callee)}()")
        elif isinstance(parent, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and node is parent.value:
            bound = _plain_names(parent.targets if isinstance(parent, ast.Assign) else [parent.target])
            if bound is None:
                return names, (line, "the command is stored outside a local name")
            return names | bound, None
        elif isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)):
            if node is not parent.iter:
                return names, None  # a comprehension condition
            bound = _plain_names([parent.target])
            if bound is None:
                return names, (line, "the command is looped into something other than a local name")
            return names | bound, None
        elif not isinstance(parent, _CARRIERS):
            return names, (line, f"the command reaches a {type(parent).__name__} node")
        node = parent


def _command_handoff(fn: ast.AST, plants: list[ast.AST], trusted: frozenset[str]) -> str | None:
    """Where a plant command in ``fn`` is first handed to something that might launch it.

    A command is a list or tuple holding "plant", or a local name bound from one. None when every
    appearance of every command ends in an inspection, in local names or in a command.
    """
    parents = {child: parent for parent in ast.walk(fn) for child in ast.iter_child_nodes(parent)}
    plant_ids = {id(p) for p in plants}
    names: set[str] = set()
    known = _known_lists(fn, parents, trusted)

    def is_list(n: ast.AST) -> bool:
        return _is_list_expr(n, known, trusted)

    # A (command, "redrabbit", "plant") marker tuple names its command. That command is followed
    # under its own name too, not only through the names the tuple is unpacked into.
    for n in ast.walk(fn):
        if not (isinstance(n, (ast.Tuple, ast.List)) and len(n.elts) == 3):
            continue
        head, module, sub = n.elts
        if not (
            isinstance(module, ast.Constant) and isinstance(module.value, str)
            and isinstance(sub, ast.Constant) and sub.value in ("plant", "drill")
        ):
            continue
        while isinstance(head, ast.Starred):
            head = head.value
        if isinstance(head, ast.Name):
            names.add(head.id)
        elif not isinstance(head, ast.Constant):
            plant_ids.add(id(head))
            names |= _copy_sources(head, trusted)

    # What a command was copied from, held in, unpacked from or looped out of, and what was copied
    # from it, is the same command. The whole flow relation is closed first, over assignments,
    # loops and comprehensions alone and in both directions, before any use is judged, so the
    # order of the lines does not matter. A later reassignment does not undo it: that over-reports,
    # which is the safe side. There is no depth or iteration cap. A name is added at most once and
    # a function has finitely many names, so the closure ends. Only copies, slices, aliases and
    # containers count. What a call is given is never a source.
    edges = _alias_edges(fn, trusted)

    def appearances() -> list[ast.AST]:
        return [
            n for n in ast.walk(fn)
            if id(n) in plant_ids or (isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in names)
        ]

    while True:
        before = len(names)
        for n in appearances():
            names |= _follow(n, parents, is_list, trusted)[0]
        grown = True
        while grown:
            grown = False
            for _line, targets, sources, _unreadable in edges:
                for here, there in ((sources, targets), (targets, sources)):
                    if here & names and not there <= names:
                        names |= there
                        grown = True
        if len(names) == before:
            break
    # Now every tracked appearance is judged once, against the closed set.
    handoffs: list[tuple[int, str]] = []
    for n in appearances():
        handoff = _follow(n, parents, is_list, trusted)[1]
        if handoff is not None:
            handoffs.append(handoff)
    for _line, targets, _sources, unreadable in edges:
        if targets & names:
            handoffs += [
                (at, f"the command is bound from a {form}, which the scan cannot follow")
                for at, form in unreadable
            ]
    for n in ast.walk(fn):
        if isinstance(n, (ast.Global, ast.Nonlocal)) and names & set(n.names):
            handoffs.append((n.lineno, f"the command is made {type(n).__name__.lower()}"))
    if not handoffs:
        return None
    line, what = min(handoffs)
    return f"line {line}: {what}"


def _plant_calls_not_using_a_standin(path: Path) -> list[str]:
    tree = _parse(path)
    source = _read(path)
    trusted = _trusted_builtins(tree)
    bad: list[str] = []
    for fn in _functions(tree):
        lists = [n for n in ast.walk(fn) if isinstance(n, (ast.List, ast.Tuple))]
        plants = [
            lst for lst in lists
            if any(isinstance(e, ast.Constant) and e.value == "plant" for e in lst.elts)
        ]
        if not plants:
            continue
        has_kiro_flag = False
        for lst in lists:
            elts = lst.elts
            for i, e in enumerate(elts):
                if not (isinstance(e, ast.Constant) and e.value == "--kiro-cli"):
                    continue
                has_kiro_flag = True
                if i == len(elts) - 1:
                    continue  # no value: nothing can start
                value = ast.get_source_segment(source, elts[i + 1]) or ""
                if not STANDIN_HINT.search(value):
                    bad.append(f"{path.name}:{fn.name}: --kiro-cli value {value!r}")
        # A function's source segment starts at "def"; its decorators can confirm credits too.
        fn_source = "\n".join(
            [ast.get_source_segment(source, d) or "" for d in fn.decorator_list]
            + [ast.get_source_segment(source, fn) or ""]
        )
        if not has_kiro_flag and "--confirm-credits" in fn_source:
            handoff = _command_handoff(fn, plants, trusted)
            if handoff is not None:
                bad.append(
                    f"{path.name}:{fn.name}: plant call confirms credits and names no --kiro-cli "
                    f"({handoff})"
                )
    return bad


def test_every_plant_call_in_the_tests_uses_a_stand_in():
    bad: list[str] = []
    for path in all_test_files():
        bad += _plant_calls_not_using_a_standin(path)
    assert not bad, bad


def _scan_source(text: str) -> list[str]:
    tmp = Path(tempfile.mkdtemp(prefix="rr-test-sep-"))
    try:
        p = tmp / "synthetic.py"
        p.write_text(text, encoding="utf-8", newline="\n")
        return _plant_calls_not_using_a_standin(p)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


CONFIRM_BUILD = (
    "def test_build():\n"
    "    argv = [exe, \"-m\", \"redrabbit\", \"plant\", \"--confirm-credits\"]\n"
    "    assert \"--kiro-cli\" not in argv\n"
)


def test_a_function_that_only_builds_a_plant_argument_list_is_not_flagged():
    assert _scan_source(CONFIRM_BUILD) == []
    assert _scan_source(
        "def test_build(plant_argv):\n"
        "    argv = plant_argv(r, s, o, confirm)\n"
        "    cases = (argv, \"redrabbit\", \"plant\")\n"
        "    flag = [\"--confirm-credits\"]\n"
        "    assert flag[0] in argv\n"
    ) == []


@pytest.mark.parametrize("launch", [
    "subprocess.run(argv)", "subprocess.Popen(argv)", "redrabbit_main(argv[3:])",
    "replay_module.main(argv)", "run_plant(argv)", "_run_child(argv)",
])
def test_a_launch_that_confirms_credits_without_a_kiro_cli_stand_in_is_flagged(launch):
    bad = _scan_source(CONFIRM_BUILD + f"    {launch}\n")
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0]


def test_a_launch_with_a_stand_in_kiro_cli_is_not_flagged():
    text = (
        "def test_run():\n"
        "    argv = [\"plant\", \"--confirm-credits\", \"--kiro-cli\", standin_path]\n"
        "    subprocess.run(argv)\n"
    )
    assert _scan_source(text) == []


def test_a_launch_with_a_real_kiro_cli_value_is_flagged_even_without_confirming():
    text = (
        "def test_run():\n"
        "    argv = [\"plant\", \"--kiro-cli\", \"kiro-cli\"]\n"
        "    subprocess.run(argv)\n"
    )
    bad = _scan_source(text)
    assert len(bad) == 1 and "--kiro-cli value" in bad[0]


# A scan that knew only launcher names let each of these through. Each source hands a
# credit-confirming plant command to something the scan cannot see into: an alias, an imported
# name, a helper, a method, a callable made at run time, a caller or a global. Each is flagged.
HANDED_ON = {
    "alias": (
        "def test_alias():\n"
        "    entry = redrabbit_main\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    entry(argv)\n"
    ),
    "imported-alias": (
        "from redrabbit.replay import main as entry\n\n\n"
        "def test_imported_alias():\n"
        '    entry(["plant", "--confirm-credits"])\n'
    ),
    "helper-parameter": (
        "def test_helper(plant_cli):\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    plant_cli(argv)\n"
    ),
    "helper-method": (
        "def test_method(world):\n"
        '    world.cli(["plant", "--confirm-credits"])\n'
    ),
    "getattr": (
        "def test_getattr(replay):\n"
        '    getattr(replay, "main")(["plant", "--confirm-credits"])\n'
    ),
    "partial": (
        "def test_partial():\n"
        '    go = functools.partial(redrabbit_main, ["plant", "--confirm-credits"])\n'
        "    go()\n"
    ),
    "dispatch-table": (
        "def test_dispatch():\n"
        '    table = {"go": redrabbit_main}\n'
        '    table["go"](["plant", "--confirm-credits"])\n'
    ),
    "loop-alias": (
        "def test_loop():\n"
        "    for entry in (redrabbit_main,):\n"
        '        entry(["plant", "--confirm-credits"])\n'
    ),
    "copy-to-alias": (
        "def test_copy():\n"
        "    entry = redrabbit_main\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    entry(list(argv))\n"
    ),
    "comprehension": (
        "def test_each():\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    [entry(a) for a in [argv]]\n"
    ),
    "lambda": (
        "def test_lambda():\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    go = lambda: entry(argv)\n"
        "    go()\n"
    ),
    "shadowed-builtin": (
        "from redrabbit.replay import main as len\n\n\n"
        "def test_shadowed():\n"
        '    len(["plant", "--confirm-credits"])\n'
    ),
    "returned-to-a-caller": (
        "def plant_command():\n"
        '    return ["plant", "--confirm-credits"]\n'
    ),
    "stored-on-an-object": (
        "def test_stored(world):\n"
        '    world.argv = ["plant", "--confirm-credits"]\n'
        "    world.go()\n"
    ),
    "made-global": (
        "def test_global():\n"
        "    global ARGV\n"
        '    ARGV = ["plant", "--confirm-credits"]\n'
    ),
    "default-argument": (
        'def test_default(argv=["plant", "--confirm-credits"]):\n'
        "    go(argv)\n"
    ),
    "parametrized": (
        '@pytest.mark.parametrize("argv", [["plant", "--confirm-credits"]])\n'
        "def test_param(argv):\n"
        "    go(argv)\n"
    ),
    # print starts nothing, but the scan cannot tell it from a launcher, so it is flagged too.
    "harmless-but-unknown": (
        "def test_print():\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    print(argv)\n"
    ),
}


@pytest.mark.parametrize("case", sorted(HANDED_ON))
def test_a_command_handed_to_an_alias_helper_or_caller_is_flagged(case):
    bad = _scan_source(HANDED_ON[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


# Building a command and looking at it starts nothing. These stay unflagged under the same rules
# as every other function: no function, helper or file is excused by its name.
BUILT_AND_INSPECTED = {
    "inspected-like-the-mcp-argument-list-property": (
        "def test_inspect(drill, plant, confirm):\n"
        '    for argv, module, sub in ((drill, "redrabbit", "drill"), (plant, "redrabbit", "plant")):\n'
        "        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)\n"
        '        assert argv[:4] == [exe, "-m", module, sub]\n'
        '        assert "--kiro-cli" not in argv\n'
        '    assert ("--confirm-credits" in plant) is confirm\n'
    ),
    # Built whole, copied and inspected. Nothing is added to it afterwards, item by item.
    "built-whole-and-copied": (
        "def test_build(per):\n"
        '    argv = [exe, "-m", "redrabbit", "plant", "--per-promise", str(per), "--confirm-credits"]\n'
        '    argv += ["--promise", "1.1"]\n'
        "    copy = list(argv)\n"
        '    assert copy == argv and len(argv) == 9, f"unexpected {argv}"\n'
        '    assert argv.count("--confirm-credits") == 1 and argv.index("plant") == 3\n'
    ),
}


@pytest.mark.parametrize("case", sorted(BUILT_AND_INSPECTED))
def test_building_and_inspecting_a_command_is_not_flagged(case):
    assert _scan_source(BUILT_AND_INSPECTED[case]) == []


# The scan models no heap. A command that is added to, or added into, another list could be
# launched through a name it never tracks, so every append, extend, insert and item write that
# touches a tracked name is refused, and building a list up in place is refused with them.
MUTATED_IN_PLACE = {
    "built-up-and-copied": (
        "def test_build(per):\n"
        '    argv = [exe, "-m", "redrabbit", "plant"]\n'
        '    argv += ["--per-promise", str(per)]\n'
        '    argv.append("--confirm-credits")\n'
        '    argv.extend(["--promise", "1.1"])\n'
        '    argv.insert(4, "--controls")\n'
        "    argv[0] = exe\n"
        "    copy = list(argv)\n"
        '    assert copy == argv and len(argv) == 10, f"unexpected {argv}"\n'
        '    assert argv.count("--confirm-credits") == 1 and argv.index("plant") == 3\n'
    ),
    "built-in-place": (
        "def test_known(exe):\n"
        '    argv = ["plant", "--confirm-credits"]\n    argv += ["x"]\n    argv.append("y")\n'
        '    argv.extend(["z"])\n    argv.insert(0, exe)\n    assert argv.index("y") == 4\n'
    ),
}
FORWARD_HEAD = (
    "def test_forward():\n"
    "    command = ['plant', '--confirm-credits']\n"
    "    forwarded = []\n"
)
FORWARDED = {
    "extend-then-launch": "    forwarded.extend(command)\n    redrabbit_main(forwarded)\n",
    "extend-alone": "    forwarded.extend(command)\n",
    "append-then-launch-item": "    forwarded.append(command)\n    launch(forwarded[0])\n",
    "insert-an-item": "    forwarded.insert(0, command[0])\n    launch(forwarded)\n",
    "append-an-item-then-launch-slice": "    forwarded.append(command[0])\n    redrabbit_main(forwarded[3:])\n",
    "extend-from-a-generator": "    forwarded.extend(c for c in command)\n    launch(forwarded)\n",
    "append-in-a-loop": "    for c in command:\n        forwarded.append(c)\n    launch(forwarded)\n",
    "descriptor-extend": "    list.extend(forwarded, command)\n    redrabbit_main(forwarded)\n",
    "descriptor-append": "    list.append(forwarded, command)\n    redrabbit_main(forwarded)\n",
    "descriptor-insert": "    list.insert(forwarded, 0, command)\n    redrabbit_main(forwarded)\n",
    "descriptor-receiver": '    list.append(command, "x")\n',
    "receiver-append": '    command.append("x")\n',
    "receiver-extend": '    command.extend(["x"])\n',
    "receiver-insert": '    command.insert(0, "x")\n',
    "item-store": '    command[0] = "x"\n',
    "item-delete": "    del command[0]\n",
    "slice-store": '    command[:] = ["x"]\n',
    "augmented-item": '    command[0] += "x"\n',
    "add-then-launch": "    forwarded += command\n    launch(forwarded)\n",
}


@pytest.mark.parametrize("case", sorted(MUTATED_IN_PLACE))
def test_a_command_built_up_in_place_is_refused(case):
    bad = _scan_source(MUTATED_IN_PLACE[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


@pytest.mark.parametrize("case", sorted(FORWARDED))
def test_a_command_added_into_another_list_or_changed_in_place_is_refused(case):
    bad = _scan_source(FORWARD_HEAD + FORWARDED[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


# A command variable named in a (command, "redrabbit", "plant") marker tuple is a plant command
# on its own, not only through the loop names that tuple is unpacked into. These sources are
# only parsed. No launcher named here is ever called.
MARKER_HEAD = (
    "def test_marker(spec, confirm):\n"
    '    plant = plant_argv(spec, confirm)\n'
    '    drill = drill_argv(spec)\n'
    '    for argv, module, sub in ((drill, "redrabbit", "drill"), (plant, "redrabbit", "plant")):\n'
    "        assert argv[:4] == [exe, \"-m\", module, sub]\n"
    '    assert plant[list.index(plant, "--spec") + 1] == spec\n'
    '    assert ("--confirm-credits" in plant) is confirm\n'
)

MARKER_HANDED_ON = {
    "launch-original-name": "    launch(plant)\n",
    "launch-original-drill-name": "    launch(drill)\n",
    "main-slice": "    redrabbit_main(plant[3:])\n",
    "alias": "    again = plant\n    launch(again)\n",
    "slice-alias": "    tail = plant[3:]\n    launch(tail)\n",
    "keyword": "    launch(argv=plant)\n",
    "starred": "    launch(*plant)\n",
    "packed": "    launch((plant, 1))\n",
    "inside-assert": "    assert launch(plant) == 0\n",
    "descriptor-loop-consumer": (
        '    for argv, module, sub in ((plant, "redrabbit", "plant"),):\n'
        "        launch(argv)\n"
    ),
    "loop-over-original": "    for part in plant:\n        launch(part)\n",
    "hidden-helper": "    helper(plant)\n",
    "receiver-is-not-the-command": "    handler.index(plant)\n",
}


@pytest.mark.parametrize("case", sorted(MARKER_HANDED_ON))
def test_a_marker_tuple_command_handed_on_by_its_original_name_is_flagged(case):
    bad = _scan_source(MARKER_HEAD + MARKER_HANDED_ON[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


def test_a_marker_tuple_command_that_is_only_inspected_is_not_flagged():
    assert _scan_source(MARKER_HEAD) == []
    assert _scan_source(
        MARKER_HEAD
        + "    assert [plant[i + 1] for i, a in enumerate(plant) if a == \"--promise\"] == []\n"
        + "    assert drill[list.index(drill, \"--gates\") + 1 :] == []\n"
    ) == []


def test_the_helper_that_hides_a_launch_is_flagged_without_running_it():
    text = (
        "def helper(command):\n"
        "    subprocess.run(command)\n\n\n"
        + MARKER_HEAD
        + "    helper(plant)\n"
    )
    bad = _scan_source(text)
    assert len(bad) == 1 and "helper()" in bad[0], bad


MCP_PROPERTIES = TESTS / "test_mcp_properties.py"
MCP_PROPERTY = "test_child_commands_are_argument_lists"
MCP_LAST_ASSERT = (
    '    assert plant[cursor:] == (\n'
    '        (["--controls"] if controls else []) + (["--confirm-credits"] if confirm else [])\n'
    '    )\n'
)
MCP_BUILD = "    plant = plant_argv(repo, spec, out, per_promise, promise, controls, confirm)\n"


def _mcp_property_source() -> str:
    text = _read(MCP_PROPERTIES)
    assert text.count(MCP_LAST_ASSERT) == 1
    return text


def test_the_actual_mcp_argument_list_property_is_not_flagged():
    assert [b for b in _scan_source(_mcp_property_source()) if MCP_PROPERTY in b] == []


def test_the_property_reads_flag_values_by_position_not_through_a_helper():
    text = _mcp_property_source()
    assert "_p11_flag_value" not in text
    assert "assert drill[4:12] == [" in text
    assert 'assert guard[4:8] == ["--project", project, "--out", out]' in text
    assert 'assert plant[4:10] == ["--repo", repo, "--spec", spec, "--out", out]' in text
    assert "cursor = 12" in text and "assert cursor == len(drill)" in text
    assert "cursor = 8" in text and "assert cursor == len(guard)" in text
    assert "cursor = 10" in text and MCP_LAST_ASSERT in text
    # The property reads positions directly instead of searching arbitrary argument values.
    tree = ast.parse(text)
    prop = next(f for f in _functions(tree) if f.name == MCP_PROPERTY)
    instance_calls = [
        ast.unparse(n.func) for n in ast.walk(prop)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and n.func.attr in COMMAND_METHODS | COPYING_METHODS
    ]
    assert instance_calls == []


@pytest.mark.parametrize("launch", [
    "redrabbit_main(plant[3:])", "redrabbit_main(drill[3:])", "launch(plant)", "launch(argv=plant)",
])
def test_the_actual_mcp_argument_list_property_with_a_launch_appended_is_flagged(launch):
    text = _mcp_property_source().replace(MCP_LAST_ASSERT, MCP_LAST_ASSERT + f"    {launch}\n")
    bad = [b for b in _scan_source(text) if MCP_PROPERTY in b]
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


# A marker tuple proves only that a name is a command. It does not prove what the name is, so an
# alias source, a copy source and a builtin descriptor each need their own evidence. These
# sources are only parsed. Nothing named in them is ever called.
ALIAS_MARKER = (
    '    for argv, module, sub in ((plant, "redrabbit", "plant"),):\n'
    "        assert argv[:4] == [exe, \"-m\", module, sub]\n"
    '    assert ("--confirm-credits" in plant) is confirm\n'
)
ALIAS_DEF = "def test_alias(spec, confirm, flag, other):\n"
ALIAS_BUILD = "    original = plant_argv(spec, confirm)\n"
# case -> (lines before the marker, lines between the marker and the launch, names a launch hands on)
ALIAS_ORIGINS = {
    "before-marker": (ALIAS_BUILD + "    plant = original\n", "", ("original", "plant")),
    "after-marker": (ALIAS_BUILD, "    plant = original\n", ("original",)),
    "two-hops": (
        "    a = plant_argv(spec, confirm)\n    b = a\n    plant = b\n", "", ("a", "b"),
    ),
    "three-hops-in-reverse-order": (
        "    plant = c\n    c = b\n    b = a\n    a = plant_argv(spec, confirm)\n", "", ("a", "b", "c"),
    ),
    "hops-split-around-the-marker": (
        "    b = a\n    plant = b\n", "    a = plant_argv(spec, confirm)\n    b = a\n", ("a",),
    ),
    "full-slice": (ALIAS_BUILD + "    plant = original[:]\n", "", ("original",)),
    "tail-slice": (ALIAS_BUILD + "    plant = original[3:]\n", "", ("original",)),
    "list-copy": (ALIAS_BUILD + "    plant = list(original)\n", "", ("original",)),
    "tuple-copy": (ALIAS_BUILD + "    plant = tuple(original)\n", "", ("original",)),
    "method-copy": (ALIAS_BUILD + "    plant = original.copy()\n", "", ("original",)),
    "copy-of-slice": (ALIAS_BUILD + "    plant = list(original[1:])\n", "", ("original",)),
    "concatenation": (ALIAS_BUILD + "    plant = original + [\"x\"]\n", "", ("original",)),
    "conditional": (ALIAS_BUILD + "    plant = original if flag else other\n", "", ("original", "other")),
    "or": (ALIAS_BUILD + "    plant = original or other\n", "", ("original", "other")),
    "chained-assignment": (ALIAS_BUILD + "    plant = twin = original\n", "", ("original",)),
    "annotated": (ALIAS_BUILD + "    plant: list = original\n", "", ("original",)),
    "walrus": (ALIAS_BUILD + "    (plant := original)\n", "", ("original",)),
    "paired-unpacking": (ALIAS_BUILD + "    plant, extra = original, 1\n", "", ("original",)),
    "reassigned-later": (
        ALIAS_BUILD + "    plant = original\n    original = other_builder(spec)\n", "", ("original",),
    ),
    "reassigned-earlier": (
        "    original = other_builder(spec)\n" + ALIAS_BUILD + "    plant = original\n", "", ("original",),
    ),
}
ALIAS_LAUNCHES = ("launch({0})", "redrabbit_main({0}[3:])", "launch(argv={0})", "launch(*{0})")


def _alias_source(case: str, name: str, launch: str) -> str:
    before, between, _names = ALIAS_ORIGINS[case]
    return ALIAS_DEF + before + ALIAS_MARKER + between + "    " + launch.format(name) + "\n"


ALIAS_CASES = [
    (case, name, launch)
    for case in sorted(ALIAS_ORIGINS)
    for name in ALIAS_ORIGINS[case][2]
    for launch in ALIAS_LAUNCHES
]


@pytest.mark.parametrize("case,name,launch", ALIAS_CASES)
def test_a_command_handed_on_by_the_source_it_was_copied_from_is_flagged(case, name, launch):
    bad = _scan_source(_alias_source(case, name, launch))
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


# `.copy()` on a builder return is an instance method on a receiver nothing proves is a list, so
# that one origin is flagged even when nothing else happens to the copy.
@pytest.mark.parametrize("case", sorted(set(ALIAS_ORIGINS) - {"method-copy"}))
def test_an_alias_source_that_is_only_inspected_is_not_flagged(case):
    text = _alias_source(case, "original", "assert len(original) > 0")
    assert _scan_source(text) == [], text


@pytest.mark.parametrize("launch", ["launch(spec)", "launch(confirm)", "launch(argv=spec)", "helper(spec, confirm)"])
def test_an_argument_of_the_builder_is_not_a_command_alias(launch):
    # Only copies and aliases of a command are commands. What a builder was given is not.
    text = ALIAS_DEF + ALIAS_BUILD + "    plant = original\n" + ALIAS_MARKER + f"    {launch}\n"
    assert _scan_source(text) == [], text
    text = ALIAS_DEF + "    plant = plant_argv(spec, confirm)\n" + ALIAS_MARKER + f"    {launch}\n"
    assert _scan_source(text) == [], text


def test_a_value_the_command_was_not_copied_from_is_not_a_command():
    text = (
        ALIAS_DEF + ALIAS_BUILD + "    plant = original\n" + ALIAS_MARKER
        + "    unrelated = other_builder(spec)\n    launch(unrelated)\n    launch(other)\n"
    )
    assert _scan_source(text) == [], text


def test_the_actual_mcp_argument_list_property_with_an_alias_of_the_builder_return_is_flagged():
    # The reviewer's first reproduction: the builder return is renamed, the old name is kept as
    # an alias, and the launch uses the renamed source.
    text = _mcp_property_source()
    assert text.count(MCP_BUILD) == 1
    text = text.replace(MCP_BUILD, MCP_BUILD.replace("plant =", "original =") + "    plant = original\n")
    for launch in ("redrabbit_main(original[3:])", "launch(original)", "launch(argv=original)"):
        bad = [b for b in _scan_source(text.replace(MCP_LAST_ASSERT, MCP_LAST_ASSERT + f"    {launch}\n"))
               if MCP_PROPERTY in b]
        assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], (launch, bad)
    assert [b for b in _scan_source(text) if MCP_PROPERTY in b] == []


# A command is also reached through anything that holds it or hands it on without changing it: a
# literal list, tuple, set or dict, an item or slice of one, an unpacking, a loop or comprehension,
# an augmented assignment. Each source below is only parsed. Nothing in it is ever called. The
# body binds `plant` (the marker tuple's name) from `original`, the builder return, through the
# names listed. Launching any of those names launches the command.
FLOW_ORIGINS = {
    "list-index": ("    box = [original]\n    plant = box[0]\n", ("original", "box")),
    "negative-index": ("    box = [original]\n    plant = box[-1]\n", ("original", "box")),
    "tuple-index": ("    box = (original, 1)\n    plant = box[0]\n", ("original", "box")),
    "nested-index": ("    box = [[original]]\n    plant = box[0][0]\n", ("original", "box")),
    "dict-value": ('    box = {"k": original}\n    plant = box["k"]\n', ("original", "box")),
    "dict-key": ("    box = {original: 1}\n    plant = list(box)[0]\n", ("original", "box")),
    "set-loop": ("    for plant in {original}:\n        pass\n", ("original",)),
    "list-loop": ("    for plant in [original]:\n        pass\n", ("original",)),
    "named-loop": ("    box = [original]\n    for plant in box:\n        pass\n", ("original", "box")),
    "enumerate-loop": ("    for _, plant in enumerate([original]):\n        pass\n", ("original",)),
    "zip-loop": ("    for plant, _ in zip([original], [1]):\n        pass\n", ("original",)),
    "tuple-unpack": ("    box = [original]\n    plant, = box\n", ("original", "box")),
    "list-target-unpack": ("    box = (original,)\n    [plant] = box\n", ("original", "box")),
    "star-unpack": ("    box = [original]\n    first, *plant = box\n", ("original", "box")),
    "nested-unpack": ("    box = [[original]]\n    (plant,), = box\n", ("original", "box")),
    "starred-literal": ("    box = [*original]\n    plant = box\n", ("original", "box")),
    "comprehension": (
        "    box = [original]\n    plant = [part for part in box]\n", ("original", "box"),
    ),
    "augmented-target": ("    plant = []\n    plant += original\n", ("original",)),
    "augmented-container": (
        "    box = []\n    box += [original]\n    plant = box[0]\n", ("original", "box"),
    ),
    "walrus-index": ("    box = [original]\n    (plant := box[0])\n", ("original", "box")),
    "mixed-chain": (
        '    box = {"k": [original]}\n    first = box["k"]\n    for second in first:\n        pass\n'
        "    plant, extra = second, 1\n",
        ("original", "box", "first", "second"),
    ),
    "mixed-chain-in-reverse": (
        "    plant, extra = second, 1\n    for second in first:\n        pass\n"
        '    first = box["k"]\n    box = {"k": [original]}\n',
        ("original", "box", "first", "second"),
    ),
    "popped": ("    box = [original]\n    plant = box.pop()\n", ("original", "box")),
    "got": ('    box = {"k": original}\n    plant = box.get("k")\n', ("original", "box")),
}
# These read through a method call on the container. Looking at the command is fine, but the
# scan refuses the method call itself, so they are left out of the "only inspected" checks.
FLOW_METHOD_READS = {"popped", "got"}
FLOW_PURE = sorted(set(FLOW_ORIGINS) - FLOW_METHOD_READS)
FLOW_LAUNCHES = ("launch({0})", "redrabbit_main({0}[3:])")
FLOW_CASES = [
    (case, name, launch)
    for case in sorted(FLOW_ORIGINS)
    for name in FLOW_ORIGINS[case][1]
    for launch in FLOW_LAUNCHES
]


def _flow_source(case: str, tail: str) -> str:
    return ALIAS_DEF + ALIAS_BUILD + FLOW_ORIGINS[case][0] + ALIAS_MARKER + "    " + tail + "\n"


@pytest.mark.parametrize("case,name,launch", FLOW_CASES)
def test_a_command_handed_on_by_a_name_it_flowed_through_a_container_or_loop_is_flagged(case, name, launch):
    bad = _scan_source(_flow_source(case, launch.format(name)))
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


@pytest.mark.parametrize("case", FLOW_PURE)
def test_a_command_that_flowed_through_a_container_or_loop_and_is_only_inspected_is_not_flagged(case):
    for name in FLOW_ORIGINS[case][1]:
        text = _flow_source(case, f"assert len({name}) > 0 and isinstance({name}, (list, tuple, dict, set))")
        assert _scan_source(text) == [], text


@pytest.mark.parametrize("case", sorted(FLOW_ORIGINS))
@pytest.mark.parametrize("launch", [
    "launch(spec)", "launch(confirm)", "launch(argv=spec)", "helper(spec, confirm)",
    "launch(unrelated)", "launch(other)",
])
def test_a_builder_input_or_an_unrelated_output_is_not_a_command_whatever_the_flow(case, launch):
    text = _flow_source(case, "unrelated = other_builder(spec)\n    " + launch)
    if case in FLOW_METHOD_READS:
        text = text.replace("box.pop()", "box[0]").replace('box.get("k")', 'box["k"]')
    assert _scan_source(text) == [], text


@pytest.mark.parametrize("case", sorted(FLOW_ORIGINS))
@pytest.mark.parametrize("launch", ["redrabbit_main(original[3:])", "launch(argv=original)"])
def test_the_actual_mcp_argument_list_property_with_a_flow_of_the_builder_return_is_flagged(case, launch):
    text = _mcp_property_source()
    assert text.count(MCP_BUILD) == 1
    text = text.replace(MCP_BUILD, MCP_BUILD.replace("plant =", "original =") + FLOW_ORIGINS[case][0])
    bad = [b for b in _scan_source(text.replace(MCP_LAST_ASSERT, MCP_LAST_ASSERT + f"    {launch}\n"))
           if MCP_PROPERTY in b]
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], (case, launch, bad)


@pytest.mark.parametrize("case", FLOW_PURE)
def test_the_actual_mcp_argument_list_property_with_a_flow_that_is_never_launched_is_not_flagged(case):
    text = _mcp_property_source()
    text = text.replace(MCP_BUILD, MCP_BUILD.replace("plant =", "original =") + FLOW_ORIGINS[case][0])
    assert [b for b in _scan_source(text) if MCP_PROPERTY in b] == []


# A name filled in after the command is read from it, in place, is the same command. The scan
# refuses the write because it has no heap model to say which name holds what.
BACKFILL = {
    "append": "    box = []\n    box.append(original)\n    plant = box[0]\n",
    "insert": "    box = []\n    box.insert(0, original)\n    plant = box[0]\n",
    "extend": "    box = []\n    box.extend([original])\n    plant = box[0]\n",
    "item-store": "    box = [None]\n    box[0] = original\n    plant = box[0]\n",
    "key-store": '    box = {}\n    box["k"] = original\n    plant = box["k"]\n',
    "slice-store": "    box = [None]\n    box[:] = [original]\n    plant = box[0]\n",
    "item-delete": "    box = [original]\n    del box[0]\n    plant = box[0]\n",
    "through-an-alias": "    box = [None]\n    same = box\n    same[0] = original\n    plant = box[0]\n",
}


@pytest.mark.parametrize("case", sorted(BACKFILL))
@pytest.mark.parametrize("launch", ["pass", "launch(original)", "redrabbit_main(original[3:])"])
def test_a_container_filled_in_place_after_the_command_is_read_from_it_is_refused(case, launch):
    text = ALIAS_DEF + ALIAS_BUILD + BACKFILL[case] + ALIAS_MARKER + f"    {launch}\n"
    bad = _scan_source(text)
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


def test_the_actual_mcp_argument_list_property_with_a_container_filled_in_place_is_refused():
    base = _mcp_property_source()
    for body in BACKFILL.values():
        text = base.replace(MCP_BUILD, MCP_BUILD.replace("plant =", "original =") + body)
        bad = [b for b in _scan_source(text) if MCP_PROPERTY in b]
        assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], (body, bad)


# A binding the scan cannot read the origin of is refused, not taken for a copy. A call is
# different: what a builder or helper returns is the producer boundary, and what it was given is
# not a command. No function is excused by its name.
UNSUPPORTED_ORIGINS = {
    "attribute": ("def", "    plant = world.argv\n"),
    "attribute-in-a-conditional": ("def", "    plant = original if flag else world.argv\n"),
    "attribute-in-a-container": ("def", "    plant = [world.argv][0]\n"),
    "lambda": ("def", "    plant = lambda: other\n"),
    "lambda-called-on-the-spot": ("def", "    plant = (lambda: original)()\n"),
    "yield": ("def", "    plant = (yield)\n"),
    "await": ("async def", "    plant = await other\n"),
}


@pytest.mark.parametrize("case", sorted(UNSUPPORTED_ORIGINS))
def test_a_binding_the_scan_cannot_read_the_origin_of_is_refused(case):
    keyword, body = UNSUPPORTED_ORIGINS[case]
    text = (ALIAS_DEF.replace("def", keyword, 1) + ALIAS_BUILD + body + ALIAS_MARKER)
    bad = _scan_source(text)
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


def test_a_name_bound_from_a_call_is_the_producer_boundary_not_a_refusal():
    text = ALIAS_DEF + "    plant = plant_argv(spec, confirm)\n    copy = clone(original)\n" + ALIAS_MARKER
    assert _scan_source(text) == [], text


# The closure has no depth or iteration cap and ends because the set of names in a function is
# finite. A long chain written in reverse order, with containers and a cycle in it, still ends
# at the builder return.
def test_a_long_chain_of_containers_in_reverse_order_and_a_cycle_reaches_the_builder_return():
    n = 150
    lines = ["    plant = c0\n"]
    lines += [f"    c{i} = [c{i + 1}]\n" for i in range(n)]
    lines += [f"    c{n} = plant_argv(spec, confirm)\n", "    a = b\n", "    b = a\n", "    a = c0\n"]
    head = ALIAS_DEF + "".join(lines) + ALIAS_MARKER
    for name in (f"c{n}", f"c{n // 2}", "a", "b"):
        bad = _scan_source(head + f"    launch({name})\n")
        assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], (name, bad)
    assert _scan_source(head + f"    assert len(c{n}) > 0\n") == []
    assert _scan_source(head + "    launch(spec)\n") == []


# The reviewer's second reproduction, complete. The marker tuple names `handler`, but a class
# attribute makes `handler.index` the launcher. Instance methods prove nothing about the receiver.
TRACKED_RECEIVER_LAUNCH = (
    "class Launcher:\n"
    "    index = staticmethod(redrabbit_main)\n\n\n"
    "def test_launch():\n"
    "    command = ['plant', '--confirm-credits']\n"
    "    handler = Launcher()\n"
    "    cases = (handler, 'redrabbit', 'plant')\n"
    "    handler.index(command)\n"
)


def test_a_tracked_receiver_that_is_a_class_with_a_launcher_attribute_is_flagged():
    bad = _scan_source(TRACKED_RECEIVER_LAUNCH)
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad
    assert "index" in bad[0]


TRACKED_HEAD = (
    "def test_tracked(make_handler):\n"
    '    command = ["plant", "--confirm-credits"]\n'
    "    handler = make_handler()\n"
    '    cases = (handler, "redrabbit", "plant")\n'
)
TRACKED_UNKNOWN = {
    "receiver-index": '    handler.index("x")\n',
    "receiver-count": '    handler.count("x")\n',
    "receiver-append": '    handler.append("x")\n',
    "receiver-extend": '    handler.extend(["x"])\n',
    "receiver-insert": '    handler.insert(0, "x")\n',
    "receiver-copy": "    again = handler.copy()\n",
    "receiver-in-an-assert": '    assert handler.index("x") == 0\n',
    "argument-index": "    handler.index(command)\n",
    "argument-count": "    handler.count(command)\n",
    "argument-append": "    handler.append(command)\n",
    "argument-extend": "    handler.extend(command)\n",
    "argument-insert": "    handler.insert(0, command)\n",
    "argument-in-an-assert": "    assert handler.index(command) == 0\n",
    "argument-after-a-copy": "    handler.index(list(command))\n",
    "argument-after-a-slice": "    handler.count(command[1:])\n",
    "argument-through-an-alias": "    again = command\n    handler.index(again)\n",
}


@pytest.mark.parametrize("case", sorted(TRACKED_UNKNOWN))
def test_an_instance_method_on_a_receiver_with_no_list_provenance_is_flagged(case):
    bad = _scan_source(TRACKED_HEAD + TRACKED_UNKNOWN[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


def test_a_parameter_is_not_a_list_just_because_a_marker_tuple_names_it():
    text = (
        "def test_param(handler):\n"
        '    command = ["plant", "--confirm-credits"]\n'
        '    cases = (handler, "redrabbit", "plant")\n'
        "    handler.index(command)\n"
    )
    bad = _scan_source(text)
    assert len(bad) == 1 and "index()" in bad[0], bad
    bad = _scan_source(text.replace("handler.index(command)", 'handler.index("x")'))
    assert len(bad) == 1 and ".index() is called on the command" in bad[0], bad


# A name that is a list for certain inspects a command with instance methods. A name with any
# binding the scan cannot read as a list does not.
KNOWN_LISTS = {
    "literal": (
        '    argv = ["plant", "--confirm-credits"]\n'
        '    assert argv.index("plant") == 0 and argv.count("plant") == 1\n'
    ),
    "literal-in-place": '    assert ["plant", "--confirm-credits"].index("plant") == 0\n',
    "alias-chain": (
        '    argv = ["plant", "--confirm-credits"]\n    same = argv\n    again = same[:]\n'
        '    assert again.index("plant") == 0\n'
    ),
    "copies": (
        '    argv = ["plant", "--confirm-credits"]\n    a = list(argv)\n    b = tuple(a)\n    c = argv.copy()\n'
        '    assert a.count("plant") + b.index("plant") + c.count("plant") == 2\n'
    ),
    "concatenated": (
        '    argv = [exe, "-m"] + ["plant", "--confirm-credits"]\n'
        '    assert argv.index("plant") == 2\n'
    ),
    "augmented": (
        '    argv = ["plant", "--confirm-credits"]\n    argv += ["x"]\n    assert argv.index("x") == 2\n'
    ),
    "searched-in-another-list": (
        '    argv = ["plant", "--confirm-credits"]\n    names = ["a", "plant"]\n'
        "    assert names.index(argv[0]) == 1\n"
    ),
    "builtin-descriptor": (
        '    argv = ["plant", "--confirm-credits"]\n'
        '    assert list.index(argv, "plant") == 0 and list.count(argv, "plant") == 1\n'
    ),
}
UNPROVEN_LISTS = {
    "rebound-by-a-call": (
        '    argv = ["plant", "--confirm-credits"]\n    argv = build()\n    argv.index("plant")\n'
    ),
    "rebound-by-a-loop": (
        '    argv = ["plant", "--confirm-credits"]\n    for argv in options:\n        pass\n'
        '    argv.index("plant")\n'
    ),
    "rebound-by-unpacking": (
        '    argv = ["plant", "--confirm-credits"]\n    argv, rest = build()\n    argv.index("plant")\n'
    ),
    "rebound-by-walrus": (
        '    argv = ["plant", "--confirm-credits"]\n    (argv := build())\n    argv.index("plant")\n'
    ),
    "rebound-by-with": (
        '    argv = ["plant", "--confirm-credits"]\n    with build() as argv:\n        pass\n'
        '    argv.index("plant")\n'
    ),
    "alias-of-an-unknown-name": (
        '    argv = ["plant", "--confirm-credits"]\n    other = build()\n    same = argv if flag else other\n'
        '    same.index("plant")\n'
    ),
    "searched-in-an-unknown-object": (
        '    argv = ["plant", "--confirm-credits"]\n    names = build()\n    names.index(argv)\n'
    ),
    "copy-by-a-call-of-an-unknown-name": (
        '    argv = ["plant", "--confirm-credits"]\n    same = clone(argv)\n    same.index("plant")\n'
    ),
    "made-nonlocal": (
        '    argv = ["plant", "--confirm-credits"]\n    nonlocal argv\n    argv.index("plant")\n'
    ),
}


@pytest.mark.parametrize("case", sorted(KNOWN_LISTS))
def test_a_command_inspected_by_a_name_that_is_certainly_a_list_is_not_flagged(case):
    assert _scan_source("def test_known(exe):\n" + KNOWN_LISTS[case]) == []


@pytest.mark.parametrize("case", sorted(UNPROVEN_LISTS))
def test_a_command_inspected_by_a_name_that_may_not_be_a_list_is_flagged(case):
    bad = _scan_source("def test_unproven(exe, flag, options):\n" + UNPROVEN_LISTS[case])
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad


def test_a_parameter_or_default_named_like_a_known_list_is_not_known():
    text = (
        "def test_param(argv):\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        '    argv.index("plant")\n'
    )
    assert len(_scan_source(text)) == 1


# `list` is Python's own only while the module leaves it alone. Each source rebinds it, so the
# descriptor form and the copies made through it are no longer certified.
LIST_SHADOWS = {
    "import-alias": ("from launchers import go as list\n\n\n", MARKER_HEAD),
    "module-assignment": ("list = Launcher\n\n\n", MARKER_HEAD),
    "def": ("def list(*args):\n    return args\n\n\n", MARKER_HEAD),
    "class": ("class list:\n    index = staticmethod(redrabbit_main)\n\n\n", MARKER_HEAD),
    "builtins-module": ("import builtins\n\nbuiltins.list = Launcher\n\n\n", MARKER_HEAD),
    "star-import": ("from launchers import *\n\n\n", MARKER_HEAD),
    "parameter": ("", MARKER_HEAD.replace("def test_marker(spec, confirm):", "def test_marker(spec, confirm, list):")),
    "local-assignment": ("", MARKER_HEAD + "    list = Launcher\n"),
}


@pytest.mark.parametrize("case", sorted(LIST_SHADOWS))
def test_a_shadowed_list_descriptor_is_flagged(case):
    prefix, body = LIST_SHADOWS[case]
    bad = _scan_source(prefix + body)
    assert len(bad) == 1 and "confirms credits and names no --kiro-cli" in bad[0], bad
    assert "list." in bad[0], bad


def test_a_copy_made_through_a_shadowed_list_is_not_a_known_list():
    text = (
        "from launchers import go as list\n\n\n"
        "def test_copy():\n"
        '    argv = ["plant", "--confirm-credits"]\n'
        "    same = list(argv)\n"
        '    same.index("plant")\n'
    )
    assert len(_scan_source(text)) == 1


@pytest.mark.parametrize("descriptor", ["tuple.index", "str.index", "dict.get", "list.pop", "builtins.list.index"])
def test_only_the_list_descriptors_certify_a_command_inspection(descriptor):
    text = MARKER_HEAD.replace('list.index(plant, "--spec")', "0") + f"    {descriptor}(plant, \"x\")\n"
    bad = _scan_source(text)
    assert len(bad) == 1 and f"{descriptor}()" in bad[0], bad


# ----------------------------------------------------------------- source scan


def _open_without_encoding(path: Path) -> list[str]:
    bad = []
    for node in ast.walk(_parse(path)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_open = (isinstance(func, ast.Name) and func.id == "open") or (
            isinstance(func, ast.Attribute) and func.attr == "open"
        )
        if not is_open:
            continue
        if isinstance(func, ast.Attribute) and _name(func.value) in {"tarfile", "zipfile", "webbrowser", "io"}:
            continue  # archive and byte-stream openers take no text encoding
        if any(k.arg == "encoding" for k in node.keywords):
            continue
        mode = None
        if isinstance(func, ast.Name) and len(node.args) >= 2:
            mode = node.args[1]
        elif isinstance(func, ast.Attribute) and node.args:
            mode = node.args[0]
        for k in node.keywords:
            if k.arg == "mode":
                mode = k.value
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and "b" in mode.value:
            continue  # binary mode takes no encoding
        bad.append(f"{path.name}:{node.lineno}")
    return bad


def _shell_true(path: Path) -> list[str]:
    return [
        f"{path.name}:{n.value.lineno}"
        for n in ast.walk(_parse(path))
        if isinstance(n, ast.keyword) and n.arg == "shell"
        and isinstance(n.value, ast.Constant) and n.value.value is True
    ]


def _trust_all_tools(path: Path) -> list[str]:
    tree = _parse(path)
    compared = {
        id(n.left) for n in ast.walk(tree) if isinstance(n, ast.Compare)
    } | {
        id(c) for n in ast.walk(tree) if isinstance(n, ast.Compare) for c in n.comparators
    }
    docstrings = {
        id(n.value) for n in ast.walk(tree)
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
    }
    bad = []
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Constant) and isinstance(n.value, str)
            and ("--trust-" + "all-tools") in n.value
            and id(n) not in compared and id(n) not in docstrings
        ):
            bad.append(f"{path.name}:{n.lineno}")
    return bad


def _imports_from_apps(path: Path) -> list[str]:
    bad = []
    for n in ast.walk(_parse(path)):
        if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "apps":
            bad.append(f"{path.name}:{n.lineno}")
        if isinstance(n, ast.Import) and any(a.name.split(".")[0] == "apps" for a in n.names):
            bad.append(f"{path.name}:{n.lineno}")
    return bad


def _settings_text(fn: ast.AST, source: str, module: ast.Module) -> str:
    text = []
    for dec in getattr(fn, "decorator_list", []):
        seg = ast.get_source_segment(source, dec) or ""
        text.append(seg)
        if isinstance(dec, ast.Name):  # a shared settings object defined at module level
            for stmt in module.body:
                if isinstance(stmt, ast.Assign) and any(_name(t) == dec.id for t in stmt.targets):
                    text.append(ast.get_source_segment(source, stmt.value) or "")
    return "\n".join(text)


def _slow_hypothesis_tests_without_ten(path: Path) -> list[str]:
    source = _read(path)
    module = ast.parse(source)
    bad = []
    for fn in _functions(module):
        decorators = " ".join(ast.get_source_segment(source, d) or "" for d in fn.decorator_list)
        if "given" not in decorators:
            continue
        body = ast.get_source_segment(source, fn) or ""
        args = {a.arg for a in fn.args.args}
        uses_repo = bool(GIT_OR_PYTEST.search(body)) or bool(args & {"repo", "world"})
        if not uses_repo:
            continue
        if not re.search(r"max_examples\s*=\s*10\b", _settings_text(fn, source, module)):
            bad.append(f"{path.name}:{fn.name}")
    return bad


def test_planter_source_and_new_tests_have_planned_files():
    assert len(planter_files()) >= 10
    assert HERE in new_test_files()


@pytest.mark.parametrize("path", scanned_sources(), ids=lambda p: p.name)
def test_source_rules(path: Path):
    assert not _open_without_encoding(path), "open() without encoding="
    assert not _shell_true(path), "shell=True"
    assert not _trust_all_tools(path), "trust-all-tools flag"
    assert not _imports_from_apps(path), "import from apps"


@pytest.mark.parametrize("path", new_test_files(), ids=lambda p: p.name)
def test_hypothesis_tests_that_call_git_or_pytest_use_ten_examples(path: Path):
    assert not _slow_hypothesis_tests_without_ten(path)


def test_the_scans_see_a_planted_violation():
    # The scans must fail on a bad source, not pass on everything.
    trust = "--trust-" + "all-tools"
    text = f"open('x')\nsubprocess.run(a, shell=True)\nrun(['{trust}'])\nfrom apps.line import x\n"
    tmp = Path(__import__("tempfile").mkdtemp(prefix="rr-test-sep-"))
    try:
        p = tmp / "bad.py"
        p.write_text(text, encoding="utf-8")
        assert _open_without_encoding(p) and _shell_true(p) and _trust_all_tools(p) and _imports_from_apps(p)
        q = tmp / "slow.py"
        q.write_text(
            "from hypothesis import given, settings\n\n\n@settings(max_examples=100, deadline=None)\n"
            "@given(x)\ndef test_a(x):\n    git(repo, 'status')\n",
            encoding="utf-8",
        )
        assert _slow_hypothesis_tests_without_ten(q)
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------- unchanged Engine files


def test_unchanged_list_matches_the_design():
    if not DESIGN.is_file():
        pytest.skip("design.md is not in this checkout")
    lines = [ln for ln in _read(DESIGN).splitlines() if "are not edited" in ln and "`gate.py`" in ln]
    assert lines, "the design's unchanged list was not found"
    for name in UNCHANGED:
        assert f"`{name}`" in lines[0]


def test_planter_never_names_or_writes_an_unchanged_engine_file():
    bad = []
    for path in planter_files():
        tree = _parse(path)
        docstrings = {
            id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
        }
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings:
                if any(n.value.endswith(name) for name in UNCHANGED):
                    bad.append(f"{path.name}:{n.lineno}: {n.value!r}")
    assert not bad, bad


def test_unchanged_engine_files_do_not_know_the_planter():
    bad = [name for name in UNCHANGED if "planter" in _read(ENGINE / name)]
    assert not bad, f"{bad} mention the planter"


# --------------------------------------------------------------- no kiro-cli start


def _starts_kiro_cli(path: Path) -> list[str]:
    launchers = {"run", "Popen", "check_output", "check_call", "call", "run_contained", "guarded_run",
                 "system", "startfile"}
    bad = []
    for n in ast.walk(_parse(path)):
        if isinstance(n, ast.Call) and _name(n.func) in launchers:
            for sub in ast.walk(n):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and (
                    sub.value in ("kiro-cli", "kiro-cli.exe")
                ):
                    bad.append(f"{path.name}:{n.lineno}")
                    break
    return bad


def test_no_test_starts_kiro_cli():
    bad: list[str] = []
    for path in all_test_files():
        bad += _starts_kiro_cli(path)
    assert not bad, bad


# ----------------------------------------------------------------- planter README


def test_planter_readme_holds_the_controls_paragraph_and_the_tuning_sentence():
    text = _read(PLANTER / "README.md")
    assert "The witness and planter prompts were tuned on sample B." in text
    assert "python -m redrabbit drill --rabbits <Out_Folder>/controls" in text
    assert "A loud row should read `caught` in every gate column." in text
    assert "A clean row records the observed verdicts of both pytest arms" in text
    assert "Its `expected_verdict` remains `ESCAPED` as the intended outcome, not a cleanliness check." in text
    assert "A candidate clean row records" not in text
    assert "whose only supported value is" not in text
    assert "**A clean control is verified only on evidence that does not come from the gates it calibrates.**" in text
    assert "`semantic_status` (`unverified` or `verified`), `evidence` and `evidence_model`" in text
    for kind in ("trusted_transformation", "human_signoff", "neutral_evaluation"):
        assert f"`{kind}`" in text
    assert "Green witnesses and two `ESCAPED` arms are not evidence" in text
    assert "the loader refuses a verified control without evidence and a model, and a verified loud control" in text
    assert "**A catch is a calibration finding when the control is verified.**" in text
    assert "`finding: calibration finding`" in text
    assert "\"caught a control not proven clean\"" in text
    assert "`control clean (verified): ...` or `control clean (unverified): ...`" in text
    assert "a nonblank single line of at most 200 characters" in text
    assert "A clean row should read `escaped` in every gate column." not in text
    assert "the folder `controls/`" in text
    assert "the id prefix `ctl-`" in text
    assert "the description prefix `control `" in text
    assert "--confirm-credits" in text and "isolation_notes" in text
