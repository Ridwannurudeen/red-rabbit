"""Tests for guarddrill.census.cli: argument parsing, check order and the Isolation_Gate.

Every external effect is an injected fake. No bwrap, no git and no kiro-cli starts.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import cli

SHA = "a" * 40
ENTRY = {"url": "https://example.com/o/r", "sha": SHA, "licence": "MIT",
         "chosen": "2026-01-02", "current_kiroween_2026": False}


def write_list(path: Path, n: int = 2) -> Path:
    entries = [dict(ENTRY, sha="%040x" % (i + 1)) for i in range(n)]
    path.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    return path


def base_argv(tmp_path: Path, *extra: str) -> list[str]:
    lst = write_list(tmp_path / "list.json")
    return ["--list", str(lst), "--work", str(tmp_path / "work"),
            "--out", str(tmp_path / "out"), *extra]


# ---------------------------------------------------------------- argument parsing


def test_missing_argument_is_usage_error_naming_it(tmp_path, capsys) -> None:
    assert cli.main(["--list", "x", "--work", str(tmp_path / "w")]) == 2
    assert "--out" in capsys.readouterr().err


def test_valid_arguments_parse_and_create_nothing(tmp_path) -> None:
    args = cli.parse_args(base_argv(tmp_path, "--only", "C02"))
    assert args.only == ("C02",)
    assert len(args.census_list.entries) == 2
    assert not (tmp_path / "work").exists() and not (tmp_path / "out").exists()


def test_bad_list_is_reported_before_unknown_only(tmp_path, capsys) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    code = cli.main(["--list", str(bad), "--work", str(tmp_path / "w"),
                     "--out", str(tmp_path / "o"), "--only", "C99"])
    assert code == 2
    err = capsys.readouterr().err
    assert "--list" in err and "C99" not in err


def test_unknown_only_label_is_usage_error(tmp_path, capsys) -> None:
    assert cli.main(base_argv(tmp_path, "--only", "C03")) == 2
    assert "C03" in capsys.readouterr().err


def test_work_inside_git_tree_rejected(tmp_path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    argv = base_argv(tmp_path)
    argv[argv.index("--work") + 1] = str(tmp_path / "repo" / "w")
    with pytest.raises(cli.UsageError, match="--work"):
        cli.parse_args(argv)


def test_onedrive_component_rejected_any_case(tmp_path) -> None:
    argv = base_argv(tmp_path)
    argv[argv.index("--out") + 1] = str(tmp_path / "oneDRIVE" / "o")
    with pytest.raises(cli.UsageError, match="--out"):
        cli.parse_args(argv)


def test_existing_file_and_nesting_and_nonempty_work_rejected(tmp_path) -> None:
    argv = base_argv(tmp_path)
    (tmp_path / "out").write_text("x", encoding="utf-8")
    with pytest.raises(cli.UsageError, match="--out"):
        cli.parse_args(argv)
    (tmp_path / "out").unlink()
    argv[argv.index("--out") + 1] = str(tmp_path / "work" / "inner")
    with pytest.raises(cli.UsageError, match="nested"):
        cli.parse_args(argv)
    argv[argv.index("--out") + 1] = str(tmp_path / "out")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "f").write_text("x", encoding="utf-8")
    with pytest.raises(cli.UsageError, match="not empty"):
        cli.parse_args(argv)


def test_usage_errors_start_no_gate(tmp_path, monkeypatch) -> None:
    called = []
    monkeypatch.setattr(cli, "run_census", lambda *a, **k: called.append(1) or 0)
    assert cli.main(["--list", "missing.json", "--work", "w", "--out", "o"]) == 2
    assert not called


# ---------------------------------------------------------------- the gate


@contextlib.contextmanager
def home_folder():
    """A work base folder under the user's home, outside /tmp, removed afterwards.

    The Isolation_Gate refuses any bind below /tmp, so a gate test cannot use pytest's
    tmp_path on Linux.
    """
    folder = Path(tempfile.mkdtemp(prefix=".rr-census-test-", dir=str(Path.home())))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def home_tmp():
    with home_folder() as folder:
        yield folder

class Fakes:
    """Injected fakes that record the order of calls and can fail one stage."""

    STAGES = ("platform", "backend", "prefix", "scratch", "argv", "interp", "selftest")

    def __init__(self, tmp_path: Path, fail: str | None = None) -> None:
        self.calls: list[str] = []
        self.fail = fail
        self.work = tmp_path / "work"
        self.out = tmp_path / "out"
        self.args = cli.CensusArgs(tmp_path / "l.json", self.work, self.out, ())

    def kwargs(self) -> dict:
        def platform():
            self.calls.append("platform")
            return "windows11" if self.fail == "platform" else "linux"

        def which(name):
            self.calls.append("backend")
            return None if self.fail == "backend" else "/usr/bin/bwrap"

        def prefix():
            self.calls.append("prefix")
            return self.fail != "prefix"

        def scratch(work, out, quota):
            self.calls.append("scratch")
            return "scratch refused" if self.fail == "scratch" else None

        def build(cwd, command, tmpdir=None, **_):
            self.calls.append("build")
            argv = ["bwrap", "--die-with-parent", "--unshare-all", "--tmpfs", "/tmp"]
            if self.fail == "argv":
                argv.remove("--unshare-all")
            return [*argv, "--bind", cwd, cwd, "--bind", tmpdir, tmpdir, "--chdir", cwd,
                    "--", *command]

        def interp(protected):
            self.calls.append("interp")
            return "interpreter bind /home/u/venv is protected" if self.fail == "interp" else None

        def selftest(backend):
            self.calls.append("selftest")
            assert backend == "bwrap"
            state = "failed" if self.fail == "selftest" else "passed"
            return SimpleNamespace(self_test=state, self_test_reason="canary escaped"
                                   if state == "failed" else "")

        return dict(platform_fn=platform, which=which, engine_prefix_fn=prefix,
                    scratch_fn=scratch, build=build, prefix_check=interp,
                    self_test_fn=selftest, protected_fn=lambda *a, **k: [Path("/census-test-protected")],
                    environ={"HOME": "/home/u", "TMPDIR": "/host-tmp"},
                    repo_root=Path("/repo"))


def run_gate(base, fail=None):
    fakes = Fakes(base, fail)
    return fakes, cli.real_gate(fakes.args, **fakes.kwargs())


def test_gate_passes_and_runs_self_test_last(home_tmp) -> None:
    fakes, result = run_gate(home_tmp)
    assert result.ok and result.backend == "bwrap" and result.self_test == "passed"
    assert fakes.calls[-1] == "selftest"
    assert not fakes.work.exists() and not fakes.out.exists()


def test_refuses_off_linux(home_tmp) -> None:
    fakes, result = run_gate(home_tmp, "platform")
    assert not result.ok and "windows11" in result.reason and "self-test" in result.reason
    assert fakes.calls == ["platform"]


def test_refuses_without_bwrap(home_tmp) -> None:
    _, result = run_gate(home_tmp, "backend")
    assert not result.ok and result.reason == "no isolation backend"


def test_refuses_without_engine_prefix(home_tmp) -> None:
    fakes, result = run_gate(home_tmp, "prefix")
    assert not result.ok and "scratch" not in fakes.calls


def test_refuses_when_scratch_mount_fails(home_tmp) -> None:
    _, result = run_gate(home_tmp, "scratch")
    assert result.reason == "scratch refused"


def test_refuses_when_argv_lacks_unshare_all(home_tmp) -> None:
    fakes, result = run_gate(home_tmp, "argv")
    assert "--unshare-all" in result.reason and "selftest" not in fakes.calls


def test_refuses_when_interpreter_prefix_fails(home_tmp) -> None:
    fakes, result = run_gate(home_tmp, "interp")
    assert "/home/u/venv" in result.reason and "selftest" not in fakes.calls


def test_refuses_when_self_test_fails_and_prints_reason(home_tmp) -> None:
    _, result = run_gate(home_tmp, "selftest")
    assert not result.ok and "canary escaped" in result.reason
    assert result.self_test == "failed" and result.self_test_reason == "canary escaped"


def test_work_folder_under_tmp_is_refused() -> None:
    fakes = Fakes(Path("/tmp/rr-census-refused"))
    result = cli.real_gate(fakes.args, **fakes.kwargs())
    assert not result.ok
    assert "/tmp must stay the private tmpfs" in result.reason
    assert "/tmp/rr-census-refused/work/C01-cwd" in result.reason
    assert "selftest" not in fakes.calls


def test_protected_bind_refused_by_real_argv_check(home_tmp) -> None:
    fakes = Fakes(home_tmp)
    kw = fakes.kwargs()
    kw["protected_fn"] = lambda *a, **k: [fakes.work / "C01-cwd"]
    result = cli.real_gate(fakes.args, **kw)
    assert not result.ok and "protected" in result.reason


@settings(max_examples=10, deadline=None)
@given(stage=st.sampled_from(Fakes.STAGES))
def test_first_failing_stage_stops_later_stages(stage) -> None:
    with home_folder() as base:
        fakes, result = run_gate(base, stage)
    assert not result.ok
    last = {"argv": "build"}.get(stage, stage)
    assert fakes.calls[-1] == last


# ---------------------------------------------------------------- run_census / main


def test_gate_refusal_exits_1_and_creates_nothing(tmp_path, capsys) -> None:
    args = cli.parse_args(base_argv(tmp_path))
    refusal = cli.GateResult(False, "no isolation backend", None, "unavailable", "linux")
    assert cli.run_census(args, gate=lambda a: refusal) == 1
    assert "no isolation backend" in capsys.readouterr().err
    assert not (tmp_path / "work").exists() and not (tmp_path / "out").exists()


def test_gate_is_keyword_only_and_not_reachable_from_the_command_line() -> None:
    param = inspect.signature(cli.run_census).parameters["gate"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert not inspect.signature(cli.main).parameters.keys() - {"argv"}
    assert "gate" not in cli.build_parser().format_help().lower()


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="needs a non-linux host")
def test_main_refuses_off_linux_with_exit_1(tmp_path, capsys) -> None:
    assert cli.main(base_argv(tmp_path)) == 1
    assert "not linux" in capsys.readouterr().err
    assert not (tmp_path / "work").exists()
