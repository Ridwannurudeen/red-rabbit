"""Tests for the Isolation_Gate refusals of the Census (task 5.4).

Every refusal goes through ``cli.run_census`` with the real ``cli.real_gate`` and injected
stage functions. The real ``sandbox`` checks run where the stage is about an argument list,
an interpreter prefix or the Work_Folder filesystem. Each refusal must create no folder,
write no file and start no process (a ``SpawnRecorder`` blocks and records every
``subprocess.Popen``). No ``bwrap``, ``git`` or ``kiro-cli`` starts.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import CENSUS_SCRATCH_QUOTA_BYTES, cli, sandbox

from _census_support import SpawnRecorder

SHA = "a" * 40
ENTRY = {"url": "https://example.invalid/o/r", "sha": SHA, "licence": "MIT",
         "chosen": "2026-01-02", "current_kiroween_2026": False}

REFUSAL_STAGES = ("platform", "backend", "prefix", "selftest", "argv", "interp",
                  "no_scratch", "too_large", "shared_fs")


@contextlib.contextmanager
def base_folder():
    """A folder under the user's home (a bind below /tmp is refused by the gate itself)."""
    folder = Path(tempfile.mkdtemp(prefix=".rr-census-gate-", dir=str(Path.home())))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def snapshot(base: Path) -> list[str]:
    """Every folder and file under ``base`` (relative, sorted)."""
    found: list[str] = []
    for root, dirs, files in os.walk(base):
        for name in (*dirs, *files):
            found.append(os.path.relpath(os.path.join(root, name), base))
    return sorted(found)


class Stages:
    """Injected stage functions for ``real_gate``; ``fail`` names the one stage that refuses."""

    def __init__(self, base: Path, fail: str | None = None) -> None:
        self.base = base
        self.fail = fail
        self.calls: list[str] = []
        self.work = base / "work"
        self.out = base / "out"
        if fail in ("too_large", "shared_fs"):
            self.work.mkdir()  # the Work_Folder is an input of the check, made before the gate

    def kwargs(self) -> dict:
        fail, calls = self.fail, self.calls

        def platform() -> str:
            calls.append("platform")
            return "windows11" if fail == "platform" else "linux"

        def which(_name):
            calls.append("backend")
            return None if fail == "backend" else "/usr/bin/bwrap"

        def prefix() -> bool:
            calls.append("prefix")
            return fail != "prefix"

        def scratch(work, out, quota):
            calls.append("scratch")
            if fail == "no_scratch":
                return sandbox.check_scratch_mount(work, out, quota)  # real: folder is missing
            if fail in ("too_large", "shared_fs"):
                devs = {str(self.work): 1 if fail == "shared_fs" else 7, str(self.base): 1}
                total = CENSUS_SCRATCH_QUOTA_BYTES + 1 if fail == "too_large" else 1
                return sandbox.check_scratch_mount(
                    work, out, quota, _stat(devs), lambda p: SimpleNamespace(total=total))
            return None

        def build(cwd, command, tmpdir=None, **_):
            calls.append("build")
            argv = ["bwrap", "--die-with-parent", "--unshare-all", "--tmpfs", "/tmp"]
            if fail == "argv":
                argv.remove("--unshare-all")
            return [*argv, "--bind", cwd, cwd, "--bind", tmpdir, tmpdir, "--chdir", cwd,
                    "--", *command]

        def prefix_check(protected):
            calls.append("interp")

            def exposing(cwd, command, tmpdir=None):
                return ["bwrap", "--unshare-all", "--ro-bind", "/home/u/.venv", "/home/u/.venv",
                        "--", *command]

            return sandbox.check_interpreter_prefix(protected, exposing if fail == "interp"
                                                    else _clean_build)

        def selftest(backend):
            calls.append("selftest")
            state = "failed" if fail == "selftest" else "passed"
            return SimpleNamespace(self_test=state,
                                   self_test_reason="canary escaped" if state == "failed" else "")

        protected = [Path("/home/u/.venv")] if fail == "interp" else [Path("/census-protected")]
        return dict(platform_fn=platform, which=which, engine_prefix_fn=prefix,
                    scratch_fn=scratch, build=build, prefix_check=prefix_check,
                    self_test_fn=selftest, protected_fn=lambda *a, **k: protected,
                    environ={"HOME": "/home/u", "TMPDIR": "/host-tmp"}, repo_root=Path("/repo"))


def _clean_build(cwd, command, tmpdir=None):
    return ["bwrap", "--unshare-all", "--ro-bind", "/usr", "/usr", "--", *command]


def _stat(devs):
    def stat(path):
        key = str(path)
        if key in devs:
            return SimpleNamespace(st_dev=devs[key])
        raise OSError(path)
    return stat


def write_list(base: Path) -> Path:
    path = base / "list.json"
    path.write_text(json.dumps({"version": 1, "entries": [ENTRY]}), encoding="utf-8")
    return path


