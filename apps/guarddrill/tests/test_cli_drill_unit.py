"""Unit tests of the ``drill`` subcommand: usage-error paths and the closing line."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import _support
from guarddrill import cli


@pytest.fixture
def project():
    repo = _support.make_git_repo()
    yield repo
    _support.remove_tempdir(repo.parent)


@pytest.fixture
def out_dir():
    folder = _support.make_tempdir("rrgd-cliout-")
    yield folder / "out"
    _support.remove_tempdir(folder)


def _drill(project, out, *extra):
    return cli.main(["drill", "--project", str(project), "--out", str(out), *extra])


def test_missing_arguments_name_the_argument(capsys):
    assert cli.main(["drill", "--out", "x"]) == 2
    assert "--project" in capsys.readouterr().err
    assert cli.main(["drill", "--project", "x"]) == 2
    assert "--out" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "3601", "abc"])
def test_bad_timeout_is_refused_and_nothing_is_written(project, out_dir, capsys, value):
    assert _drill(project, out_dir, "--timeout", value) == 2
    err = capsys.readouterr().err
    assert "--timeout" in err and repr(value) in err
    assert not out_dir.exists()


def test_bad_credential_env_name_is_refused(project, out_dir, capsys):
    assert _drill(project, out_dir, "--credential-env", "1BAD") == 2
    assert "--credential-env" in capsys.readouterr().err
    assert not out_dir.exists()


def test_project_that_is_not_a_git_root_is_refused(out_dir, capsys):
    plain = _support.make_tempdir("rrgd-plain-")
    try:
        assert _drill(plain, out_dir) == 2
        assert plain.name in capsys.readouterr().err
        assert _drill(plain / "missing", out_dir) == 2
    finally:
        _support.remove_tempdir(plain)
    assert not out_dir.exists()


def test_out_inside_project_is_refused_naming_both_paths(project, capsys):
    out = project / "drill-out"
    assert _drill(project, out) == 2
    err = capsys.readouterr().err
    assert str(out) in err and str(project) in err
    assert not out.exists()


def test_out_that_is_a_file_is_refused(project, capsys):
    folder = _support.make_tempdir("rrgd-cliout-")
    try:
        target = folder / "file.txt"
        target.write_text("x", encoding="utf-8")
        assert _drill(project, target) == 2
        assert "--out" in capsys.readouterr().err
    finally:
        _support.remove_tempdir(folder)


def test_catalogue_that_is_not_a_folder_is_refused(project, out_dir, capsys):
    assert _drill(project, out_dir, "--catalogue", str(project / "nope")) == 2
    assert "--catalogue" in capsys.readouterr().err


def test_first_failure_wins_check_15_before_check_6(out_dir, capsys):
    assert _drill("does-not-exist", out_dir, "--timeout", "0") == 2
    err = capsys.readouterr().err
    assert "--timeout" in err and "does-not-exist" not in err


def test_unknown_rule_names_the_rule_and_the_known_ones(project, out_dir, capsys):
    assert _drill(project, out_dir, "--rule", "ghost") == 2
    err = capsys.readouterr().err
    assert "ghost" in err and "Rule_Ids that exist" in err
    assert not out_dir.exists()


def test_missing_cases_from_file_is_refused(project, out_dir, capsys):
    missing = project.parent / "no-record.json"
    assert _drill(project, out_dir, "--cases-from", str(missing)) == 2
    assert "--cases-from" in capsys.readouterr().err
    assert not out_dir.exists()


def test_drill_with_no_rule_ends_with_the_closing_line(project, out_dir, capsys):
    assert _drill(project, out_dir) == 0
    out = capsys.readouterr().out
    last = out.rstrip("\n").splitlines()[-1]
    assert last == f"out={out_dir} rules=0 rabbits=0 answers=0"
    assert re.fullmatch(r"out=.+ rules=\d+ rabbits=\d+ answers=\d+", last)
    map_bytes = (out_dir / cli.MAP_NAME).read_bytes()
    assert not map_bytes.startswith(b"\xef\xbb\xbf") and b"\r" not in map_bytes
    assert (out_dir / "guard-drill-record.json").is_file()
