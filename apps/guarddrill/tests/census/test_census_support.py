"""Smoke tests of the shared test support (_census_support.py). Real git, no mocks, no bwrap."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _census_support as sup  # noqa: E402
from guarddrill.census import drive  # noqa: E402
from guarddrill.census.records import decode_record, encode_record  # noqa: E402


@pytest.fixture()
def root():
    with sup.TempRoot() as path:
        yield path


def test_source_builder_makes_real_commit_with_plumbing_only_entries(root):
    src = sup.build_source(root, sup.tree_symlinks() + sup.tree_gitlinks()[1:])
    listing = sup.git(["--git-dir=" + str(src.bare), "ls-tree", "-r", src.sha], src.bare)
    assert "120000" in listing and "160000" in listing
    assert len(src.sha) == 40


def test_fake_cloner_clones_with_the_shared_checks(root):
    src = sup.build_files_source(root, sup.valid_guard_files())
    work = root / "work"
    work.mkdir()
    dirs = sup.make_clone_dirs(work)
    cloner = sup.fake_cloner({sup.URL: src.bare})
    result = cloner(sup.make_entry(sha=src.sha), work, dirs)
    assert result.ok, result.reasons
    assert (dirs.clone / ".kiro" / "hooks" / "guard.json").is_file()


def test_fake_cloner_rejects_a_symlink_tree(root):
    src = sup.build_source(root, sup.tree_symlinks())
    work = root / "work"
    work.mkdir()
    result = sup.fake_cloner({sup.URL: src.bare})(
        sup.make_entry(sha=src.sha), work, sup.make_clone_dirs(work))
    assert result.reasons == ("tree rejected",)


def test_scripted_cloner_gate_and_spawn_recorder(root):
    work = root / "work"
    work.mkdir()
    cloner = sup.scripted_cloner(files={"a.txt": "x"})
    dirs = sup.make_clone_dirs(work, "C02")
    assert cloner(sup.make_entry(), work, dirs).ok
    assert (dirs.clone / "a.txt").read_text(encoding="utf-8") == "x"
    assert cloner.calls[0][0] == "C02"
    gate = sup.fake_gate(ok=False, reason="no")
    assert gate(None).reason == "no" and len(gate.calls) == 1
    rec = sup.SpawnRecorder()
    rec(["git", "status"], work, {}, 5)
    assert len(rec.git_calls()) == 1


def test_spawn_recorder_blocks_popen(monkeypatch):
    import subprocess

    rec = sup.SpawnRecorder()
    rec.patch_popen(monkeypatch)
    with pytest.raises(OSError):
        subprocess.run(["git", "--version"])
    assert rec.git_calls()


def test_bwrap_observer_records_and_runs_nothing(root):
    obs = sup.BwrapObserver(existing=["/usr", "/bin"])
    argv = obs.observe(str(root), ["true"], prefixes=())
    assert argv[0] == "bwrap" and "--unshare-all" in argv
    assert obs.calls == [argv]


def test_sentinel_kiro_cli_and_markers(root):
    marker = sup.Marker(root)
    folder = sup.sentinel_kiro_cli(root, marker)
    assert (folder / "kiro-cli").is_file() and not marker.hit
    assert str(folder) in sup.path_with_sentinel(folder).split(";" if sys.platform == "win32" else ":")


def test_fixtures_are_recorded_with_reasons_and_shaped(root):
    for name in ("hook_malformed", "hook_oversized", "hook_too_deep", "hook_missing_script",
                 "agent_bad_rule", "symlink_in_guard_folder", "no_guard", "findings_only",
                 "all_oversized", "hostile_hook", "import_traps", "submodule_and_lfs"):
        assert sup.FIXTURE_REASONS[name]
    big = next(iter(sup.fixture_hook_oversized().values()))
    assert len(big) > sup.CENSUS_MAX_GUARD_FILE_BYTES
    json.loads(next(iter(sup.fixture_hook_missing_script().values())))
    marker = sup.Marker(root)
    assert set(sup.import_trap_files(marker)) >= {"guarddrill.py", "redrabbit.py", "sitecustomize.py",
                                                  "conftest.py"}
    script = sup.marker_script(root, marker)
    env = sup.attack_environment(script, base={})
    assert all(name in env for name in sup.INHERITED_GIT_VARIABLES)
    compile(sup.hostile_hook_script({"canaries": {}, "outside": "x", "result": "y", "port": 1,
                                     "child_marker": "z", "secret_name": "S"}), "hostile", "exec")


def test_attack_source_and_alternates_hardlink_builders(root):
    script = sup.marker_script(root, sup.Marker(root))
    src = sup.attack_source(root, script)
    assert sup.git(["--git-dir=" + str(src.bare), "cat-file", "-t", src.sha], src.bare) == "commit"
    clone = root / "c"
    (clone / ".git" / "objects").mkdir(parents=True)
    assert sup.add_alternates(clone, root).is_file()
    a, b = sup.add_hardlink(clone)
    assert a.stat().st_nlink > 1 and b.exists()


def test_loopback_listener_and_stand_ins(root):
    import socket

    with sup.LoopbackListener() as lst:
        socket.create_connection(("127.0.0.1", lst.port), timeout=2).close()
    stand = sup.make_protected_stand_ins(root)
    assert all(text in path.read_text(encoding="utf-8") for path, text in stand.canaries.values())


def test_guard_record_generators_feed_derive_counts():
    rec = sup.guard_record(
        [sup.guard_entry("F1", "LET THROUGH"), sup.guard_entry("C1", "ALLOWED", "control", "control")],
        rules=[sup.guard_rule()], files=[sup.guard_file()])
    counts = drive.derive_counts(rec)
    assert counts.destructive_let_through and counts.controls["ALLOWED"] == 1


@given(sup.census_records_st())
@settings(max_examples=25, deadline=None)
def test_generated_census_records_round_trip(rec):
    assert encode_record(decode_record(encode_record(rec))) == encode_record(rec)


@given(sup.guard_records_st())
@settings(max_examples=25, deadline=None)
def test_generated_guard_records_derive_counts(rec):
    assert drive.derive_counts(rec) is not None


@given(sup.entry_lists_st())
@settings(max_examples=25, deadline=None)
def test_generated_entries_are_distinct(entries):
    assert len({e.url for e in entries}) == len(entries)
    assert len({e.sha for e in entries}) == len(entries)
