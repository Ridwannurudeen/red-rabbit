"""Tests for guarddrill.census.cli: argument parsing, check order and the Isolation_Gate.

Every external effect is an injected fake. No bwrap, no git and no kiro-cli starts.
"""

from __future__ import annotations

import inspect
import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from guarddrill.census import cli

from _census_support import home_folder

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

        def build(cwd, command):
            self.calls.append("build")
            argv = ["bwrap", "--die-with-parent", "--unshare-all", "--tmpfs", "/tmp"]
            if self.fail == "argv":
                argv.remove("--unshare-all")
            return [*argv, "--bind", cwd, cwd, "--chdir", cwd,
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


def test_gate_abi_zero_requires_an_explicit_opt_out(home_tmp) -> None:
    fakes = Fakes(home_tmp)
    result = cli.real_gate(fakes.args, **fakes.kwargs(), landlock_abi_fn=lambda: 0)
    assert not result.ok and result.reason == "landlock required but unavailable"
    assert "selftest" not in fakes.calls


def test_gate_abi_zero_self_test_uses_the_opt_out_mode(home_tmp) -> None:
    fakes = Fakes(home_tmp)
    fakes.args = replace(fakes.args, allow_no_landlock=True)
    kwargs = fakes.kwargs()
    observed = []

    def selftest(backend, *, landlock_mode="required"):
        observed.append((backend, landlock_mode))
        state = "passed" if landlock_mode == "opt-out" else "failed"
        return SimpleNamespace(self_test=state, self_test_reason="wrong mode" if state == "failed" else "")

    kwargs["self_test_fn"] = selftest
    result = cli.real_gate(fakes.args, **kwargs, landlock_abi_fn=lambda: 0)
    assert result.ok and result.landlock_mode == "opt-out" and result.landlock_abi == 0
    assert observed == [("bwrap", "opt-out")]


def test_opt_out_self_test_prefix_selects_the_opt_out_mode(monkeypatch) -> None:
    from guarddrill import isolate, isolation
    seen = []
    monkeypatch.setattr(isolate, "run_bwrap", lambda command, *, mode="required":
                        seen.append((command, mode)) or 0)

    def run(argv, cwd, timeout):
        assert isolate.main(argv[2:]) == 0
        report = {attempt: "failed" for attempt in isolation.ATTEMPTS}
        return json.dumps(report), "", 0, False

    monkeypatch.setattr(isolation, "run_bounded", run)
    state = isolation.run_self_test("bwrap", "linux", landlock_mode="opt-out")
    assert state.self_test == "passed"
    assert len(seen) == 1 and seen[0][1] == "opt-out"


def test_self_test_mode_option_rejects_unknown_modes_and_backends(monkeypatch) -> None:
    from guarddrill import isolate
    seen = []
    monkeypatch.setattr(isolate, "run_bwrap", lambda *args, **kwargs: seen.append(args) or 0)
    monkeypatch.setattr(isolate, "run_appcontainer", lambda *args: seen.append(args) or 0)
    for argv in (["--backend", "bwrap", "--landlock-mode", "unknown", "--", "true"],
                 ["--backend", "appcontainer", "--landlock-mode", "opt-out", "--", "true"],
                 ["--backend", "bwrap", "--landlock-mode", "opt-out", "--"]):
        assert isolate.main(argv) == isolate.LAUNCHER_FAILURE
    assert seen == []


def test_gate_ignores_opt_out_when_landlock_is_available(home_tmp, capsys) -> None:
    fakes = Fakes(home_tmp)
    fakes.args = replace(fakes.args, allow_no_landlock=True)
    result = cli.real_gate(fakes.args, **fakes.kwargs(), landlock_abi_fn=lambda: 3)
    assert result.ok and result.landlock_mode == "required" and result.landlock_abi == 3
    assert "ignored, landlock is available (ABI 3)" in capsys.readouterr().err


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
