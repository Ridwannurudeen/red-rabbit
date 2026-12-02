"""Regression checks for acceptance input and command boundaries."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _line_support import APP, REQUIREMENTS, SAMPLE_SET, passing_records

from line import acceptance, cli


def _run_files(root, planter, drill):
    (root / "plant").mkdir()
    (root / "drill").mkdir()
    (root / "plant" / "planter-record.json").write_text(json.dumps(planter), encoding="utf-8")
    (root / "drill" / "drill-record.json").write_text(json.dumps(drill), encoding="utf-8")
    (root / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
    return ["--plant-dir", str(root / "plant"), "--drill-dir", str(root / "drill"),
            "--requirements", str(root / "requirements.md"), "--signoff", str(root / "signoff.md")]


@pytest.mark.parametrize("which,value", [
    ("promises", 5), ("promises", ["x"]), ("rabbits", ["x"]),
    ("answers", [{"answer": "x"}]), ("strip", {"witness": {"deleted_dirs": 5}}),
    ("patch", ["bad"]), ("planter_rabbits", ["bad"]), ("witness", "bad"),
    ("deleted", ["ok", 2]), ("verdict", ["bad"]),
])
@pytest.mark.parametrize("forwarder", [False, True])
def test_bad_check_shapes_fail_closed(tmp_path, capsys, which, value, forwarder):
    planter, drill = passing_records()
    if which in ("promises", "strip"):
        planter[which] = value
    elif which == "patch":
        drill["rabbits"][0]["patch_id"] = value
    elif which == "planter_rabbits":
        planter["promises"][0]["rabbits"] = value
    elif which == "witness":
        planter["strip"]["witness"] = value
    elif which == "deleted":
        planter["strip"]["witness"]["deleted_first_200"] = value
    elif which == "verdict":
        drill["answers"][0]["answer"]["verdict"] = value
    else:
        drill[which] = value
    args = _run_files(tmp_path, planter, drill)
    code = (acceptance.check_main(args, tmp_path) if forwarder else cli.main(["acceptance", "check", *args]))
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert "cannot read the acceptance inputs" in captured.err


@pytest.mark.parametrize("field,value", [("criteria", 5), ("criteria", ["x"]), ("rabbits", ["x"]),
                                        ("criteria", [{"id": []}]), ("rabbits", [{"rabbit_id": []}])])
def test_bad_set_shapes_fail_closed(tmp_path, capsys, field, value):
    folder = tmp_path / "set"
    shutil.copytree(SAMPLE_SET, folder)
    path = folder / "drill-record.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record[field] = value
    path.write_text(json.dumps(record), encoding="utf-8")
    assert cli.main(["acceptance", "set", "--folder", str(folder)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert "cannot read the rabbit set" in captured.err


def test_sample_b_environment_is_trimmed(monkeypatch):
    monkeypatch.setenv(acceptance.SAMPLE_B_ENV, "  sample folder  ")
    assert acceptance.sample_b_folder() == Path("sample folder")


def test_read_errors_are_one_physical_line(monkeypatch, tmp_path, capsys):
    def bad_read(_path):
        raise ValueError("bad\nrecord")

    monkeypatch.setattr(acceptance, "_read_json", bad_read)
    args = ["--plant-dir", str(tmp_path), "--drill-dir", str(tmp_path), "--requirements", "x"]
    assert cli.main(["acceptance", "check", *args]) == 2
    assert len(capsys.readouterr().err.splitlines()) == 1


def test_excessive_manifest_nesting_is_a_failed_finding(tmp_path, capsys):
    folder = tmp_path / "set"
    shutil.copytree(SAMPLE_SET, folder)
    depth = sys.getrecursionlimit() * 20
    (folder / "rabbits.json").write_text("[" * depth + "]" * depth, encoding="utf-8")
    assert cli.main(["acceptance", "set", "--folder", str(folder)]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "FAIL  rabbits.json fits the diff files and the recorded criteria:" in captured.out
    assert "RABBIT SET FAILED" in captured.out


def test_command_check_uses_requested_folders():
    args = cli.build_parser().parse_args(acceptance.acceptance_commands("sample", "plant", "drill")["check"][3:-4] + ["--plant-exit", "0", "--drill-exit", "0"])
    assert args.plant_dir == Path("plant")
    assert args.drill_dir == Path("drill")
    assert args.requirements == Path("sample") / acceptance.SPEC_REL / "requirements.md"


def test_null_witness_is_a_failed_finding_not_a_read_error(tmp_path, capsys):
    planter, drill = passing_records()
    planter["strip"]["witness"] = None
    args = _run_files(tmp_path, planter, drill)
    assert cli.main(["acceptance", "check", *args, "--plant-exit", "0", "--drill-exit", "0"]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "ACCEPTANCE FAILED" in captured.out


@pytest.mark.parametrize("forwarder", [False, True])
def test_null_rabbit_identity_cannot_pass(tmp_path, capsys, forwarder):
    planter, drill = passing_records()
    planter["promises"][0]["rabbits"][0]["rabbit_id"] = None
    drill["rabbits"][0]["rabbit_id"] = None
    for item in drill["answers"]:
        if item["rabbit_id"] == "r1":
            item["rabbit_id"] = None
    args = _run_files(tmp_path, planter, drill) + ["--plant-exit", "0", "--drill-exit", "0"]
    code = acceptance.check_main(args, tmp_path) if forwarder else cli.main(["acceptance", "check", *args])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1


def test_windows_printed_json_preserves_argv_and_placeholders(monkeypatch):
    argv = ["python", "-m", "line", "-quote\"in", 'space "quote" and trailing\\',
            "-a&|;$(whoami)`<>' space", "line\nbreak", "<folder>", "<code>"]
    monkeypatch.setattr(acceptance.sys, "platform", "win32")
    assert json.loads(acceptance._shell_text(argv)) == argv
    built = acceptance.acceptance_commands("sample", "plant", "drill")
    for command in built.values():
        assert json.loads(acceptance._shell_text(command)) == command
    assert "--out=<folder>" in built["canary"]
    assert "<code>" in built["check"]


@pytest.mark.parametrize("parts", [("line",), ("lib", "site-packages", "line")])
def test_import_outside_checkout_and_explicit_inputs(tmp_path, parts):
    package = tmp_path.joinpath(*parts)
    package.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(APP / "line", package)
    planter, drill = passing_records()
    run = tmp_path / "run"
    run.mkdir()
    flags = _run_files(run, planter, drill)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(package.parent), str(APP.parents[1] / "skeleton")])
    env.pop(acceptance.SAMPLE_B_ENV, None)
    for args, expected in [(["--help"], 0), (["acceptance", "--help"], 0),
                           (["acceptance", "set", "--folder", str(SAMPLE_SET)], 0),
                           (["acceptance", "check", *flags, "--plant-exit", "0", "--drill-exit", "0"], 0),
                           (["acceptance", "commands", "--sample-b", "S", "--plant-out", "P", "--drill-out", "D"], 0),
                           (["acceptance", "set"], 2), (["acceptance", "commands"], 2)]:
        proc = subprocess.run([sys.executable, "-B", "-m", "line", *args], cwd=tmp_path,
                              env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert proc.returncode == expected, (args, proc.stdout, proc.stderr)
        if expected == 2:
            assert len(proc.stderr.splitlines()) == 1


@pytest.mark.parametrize("forwarder", [False, True])
@pytest.mark.parametrize("same_promise", [False, True])
def test_repeated_rabbit_id_cannot_pass(tmp_path, capsys, forwarder, same_promise):
    planter, drill = passing_records()
    rabbit = dict(planter["promises"][0]["rabbits"][0])
    promise = planter["promises"][0 if same_promise else 1]
    promise["rabbits"].append(rabbit)
    for item in drill["answers"]:
        if item["rabbit_id"] != "r1":
            item["answer"]["verdict"] = "CAUGHT"
    args = _run_files(tmp_path, planter, drill) + ["--plant-exit", "0", "--drill-exit", "0"]
    code = acceptance.check_main(args, tmp_path) if forwarder else cli.main(["acceptance", "check", *args])
    captured = capsys.readouterr()
    assert code == 2, captured.out
    assert "PASSED" not in captured.out
    assert captured.out == ""
    assert len(captured.err.splitlines()) == 1
    assert "cannot read the acceptance inputs" in captured.err
    assert "duplicate rabbit_id: r1" in captured.err


def test_one_megabyte_signoff_line_finishes_under_one_second():
    script = (
        "import time\n"
        "from line.acceptance import parse_signoff\n"
        "prefix = 'r1: real bug, 2026-01-01, x'\n"
        "line = prefix + ' ' * (1024 * 1024 - len(prefix) - 1) + 'y'\n"
        "start = time.perf_counter()\n"
        "assert parse_signoff(line) == {}\n"
        "elapsed = time.perf_counter() - start\n"
        "print(elapsed)\n"
        "assert elapsed < 1.0, elapsed\n"
    )
    proc = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=3, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)


def test_ordinary_signoff_lines_keep_their_results():
    text = (
        "r1: real bug, 2026-01-02, Maintainer\n"
        "  - r-2: equivalent mutant, 2026-01-03,  mAiNtAiNeR  \n"
        "\t* r_3.0: wrong clause, 2026-01-04,\tMaintainer\t\n"
        "r4: real bug, 2026-01-05, Someone Else\n"
        "r5: real bug, 2026-01-05, Maintainer Extra\n"
        "r6: real bug, 2026-01-05, \n"
        "r1: wrong clause, 2026-01-06, Maintainer\n"
    )
    assert acceptance.parse_signoff(text) == {
        "r1": "wrong clause", "r-2": "equivalent mutant", "r_3.0": "wrong clause",
    }


def test_overlong_signoff_line_is_skipped_without_losing_the_next_line():
    text = "r1: real bug, 2026-01-01," + " " * 4096 + "Maintainer\n"
    text += "r2: wrong clause, 2026-01-02, Maintainer\n"
    assert acceptance.parse_signoff(text) == {"r2": "wrong clause"}
