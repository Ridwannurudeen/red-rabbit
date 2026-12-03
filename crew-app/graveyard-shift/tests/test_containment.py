"""R5.2 to R5.4, R8.4: links, junctions and hard links under the output folder are refused (P4, P13).

Each test rebuilds one reproduction from the review of the first build: a junction (a symlink on
Linux) or a hard link planted under out_dir that pointed a write, a delete or a read outside it.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from graveyard_shift import runner
from graveyard_shift.mcp_server import handle
from graveyard_shift.runner import (
    UnsafePathError, get_night, latest_report_text, list_night_ids, list_nights, nights_dir, prune, run_nightly,
)

from conftest import dir_link, file_symlink, hard_link

T0 = datetime(2026, 11, 24, 2, 0, 3, tzinfo=timezone.utc)
NIGHT = "20261125T020000Z"


def tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def call(cfg, name, args=None):
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}
    return handle(msg, lambda: cfg)["result"]


# ---------------------------------------------------------------- blocker 1: night creation and pruning

def test_a_linked_nights_folder_gets_no_night_and_the_drill_never_starts(world, fake_rr):
    cfg, _, base = world
    fake_rr.record("night-a")
    outside = base / "outside"
    outside.mkdir()
    cfg.out_dir.mkdir(parents=True)
    dir_link(nights_dir(cfg.out_dir), outside)

    result = run_nightly(cfg, now=T0)

    assert result.status == "unsafe_output" and not result.stored and not result.ok
    assert "NIGHT FAILED: unsafe_output." in result.report.text
    assert fake_rr.calls() == [], "the drill must never receive an output folder outside out_dir"
    assert tree(outside) == [], "no night folder is created through the link"
    assert not (cfg.out_dir / ".lock").exists()
    assert not (cfg.out_dir / "latest-report.md").exists()


def test_a_linked_out_dir_is_refused_before_the_lock(world, fake_rr):
    cfg, _, base = world
    fake_rr.record("night-a")
    outside = base / "outside"
    outside.mkdir()
    dir_link(cfg.out_dir, outside)

    result = run_nightly(cfg, now=T0)

    assert result.status == "unsafe_output" and fake_rr.calls() == []
    assert tree(outside) == []


def test_the_drill_gets_an_output_folder_that_already_passed_the_check(world, fake_rr):
    cfg, _, _ = world
    fake_rr.record("night-a")
    result = run_nightly(cfg, now=T0)
    (cmd,) = fake_rr.calls()
    drill_out = nights_dir(cfg.out_dir) / result.night_id / "drill"
    assert os.path.normcase(cmd[cmd.index("--out") + 1]) == os.path.normcase(str(drill_out))
    assert (drill_out / "out-existed.txt").read_text(encoding="utf-8") == "yes"


def test_prune_never_deletes_through_a_linked_nights_folder(world, monkeypatch):
    cfg, _, base = world
    outside = base / "outside"
    names = ["20260101T000000Z", "20260102T000000Z", "20260103T000000Z", "20260104T000000Z"]
    for name in names:
        (outside / name).mkdir(parents=True)
        (outside / name / "keep.txt").write_text("x", encoding="utf-8")
    cfg.out_dir.mkdir(parents=True)
    dir_link(nights_dir(cfg.out_dir), outside)

    targets = []
    monkeypatch.setattr(runner, "_rmtree", targets.append)
    assert prune(cfg.out_dir, 2) == 0
    assert targets == [], "no folder outside out_dir is ever a deletion target"
    monkeypatch.undo()

    assert prune(cfg.out_dir, 2) == 0
    assert sorted(p.name for p in outside.iterdir()) == names
    assert all((outside / n / "keep.txt").is_file() for n in names)


def test_prune_neither_follows_nor_deletes_a_night_that_is_a_link(world):
    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    for name in ("20260101T000000Z", "20260102T000000Z", "20260103T000000Z"):
        (nd / name).mkdir(parents=True)
    outside = base / "outside-night"
    outside.mkdir()
    (outside / "keep.txt").write_text("x", encoding="utf-8")
    dir_link(nd / "20250101T000000Z", outside)

    assert list_night_ids(cfg.out_dir) == ["20260103T000000Z", "20260102T000000Z", "20260101T000000Z"]
    assert prune(cfg.out_dir, 2) == 1
    assert (outside / "keep.txt").is_file()
    assert os.path.lexists(nd / "20250101T000000Z"), "a link is never deleted either"
    assert sorted(p.name for p in nd.iterdir()) == ["20250101T000000Z", "20260102T000000Z", "20260103T000000Z"]


def test_rmtree_error_handler_never_touches_a_shared_file(tmp_path):
    night = tmp_path / "night"
    night.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    hard_link(outside, night / "shared.txt")
    os.chmod(outside, 0o400)
    try:
        runner._rmtree(night)
        assert outside.read_text(encoding="utf-8") == "x"
        if os.name == "nt":  # attributes belong to the file, so the old handler cleared it for both names
            assert not os.access(outside, os.W_OK), "the shared file keeps its read-only mode"
    finally:
        os.chmod(outside, 0o600)


def test_prune_does_not_follow_a_link_inside_a_night_it_deletes(world):
    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    for name in ("20260102T000000Z", "20260103T000000Z"):
        (nd / name).mkdir(parents=True)
    (nd / "20260101T000000Z").mkdir(parents=True)
    outside = base / "outside"
    outside.mkdir()
    (outside / "victim.txt").write_text("VICTIM", encoding="utf-8")
    # the oldest night holds a 'drill' subfolder that is a link to an outside folder
    dir_link(nd / "20260101T000000Z" / "drill", outside)

    assert prune(cfg.out_dir, 2) == 1
    assert (outside / "victim.txt").is_file(), "a link inside a deleted night is not followed into"
    assert not (nd / "20260101T000000Z").exists(), "the night itself is removed"


@pytest.mark.skipif(os.name != "nt", reason="the swap-for-a-junction race is the Windows rmtree case")
def test_prune_closes_the_check_to_use_race_when_a_subfolder_is_swapped(world, monkeypatch):
    """CROSSCHECK blocker C: a night subfolder is swapped for a junction just as prune descends into
    it. The handle-based delete opens the swapped-in junction without following it, so the outside
    file is never reached."""
    import _winapi

    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    for nid in ("20260100T000000Z", "20260101T000000Z", "20260102T000000Z"):
        (nd / nid / "drill").mkdir(parents=True)
        (nd / nid / "drill" / "f.txt").write_text("x", encoding="utf-8")
    outside = base / "outside"
    outside.mkdir()
    (outside / "victim.txt").write_text("VICTIM", encoding="utf-8")
    drill = nd / "20260100T000000Z" / "drill"
    moved = cfg.out_dir / "moved-drill"

    real_open = runner._win_open_relative
    fired = []

    def wrapped(parent, name):
        if not fired and name == "drill":
            fired.append("descend")
            os.rename(drill, moved)
            _winapi.CreateJunction(str(outside), str(drill))
        return real_open(parent, name)

    monkeypatch.setattr(runner, "_win_open_relative", wrapped)
    removed = prune(cfg.out_dir, 2)
    monkeypatch.setattr(runner, "_win_open_relative", real_open)

    assert fired, "the reproduction must reach the point where prune descends into drill"
    assert (outside / "victim.txt").read_text(encoding="utf-8") == "VICTIM", "the outside file must survive"
    assert removed == 1


# ---------------------------------------------------------------- blocker 2: the staging file

def test_a_hardlinked_staging_file_cannot_overwrite_a_file_outside(world, fake_rr):
    cfg, _, base = world
    fake_rr.record("night-a")
    sentinel = base / "sentinel.txt"
    sentinel.write_text("SENTINEL", encoding="utf-8")
    cfg.out_dir.mkdir(parents=True)
    hard_link(sentinel, cfg.out_dir / "latest-report.md.tmp")

    result = run_nightly(cfg, now=T0)

    assert sentinel.read_text(encoding="utf-8") == "SENTINEL"
    assert result.status == "unsafe_output" and not result.stored
    assert not (cfg.out_dir / "latest-report.md").exists()
    night = nights_dir(cfg.out_dir) / result.night_id
    assert not (night / "report.json").exists(), "a refused night is not stored as a good night"


def test_write_refuses_a_hardlinked_staging_file_and_destination(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("SENTINEL", encoding="utf-8")
    hard_link(sentinel, root / "a.md.tmp")
    with pytest.raises(UnsafePathError):
        runner._write(root, root / "a.md", "new text")
    hard_link(sentinel, root / "b.md")
    with pytest.raises(UnsafePathError):
        runner._write(root, root / "b.md", "new text")
    assert sentinel.read_text(encoding="utf-8") == "SENTINEL"
    assert not (root / "a.md").exists()


def test_write_refuses_a_symlinked_staging_file(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("SENTINEL", encoding="utf-8")
    file_symlink(root / "a.md.tmp", sentinel)
    with pytest.raises(UnsafePathError):
        runner._write(root, root / "a.md", "new text")
    assert sentinel.read_text(encoding="utf-8") == "SENTINEL"


def test_a_plain_leftover_staging_file_is_replaced_by_a_fresh_one(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    (root / "a.md.tmp").write_text("half a write", encoding="utf-8")
    runner._write(root, root / "a.md", "whole")
    assert (root / "a.md").read_text(encoding="utf-8") == "whole"
    assert not (root / "a.md.tmp").exists()


def test_write_refuses_a_folder_link_on_the_way(tmp_path):
    root = tmp_path / "out"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    dir_link(root / "nights", outside)
    with pytest.raises(UnsafePathError):
        runner._write(root, root / "nights" / "x.md", "x")
    assert tree(outside) == []


# ---------------------------------------------------------------- blocker 3: reads

def test_get_night_refuses_a_night_folder_that_is_a_link(world):
    cfg, _, base = world
    outside = base / "outside"
    outside.mkdir()
    (outside / "report.md").write_text("EXTERNAL REPORT", encoding="utf-8")
    nd = nights_dir(cfg.out_dir)
    nd.mkdir(parents=True)
    dir_link(nd / NIGHT, outside)

    with pytest.raises(ValueError) as err:
        get_night(cfg.out_dir, NIGHT)
    assert "refused" in str(err.value) and "EXTERNAL" not in str(err.value)
    out = call(cfg, "get_night", {"night": NIGHT})
    assert out["isError"] is True and "EXTERNAL" not in out["content"][0]["text"]


def test_get_night_refuses_a_linked_nights_folder(world):
    cfg, _, base = world
    outside = base / "outside"
    (outside / NIGHT).mkdir(parents=True)
    (outside / NIGHT / "report.md").write_text("EXTERNAL REPORT", encoding="utf-8")
    cfg.out_dir.mkdir(parents=True)
    dir_link(nights_dir(cfg.out_dir), outside)

    with pytest.raises(ValueError):
        get_night(cfg.out_dir, NIGHT)
    with pytest.raises(UnsafePathError):
        list_nights(cfg.out_dir)
    listed = call(cfg, "list_nights")
    assert listed["isError"] is True and NIGHT not in listed["content"][0]["text"]


def test_hardlinked_reports_are_not_read(world):
    cfg, _, base = world
    sentinel = base / "sentinel.md"
    sentinel.write_text("EXTERNAL REPORT", encoding="utf-8")
    night = nights_dir(cfg.out_dir) / NIGHT
    night.mkdir(parents=True)
    hard_link(sentinel, night / "report.md")
    hard_link(sentinel, cfg.out_dir / "latest-report.md")

    with pytest.raises(ValueError):
        get_night(cfg.out_dir, NIGHT)
    with pytest.raises(UnsafePathError):
        latest_report_text(cfg.out_dir)
    out = call(cfg, "latest_report")
    assert out["isError"] is True and "EXTERNAL" not in out["content"][0]["text"]


def test_a_hardlinked_report_json_is_listed_as_no_report(world):
    cfg, _, base = world
    sentinel = base / "sentinel.json"
    sentinel.write_text(json.dumps({"status": "ok", "commit": "EXTERNAL"}), encoding="utf-8")
    night = nights_dir(cfg.out_dir) / NIGHT
    night.mkdir(parents=True)
    hard_link(sentinel, night / "report.json")
    assert list_nights(cfg.out_dir) == [{"night": NIGHT, "status": "no report"}]
    assert runner._night_ok(cfg.out_dir, NIGHT) is False


def test_a_linked_previous_night_is_not_used_as_the_baseline(world, fake_rr):
    cfg, _, base = world
    fake_rr.record("night-a")
    first = run_nightly(cfg, now=T0)
    assert first.ok
    outside = base / "outside"
    os.replace(nights_dir(cfg.out_dir) / first.night_id, outside)
    dir_link(nights_dir(cfg.out_dir) / first.night_id, outside)
    fake_rr.record("night-b")
    second = run_nightly(cfg, now=T0.replace(day=25))
    assert second.ok and second.report.data["first_night"] is True
    assert (outside / "report.md").is_file(), "the linked night is left alone"


# ---------------------------------------------------------------- RECHECK blockers C (race), G (deep)

@pytest.mark.skipif(os.name != "posix", reason="POSIX directory-fd pruning")
@pytest.mark.parametrize("stage", ["parent_check", "night_check", "rmtree"])
def test_posix_prune_survives_nights_symlink_swap_after_check(world, monkeypatch, stage):
    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    oldest = "20260101T000000Z"
    ids = ["20260103T000000Z", "20260102T000000Z", oldest]
    for nid in ids:
        (nd / nid).mkdir(parents=True)
        (nd / nid / "f.txt").write_text("original", encoding="utf-8")
    outside = base / "outside"
    (outside / oldest / "sub").mkdir(parents=True)
    (outside / oldest / "victim.txt").write_text("VICTIM", encoding="utf-8")
    (outside / oldest / "sub" / "victim2.txt").write_text("VICTIM2", encoding="utf-8")
    moved = cfg.out_dir / "nights-moved"
    fired = []
    real_check, real_rmtree = runner._check, runner._rmtree_posix

    def swap():
        os.rename(nd, moved)
        os.symlink(outside, nd, target_is_directory=True)
        fired.append(stage)

    def checked(root, path, kind):
        seen = real_check(root, path, kind)
        if not fired and ((stage == "parent_check" and path == nd)
                          or (stage == "night_check" and path == nd / oldest)):
            swap()
        return seen

    def deleted(*args, **kwargs):
        if stage == "rmtree" and not fired:
            swap()
        return real_rmtree(*args, **kwargs)

    monkeypatch.setattr(runner, "list_night_ids", lambda root: ids)
    monkeypatch.setattr(runner, "_night_ok", lambda *args: False)
    monkeypatch.setattr(runner, "_check", checked)
    monkeypatch.setattr(runner, "_rmtree_posix", deleted)
    removed = prune(cfg.out_dir, 2)
    assert fired == [stage], "the real rename and symlink swap must happen"
    assert (outside / oldest / "victim.txt").read_text(encoding="utf-8") == "VICTIM"
    assert (outside / oldest / "sub" / "victim2.txt").read_text(encoding="utf-8") == "VICTIM2"
    assert removed == (0 if stage == "parent_check" else 1)
    assert (moved / oldest).exists() == (stage == "parent_check")


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory-fd identity checks")
@pytest.mark.parametrize("entry", ["parent", "night"])
def test_posix_prune_refuses_replaced_directory_identity(world, monkeypatch, entry):
    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    oldest = "20260101T000000Z"
    ids = ["20260103T000000Z", "20260102T000000Z", oldest]
    for nid in ids:
        (nd / nid).mkdir(parents=True)
        (nd / nid / "f.txt").write_text("original", encoding="utf-8")
    watched = nd if entry == "parent" else nd / oldest
    replacement = base / "replacement"
    victim = replacement / oldest / "victim.txt" if entry == "parent" else replacement / "victim.txt"
    victim.parent.mkdir(parents=True)
    victim.write_text("VICTIM", encoding="utf-8")
    relative_victim = victim.relative_to(replacement)
    moved = cfg.out_dir / "moved"
    fired = []
    real_check = runner._check

    def checked(root, path, kind):
        seen = real_check(root, path, kind)
        if path == watched and not fired:
            os.rename(watched, moved)
            os.rename(replacement, watched)
            fired.append(entry)
        return seen

    monkeypatch.setattr(runner, "list_night_ids", lambda root: ids)
    monkeypatch.setattr(runner, "_night_ok", lambda *args: False)
    monkeypatch.setattr(runner, "_check", checked)
    assert prune(cfg.out_dir, 2) == 0
    assert fired == [entry]
    assert (watched / relative_victim).read_text(encoding="utf-8") == "VICTIM"
    assert (moved / oldest / "f.txt" if entry == "parent" else moved / "f.txt").is_file()


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory-fd lifetime")
def test_posix_prune_closes_parent_fd_when_deletion_raises(world, monkeypatch):
    cfg, _, _ = world
    (nights_dir(cfg.out_dir) / NIGHT).mkdir(parents=True)
    held = []

    def deleted(path, expect, parent):
        held.append(parent)
        raise RuntimeError("interrupted deletion")

    monkeypatch.setattr(runner, "_rmtree", deleted)
    with pytest.raises(RuntimeError, match="interrupted deletion"):
        prune(cfg.out_dir, 0)
    assert len(held) == 1 and held[0] is not None
    with pytest.raises(OSError):
        os.fstat(held[0])


@pytest.mark.skipif(os.name != "nt", reason="the nights-folder swap race is the Windows rmtree case")
def test_prune_refuses_to_delete_when_nights_is_swapped_for_a_junction(world, monkeypatch):
    """RECHECK blocker C, still open: the ``nights`` folder is swapped for a junction to an outside
    folder between the check and the open. The opened night's file id/volume is compared to the
    identity the check recorded, and the outside folder is left alone."""
    import _winapi

    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    for nid in ("20260100T000000Z", "20260101T000000Z", "20260102T000000Z"):
        (nd / nid).mkdir(parents=True)
        (nd / nid / "f.txt").write_text("x", encoding="utf-8")
    outside = base / "outside"
    (outside / "20260100T000000Z").mkdir(parents=True)
    (outside / "20260100T000000Z" / "victim.txt").write_text("VICTIM", encoding="utf-8")
    moved = cfg.out_dir / "nights-moved"

    real_open = runner._win_open_no_follow
    fired = []

    def wrapped(path):
        if not fired:
            fired.append("swap")
            try:  # the concurrent writer swaps nights for a junction to the outside folder
                os.rename(nd, moved)
                _winapi.CreateJunction(str(outside), str(nd))
            except OSError:
                fired.append("blocked")
        return real_open(path)

    monkeypatch.setattr(runner, "_win_open_no_follow", wrapped)
    try:
        removed = prune(cfg.out_dir, 2)
    finally:
        monkeypatch.setattr(runner, "_win_open_no_follow", real_open)

    assert fired, "the reproduction must reach the open of a night folder"
    assert "blocked" not in fired, "the reproduction must actually swap the nights folder"
    assert removed == 0, "refused deletions must not count as removed"
    assert (outside / "20260100T000000Z" / "victim.txt").read_text(encoding="utf-8") == "VICTIM", \
        "the outside folder must survive the swap"


@pytest.mark.skipif(os.name != "nt", reason="the two-step junction race is the Windows rmtree case")
def test_prune_refuses_a_two_step_nights_junction_swap(world, monkeypatch):
    import _winapi

    cfg, _, base = world
    nd = nights_dir(cfg.out_dir)
    oldest = "20260100T000000Z"
    for nid in (oldest, "20260101T000000Z", "20260102T000000Z"):
        (nd / nid).mkdir(parents=True)
        (nd / nid / "f.txt").write_text("x", encoding="utf-8")
    outside = base / "outside"
    (outside / oldest / "sub").mkdir(parents=True)
    (outside / oldest / "victim.txt").write_text("VICTIM", encoding="utf-8")
    (outside / oldest / "sub" / "victim2.txt").write_text("VICTIM2", encoding="utf-8")
    moved = cfg.out_dir / "nights-moved"
    real_open = runner._win_open_no_follow
    fired = []

    def wrapped(path):
        if fired:
            return real_open(path)
        os.rename(nd, moved)
        _winapi.CreateJunction(str(moved), str(nd))
        fired.append("first swap")
        opened = real_open(path)
        try:
            os.rmdir(nd)
            _winapi.CreateJunction(str(outside), str(nd))
            fired.append("second swap")
        except OSError as exc:
            assert exc.winerror in (5, 32)
            fired.append("second blocked")
        return opened

    monkeypatch.setattr(runner, "_win_open_no_follow", wrapped)
    removed = prune(cfg.out_dir, 2)
    assert fired[0] == "first swap", "the first junction swap must actually happen"
    assert len(fired) == 2, "the second junction swap must be attempted after the open"
    assert (outside / oldest / "victim.txt").read_text(encoding="utf-8") == "VICTIM"
    assert (outside / oldest / "sub" / "victim2.txt").read_text(encoding="utf-8") == "VICTIM2"
    assert removed == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows handle identity and delete refusals")
@pytest.mark.parametrize("refusal", ["identity", "delete"])
def test_prune_counts_only_real_removals(world, monkeypatch, refusal):
    cfg, _, _ = world
    nd = nights_dir(cfg.out_dir)
    for nid in ("20260100T000000Z", "20260101T000000Z", "20260102T000000Z"):
        (nd / nid).mkdir(parents=True)
        (nd / nid / "f.txt").write_text("x", encoding="utf-8")
    if refusal == "identity":
        monkeypatch.setattr(runner, "_win_ident", lambda *args: None)
    else:
        monkeypatch.setattr(runner, "_win_mark_delete", lambda *args: False)
    assert prune(cfg.out_dir, 2) == 0
    assert (nd / "20260100T000000Z" / "f.txt").read_text(encoding="utf-8") == "x"


@pytest.mark.skipif(os.name != "nt", reason="Windows directory handle pinning")
def test_prune_holds_the_real_nights_handle_for_every_deletion(world, monkeypatch):
    cfg, _, _ = world
    nd = nights_dir(cfg.out_dir)
    ids = ("20260100T000000Z", "20260101T000000Z", "20260102T000000Z")
    for nid in ids:
        (nd / nid).mkdir(parents=True)
    real_check = runner._check
    real_open = runner._win_open_no_follow
    opens, blocked = [], []

    def checked(root, path, kind):
        seen = real_check(root, path, kind)
        if path.parent == nd:
            try:
                os.rename(nd, cfg.out_dir / "moved-nights")
            except OSError as exc:
                assert exc.winerror in (5, 32)
                blocked.append(path.name)
            else:
                os.rename(cfg.out_dir / "moved-nights", nd)
        return seen

    def opened(path):
        opens.append(path)
        return real_open(path)

    # Listing and the good-night scan happen before the loop's pin; test the per-night checks only.
    monkeypatch.setattr(runner, "list_night_ids", lambda root: list(reversed(ids)))
    monkeypatch.setattr(runner, "_night_ok", lambda *args: False)
    monkeypatch.setattr(runner, "_check", checked)
    monkeypatch.setattr(runner, "_win_open_no_follow", opened)
    assert prune(cfg.out_dir, 0) == 3
    assert blocked == list(reversed(ids))
    assert opens == [runner._long_path(str(nd))], "only the real parent is opened by a full path"
    # The loop must release the handle, too.
    os.rename(nd, cfg.out_dir / "released-nights")


@pytest.mark.skipif(os.name != "nt", reason="Windows identity-checked attribute changes")
@pytest.mark.parametrize("missing_identity", [None, 1, 2, 3])
def test_prune_readonly_file_uses_only_identity_checked_handles(world, monkeypatch, missing_identity):
    cfg, _, _ = world
    nd = nights_dir(cfg.out_dir)
    night = nd / "20260100T000000Z"
    night.mkdir(parents=True)
    victim = night / "readonly.txt"
    victim.write_text("x", encoding="utf-8")
    os.chmod(victim, 0o400)
    real_ident = runner._win_ident
    identities = []

    def identified(*args):
        identities.append(args[0])
        return None if len(identities) == missing_identity else real_ident(*args)

    def path_attributes(*args):
        pytest.fail("read-only attributes must never be changed through a path")

    monkeypatch.setattr(runner, "_win_ident", identified)
    monkeypatch.setattr(runner._k32, "SetFileAttributesW", path_attributes)
    try:
        assert prune(cfg.out_dir, 0) == (1 if missing_identity is None else 0)
        if missing_identity is not None:
            assert victim.read_text(encoding="utf-8") == "x"
            assert not os.access(victim, os.W_OK)
        else:
            assert not night.exists()
    finally:
        if victim.exists():
            os.chmod(victim, 0o600)


def test_delete_handles_a_night_folder_nested_thousands_deep(tmp_path):
    """RECHECK blocker G: a night folder nested 1,200 levels deep must not overflow the call stack."""
    base = tmp_path / "night"
    base.mkdir()
    deep = str(base)
    if os.name == "nt":
        deep = runner._long_path(deep)
    sep = "\\" if os.name == "nt" else os.sep
    for _ in range(1200):
        deep = deep + sep + "a"
        os.mkdir(deep)
    runner._rmtree(base)  # must not raise RecursionError
    assert not base.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows delete-pending directory entries")
def test_delete_finishes_when_a_deleted_child_handle_closes(tmp_path, monkeypatch):
    import ctypes

    night = tmp_path / "night"
    child = night / "child"
    child.mkdir(parents=True)
    held = runner._k32.CreateFileW(
        str(child), runner._FILE_READ_ATTRIBUTES, runner._FILE_SHARE_READ | runner._FILE_SHARE_WRITE | 4,
        None, runner._OPEN_EXISTING, runner._FILE_FLAG_BACKUP_SEMANTICS, None,
    )
    assert held and held != runner._INVALID_HANDLE
    real_mark = runner._win_mark_delete
    pending = []

    def mark(handle):
        nonlocal held
        marked = real_mark(handle)
        if not marked and held is not None:
            error = ctypes.get_last_error()
            pending.append(error)
            runner._k32.CloseHandle(held)
            held = None
            ctypes.set_last_error(error)
        return marked

    monkeypatch.setattr(runner, "_win_mark_delete", mark)
    try:
        removed = runner._rmtree(night)
    finally:
        if held is not None:
            runner._k32.CloseHandle(held)
    assert pending == [145]  # ERROR_DIR_NOT_EMPTY while the child is delete-pending
    assert removed and not night.exists()


def test_posix_delete_uses_bounded_directory_descriptors(tmp_path, monkeypatch):
    """Run the fd walk on a real tree, modelling a small fd table even on Windows."""
    import errno
    import shutil

    root = tmp_path / "night"
    root.mkdir()
    directory = root
    for _ in range(32):
        directory /= "d"
        directory.mkdir()
    (directory / "leaf").touch()

    handles = {}
    next_fd = 0

    def relative(name, parent=None):
        return Path(name) if parent is None else handles[parent] / name

    def open_dir(name, flags, *, dir_fd=None):
        nonlocal next_fd
        if len(handles) >= 16:
            raise OSError(errno.EMFILE, "directory descriptor budget exhausted")
        path = relative(name, dir_fd).resolve(strict=True)
        assert path.is_dir()
        next_fd += 1
        handles[next_fd] = path
        return next_fd

    fs = Mock(wraps=os)
    fs.O_RDONLY, fs.O_DIRECTORY, fs.O_NOFOLLOW, fs.O_NONBLOCK = 0, 1, 2, 4
    fs.path = os.path
    fs.open = open_dir
    fs.close = handles.pop
    fs.fstat = lambda fd: handles[fd].stat()
    fs.lstat = lambda name, dir_fd=None: relative(name, dir_fd).lstat()
    fs.listdir = lambda fd: os.listdir(handles[fd])
    fs.scandir = lambda fd: os.scandir(handles[fd])
    fs.unlink = lambda name, dir_fd=None: relative(name, dir_fd).unlink()
    fs.rmdir = lambda name, dir_fd=None: relative(name, dir_fd).rmdir()
    monkeypatch.setattr(runner, "os", fs)
    # Select the actual POSIX stdlib implementation if the deleter delegates to it.
    monkeypatch.setattr(shutil, "_use_fd_functions", True)
    monkeypatch.setattr(shutil, "os", fs)

    assert runner._rmtree_posix(root)
    assert not root.exists()
    assert not handles
