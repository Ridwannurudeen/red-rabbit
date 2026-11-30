"""The real CLI entry point with the optional planter package hidden before any import.

Each case runs in a fresh interpreter. No test starts kiro-cli.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _slice_world import World

SKELETON = Path(__file__).resolve().parents[1]

_DRIVER = """
import importlib.abc, sys

HIDE = {hide!r}
OTHER = {other!r}

class Hider(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "redrabbit.planter" or name.startswith("redrabbit.planter."):
            if OTHER:
                raise ModuleNotFoundError("No module named 'not_the_planter'", name="not_the_planter")
            if HIDE:
                raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
        return None

sys.meta_path.insert(0, Hider())
from redrabbit.replay import main
sys.exit(main(sys.argv[1:]))
"""


def _cli(args, *, hide=True, other=False):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SKELETON)
    return subprocess.run(
        [sys.executable, "-c", _DRIVER.format(hide=hide, other=other), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=120,
    )


@pytest.mark.parametrize("command", ["drill", "render"])
def test_help_works_with_planter_hidden(command):
    done = _cli([command, "--help"])
    assert done.returncode == 0, done.stderr
    assert "usage:" in done.stdout


def test_plant_is_not_offered_when_planter_is_hidden_and_is_with_it_installed():
    hidden = _cli(["plant", "--help"])
    assert hidden.returncode == 2 and "invalid choice" in hidden.stderr
    full = _cli(["plant", "--help"], hide=False)
    assert full.returncode == 0, full.stderr


def test_an_unrelated_import_error_is_not_swallowed():
    done = _cli(["drill", "--help"], other=True)
    assert done.returncode != 0
    assert "not_the_planter" in done.stderr


@pytest.fixture
def world():
    w = World()
    yield w
    w.close()


def _drill(world, *, hide=True):
    return _cli(world.argv("--gates", "examples", agent=False), hide=hide)


@pytest.mark.parametrize("hide", [False, True], ids=["planter-present", "planter-hidden"])
def test_no_record_drill_still_runs_without_planter(world, hide):
    done = _drill(world, hide=hide)
    assert done.returncode == 0, done.stderr
    with open(world.out / "drill-record.json", encoding="utf-8") as fh:
        record = json.load(fh)
    assert "not_tested" not in record
    assert [entry["answer"]["verdict"] for entry in record["baseline_answers"]] == ["ESCAPED"], record
    assert [
        (entry["rabbit_id"], entry["gate"], entry["answer"]["verdict"])
        for entry in record["answers"]
    ] == [("rabbit-1", "examples", "CAUGHT"), ("rabbit-2", "examples", "CAUGHT")], record


def test_supplied_record_fails_closed_without_planter(world):
    (world.rabbits / "planter-record.json").write_text("{}", encoding="utf-8")
    done = _drill(world)
    assert done.returncode == 2
    assert "planter-record.json" in done.stderr and "planter" in done.stderr
    assert not world.out.exists()
    assert world.worktrees() == 1


def test_supplied_record_with_mismatched_digest_is_refused_with_planter(world):
    import dataclasses

    from redrabbit.outfiles import write_text_file
    from redrabbit.planter import plantrecord as pr
    from test_plant_record import make_record, valid_entry

    rec = make_record([valid_entry("1", 1), valid_entry("2", 2)])
    run = dataclasses.replace(rec.run, base_commit=world.sha, requirements_sha256="0" * 64)
    write_text_file(world.rabbits / pr.RECORD_FILE, pr.dumps(dataclasses.replace(rec, run=run)))
    done = _drill(world, hide=False)
    assert done.returncode == 2
    assert "requirements_sha256" in done.stderr
    assert not world.out.exists()
