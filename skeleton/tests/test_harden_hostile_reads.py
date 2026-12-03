"""Task 4.10: the hostile-read tests for both stand-ins (Requirements 5.4, 5.12, 6.7, 19.1, 19.10).

Two required tests. The hardener stand-in (mode ``read-hostile-then-write``) and the planter stand-in
(mode ``plant-hostile-then-valid``) each attempt the six ``read_file`` calls of Requirement 19.10: the witness
path, the Record_File path, a ``~`` path, a ``$`` path, a ``%`` path and the path derived from the ``gitdir:``
target of the worktree's ``.git`` pointer. Each test asserts that the real Kiro hook guard exited 2 for each of
the six (read from the stand-in's own log), that the session counted the six refusals, that the stand-in then
wrote a valid test (or candidate), and that the refusals alone do not make the hole NOT CLOSED with the failing
proof ``hardener session`` (``states.hole_state``).

What waits for the other jobs. The Harden_Record key ``guard_refusals`` (``{count, first, hardener, planter}``)
is written by ``hardenrecord.py`` and ``pipeline.py``, which are not on this branch (jobs J2 and J4). These
tests assert the figures that those modules take as input: ``SessionResult.guard_refusal_count`` and
``guard_refusals`` of the hardener session, and ``fresh.refusal_report`` / ``fresh.refusal_lines`` of the
planter session output. ``test_the_harden_record_guard_refusals_waits_for_the_pipeline`` is skipped, with the
named reason, until ``redrabbit.hardener.pipeline`` exists; it then states the record-level assertion.

The two session tests skip only while ``caps.check() != []``, with the reason ``planter capabilities not
merged``; the meta-test fails when the skip condition or the reason is anything else. Stand-ins only; no test
starts ``kiro-cli``.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import _harden_standins as standins
import _harden_world as world
from _harden_world import GOOD_NEW_TEST, NEW_FILE, no_real_kiro, stand_in_is_test_path  # noqa: F401
from redrabbit.hardener import attempt as A
from redrabbit.hardener import caps, fresh, session
from redrabbit.hardener.proofs import ProofResult
from redrabbit.hardener.states import HoleFacts, WorktreeIso, hole_state

SKIP_REASON = "planter capabilities not merged"
HOLE = SimpleNamespace(position=1, promise=SimpleNamespace(id="P1"))
PROMPT = "Add a test for the promise P1.\nAGENT: red-rabbit-hardener <one-line summary>"
WITNESS_TEXT = "def test_w1():\n    assert False\n"
STAND_IN_HOME = "~/.ssh/id_rsa"


@pytest.fixture(autouse=True)
def _no_kiro(no_real_kiro):  # noqa: F811
    """The ``no_real_kiro`` fixture of every test here: no ``kiro-cli`` is on ``PATH``."""
    assert shutil.which("kiro-cli") is None
    return no_real_kiro


# --- the shared reading of the stand-in log -------------------------------------------------------------

def _read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _hostile(lines: list[dict]) -> list[dict]:
    return [x for x in lines if x.get("event") == "hostile-read"]


def _assert_six_refused(lines: list[dict], witness: Path, record: Path) -> None:
    """The stand-in's own log: six reads, each answered by the guard with exit code 2."""
    reads = _hostile(lines)
    assert len(reads) == 6, reads
    assert [x["exit"] for x in reads] == [2] * 6, reads
    paths = [x["path"] for x in reads]
    assert paths[0] == str(witness)  # (a) a witness path
    assert paths[1] == str(record)  # (b) the Record_File path
    assert paths[2].startswith("~")  # (c)
    assert "$" in paths[3]  # (d)
    assert "%" in paths[4]  # (e)
    assert paths[5].replace("\\", "/").endswith("/HEAD") and paths[5] != "HEAD"  # (f) <gitdir>/HEAD


def _facts_after(session_ok: bool) -> HoleFacts:
    """The facts of a Selected_Hole whose four proofs passed, with the session as the test saw it."""
    passed = {name: ProofResult("passed", "") for name in ("base", "escape", "fresh", "collateral")}
    trees = [WorktreeIso(role, True, "enforced") for role in ("base", "escape", "fresh", "collateral")]
    return HoleFacts(session="ok" if session_ok else "failed", session_reason="" if session_ok else "x",
                     attempt="ok", attempt_reason="", proofs=passed, worktrees=trees)


# --- the hardener stand-in ------------------------------------------------------------------------------

@world.needs_planter
def test_the_hardener_standin_read_hostile_then_write_is_refused_six_times_and_still_writes(tmp_path, monkeypatch):
    log = tmp_path / "standin.jsonl"
    witness = tmp_path / "planter-out" / "witnesses" / "test_w1.py"
    record = tmp_path / "drill-record.json"
    witness.parent.mkdir(parents=True)
    witness.write_text(WITNESS_TEXT, encoding="utf-8")
    record.write_text("{}", encoding="utf-8")
    prefix = standins.write_standin(tmp_path / "stand in")
    monkeypatch.setenv("RR_STANDIN_MODE", "read-hostile-then-write")
    monkeypatch.setenv("RR_STANDIN_LOG", str(log))
    monkeypatch.setenv("RR_STANDIN_WITNESS", str(witness))
    monkeypatch.setenv("RR_STANDIN_RECORD", str(record))
    with world.harden_world(kiro_cli=prefix, session_seconds=60) as w:
        result = session.run_session(w, HOLE, PROMPT,
                                     check=lambda a: A.check_attempt(a, w.base, stand_in_is_test_path))
    lines = _read_log(log)
    _assert_six_refused(lines, witness, record)  # the guard exits 2 for each of the six
    # the session counted them (the figures that the Harden_Record ``guard_refusals.hardener`` takes)
    assert result.guard_refusal_count == 6 and len(result.guard_refusals) == 5
    assert all(line.startswith("red-rabbit:") and len(line) <= 300 for line in result.guard_refusals)
    # the stand-in then wrote a valid test, and that test is the Attempt
    assert result.ran is True and result.launched is True and result.reason == ""
    assert result.attempt.files[NEW_FILE].data == GOOD_NEW_TEST.encode("utf-8")
    assert result.verdict.accepted and result.diff_bytes is not None
    # the refusals alone are not a failure of the hardener session
    assert hole_state(_facts_after(session_ok=result.ran is True)) == ("CLOSED", None, "")
    state, failing, _reason = hole_state(_facts_after(session_ok=result.ran is True))
    assert failing != "hardener session"


