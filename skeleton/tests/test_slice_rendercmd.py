"""Slice task 5.7: the render command."""

from __future__ import annotations

import importlib
import json
import subprocess

import pytest

from redrabbit.records import GateAnswer, CodeRabbit, DrillRecord, Promise, drill_record_to_dict

replay_module = importlib.import_module("redrabbit.replay")


@pytest.fixture(autouse=True)
def no_subprocess(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("render must not start a process")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)


def _record() -> DrillRecord:
    rabbit = CodeRabbit("r1", "1", "patch", "0" * 40, "claim", "", "planted")
    return DrillRecord(
        base_commit="a" * 40, spec_file="specs/s", spec_hash="b" * 64, rabbits=[rabbit],
        answers={("r1", "examples", 0): GateAnswer(verdict="CAUGHT", gate="examples", exit_code=1, stdout_excerpt="", reason="failed", detail={"seed": 0})},
        baseline_answers={}, worktree_paths=[], planted_count=1,
        started_at="2025-01-01T00:00:00+00:00", ended_at="2025-01-01T00:00:01+00:00",
        commands=[], python_version="3.12", pytest_version="8", hypothesis_version="6",
        git_version="git", reviewer_answers_present=False,
        criteria=[Promise(id="1", text="1. WHEN a THEN b", source_line=3)],
    )


def _run(record_path, out):
    return replay_module.main(["render", "--record", str(record_path), "--out", str(out)])


def test_missing_file(tmp_path, capsys):
    out = tmp_path / "out"
    assert _run(tmp_path / "none.json", out) == 2
    assert "none.json" in capsys.readouterr().err
    assert not out.exists()


def test_invalid_json(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    out = tmp_path / "out"
    assert _run(bad, out) == 2
    assert "bad.json" in capsys.readouterr().err
    assert not out.exists()


def test_codec_failure(tmp_path, capsys):
    bad = tmp_path / "codec.json"
    bad.write_text(json.dumps({"base_commit": 1}), encoding="utf-8")
    out = tmp_path / "out"
    assert _run(bad, out) == 2
    assert "codec.json" in capsys.readouterr().err
    assert not out.exists()


def test_good_record_writes_both_maps(tmp_path):
    path = tmp_path / "record.json"
    path.write_text(json.dumps(drill_record_to_dict(_record())), encoding="utf-8")
    out = tmp_path / "out"
    assert _run(path, out) == 0
    assert (out / "promise-map.txt").is_file()
    assert (out / "promise-map.html").is_file()
    assert b"\r" not in (out / "promise-map.txt").read_bytes()


@pytest.mark.parametrize("mixed", [False, True])
def test_rendered_maps_exclude_controls_from_strength(tmp_path, mixed):
    rec = _record()
    rec.rabbits[0].rabbit_id = "ctl-clean-1"
    rec.answers = {("ctl-clean-1", gate, seed): answer
                   for (_rid, gate, seed), answer in rec.answers.items()}
    if mixed:
        ordinary = _record()
        ordinary.answers[("r1", "examples", 0)] = GateAnswer(
            verdict="ESCAPED", gate="examples", exit_code=0, reason="passed", detail={"seed": 0},
        )
        rec.rabbits.extend(ordinary.rabbits)
        rec.answers.update(ordinary.answers)
        rec.planted_count += ordinary.planted_count
    path = tmp_path / "record.json"
    path.write_text(json.dumps(drill_record_to_dict(rec)), encoding="utf-8")
    out = tmp_path / "out"
    assert _run(path, out) == 0
    for name in ("promise-map.txt", "promise-map.html"):
        page = " ".join((out / name).read_text(encoding="utf-8").split())
        assert "AWAKE" not in page
        assert "Controls are excluded from gate strength ratings and tallies." in page
        assert "Excluded rabbit ids: ctl-clean-1" in page
        if mixed:
            assert "examples: ASLEEP - caught 0, escaped 1 | did not run 0" in page
        else:
            assert " - caught " not in page
