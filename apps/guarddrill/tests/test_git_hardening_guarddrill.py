"""Guard Drill's own git calls (hooks discovery, the drill's HEAD and git version) run hardened."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import _support
from guarddrill import runner
from guarddrill.discovery import discover
from redrabbit import _guard


@pytest.fixture()
def project():
    base = _support.make_tempdir("rrgd-harden-")
    try:
        yield _support.make_git_repo(base, install_containment=False)
    finally:
        _support.remove_tempdir(base)


def _plain(project: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(project),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _script(marks: Path, name: str) -> str:
    path = marks / f"{name}.sh"
    path.write_text(
        f"#!/bin/sh\necho ran > '{(marks / name).as_posix()}.ran'\nexit 0\n",
        encoding="utf-8",
        newline="\n",
    )
    path.chmod(0o755)
    return path.as_posix()


def _ran(marks: Path) -> set[str]:
    return {path.stem for path in marks.glob("*.ran")}


def _drive(project: Path) -> None:
    discover(project, 30)
    assert runner._git_out(["rev-parse", "HEAD"], project)[0] == 0
    assert runner._git_out(["--version"], project)[1].startswith("git version")


def test_planted_aliases_and_trace_targets_fire_for_plain_git_and_never_through_guard_drill(
    project, tmp_path, monkeypatch
):
    marks = tmp_path / "marks"
    marks.mkdir()
    alias = _script(marks, "alias")
    with open(project / ".git" / "config", "a", encoding="utf-8", newline="\n") as fh:
        fh.write(
            "[alias]\n"
            + "".join(f"\t{name} = !{alias}\n" for name in ("config", "rev-parse", "rrprobe"))
        )
    config = tmp_path / "global.cfg"
    config.write_text(
        f"[trace2]\n\tnormalTarget = {(marks / 'trace2-config.ran').as_posix()}\n", encoding="utf-8"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_TRACE", str(marks / "trace.ran"))
    _plain(project, "rrprobe")
    _plain(project, "config", "--get", "core.hooksPath")
    assert _ran(marks) == {"alias", "trace", "trace2-config"}
    for mark in marks.glob("*.ran"):
        mark.unlink()
    _drive(project)
    assert _ran(marks) == set()


def test_discovery_sees_the_hooks_folder_plain_git_uses(project, tmp_path, monkeypatch):
    hooks = tmp_path / "global-hooks"
    hooks.mkdir()
    (hooks / "pre-commit").write_bytes(b"#!/bin/sh\nexit 0\n")
    config = tmp_path / "global.cfg"
    config.write_text(f"[core]\n\thooksPath = {hooks.as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    plain = _plain(
        project, "rev-parse", "--path-format=absolute", "--git-path", "hooks"
    ).stdout.strip()
    assert Path(plain).resolve() == hooks.resolve()
    found = discover(project, 30)
    assert found.hooks_path == _plain(project, "config", "--get", "core.hooksPath").stdout.strip()
    assert any(rule.rule_id == "git:pre-commit" for rule in found.rules)


def test_every_guard_drill_git_call_is_hardened(project, monkeypatch):
    calls: list[tuple[list[str], dict]] = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        if isinstance(argv, list) and argv[:1] == ["git"]:
            calls.append((list(argv), kwargs))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    _drive(project)
    assert len(calls) == 4
    for argv, kwargs in calls:
        assert argv[:2] == ["git", "--no-pager"], argv
        values = [argv[i + 1] for i, word in enumerate(argv) if word == "-c"]
        assert set(_guard.GIT_OVERRIDES) <= set(values), argv
        assert (kwargs["env"]["GIT_NO_LAZY_FETCH"], kwargs["env"]["GIT_ALLOW_PROTOCOL"]) == (
            "1",
            "none",
        )
        assert kwargs["stdin"] == subprocess.DEVNULL


def test_a_refused_head_read_stops_the_drill(monkeypatch):
    base = _support.make_tempdir("rrgd-refused-")
    try:
        project = _support.make_git_repo(base / "p")
        real = _guard.run_git

        def run_git(args, *rest, **kwargs):
            if args == ["rev-parse", "HEAD"]:
                saved = _guard.MAX_SCAN_ENTRIES
                monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", 0, raising=False)
                try:
                    return real(args, *rest, **kwargs)
                finally:
                    monkeypatch.setattr(_guard, "MAX_SCAN_ENTRIES", saved)
            return real(args, *rest, **kwargs)

        monkeypatch.setattr(_guard, "run_git", run_git)
        result = runner.run_drill(runner.DrillOptions(project=project, out=base / "out"),
                                  select_backend_fn=lambda platform, which: None)
        assert result.exit_code == 1 and "refused" in result.message, result
    finally:
        _support.remove_tempdir(base)
