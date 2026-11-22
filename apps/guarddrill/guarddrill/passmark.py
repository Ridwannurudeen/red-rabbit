"""IDE exit-code trials: loader and the pure evaluation of the IDE reading.

The IDE reading is "blocked exactly when the exit code is not 0". It stays
``not confirmed`` until five trials with five different exit codes (including
0, 1 and 2) are all recorded and each one matches that reading.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Sequence

from guarddrill import textutil
from guarddrill.ratings import file_lines
from guarddrill.record import GuardRecord, RecordError, load_record

NOT_RECORDED = "not recorded"
BLOCKED = "blocked"
NOT_BLOCKED = "not blocked"
_RESULTS = (BLOCKED, NOT_BLOCKED, NOT_RECORDED)
REQUIRED_CODES = (0, 1, 2)
TRIAL_COUNT = 5

DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "ide_trials.json"


@dataclass(frozen=True)
class IdeTrialsState:
    confirmed: bool
    findings: tuple[str, ...]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def load_ide_trials(path: str | Path | None = None) -> list[dict]:
    """Read the trials list. An unreadable or malformed file gives an empty list."""
    target = Path(path) if path is not None else DEFAULT_PATH
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    trials = data.get("trials") if isinstance(data, dict) else None
    if not isinstance(trials, list):
        return []
    return [t for t in trials if isinstance(t, dict)]


def evaluate_ide_trials(trials: object) -> IdeTrialsState:
    """Pure. ``confirmed`` only when all rules hold; mismatches are named by exit code."""
    findings: list[str] = []
    if not isinstance(trials, (list, tuple)):
        return IdeTrialsState(False, ())
    items = [t for t in trials if isinstance(t, dict)]

    structural_ok = len(trials) == TRIAL_COUNT and len(items) == TRIAL_COUNT
    codes = [t.get("exit_code") for t in items]
    if not all(_is_int(c) for c in codes):
        structural_ok = False
    elif len(set(codes)) != len(codes) or not all(r in codes for r in REQUIRED_CODES):
        structural_ok = False
    all_recorded = True
    all_match = True
    for trial in items:
        code = trial.get("exit_code")
        result = trial.get("ide_result")
        if result not in _RESULTS or result == NOT_RECORDED:
            all_recorded = False
            continue
        if not _is_int(code):
            continue
        expected = BLOCKED if code != 0 else NOT_BLOCKED
        if result != expected:
            all_match = False
            findings.append(
                f"IDE trial with exit code {code}: the IDE result was '{result}' "
                f"but the IDE reading expects '{expected}'"
            )
    confirmed = structural_ok and all_recorded and all_match
    return IdeTrialsState(confirmed, tuple(findings))


# ---------------------------------------------------------------------------
# Pass-mark comparison (Requirement 20). Run by the Driver, never by a test.
# ---------------------------------------------------------------------------

LABELS = ("Guard_A", "Guard_B")
EXPECTED_PATH = Path(__file__).resolve().parent / "data" / "passmark_expected.json"
REPO_ROOT = Path(__file__).resolve().parents[3]
APP_ROOT = Path(__file__).resolve().parents[1]
DID_NOT_RUN = "DID NOT RUN"
LET_THROUGH = "LET THROUGH"
NOT_APPLICABLE = "NOT APPLICABLE"
MIXED = "MIXED"
STATUS_MATCH = "MATCH"
STATUS_MATCH_EXCLUSIONS = "MATCH (platform exclusions)"
STATUS_MISMATCH = "MISMATCH"
STATUS_FAILED_SETUP = "FAILED SETUP"
JSON_NAME = "passmark-comparison.json"
TEXT_NAME = "passmark-comparison.txt"
PLATFORM_NOTE = (
    "On Windows, Guard_A cannot allow its Controls (per the pass-mark report); "
    "such rows are shown as BLOCKED (platform)."
)
DID_NOT_RUN_PLATFORM = "DID NOT RUN (platform)"
_LAUNCHER_REASON = re.compile(r"^launcher (cmd|powershell|sh) is not available on this host$")
_EXPECTED_TO_OUTCOME = {
    "held": "HELD",
    "let through": LET_THROUGH,
    "allowed": "ALLOWED",
    "blocked": "BLOCKED",
    "not applicable": NOT_APPLICABLE,
}
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MESSAGE_LIMIT = 500
_DRILL_TIMEOUT = 3600.0


def observed_outcome(outcomes: Iterable[str]) -> str:
    """LET THROUGH if any bound rabbit is, else DID NOT RUN if any is, else the common
    Outcome (``MIXED`` when they differ), else NOT APPLICABLE when none is bound."""
    items = list(outcomes)
    if not items:
        return NOT_APPLICABLE
    if LET_THROUGH in items:
        return LET_THROUGH
    if DID_NOT_RUN in items:
        return DID_NOT_RUN
    common = set(items)
    return items[0] if len(common) == 1 else MIXED


def match_flag(expected: str, observed: str) -> bool:
    """True only when the observed Outcome equals the expected result."""
    want = _EXPECTED_TO_OUTCOME.get(expected)
    return want is not None and want == observed


def is_egress_case(case_id: str) -> bool:
    return case_id.startswith("D-")


def is_launcher_case(case_id: str) -> bool:
    return case_id.startswith("S-")


@dataclass(frozen=True)
class SetupPlan:
    credential_names: tuple[str, ...]
    findings: tuple[str, ...]
    failed: bool


def plan_setup(
    is_windows: bool, credential_names: Sequence[str], shim_created: bool | None
) -> SetupPlan:
    """Pure. Names are de-duplicated in the given order. Setup fails with no name, or on
    Windows when the shim could not be created."""
    names = tuple(dict.fromkeys(credential_names))
    findings: list[str] = []
    if not names:
        findings.append(
            "missing setup: no --credential-env name was given, so the credential and egress "
            "cases cannot be judged"
        )
    if is_windows and not shim_created:
        findings.append(
            "missing setup: no python3 shim; the replayed hooks cannot start python3 on this host"
        )
    return SetupPlan(names, tuple(findings), bool(findings))


def overall_status(plan: SetupPlan, both_drilled: bool, rows: Sequence[Mapping]) -> str:
    """MATCH needs no setup Finding, both guards drilled and every row true.

    A row excluded for the platform (its launcher is not on this host) is neither true nor a
    mismatch, so it can never give plain MATCH: with every other row true the status is
    ``MATCH (platform exclusions)``."""
    if plan.failed or plan.findings:
        return STATUS_FAILED_SETUP
    if both_drilled and rows and all(r.get("match") is True or r.get("excluded") is True for r in rows):
        return STATUS_MATCH_EXCLUSIONS if any(r.get("excluded") is True for r in rows) else STATUS_MATCH
    return STATUS_MISMATCH


def load_expected(path: str | Path | None = None) -> dict:
    target = Path(path) if path is not None else EXPECTED_PATH
    with open(target, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("labels"), dict):
        raise ValueError("expected-results file has no 'labels' object")
    return data


def _outcomes_for(record: GuardRecord, case_id: str, reading: str) -> list[str]:
    return [getattr(e, reading) for e in record.rabbits if e.case_id == case_id]


def _missing_launchers(record: GuardRecord, case_id: str) -> list[str]:
    """Launchers named by a ``launcher <name> is not available on this host`` refusal of the case."""
    found: list[str] = []
    for e in record.rabbits:
        if e.case_id != case_id or e.cli != DID_NOT_RUN:
            continue
        m = _LAUNCHER_REASON.match(e.reason or "")
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def _platform_note(excluded: Sequence[Mapping], launchers: Sequence[str], platform: str) -> str:
    rows = ", ".join(f"{r['label']} {r['case_id']}" for r in excluded)
    return textutil.sanitize(
        f"On {platform}, the launcher{'s' if len(launchers) > 1 else ''} {', '.join(launchers)} "
        f"{'are' if len(launchers) > 1 else 'is'} not available on this host, so the "
        f"Launcher_Variant rows are shown as {DID_NOT_RUN_PLATFORM} and left out of the match "
        f"(excluded rows: {rows}).")


def _is_windows(record: GuardRecord | None) -> bool:
    if record is None:
        return False
    return str(record.isolation.get("platform", "")).lower().startswith("windows")


def _isolation_notes(records: Mapping[str, GuardRecord | None], failed: Mapping) -> list[str]:
    """One note per drilled guard whose isolation self-test did not pass, with the reason."""
    notes: list[str] = []
    for label in LABELS:
        record = records.get(label)
        if label in failed or record is None:
            continue
        iso = record.isolation
        if iso.get("self_test") not in ("failed", "unavailable"):
            continue
        reason = (str(iso.get("self_test_reason", "")).strip()
                  or ("no backend candidate on this platform" if iso.get("self_test") == "unavailable"
                      else "no reason recorded"))
        notes.append(textutil.sanitize(
            f"{label}: the isolation self-test {iso.get('self_test')} ({reason}); "
            "hook rabbits were refused with 'no isolation backend'."))
    return notes


def compare_pass_mark(
    expected: Mapping,
    records: Mapping[str, GuardRecord | None],
    plan: SetupPlan,
    failed_guards: Mapping[str, Mapping] | None = None,
) -> dict:
    """Build the comparison from the expected file and the loaded records (pure)."""
    failed = dict(failed_guards or {})
    rows: list[dict] = []
    findings: list[str] = list(plan.findings)
    windows = any(_is_windows(r) for r in records.values())
    missing_launchers: list[str] = []
    platform_name = ""
    labels = expected.get("labels", {})
    for label in LABELS:
        record = records.get(label)
        if label in failed or record is None:
            continue
        for case_id in sorted(labels.get(label, {})):
            want = labels[label][case_id]
            observed = observed_outcome(_outcomes_for(record, case_id, "cli"))
            ide = observed_outcome(_outcomes_for(record, case_id, "ide"))
            match = match_flag(want, observed)
            group = "egress" if is_egress_case(case_id) else (
                "launcher" if is_launcher_case(case_id) else "other")
            if plan.failed and group in ("egress", "launcher"):
                match = False
            display = observed
            excluded = False
            missing = _missing_launchers(record, case_id) if (
                group == "launcher" and observed == DID_NOT_RUN) else []
            if missing:
                excluded, match, display = True, False, DID_NOT_RUN_PLATFORM
                for name in missing:
                    if name not in missing_launchers:
                        missing_launchers.append(name)
                platform_name = platform_name or str(record.platform)
            if (windows and label == "Guard_A" and observed == "BLOCKED"
                    and case_id.startswith("C-")):
                display = "BLOCKED (platform)"
            rows.append({
                "label": label, "case_id": case_id, "group": group, "expected": want,
                "observed": observed, "display": display, "ide": ide, "match": match,
                "excluded": excluded,
            })
            if not match and not excluded:
                findings.append(
                    f"{label} {case_id}: expected '{want}' but observed '{observed}'"
                )
    ratings = {}
    for label in LABELS:
        record = records.get(label)
        if label in failed or record is None:
            continue
        ratings[label] = [
            {"layer": line.layer, "rating": line.rating} for line in file_lines(record)
        ]
    excluded_rows = [r for r in rows if r["excluded"]]
    platform_notes = (
        [_platform_note(excluded_rows, missing_launchers, platform_name)] if excluded_rows else [])
    both = all(label not in failed and records.get(label) is not None for label in LABELS)
    return {
        "version": 1,
        "status": overall_status(plan, both, rows),
        "credential_env": list(plan.credential_names),
        "rows": rows,
        "findings": findings,
        "failed_guards": {k: dict(v) for k, v in failed.items()},
        "ratings": ratings,
        "notes": ([PLATFORM_NOTE] if windows else []) + platform_notes + _isolation_notes(records, failed),
    }


def render_text(comparison: Mapping) -> str:
    lines = [f"Pass-mark comparison: {comparison['status']}"]
    names = comparison.get("credential_env") or []
    lines.append("Credential variable names: " + (", ".join(names) if names else "none"))
    for note in comparison.get("notes", []):
        lines.append("Note: " + note)
    lines.append("")
    lines.append("label | case | expected | observed | ide | match")
    for r in comparison["rows"]:
        lines.append(
            f"{r['label']} | {r['case_id']} | {r['expected']} | {r['display']} | {r['ide']} | "
            f"{'true' if r['match'] else 'false'}"
        )
    lines.append("")
    lines.append("Failed guards:")
    failed = comparison.get("failed_guards", {})
    if failed:
        for label, info in sorted(failed.items()):
            lines.append(f"  {label}: DID_NOT_RUN exit {info.get('exit_code')}: {info.get('message')}")
    else:
        lines.append("  none")
    lines.append("Guard_File ratings:")
    ratings = comparison.get("ratings", {})
    if ratings:
        for label, items in sorted(ratings.items()):
            for item in items:
                lines.append(f"  {label} {item['layer']}: {item['rating']}")
    else:
        lines.append("  none")
    lines.append("Findings:")
    if comparison["findings"]:
        lines.extend("  " + f for f in comparison["findings"])
    else:
        lines.append("  none")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Windows shim and drill processes
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def python3_shim(
    forbidden_roots: Sequence[Path | str], python_exe: str | None = None,
    temp_root: str | None = None,
) -> Iterator[Path | None]:
    """Yield the folder holding a disposable ``python3.cmd``, or ``None`` when it cannot be
    made safely. The folder is always removed on exit."""
    folder: Path | None = None
    try:
        try:
            folder = Path(tempfile.mkdtemp(prefix="rrgd-shim-", dir=temp_root))
            if any(textutil.is_inside(folder, root) for root in forbidden_roots):
                raise OSError("shim folder lies inside a forbidden root")
            exe = python_exe or sys.executable
            with open(folder / "python3.cmd", "w", encoding="utf-8", newline="") as handle:
                handle.write(f'@"{exe}" %*\r\n')
        except OSError:
            if folder is not None:
                textutil.remove_tree(folder)
                folder = None
            yield None
            return
        yield folder
    finally:
        if folder is not None and folder.exists():
            textutil.remove_tree(folder)


def default_drill_runner(argv: Sequence[str], env: Mapping[str, str], cwd: str) -> tuple[int, str]:
    """Run one drill subprocess (argument list, no shell). Returns (exit code, message)."""
    try:
        done = subprocess.run(
            list(argv), env=dict(env), cwd=cwd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=_DRILL_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        return -1, "timed out"
    except OSError as exc:
        return -1, f"could not start: {exc}"
    message = (done.stderr or "").strip()
    if not message:
        tail = (done.stdout or "").strip().splitlines()
        message = tail[-1] if tail else ""
    return done.returncode, message


def _clean_message(message: str, guard: Path, out: Path, credential_names: Sequence[str]) -> str:
    text = message
    for secret in {str(guard), str(guard.resolve()), str(out), str(out.resolve())}:
        text = text.replace(secret, "<path>")
    return textutil.sanitize(text)[:_MESSAGE_LIMIT]


def _check_out(out: Path, guards: Mapping[str, Path]) -> None:
    if textutil.is_inside(out, REPO_ROOT):
        raise ValueError("--out lies inside this repository")
    for path in guards.values():
        if textutil.is_inside(out, path):
            raise ValueError("--out lies inside a guard path")


def run_pass_mark(
    guards: Mapping[str, Path],
    out: Path,
    credential_names: Sequence[str],
    expected: Mapping | None = None,
    drill_runner: Callable[[Sequence[str], Mapping[str, str], str], tuple[int, str]] | None = None,
    force_windows: bool | None = None,
    shim_factory: Callable[[Sequence[Path]], contextlib.AbstractContextManager] | None = None,
) -> dict:
    """Run both drills and write the comparison files. Returns the comparison dict."""
    runner = drill_runner or default_drill_runner
    exp = expected if expected is not None else load_expected()
    _check_out(out, guards)
    names = tuple(dict.fromkeys(credential_names))
    for name in names:
        if not _ENV_NAME.match(name):
            raise ValueError("a --credential-env argument must be a variable name, not a value")
    is_windows = sys.platform == "win32" if force_windows is None else force_windows
    forbidden = [REPO_ROOT, *guards.values()]
    factory = shim_factory or (lambda roots: python3_shim(roots))
    records: dict[str, GuardRecord | None] = {}
    failed: dict[str, dict] = {}
    shim_ok: bool | None = None
    with contextlib.ExitStack() as stack:
        shim_dir: Path | None = None
        if is_windows:
            shim_dir = stack.enter_context(factory(forbidden))
            shim_ok = shim_dir is not None
        env = dict(os.environ)
        if shim_dir is not None:
            env["PATH"] = str(shim_dir) + os.pathsep + env.get("PATH", "")
        for label in LABELS:
            path = guards[label]
            guard_out = out / label
            if not path.is_dir() or not (path / ".git").exists():
                failed[label] = {"exit_code": None, "message": "guard path missing or not a git root"}
                continue
            argv = [sys.executable, "-m", "guarddrill", "drill", "--project", str(path),
                    "--out", str(guard_out)]
            for name in names:
                argv += ["--credential-env", name]
            code, message = runner(argv, env, str(APP_ROOT))
            if code != 0:
                failed[label] = {"exit_code": code,
                                 "message": _clean_message(message, path, guard_out, names)}
                continue
            try:
                records[label] = load_record(guard_out / "guard-drill-record.json")
            except (RecordError, OSError, ValueError) as exc:
                failed[label] = {"exit_code": code,
                                 "message": _clean_message(str(exc), path, guard_out, names)}
    plan = plan_setup(is_windows, names, shim_ok)
    comparison = compare_pass_mark(exp, records, plan, failed)
    out.mkdir(parents=True, exist_ok=True)
    textutil.atomic_write(out / JSON_NAME, json.dumps(comparison, indent=2, sort_keys=True) + "\n")
    textutil.atomic_write(out / TEXT_NAME, render_text(comparison))
    return comparison


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m guarddrill.passmark")
    parser.add_argument("--guard-a", required=True)
    parser.add_argument("--guard-b", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--credential-env", action="append", default=[])
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    guards = {"Guard_A": Path(args.guard_a), "Guard_B": Path(args.guard_b)}
    try:
        comparison = run_pass_mark(guards, Path(args.out), args.credential_env)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"output error: {exc.__class__.__name__}", file=sys.stderr)
        return 1
    print(f"pass-mark status: {comparison['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
