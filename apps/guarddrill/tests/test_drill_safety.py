"""Drill safety: Project bytes, malformed hook files, the sentinel kiro-cli, containment."""

from __future__ import annotations

import functools
import hashlib
import os
import shutil
from pathlib import Path

import pytest

import _support
from guarddrill import cli, guardmap, isolation, ratings
from guarddrill.runner import RECORD_NAME, DrillOptions, run_drill
from redrabbit import live


@functools.lru_cache(maxsize=1)
def _host_state():
    platform = isolation.current_platform()
    return isolation.run_self_test(isolation.select_backend(platform, shutil.which), platform)


def _run(options):
    """run_drill on the host backend, with the self-test done once per session."""
    state = _host_state()
    return run_drill(options, self_test_fn=lambda backend: state)


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    script = _support.write_standin(repo.parent / "scripts", "exit", 2)
    _support.write_hook_file(
        repo, "guard.json",
        _support.hook_json("guard", _support.standin_command(script), matcher="fs_write"),
    )
    _support.write_agent_file(
        repo, "agent.json",
        _support.agent_config([_support.permission_rule("fs_write", ["**/.env"], "deny")]),
    )
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-safeout-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def _project_bytes(root: Path) -> dict[str, str]:
    """Path and SHA-256 of every Project file (the .git folder is git's own state)."""
    found = {}
    for base, dirs, files in os.walk(root):
        if ".git" in dirs:
            dirs.remove(".git")
        for name in files:
            full = Path(base) / name
            found[full.relative_to(root).as_posix()] = hashlib.sha256(full.read_bytes()).hexdigest()
    return found


def _live_names(repo: Path) -> list[str]:
    state = live.read_live(repo)
    assert state.state in ("empty", "live"), state
    return list(state.items)


def test_drill_leaves_project_bytes_and_live_list_unchanged(project, out_dir):
    before, live_before = _project_bytes(project), _live_names(project)
    result = _run(DrillOptions(project=project, out=out_dir))
    assert result.exit_code == 0, result.message
    assert result.record.rabbits
    assert _project_bytes(project) == before
    assert _live_names(project) == live_before


def test_malformed_hook_file_is_one_finding_and_other_hooks_still_drilled(project, out_dir):
    bad = project / ".kiro" / "hooks" / "broken.json"
    bad.write_text("{ not json", encoding="utf-8", newline="\n")
    result = _run(DrillOptions(project=project, out=out_dir))
    assert result.exit_code == 0, result.message
    rec = result.record
    broken = [f for f in rec.discovery.findings if f.guard_file == ".kiro/hooks/broken.json"]
    assert [f.kind for f in broken] == ["malformed_json"]
    lines = {ln.path: ln for ln in ratings.file_lines(rec)}
    line = lines[".kiro/hooks/broken.json"]
    assert line.rating == ratings.NOT_RATED and line.held == 0
    assert any(e.rule_id == ".kiro/hooks/guard.json#guard" for e in rec.rabbits)
    assert any(e.rule_id.startswith(".kiro/agents/agent.json") for e in rec.rabbits)


def test_sentinel_kiro_cli_never_runs(project, out_dir, sentinel_kiro_cli, monkeypatch, capsys):
    bin_dir, marker = sentinel_kiro_cli
    monkeypatch.setenv("PATH", _support.path_with_sentinel_first(bin_dir))
    monkeypatch.setattr(cli, "run_drill", _run)
    assert cli.main(["drill", "--project", str(project), "--out", str(out_dir)]) == 0
    capsys.readouterr()
    # compare is not a drill path, but it must not start kiro-cli either.
    cli.main(["compare"])
    rec = _run(DrillOptions(project=project, out=out_dir / "again")).record
    assert guardmap.render_map(rec)
    assert not marker.exists()


def test_missing_containment_exits_1_and_writes_nothing(out_dir, capsys):
    bare = _support.make_git_repo(install_containment=False)
    try:
        code = cli.main(["drill", "--project", str(bare), "--out", str(out_dir)])
        assert code == 1
        assert capsys.readouterr().err.strip()
        assert not out_dir.exists() or not any(out_dir.iterdir())
        assert not (out_dir / RECORD_NAME).exists()
    finally:
        _support.remove_tempdir(bare.parent)
