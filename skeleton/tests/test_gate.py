"""Tests for SeededPytestGate using real git worktrees and real pytest suites."""

from __future__ import annotations

import json
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

from _gitutil import make_repo, remove_tree
from redrabbit.gate import _GATE_BOOT, SeededPytestGate, SeedWarning, _import_roots, verdict_for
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
        path = mgr.create(repo, sha)
        managers.append((mgr, path))
        return path

    yield build
    for mgr, path in managers:
        mgr.remove(path)
    for repo in repos:
        remove_tree(repo)


def run(worktree: Path, arm: str = "examples", seed: int = 0):
    return SeededPytestGate().run(worktree, arm, seed, timeout=120)


def judge_text(ids, plugin="x"):
    """The text of a judge record that lists ``ids`` as the selected items (H14)."""
    rows = [{"event": "start", "plugin": plugin, "pytest": "9", "args": []}]
    for pos, node_id in enumerate(ids):
        rows.append({"event": "item", "nodeid": node_id, "file": node_id.split("::")[0], "line": 1,
                     "location_agrees": True, "given": False, "pos": pos})
    rows.append({"event": "collected", "count": len(ids)})
    return "".join(json.dumps(r) + "\n" for r in rows)


class JudgeIsolation:
    """A test double that runs the real bootstrapper and judge plugin, through the pure helpers of
    isolation.py (what task 1.9's ``wrap_command`` and ``adjust_env`` call), with no sandbox."""

    def __init__(self, base: Path):
        from redrabbit.hardener import judge_boot, judge_plugin

        self.scratch = base / "scratch"
        self.private = base / "private"
        self.judge = base / "judge"
        for folder in (self.scratch, self.private, self.judge):
            folder.mkdir()
        shutil.copyfile(judge_plugin.__file__, self.judge / "rr_judge_plugin.py")
        shutil.copyfile(judge_boot.__file__, self.judge / "rr_judge_boot.py")

    def adjust_env(self, env):
        from redrabbit.hardener.isolation import judge_env

        return judge_env(env, self.judge)

    def wrap_command(self, cmd, phase):
        from redrabbit.hardener.isolation import judge_command

        return judge_command(cmd, phase, self.scratch, self.judge)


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
        # the unisolated launcher stands in for ``-m pytest`` (fix round 1b of the port, probe 17)
        assert cmd[:3] == [sys.executable, "-P", str(_GATE_BOOT)]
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


@pytest.mark.parametrize(
    "collected, classname, name",
    [
        (["a.b/test_x.py::test_bad", "a/b/test_x.py::test_bad"], "a.b.test_x", "test_bad"),
        (["pkg/test_x.py::test_bad", "test_x.py::test_bad"], "pkg.test_x", "test_bad"),
    ],
)
def test_junit_collisions_do_not_attribute_to_one_collected_test(tmp_path, collected, classname, name):
    junit = tmp_path / "result.xml"
    junit.write_text(
        f'<testsuite><testcase classname="{classname}" name="{name}"><failure/></testcase></testsuite>',
        encoding="utf-8",
    )
    raw = f"{classname}.{name}"
    assert SeededPytestGate._read_junit_evidence(junit, collected) == (1, [raw], [raw])


