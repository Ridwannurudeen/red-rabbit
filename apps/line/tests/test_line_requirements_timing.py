"""Bound duplicate-ID membership work deterministically, with a separate deadline for hangs.

The line app's check and drill paths use the shared requirements parser. For repeated native IDs,
count membership checks instead of asserting a machine-dependent parsing duration.
"""

from __future__ import annotations

import runpy
import subprocess
import sys

from redrabbit.parser import parse_requirements

N = 10_000


def _many_same_id_criteria(n: int) -> str:
    """One native block whose ``n`` criteria all collapse to the same id ("1.1").

    That pushes every criterion through the duplicate-id dedup path, which is where the
    quadratic blow-up lived.
    """
    lines = ["### Requirement 1: X", "", "#### Acceptance Criteria", ""]
    lines += [f"1. criterion {i}" for i in range(n)]
    return "\n".join(lines) + "\n"


def _assert_duplicate_work_bound() -> None:
    checks = 0

    class CountingSet(set):
        def __contains__(self, value):
            nonlocal checks
            checks += 1
            if checks > 3 * N:
                raise AssertionError(f"seen-membership budget exceeded: {checks} > {3 * N}")
            return super().__contains__(value)

    # Only the seen set uses set(); the taken set comprehension retains normal semantics.
    parse_requirements.__globals__["set"] = CountingSet
    result = parse_requirements(sys.stdin.read())
    ids = [p.id for p in result.promises]
    assert len(ids) == N
    assert len(set(ids)) == N
    assert len(result.warnings) == N - 1
    assert N <= checks <= 3 * N, checks
    print(f"{checks} seen-membership checks for {N} criteria")


def test_parse_requirements_is_linear_in_the_criterion_count() -> None:
    # Follow the actual bound parser, including a regression control rebound to an older source.
    source = parse_requirements.__globals__["__file__"]
    proc = subprocess.run(
        [sys.executable, "-B", __file__, source],
        input=_many_same_id_criteria(N), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=120,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)


def test_interleaved_explicit_ids_keep_exact_suffixes_and_warnings() -> None:
    labels = ["x", "x", "x-2", "x", "x-2", "x-2-2", "x-3"]
    criteria = [f"{i}. [{label}] criterion {i}" for i, label in enumerate(labels, start=1)]
    text = "### Requirement 1: X\n#### Acceptance Criteria\n" + "\n".join(criteria) + "\n"
    result = parse_requirements(text)
    assert [p.id for p in result.promises] == ["x", "x-4", "x-2", "x-5", "x-2-3", "x-2-2", "x-3"]
    assert [p.text for p in result.promises] == criteria
    assert [p.source_line for p in result.promises] == [3, 4, 5, 6, 7, 8, 9]
    assert [(w.message, w.lines) for w in result.warnings] == [
        ("Duplicate promise id 'x'; this criterion is 'x-4'", [4]),
        ("Duplicate promise id 'x'; this criterion is 'x-5'", [6]),
        ("Duplicate promise id 'x-2'; this criterion is 'x-2-3'", [7]),
    ]


if __name__ == "__main__":
    parse_requirements = runpy.run_path(sys.argv[1])["parse_requirements"]
    _assert_duplicate_work_bound()
