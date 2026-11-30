"""Planter: the drill reads planter-record.json (NOT TESTED rows, notices, exit code 2).

Real temporary repository from the slice world; no test starts kiro-cli.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
from pathlib import Path

import pytest

from _slice_world import World
from redrabbit.inputs import read_requirements
from redrabbit.outfiles import write_text_file
from redrabbit.planter import plantrecord as pr
from test_plant_record import COMMIT, make_record, not_tested, valid_entry

replay_module = importlib.import_module("redrabbit.replay")


def test_control_notices_do_not_certify_cleanliness():
    from redrabbit.drillcmd import CONTROLS_MIXED_NOTICE, CONTROLS_NOTICE

    for notice in (CONTROLS_NOTICE, CONTROLS_MIXED_NOTICE):
        assert "unverified" in notice and "observations" in notice
        assert "clean control should read escaped" not in notice


@pytest.fixture
def world(monkeypatch):
    w = World()
    w.env(monkeypatch)
    yield w
    w.close()


def _run(world, capsys, *extra):
    code = replay_module.main(world.argv("--gates", "examples", *extra, agent=False))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def _only_rabbit_1(world) -> None:
    (world.rabbits / "rabbits.json").write_text(
        json.dumps({"rabbits": [
            {"diff": "rabbit-1.diff", "criterion": "1", "description": "value becomes 2"}]}),
        encoding="utf-8",
    )
    (world.rabbits / "rabbit-2.diff").unlink()


def _write_record(world, base_commit: str | None = None, sha: str | None = None,
                  promises=None) -> Path:
    spec = read_requirements(world.repo, world.sha, Path("specs/s"))
    rec = make_record(promises if promises is not None else
                      [valid_entry("1", 1), not_tested("2", 2, "no witness", "no file")])
    run = dataclasses.replace(
        rec.run,
        base_commit=base_commit or world.sha,
        requirements_sha256=sha or spec.sha256,
    )
    rec = dataclasses.replace(rec, run=run)
    path = world.rabbits / pr.RECORD_FILE
    write_text_file(path, pr.dumps(rec))
    return path


def _record(world) -> dict:
    with open(world.out / "drill-record.json", encoding="utf-8") as fh:
        return json.load(fh)


def test_planter_record_gives_not_tested_row(world, capsys):
    _only_rabbit_1(world)
    _write_record(world)
    code, out, err = _run(world, capsys)
    assert code == 0, err
    assert _record(world)["not_tested"] == {"2": "no witness: no file"}
    text = (world.out / "promise-map.txt").read_text(encoding="utf-8")
    assert "NOT TESTED" in text
    assert "not tested: no witness: no file" in text
    html = (world.out / "promise-map.html").read_text(encoding="utf-8")
    assert "<summary>NOT TESTED</summary><p>reason: no witness: no file</p>" in html
    assert "controls run" not in out and "notice" not in out


def test_no_record_file_keeps_the_old_behaviour(world, capsys):
    _only_rabbit_1(world)
    code, _, err = _run(world, capsys)
    assert code == 0, err
    assert "not_tested" not in _record(world)
    text = (world.out / "promise-map.txt").read_text(encoding="utf-8")
    assert "NOT TESTED" not in text and "not tested:" not in text


def test_promise_with_a_rabbit_ignores_its_entry(world, capsys):
    _only_rabbit_1(world)
    _write_record(world, promises=[not_tested("1", 1, "no witness", "x"),
                                   not_tested("2", 2, "no witness", "y")])
    code, _, err = _run(world, capsys)
    assert code == 0, err
    text = (world.out / "promise-map.txt").read_text(encoding="utf-8")
    assert "not tested: no witness: y" in text
    assert "not tested: no witness: x" not in text


def test_invalid_record_file_exits_2(world, capsys):
    (world.rabbits / pr.RECORD_FILE).write_text("{not json", encoding="utf-8")
    code, _, err = _run(world, capsys)
    assert code == 2
    assert pr.RECORD_FILE in err
    assert not world.out.exists()


def test_requirements_hash_mismatch_exits_2_naming_both(world, capsys):
    bad = "f" * 64
    _write_record(world, sha=bad)
    spec = read_requirements(world.repo, world.sha, Path("specs/s"))
    code, _, err = _run(world, capsys)
    assert code == 2
    assert bad in err and spec.sha256 in err and pr.RECORD_FILE in err
    assert not world.out.exists()


def test_other_base_commit_prints_a_notice_and_continues(world, capsys):
    _only_rabbit_1(world)
    _write_record(world, base_commit=COMMIT)
    code, out, err = _run(world, capsys)
    assert code == 0, err
    notice = [ln for ln in out.splitlines() if ln.startswith("notice:")]
    assert len(notice) == 1
    assert COMMIT in notice[0] and world.sha in notice[0]


def _rename_to_controls(world, names: dict[str, str]) -> None:
    entries = []
    for old, new in names.items():
        (world.rabbits / f"{old}.diff").rename(world.rabbits / f"{new}.diff")
        crit = "1" if old == "rabbit-1" else "2"
        entries.append({"diff": f"{new}.diff", "criterion": crit, "description": f"control {new}"})
    (world.rabbits / "rabbits.json").write_text(json.dumps({"rabbits": entries}), encoding="utf-8")


@pytest.mark.parametrize("names", [
    {"rabbit-1": "ctl-loud-1", "rabbit-2": "ctl-clean-1"},
    {"rabbit-1": "marked-loud", "rabbit-2": "marked-clean"},
])
def test_controls_notice_when_every_id_is_a_control(world, capsys, names):
    _rename_to_controls(world, names)
    code, out, err = _run(world, capsys)
    assert code == 0, err
    assert ("controls run: a loud control should read caught; clean controls are unverified. "
            "Gate verdicts are observations, not proof of cleanliness.") in out.splitlines()
    for name in ("promise-map.txt", "promise-map.html"):
        page = " ".join((world.out / name).read_text(encoding="utf-8").split())
        assert "AWAKE" not in page and " - caught " not in page
        assert "Controls are excluded from gate strength ratings and tallies." in page
        assert "Excluded rabbit ids: " + ", ".join(sorted(names.values())) in page


def test_mixed_notice_when_only_some_ids_are_controls(world, capsys):
    _rename_to_controls(world, {"rabbit-1": "ctl-loud-1"})
    (world.rabbits / "rabbits.json").write_text(
        json.dumps({"rabbits": [
            {"diff": "ctl-loud-1.diff", "criterion": "1", "description": "control loud: x"},
            {"diff": "rabbit-2.diff", "criterion": "2", "description": "other becomes 2"}]}),
        encoding="utf-8",
    )
    code, out, err = _run(world, capsys)
    assert code == 0, err
    lines = [ln for ln in out.splitlines() if "mixed" in ln]
    assert len(lines) == 1 and "gate strength ratings and tallies exclude controls" in lines[0]
    assert not any(ln.startswith("controls run:") for ln in out.splitlines())
    for name in ("promise-map.txt", "promise-map.html"):
        page = " ".join((world.out / name).read_text(encoding="utf-8").split())
        assert "examples: AWAKE - caught 1, escaped 0 | did not run 0" in page
        assert "Excluded rabbit ids: ctl-loud-1" in page


def test_no_notice_without_control_ids(world, capsys):
    code, out, err = _run(world, capsys)
    assert code == 0, err
    assert "controls" not in out


def test_drill_on_an_empty_rabbit_list_exits_2(world, capsys):
    # Requirement 11.9: the empty case that Property 8 does not cover.
    for diff in world.rabbits.glob("*.diff"):
        diff.unlink()
    (world.rabbits / "rabbits.json").write_text(json.dumps({"rabbits": []}), encoding="utf-8")
    code, _, err = _run(world, capsys)
    assert code == 2
    assert "*.diff" in err or "rabbit" in err
    assert not world.out.exists()
