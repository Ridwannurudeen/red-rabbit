"""Task 4.5: the Credit_Reading. No test starts kiro-cli; a stand-in plays ``/usage``."""

from __future__ import annotations

import subprocess
import sys

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _plant_world import PlantWorld, no_real_kiro  # noqa: F401 - fixture
from redrabbit import procguard
from redrabbit.planter import usage
from redrabbit.planter.usage import (
    USAGE_ARGS,
    CreditReading,
    credits_used,
    parse_credits,
    read_usage,
)

P1_BEFORE = (
    "Estimated Usage | resets on 01/01\n"
    "Credits (32.50 of 50 covered in plan)\n"
    "kiroween2026: 0.00/4000 credits used\n"
)
P1_AFTER = (
    "Estimated Usage | resets on 01/01\n"
    "Credits (32.50 of 50 covered in plan)\n"
    "kiroween2026: 0.49/4000 credits used\n"
)
P7 = "Credits (32.50 of 50 covered in plan)\nkiroween2026: 1128.35/4000 credits used\n"


@pytest.fixture
def world(no_real_kiro):  # noqa: F811
    w = PlantWorld()
    yield w
    w.close()


def reading(figures: dict, reason: str = "") -> CreditReading:
    return CreditReading(text="", figures=figures, reason=reason)


def test_usage_args_are_the_proven_command():
    assert USAGE_ARGS == ("chat", "--no-interactive", "--trust-workspace", "/usage")


def test_parse_p1_p7_text():
    assert parse_credits(P1_BEFORE) == {"plan": (32.5, 50.0), "kiroween2026": (0.0, 4000.0)}
    assert parse_credits(P7)["kiroween2026"] == (1128.35, 4000.0)


def test_parse_thousands_commas_and_ansi():
    text = "\x1b[1mteam: 1,128.35/4,000 credits used\x1b[0m\n\x1b[32mCredits (1,000 of 5,000 covered in plan)\x1b[0m"
    assert parse_credits(text) == {"team": (1128.35, 4000.0), "plan": (1000.0, 5000.0)}


def test_p1_run_sum_is_the_named_figure_not_the_plan(world, monkeypatch):
    world.script(monkeypatch, usage=[P1_BEFORE, P1_AFTER])
    before = read_usage(world.repo, world.prefix)
    after = read_usage(world.repo, world.prefix)
    assert not before.is_null and not after.is_null
    diffs, total = credits_used(before, after)
    assert diffs["plan"] == 0.0
    assert diffs["kiroween2026"] == pytest.approx(0.49)
    assert total == pytest.approx(0.49) and total != 0.0


def test_p7_figure_is_read(world, monkeypatch):
    world.script(monkeypatch, usage=[P7])
    got = read_usage(world.repo, world.prefix)
    assert got.figures["kiroween2026"] == (1128.35, 4000.0)


def test_stand_in_log_shows_exact_usage_arguments(world, monkeypatch):
    world.script(monkeypatch, usage=[P7])
    read_usage(world.repo, world.prefix)
    import json

    with open(world.log, encoding="utf-8") as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    assert len(records) == 1 and records[0]["usage"] is True
    assert tuple(records[0]["argv"]) == USAGE_ARGS
    assert records[0]["cwd"] != str(world.repo)


def test_live_entry_is_gone_and_folder_was_empty(world, monkeypatch):
    world.script(monkeypatch, usage=[P7])
    seen = {}
    real = procguard.run_contained

    def spy(cmd, cwd, env, timeout=None, *a, **k):
        import os

        seen["entries"] = world.live_entries()
        seen["listing"] = os.listdir(cwd)
        return real(cmd, cwd, env, timeout, *a, **k)

    monkeypatch.setattr(procguard, "run_contained", spy)
    read_usage(world.repo, world.prefix)
    assert len(seen["entries"]) == 1 and seen["entries"][0].startswith("plant-usage-")
    assert seen["listing"] == []
    assert world.live_entries() == []


def test_prose_gives_empty_mapping_with_text_cut_at_500(world, monkeypatch):
    prose = "hello there " * 100
    assert parse_credits(prose) == {}
    world.script(monkeypatch, usage=[prose])
    got = read_usage(world.repo, world.prefix)
    assert got.is_null and got.figures == {} and got.text == prose[:500] and len(got.text) == 500
    assert "no credit figure" in got.reason
    assert world.live_entries() == []


def test_launch_failure_is_a_null_reading(world):
    prefix = [sys.executable, "-c", "import sys; print('Error: not logged in', file=sys.stderr); sys.exit(3)"]
    got = read_usage(world.repo, prefix)
    assert got.is_null and "not logged in" in got.reason
    assert world.live_entries() == []


def test_timeout_is_a_null_reading(world):
    prefix = [sys.executable, "-c", "import time; time.sleep(60)"]
    got = read_usage(world.repo, prefix, timeout=1)
    assert got.is_null and "timed out" in got.reason
    assert world.live_entries() == []


def test_contain_error_is_a_null_reading(world, monkeypatch):
    def boom(*a, **k):
        raise procguard.ContainError("cannot contain")

    monkeypatch.setattr(procguard, "run_contained", boom)
    got = read_usage(world.repo, world.prefix)
    assert got.is_null and "cannot contain" in got.reason
    assert world.live_entries() == []


def test_missing_executable_is_a_null_reading(world):
    got = read_usage(world.repo, [str(world.scratch / "no-such-kiro")])
    assert got.is_null and got.reason
    assert world.live_entries() == []


