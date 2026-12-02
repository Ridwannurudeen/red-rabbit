"""The acceptance glue: the moved checker, the forwarder script, the rabbit set check, the builders."""

from __future__ import annotations

import importlib.util
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _line_support import (
    APP,
    REQUIREMENTS,
    SAMPLE_SET,
    make_tmp,
    passing_records,
    run_child,
)

from line import acceptance, cli

SCRIPT = APP / "acceptance-planter-sample-b" / "check_acceptance.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("check_acceptance_forwarder", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_run(root: Path, planter: dict, drill: dict, signoff: str = "") -> dict[str, str]:
    (root / "plant").mkdir(parents=True)
    (root / "drill").mkdir()
    (root / "plant" / "planter-record.json").write_text(json.dumps(planter), encoding="utf-8")
    (root / "drill" / "drill-record.json").write_text(json.dumps(drill), encoding="utf-8")
    (root / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
    (root / "signoff.md").write_text(signoff, encoding="utf-8")
    return {
        "--plant-dir": str(root / "plant"),
        "--drill-dir": str(root / "drill"),
        "--requirements": str(root / "requirements.md"),
        "--signoff": str(root / "signoff.md"),
    }


def _flags(opts: dict[str, str], *extra: str) -> list[str]:
    return [x for k, v in opts.items() for x in (k, v)] + list(extra)


# ------------------------------------------------------------------ the moved checker


def test_forwarder_exposes_the_moved_functions() -> None:
    module = _load_script()
    assert module.findings is acceptance.findings
    assert module.parse_signoff is acceptance.parse_signoff
    assert module.render is acceptance.render
    assert callable(module.main)


def test_script_and_action_give_the_same_text_and_code(capsys) -> None:
    planter, drill = passing_records()
    opts = _write_run(make_tmp(), planter, drill, signoff="r1: real bug, 2026-01-02, Maintainer\n")
    args = _flags(opts, "--plant-exit", "0", "--drill-exit", "0")
    code_script = _load_script().main(args)
    out_script = capsys.readouterr().out
    code_action = cli.main(["acceptance", "check", *args])
    out_action = capsys.readouterr().out
    assert code_script == code_action == 0
    assert out_script == out_action
    assert "ACCEPTANCE PASSED" in out_action and "Holes claimed (real bug sign-off): r1" in out_action


def test_failing_run_exits_1_in_both(capsys) -> None:
    planter, drill = passing_records()
    opts = _write_run(make_tmp(), planter, drill)
    args = _flags(opts, "--plant-exit", "1", "--drill-exit", "0")
    assert _load_script().main(args) == 1
    assert cli.main(["acceptance", "check", *args]) == 1
    assert "ACCEPTANCE FAILED" in capsys.readouterr().out


def test_unreadable_inputs_exit_2_in_both(capsys) -> None:
    missing = str(make_tmp() / "nothing")
    args = ["--plant-dir", missing, "--drill-dir", missing, "--requirements", missing + ".md"]
    assert _load_script().main(args) == 2
    assert cli.main(["acceptance", "check", *args]) == 2
    assert "cannot read the acceptance inputs" in capsys.readouterr().err


def test_script_runs_as_a_child_process_with_its_old_options() -> None:
    planter, drill = passing_records()
    opts = _write_run(make_tmp(), planter, drill)
    proc = run_child(str(SCRIPT), *_flags(opts, "--plant-exit", "0", "--drill-exit", "0"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ACCEPTANCE PASSED" in proc.stdout


def test_requirements_default_comes_from_the_sample_b_variable(monkeypatch, capsys) -> None:
    planter, drill = passing_records()
    root = make_tmp()
    opts = _write_run(root, planter, drill)
    sample = make_tmp("line-sample-b-")
    spec_dir = sample / ".kiro" / "specs" / "retry-backoff"
    spec_dir.mkdir(parents=True)
    (spec_dir / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
    del opts["--requirements"]
    monkeypatch.setenv(acceptance.SAMPLE_B_ENV, str(sample))
    assert acceptance.default_requirements() == spec_dir / "requirements.md"
    assert cli.main(["acceptance", "check", *_flags(opts, "--plant-exit", "0", "--drill-exit", "0")]) == 0
    assert "ACCEPTANCE PASSED" in capsys.readouterr().out


def test_sample_b_folder_without_the_variable_is_next_to_the_repository(monkeypatch) -> None:
    monkeypatch.delenv(acceptance.SAMPLE_B_ENV, raising=False)
    assert acceptance.sample_b_folder() == acceptance.REPO_ROOT.parent / "red-rabbit-sample-b"
    monkeypatch.setenv(acceptance.SAMPLE_B_ENV, "   ")
    assert acceptance.sample_b_folder() == acceptance.REPO_ROOT.parent / "red-rabbit-sample-b"


# ------------------------------------------------------------------ the rabbit set


def test_committed_rabbit_set_passes() -> None:
    checks = acceptance.check_sample_set(SAMPLE_SET)
    assert len(checks) == 5
    assert all(c["ok"] for c in checks), checks


def test_set_action_exit_codes(capsys) -> None:
    assert cli.main(["acceptance", "set"]) == 0
    assert "RABBIT SET PASSED" in capsys.readouterr().out
    assert cli.main(["acceptance", "set", "--folder", str(make_tmp() / "nothing")]) == 2
    assert "cannot read the rabbit set" in capsys.readouterr().err


def test_set_action_fails_on_a_damaged_copy(capsys) -> None:
    copy = make_tmp("line-set-") / "set"
    shutil.copytree(SAMPLE_SET, copy)
    (copy / "b-rabbit-3.diff").unlink()
    assert cli.main(["acceptance", "set", "--folder", str(copy)]) == 1
    assert "RABBIT SET FAILED" in capsys.readouterr().out


def test_set_is_not_fooled_by_a_diff_with_a_carriage_return() -> None:
    copy = make_tmp("line-set-") / "set"
    shutil.copytree(SAMPLE_SET, copy)
    path = copy / "b-rabbit-1.diff"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    failed = [c["name"] for c in acceptance.check_sample_set(copy) if not c["ok"]]
    assert "every diff holds LF line endings only" in failed


# ------------------------------------------------------------------ the command builders


def test_builders_give_the_runbook_command_lines() -> None:
    sample = "C:/work/red-rabbit-sample-b"
    assert acceptance.plant_argv(sample, "out/plant") == [
        "python", "-m", "line", "plant", f"--repo={sample}", "--spec", ".kiro/specs/retry-backoff",
        "--out=out/plant", "--confirm-credits", "--controls",
    ]
    canary = acceptance.canary_argv(sample)
    assert canary[-5:] == ["--promise", "AC-1", "--per-promise", "1", "--confirm-credits"]
    assert "--out=<folder>" in canary
    drill = acceptance.drill_argv(sample, "out/plant", "out/drill")
    assert drill[3:5] == ["drill", f"--repo={sample}"] and "--reviewer-agent" in drill
    assert acceptance.check_argv(0, 1)[-4:] == ["--plant-exit", "0", "--drill-exit", "1"]
    assert "<code>" in acceptance.check_argv()
    sets = acceptance.sample_set_drill_argv(sample, "out/set")
    assert sets[-3:] == ["--gates", "examples", "full"]
    assert "--rabbits=apps/line/acceptance-sample-b" in sets
    # line-app Requirement 9.12: the default-gate drill line confirms credits, the
    # sample-set line (examples and full only) does not.
    assert drill[-1] == "--confirm-credits" and drill.count("--confirm-credits") == 1
    assert "--confirm-credits" not in sets


def test_the_check_command_names_the_signoff_file() -> None:
    """The default check command names the same source-anchored sign-off as the checker."""
    check = acceptance.acceptance_commands("S", "P", "D")["check"]
    assert f"--signoff={(acceptance.REPO_ROOT / acceptance.SIGNOFF_REL).as_posix()}" in check


@pytest.mark.parametrize("selected_signoff", [False, True], ids=["default", "selected"])
def test_printed_check_reproduces_the_run_from_two_cwds(tmp_path, monkeypatch, capsys, selected_signoff) -> None:
    """The printed argv preserves the full check output and the chosen sign-off across cwd changes."""
    source = tmp_path / "checkout"
    signoff_rel = Path(acceptance.PLANTER_ACCEPTANCE_REL) / acceptance.SIGNOFF_NAME_FILE
    default_signoff = source / signoff_rel
    default_signoff.parent.mkdir(parents=True)
    default_signoff.write_text("r2: real bug, 2026-01-02, Maintainer\n", encoding="utf-8")
    monkeypatch.setattr(acceptance, "REPO_ROOT", source)
    planter, drill = passing_records()
    opts = _write_run(tmp_path / "run", planter, drill, "r1: real bug, 2026-01-02, Maintainer\n")
    sample = tmp_path / "sample"
    requirements = sample / acceptance.SPEC_REL / "requirements.md"
    requirements.parent.mkdir(parents=True)
    requirements.write_text(REQUIREMENTS, encoding="utf-8")
    opts["--requirements"] = str(requirements)
    if not selected_signoff:
        del opts["--signoff"]
    cwds = [tmp_path / "cwd-one", tmp_path / "elsewhere" / "cwd-two"]
    for cwd, result in zip(cwds, ["equivalent mutant", "wrong clause"]):
        decoy = cwd / signoff_rel
        decoy.parent.mkdir(parents=True)
        decoy.write_text(f"r1: {result}, 2026-01-02, Maintainer\n", encoding="utf-8")
    relative_decoy = tmp_path / "elsewhere" / "run" / "signoff.md"
    relative_decoy.parent.mkdir()
    relative_decoy.write_text("r1: wrong clause, 2026-01-02, Maintainer\n", encoding="utf-8")
    monkeypatch.chdir(cwds[0])
    original_code = cli.main(["acceptance", "check", *_flags(opts, "--plant-exit", "0", "--drill-exit", "0")])
    original_output = capsys.readouterr()
    assert original_code == 0 and original_output.err == ""
    assert f"Holes claimed (real bug sign-off): {'r1' if selected_signoff else 'r2'}\n" in original_output.out
    commands_args = ["acceptance", "commands", "--sample-b", str(sample),
                     "--plant-out", opts["--plant-dir"], "--drill-out", opts["--drill-dir"]]
    if selected_signoff:
        commands_args += ["--signoff", "../run/signoff.md"]
    assert cli.main(commands_args) == 0
    printed = capsys.readouterr()
    assert printed.err == ""
    lines = printed.out.splitlines()
    check_line = lines[lines.index("check:") + 1].strip()
    argv = json.loads(check_line) if sys.platform == "win32" else shlex.split(check_line)
    argv = ["0" if arg == acceptance.CODE_PLACEHOLDER else arg for arg in argv]
    for cwd in cwds:
        monkeypatch.chdir(cwd)
        code = cli.main(["acceptance", "check", *_flags(opts, "--plant-exit", "0", "--drill-exit", "0")])
        assert (code, capsys.readouterr()) == (original_code, original_output)
        code = cli.main(argv[3:])
        assert (code, capsys.readouterr()) == (original_code, original_output)


def test_the_flag_decision_goes_through_the_engine_predicate(monkeypatch) -> None:
    """The builders hold no gate list of their own: flip the Engine answer and they follow."""
    monkeypatch.setattr(acceptance, "gates_spend_credits", lambda gates: False)
    assert "--confirm-credits" not in acceptance.drill_argv("S", "P", "D")
    monkeypatch.setattr(acceptance, "gates_spend_credits", lambda gates: True)
    assert "--confirm-credits" in acceptance.sample_set_drill_argv("S", "O")


def test_acceptance_commands_are_in_runbook_order() -> None:
    commands = acceptance.acceptance_commands("S", "P", "D")
    assert list(commands) == ["canary", "plant", "drill", "check", "sample-set-drill"]


def test_commands_action_prints_every_line(capsys) -> None:
    assert cli.main(["acceptance", "commands", "--sample-b", "S", "--plant-out", "P", "--drill-out", "D"]) == 0
    out = capsys.readouterr().out
    for label, argv in acceptance.acceptance_commands("S", "P", "D").items():
        assert f"{label}:\n  {acceptance._shell_text(argv)}\n" in out


def test_default_command_lines_use_the_repository_acceptance_folders(capsys, monkeypatch) -> None:
    monkeypatch.setenv(acceptance.SAMPLE_B_ENV, "S")
    cli.main(["acceptance", "commands"])
    out = capsys.readouterr().out
    assert "apps/line/acceptance-planter-sample-b/plant" in out
    assert "apps/line/acceptance-planter-sample-b/drill" in out


def test_the_actions_start_no_process(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("an acceptance action started a process")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    assert cli.main(["acceptance", "commands"]) == 0
    assert cli.main(["acceptance", "set"]) == 0
    planter, drill = passing_records()
    opts = _write_run(make_tmp(), planter, drill)
    assert cli.main(["acceptance", "check", *_flags(opts, "--plant-exit", "0", "--drill-exit", "0")]) == 0