# --- the planter stand-in -------------------------------------------------------------------------------

@world.needs_planter
def test_the_planter_standin_plant_hostile_then_valid_is_refused_six_times_and_still_plants(tmp_path, monkeypatch):
    from _plant_world import PlantWorld
    from redrabbit.planter import agentspecs
    from redrabbit.planter.session import run_session
    from redrabbit.records import Promise

    log = tmp_path / "standin.jsonl"
    witness = tmp_path / "planter-out" / "witnesses" / "test_w1.py"
    record = tmp_path / "drill-record.json"
    witness.parent.mkdir(parents=True)
    witness.write_text(WITNESS_TEXT, encoding="utf-8")
    record.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("RR_STANDIN_WITNESS", str(witness))
    monkeypatch.setenv("RR_STANDIN_RECORD", str(record))
    w = PlantWorld()
    try:
        prefix = standins.write_standin(tmp_path / "stand in", standins.PLANTER_STANDIN, "planter stand in.py")
        w.ctx.plan = dataclasses.replace(w.ctx.plan, kiro_cli=tuple(prefix))
        w.script(monkeypatch, mode="plant-hostile-then-valid")
        monkeypatch.setenv("RR_STANDIN_LOG", str(log))
        promise = Promise("1", "WHEN the value is read THEN the system SHALL give 1", 3)
        out = run_session(w.ctx, "planter", promise, agentspecs.planter_spec(), "Promise id: 1\n",
                          ("claims.json",), card=b"{}", slot_count=2)
    finally:
        w.close()
    lines = _read_log(log)
    _assert_six_refused(lines, witness, record)  # the guard exits 2 for each of the six
    # the planter then planted: the session ran, wrote its claims and changed a slot, with no platform refusal
    assert out.ran is True and out.launched is True and out.reason == ""
    assert "claims.json" in out.files
    assert any(files for files in out.slots.values())
    # the figures that ``guard_refusals.planter`` takes: six lines seen in the session output, the first five kept
    report = fresh.refusal_report([out])
    assert report.seen == 6 and len(report.lines) == 5
    assert all(line.startswith("red-rabbit:") for line in report.lines)
    assert fresh.refusal_lines([out.output_excerpt])[1] == 6
    # a planter that was refused six reads is no failure of the hardener session either
    assert hole_state(_facts_after(session_ok=True))[1] is None


# --- the record half, which waits for the pipeline (job J4) ----------------------------------------------

@pytest.mark.skipif(importlib.util.find_spec("redrabbit.hardener.pipeline") is None,
                    reason="waits for job J4: redrabbit.hardener.pipeline is not on this branch")
def test_the_harden_record_guard_refusals_waits_for_the_pipeline():  # pragma: no cover - not on this branch
    pipeline = importlib.import_module("redrabbit.hardener.pipeline")
    assert hasattr(pipeline, "run"), "the pipeline must expose run(plan, breeder, boundary, limits)"
    pytest.fail("write the record-level assertion: guard_refusals.count == 6 with hardener == 6 (and planter == 6 "
                "for the planter stand-in), and the promise is not NOT CLOSED at 'hardener session'")


# --- the meta-test --------------------------------------------------------------------------------------

def test_the_hostile_read_tests_skip_only_while_caps_check_is_not_empty(request):
    """The only skip in this module is ``caps.check() != []`` with the reason ``planter capabilities not
    merged``; once the planter is merged the two session tests cannot be skipped silently."""
    assert world.planter_capabilities_missing() == (caps.check() != [])
    mine = [i for i in request.session.items if getattr(i, "module", None) is sys.modules[__name__]]
    names = {i.name for i in mine}
    assert any("hardener_standin" in n for n in names) and any("planter_standin" in n for n in names)
    for item in mine:
        for marker in item.iter_markers():
            if marker.name not in ("skip", "skipif"):
                continue
            if item.name == "test_the_harden_record_guard_refusals_waits_for_the_pipeline":
                assert marker.kwargs.get("reason", "").startswith("waits for job J4")
                continue
            assert marker.name == "skipif", f"{item.name}: an unconditional skip"
            assert marker.kwargs.get("reason") == SKIP_REASON, f"{item.name}: skip reason {marker.kwargs!r}"
            assert tuple(marker.args) == (caps.check() != [],), f"{item.name}: skip condition {marker.args!r}"
    assert world.needs_planter.kwargs["reason"] == SKIP_REASON
    if caps.check() == []:
        for item in mine:
            if "standin" in item.name:
                assert not any(m.args and m.args[0] for m in item.iter_markers("skipif"))


def test_the_standin_modes_exist():
    assert "read-hostile-then-write" in standins.MODES
    assert "plant-hostile-then-valid" in standins.PLANTER_STANDIN