def test_credits_used_none_cases():
    a = reading({"x": (5.0, 10.0)})
    assert credits_used(a, reading({"x": (4.0, 10.0)}))[1] is None  # negative
    assert credits_used(a, reading({"y": (6.0, 10.0)}))[1] is None  # missing name
    assert credits_used(a, reading({"x": (6.0, 10.0), "y": (1.0, 2.0)}))[1] is None
    assert credits_used(None, a)[1] is None and credits_used(a, None)[1] is None
    assert credits_used(a, reading({}, "failed"))[1] is None
    assert credits_used(a, reading({"x": (6.5, 10.0)}))[1] == 1.5


# --- Property 17 ---------------------------------------------------------------------

_names = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=12).filter(
    lambda n: n != "plan"
)
_cents = st.integers(min_value=0, max_value=10_000_000_000)
_ansi = st.sampled_from(["", "\x1b[0m", "\x1b[1;32m", "\x1b[31m", "\x1b[2K"])


def _fmt(cents: int) -> str:
    return f"{cents // 100:,}.{cents % 100:02d}"


@st.composite
def _figure_text(draw):
    named = draw(st.dictionaries(_names, st.tuples(_cents, _cents), max_size=4))
    plan = draw(st.one_of(st.none(), st.tuples(_cents, _cents)))
    lines, expected = [], {}
    for name, (u, t) in named.items():
        lines.append((f"{name}: {_fmt(u)}/{_fmt(t)} credits used", draw(_ansi), draw(_ansi)))
        expected[name] = (float(_fmt(u).replace(",", "")), float(_fmt(t).replace(",", "")))
    if plan is not None:
        u, t = plan
        lines.append((f"Credits ({_fmt(u)} of {_fmt(t)} covered in plan)", draw(_ansi), draw(_ansi)))
        expected["plan"] = (float(_fmt(u).replace(",", "")), float(_fmt(t).replace(",", "")))
    draw(st.randoms()).shuffle(lines)
    text = "\n".join(f"{pre}{body}{post}" for body, pre, post in lines)
    return text, expected


_prose = st.text(alphabet="abcdefghijklmnopqrstuvwxyz 0123456789\n.,/", max_size=300).filter(
    lambda s: "credits used" not in s
)
_figs = st.dictionaries(
    st.sampled_from(["a", "b", "c", "plan"]),
    st.tuples(st.integers(0, 1000), st.integers(1, 1000)).map(lambda p: (float(p[0]), float(p[1]))),
    max_size=4,
)


@settings(max_examples=100, deadline=None)
@given(_figure_text())
def test_property_17_named_figures_parse(case):
    # Feature: planter, Property 17: Credit figures parse, and a reading never stops the run
    # **Validates: Requirements 14.2**
    text, expected = case
    assert parse_credits(text) == expected


@settings(max_examples=100, deadline=None)
@given(_prose)
def test_property_17_prose_gives_an_empty_mapping(text):
    # Feature: planter, Property 17: Credit figures parse, and a reading never stops the run
    # **Validates: Requirements 14.2, 14.3**
    assert parse_credits(text) == {}


@settings(max_examples=100, deadline=None)
@given(_figs, _figs)
def test_property_17_credits_used_pairs(a, b):
    # Feature: planter, Property 17: Credit figures parse, and a reading never stops the run
    # **Validates: Requirements 14.4**
    diffs, total = credits_used(reading(a), reading(b))
    common = {n: b[n][0] - a[n][0] for n in a if n in b}
    assert diffs == common
    if set(a) != set(b) or not a or any(d < 0 for d in common.values()):
        assert total is None
    else:
        assert total == sum(common.values())
    assert credits_used(None, reading(b)) == ({}, None)


@pytest.fixture(scope="module")
def shared_world():
    w = PlantWorld()
    yield w
    w.close()


@settings(max_examples=100, deadline=None)
@given(st.one_of(_prose, _figure_text().map(lambda c: c[0])), st.sampled_from(["ok", "contain", "timeout", "os"]))
def test_property_17_a_reading_never_stops_the_run(shared_world, text, how):
    # Feature: planter, Property 17: Credit figures parse, and a reading never stops the run
    # **Validates: Requirements 14.2, 14.3, 16.7**
    real = usage.procguard.run_contained

    def fake(cmd, cwd, env, timeout=None, *a, **k):
        if how == "contain":
            raise procguard.ContainError("x")
        if how == "os":
            raise FileNotFoundError("gone")
        if how == "timeout":
            return None
        return subprocess.CompletedProcess(cmd, 0, stdout=text, stderr="")

    usage.procguard.run_contained = fake
    try:
        got = read_usage(shared_world.repo, ["kiro-cli"])
    finally:
        usage.procguard.run_contained = real
    assert isinstance(got, CreditReading)
    if how == "ok":
        assert got.figures == parse_credits(text)
        assert got.is_null == (not got.figures)
    else:
        assert got.is_null and got.figures == {}
    assert len(got.text) <= 500
    assert shared_world.live_entries() == []


def test_a_usage_command_that_never_started_is_a_null_reading(world, monkeypatch):
    # Requirement 19.8: the launcher's output is never read as credit figures.
    monkeypatch.setattr(procguard, "run_contained", lambda cmd, *a, **k: procguard.ContainedProcess(
        list(cmd), 0, P7, "bwrap: execvp kiro-cli: No such file or directory\n", target_exec=False))
    got = read_usage(world.repo, world.prefix)
    assert got.is_null and got.figures == {} and "could not start" in got.reason
    assert world.live_entries() == []