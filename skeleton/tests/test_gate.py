"""Tests for SeededPytestGate using real git worktrees and real pytest suites."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

from _gitutil import make_repo, remove_tree
from redrabbit.gate import SeededPytestGate, SeedWarning, _import_roots, verdict_for
from redrabbit.worktree import WorktreeManager


@pytest.fixture
def suite():
    """Factory: build a repo holding ``files`` and return a worktree path for it."""
    repos: list[Path] = []
    managers: list[tuple[WorktreeManager, Path]] = []

    def build(files: dict[str, str]) -> Path:
        repo, sha = make_repo({k: textwrap.dedent(v) for k, v in files.items()})
        repos.append(repo)
        mgr = WorktreeManager()
        path = mgr.create(repo, sha, None)
        managers.append((mgr, path))
        return path

    yield build
    for mgr, path in managers:
        mgr.remove(path)
    for repo in repos:
        remove_tree(repo)


def run(worktree: Path, arm: str = "examples", seed: int = 0):
    return SeededPytestGate().run(worktree, arm, seed, timeout=120)


def test_passing_suite_escapes(suite):
    wt = suite({"test_ok.py": "def test_ok():\n    assert True\n"})
    answer = run(wt)
    assert answer.verdict == "ESCAPED"
    assert answer.exit_code == 0
    assert answer.arm == "examples"
    assert answer.seed == 0


def test_failing_suite_is_caught(suite):
    wt = suite({"test_bad.py": "def test_bad():\n    assert False\n"})
    answer = run(wt)
    assert answer.verdict == "CAUGHT"
    assert answer.exit_code == 1


def test_empty_test_file_did_not_run(suite):
    wt = suite({"test_empty.py": "# nothing here\n"})
    answer = run(wt)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.tests_executed == 0


def test_collection_error_did_not_run(suite):
    wt = suite({"test_syntax.py": "def test_x(:\n    pass\n"})
    answer = run(wt)
    assert answer.exit_code == 2
    assert answer.verdict == "DID_NOT_RUN"


def test_marker_filter_selecting_nothing_did_not_run(suite):
    wt = suite(
        {
            "test_h.py": """
            import pytest

            @pytest.mark.hypothesis
            def test_marked():
                assert True
            """
        }
    )
    answer = run(wt, arm="examples")
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.tests_selected == 0
    assert answer.exit_code == 5


def test_all_skipped_suite_did_not_run(suite):
    wt = suite(
        {
            "test_skip.py": """
            import pytest

            @pytest.mark.skip(reason="no")
            def test_a():
                assert True

            @pytest.mark.skip(reason="no")
            def test_b():
                assert False
            """
        }
    )
    answer = run(wt)
    assert answer.exit_code == 0
    assert answer.tests_selected == 2
    assert answer.tests_executed == 0
    assert answer.verdict == "DID_NOT_RUN"


def test_caught_answer_lists_failing_test_id(suite):
    wt = suite(
        {
            "test_mix.py": """
            def test_fine():
                assert True

            def test_broken():
                assert 1 == 2
            """
        }
    )
    answer = run(wt)
    assert answer.verdict == "CAUGHT"
    assert answer.failing_test_ids
    assert answer.failing_test_ids == ["test_mix.py::test_broken"]


def test_commands_hold_collect_then_run(suite):
    wt = suite({"test_ok.py": "def test_ok():\n    pass\n"})
    answer = run(wt, seed=7)
    assert len(answer.commands) == 2
    collect, full = answer.commands
    assert "--collect-only" in collect
    assert "--collect-only" not in full
    for cmd in answer.commands:
        assert cmd[:3] == [sys.executable, "-m", "pytest"]
        assert "--hypothesis-seed=7" in cmd


def test_counts_selected_and_executed(suite):
    wt = suite(
        {
            "test_counts.py": """
            import pytest

            def test_pass():
                pass

            def test_fail():
                assert False

            @pytest.mark.skip(reason="x")
            def test_skipped():
                pass
            """
        }
    )
    answer = run(wt)
    assert answer.tests_selected == 3
    assert answer.tests_executed == 2


def test_all_skipped_never_escapes(suite):
    wt = suite(
        {
            "test_skip.py": """
            import pytest

            pytestmark = pytest.mark.skip(reason="all")

            def test_a():
                pass
            """
        }
    )
    answer = run(wt)
    assert answer.tests_executed == 0
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.verdict != "ESCAPED"


def test_duration_is_positive_float(suite):
    wt = suite({"test_ok.py": "def test_ok():\n    pass\n"})
    answer = run(wt)
    assert isinstance(answer.duration_seconds, float)
    assert answer.duration_seconds > 0


def test_timeout_did_not_run(suite):
    wt = suite({"test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(30)\n"})
    answer = SeededPytestGate().run(wt, "examples", 0, timeout=3)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.exit_code is None


def test_explicit_seed_warns(suite):
    wt = suite(
        {
            "test_seeded.py": """
            from hypothesis import given, seed, strategies as st

            @seed(42)
            @given(st.integers())
            def test_h(x):
                pass
            """
        }
    )
    answer = run(wt, arm="full")
    assert SeedWarning("test_seeded.py::test_h", "explicit seed") in answer.warnings


def test_derandomize_warns(suite):
    wt = suite(
        {
            "test_derand.py": """
            from hypothesis import given, settings, strategies as st

            @settings(derandomize=True)
            @given(st.integers())
            def test_h(x):
                pass
            """
        }
    )
    answer = run(wt, arm="full")
    assert [w.reason for w in answer.warnings] == ["derandomize"]
    assert answer.warnings[0].test_id == "test_derand.py::test_h"


@pytest.mark.parametrize("call", ["register_profile", "load_profile"])
def test_conftest_settings_profile_warns(suite, call):
    args = '"ci", max_examples=5' if call == "register_profile" else '"default"'
    wt = suite(
        {
            "conftest.py": f"from hypothesis import settings\n\nsettings.{call}({args})\n",
            "test_ok.py": "def test_ok():\n    pass\n",
        }
    )
    answer = run(wt)
    assert SeedWarning("conftest.py", "settings profile") in answer.warnings


def test_profile_calls_outside_conftest_do_not_warn(suite):
    wt = suite(
        {
            "test_ok.py": """
            from hypothesis import settings

            def test_ok():
                assert settings is not None
            """
        }
    )
    assert run(wt).warnings == []


def test_arm_examples_excludes_hypothesis_tests_and_full_includes_them(suite):
    wt = suite(
        {
            "test_both.py": """
            from hypothesis import given, strategies as st

            def test_example():
                assert True

            @given(st.integers())
            def test_property(x):
                assert isinstance(x, int)
            """
        }
    )
    examples = run(wt, arm="examples")
    full = run(wt, arm="full")
    assert examples.tests_executed == 1
    assert full.tests_executed == 2
    assert examples.tests_executed != full.tests_executed


def test_gate_imports_package_from_worktree_subfolder_not_shadow_copy(
    suite, tmp_path, monkeypatch
):
    """The package lives in a subfolder (like skeleton/redrabbit) and a shadow copy
    of it is importable through a .pth file, as the venv does for the original
    checkout. The mutant must win."""
    shadow_pkg = tmp_path / "shadow" / "shadowpkg"
    shadow_pkg.mkdir(parents=True)
    (shadow_pkg / "__init__.py").write_text("VALUE = 'shadow'\n", encoding="utf-8")
    site_dir = tmp_path / "site"
    site_dir.mkdir()
    (site_dir / "shadow.pth").write_text(str(tmp_path / "shadow") + "\n", encoding="utf-8")
    # A child interpreter only processes .pth files in site directories, so a
    # sitecustomize on PYTHONPATH registers ours (this puts it at the END of sys.path).
    hook_dir = tmp_path / "hook"
    hook_dir.mkdir()
    (hook_dir / "sitecustomize.py").write_text(
        f"import site\nsite.addsitedir({str(site_dir)!r})\n", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(hook_dir))

    wt = suite(
        {
            "proj/pyproject.toml": "[project]\nname = 'shadowpkg'\nversion = '0'\n",
            "proj/shadowpkg/__init__.py": "VALUE = 'worktree'\n",
            "proj/tests/test_where.py": """
            from pathlib import Path

            import shadowpkg

            def test_imported_from_worktree():
                assert shadowpkg.VALUE == 'worktree'
                here = Path(shadowpkg.__file__).resolve()
                assert Path(r'''WORKTREE''').resolve() in here.parents
            """,
        }
    )
    # The expected location is only known once the worktree exists.
    test_file = wt / "proj" / "tests" / "test_where.py"
    with open(test_file, encoding="utf-8") as fh:
        source = fh.read()
    with open(test_file, "w", encoding="utf-8") as fh:
        fh.write(source.replace("WORKTREE", str(wt)))
    answer = run(wt)
    assert answer.verdict == "ESCAPED", answer


def test_import_roots_lists_every_project_dir_root_first(tmp_path):
    (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / "b" / "deep").mkdir(parents=True)
    (tmp_path / "b" / "deep" / "setup.py").write_text("", encoding="utf-8")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "pyproject.toml").write_text("", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "pyproject.toml").write_text("", encoding="utf-8")
    assert _import_roots(tmp_path) == [tmp_path, tmp_path / "a", tmp_path / "b" / "deep"]


def test_import_roots_falls_back_to_worktree(tmp_path):
    assert _import_roots(tmp_path) == [tmp_path]


def test_gate_prepends_import_roots_before_existing_pythonpath(suite, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "existing-entry")
    wt = suite(
        {
            "proj/pyproject.toml": "[project]\nname = 'p'\nversion = '0'\n",
            "proj/test_env.py": """
            import os

            def test_env():
                entries = os.environ["PYTHONPATH"].split(os.pathsep)
                assert entries[-1] == "existing-entry"
                assert entries[0].endswith("proj")
            """,
        }
    )
    assert run(wt).verdict == "ESCAPED"


@pytest.mark.parametrize("arm", ["example", "FULL", "", "all", None])
def test_unknown_arm_is_rejected(tmp_path, arm):
    with pytest.raises(ValueError, match="arm"):
        SeededPytestGate().run(tmp_path, arm, 0)  # type: ignore[arg-type]

@pytest.mark.parametrize(
    "exit_code, executed, expected",
    [
        (0, 3, "ESCAPED"),
        (1, 3, "CAUGHT"),
        (0, 0, "DID_NOT_RUN"),
        (1, 0, "DID_NOT_RUN"),
        (2, 5, "DID_NOT_RUN"),
        (5, 0, "DID_NOT_RUN"),
        (None, 0, "DID_NOT_RUN"),
    ],
)
def test_verdict_mapping(exit_code, executed, expected):
    assert verdict_for(exit_code, executed) == expected
