"""Tests for the bootstrapper's treatment of a denied ancestor of the tree (round 13, DECIDE-R13-COLLECT).

A contained run collects from ``area.tree``. pytest 9.2 then stats the tree's parent (``gethookproxy``
-> ``_pytest.config._get_directory`` -> ``Path.is_file``), the label folder, which the AppContainer may
not read. ``judge_boot`` replaces ``_get_directory`` so that a ``PermissionError`` on a strict ancestor of
its start working directory counts as "a directory"; any other ``PermissionError`` still raises, and a
missing ``_get_directory`` is a refusal.

No boundary, no ACL: a small ``-I`` driver script fakes ``os.stat`` for one path (or deletes
``_get_directory``) and then runs the bootstrapper as ``__main__`` in a real subprocess.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import judge_boot, judge_plugin
from redrabbit.hardener.isolation import judge_command, judge_env

OK = "def test_ok():\n    assert True\n"
CONFTEST = "import os\nos.environ['RR_ROOT_CONFTEST'] = 'loaded'\n"
USES_CONFTEST = "import os\n\n\ndef test_conftest_loaded():\n    assert os.environ.get('RR_ROOT_CONFTEST') == 'loaded'\n"

DRIVER = textwrap.dedent('''\
    import os, runpy, sys

    mode, deny, boot = sys.argv[1], os.path.normcase(os.path.abspath(sys.argv[2])), sys.argv[3]
    rest = sys.argv[4:]
    if mode == "no-get-directory":
        import _pytest.config
        del _pytest.config._get_directory
    real_stat = os.stat

    def stat(path, *a, **k):
        if os.path.normcase(os.path.abspath(os.fspath(path))) == deny:
            raise PermissionError(13, "Access is denied", os.fspath(path))
        return real_stat(path, *a, **k)

    os.stat = stat
    if mode == "plain-pytest":  # the same fake, no bootstrapper: pytest as it is
        import pytest
        sys.exit(int(pytest.main(rest)))
    sys.argv = [boot, *rest]
    runpy.run_path(boot, run_name="__main__")
''')


def _run(tmp: Path, mode: str, deny: Path, files: dict[str, str], cwd_rel: str = "tree"):
    area, tree, judge, scratch = tmp / "area", tmp / "area" / "tree", tmp / "judge", tmp / "scratch"
    for folder in (tree, judge, scratch):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(judge_plugin.__file__, judge / "rr_judge_plugin.py")
    boot = judge / "rr_judge_boot.py"
    shutil.copyfile(judge_boot.__file__, boot)
    (judge / "driver.py").write_text(DRIVER, encoding="utf-8")
    (tree / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    for rel, text in files.items():
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_text(text, encoding="utf-8", newline="\n")
    names = [rel for rel in files if rel.rsplit("/", 1)[-1].startswith("test_")]
    pytest_args = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *names]
    inner = judge_command(pytest_args, "run", scratch, judge)  # [python, -I, boot, ...pytest words]
    words = inner[3:]
    if mode == "plain-pytest":
        words = ["-p", "no:cacheprovider", *names]
    env = judge_env({**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, judge)
    env["PYTHONPATH"] = str(judge)
    cmd = [sys.executable, "-I", str(judge / "driver.py"), mode, str(deny), str(boot), *words]
    return subprocess.run(cmd, cwd=str(area / cwd_rel), capture_output=True, encoding="utf-8", errors="replace",
                          env=env, timeout=120)


@pytest.fixture
def tmp():
    root = Path(tempfile.mkdtemp(prefix="rr-jb-anc-"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a_denied_parent_of_the_tree_runs_through_the_bootstrapper_and_exits_zero(tmp):
    proc = _run(tmp, "shim", tmp / "area", {"tests/test_ok.py": OK})
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_same_denied_parent_without_the_bootstrapper_errors_in_collection(tmp):
    proc = _run(tmp, "plain-pytest", tmp / "area", {"tests/test_ok.py": OK})
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "PermissionError" in proc.stdout + proc.stderr


def test_a_root_conftest_of_the_tree_still_loads_under_a_denied_parent(tmp):
    proc = _run(tmp, "shim", tmp / "area", {"conftest.py": CONFTEST, "tests/test_c.py": USES_CONFTEST})
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_a_permission_error_inside_the_tree_still_errors(tmp):
    proc = _run(tmp, "shim", tmp / "area" / "tree" / "tests", {"tests/test_ok.py": OK})
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "PermissionError" in proc.stdout + proc.stderr


def test_a_permission_error_on_a_sibling_of_the_tree_is_not_forgiven(tmp):
    sibling = tmp / "area" / "other"
    sibling.mkdir(parents=True)
    # a path that is not an ancestor of the start working directory gets no pass from the shim
    (tmp / "area" / "tree").mkdir(parents=True, exist_ok=True)
    wrapper = judge_boot._ancestor_forgiving(lambda p: (_ for _ in ()).throw(PermissionError(13, "denied")),
                                             str(tmp / "area" / "tree"))
    assert wrapper(Path(tmp / "area")) == Path(tmp / "area")
    with pytest.raises(PermissionError):
        wrapper(sibling)
    with pytest.raises(PermissionError):
        wrapper(tmp / "area" / "tree")  # the start directory itself is not a strict ancestor
    with pytest.raises(PermissionError):
        wrapper(tmp / "area" / "tree" / "tests")


def test_a_missing_get_directory_is_a_refusal_not_a_pass(tmp):
    proc = _run(tmp, "no-get-directory", tmp / "area", {"tests/test_ok.py": OK})
    assert proc.returncode == judge_boot.NO_EVIDENCE_STATUS, proc.stdout + proc.stderr
    assert "_get_directory" in proc.stderr


def test_the_wrapper_passes_a_non_permission_error_and_the_original_value_through():
    seen = []

    def original(path):
        seen.append(path)
        if str(path) == "boom":
            raise FileNotFoundError("x")
        return path

    wrapper = judge_boot._ancestor_forgiving(original, os.getcwd())
    assert wrapper("fine") == "fine"
    with pytest.raises(FileNotFoundError):
        wrapper("boom")


@given(depth=st.integers(min_value=1, max_value=4), up=st.integers(min_value=0, max_value=5))
@settings(max_examples=10, deadline=None)
def test_only_strict_ancestors_of_the_start_directory_are_forgiven(depth, up):
    start = os.path.abspath(os.path.join(os.sep, *[f"d{i}" for i in range(depth)]))

    def denied(path):
        raise PermissionError(13, "denied")

    wrapper = judge_boot._ancestor_forgiving(denied, start)
    probe = start
    for _ in range(up):
        probe = os.path.dirname(probe)
    if up == 0:
        with pytest.raises(PermissionError):
            wrapper(Path(probe))
    else:
        assert wrapper(Path(probe)) == Path(probe)
    child = os.path.join(start, "child")
    with pytest.raises(PermissionError):
        wrapper(Path(child))
