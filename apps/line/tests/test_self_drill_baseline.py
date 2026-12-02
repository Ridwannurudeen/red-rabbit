"""The self-drill baseline collects cleanly although the exhibit keeps a second ``test_parser.py``.

``apps/line/exhibit-self/setup-after/test_parser.py`` is data for the after-setup commit, but its
name matches the gate's ``python_files`` pattern. When the drill is pointed at this repository
itself, the gate collects the whole worktree and pytest meets two modules called ``test_parser``
(``skeleton/tests`` and the exhibit folder): "import file mismatch", exit code 2, a red baseline and
twelve ``DID_NOT_RUN`` answers. These tests rebuild that layout on a temporary copy.

No test starts kiro-cli.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit.gate import SeededPytestGate

REPO = Path(__file__).resolve().parents[3]
EXHIBIT = REPO / "apps" / "line" / "exhibit-self"

PASSING = "def test_parser_example():\n    assert True\n"
FAILING = "def test_parser_example():\n    assert False\n"
AFTER_STAND_IN = "def test_parser_from_the_after_setup():\n    assert True\n"


@pytest.fixture
def copy():
    """Build a temporary copy of the layout: the exhibit's real ``pytest.ini``, a parser test under
    ``skeleton/tests``, and the exhibit's ``setup-after`` folder with a same-named test file."""
    root = Path(tempfile.mkdtemp(prefix="rr-sdb-"))

    def build(parser_test: str = PASSING) -> Path:
        shutil.copyfile(EXHIBIT / "setup" / "pytest.ini", root / "pytest.ini")
        tests = root / "skeleton" / "tests"
        tests.mkdir(parents=True)
        (tests / "test_parser.py").write_text(parser_test, encoding="utf-8")
        after = root / "apps" / "line" / "exhibit-self" / "setup-after"
        after.mkdir(parents=True)
        shutil.copyfile(EXHIBIT / "setup-after" / "pytest.ini", after / "pytest.ini")
        (after / "test_parser.py").write_text(AFTER_STAND_IN, encoding="utf-8")
        return root

    yield build
    shutil.rmtree(root, ignore_errors=True)


def test_the_exhibit_folder_really_holds_a_same_named_test_file():
    assert (EXHIBIT / "setup-after" / "test_parser.py").is_file()


def test_baseline_collects_cleanly_past_the_setup_after_folder(copy):
    answer = SeededPytestGate().run(copy(), "full", 0, 120)
    assert answer.reason == ""
    assert answer.exit_code == 0
    assert answer.verdict == "ESCAPED"  # a green baseline reads ESCAPED in the record
    assert answer.tests_executed == 1, "only skeleton/tests/test_parser.py runs"


def test_the_examples_arm_collects_cleanly_too(copy):
    answer = SeededPytestGate().run(copy(), "examples", 0, 120)
    assert answer.reason == ""
    assert answer.exit_code == 0
    assert answer.tests_executed == 1


def test_a_failing_parser_test_is_still_caught_beside_the_setup_folder(copy):
    answer = SeededPytestGate().run(copy(FAILING), "full", 0, 120)
    assert answer.verdict == "CAUGHT"
    assert answer.exit_code == 1
    assert answer.tests_executed == 1


def test_the_setup_folder_is_not_hidden_in_any_other_place(copy):
    """Only the exhibit setup folders are skipped: a same-named file elsewhere still collides."""
    root = copy()
    other = root / "apps" / "other" / "tests"
    other.mkdir(parents=True)
    (other / "test_parser.py").write_text(AFTER_STAND_IN, encoding="utf-8")
    answer = SeededPytestGate().run(root, "full", 0, 120)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.exit_code == 2


def test_the_after_setup_files_check_out_with_lf_on_every_platform():
    """TRAP 5: the after setup holds the same bytes as the before setup, so both are pinned to LF."""
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("needs a git checkout")
    for rel in (
        "apps/line/exhibit-self/setup/pytest.ini",
        "apps/line/exhibit-self/setup-after/pytest.ini",
        "apps/line/exhibit-self/setup-after/test_parser.py",
    ):
        done = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "check-attr", "text", "eol", "--", rel],
            cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=True,
        )
        assert any(line.endswith(": text: set") for line in done.stdout.splitlines()), (rel, done.stdout)
        assert any(line.endswith(": eol: lf") for line in done.stdout.splitlines()), (rel, done.stdout)