def run_refusal(base: Path, fail: str | None, monkeypatch=None):
    """Run ``run_census`` with the real gate. Returns (exit code, stages, spawns, before, after)."""
    stages = Stages(base, fail)
    args = cli.parse_args(["--list", str(write_list(base)), "--work", str(stages.work),
                           "--out", str(stages.out)])
    calls: list[str] = []
    cloner = lambda *a, **k: calls.append("cloner")  # noqa: E731
    runner = lambda *a, **k: calls.append("runner")  # noqa: E731
    recorder = SpawnRecorder()
    before = snapshot(base)
    context = contextlib.nullcontext(monkeypatch) if monkeypatch else pytest.MonkeyPatch.context()
    with context as mp:
        recorder.patch_popen(mp, block=True)
        code = cli.run_census(args, cloner=cloner, runner=runner,
                              gate=lambda a: cli.real_gate(a, **stages.kwargs()))
    return code, stages, recorder, calls, before, snapshot(base)


def assert_refused_and_inert(base: Path, fail: str, capsys=None, monkeypatch=None):
    code, stages, recorder, calls, before, after = run_refusal(base, fail, monkeypatch)
    assert code == 1
    assert after == before, "a refusal changed the folder tree"
    assert not stages.out.exists()
    assert recorder.spawns == [] and recorder.git_calls() == []
    assert calls == [], "cloner or runner was called after a refusal"
    return stages


# ---------------------------------------------------------------- the named refusals


def test_gate_passes_when_nothing_fails() -> None:
    with base_folder() as base:
        stages = Stages(base)
        result = cli.real_gate(cli.CensusArgs(base / "l.json", stages.work, stages.out, ()),
                               **stages.kwargs())
        assert result.ok and stages.calls[-1] == "selftest"


def test_refuses_off_linux(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "platform", monkeypatch=monkeypatch)
        assert stages.calls == ["platform"]
    assert "not linux" in capsys.readouterr().err


def test_refuses_without_bwrap(monkeypatch, capsys) -> None:
    with base_folder() as base:
        assert_refused_and_inert(base, "backend", monkeypatch=monkeypatch)
    assert "no isolation backend" in capsys.readouterr().err


def test_refuses_without_engine_prefix(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "prefix", monkeypatch=monkeypatch)
        assert "scratch" not in stages.calls
    assert "launcher prefix" in capsys.readouterr().err


def test_refuses_when_self_test_fails(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "selftest", monkeypatch=monkeypatch)
        assert stages.calls[-1] == "selftest"
    assert "canary escaped" in capsys.readouterr().err


def test_gate_cannot_be_bypassed_from_the_command_line(tmp_path, monkeypatch) -> None:
    param = inspect.signature(cli.run_census).parameters["gate"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert list(inspect.signature(cli.main).parameters) == ["argv"]
    help_text = cli.build_parser().format_help().lower()
    assert "gate" not in help_text and "skip" not in help_text
    base = ["--list", str(write_list(tmp_path)), "--work", str(tmp_path / "w"),
            "--out", str(tmp_path / "o")]
    for flag in ("--gate", "--skip-gate", "--no-gate", "--no-isolation", "--insecure"):
        with pytest.raises(cli.UsageError):
            cli.parse_args([*base, flag])
    # an environment variable cannot turn the refusal into a pass
    for name in ("CENSUS_SKIP_GATE", "CENSUS_NO_GATE", "GUARDDRILL_SKIP_GATE"):
        monkeypatch.setenv(name, "1")
    with base_folder() as folder:
        assert_refused_and_inert(folder, "backend", monkeypatch=monkeypatch)


def test_refuses_when_the_argv_allowlist_fails(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "argv", monkeypatch=monkeypatch)
        assert "selftest" not in stages.calls
    assert "--unshare-all" in capsys.readouterr().err


def test_refuses_when_interpreter_prefix_exposes_a_protected_path(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "interp", monkeypatch=monkeypatch)
        assert "selftest" not in stages.calls
    assert "/home/u/.venv" in capsys.readouterr().err


def test_refuses_without_a_bounded_work_filesystem(monkeypatch, capsys) -> None:
    with base_folder() as base:
        assert_refused_and_inert(base, "shared_fs", monkeypatch=monkeypatch)
    assert "mount point" in capsys.readouterr().err
    with base_folder() as base:
        assert_refused_and_inert(base, "no_scratch", monkeypatch=monkeypatch)
    assert "does not exist" in capsys.readouterr().err


def test_refuses_when_the_work_filesystem_is_too_large(monkeypatch, capsys) -> None:
    with base_folder() as base:
        stages = assert_refused_and_inert(base, "too_large", monkeypatch=monkeypatch)
        assert "selftest" not in stages.calls
    assert "larger than the scratch quota" in capsys.readouterr().err


# ---------------------------------------------------------------- Property 4


@settings(max_examples=10, deadline=None)
@given(stage=st.sampled_from(REFUSAL_STAGES))
def test_property_a_refusing_gate_creates_nothing_and_starts_nothing(stage) -> None:
    """**Property 4: A refusing gate creates nothing and starts nothing**

    **Validates: Requirements 3.1, 3.2, 3.3, 3.4, 3.6, 3.7, 3.9, 3.10, 3.11**
    """
    with base_folder() as base:
        code, stages, recorder, calls, before, after = run_refusal(base, stage)
        assert code == 1
        assert after == before
        assert not stages.out.exists()
        assert recorder.spawns == [] and calls == []
        if stage not in ("too_large", "shared_fs"):
            assert not stages.work.exists()