def test_isolation_wraps_both_commands_and_retains_raw_selection(tmp_path, monkeypatch):
    import subprocess

    class Isolation:
        scratch = tmp_path / "scratch"
        private = tmp_path / "private"
        judge = tmp_path / "judge"

        def adjust_env(self, env):
            env["ISOLATED_TEST"] = "yes"
            return env

        def wrap_command(self, cmd, phase):
            return [phase, *cmd]

    isolation = Isolation()
    isolation.scratch.mkdir()
    isolation.private.mkdir()
    selected = ["pkg/test_x.py::test_bad", "test_x.py::test_bad"]

    def invoke(cmd, cwd, env, timeout):
        assert env["ISOLATED_TEST"] == "yes"
        if cmd[0] == "collect":
            (isolation.scratch / "judge-0.jsonl").write_text(judge_text(selected), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, "\n".join(selected), "")
        assert cmd[0] == "run"
        junit = Path(next(x.split("=", 1)[1] for x in cmd if x.startswith("--junitxml=")))
        assert junit.parent == isolation.scratch
        junit.write_text('<testsuite><testcase classname="pkg.test_x" name="test_bad"><failure/></testcase></testsuite>', encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate(isolation).run(tmp_path, "full", 0)
    assert answer.detail["selected_test_ids"] == selected
    assert answer.detail["executed_test_ids"] == ["pkg.test_x.test_bad"]
    assert answer.failing_test_ids == ["pkg.test_x.test_bad"]
    assert [cmd[0] for cmd in answer.commands] == ["collect", "run"]
    assert answer.detail["judge"] == [judge_text(selected), ""]
    assert answer.detail["collect_exit_code"] == 0


def test_isolation_ignores_the_ini_addopts_of_the_tree(suite, tmp_path):
    # ``-o addopts=`` (fix round 1, BLOCKER-3): the tree's ini cannot add options to a judged run, so
    # its ``--junit-prefix`` never renames the junit ids and its import mode is pytest's default.
    wt = suite({
        "pytest.ini": "[pytest]\naddopts = --import-mode=importlib --junit-prefix=pkg\n",
        "test_x.py": "def test_bad():\n    assert False\n",
    })
    answer = SeededPytestGate(JudgeIsolation(tmp_path)).run(wt, "full", 0, timeout=120)
    assert answer.verdict == "CAUGHT", answer
    assert answer.detail["selected_test_ids"] == ["test_x.py::test_bad"]
    assert answer.detail["executed_test_ids"] == ["test_x.py::test_bad"]
    assert answer.failing_test_ids == ["test_x.py::test_bad"]  # one collected item: named by its node id
    collide = suite({
        "pytest.ini": "[pytest]\naddopts = --import-mode=importlib\n",
        "test_x.py": "def test_bad():\n    assert False\n",
        "pkg/test_x.py": "def test_bad():\n    pass\n",
    })
    base = tmp_path / "second"
    base.mkdir()
    answer = SeededPytestGate(JudgeIsolation(base)).run(collide, "full", 0, timeout=120)
    # two test_x.py modules under the default import mode: a collect error, never a judged run
    assert answer.verdict == "DID_NOT_RUN" and answer.detail["collect_exit_code"] == 2, answer
    assert "collect phase" in answer.reason


def test_nonisolated_detail_has_only_existing_keys(suite):
    answer = run(suite({"test_ok.py": "def test_ok():\n    pass\n"}))
    assert set(answer.detail) == {
        "seed", "arm", "tests_selected", "tests_executed", "failing_test_ids", "warnings"
    }


def test_nonisolated_collision_preserves_legacy_failing_id(tmp_path, monkeypatch):
    import subprocess

    selected = ["a.b/test_x.py::test_bad", "a/b/test_x.py::test_bad"]

    def invoke(cmd, cwd, env, timeout):
        if "--collect-only" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "\n".join(selected), "")
        junit = Path(next(x.split("=", 1)[1] for x in cmd if x.startswith("--junitxml=")))
        junit.write_text('<testsuite><testcase classname="a.b.test_x" name="test_bad"><failure/></testcase></testsuite>', encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate().run(tmp_path, "full", 0)
    assert answer.failing_test_ids == [selected[-1]]
    assert "executed_test_ids" not in answer.detail
    assert "selected_test_ids" not in answer.detail


def test_isolation_adjust_env_failure_cleans_up(tmp_path):
    class Isolation:
        scratch = tmp_path
        private = tmp_path

        def adjust_env(self, env):
            raise RuntimeError("environment refused")

        def wrap_command(self, cmd, phase):
            pytest.fail("no command should run")

    answer = SeededPytestGate(Isolation()).run(tmp_path, "full", 0)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "proof isolation compromised: environment refused"
    assert list(tmp_path.iterdir()) == []


def test_isolation_private_scratch_failure_cleans_junit(tmp_path, monkeypatch):
    import redrabbit.gate as gate

    class Isolation:
        scratch = tmp_path
        private = tmp_path

        def adjust_env(self, env):
            pytest.fail("environment should not be adjusted")

        def wrap_command(self, cmd, phase):
            pytest.fail("no command should run")

    def fail_scratch(*args, **kwargs):
        raise OSError("scratch refused")

    monkeypatch.setattr(gate.tempfile, "mkdtemp", fail_scratch)
    answer = SeededPytestGate(Isolation()).run(tmp_path, "full", 0)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "proof isolation compromised: scratch refused"
    assert list(tmp_path.iterdir()) == []


def test_isolation_junit_creation_failure_is_did_not_run(tmp_path, monkeypatch):
    import redrabbit.gate as gate

    class Isolation:
        scratch = tmp_path
        private = tmp_path

        def adjust_env(self, env):
            pytest.fail("environment should not be adjusted")

        def wrap_command(self, cmd, phase):
            pytest.fail("no command should run")

    def fail_junit(*args, **kwargs):
        raise OSError("junit refused")

    monkeypatch.setattr(gate.tempfile, "mkstemp", fail_junit)
    answer = SeededPytestGate(Isolation()).run(tmp_path, "full", 0)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "proof isolation compromised: junit refused"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("phase", ["collect", "run"])
def test_isolation_wrap_refusal_is_did_not_run(tmp_path, monkeypatch, phase):
    import subprocess

    class Isolation:
        scratch = tmp_path
        private = tmp_path
        judge = tmp_path

        def adjust_env(self, env):
            return env

        def wrap_command(self, cmd, current):
            if current == phase:
                raise RuntimeError("refused")
            return cmd

    def invoke(cmd, cwd, env, timeout):
        (tmp_path / "judge-0.jsonl").write_text(judge_text(["test_x.py::test_x"]), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "test_x.py::test_x\n", "")

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate(Isolation()).run(tmp_path, "full", 0)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "proof isolation compromised: refused"


def test_node_ids_and_collect_need_an_isolation(tmp_path):
    gate = SeededPytestGate()
    with pytest.raises(ValueError):
        gate.run(tmp_path, "full", 0, node_ids=("test_x.py::test_x",))
    with pytest.raises(ValueError):
        gate.collect(tmp_path, "full", 0)


def test_collection_output_that_differs_from_the_judge_record_is_did_not_run(tmp_path, monkeypatch):
    import subprocess

    class Isolation:
        scratch = tmp_path / "scratch"
        private = tmp_path / "private"
        judge = tmp_path / "judge"

        def adjust_env(self, env):
            return env

        def wrap_command(self, cmd, phase):
            return cmd

    Isolation.scratch.mkdir()
    Isolation.private.mkdir()
    calls = []

    def invoke(cmd, cwd, env, timeout):
        calls.append(cmd)
        (Isolation.scratch / "judge-0.jsonl").write_text(judge_text(["test_x.py::test_a"]), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "test_x.py::test_a\ntest_x.py::test_b\n", "")

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate(Isolation()).run(tmp_path, "full", 0)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "collection output differs from the judge record"
    assert len(calls) == 1  # the run phase never started


def test_collect_runs_only_the_collect_command_with_the_judge_plugin(suite, tmp_path):
    marker = tmp_path / "body-ran"
    wt = suite({"test_x.py": f"def test_x():\n    open({str(marker)!r}, 'w').close()\n"})
    iso = JudgeIsolation(tmp_path)
    answer = SeededPytestGate(iso).collect(wt, "full", 0, timeout=120)
    assert answer.verdict == "DID_NOT_RUN"
    assert answer.reason == "collect only"
    assert answer.exit_code == 0
    assert len(answer.commands) == 1 and "--collect-only" in answer.commands[0]
    assert answer.detail["selected_test_ids"] == ["test_x.py::test_x"]
    record = [json.loads(line) for line in answer.detail["judge"][0].splitlines()]
    assert [r["event"] for r in record] == ["start", "item", "collected", "end"]
    assert answer.detail["judge"][1] == ""
    assert not marker.exists()  # no test body ran


def test_node_ids_target_one_item_and_the_judge_records_its_start(suite, tmp_path):
    wt = suite({"test_x.py": "def test_a():\n    pass\n\ndef test_b():\n    pass\n"})
    iso = JudgeIsolation(tmp_path)
    answer = SeededPytestGate(iso).run(wt, "full", 0, timeout=120, node_ids=("test_x.py::test_b",))
    assert answer.verdict == "ESCAPED", answer
    assert answer.detail["selected_test_ids"] == ["test_x.py::test_b"]
    assert answer.detail["executed_test_ids"] == ["test_x.py::test_b"]
    run_record = [json.loads(line) for line in answer.detail["judge"][1].splitlines()]
    assert [r["nodeid"] for r in run_record if r["event"] == "started"] == ["test_x.py::test_b"]


def test_m1_the_isolated_gate_loads_the_worktree_copy_and_never_the_inherited_pythonpath(suite, tmp_path, monkeypatch):
    import os

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "mod.py").write_text("VALUE = 'outside copy'\n", encoding="utf-8")
    wt = suite({
        "proj/pyproject.toml": "[project]\nname = 'proj'\nversion = '0'\n",
        "proj/mod.py": "VALUE = 'worktree copy'\n",
        "proj/tests/test_which.py": "import mod\n\n\ndef test_which():\n    assert mod.VALUE == 'worktree copy', mod.__file__\n",
    })
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(outside), os.environ.get("PYTHONPATH", "")]))
    plain = SeededPytestGate().run(wt, "full", 0, timeout=120)
    assert plain.verdict == "ESCAPED", plain
    base = tmp_path / "iso"
    base.mkdir()
    isolated = SeededPytestGate(JudgeIsolation(base)).run(wt, "full", 0, timeout=120)
    assert isolated.verdict == "ESCAPED", isolated  # the patched tree is what loads, as without isolation


