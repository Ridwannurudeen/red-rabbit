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
from collections.abc import Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING

from redrabbit import importcheck
from redrabbit.gateenv import build_gate_env, pin_cwd
from redrabbit.procguard import ContainError, require_started, run_contained
from redrabbit.gateapi import GateContext, did_not_run
from redrabbit.records import AnyRabbit, CodeRabbit, GateAnswer, SeedWarning, excerpt

if TYPE_CHECKING:
    from redrabbit.hardener.isolation import ProofIsolation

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
# The launcher of an unisolated run (``python -P _gate_boot.py`` for ``python -m pytest``): it
# imports pytest and the modules pytest imports later before the tree is on sys.path.
_GATE_BOOT = Path(__file__).with_name("_gate_boot.py")
_READ_LIMIT = 64 * 1024 * 1024  # bytes of a judge record or junit file that an isolated run reads
_CAUSE_PREFIXES = ("rr-judge-boot: ", "rr-judge: ")  # judge_boot._refuse and judge_plugin.CAUSE_PREFIX
_CAUSE_LIMIT = 300  # characters of the contained run's own cause in a reason


def contained_cause(stderr: str | None, judge_text: str | None) -> str:
    """``" (<cause>)"`` for a contained run that ended with a status the judge does not grant, else ``""``.

    The cause is the last ``rr-judge-boot:`` or ``rr-judge:`` line of the process's stderr (the bootstrapper's
    refusal, a raise of ``pytest.main`` or the plugin's status rule), the ``fault`` of the judge record's
    ``end`` line, ``no judge record`` when the run left none, and else the last non-empty stderr line (for
    example pytest's own ``ERROR:`` line). It only explains a DID_NOT_RUN; it never grants anything. One line,
    printable, at most ``_CAUSE_LIMIT`` characters; the record writer redacts it like every other reason.
    """
    lines = [" ".join(line.split()) for line in (stderr or "").splitlines()]
    lines = [line for line in lines if line]
    parts: list[str] = []
    said = [line for line in lines if line.startswith(_CAUSE_PREFIXES)]
    if said:
        parts.append(said[-1])
    text = judge_text or ""
    if not text.strip():
        parts.append("no judge record")
    else:
        import json

        for raw in reversed(text.splitlines()):
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("event") == "end":
                if isinstance(event.get("fault"), str) and event["fault"]:
                    parts.append("judge fault: " + event["fault"])
                break
        else:
            parts.append("the judge record has no end line")
    if not said and lines:
        parts.append("stderr: " + lines[-1])
    cause = "; ".join(parts)
    cause = "".join(ch if ch.isprintable() else "?" for ch in cause)
    if len(cause) > _CAUSE_LIMIT:
        cause = cause[:_CAUSE_LIMIT - 3] + "..."
    return f" ({cause})" if cause else ""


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
    """Rewrite a pytest node id in JUnit ``classname.name`` form.

    The parameter part (from the first ``[``) is kept as it is, as pytest's junit report keeps it,
    so a parameter id that holds ``::`` is not rewritten.
    """
    names = node_id.split("[", 1)[0]
    head, *rest = names.split("::")
    if head.endswith(".py"):
        head = head[:-3]
    head = head.replace("\\", "/").replace("/", ".")
    return ".".join([head, *rest]) + node_id[len(names):]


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


class _IsolationWrapError(Exception):
    pass


