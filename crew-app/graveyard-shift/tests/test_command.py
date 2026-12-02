"""R3, R5.1: the drill command line for each gate set (P1)."""

from __future__ import annotations

from itertools import chain, combinations
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from graveyard_shift.config import ALLOWED_GATES
from graveyard_shift.runner import build_command

from conftest import make_world

SUBSETS = [list(c) for c in chain.from_iterable(combinations(ALLOWED_GATES, n) for n in range(1, 4))]


@pytest.mark.parametrize("gates", SUBSETS)
def test_confirm_credits_present_exactly_when_reviewer_is_selected(tmp_path, gates):
    cfg, _ = make_world(tmp_path, gates=gates)
    cmd = build_command(cfg, tmp_path / "out" / "x")
    expected = 1 if "reviewer" in gates else 0
    assert cmd.count("--confirm-credits") == expected
    assert cmd[-1] == "--confirm-credits" if expected else "--confirm-credits" not in cmd
    for forbidden in ("--kiro-cli", "--reviewer-agent"):
        assert forbidden not in cmd


def test_default_gates_cost_nothing(world):
    cfg, _, base = world
    cmd = build_command(cfg, base / "o")
    assert cmd[cmd.index("--gates") + 1 : cmd.index("--seeds")] == ["examples", "full"]
    assert "--confirm-credits" not in cmd


def test_command_shape(world):
    cfg, _, base = world
    out = base / "o"
    cmd = build_command(cfg, out)
    assert cmd[1:4] == ["-m", "redrabbit", "drill"]
    assert all(isinstance(a, str) for a in cmd)
    assert cmd[cmd.index("--repo") + 1] == str(cfg.repo)
    assert cmd[cmd.index("--spec") + 1] == ".kiro/specs/demo"
    assert cmd[cmd.index("--rabbits") + 1] == str(cfg.rabbits)
    assert Path(cmd[cmd.index("--out") + 1]) == out


def test_seeds_are_passed_as_separate_arguments(tmp_path):
    cfg, _ = make_world(tmp_path, seeds=[0, 7, 9])
    cmd = build_command(cfg, tmp_path / "o")
    assert cmd[cmd.index("--seeds") + 1 :] == ["0", "7", "9"]


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.sampled_from(ALLOWED_GATES), min_size=1, max_size=5), st.lists(st.integers(0, 2**31 - 1), min_size=1, max_size=5))
def test_property_flag_count_follows_the_gates(tmp_path_factory, gates, seeds):
    cfg, _ = make_world(tmp_path_factory.mktemp("c"), gates=gates, seeds=seeds)
    cmd = build_command(cfg, Path("o"))
    assert cmd.count("--confirm-credits") == (1 if "reviewer" in gates else 0)
    assert not any(a.startswith("--kiro") or a.startswith("--reviewer") for a in cmd)