def test_m1_only_the_judge_folder_comes_before_the_import_roots(tmp_path, monkeypatch):
    import os

    outside = str(tmp_path / "outside")
    monkeypatch.setenv("PYTHONPATH", outside)

    class Isolation:
        scratch = tmp_path / "scratch"
        private = tmp_path / "private"
        judge = tmp_path / "judge"

        def adjust_env(self, env):
            from redrabbit.hardener.isolation import judge_env

            return judge_env(env, self.judge)

        def wrap_command(self, cmd, phase):
            return cmd

    for folder in (Isolation.scratch, Isolation.private, tmp_path / "wt"):
        folder.mkdir()
    seen = []

    def invoke(cmd, cwd, env, timeout):
        seen.append(env["PYTHONPATH"].split(os.pathsep))
        return None  # the collect process timed out; only the environment matters here

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    SeededPytestGate(Isolation()).run(tmp_path / "wt", "full", 0)
    # the inherited PYTHONPATH is dropped (fix round 1, BLOCKER-3): the judge folder, then the roots
    assert seen == [[str(Isolation.judge), str((tmp_path / "wt").resolve())]] and outside not in seen[0]

    class NoJudge(Isolation):
        judge = property(lambda self: (_ for _ in ()).throw(AttributeError("no judge folder")))

    answer = SeededPytestGate(NoJudge()).run(tmp_path / "wt", "full", 0)
    assert answer.verdict == "DID_NOT_RUN" and answer.reason == "proof isolation compromised: no judge folder"


