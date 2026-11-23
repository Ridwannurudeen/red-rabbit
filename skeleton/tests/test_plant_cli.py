"""Task 5.1: the plant command, its input checks, the plan text and the promise table."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _gitutil import git, remove_tree
from _plant_world import SPEC, PlantWorld, repo_files, no_real_kiro  # noqa: F401 - fixture
from redrabbit.replay import main as redrabbit_main
from redrabbit.inputs import InputError
from redrabbit.planter import cli
from redrabbit.planter.plan import PlantPlan
from redrabbit.planter.plantrecord import PromiseEntry

REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. [AC1] WHEN the value is read THEN the system SHALL give 1\n"
    "2. [AC2] WHEN the value is reset THEN the system SHALL give 0\n"
)


@pytest.fixture
def world(no_real_kiro, monkeypatch):  # noqa: F811
    files = repo_files()
    files[f"{SPEC}/requirements.md"] = REQUIREMENTS
    w = PlantWorld(files)
    w.script(monkeypatch)
    yield w
    w.close()


def plant(world, *extra, out=None, spec=SPEC, repo=None, prefix=True):
    argv = [
        "plant", "--repo", str(repo or world.repo), "--spec", spec,
        "--out", str(out or world.scratch / "out"),
    ]
    argv += list(extra)
    if prefix:
        argv += ["--kiro-cli", *world.prefix]
    return redrabbit_main(argv)


def parse(argv):
    parser = argparse.ArgumentParser()
    cli.add_subparsers(parser.add_subparsers(dest="command", required=True))
    return parser.parse_args(["plant", *argv])


def test_missing_confirm_credits_starts_nothing(world, capsys):
    before = world.worktrees()
    code = plant(world)
    out = capsys.readouterr().out
    assert code == 2
    assert cli.CREDITS_LINE in out
    assert not world.log.exists()
    assert world.launches() == []
    assert world.worktrees() == before
    assert not (world.scratch / "out").exists()
    assert world.live_entries() == []


def test_credits_line_is_the_text_of_requirement_2_1():
    assert cli.CREDITS_LINE == (
        "plant starts kiro-cli and costs credits. Nothing was started. "
        "Run it again with --confirm-credits to confirm."
    )


def test_plan_text_names_the_run(world, capsys):
    plant(world, "--per-promise", "2", "--controls")
    out = capsys.readouterr().out
    assert str(world.repo.name) in out
    assert world.sha[:12] in out and world.sha[:13] not in out.replace(world.sha[:12], "", 1) + " "
    assert SPEC in out
    assert "AC1" in out and "AC2" in out
    assert "per promise: 2" in out
    assert "controls: yes" in out
    assert " ".join(world.prefix) in out
    assert "at most 6 Kiro sessions" in out  # 2 promises * 2 + 2 for controls
    assert "2 credit readings" in out and "separate from the sessions" in out


def test_plan_estimate_without_controls_and_with_one_promise(world, capsys):
    plant(world, "--promise", "AC2")
    out = capsys.readouterr().out
    assert "at most 2 Kiro sessions" in out
    assert "selected promises: AC2" in out
    assert "controls: no" in out


def test_check_order_with_two_faults(world, capsys):
    code = plant(world, "--per-promise", "0", "--kiro-cli")  # per-promise before kiro-cli
    assert code == 2
    assert "--per-promise" in capsys.readouterr().err

    code = redrabbit_main(["plant", "--repo", str(world.scratch / "nope"), "--spec", SPEC,
                        "--out", str(world.scratch / "out"), "--kiro-cli"])
    assert code == 2
    assert "--kiro-cli" in capsys.readouterr().err  # kiro-cli before the repo

    code = plant(world, "--promise", "ZZ", out=world.repo)  # promise before the out folder
    assert code == 2
    assert "'ZZ'" in capsys.readouterr().err

    nonempty = world.scratch / "full"
    nonempty.mkdir()
    (nonempty / "x").write_text("x", encoding="utf-8")
    code = plant(world, out=nonempty)  # the out folder before the credits gate
    err = capsys.readouterr()
    assert code == 2
    assert "not empty" in err.err and cli.CREDITS_LINE not in err.out


def test_promise_repeated_and_unknown_list_existing_ids(world, capsys):
    assert plant(world, "--promise", "AC1", "--promise", "AC1") == 2
    err = capsys.readouterr().err
    assert "'AC1'" in err and "AC1, AC2" in err
    assert plant(world, "--promise", "nope") == 2
    err = capsys.readouterr().err
    assert "'nope'" in err and "AC1, AC2" in err


def test_per_promise_and_kiro_cli_faults_name_the_value(world, capsys):
    for bad in ("0", "11", "x", "", "1.5", "-1", " 3"):
        assert plant(world, "--per-promise", bad) == 2
        assert repr(bad) in capsys.readouterr().err
    assert plant(world, "--kiro-cli", prefix=False) == 2
    assert "--kiro-cli" in capsys.readouterr().err
    assert plant(world, "--kiro-cli", "py", "", prefix=False) == 2
    assert "--kiro-cli" in capsys.readouterr().err


def test_out_folder_inside_repo_is_refused(world, capsys):
    assert plant(world, out=world.repo / "newout") == 2
    err = capsys.readouterr().err
    assert str(world.repo.resolve()) in err or str(world.repo) in err
    assert plant(world, out=world.repo) == 2  # an empty-looking Repo is not allowed either
    capsys.readouterr()


def test_out_folder_inside_repo_through_a_symlink(world, capsys):
    inside = world.repo / "inside"
    inside.mkdir()
    link = world.scratch / "link"
    try:
        os.symlink(inside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("the OS refuses os.symlink")
    assert plant(world, out=link) == 2
    err = capsys.readouterr().err
    assert "inside the repo" in err and os.path.realpath(inside) in err


def test_out_folder_not_empty_or_not_a_folder(world, capsys):
    full = world.scratch / "full"
    full.mkdir()
    (full / "x").write_text("x", encoding="utf-8")
    assert plant(world, out=full) == 2
    assert "not empty" in capsys.readouterr().err
    afile = world.scratch / "afile"
    afile.write_text("x", encoding="utf-8")
    assert plant(world, out=afile) == 2
    assert "not a folder" in capsys.readouterr().err
    empty = world.scratch / "empty"
    empty.mkdir()
    assert plant(world, out=empty) == 2  # an empty folder passes; the credits gate stops it
    assert cli.CREDITS_LINE in capsys.readouterr().out


def test_default_prefix_and_multi_argument_kiro_cli(world):
    args = parse(["--repo", str(world.repo), "--spec", SPEC, "--out", str(world.scratch / "o")])
    plan = cli.prepare(args)
    assert plan.kiro_cli == ("kiro-cli",)
    assert plan.per_promise == 3 and plan.controls is False and plan.confirm_credits is False
    assert plan.selected_ids == ("AC1", "AC2") and plan.promise_option is None
    args = parse(["--repo", str(world.repo), "--spec", SPEC, "--out", str(world.scratch / "o"),
                  "--kiro-cli", "python", "standin.py", "extra", "--promise", "AC2", "--confirm-credits"])
    plan = cli.prepare(args)
    assert plan.kiro_cli == ("python", "standin.py", "extra")
    assert plan.selected_ids == ("AC2",) and plan.promise_option == ("AC2",)
    assert plan.confirm_credits is True
    assert plan.base_commit == world.sha and plan.spec_folder == SPEC


def test_repo_faults_use_the_drill_messages(world, capsys):
    assert plant(world, repo=world.scratch / "missing") == 2
    assert "is not a directory" in capsys.readouterr().err
    assert plant(world, spec="specs/none") == 2
    assert "has no requirements.md" in capsys.readouterr().err
    assert plant(world, spec="../elsewhere") == 2
    assert "outside the repo" in capsys.readouterr().err


def test_help_lists_plant_next_to_the_other_commands(capsys):
    with pytest.raises(SystemExit) as exc:
        redrabbit_main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in ("replay", "drill", "render", "plant"):
        assert re.search(rf"\b{name}\b", out)


def _entry(pid, position, state, code, rabbits):
    return PromiseEntry(
        promise_id=pid, position=position, text="t", state=state, reason_code=code,
        reason="", witness=None, rabbits=tuple(rabbits), rejected=(),
    )


def test_promise_table_lines():
    record = argparse.Namespace(promises=(
        _entry("AC1", 1, "valid rabbits", None, [object(), object()]),
        _entry("AC2", 2, "NOT TESTED", "no witness", []),
    ))
    assert cli.promise_table(record).splitlines() == [
        "AC1: valid rabbits (-), 2 rabbits",
        "AC2: NOT TESTED (no witness), 0 rabbits",
    ]


# Feature: planter, Property 19: Input checks accept exactly the allowed values
# **Validates: Requirements 1.3, 1.6, 1.7, 1.8, 1.10, 2.2, 2.3**
_PER_PROMISE_TEXTS = st.one_of(
    st.text(max_size=6),
    st.integers(-5, 15).map(str),
    st.text(alphabet="0123456789 +-.", max_size=4),
)


@settings(max_examples=100, deadline=None)
@given(text=_PER_PROMISE_TEXTS)
def test_property_19_per_promise_accepts_exactly_one_to_ten(text):
    allowed = re.fullmatch(r"[0-9]+", text) is not None and 1 <= int(text) <= 10
    if allowed:
        assert cli.check_per_promise(text) == int(text)
    else:
        with pytest.raises(InputError) as exc:
            cli.check_per_promise(text)
        assert repr(text) in str(exc.value)


@settings(max_examples=100, deadline=None)
@given(items=st.one_of(st.none(), st.lists(st.text(max_size=3), max_size=4)))
def test_property_19_kiro_cli_accepts_exactly_non_empty_lists_of_non_empty_arguments(items):
    if items is None:
        assert cli._check_kiro_cli(items) == ("kiro-cli",)
    elif items and all(items):
        assert cli._check_kiro_cli(items) == tuple(items)
    else:
        with pytest.raises(InputError) as exc:
            cli._check_kiro_cli(items)
        assert "--kiro-cli" in str(exc.value)


@settings(max_examples=100, deadline=None)
@given(
    ids=st.lists(st.sampled_from(["A", "B", "C", "D", "E"]), min_size=1, max_size=5, unique=True),
    given_ids=st.one_of(
        st.none(), st.lists(st.sampled_from(["A", "B", "C", "D", "E", "Z"]), max_size=5)
    ),
    controls=st.booleans(),
)
def test_property_19_promise_selection_and_estimate(ids, given_ids, controls):
    ok = given_ids is None or (
        all(g in ids for g in given_ids) and len(set(given_ids)) == len(given_ids)
    )
    if not ok:
        with pytest.raises(InputError) as exc:
            cli._select(ids, given_ids)
        assert ", ".join(ids) in str(exc.value)
        return
    selected = cli._select(ids, given_ids)
    assert set(selected) == set(ids if given_ids is None else given_ids)
    plan = PlantPlan(
        repo=Path("r"), base_commit="a" * 40, spec_folder="s", requirements_sha256="0" * 64,
        promises=(), selected_ids=selected, out=Path("o"), controls=controls,
    )
    text = cli.plan_text(plan)
    assert f"at most {2 * len(selected) + (2 if controls else 0)} Kiro sessions" in text
    assert "2 credit readings" in text


# ------------------------------------------------------------------ task 5.2: the whole command

import json

from redrabbit import containment
from redrabbit.headcount import HeadcountError
from redrabbit.planter import pipeline


def test_containment_error_exits_1_through_the_command(world, monkeypatch, capsys):
    def refuse(repo, *a, **k):
        raise containment.ContainmentError("containment is not installed")

    monkeypatch.setattr(containment, "verify", refuse)
    code = plant(world, "--confirm-credits", "--promise", "AC1")
    shown = capsys.readouterr()
    assert code == 1
    assert "containment is not installed" in shown.err and "planter-record.json" in shown.out
    assert world.launches() == [] and world.worktrees() == 1
    out = world.scratch / "out"
    assert sorted(p.name for p in out.iterdir()) == ["planter-record.json"]


def test_headcount_error_exits_1_through_the_command(world, monkeypatch, capsys):
    def boom(repo, record):
        raise HeadcountError("count mismatch forced")

    monkeypatch.setattr(pipeline, "run_headcount", boom)
    world.script(monkeypatch, mode="edit-narrow-valid")
    code = plant(world, "--confirm-credits", "--promise", "AC1")
    shown = capsys.readouterr()
    assert code == 1
    assert "count mismatch forced" in shown.err
    assert sorted(p.name for p in (world.scratch / "out").iterdir()) == ["planter-record.json"]


def test_run_with_no_rabbit_exits_0_and_names_the_empty_manifest(world, monkeypatch, capsys):
    world.script(monkeypatch, mode="witness-valid")
    code = plant(world, "--confirm-credits", "--promise", "AC1")
    shown = capsys.readouterr().out
    out = world.scratch / "out"
    assert code == 0
    assert json.loads((out / "rabbits.json").read_text(encoding="utf-8")) == {"rabbits": []}
    assert "AC1: NOT TESTED (no rabbit bred), 0 rabbits" in shown
    assert "AC2: NOT TESTED (not selected), 0 rabbits" in shown
    assert "the drill cannot run on this folder" in shown
    assert f"{out}: 0 rabbits, 2 Kiro sessions started" in shown
