"""Dry-run findings: the real drill refuses a repository without containment, so each night installs it."""

from __future__ import annotations

from datetime import datetime, timezone

from graveyard_shift.runner import build_containment_command, nights_dir, run_nightly

T0 = datetime(2026, 12, 3, 2, 0, 3, tzinfo=timezone.utc)


def test_containment_command_is_an_argument_list_for_the_configured_repo(world):
    cfg, _, _ = world
    cmd = build_containment_command(cfg)
    assert cmd == [cfg.python, "-m", "redrabbit", "containment", "install", str(cfg.repo)]


def test_a_night_installs_containment_before_the_drill(world, fake_rr, monkeypatch):
    # The stand-in refuses to drill until containment was installed, as the real drill does.
    cfg, _, _ = world
    monkeypatch.setenv("FAKE_RR_REQUIRE_CONTAINMENT", "1")
    fake_rr.record("night-a")
    result = run_nightly(cfg, now=T0)
    assert result.ok, result.report.text
    installs = [line for line in fake_rr.containment_log.read_text(encoding="utf-8").splitlines() if line]
    assert len(installs) == 1 and "containment" in installs[0] and str(cfg.repo).replace("\\", "\\\\") in installs[0]
    assert len(fake_rr.calls()) == 1  # the install is not a second drill


def test_a_second_night_installs_again_and_still_runs(world, fake_rr, monkeypatch):
    cfg, _, _ = world
    monkeypatch.setenv("FAKE_RR_REQUIRE_CONTAINMENT", "1")
    fake_rr.record("night-a")
    assert run_nightly(cfg, now=T0).ok
    later = datetime(2026, 12, 4, 2, 0, 3, tzinfo=timezone.utc)
    assert run_nightly(cfg, now=later).ok
    assert len(fake_rr.containment_log.read_text(encoding="utf-8").splitlines()) == 2


def test_a_failed_install_is_a_failed_night_and_the_drill_never_starts(world, fake_rr):
    cfg, _, _ = world
    fake_rr.mode("contfail")
    result = run_nightly(cfg, now=T0)
    assert result.status == "containment_failed" and not result.ok
    assert "NIGHT FAILED: containment_failed. Exit code: 1." in result.report.text
    assert "Kiro credits: none used." in result.report.text
    assert fake_rr.calls() == []
    log = (nights_dir(cfg.out_dir) / result.night_id / "drill.log").read_text(encoding="utf-8")
    assert "containment install exit 1" in log


def test_an_install_that_times_out_is_a_containment_failure_not_a_drill_timeout(world, fake_rr):
    from dataclasses import replace
    cfg, _, _ = world
    fake_rr.mode("contsleep")  # the stand-in install sleeps 30 s, far past the 2 s limit
    result = run_nightly(replace(cfg, timeout_secs=2, gates=("examples", "reviewer")), now=T0)
    assert result.status == "containment_failed" and not result.ok
    assert "NIGHT FAILED: containment_failed." in result.report.text
    assert "timeout" not in result.report.text.lower().replace("containment install timeout", "")
    assert "Kiro credits: none used." in result.report.text
    assert fake_rr.calls() == []
    log = (nights_dir(cfg.out_dir) / result.night_id / "drill.log").read_text(encoding="utf-8")
    assert "containment install timeout after 2s" in log