REORDER = "def pytest_collection_modifyitems(items):\n    items.reverse()\n"
ADD_ITEM = (
    "import pytest\n\n\ndef pytest_collection_modifyitems(items):\n    first = items[0]\n"
    "    items.append(pytest.Function.from_parent(first.parent, name='test_a_again', callobj=first.obj))\n"
)


@pytest.mark.parametrize("conftest,order", [
    (REORDER, ["test_x.py::test_b", "test_x.py::test_a"]),
    (ADD_ITEM, ["test_x.py::test_a", "test_x.py::test_b", "test_x.py::test_a_again"]),
])
def test_m4_a_base_conftest_that_reorders_or_adds_items_keeps_the_judge_and_the_q_lines_equal(
        suite, tmp_path, conftest, order):
    from redrabbit.hardener.collection import parse_judge_record

    wt = suite({"conftest.py": conftest, "test_x.py": "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n"})
    answer = SeededPytestGate(JudgeIsolation(tmp_path)).collect(wt, "full", 0, timeout=120)
    assert answer.reason == "collect only", answer
    assert answer.detail["selected_test_ids"] == order
    record = parse_judge_record(answer.detail["judge"][0], str(tmp_path / "judge" / "rr_judge_plugin.py"),
                                answer.exit_code)
    assert record.complete and sorted(i.node_id for i in record.items) == sorted(order)


