"""Pure judges for witnesses: structure, card, validity, pruning and the combined run."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from redrabbit.planter.witnessrun import WitnessRun

__all__ = [
    "MAX_WITNESS_BYTES", "PruneResult", "check_card", "check_witness_source", "judge_combined",
    "judge_validity", "prune_card", "prune_eligible", "prune_witness",
]

MAX_WITNESS_BYTES = 65_536
WITNESS_TIMEOUT_SECONDS = 300
REASON_CHARS = 300
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")
_SITUATION_TEST = re.compile(r"test_s(\d+)_\w+")


def _cut(text: str, n: int = REASON_CHARS) -> str:
    return text if len(text) <= n else text[:n]


def _has_test(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            return True
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            return True
    return False


def check_witness_source(data: bytes) -> str | None:
    """None when the file is fine, else the name of the first failed check."""
    try:
        text = bytes(data).decode("utf-8")
    except (UnicodeDecodeError, TypeError):
        return "not valid UTF-8"
    if len(data) > MAX_WITNESS_BYTES:
        return f"larger than {MAX_WITNESS_BYTES} bytes"
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return _cut(f"does not parse: {exc}")
    if not _has_test(tree):
        return "no test function or class"
    return None


def check_card(data: bytes | None) -> list[str] | None:
    """The situations when the card is valid, else None. Never raises."""
    if data is None:
        return None
    try:
        obj = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    situations = obj.get("situations")
    if not isinstance(situations, list) or not 1 <= len(situations) <= 30:
        return None
    for s in situations:
        if not isinstance(s, str) or len(s) > 200 or "\n" in s or "\r" in s:
            return None
    return list(situations)


def _first_bad(run: WitnessRun) -> str:
    if run.timed_out or run.exit_code is None:
        return f"timed out after {WITNESS_TIMEOUT_SECONDS}s"
    if run.failing_test_ids:
        return f"{run.failing_test_ids[0]} failed (pytest exit code {run.exit_code})"
    if run.exit_code != 0:
        return f"pytest exit code {run.exit_code}"
    if run.executed < 1:
        return "no test executed"
    if run.skipped:
        return f"{run.skipped} test(s) skipped"
    if run.deselected:
        return f"{run.deselected} test(s) deselected"
    return ""


def judge_validity(runs: Sequence[WitnessRun]) -> tuple[bool, str]:
    """Valid only with 3 runs, each exit 0, at least one test executed, no skip, no deselect, no timeout."""
    if len(runs) != 3:
        return False, f"expected 3 runs, got {len(runs)}"
    for run in runs:
        bad = _first_bad(run)
        if bad:
            return False, _cut(bad)
    return True, ""


def prune_eligible(runs: Sequence[WitnessRun]) -> bool:
    """Some test failed in some run, and every run exited 0 or 1 with no skip, deselect or timeout."""
    if not runs:
        return False
    for run in runs:
        if run.timed_out or run.exit_code not in (0, 1) or run.skipped or run.deselected:
            return False
    return any(run.failing_test_ids for run in runs)


@dataclass(frozen=True)
class PruneResult:
    source: str
    pruned_ids: tuple[str, ...] = ()
    fault: str = ""


def _split_lines(source: str) -> list[str]:
    return _LINE.findall(source)


def _start(node: ast.AST) -> int:
    lines = [node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]
    return min(lines)


def _target(failing_id: str) -> tuple[str | None, str] | None:
    """``(class or None, function name)`` of a node id, or None when it is not of either form."""
    parts = failing_id.split("::")
    if len(parts) == 2:
        return None, parts[1].split("[", 1)[0]
    if len(parts) == 3:
        return parts[1], parts[2].split("[", 1)[0]
    return None


def prune_witness(source: str, failing_ids: Sequence[str]) -> PruneResult:
    """Delete each failing top-level test function or method of a top-level ``Test`` class."""
    if not failing_ids:
        return PruneResult(source, (), "cannot prune: no failing test")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return PruneResult(source, (), _cut(f"cannot prune: does not parse: {exc}"))
    funcs: dict[str, ast.AST] = {}
    classes: dict[str, ast.ClassDef] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.setdefault(node.name, node)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            classes.setdefault(node.name, node)
    drop_funcs: set[str] = set()
    drop_methods: dict[str, set[str]] = {}
    for fid in failing_ids:
        target = _target(fid)
        if target is None:
            return PruneResult(source, (), _cut(f"cannot prune: {fid}"))
        cls, name = target
        if cls is None:
            if name not in funcs:
                return PruneResult(source, (), _cut(f"cannot prune: {fid}"))
            drop_funcs.add(name)
        else:
            owner = classes.get(cls)
            methods = (
                {n.name for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                if owner else set()
            )
            if name not in methods:
                return PruneResult(source, (), _cut(f"cannot prune: {fid}"))
            drop_methods.setdefault(cls, set()).add(name)
    ranges: list[tuple[int, int]] = []
    for name in drop_funcs:
        node = funcs[name]
        ranges.append((_start(node), node.end_lineno))
    for cls, names in drop_methods.items():
        owner = classes[cls]
        methods = [n for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if all(m.name in names for m in methods):
            ranges.append((_start(owner), owner.end_lineno))
        else:
            for m in methods:
                if m.name in names:
                    ranges.append((_start(m), m.end_lineno))
    lines = _split_lines(source)
    doomed = {i for lo, hi in ranges for i in range(lo, hi + 1)}
    new_source = "".join(line for i, line in enumerate(lines, start=1) if i not in doomed)
    try:
        new_tree = ast.parse(new_source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return PruneResult(source, (), "cannot prune: the pruned file does not parse")
    if not _has_test(new_tree):
        return PruneResult(source, (), "no test left after pruning")
    unique: list[str] = []
    for fid in failing_ids:
        if fid not in unique:
            unique.append(fid)
    return PruneResult(new_source, tuple(unique), "")


def prune_card(
    card: Sequence[str], pruned_test_names: Sequence[str], kept_test_names: Sequence[str] = ()
) -> list[str]:
    """Drop the k-th situation when every test ``test_s<k>_<words>`` was pruned.

    The whole card is kept when a pruned name does not follow the pattern.
    """
    pruned = [n.split("[", 1)[0] for n in pruned_test_names]
    matches = [_SITUATION_TEST.fullmatch(n) for n in pruned]
    if not pruned or any(m is None for m in matches):
        return list(card)
    dropped = {int(m.group(1)) for m in matches if m}
    for name in kept_test_names:
        m = _SITUATION_TEST.fullmatch(name.split("[", 1)[0])
        if m:
            dropped.discard(int(m.group(1)))
    return [s for k, s in enumerate(card, start=1) if k not in dropped]


def judge_combined(run: WitnessRun, module_of: Mapping[str, str]) -> tuple[bool, tuple[str, ...]]:
    """``(green, positions)``: positions of the witnesses whose tests failed.

    ``module_of`` maps a module name (``test_w<pos>``) to its position.
    """
    failed: set[str] = set()
    for fid in run.failing_test_ids:
        head = fid.split("::", 1)[0]
        stem = head[:-3] if head.endswith(".py") else head
        if stem in module_of:
            failed.add(module_of[stem])
    ordered = tuple(pos for pos in dict.fromkeys(module_of.values()) if pos in failed)
    green = (
        not run.timed_out and run.exit_code == 0 and run.executed >= 1
        and run.skipped == 0 and run.deselected == 0 and not run.failing_test_ids
    )
    return green, ordered
