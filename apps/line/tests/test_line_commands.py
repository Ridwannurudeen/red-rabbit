"""The three commands: one call into the engine each, exit codes passed through, offline runs."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from _line_support import SAMPLE_SET, make_tmp, run_child

from line import cli, commands

DRILL = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
PLANT = ["plant", "--repo", "r", "--spec", "s", "--out", "o"]
RENDER = ["render", "--record", "x.json", "--out", "o"]


class Spy:
    def __init__(self, code: int = 0, raises: BaseException | None = None) -> None:
        self.code = code
        self.raises = raises
        self.calls: list = []

    def __call__(self, namespace):
        self.calls.append(namespace)
        if self.raises is not None:
            raise self.raises
        return self.code


def _patch_all(monkeypatch, **kw) -> dict[str, Spy]:
    from redrabbit import drillcmd, rendercmd
    from redrabbit.planter import cli as plantcli

    spies = {"drill": Spy(**kw), "plant": Spy(**kw), "render": Spy(**kw)}
    monkeypatch.setattr(drillcmd, "run_drill", spies["drill"])
    monkeypatch.setattr(plantcli, "run_plant", spies["plant"])
    monkeypatch.setattr(rendercmd, "run_render", spies["render"])
    return spies


@pytest.mark.parametrize("argv", [DRILL, PLANT, RENDER])
def test_each_command_calls_its_engine_function_once(monkeypatch, argv) -> None:
    spies = _patch_all(monkeypatch, code=0)
    assert cli.main(argv) == 0
    assert {k: len(v.calls) for k, v in spies.items()} == {argv[0]: 1} | {
        k: 0 for k in spies if k != argv[0]
    }
    assert spies[argv[0]].calls[0].out == Path("o")


def test_drill_passes_the_defaults_to_the_engine(monkeypatch) -> None:
    spies = _patch_all(monkeypatch)
    cli.main(DRILL)
    ns = spies["drill"].calls[0]
    assert ns.gates == ["examples", "full", "reviewer"] and ns.seeds == [0] and ns.kiro_cli == ["kiro-cli"]
    assert ns.reviewer_agent is None


def test_plant_passes_none_kiro_cli_and_the_default_per_promise(monkeypatch) -> None:
    spies = _patch_all(monkeypatch)
    cli.main(PLANT)
    ns = spies["plant"].calls[0]
    assert ns.kiro_cli is None and ns.per_promise == "3" and ns.promise is None
    assert ns.confirm_credits is False and ns.controls is False


@pytest.mark.parametrize("code", [0, 1, 2, 3])
def test_exit_code_is_passed_through(monkeypatch, code) -> None:
    _patch_all(monkeypatch, code=code)
    for argv in (DRILL, PLANT, RENDER):
        assert cli.main(argv) == code


@pytest.mark.parametrize("argv", [DRILL, PLANT, RENDER])
def test_unhandled_exception_becomes_one_line_and_code_1(monkeypatch, capsys, argv) -> None:
    _patch_all(monkeypatch, raises=RuntimeError("boom"))
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert err.strip().splitlines() == ["line: error: RuntimeError: boom"]


@pytest.mark.parametrize("argv", [DRILL, PLANT, RENDER])
def test_keyboard_interrupt_is_not_swallowed(monkeypatch, argv) -> None:
    _patch_all(monkeypatch, raises=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        cli.main(argv)


def test_missing_planter_package_gives_one_message_and_code_1(monkeypatch, capsys) -> None:
    monkeypatch.setitem(sys.modules, "redrabbit.planter", None)
    monkeypatch.delitem(sys.modules, "redrabbit.planter.cli", raising=False)
    assert cli.main(PLANT) == 1
    err = capsys.readouterr().err
    assert "redrabbit.planter" in err and "Traceback" not in err


def test_other_import_failures_of_the_planter_are_raised(monkeypatch) -> None:
    # A ModuleNotFoundError for any module other than the planter itself is a real fault.
    monkeypatch.setitem(sys.modules, "redrabbit.planter", None)
    monkeypatch.delitem(sys.modules, "redrabbit.planter.cli", raising=False)
    monkeypatch.setattr(commands, "_PLANTER_MODULES", ("something.else",))
    with pytest.raises(ModuleNotFoundError):
        commands.run_plant(cli.plant_namespace(cli.build_parser().parse_args(PLANT)))


# ------------------------------------------------------------------ the real engine, offline


def test_render_writes_the_same_bytes_as_the_legacy_entry(capsys) -> None:
    from redrabbit.replay import main as legacy_main

    record = str(SAMPLE_SET / "drill-record.json")
    a, b = make_tmp("line-render-a-"), make_tmp("line-render-b-")
    assert cli.main(["render", "--record", record, "--out", str(a)]) == 0
    assert legacy_main(["render", "--record", record, "--out", str(b)]) == 0
    capsys.readouterr()
    for name in ("promise-map.txt", "promise-map.html"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
        assert (a / name).stat().st_size > 0


def test_render_of_a_file_that_is_not_a_record_exits_2_and_writes_no_map(capsys) -> None:
    bad = make_tmp() / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    out = make_tmp() / "out"
    assert cli.main(["render", "--record", str(bad), "--out", str(out)]) == 2
    assert "error:" in capsys.readouterr().err
    assert not (out / "promise-map.txt").exists()


def test_drill_with_a_missing_repo_exits_2(capsys) -> None:
    root = make_tmp()
    argv = ["drill", "--repo", str(root / "nope"), "--spec", "s", "--rabbits", str(root),
            "--out", str(root / "out"), "--gates", "examples"]
    assert cli.main(argv) == 2
    assert "is not a directory" in capsys.readouterr().err
    assert not (root / "out").exists()


def test_drill_with_an_unknown_gate_exits_2_in_the_engine(capsys) -> None:
    root = make_tmp()
    argv = ["drill", "--repo", str(root), "--spec", "s", "--rabbits", str(root),
            "--out", str(root / "out"), "--gates", "nothing"]
    assert cli.main(argv) == 2
    assert "unknown gate" in capsys.readouterr().err


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args], cwd=str(repo), shell=False, check=True, capture_output=True,
        encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
    )


def _small_repo() -> Path:
    repo = make_tmp("line-repo-")
    spec = repo / "specs" / "s"
    spec.mkdir(parents=True)
    (spec / "requirements.md").write_text(
        "# Requirements\n\n## Acceptance Criteria\n\n1. WHEN a value is read THEN the system SHALL give 1\n",
        encoding="utf-8", newline="\n",
    )
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    _git(repo, "config", "commit.gpgsign", "false")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def test_plant_without_confirm_credits_prints_the_plan_and_starts_nothing(capsys) -> None:
    repo = _small_repo()
    scratch = make_tmp("line-plant-")
    marker = scratch / "launched.txt"
    standin = scratch / "standin.py"
    standin.write_text(
        "import pathlib, sys\npathlib.Path(sys.argv[1]).write_text('launched', encoding='utf-8')\n",
        encoding="utf-8",
    )
    out = scratch / "out"
    argv = ["plant", "--repo", str(repo), "--spec", "specs/s", "--out", str(out),
            "--kiro-cli", sys.executable, str(standin), str(marker)]
    assert cli.main(argv) == 2
    text = capsys.readouterr().out
    assert "selected promises: 1" in text
    assert "plant starts kiro-cli and costs credits. Nothing was started." in text
    assert not marker.exists() and not out.exists()


def test_plant_with_an_empty_kiro_cli_names_the_option(capsys) -> None:
    repo = _small_repo()
    out = make_tmp("line-plant-") / "out"
    argv = ["plant", "--repo", str(repo), "--spec", "specs/s", "--out", str(out), "--kiro-cli"]
    assert cli.main(argv) == 2
    assert "--kiro-cli" in capsys.readouterr().err


def test_child_process_render_matches_the_legacy_entry() -> None:
    record = str(SAMPLE_SET / "drill-record.json")
    a, b = make_tmp("line-child-a-"), make_tmp("line-child-b-")
    ours = run_child("-m", "line", "render", "--record", record, "--out", str(a))
    legacy = run_child("-m", "redrabbit", "render", "--record", record, "--out", str(b))
    assert ours.returncode == 0, ours.stderr
    assert legacy.returncode == 0, legacy.stderr
    for name in ("promise-map.txt", "promise-map.html"):
        assert (a / name).read_bytes() == (b / name).read_bytes()


# ------------------------------------------------------------------ credits (line-app group 6)

CREDITS_LINE = (
    "drill starts kiro-cli and costs credits. Nothing was started. "
    "Run it again with --confirm-credits to confirm."
)
STANDIN = (
    "import sys\n"
    "with open(sys.argv[1], 'a', encoding='utf-8') as fh:\n"
    "    fh.write(' '.join(sys.argv[2:]) + '\\n')\n"
    "sys.stdout.write('kiro-cli stand-in\\n')\n"
)


@pytest.mark.parametrize("extra, expected", [([], False), (["--confirm-credits"], True)])
def test_drill_passes_the_flag_to_the_engine(monkeypatch, extra, expected) -> None:
    spies = _patch_all(monkeypatch, code=0)
    assert cli.main(DRILL + extra) == 0
    ns = spies["drill"].calls[0]
    assert ns.confirm_credits is expected and type(ns.confirm_credits) is bool


def test_drill_passes_the_refusal_code_through(monkeypatch, capsys) -> None:
    _patch_all(monkeypatch, code=2)
    assert cli.main(DRILL) == 2
    cap = capsys.readouterr()
    assert "credits" not in cap.out and "credits" not in cap.err  # the app adds no words


class DrillWorld:
    """A small real repo with containment, one rabbit and a Stand_In kiro-cli."""

    def __init__(self) -> None:
        from redrabbit import containment

        self.repo = make_tmp("line-drill-repo-")
        spec = self.repo / "specs" / "s"
        spec.mkdir(parents=True)
        (spec / "requirements.md").write_text(
            "# Requirements\n\n## Acceptance Criteria\n\n"
            "1. WHEN the value is read THEN the system SHALL give 1\n",
            encoding="utf-8", newline="\n",
        )
        (self.repo / "mod.py").write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
        (self.repo / "test_mod.py").write_text(
            "import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
            encoding="utf-8", newline="\n",
        )
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "T")
        _git(self.repo, "config", "commit.gpgsign", "false")
        _git(self.repo, "config", "core.autocrlf", "false")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        self.scratch = make_tmp("line-drill-")
        self.rabbits = self.scratch / "rabbits"
        self.rabbits.mkdir()
        diff = (
            "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n"
            "@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n"
        )
        with open(self.rabbits / "rabbit-1.diff", "w", encoding="utf-8", newline="") as fh:
            fh.write(diff)
        (self.rabbits / "rabbits.json").write_text(
            '{"rabbits": [{"diff": "rabbit-1.diff", "criterion": "1", '
            '"description": "value becomes 2"}]}', encoding="utf-8")
        containment.install(self.repo)
        self.marker = self.scratch / "launched.txt"
        self.standin = self.scratch / "standin.py"
        self.standin.write_text(STANDIN, encoding="utf-8")

    def argv(self, out: Path, *extra: str) -> list[str]:
        return ["drill", "--repo", str(self.repo), "--spec", "specs/s",
                "--rabbits", str(self.rabbits), "--out", str(out),
                "--kiro-cli", sys.executable, str(self.standin), str(self.marker), *extra]

    def worktrees(self) -> int:
        done = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=str(self.repo),
                              capture_output=True, encoding="utf-8", errors="replace",
                              check=True, stdin=subprocess.DEVNULL)
        return done.stdout.count("worktree ")


@pytest.fixture()
def drill_world():
    return DrillWorld()


def test_default_gates_without_flag_is_the_engine_refusal(drill_world, capsys) -> None:
    w = drill_world
    out = w.scratch / "out"
    assert cli.main(w.argv(out)) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[-1] == CREDITS_LINE
    assert "gates: examples full reviewer" in lines and "credit gates: reviewer" in lines
    assert not w.marker.exists() and not out.exists()
    assert w.worktrees() == 1


def test_default_gates_with_flag_starts_the_standin(drill_world, capsys) -> None:
    w = drill_world
    out = w.scratch / "out"
    code = cli.main(w.argv(out, "--confirm-credits"))
    cap = capsys.readouterr()
    assert code == 0, cap.err
    assert CREDITS_LINE not in cap.out
    assert w.marker.exists(), "the Stand_In kiro-cli was not started"
    assert (out / "drill-record.json").is_file()


def test_pytest_gates_without_flag_run_and_start_no_kiro_cli(drill_world, capsys) -> None:
    w = drill_world
    out = w.scratch / "out"
    code = cli.main(w.argv(out, "--gates", "examples", "full"))
    cap = capsys.readouterr()
    assert code == 0, cap.err
    assert CREDITS_LINE not in cap.out
    assert not w.marker.exists()
    assert (out / "drill-record.json").is_file()


def test_line_and_legacy_child_processes_give_the_same_refusal(drill_world) -> None:
    w = drill_world
    out_a, out_b = w.scratch / "a", w.scratch / "b"
    ours = run_child("-m", "line", *w.argv(out_a))
    legacy = run_child("-m", "redrabbit", *w.argv(out_b))
    assert ours.returncode == legacy.returncode == 2, (ours.stderr, legacy.stderr)
    ours_lines = [ln for ln in ours.stdout.splitlines()]
    legacy_lines = [ln for ln in legacy.stdout.splitlines()]
    assert ours_lines == legacy_lines
    assert ours_lines[-1] == CREDITS_LINE
    assert not w.marker.exists() and not out_a.exists() and not out_b.exists()