"""Seeded pytest gate.

Runs a project's own pytest suite inside a worktree with a fixed Hypothesis
seed and turns the outcome into a ``GateAnswer``. The gate never raises for a
suite failure (only ``ValueError`` for an unknown arm); every outcome is encoded in the verdict. Baselines are owned by
``redrabbit.drill``, not by the gate.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from redrabbit import importcheck
from redrabbit.gateenv import build_gate_env, pin_cwd
from redrabbit.procguard import ContainError, run_contained
from redrabbit.gateapi import GateContext, did_not_run
from redrabbit.records import AnyRabbit, CodeRabbit, GateAnswer, SeedWarning, excerpt

__all__ = [
    "SeededPytestGate",
    "SeedWarning",
    "verdict_for",
    "PytestArmGate",
    "ExamplesGate",
    "FullSuiteGate",
    "PYTEST_GATES",
]

ARMS = ("examples", "full")

_NODE_ID = re.compile(r"^\S+\.py::\S.*$")


def verdict_for(exit_code: int | None, tests_executed: int) -> str:
    """Map a pytest exit code and executed-test count to a verdict.

    Exit codes 2, 3, 4, 5 and a timeout (``None``) never run the suite to
    completion. A suite that executed no tests (all skipped or deselected)
    proves nothing and is ``DID_NOT_RUN``.
    """
    if exit_code is None or tests_executed <= 0:
        return "DID_NOT_RUN"
    if exit_code == 0:
        return "ESCAPED"
    if exit_code == 1:
        return "CAUGHT"
    return "DID_NOT_RUN"


_SKIP_DIRS = importcheck.SKIP_DIRS


def _import_roots(worktree: Path) -> list[Path]:
    """Every directory inside the worktree that holds a pyproject.toml or setup.py.

    The worktree root comes first when it qualifies, then shallower directories
    before deeper ones. A worktree with none falls back to its own root. Each
    project directory is followed by its source roots (``src`` or the folders its
    configuration declares, see ``importcheck.source_roots``). A project folder under
    a test path is still kept on the roots so its package is importable, but its
    *declared* name is skipped by ``importcheck.candidate_names``, which only reads a
    distribution name from the worktree-root project. Only directories inside the
    worktree qualify, so the original checkout (which a ``.pth`` file in the venv may
    expose) can never shadow the mutated copy.
    """
    projects: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(worktree):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        if "pyproject.toml" in filenames or "setup.py" in filenames:
            projects.append(Path(dirpath))
    projects.sort(key=lambda p: (len(p.parts), str(p)))
    roots: list[Path] = []
    for project in projects or [worktree]:
        for root in [project, *importcheck.source_roots(project, worktree)]:
            if root not in roots:
                roots.append(root)
    return roots

def _normalise_node_id(node_id: str) -> str:
    """Rewrite a pytest node id in JUnit ``classname.name`` form."""
    head, *rest = node_id.split("::")
    if head.endswith(".py"):
        head = head[:-3]
    head = head.replace("\\", "/").replace("/", ".")
    return ".".join([head, *rest])


# ---------------------------------------------------------------------------
# Seed-pinning detection (source inspection)
# ---------------------------------------------------------------------------


def _is_seed_call(node: ast.Call) -> bool:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id == "seed"
    return isinstance(f, ast.Attribute) and f.attr == "seed" and (
        isinstance(f.value, ast.Name) and f.value.id == "hypothesis"
    )


def _is_derandomize_call(node: ast.Call) -> bool:
    return any(
        kw.arg == "derandomize"
        and isinstance(kw.value, ast.Constant)
        and kw.value.value is True
        for kw in node.keywords
    )


def _is_profile_call(node: ast.Call) -> bool:
    f = node.func
    return isinstance(f, ast.Attribute) and f.attr in ("register_profile", "load_profile")


def _call_reasons(node: ast.Call, conftest: bool) -> list[str]:
    reasons = []
    if _is_seed_call(node):
        reasons.append("explicit seed")
    if _is_derandomize_call(node):
        reasons.append("derandomize")
    if conftest and _is_profile_call(node):
        reasons.append("settings profile")
    return reasons


def scan_source(source: str, rel_path: str, conftest: bool = False) -> list[SeedWarning]:
    """Return seed warnings for one source file.

    A pinned decorator is attributed to the decorated function's node id;
    anything else is attributed to the file.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []

    found: list[SeedWarning] = []
    seen: set[tuple[str, str]] = set()
    claimed: set[int] = set()

    def add(test_id: str, reason: str) -> None:
        if (test_id, reason) not in seen:
            seen.add((test_id, reason))
            found.append(SeedWarning(test_id=test_id, reason=reason))

    def visit(body: list[ast.stmt], prefix: list[str]) -> None:
        for stmt in body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                test_id = "::".join([rel_path, *prefix, stmt.name])
                for dec in stmt.decorator_list:
                    for sub in ast.walk(dec):
                        if isinstance(sub, ast.Call):
                            claimed.add(id(sub))
                            for reason in _call_reasons(sub, conftest=False):
                                add(test_id, reason)
                if isinstance(stmt, ast.ClassDef):
                    visit(stmt.body, [*prefix, stmt.name])

    visit(tree.body, [])
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and id(node) not in claimed:
            for reason in _call_reasons(node, conftest):
                add(rel_path, reason)
    return found


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


