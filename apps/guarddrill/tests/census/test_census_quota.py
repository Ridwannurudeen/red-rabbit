"""Census quota tests (task 5.9).

Validates: Requirements 3.11, 4.12.

* ``test_quota_exhaustion_during_fetch_is_did_not_run``: an injected ``usage_fn`` that
  reports a full mount gives ``quota exceeded`` before any generic reason, and no
  checkout, discovery or install starts.
* ``test_scratch_copies_land_in_the_scratch_mount``: a scratch session of a fixture,
  run with the child ``TMPDIR`` of the Label, records where each scratch copy lands and
  fails when one lies outside the Scratch_Mount.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from _census_support import (
    SHA,
    SpawnRecorder,
    TempRoot,
    URL,
    build_files_source,
    fake_cloner,
    make_clone_dirs,
    make_entry,
    valid_guard_files,
)
from guarddrill.census import clone as cl
from guarddrill.census.gitenv import child_env, trusted_import_root
from redrabbit import guardscratch as gs
from redrabbit.gateapi import GateContext
from redrabbit.guardscratch import path_within
from redrabbit.records import GuardRabbit

FULL = SimpleNamespace(free=0, total=10**9, used=10**9)
ROOMY = SimpleNamespace(free=10**9, total=10**9, used=0)


def _no_git(argv) -> bool:
    return not argv or Path(str(argv[0])).name.split(".")[0] != "git"


def _subcommand(argv) -> str:
    args = list(argv[1:])
    while args[:1] == ["-c"]:
        args = args[2:]
    return args[0] if args else ""


# --------------------------------------------------------------------------- quota


def test_quota_exhaustion_during_fetch_is_did_not_run():
    """A mount that fills up during the fetch is ``quota exceeded``, not ``clone failed``."""
    with TempRoot() as root:
        source = build_files_source(root, {"a.txt": "hello\n"})
        work = root / "work"
        work.mkdir()
        dirs = make_clone_dirs(work)
        entry = make_entry(sha=source.sha)

        # Room at the pre-fetch check, a full mount once a Git call has failed.
        readings = iter([ROOMY] + [FULL] * 50)
        spawns = SpawnRecorder(passthrough=True)

        def failing_fetch(entry_, dirs_, run_):
            # The fetch runs for real against an unknown source and fails.
            run_(["git", "fetch", "--no-tags", str(root / "missing-source"), entry_.sha],
                 dirs_.clone, cl._env(dirs_), 30)
            return cl.REASON_CLONE_FAILED

        result = cl.run_clone_steps(entry, work, dirs, run=spawns, fetch_fn=failing_fetch,
                                    usage_fn=lambda _p: next(readings))

        assert result.ok is False
        assert result.reasons == ("quota exceeded",)
        steps = [_subcommand(a) for a in spawns.argvs if not _no_git(a)]
        assert "fetch" in steps
        for later in ("checkout", "ls-tree"):
            assert later not in steps
        assert not (dirs.clone / "a.txt").exists()


def test_full_mount_before_the_first_fetch_starts_nothing():
    with TempRoot() as root:
        work = root / "work"
        work.mkdir()
        spawns = SpawnRecorder(passthrough=True)
        result = cl.run_clone_steps(make_entry(), work, make_clone_dirs(work), run=spawns,
                                    usage_fn=lambda _p: FULL)
        assert result.reasons == ("quota exceeded",)
        assert spawns.spawns == []
        assert list(work.iterdir()) == []


def test_room_on_the_mount_does_not_report_quota():
    with TempRoot() as root:
        source = build_files_source(root, {"a.txt": "hello\n"})
        work = root / "work"
        work.mkdir()
        dirs = make_clone_dirs(work)
        cloner = fake_cloner({URL: source.bare})
        result = cloner(make_entry(sha=source.sha), work, dirs)
        assert result.ok and result.reasons == ()
        assert (dirs.clone / "a.txt").read_text(encoding="utf-8") == "hello\n"


# --------------------------------------------------------------------------- scratch copies


def _rabbit(rabbit_id: str) -> GuardRabbit:
    return GuardRabbit(
        rabbit_id=rabbit_id, promise_id="p", claim="c", target_layer="workspace_hook",
        target_id="guard",
        payload={"hook_event_name": "PreToolUse", "tool_name": "execute_pwsh",
                 "tool_input": {"command": "x"}, "cwd": "${workspace}"},
        probe_kind="forbidden_action", scratch_edits=[],
    )


def _outside(mount: Path, recorded: list[Path]) -> list[Path]:
    mount_norm = os.path.normcase(os.path.realpath(str(mount)))
    return [p for p in recorded
            if not path_within(mount_norm, os.path.normcase(os.path.realpath(str(p))))]


def _point_temp_at(monkeypatch, folder: Path) -> None:
    """Make ``tempfile`` honour the Label ``TMPDIR`` on every platform."""
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(folder))
    monkeypatch.setattr(tempfile, "tempdir", None)


def test_scratch_copies_land_in_the_scratch_mount(monkeypatch):
    with TempRoot() as base:
        mount = base / "mount"
        guard_root = base / "guard-root"
        for folder in (mount, guard_root):
            folder.mkdir()
        dirs = make_clone_dirs(mount, create=True)
        for rel, text in valid_guard_files().items():
            target = guard_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

        # The child TMPDIR is the one the census gives a drill child.
        env = child_env(dirs.home, dirs.tmp, trusted_import_root())
        assert Path(env["TMPDIR"]) == dirs.tmp
        _point_temp_at(monkeypatch, Path(env["TMPDIR"]))

        recorded: list[Path] = []
        for gate in ("hook-replay", "git-hook", "permission-rule"):
            for n in range(2):
                with gs.guard_scratch(gate, _rabbit("r%d" % n),
                                      GateContext(guard_root=guard_root),
                                      copy_git_hooks=(gate == "git-hook")) as session:
                    assert session.copy_problem is None
                    assert (session.scratch / ".kiro" / "hooks" / "guard.json").exists()
                    session.env()  # allocates the hardened environment folder
                    recorded.append(session.scratch)
                    assert session._env_dir is not None
                    recorded.append(session._env_dir)

        assert len(recorded) == 12
        assert _outside(dirs.tmp, recorded) == []
        # The copies are gone after each session.
        assert not any(p.exists() for p in recorded)


def test_a_scratch_copy_outside_the_mount_is_detected(monkeypatch):
    """The check itself fails when TMPDIR does not point into the mount."""
    with TempRoot() as base:
        mount = base / "mount"
        elsewhere = base / "elsewhere"
        guard_root = base / "guard-root"
        for folder in (mount, elsewhere, guard_root):
            folder.mkdir()
        (guard_root / "a.txt").write_text("a", encoding="utf-8")
        _point_temp_at(monkeypatch, elsewhere)
        with gs.guard_scratch("hook-replay", _rabbit("r0"),
                              GateContext(guard_root=guard_root)) as session:
            scratch = session.scratch
        assert _outside(mount, [scratch]) == [scratch]