def _records(answer, tmp_path):
    from redrabbit.hardener.collection import parse_judge_record

    plugin = str(tmp_path / "judge" / "rr_judge_plugin.py")
    codes = (answer.detail["collect_exit_code"], answer.exit_code)
    return [parse_judge_record(answer.detail["judge"][n], plugin, codes[n]) for n in range(2)]


def test_a_one_id_run_carries_the_one_flag_and_its_exit_status_is_the_answer_and_no_key_exists(suite, tmp_path):
    from redrabbit.hardener.collection import JudgeItem, Seal, per_id_answer

    wt = suite({"test_x.py": "def test_a():\n    pass\n\ndef test_b():\n    pass\n"})
    iso = JudgeIsolation(tmp_path)
    answer = SeededPytestGate(iso).run(wt, "full", 0, timeout=120, node_ids=("test_x.py::test_b",))
    assert answer.verdict == "ESCAPED", answer
    assert "judge_keys" not in answer.detail  # H14: no key beside a record (28 Nov review, finding 4)
    assert list(iso.scratch.glob("*.key")) == []
    assert "--rr-judge-one" in answer.commands[1] and "--rr-judge-one" not in answer.commands[0]
    collect, run_record = _records(answer, tmp_path)
    assert collect.complete and run_record.complete and run_record.outcomes == (("test_x.py::test_b", "passed"),)
    seal = Seal((JudgeItem("test_x.py::test_b", "test_x.py", 4, False, True, True),))
    assert per_id_answer("test_x.py::test_b", seal, collect, run_record) == ("executed", "")


def test_a_run_of_several_ids_or_of_the_whole_tree_carries_no_one_flag(suite, tmp_path):
    wt = suite({"test_x.py": "def test_a():\n    pass\n\ndef test_b():\n    pass\n"})
    iso = JudgeIsolation(tmp_path)
    two = SeededPytestGate(iso).run(wt, "full", 0, timeout=120, node_ids=("test_x.py::test_a", "test_x.py::test_b"))
    assert "--rr-judge-one" not in two.commands[1]
    (tmp_path / "w").mkdir()
    whole = SeededPytestGate(JudgeIsolation(tmp_path / "w")).run(wt, "full", 0, timeout=120)
    assert "--rr-judge-one" not in whole.commands[1] and whole.verdict == "ESCAPED"


def test_a_one_id_run_that_skips_exits_97_and_reads_not_executed(suite, tmp_path):
    from redrabbit.hardener.collection import JudgeItem, Seal, per_id_answer

    wt = suite({"test_x.py": "import pytest\n\n\ndef test_b():\n    pytest.skip('x')\n"})
    answer = SeededPytestGate(JudgeIsolation(tmp_path)).run(wt, "full", 0, timeout=120,
                                                            node_ids=("test_x.py::test_b",))
    assert answer.exit_code == 97 and answer.verdict == "DID_NOT_RUN"
    collect, run_record = _records(answer, tmp_path)
    seal = Seal((JudgeItem("test_x.py::test_b", "test_x.py", 4, False, True, True),))
    assert per_id_answer("test_x.py::test_b", seal, collect, run_record)[0] == "not executed"


