"""Scaffold tests: CLI exit codes, text helpers, model and test support."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import _support
from guarddrill import cli, textutil
from guarddrill.model import Finding

APP = Path(__file__).resolve().parents[1]


def _run(args, **kw):
    return subprocess.run(
        [sys.executable, "-m", "guarddrill", *args],
        cwd=str(APP),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        **kw,
    )


@pytest.mark.parametrize("args", [[], ["bogus"], ["--nope"]])
def test_usage_errors_exit_2_and_list_subcommands(args):
    proc = _run(args)
    assert proc.returncode == 2
    for name in ("drill", "compare", "live"):
        assert name in proc.stderr


def test_parser_raises_usage_error():
    with pytest.raises(cli.UsageError):
        cli.build_parser().parse_args(["bogus"])
    assert cli.main([]) == 2
    assert cli.main(["bogus"]) == 2


@pytest.mark.parametrize("name", ["drill", "compare", "live"])
def test_subcommands_registered(name):
    assert cli.build_parser().parse_args([name]).command == name


# Feature: guard-drill, scaffold: wrap keeps every line within 100 characters
@settings(max_examples=100, deadline=None)
@given(st.text(max_size=400))
def test_wrap_width(text):
    for line in textutil.wrap(text).split("\n"):
        assert len(line) <= 100


# Feature: guard-drill, scaffold: sanitize leaves no control character
@settings(max_examples=100, deadline=None)
@given(st.text(max_size=200))
def test_sanitize_has_no_control_chars(text):
    out = textutil.sanitize(text)
    assert not any(ord(ch) < 32 and ch != "\n" for ch in out)
    assert "\x7f" not in out and "\x85" not in out


def test_finding_message_cut():
    assert len(Finding("a", "bad_rule", "x" * 900).message) == 500


def test_atomic_write_and_remove(tmp_folder):
    target = tmp_folder / "sub" / "f.txt"
    textutil.atomic_write(target, "caf\u00e9\n")
    assert target.read_bytes() == "caf\u00e9\n".encode("utf-8")
    assert [p.name for p in target.parent.iterdir()] == ["f.txt"]
    assert textutil.remove_tree(tmp_folder / "sub", root=tmp_folder)
    assert not (tmp_folder / "sub").exists()
    with pytest.raises(ValueError):
        textutil.remove_tree(tmp_folder, root=tmp_folder)


def test_output_path_containment(tmp_folder):
    project = tmp_folder / "p"
    project.mkdir()
    with pytest.raises(ValueError):
        textutil.check_output_path(project / "out", project)
    with pytest.raises(ValueError):
        textutil.check_output_path(project, project)
    textutil.check_output_path(tmp_folder / "out", project)


def test_git_repo_has_containment(git_repo):
    from redrabbit import containment

    containment.verify(git_repo)


@pytest.mark.parametrize("explicit_home", [False, True], ids=["inherited", "explicit"])
def test_child_installs_keep_integrity_records_in_scratch_home(
    tmp_folder, _scratch_integrity_records, explicit_home
):
    repo = _support.make_git_repo(tmp_folder, install_containment=False)
    home = Path(os.environ["HOME"])
    assert home.is_relative_to(_scratch_integrity_records), home
    env = None
    if explicit_home:
        home = tmp_folder / "explicit-home"
        home.mkdir()
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "from redrabbit import containment, githooks\n"
        "repo, home = map(Path, sys.argv[1:])\n"
        "assert Path.home() == home, 'child did not inherit the scratch home'\n"
        "assert os.environ['HOME'] == os.environ['USERPROFILE'] == str(home)\n"
        "containment.install(repo)\n"
        "containment.verify(repo)\n"
        "path = githooks.integrity_record(repo)\n"
        "assert path.parent == home / '.redrabbit' / 'githook-integrity'\n"
        "assert path.is_file()\n"
        "print(json.dumps(str(path)))\n"
    )
    child = subprocess.run(
        [sys.executable, "-B", "-c", code, str(repo), str(home)], env=env,
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert child.returncode == 0, child.stdout + child.stderr
    assert Path(json.loads(child.stdout)).is_file()


def test_standins_and_sentinel(tmp_folder, sentinel_kiro_cli):
    for kind, value, expected in (("exit", 2, 2), ("exit", 0, 0), ("crash", 0, 1)):
        script = _support.write_standin(tmp_folder, kind, value, name=f"s_{kind}_{value}.py")
        proc = subprocess.run(
            [sys.executable, str(script)],
            input="{}",
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            shell=False,
        )
        assert proc.returncode == expected
    assert not sentinel_kiro_cli[1].exists()
    assert _support.write_standin(tmp_folder, "sleep", 1).is_file()