class SeededPytestGate:
    """Runs pytest with a fixed Hypothesis seed against one worktree."""

    def __init__(self, isolation: ProofIsolation | None = None):
        self.isolation = isolation

    def run(
        self,
        worktree: Path,
        arm: str,
        seed: int,
        timeout: float | None = None,
        *,
        node_ids: Sequence[str] = (),
    ) -> GateAnswer:
        """Run the arm. ``node_ids`` (H14, only with an isolation) makes both commands target
        ``<worktree>/<node id>`` for each id instead of ``<worktree>``. With exactly one id the run
        command also carries ``--rr-judge-one``: the child process is a One_Id_Run, and its exit
        status (0, 1 or 97) is the answer."""
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
        if node_ids and self.isolation is None:
            raise ValueError("node_ids needs a proof isolation")
        return self._execute(worktree, arm, seed, timeout, tuple(node_ids), False)

    def collect(
        self,
        worktree: Path,
        arm: str,
        seed: int,
        timeout: float | None = None,
    ) -> GateAnswer:
        """Run only the collect command of ``run`` (H14, only with an isolation), with the same
        flags, environment and wrapping. No test body runs. The answer is ``DID_NOT_RUN`` with
        the reason ``collect only``; its ``exit_code`` is that of the collect process and its
        ``detail`` holds ``judge`` and ``selected_test_ids``. Any other reason (the import check's
        refusal included) means the collection is not usable."""
        if arm not in ARMS:
            raise ValueError(f"unknown arm {arm!r}; expected one of {ARMS}")
        if self.isolation is None:
            raise ValueError("collect needs a proof isolation")
        return self._execute(worktree, arm, seed, timeout, (), True)

    def _read_judge(self, phase: str) -> str:
        """The judge record of a phase, read from the scratch after the process ended. A missing
        file gives an empty text, which ``collection.parse_judge_record`` reads as incomplete."""
        from redrabbit.hardener.isolation import judge_out_path
        from redrabbit.hardener.proofarea import ProofAreaError, read_regular

        # The scratch is writable by the sandboxed process: a link, a FIFO or a huge file there is
        # refused (``read_regular``: lstat, no-follow, non-blocking, byte limit), never followed.
        try:
            data = read_regular(judge_out_path(self.isolation.scratch, phase),  # type: ignore[union-attr]
                                limit=_READ_LIMIT)
        except ProofAreaError:
            return ""
        # the newlines of a text-mode read, as before the refusals: CR LF and CR become LF
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

    def _execute(
        self,
        worktree: Path,
        arm: str,
        seed: int,
        timeout: float | None,
        node_ids: tuple[str, ...],
        collect_only: bool,
    ) -> GateAnswer:
        worktree = Path(worktree)
        started = time.perf_counter()
        arm_flags = ["-m", "not hypothesis"] if arm == "examples" else []
        if node_ids:
            targets = []
            for node_id in node_ids:
                head, sep, tail = str(node_id).partition("::")
                targets.append(str(worktree / head) + sep + tail)
        else:
            targets = [str(worktree)]

        # The worktree is the rootdir (so a sub-folder ini cannot change the node ids of a one-id
        # run) and no conftest.py above it is read (review of the port, non-blocking 3).
        root_flags = [
            f"--rootdir={worktree}", f"--confcutdir={worktree}",
        ]
        collect_cmd = [
            sys.executable, "-m", "pytest", "--collect-only", "-q", *root_flags,
            f"--hypothesis-seed={seed}", *arm_flags, *targets,
        ]
        junit: Path | None = None
        scratch: Path | None = None
        commands: list[list[str]] = [collect_cmd]
        durations: list[float] = []
        selected_ids: list[str] = []
        executed_ids: list[str] = []
        exit_code: int | None = None
        executed = 0
        failing: list[str] = []
        run_stdout = ""
        run_stderr = ""
        reason = ""
        judge_texts = ["", ""]
        collect_exit: int | None = None
        # The import check of each phase (fix round 1 of the port, BLOCKER-3 and BLOCKER-5): the
        # run phase gets a fresh plugin name and report, made after the collect process ended.
        checks: list[importcheck.ImportCheck] = []
        collect_check: importcheck.ImportCheck | None = None
        run_check: importcheck.ImportCheck | None = None
        collect_status: int | None = None
        plugins_before: str | None = None
        ran = False
        collect_refusals: dict[bool, str] = {}
        run_refusals: dict[bool, str] = {}
        try:
            try:
                fd, junit_name = tempfile.mkstemp(
                    prefix="redrabbit-junit-", suffix=".xml",
                    dir=self.isolation.scratch if self.isolation is not None else None,
                )
            except Exception as exc:
                if self.isolation is None:
                    raise
                raise _IsolationWrapError(str(exc)) from exc
            os.close(fd)
            junit = Path(junit_name)
            # H14: a run of exactly one id is a One_Id_Run. Its exit status is the answer, so the
            # plugin must turn a 0 without exactly one passed call into 97 (``--rr-judge-one``).
            one_id = ["--rr-judge-one"] if len(node_ids) == 1 else []
            run_cmd = [
                sys.executable, "-m", "pytest", *one_id, *root_flags,
                f"--hypothesis-seed={seed}", f"--junitxml={junit}", *arm_flags, *targets,
            ]
            try:
                scratch = Path(tempfile.mkdtemp(
                    prefix="redrabbit-gateenv-",
                    dir=self.isolation.private if self.isolation is not None else None,
                ))
            except Exception as exc:
                if self.isolation is None:
                    raise
                raise _IsolationWrapError(str(exc)) from exc
            env = build_gate_env(os.environ, scratch)
            pin_cwd(env, worktree)
            if self.isolation is not None:
                try:
                    env = self.isolation.adjust_env(env)
                except Exception as exc:
                    raise _IsolationWrapError(str(exc)) from exc
            # The static half of the import check reads the project's configuration; it runs
            # inside the ``try``/``finally`` so a hostile file still lets the scratch folder and
            # junit file be removed (the readers themselves fail closed).
            roots = _import_roots(worktree.resolve())
            import_paths = [str(p) for p in roots]
            if self.isolation is not None:
                # H14 (fix round 1, BLOCKER-3): the judge folder, then the import roots, and
                # nothing inherited. The bootstrapper reads this variable after it has pinned pytest
                # and the judge plugin (the interpreter ignores it under -I).
                try:
                    judge = str(self.isolation.judge)
                except Exception as exc:
                    raise _IsolationWrapError(str(exc)) from exc
                import_paths = [judge, *import_paths]
                # The isolated child reads no PYTEST_PLUGINS and no inherited PYTHONPATH, so the
                # import check is carried explicitly: its plugin and settings go into the judge
                # folder (never writable by the child), its report into the scratch, and the
                # bootstrapper loads it by absolute path before the tree is on sys.path
                # (``--rr-import-check=<plugin>``, fix round 1 of the port, BLOCKER-1).
                try:
                    collect_check = importcheck.prepare(
                        self.isolation.scratch, worktree.resolve(), roots,
                        plugin_dir=Path(judge), report_dir=self.isolation.scratch,
                    )
                except Exception as exc:
                    raise _IsolationWrapError(f"import check: {exc}") from exc
                if collect_check is not None:
                    checks.append(collect_check)
                    collect_cmd = [*collect_cmd[:3], f"--rr-import-check={collect_check.plugin}",
                                   *collect_cmd[3:]]
            else:
                collect_check = importcheck.prepare(scratch, worktree.resolve(), roots)
                if collect_check is not None:
                    checks.append(collect_check)
                    import_paths.append(str(collect_check.plugin_dir))
                    plugins_before = env.get("PYTEST_PLUGINS")
                    env["PYTEST_PLUGINS"] = importcheck.with_plugin(plugins_before, collect_check.plugin)
                if env.get("PYTHONPATH"):
                    import_paths.append(env["PYTHONPATH"])
                # A real product path (the drill, replay, control runs, guarddrill) runs
                # this branch against a target tree, so pytest and the modules it imports later
                # are pinned first (fix round 1b of the port, Neon probe 17).
                collect_cmd = [collect_cmd[0], "-P", str(_GATE_BOOT), *collect_cmd[3:]]
                run_cmd = [run_cmd[0], "-P", str(_GATE_BOOT), *run_cmd[3:]]
                commands[0] = collect_cmd
            env["PYTHONPATH"] = os.pathsep.join(import_paths)
            if self.isolation is not None:
                try:
                    collect_cmd = self.isolation.wrap_command(collect_cmd, "collect")
                except Exception as exc:
                    raise _IsolationWrapError(str(exc)) from exc
                commands[0] = collect_cmd
            t0 = time.perf_counter()
            collected = self._invoke(collect_cmd, worktree, env, timeout)
            durations.append(time.perf_counter() - t0)
            if self.isolation is not None:
                judge_texts[0] = self._read_judge("collect")
            if collected is None:
                reason = "collect timed out"
            else:
                collect_status = collected.returncode
                selected_ids = [
                    line.strip()
                    for line in collected.stdout.splitlines()
                    if _NODE_ID.match(line.strip())
                ]
                if self.isolation is not None:
                    from redrabbit.hardener.collection import selected_node_ids

                    collect_exit = collected.returncode
                    judge_ids = list(selected_node_ids(judge_texts[0]))
                    if judge_ids != selected_ids:
                        reason = "collection output differs from the judge record"
                    selected_ids = judge_ids
                    if collect_only:
                        exit_code = collect_exit
                        reason = reason or "collect only"
                    elif collect_exit != 0:
                        reason = reason or (f"pytest exited with code {collect_exit} in the collect phase"
                                            + contained_cause(collected.stderr, judge_texts[0]))
                if not reason and collect_check is not None:
                    try:
                        run_check = collect_check.renewed()
                    except OSError as exc:
                        if self.isolation is not None:
                            raise _IsolationWrapError(f"import check: {exc}") from exc
                        reason = f"the import check could not be prepared for the run phase: {exc}"
                    else:
                        checks.append(run_check)
                        if self.isolation is not None:
                            run_cmd = [*run_cmd[:3], f"--rr-import-check={run_check.plugin}", *run_cmd[3:]]
                        else:
                            env["PYTEST_PLUGINS"] = importcheck.with_plugin(plugins_before, run_check.plugin)
                if not reason:
                    if self.isolation is not None:
                        try:
                            run_cmd = self.isolation.wrap_command(run_cmd, "run")
                        except Exception as exc:
                            raise _IsolationWrapError(str(exc)) from exc
                    commands.append(run_cmd)
                    t1 = time.perf_counter()
                    finished = self._invoke(run_cmd, worktree, env, timeout)
                    durations.append(time.perf_counter() - t1)
                    if self.isolation is not None:
                        judge_texts[1] = self._read_judge("run")
                    if finished is None:
                        reason = "run timed out"
                    else:
                        ran = True
                        exit_code = finished.returncode
                        run_stdout = finished.stdout or ""
                        run_stderr = finished.stderr or ""
                        if self.isolation is None:
                            executed, failing = self._read_junit(junit, selected_ids)
                        else:
                            executed, failing, executed_ids = self._read_junit_evidence(junit, selected_ids)
        except _IsolationWrapError as exc:
            exit_code, executed, failing = None, 0, []
            reason = f"proof isolation compromised: {exc}"
        except ContainError as exc:
            # Something escaped the container, or it could not be set up: no answer.
            exit_code, executed, failing = None, 0, []
            reason = f"containment failed: {exc}"
        finally:
            # Each report lives in a folder the cleanup below removes, so it is read here, for
            # every phase whose process ended (BLOCKER-5: a collection that exited 0 too). Both
            # answers are kept because whether a missing report refuses depends on the verdict.
            if collect_check is not None and collect_status is not None:
                collect_refusals = {judged: collect_check.refusal(judged) for judged in (False, True)}
            if run_check is not None and ran:
                run_refusals = {judged: run_check.refusal(judged) for judged in (False, True)}
            if junit is not None:
                try:
                    junit.unlink()
                except OSError:
                    pass
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            for check in checks if self.isolation is not None else ():
                for leftover in (check.plugin_dir / f"{check.plugin}.py",
                                 check.plugin_dir / f"{check.plugin}.json", check.report):
                    try:
                        leftover.unlink()
                    except OSError:
                        pass

        warnings = self._scan(worktree, selected_ids)
        verdict = verdict_for(exit_code, executed)
        if self.isolation is not None and verdict == "ESCAPED" and failing:
            # H14 (fix round 1, BLOCKER-2): the judge's status says no test failed and the junit
            # file names failures. Neither is believed.
            verdict = "DID_NOT_RUN"
            reason = "result cross-check failed: exit status 0 with failing tests in the junit file"
        # The import check only ever vetoes: a run whose project imports resolved outside the
        # worktree (or that did not report) is DID_NOT_RUN. A collection that exited 0 must have
        # reported (a ``collect`` answer whose reason is not ``collect only`` is no collection);
        # a failed one is read so the reason names the import. It runs after the exit-status
        # verdict and never changes the exit code or the judge records (H14: only the status
        # grants; ``proofs._answer`` reads a DID_NOT_RUN per-id run as no evidence).
        refusal = collect_refusals[collect_status == 0] if collect_refusals else ""
        if not refusal and run_refusals:
            refusal = run_refusals[verdict != "DID_NOT_RUN"]
        if refusal:
            verdict, reason = "DID_NOT_RUN", refusal
        if verdict == "DID_NOT_RUN" and not reason:
            if self.isolation is not None and exit_code not in (None, 0, 1):
                reason = f"pytest exited with code {exit_code}" + contained_cause(run_stderr, judge_texts[1])
            elif exit_code is not None and 2 <= exit_code <= 5:
                reason = f"pytest exited with code {exit_code}"
            else:
                reason = "no tests executed"
        detail = {
            "seed": seed,
            "arm": arm,
            "tests_selected": len(selected_ids),
            "tests_executed": executed,
            "failing_test_ids": failing,
            "warnings": [{"test_id": w.test_id, "reason": w.reason} for w in warnings],
        }
        if self.isolation is not None:
            detail["executed_test_ids"] = executed_ids
            detail["selected_test_ids"] = selected_ids
            detail["judge"] = judge_texts  # [collect phase, run phase] record text (H14)
            detail["collect_exit_code"] = collect_exit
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
            detail=detail,
        )

    @staticmethod
    def _invoke(
        cmd: list[str], cwd: Path, env: dict[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess | None:
        """Run one command in a container that is killed before this returns.

        Nothing the command started (detached or background children included) is
        still running afterwards, so nothing can touch git after the headcount.
        Returns None on timeout. A command that never started raises ContainError, which the
        gate answers as DID_NOT_RUN (``containment failed``) before any output is read.
        """
        return require_started(cmd, run_contained(cmd, cwd, env, timeout))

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
    def _read_junit_evidence(junit: Path, collected_ids: list[str]) -> tuple[int, list[str], list[str]]:
        cases = SeededPytestGate._junit_cases(junit, collected_ids)
        return (len(cases), [node_id for node_id, failed in cases if failed],
                [node_id for node_id, _ in cases])

    @staticmethod
    def _junit_cases(junit: Path, collected_ids: list[str]) -> list[tuple[str, bool]]:
        from redrabbit.hardener.proofarea import ProofAreaError, read_regular

        try:
            root = ET.fromstring(read_regular(junit, limit=_READ_LIMIT))
        except (ET.ParseError, ProofAreaError):
            return []
        by_name: dict[str, set[str]] = {}
        for node_id in collected_ids:
            by_name.setdefault(_normalise_node_id(node_id), set()).add(node_id)
        cases: list[tuple[str, bool]] = []
        for case in root.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            classname = case.get("classname") or ""
            name = case.get("name") or ""
            joined = f"{classname}.{name}" if classname else name
            candidates = set(by_name.get(joined, ()))
            for match in re.finditer(r"\.", joined):
                candidates.update(by_name.get(joined[match.end():], ()))
            node_id = next(iter(candidates)) if len(candidates) == 1 and joined in by_name else joined
            cases.append((node_id, case.find("failure") is not None or case.find("error") is not None))
        return cases

    @staticmethod
    def _scan(worktree: Path, selected_ids: list[str]) -> list[SeedWarning]:
        from redrabbit.hardener.proofarea import ProofAreaError, read_regular

        warnings: list[SeedWarning] = []
        top = os.path.normcase(os.path.realpath(worktree))

        def read(rel: str) -> str | None:
            # The node ids come from the child (review of the port, BLOCKER-4): only a relative
            # path with no ``..`` that resolves strictly inside the worktree is read, and through
            # ``read_regular`` (lstat, no-follow, non-blocking, byte limit), never followed.
            pure = PurePosixPath(rel.replace("\\", "/"))
            if not rel or pure.is_absolute() or PureWindowsPath(rel).anchor or ".." in pure.parts:
                return None
            path = Path(worktree, *pure.parts)
            real = os.path.normcase(os.path.realpath(path))
            try:
                if real == top or os.path.commonpath([real, top]) != top:
                    return None
            except ValueError:  # another drive
                return None
            try:
                data = read_regular(path, limit=_READ_LIMIT)
            except (ProofAreaError, OSError):
                return None
            # the newlines of a text-mode read: CR LF and CR become LF
            return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")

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
            source = read(rel)
            if source is not None:
                warnings.extend(scan_source(source, Path(rel).as_posix()))
        for rel in conftests:
            source = read(rel)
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
