"""Pins the private names the planter imports, so a rename fails loudly."""

from __future__ import annotations

import importlib

import pytest

PINNED = [
    ("gate", "_import_roots"),
    ("gate", "SeededPytestGate._read_junit"),
    ("worktree", "_remove_tree"),
    ("drillcmd", "_print_console"),
    ("agents", "_closing"),
    ("parser", "_CRITERION_RE"),
    ("headcount", "_start_points"),
    ("headcount", "_tree_points"),
    ("headcount", "_reachable"),
    ("headcount", "_matching_rabbits"),
    ("replay", "_patch_id"),
]


@pytest.mark.parametrize("module,dotted", PINNED)
def test_private_name_the_planter_imports_exists(module, dotted):
    mod = importlib.import_module(f"redrabbit.{module}")
    obj = mod
    walked = f"redrabbit.{module}"
    for part in dotted.split("."):
        assert hasattr(obj, part), (
            f"{walked} has no {part!r}: the planter imports redrabbit.{module}.{dotted}; "
            "if it was renamed, update the planter or restore the name"
        )
        obj = getattr(obj, part)
        walked += f".{part}"