BODY_FORGE = """\
import os
import sys


def test_b():
    junit = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--junitxml='))
    with open(junit, 'w') as fh:
        fh.write('<testsuite><testcase classname="test_x" name="test_b"/></testsuite>')
    os._exit(0)
    assert False
"""


def test_a_body_that_forges_the_junit_file_and_exits_early_never_reads_executed(suite, tmp_path):
    # The gate-level form of the round-1 reviewer's proof, with the Attempt_Check bypassed: exit 0
    # and a junit file that names the test, but no outcome line and no end line from the plugin.
    from redrabbit.hardener.collection import JudgeItem, Seal, per_id_answer

    wt = suite({"test_x.py": BODY_FORGE})
    answer = SeededPytestGate(JudgeIsolation(tmp_path)).run(wt, "full", 0, timeout=120,
                                                            node_ids=("test_x.py::test_b",))
    assert answer.exit_code == 0 and answer.tests_executed == 1, (answer.reason, answer.stdout_excerpt,
                                                                  answer.stderr_excerpt)  # the forge reached the status and junit
    collect, run_record = _records(answer, tmp_path)
    assert collect.complete and run_record.complete and run_record.outcomes == () and run_record.ended == ()
    seal = Seal((JudgeItem("test_x.py::test_b", "test_x.py", 5, False, True, True),))
    assert per_id_answer("test_x.py::test_b", seal, collect, run_record)[0] == "no evidence"


# --- the src-layout import check inside an isolated (H14) run ------------------------------

SRC_TREE = {
    "pyproject.toml": "[project]\nname = 'src-pkg'\nversion = '0'\n",
    "src/src_pkg/__init__.py": "def add(a, b):\n    return a + b\n",
    "tests/test_add.py": "import src_pkg\n\n\ndef test_add():\n    assert src_pkg.add(1, 2) == 3\n",
}


def _import_check_plugins(cmd):
    """The import checks a command names to the bootstrapper, and any ``-p`` that names one."""
    from redrabbit import importcheck

    named = [w.split("=", 1)[1] for w in cmd if w.startswith("--rr-import-check=")]
    by_p = [cmd[i + 1] for i in range(len(cmd) - 1)
            if cmd[i] == "-p" and cmd[i + 1].startswith(importcheck.PLUGIN_PREFIX)]
    return named, by_p


def test_an_isolated_run_loads_the_import_check_by_path_and_accepts_a_worktree_import(suite, tmp_path, monkeypatch):
    import os

    wt = suite(SRC_TREE)
    (tmp_path / "shared").mkdir()
    iso = JudgeIsolation(tmp_path / "shared")
    seen = []
    real = SeededPytestGate._invoke

    def invoke(cmd, cwd, env, timeout):
        seen.append(dict(env))
        return real(cmd, cwd, env, timeout)

    monkeypatch.setattr(SeededPytestGate, "_invoke", staticmethod(invoke))
    answer = SeededPytestGate(iso).run(wt, "full", 0, timeout=120)
    # ESCAPED proves that the plugin loaded in both children and reported: a judged run whose
    # import check wrote no report is refused ("the import check did not report").
    assert answer.verdict == "ESCAPED", answer
    # Each phase names its own import check to the bootstrapper, which loads it by absolute path
    # before the tree is on sys.path (fix round 1 of the port, BLOCKER-1 and BLOCKER-3); no -p.
    (collect_plugin,), no_p = _import_check_plugins(answer.commands[0])
    (run_plugin,), no_p_run = _import_check_plugins(answer.commands[1])
    assert no_p == no_p_run == [] and collect_plugin != run_plugin
    plugins = [collect_plugin, run_plugin]
    # no PYTEST_* variable but the autoload switch, and PYTHONPATH is still exactly the judge
    # folder, then the import roots (fix round 1, BLOCKER-3)
    roots = [str(p) for p in _import_roots(wt.resolve())]
    assert len(seen) == 2
    for env in seen:
        assert [k for k in env if k.upper().startswith("PYTEST_")] == ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"]
        assert env["PYTHONPATH"].split(os.pathsep) == [str(iso.judge), *roots]
    # the plugins, their settings and their reports do not outlive the run
    assert [p for name in plugins for p in iso.judge.glob(name + ".*")] == []
    assert list(iso.scratch.glob("report-*.json")) == []
    monkeypatch.undo()
    # a fresh isolation: the judge record is created with mode "x", one per run
    (tmp_path / "one").mkdir()
    one = SeededPytestGate(JudgeIsolation(tmp_path / "one")).run(wt, "full", 0, timeout=120, node_ids=("tests/test_add.py::test_add",))
    assert one.verdict == "ESCAPED" and one.exit_code == 0, one


