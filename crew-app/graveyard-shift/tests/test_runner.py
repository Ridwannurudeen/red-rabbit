"""R3, R5, R7: whole nights against a stand-in ``python -m redrabbit`` (P4, P11)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from graveyard_shift.__main__ import main as cli_main
from graveyard_shift.records import parse_record
from graveyard_shift.runner import (
    get_night, latest_report_text, list_night_ids, list_nights, nights_dir, previous_valid, prune, run_nightly,
)
from graveyard_shift.scrub import find_leaks

from conftest import make_world

T0 = datetime(2026, 11, 24, 2, 0, 3, tzinfo=timezone.utc)


def tree_digest(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
    return out


def test_the_stand_in_is_what_python_imports(fake_rr, tmp_path):
    proc = subprocess.run(
        [sys.executable, "-c", "import redrabbit, sys; print(redrabbit.__file__)"],
        capture_output=True, encoding="utf-8", errors="replace", env=dict(os.environ), cwd=str(tmp_path),
    )
    assert proc.returncode == 0
    assert Path(proc.stdout.strip()).resolve().is_relative_to(fake_rr.path.resolve())


def test_first_night_writes_only_inside_the_output_folder(world, fake_rr):
    cfg, _, base = world
    fake_rr.record("night-a")
    repo_before = tree_digest(cfg.repo)
    rabbits_before = tree_digest(cfg.rabbits)
    other_before = {k: v for k, v in tree_digest(base).items() if not k.startswith(("out", "argv.log", "fakepath"))}

    result = run_nightly(cfg, now=T0)

    assert result.ok and result.stored
    assert tree_digest(cfg.repo) == repo_before
    assert tree_digest(cfg.rabbits) == rabbits_before
    after = tree_digest(base)
    assert {k: v for k, v in after.items() if not k.startswith(("out", "argv.log", "fakepath"))} == other_before
    night = nights_dir(cfg.out_dir) / result.night_id
    for name in ("report.md", "report.json", "drill.log", "drill/drill-record.json"):
        assert (night / name).is_file(), name
    assert (cfg.out_dir / "latest-report.md").read_text(encoding="utf-8") == result.report.text
    assert not (cfg.out_dir / ".lock").exists()
    (call,) = fake_rr.calls()
    assert "--confirm-credits" not in call and call[call.index("--gates") + 1 : call.index("--seeds")] == ["examples", "full"]
    assert Path(call[call.index("--out") + 1]).resolve().is_relative_to(cfg.out_dir.resolve())
    assert "First night" in result.report.text and "Kiro credits: none used." in result.report.text


def test_second_night_calls_out_the_gate_that_fell_asleep(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    first = run_nightly(cfg, now=T0)
    fake_rr.record("night-b")
    second = run_nightly(cfg, now=T0 + timedelta(days=1))
    assert second.ok and second.night_id > first.night_id
    assert "## Fell asleep (1)" in second.report.text
    assert "examples caught r1" in second.report.text
    assert second.report.data["previous_night"] == first.night_id
    assert not find_leaks(second.report.text)
    assert "bob" not in second.report.text and "alice" not in second.report.text
    assert get_night(cfg.out_dir, second.night_id) == second.report.text
    assert latest_report_text(cfg.out_dir) == second.report.text
    rows = list_nights(cfg.out_dir)
    assert [r["night"] for r in rows] == [second.night_id, first.night_id]
    assert rows[0]["fell_asleep"] == 1


def test_reviewer_gate_passes_confirm_flag_once_and_reports_credits(tmp_path, fake_rr):
    cfg, _ = make_world(tmp_path, gates=["examples", "full", "reviewer"])
    fake_rr.record("night-a")
    result = run_nightly(cfg, now=T0)
    (call,) = fake_rr.calls()
    assert call.count("--confirm-credits") == 1
    assert "Kiro credits: USED." in result.report.text
    assert "--kiro-cli" not in call


def test_input_rejected_is_a_failed_night_without_counts(world, fake_rr):
    cfg, _, _ = world
    fake_rr.mode("exit2")
    result = run_nightly(cfg, now=T0)
    assert not result.ok and result.status == "input_rejected"
    assert "NIGHT FAILED: input_rejected. Exit code: 2." in result.report.text
    assert "the spec folder is wrong" not in result.report.text
    assert "the spec folder is wrong" in (nights_dir(cfg.out_dir) / result.night_id / "drill.log").read_text(encoding="utf-8")


def test_failure_output_with_paths_and_secrets_stays_out_of_the_report(world, fake_rr):
    cfg, _, _ = world
    fake_rr.mode("fail")
    result = run_nightly(cfg, now=T0)
    assert result.status == "failed" and result.report.data["exit_code"] == 1
    assert "bob" not in result.report.text and "abcd1234" not in result.report.text
    assert "bob" in (nights_dir(cfg.out_dir) / result.night_id / "drill.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "mode,category",
    [("nomodule", "not_installed"), ("norecord", "no_record"), ("badjson", "bad_record"), ("deepjson", "bad_record")],
)
def test_failure_categories(world, fake_rr, mode, category):
    cfg, _, _ = world
    fake_rr.mode(mode)
    fake_rr.record("night-a")
    result = run_nightly(cfg, now=T0)
    assert result.status == category
    assert "No counts are shown" in result.report.text


def test_a_python_that_cannot_start_is_reported(world, tmp_path):
    cfg, _, _ = world
    broken = replace(cfg, python=str(tmp_path / "missing" / "python"))
    result = run_nightly(broken, now=T0)
    assert result.status == "not_installed"


def test_timeout_stops_the_drill_and_reports_it(world, fake_rr):
    cfg, _, _ = world
    fake_rr.mode("sleep")
    started = time.monotonic()
    result = run_nightly(replace(cfg, timeout_secs=2), now=T0)
    assert result.status == "timeout" and "Exit code: none" in result.report.text
    assert time.monotonic() - started < 25
    assert not (cfg.out_dir / ".lock").exists()


def test_a_failed_night_is_not_the_previous_night(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    first = run_nightly(cfg, now=T0)
    fake_rr.mode("exit2")
    failed = run_nightly(cfg, now=T0 + timedelta(days=1))
    fake_rr.mode("ok")
    fake_rr.record("night-b")
    third = run_nightly(cfg, now=T0 + timedelta(days=2))
    assert not failed.ok and third.report.data["previous_night"] == first.night_id
    prev_id, prev = previous_valid(cfg.out_dir, third.night_id)
    assert prev_id == first.night_id and prev is not None


def test_a_running_drill_blocks_a_second_one(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    cfg.out_dir.mkdir(parents=True)
    (cfg.out_dir / ".lock").write_text("1", encoding="utf-8")
    result = run_nightly(cfg, now=T0)
    assert result.status == "locked" and not result.stored
    assert fake_rr.calls() == []
    assert list_night_ids(cfg.out_dir) == []
    assert (cfg.out_dir / ".lock").exists(), "a lock we do not hold is left alone"


def test_a_stale_lock_is_replaced(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    cfg.out_dir.mkdir(parents=True)
    lock = cfg.out_dir / ".lock"
    lock.write_text("1", encoding="utf-8")
    old = time.time() - cfg.timeout_secs - 1000
    os.utime(lock, (old, old))
    assert run_nightly(cfg, now=T0).ok


def _big_record(n: int, caught_first: bool) -> dict:
    """A record with n escaped rabbits; rr-0000 is caught by examples only when caught_first."""
    rabbits, answers = [], []
    for k in range(n):
        rid = f"rr-{k:04d}"
        rabbits.append({
            "rabbit_id": rid, "promise_id": f"AC-{k}", "patch_id": f"p{k}", "status": "planted",
            "claim": "leaks a token under the run folder and stalls on the retry path forever and ever",
        })
        verdict = "CAUGHT" if (rid == "rr-0000" and caught_first) else "ESCAPED"
        answers.append({"rabbit_id": rid, "gate": "examples", "answer": {"verdict": verdict}})
    return {"rabbits": rabbits, "answers": answers, "base_commit": ("a" if caught_first else "b") * 40}


def test_a_large_night_is_a_valid_baseline_and_keeps_true_counts(world, fake_rr, tmp_path):
    """CROSSCHECK blocker A: with hundreds of escaped rabbits the old report.json grew past the read
    cap, so the night read back as 'no report' and the next night called itself the first night."""
    from graveyard_shift.runner import MAX_REPORT_CHARS

    cfg, _, _ = world
    n = 800  # the old unbounded report.json for this many rabbits exceeds MAX_REPORT_CHARS
    r1 = tmp_path / "rec1.json"
    r1.write_text(json.dumps(_big_record(n, caught_first=True)), encoding="utf-8")
    fake_rr.record_file(r1)
    first = run_nightly(cfg, now=T0)
    assert first.ok
    stored = (nights_dir(cfg.out_dir) / first.night_id / "report.json").read_text(encoding="utf-8")
    assert len(stored) < MAX_REPORT_CHARS, "report.json must stay within the read cap whatever the count"
    assert json.loads(stored)["got_through_count"] == n - 1

    r2 = tmp_path / "rec2.json"
    r2.write_text(json.dumps(_big_record(n, caught_first=False)), encoding="utf-8")
    fake_rr.record_file(r2)
    second = run_nightly(cfg, now=T0 + timedelta(days=1))
    assert second.ok
    assert second.report.data["first_night"] is False, "the large night must be usable as the baseline"
    assert second.report.data["previous_night"] == first.night_id
    assert second.report.data["fell_asleep_count"] == 1
    assert "## Fell asleep (1)" in second.report.text

    rows = list_nights(cfg.out_dir)
    assert [r["night"] for r in rows] == [second.night_id, first.night_id]
    assert rows[1]["status"] == "ok" and rows[1]["got_through"] == n - 1


def test_prune_keeps_the_newest_and_the_newest_good_night(world, fake_rr):
    cfg, _, _ = world
    cfg = replace(cfg, keep_runs=2)
    fake_rr.record("night-a")
    good = run_nightly(cfg, now=T0)
    fake_rr.mode("exit2")
    for d in (1, 2, 3):
        run_nightly(cfg, now=T0 + timedelta(days=d))
    ids = list_night_ids(cfg.out_dir)
    assert len(ids) == 3 and good.night_id in ids
    assert ids[0] > ids[1] > ids[2]


def test_prune_touches_only_well_formed_night_folders(world):
    cfg, _, _ = world
    nd = nights_dir(cfg.out_dir)
    for name in ("20260101T000000Z", "20260102T000000Z", "20260103T000000Z", "keep-me", "2026"):
        (nd / name).mkdir(parents=True)
    (nd / "keep-me" / "f.txt").write_text("x", encoding="utf-8")
    assert prune(cfg.out_dir, 2) == 1
    assert sorted(p.name for p in nd.iterdir()) == ["2026", "20260102T000000Z", "20260103T000000Z", "keep-me"]


def test_same_second_runs_get_distinct_night_ids(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    a = run_nightly(cfg, now=T0)
    b = run_nightly(cfg, now=T0)
    assert a.night_id != b.night_id


@pytest.mark.parametrize("bad", ["../x", "20261125T020005Z/..", "x", "", None, 5, "20261125T02000Z", "20261125T020005Z\n"])
def test_get_night_accepts_only_night_ids(world, bad):
    cfg, _, _ = world
    with pytest.raises(ValueError):
        get_night(cfg.out_dir, bad)


@settings(max_examples=60, deadline=None)
@given(st.text(max_size=40))
def test_property_get_night_never_reads_outside_nights(text):
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        (out / "secret.md").write_text("S", encoding="utf-8")
        try:
            got = get_night(out, text)
        except ValueError:
            return
        assert got != "S"


def test_cli_nightly_check_config_and_report(tmp_path, fake_rr, capsys):
    cfg, raw = make_world(tmp_path)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    fake_rr.record("night-a")
    assert cli_main(["check-config", "--config", str(path)]) == 0
    assert str(tmp_path) not in capsys.readouterr().out
    assert cli_main(["nightly", "--config", str(path)]) == 0
    assert "# Graveyard Shift: repo" in capsys.readouterr().out
    assert cli_main(["report", "--config", str(path)]) == 0
    assert "First night" in capsys.readouterr().out
    path.write_text(json.dumps({**raw, "gates": ["kiro"]}), encoding="utf-8")
    assert cli_main(["nightly", "--config", str(path)]) == 2
    assert len(fake_rr.calls()) == 1, "a rejected config starts no drill"
    assert parse_record(json.loads((nights_dir(cfg.out_dir) / list_night_ids(cfg.out_dir)[0] / "drill" / "drill-record.json").read_text(encoding="utf-8")))


# ---------------------------------------------------------------- RECHECK blockers D, H and a note

def test_after_ten_failed_nights_the_stored_baseline_is_still_used(world, fake_rr, tmp_path):
    """RECHECK blocker D: after 10 failed nights the newest stored good night must still be the
    baseline, never 'First night'."""
    cfg, _, _ = world
    n = 5
    rec_ok0 = tmp_path / "rec-ok0.json"
    rec_ok0.write_text(json.dumps(_big_record(n, caught_first=True)), encoding="utf-8")
    fake_rr.record_file(rec_ok0)
    first = run_nightly(cfg, now=T0)
    assert first.ok

    fake_rr.mode("fail")
    for d in range(1, 11):
        run_nightly(cfg, now=T0 + timedelta(days=d))

    rec_ok11 = tmp_path / "rec-ok11.json"
    rec_ok11.write_text(json.dumps(_big_record(n, caught_first=False)), encoding="utf-8")
    fake_rr.record_file(rec_ok11)
    fake_rr.mode("ok")
    last = run_nightly(cfg, now=T0 + timedelta(days=11))

    assert last.ok
    assert last.report.data["first_night"] is False
    assert last.report.data["previous_night"] == first.night_id
    assert "First night" not in last.report.text
    assert last.report.data["fell_asleep_count"] == 1


def test_a_claim_with_a_lone_surrogate_does_not_crash_the_night(world, fake_rr, tmp_path):
    """RECHECK blocker H: a claim holding a lone surrogate must not crash the write, and must never
    be posted raw."""
    cfg, _, _ = world
    lone = chr(0xD800)  # a lone surrogate, built at runtime
    raw = {
        "rabbits": [{"rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1",
                     "claim": "Writes " + lone + " cache", "status": "planted"}],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
        "base_commit": "a" * 40,
    }
    rec = tmp_path / "rec.json"
    rec.write_text(json.dumps(raw), encoding="utf-8")  # json.dumps escapes the lone surrogate
    fake_rr.record_file(rec)
    result = run_nightly(cfg, now=T0)
    assert result.ok and result.stored
    assert lone not in result.report.text
    assert result.report.data["got_through"][0]["claim"] == "[x]"


def test_list_nights_does_not_crash_on_a_hand_edited_count(world):
    """RECHECK note: a report.json whose count field holds a non-list must not crash the listing."""
    cfg, _, _ = world
    night = nights_dir(cfg.out_dir) / "20261125T020000Z"
    night.mkdir(parents=True)
    (night / "report.json").write_text(
        json.dumps({"status": "ok", "got_through": 7, "fell_asleep": 3}), encoding="utf-8"
    )
    rows = list_nights(cfg.out_dir)
    assert rows == [{
        "night": "20261125T020000Z", "status": "ok", "commit": "unknown",
        "got_through": 0, "fell_asleep": 0, "credits_used": False,
    }]


@pytest.mark.parametrize("value", [
    "ada.lovelace@example.com /home/ada/secret ghp_abcdefghijklmnopqrstuvwx",
    "/home/ada/secret", "unexpected", None, [], {}, 7,
])
def test_list_nights_validates_tampered_stored_fields(world, value):
    cfg, _, _ = world
    night = nights_dir(cfg.out_dir) / "20261125T020000Z"
    night.mkdir(parents=True)
    path = night / "report.json"
    for status in ("ok", "failed", value):
        path.write_text(json.dumps({"status": status, "commit": value, "category": value}), encoding="utf-8")
        (row,) = list_nights(cfg.out_dir)
        assert row["status"] == (status if status in ("ok", "failed") else "unknown")
        if status == "ok":
            assert row["commit"] == "unknown"  # a commit is hex or it is not shown
        else:
            assert row["category"] == "failed"
        assert row["night"] == night.name
        if status == "ok":
            assert row == {"night": night.name, "status": "ok", "commit": "unknown",
                           "got_through": 0, "fell_asleep": 0, "credits_used": False}
        else:
            assert row == {"night": night.name, "status": row["status"], "category": "failed"}


@pytest.mark.parametrize("category", [
    "input_rejected", "failed", "timeout", "not_installed", "no_record", "bad_record", "locked", "unsafe_output",
])
def test_list_nights_keeps_known_failure_categories(world, category):
    cfg, _, _ = world
    night = nights_dir(cfg.out_dir) / "20261125T020000Z"
    night.mkdir(parents=True)
    (night / "report.json").write_text(json.dumps({"status": "failed", "category": category}), encoding="utf-8")
    (row,) = list_nights(cfg.out_dir)
    assert row == {"night": night.name, "status": "failed", "category": category}


# ---------------------------------------------------------------- round 4: runner follow-ups

def test_a_report_withheld_at_store_time_is_the_one_returned_and_the_night_is_not_ok(world, fake_rr, monkeypatch):
    import graveyard_shift.runner as runner

    cfg, _, _ = world
    fake_rr.record("night-a")
    monkeypatch.setattr(runner, "passes", lambda report, allow=None: False)
    result = run_nightly(cfg, now=T0)
    assert result.status == "withheld" and not result.ok and result.stored
    assert result.report.data["category"] == "withheld" and result.report.data["status"] == "failed"
    night = nights_dir(cfg.out_dir) / result.night_id
    assert (night / "report.md").read_text(encoding="utf-8") == result.report.text
    assert json.loads((night / "report.json").read_text(encoding="utf-8")) == result.report.data
    assert (cfg.out_dir / "latest-report.md").read_text(encoding="utf-8") == result.report.text
    assert "NIGHT FAILED: withheld" in result.report.text


def test_a_clean_night_is_still_ok_and_returns_what_was_stored(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    result = run_nightly(cfg, now=T0)
    assert result.status == "ok" and result.ok and result.report.data["status"] == "ok"
    night = nights_dir(cfg.out_dir) / result.night_id
    assert (night / "report.md").read_text(encoding="utf-8") == result.report.text


def test_a_failed_night_report_is_built_with_the_allowlist(world, fake_rr, monkeypatch):
    import graveyard_shift.runner as runner
    from graveyard_shift.allow import Allow

    cfg, _, _ = world
    fake_rr.mode("exit2")
    seen = []
    original = runner.build_failure_report

    def spy(*args, **kwargs):
        seen.append(kwargs.get("allow", args[5] if len(args) > 5 else None))
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "build_failure_report", spy)
    result = run_nightly(cfg, now=T0)
    assert result.status == "input_rejected"
    assert seen and all(isinstance(a, Allow) for a in seen)


def test_the_report_command_reads_with_the_repository_allowlist(tmp_path, fake_rr, monkeypatch, capsys):
    import graveyard_shift.__main__ as cli
    from graveyard_shift.allow import Allow

    _, raw = make_world(tmp_path)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    seen = []

    def spy(out_dir, allow=None):
        seen.append(allow)
        return "ok text"

    monkeypatch.setattr(cli, "latest_report_text", spy)
    assert cli_main(["report", "--config", str(path)]) == 0
    assert len(seen) == 1 and isinstance(seen[0], Allow)
