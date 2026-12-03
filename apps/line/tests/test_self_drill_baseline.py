"""The self-drill baseline collects cleanly with the exhibit's parser test stored as data.

``apps/line/exhibit-self/setup-after/test_parser.py.after`` is data for the after-setup commit.
Its suffix keeps pytest from collecting a second module called ``test_parser`` beside
``skeleton/tests/test_parser.py``. These tests rebuild that layout on a temporary copy and check
that real tests in similarly named folders are still collected.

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
    ``skeleton/tests``, and the exhibit's ``setup-after`` folder with the test stored as data."""
    root = Path(tempfile.mkdtemp(prefix="rr-sdb-"))

    def build(parser_test: str = PASSING) -> Path:
        shutil.copyfile(EXHIBIT / "setup" / "pytest.ini", root / "pytest.ini")
        tests = root / "skeleton" / "tests"
        tests.mkdir(parents=True)
        (tests / "test_parser.py").write_text(parser_test, encoding="utf-8")
        after = root / "apps" / "line" / "exhibit-self" / "setup-after"
        after.mkdir(parents=True)
        shutil.copyfile(EXHIBIT / "setup-after" / "pytest.ini", after / "pytest.ini")
        (after / "test_parser.py.after").write_text(AFTER_STAND_IN, encoding="utf-8")
        return root

    yield build
    shutil.rmtree(root, ignore_errors=True)


def test_the_exhibit_folder_holds_test_data_with_a_noncollectable_suffix():
    assert (EXHIBIT / "setup-after" / "test_parser.py.after").is_file()
    assert not (EXHIBIT / "setup-after" / "test_parser.py").exists()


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
    """The gate still reports a collection error for duplicate test module names."""
    root = copy()
    other = root / "apps" / "other" / "tests"
    other.mkdir(parents=True)
    (other / "test_parser.py").write_text(AFTER_STAND_IN, encoding="utf-8")
    answer = SeededPytestGate().run(root, "full", 0, 120)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.exit_code == 2


@pytest.mark.parametrize("arm", ["examples", "full"])
def test_gate_collects_real_tests_under_exhibit_setup_paths(tmp_path, arm):
    (tmp_path / "test_root.py").write_text("def test_root():\n    assert True\n", encoding="utf-8")
    failing = [
        "apps/line/exhibit-x/setup-y/test_hidden.py",
        "apps/line/exhibit-x/deep/setupkit/test_deep.py",
        "apps/line/exhibit-x/tests/setup_test.py",
    ]
    for rel in failing:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_failure():\n    assert False\n", encoding="utf-8")
    answer = SeededPytestGate().run(tmp_path, arm, 0, 120)
    assert answer.verdict == "CAUGHT"
    assert answer.exit_code == 1
    assert answer.tests_selected == 4
    assert answer.tests_executed == 4
    assert set(answer.failing_test_ids) == {f"{rel}::test_failure" for rel in failing}


def test_the_after_setup_files_check_out_with_lf_on_every_platform():
    """TRAP 5: the after setup holds the same bytes as the before setup, so both are pinned to LF."""
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("needs a git checkout")
    for rel in (
        "apps/line/exhibit-self/setup/pytest.ini",
        "apps/line/exhibit-self/setup-after/pytest.ini",
        "apps/line/exhibit-self/setup-after/test_parser.py.after",
    ):
        done = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "check-attr", "text", "eol", "--", rel],
            cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=True,
        )
        assert any(line.endswith(": text: set") for line in done.stdout.splitlines()), (rel, done.stdout)
        assert any(line.endswith(": eol: lf") for line in done.stdout.splitlines()), (rel, done.stdout)