SHADOW_CONFTEST = (
    "import sys\n"
    "import pytest\n"
    "\n"
    "@pytest.fixture(scope='session', autouse=True)\n"
    "def _shadow():\n"
    "    sys.path.insert(0, {shadow!r})\n"
    "    yield\n"
)


@pytest.mark.parametrize("node_ids", [(), ("tests/test_add.py::test_add",)], ids=["shared", "one-id"])
def test_an_isolated_run_still_refuses_an_import_from_outside_the_worktree(suite, tmp_path, node_ids):
    from redrabbit.hardener import collection as C
    from redrabbit.hardener.gateruns import PerIdRun
    from redrabbit.hardener.proofs import _answer

    shadow = tmp_path / "shadow"
    (shadow / "src_pkg").mkdir(parents=True)
    (shadow / "src_pkg" / "__init__.py").write_text("def add(a, b):\n    return 3\n", encoding="utf-8")
    files = dict(SRC_TREE)
    files["conftest.py"] = SHADOW_CONFTEST.format(shadow=str(shadow))
    files["tests/test_add.py"] = "def test_add():\n    import src_pkg\n    assert src_pkg.add(1, 2) == 3\n"
    wt = suite(files)
    base = tmp_path / "iso"
    base.mkdir()
    answer = SeededPytestGate(JudgeIsolation(base)).run(wt, "full", 0, timeout=120, node_ids=node_ids)
    assert answer.verdict == "DID_NOT_RUN", answer
    assert "'src_pkg'" in answer.reason and "outside the worktree" in answer.reason, answer.reason
    # the check only vetoes: the exit status and the judge records stay as the child gave them
    assert answer.exit_code == 0 and answer.detail["judge"][1]
    if node_ids:
        from test_harden_review_fixes import record

        node = node_ids[0]
        plugin = str(base / "judge" / "rr_judge_plugin.py")
        collect = C.parse_judge_record(answer.detail["judge"][0], plugin, answer.detail["collect_exit_code"])
        run = C.parse_judge_record(answer.detail["judge"][1], plugin, answer.exit_code)
        seal = C.Seal(tuple(i for i in collect.items if i.node_id == node))
        # the records alone say executed; the refused gate verdict makes the answer no evidence
        word, detail = C.per_id_answer(node, seal, collect, run)
        assert word == "executed", detail
        assert _answer(PerIdRun(node, "full", 0, word, detail, record(answer, collect, run)), seal)[0] == "no evidence"


def test_a_pytest_that_never_started_is_did_not_run_and_reads_no_output(suite, monkeypatch):
    # Requirement 19.8: target_exec False goes to the did-not-run path before any output or
    # exit status is read; the launcher's status and text are never the suite's.
    from redrabbit import gate as gate_mod
    from redrabbit.procguard import ContainedProcess

    wt = suite({"test_x.py": "def test_bad():\n    assert False\n"})
    monkeypatch.setattr(gate_mod, "run_contained", lambda cmd, *a, **k: ContainedProcess(
        list(cmd), 1, "test_x.py::test_bad\n", "bwrap: execvp python: No such file or directory\n",
        target_exec=False))
    answer = run(wt, "full")
    assert answer.verdict == "DID_NOT_RUN" and answer.exit_code is None, answer
    assert "could not start" in answer.reason and answer.failing_test_ids == []