class SeededPytestGate:
    """Runs pytest with a fixed Hypothesis seed against one worktree."""

    def run(
        self,
        worktree: Path,
        arm: str,
        seed: int,
        timeout: float | None = None,
    ) -> GateAnswer:
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
        worktree = Path(worktree)
        started = time.perf_counter()
        arm_flags = ["-m", "not hypothesis"] if arm == "examples" else []

        collect_cmd = [
            sys.executable, "-m", "pytest", "--collect-only", "-q",
            f"--hypothesis-seed={seed}", *arm_flags, str(worktree),
        ]
        fd, junit_name = tempfile.mkstemp(prefix="redrabbit-junit-", suffix=".xml")
        os.close(fd)
        junit = Path(junit_name)
        run_cmd = [
            sys.executable, "-m", "pytest",
            f"--hypothesis-seed={seed}", f"--junitxml={junit}", *arm_flags, str(worktree),
        ]

        scratch = Path(tempfile.mkdtemp(prefix="redrabbit-gateenv-"))
        env = build_gate_env(os.environ, scratch)
        pin_cwd(env, worktree)

        commands: list[list[str]] = [collect_cmd]
        durations: list[float] = []
        selected_ids: list[str] = []
        exit_code: int | None = None
        executed = 0
        failing: list[str] = []
        run_stdout = ""
        run_stderr = ""
        reason = ""
        check: importcheck.ImportCheck | None = None
        try:
            # The static half reads the project's configuration; it runs inside the
            # ``try``/``finally`` so a hostile file still lets the scratch folder and
            # junit file be removed (the readers themselves fail closed, but this keeps
            # any other surprise from leaking them).
            roots = _import_roots(worktree.resolve())
            import_paths = [str(p) for p in roots]
            check = importcheck.prepare(scratch, worktree.resolve(), roots)
            if check is not None:
                import_paths.append(str(check.plugin_dir))
                env["PYTEST_PLUGINS"] = importcheck.with_plugin(
                    env.get("PYTEST_PLUGINS"), check.plugin
                )
            if env.get("PYTHONPATH"):
                import_paths.append(env["PYTHONPATH"])
            env["PYTHONPATH"] = os.pathsep.join(import_paths)

            t0 = time.perf_counter()
            collected = self._invoke(collect_cmd, worktree, env, timeout)
            durations.append(time.perf_counter() - t0)
            if collected is None:
                reason = "collect timed out"
            else:
                selected_ids = [
                    line.strip()
                    for line in collected.stdout.splitlines()
                    if _NODE_ID.match(line.strip())
                ]
                commands.append(run_cmd)
                if check is not None:
                    check.reset()
                t1 = time.perf_counter()
                finished = self._invoke(run_cmd, worktree, env, timeout)
                durations.append(time.perf_counter() - t1)
                if finished is None:
                    reason = "run timed out"
                else:
                    exit_code = finished.returncode
                    run_stdout = finished.stdout or ""
                    run_stderr = finished.stderr or ""
                    executed, failing = self._read_junit(junit, selected_ids)
                    if check is not None:
                        judged = verdict_for(exit_code, executed) != "DID_NOT_RUN"
                        reason = check.refusal(judged)
        except ContainError as exc:
            # Something escaped the container, or it could not be set up: no answer.
            exit_code, executed, failing = None, 0, []
            reason = f"containment failed: {exc}"
        finally:
            try:
                junit.unlink()
            except OSError:
                pass
            shutil.rmtree(scratch, ignore_errors=True)

        warnings = self._scan(worktree, selected_ids)
        verdict = "DID_NOT_RUN" if reason else verdict_for(exit_code, executed)
        if verdict == "DID_NOT_RUN" and not reason:
            if exit_code is not None and 2 <= exit_code <= 5:
                reason = f"pytest exited with code {exit_code}"
            else:
                reason = "no tests executed"
        return GateAnswer(
            verdict=verdict,  # type: ignore[arg-type]
            gate=arm,
            commands=commands,
            exit_code=exit_code,
            duration_seconds=max(time.perf_counter() - started, 1e-6),
            durations=durations,
            stdout_excerpt=excerpt(run_stdout),
            stderr_excerpt=excerpt(run_stderr),
            reason=reason if verdict == "DID_NOT_RUN" else "",
            detail={
                "seed": seed,
                "arm": arm,
                "tests_selected": len(selected_ids),
                "tests_executed": executed,
                "failing_test_ids": failing,
                "warnings": [{"test_id": w.test_id, "reason": w.reason} for w in warnings],
            },
        )

    @staticmethod
    def _invoke(
        cmd: list[str], cwd: Path, env: dict[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess | None:
        """Run one command in a container that is killed before this returns.

        Nothing the command started (detached or background children included) is
        still running afterwards, so nothing can touch git after the headcount.
        Returns None on timeout.
        """
        return run_contained(cmd, cwd, env, timeout)

    @staticmethod
    def _read_junit(junit: Path, collected_ids: list[str]) -> tuple[int, list[str]]:
        try:
            root = ET.parse(junit).getroot()
        except (ET.ParseError, OSError):
            return 0, []
        by_name = {_normalise_node_id(i): i for i in collected_ids}
        executed = 0
        failing: list[str] = []
        for case in root.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            executed += 1
            if case.find("failure") is not None or case.find("error") is not None:
                classname = case.get("classname") or ""
                name = case.get("name") or ""
                joined = f"{classname}.{name}" if classname else name
                failing.append(by_name.get(joined, joined))
        return executed, failing

    @staticmethod
    def _scan(worktree: Path, selected_ids: list[str]) -> list[SeedWarning]:
        warnings: list[SeedWarning] = []

        def read(path: Path) -> str | None:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    return fh.read()
            except OSError:
                return None

        test_files: list[str] = []
        for node_id in selected_ids:
            rel = node_id.split("::", 1)[0]
            if rel not in test_files:
                test_files.append(rel)

        conftests: list[str] = ["conftest.py"]
        for rel in test_files:
            parent = Path(rel).parent
            for depth in range(1, len(parent.parts) + 1):
                candidate = (Path(*parent.parts[:depth]) / "conftest.py").as_posix()
                if candidate not in conftests:
                    conftests.append(candidate)

        for rel in test_files:
            source = read(worktree / rel)
            if source is not None:
                warnings.extend(scan_source(source, Path(rel).as_posix()))
        for rel in conftests:
            source = read(worktree / rel)
            if source is not None:
                warnings.extend(scan_source(source, rel, conftest=True))
        return warnings


# ---------------------------------------------------------------------------
# Gate-protocol ports of the two pytest arms
# ---------------------------------------------------------------------------


class PytestArmGate:
    """Base for the pytest arms. ``name`` is the arm. Never plants or creates a worktree."""

    name: str = ""
    scope = "rabbit"
    starts_process = True

    def accepts(self, rabbit: AnyRabbit) -> bool:
        return isinstance(rabbit, CodeRabbit)

    def run(self, context: GateContext, rabbit: AnyRabbit) -> GateAnswer:
        if context.worktree is None:
            return did_not_run(self.name, "no worktree in the gate context")
        return SeededPytestGate().run(
            context.worktree, self.name, context.seed, context.timeout
        )

    def baseline(
        self, worktree: Path, seed: int, timeout: float | None = None
    ) -> GateAnswer:
        """Run the arm on the clean base commit. Used only by ``drill``."""
        return SeededPytestGate().run(worktree, self.name, seed, timeout)


class ExamplesGate(PytestArmGate):
    name = "examples"


class FullSuiteGate(PytestArmGate):
    name = "full"


PYTEST_GATES: dict[str, PytestArmGate] = {
    "examples": ExamplesGate(),
    "full": FullSuiteGate(),
}
