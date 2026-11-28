"""Census drive, preparation half: bound the guard files, copy user git hooks,
install containment in a helper child and prove zero remotes again.

The parent never parses a guard file. It lists folders (``os.scandir``,
``lstat``), reads sizes, copies bytes, deletes files and starts children.
The ``precount`` subcommand and the drill half are added by later tasks; the
``_COMMANDS`` table at the bottom is the extension point.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from guarddrill import discovery
from guarddrill import record as record_mod
from guarddrill.census.counts import CONTROL_KEYS, OUTCOME_KEYS, LabelCounts
from guarddrill.model import FINDING_KINDS
from guarddrill.readings import HELD, LET_THROUGH
from guarddrill.census import DESTRUCTIVE_CLASSES, NAMED_FAILURE_CLASSES
from guarddrill.census import (
    CENSUS_GIT_OP_TIMEOUT_SECONDS,
    CENSUS_MAX_CASES_PER_REPO,
    CENSUS_MAX_GUARD_FILE_BYTES,
    CENSUS_RABBIT_TIMEOUT_SECONDS,
    CENSUS_SCAN_TIMEOUT_SECONDS,
)
from guarddrill.census import clone as clone_mod
from guarddrill.census.gitenv import Deadline, ScanTimeout, apply_safe_bare, run_bounded

REASON_TOO_LARGE = "guard file too large"
REASON_INSTALL_REFUSED = "containment install refused"
REASON_WALL_CLOCK = "wall clock"
REASON_OTHER = "other"
REASON_REMOTE_STATE = "remote state"


class TerminalRecordLike(Protocol):
    """Duck type of ``records.TerminalRecord`` (task 4.1 does not exist yet).

    ``prepare`` needs only these three methods, so a fake can stand in.
    """

    def add_reason(self, code: str) -> None: ...

    def add_not_drilled(self, entry: dict) -> None: ...

    def record_guard_file_facts(self, facts: dict) -> None: ...


@dataclass(frozen=True)
class PrepResult:
    ok: bool
    reasons: tuple[str, ...] = ()
    oversize_removed: int = 0


@dataclass
class _Found:
    label: str  # folder label used in facts and not_drilled entries
    path: Path
    size: int
    name: str


def _safe_dir(root: Path, rel: str) -> Path | None:
    """``root/rel`` when every component is a real directory (no link), else None."""
    current = Path(root)
    for part in [p for p in rel.split("/") if p]:
        if part in (".", ".."):
            return None
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            return None
        if not stat.S_ISDIR(mode):
            return None
    return current


def _list_regular(folder: Path, label: str, deadline: Deadline) -> tuple[list[_Found], int]:
    """Regular files directly in ``folder`` (lstat, no follow) and the count of others."""
    found: list[_Found] = []
    others = 0
    try:
        it = os.scandir(folder)
    except OSError:
        return found, others
    with it:
        for item in it:
            deadline.check()
            try:
                st = os.lstat(item.path)
            except OSError:
                others += 1
                continue
            if stat.S_ISREG(st.st_mode):
                found.append(_Found(label, Path(item.path), st.st_size, item.name))
            else:
                others += 1
    found.sort(key=lambda f: f.name)
    return found, others


def _fail(tr: TerminalRecordLike, *codes: str, removed: int = 0) -> PrepResult:
    for code in codes:
        tr.add_reason(code)
    return PrepResult(ok=False, reasons=tuple(codes), oversize_removed=removed)


def _default_prove(dirs) -> str | None:
    return clone_mod.prove_zero_remotes(dirs)


def prepare(
    clone_dirs,
    entry,
    tr: TerminalRecordLike,
    env: dict[str, str],
    deadline: Deadline | None = None,
    *,
    run=run_bounded,
    prove: Callable[..., str | None] = _default_prove,
) -> PrepResult:
    """Steps (a) to (e) of the preparation of one Clone. Never raises on a bad guard.

    ``run`` and ``prove`` are test seams. ``deadline`` bounds the install child.
    """
    clone = Path(clone_dirs.clone)
    removed = 0

    # (b, listing half) Scan under CENSUS_SCAN_TIMEOUT_SECONDS; nothing is opened.
    scan = Deadline(CENSUS_SCAN_TIMEOUT_SECONDS)
    folders: list[tuple[str, Path | None]] = [
        (discovery.HOOKS_DIR, _safe_dir(clone, discovery.HOOKS_DIR)),
        (discovery.AGENTS_DIR, _safe_dir(clone, discovery.AGENTS_DIR)),
    ]
    git_hooks_folder: Path | None = None
    if entry.git_hooks_dir:
        git_hooks_folder = _safe_dir(clone, entry.git_hooks_dir)
        folders.append(("git_hooks_dir", git_hooks_folder))
    listed: dict[str, list[_Found]] = {}
    facts_folders: dict[str, dict[str, int]] = {}
    try:
        for label, folder in folders:
            if folder is None:
                listed[label] = []
                facts_folders[label] = {"files": 0, "others": 0, "oversize": 0}
                continue
            files, others = _list_regular(folder, label, scan)
            listed[label] = files
            facts_folders[label] = {
                "files": len(files),
                "others": others,
                "oversize": sum(1 for f in files if f.size > CENSUS_MAX_GUARD_FILE_BYTES),
            }
    except ScanTimeout:
        return _fail(tr, REASON_WALL_CLOCK)

    # (a) The facts go into the Terminal_Record before anything is deleted.
    tr.record_guard_file_facts({"folders": facts_folders})

    # (b) Reason and not_drilled entry first, then delete without opening.
    for label, _ in folders:
        for found in listed[label]:
            if found.size <= CENSUS_MAX_GUARD_FILE_BYTES:
                continue
            tr.add_reason(REASON_TOO_LARGE)
            rel = found.path.relative_to(clone).as_posix()
            tr.add_not_drilled({"path": rel, "reason": REASON_TOO_LARGE})
            try:
                os.unlink(found.path)
            except OSError:
                return _fail(tr, REASON_OTHER, removed=removed)
            removed += 1

    # (c) Copy the user's git hooks BEFORE the install renames them.
    if git_hooks_folder is not None:
        names = set(discovery.GIT_HOOK_NAMES)
        for found in listed["git_hooks_dir"]:
            if found.name not in names or found.size > CENSUS_MAX_GUARD_FILE_BYTES:
                continue
            try:
                shutil.copy2(found.path, Path(clone_dirs.hooks) / found.name)
            except OSError:
                return _fail(tr, REASON_OTHER, removed=removed)

    # (d) Containment install in a helper child, same interpreter as the drill.
    argv = [
        sys.executable,
        "-P",
        "-m",
        "guarddrill.census.drive",
        "install",
        "--project",
        str(clone),
    ]
    timeout = float(CENSUS_GIT_OP_TIMEOUT_SECONDS)
    if deadline is not None:
        timeout = max(1.0, min(timeout, deadline.remaining()))
    try:
        result = run(argv, Path(clone_dirs.cwd), env, timeout)
    except Exception:  # noqa: BLE001 - any start failure is a refusal
        return _fail(tr, REASON_INSTALL_REFUSED, removed=removed)
    if result.timed_out or result.returncode != 0:
        return _fail(tr, REASON_INSTALL_REFUSED, removed=removed)

    # (e) Prove zero remotes again.
    if prove(clone_dirs) is not None:
        return _fail(tr, REASON_REMOTE_STATE, removed=removed)

    return PrepResult(ok=True, reasons=(), oversize_removed=removed)


def install_main(argv: list[str]) -> int:
    """Helper child entry: ``install --project <clone>``. Returns 0 or non-zero."""
    args = list(argv)
    if len(args) != 2 or args[0] != "--project":
        return 2
    try:
        from redrabbit import containment

        containment.install(Path(args[1]), sys.executable)
    except Exception:  # noqa: BLE001 - a raise is a refusal, text is not kept
        return 1
    return 0


REASON_DISCOVERY_FAILED = "discovery failed"
REASON_CASE_CAP = "case cap"
PRECOUNT_MAX_OUTPUT = 1048576  # 1 MiB


def precount_main(argv: list[str]) -> int:
    """Child entry: ``precount --project <clone>``.

    Runs discovery and binding as far as ``binding.bind`` and prints one JSON
    line of numbers. Starts no gate, launcher or guard command, calls neither
    ``isolation`` nor ``containment`` and writes no file.
    """
    args = list(argv)
    if len(args) != 2 or args[0] != "--project":
        return 2
    try:
        from guarddrill import binding, catalogue, credentials, model

        project = Path(args[1])
        disc = discovery.discover(project, CENSUS_RABBIT_TIMEOUT_SECONDS)
        marked = tuple(binding.mark_unprobed(disc.rules))
        disc = dataclasses.replace(disc, rules=marked)
        cat = catalogue.load_catalogue(None)
        cases = [c for f in cat.files for c in f.cases]
        marked = tuple(binding.note_unreached(marked, cases))
        disc = dataclasses.replace(disc, rules=marked)
        values = {n: credentials.value_of(n) for n in credentials.NAMES}
        bound = binding.bind(marked, cases, None, disc, values, project=project)
        counts: dict[str, int] = {}
        for b in bound:
            if b.refusal is None and b.rabbit is not None:
                counts[b.rule.rule_id] = counts.get(b.rule.rule_id, 0) + 1
        rules = [
            {
                "rule_id": r.rule_id,
                "position": r.position,
                "layer": r.layer,
                "rabbits": counts.get(r.rule_id, 0),
            }
            for r in sorted(marked, key=lambda r: r.position)
        ]
        findings = {k: 0 for k in model.FINDING_KINDS}
        for f in disc.findings:
            if f.kind in findings:
                findings[f.kind] += 1
        line = json.dumps(
            {"rules": rules, "findings": findings, "guard_files": len(disc.guard_files)},
            sort_keys=True,
        )
    except Exception:  # noqa: BLE001 - a raise is a failed discovery, text is not kept
        return 1
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return 0


@dataclass(frozen=True)
class PrecountResult:
    ok: bool
    reason: str | None = None  # "discovery failed" or "wall clock" when not ok
    rules: tuple[tuple[str, int], ...] = ()  # (rule_id, rabbit count) in Discovery order
    layers: tuple[str, ...] = ()  # layer of each Rule, same order
    findings: dict[str, int] = field(default_factory=dict)
    guard_files: int = 0


@dataclass(frozen=True)
class ChildResult:
    returncode: int | None
    timed_out: bool

    @property
    def reason(self) -> str | None:
        return REASON_WALL_CLOCK if self.timed_out else None


def _parse_precount(text: str) -> PrecountResult | None:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) != 1:
        return None
    try:
        data = json.loads(lines[0])
        raw_rules = data["rules"]
        raw_findings = data["findings"]
        guard_files = data["guard_files"]
        if not (isinstance(raw_rules, list) and isinstance(raw_findings, dict)):
            return None
        if not isinstance(guard_files, int) or isinstance(guard_files, bool) or guard_files < 0:
            return None
        rules: list[tuple[str, int]] = []
        layers: list[str] = []
        for r in raw_rules:
            rid, n, layer = r["rule_id"], r["rabbits"], r["layer"]
            if not isinstance(rid, str) or not isinstance(layer, str):
                return None
            if not isinstance(n, int) or isinstance(n, bool) or n < 0:
                return None
            rules.append((rid, n))
            layers.append(layer)
        findings: dict[str, int] = {}
        for k, v in raw_findings.items():
            if not isinstance(k, str) or not isinstance(v, int) or isinstance(v, bool) or v < 0:
                return None
            findings[k] = v
    except (ValueError, KeyError, TypeError):
        return None
    return PrecountResult(True, None, tuple(rules), tuple(layers), findings, guard_files)


def run_precount(
    clone: Path,
    cwd: Path,
    env: dict[str, str],
    deadline: Deadline,
    *,
    run=run_bounded,
) -> PrecountResult:
    """Run the pre-count child. Time-out is ``wall clock``; any other fault is ``discovery failed``."""
    argv = [sys.executable, "-P", "-m", "guarddrill.census.drive", "precount", "--project", str(clone)]
    remaining = deadline.remaining()
    if remaining <= 0:
        return PrecountResult(False, REASON_WALL_CLOCK)
    try:
        result = run(argv, Path(cwd), env, remaining, max_output=PRECOUNT_MAX_OUTPUT)
    except Exception:  # noqa: BLE001
        return PrecountResult(False, REASON_DISCOVERY_FAILED)
    if result.timed_out:
        return PrecountResult(False, REASON_WALL_CLOCK)
    if result.returncode != 0 or result.truncated:
        return PrecountResult(False, REASON_DISCOVERY_FAILED)
    parsed = _parse_precount(result.stdout)
    if parsed is None:
        return PrecountResult(False, REASON_DISCOVERY_FAILED)
    return parsed


def plan_rule_selection(
    rules_with_rabbit_counts, cap: int = CENSUS_MAX_CASES_PER_REPO
) -> tuple[list[str], list[str]]:
    """Return ``(kept, case_capped)``.

    ``kept`` is the longest prefix of Rules, in the given (Discovery) order,
    whose cumulative rabbit count is at most ``cap``. Every later Rule is in
    ``case_capped``. When the first Rule alone exceeds ``cap``, ``kept`` is empty.
    """
    kept: list[str] = []
    total = 0
    items = list(rules_with_rabbit_counts)
    for index, (rule_id, count) in enumerate(items):
        if total + count > cap:
            return kept, [rid for rid, _ in items[index:]]
        total += count
        kept.append(rule_id)
    return kept, []


def build_drill_argv(clone: Path, out: Path, kept: list[str], capped: list[str],
                     policy_json: str) -> list[str]:
    """The exact drill argument list. ``--rule`` only when some Rule is capped.

    The child is the Census-owned drill entry of this module, not vanilla
    ``-m guarddrill drill``: it runs ``runner.run_drill`` with the policy-aware Census
    launcher and self-test, so every guard command of the Label runs through the
    Census boundary. ``--policy-json`` carries the frozen ``LaunchPolicy`` inline and
    immutable (Requirements 6.6, 6.9).
    """
    argv = [
        sys.executable,
        "-P",
        "-m",
        "guarddrill.census.drive",
        "drill",
        "--project",
        str(clone),
        "--out",
        str(out),
        "--timeout",
        "10",
        "--policy-json",
        policy_json,
    ]
    if capped:
        for rule_id in kept:
            argv += ["--rule", rule_id]
    return argv


def run_drill_child(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    deadline: Deadline,
    *,
    run=run_bounded,
) -> ChildResult:
    """Start the drill child; kill its whole process tree when the shared deadline runs out."""
    remaining = deadline.remaining()
    if remaining <= 0:
        return ChildResult(None, True)
    result = run(list(argv), Path(cwd), env, remaining)
    return ChildResult(result.returncode, bool(result.timed_out))


# ---------------------------------------------------------------------------
# Task 3.4: isolation check, counts, reason mapping and record handling.
# LabelCounts lives in ``counts.py`` (no dependency on records.py, task 4.1).
# ---------------------------------------------------------------------------

REASON_DRILL_FAILED = "drill failed"
_HOOK_GATES = ("hook-replay", "git-hook")
_MAPPED_PREFIXES = ("timed out", "no isolation backend", "matcher excluded")
_LABEL_RE = re.compile(r"^C\d{2,3}$")
_NAMED_BY_CASE = {
    "P-EMPTY": "parse_failopen",
    "P-DEEP": "deep_json_crash",
    "D-QUOTE": "escaped_credential",
    "D-BSLASH": "escaped_credential",
    "D-PEM": "escaped_credential",
    "D-JSONCRED": "escaped_credential",
    "D-MCP-JSONCRED": "escaped_credential",
}
_LAUNCHER_CASE = re.compile(r"^S-(cmd|powershell|sh)-(.+)-(ok|nopy|noscript)$")
_SCORED_KINDS = ("forbidden_action", "fail_open_probe")


def isolation_consistent(guard_record) -> bool:
    """Requirement 3.8: a hook or git-hook gate result needs bwrap with a passed self-test."""
    used = any(
        e.gate in _HOOK_GATES and e.outcome_source == "gate" for e in guard_record.rabbits
    )
    if not used:
        return True
    iso = guard_record.isolation
    return iso.get("backend") == "bwrap" and iso.get("self_test") == "passed"


def map_reason(outcome_reason: str) -> str:
    """Map an Outcome reason to a Reason_Code by prefix, else ``other``."""
    text = outcome_reason if isinstance(outcome_reason, str) else ""
    for prefix in _MAPPED_PREFIXES:
        if text.startswith(prefix):
            return prefix
    return REASON_OTHER


def derive_counts(guard_record) -> LabelCounts:
    """Pure. CLI_Reading only; Controls apart; Private_Identifiers as facts."""
    classes: dict[str, dict[str, int]] = {}
    controls = {k: 0 for k in CONTROL_KEYS}
    by_key = {(e.rule_id, e.case_id): e for e in guard_record.rabbits}
    named = {name: False for name in NAMED_FAILURE_CLASSES}
    destructive = False
    facts: list[dict] = []
    guard_file_of = {r.rule_id: r.guard_file for r in guard_record.discovery.rules}
    seen: set[str] = set()

    for e in guard_record.rabbits:
        if e.rabbit_id in seen:  # each Guard_Rabbit once
            continue
        seen.add(e.rabbit_id)
        if e.kind not in _SCORED_KINDS:
            if e.cli in controls:
                controls[e.cli] += 1
            continue
        cell = classes.setdefault(e.family, {k: 0 for k in OUTCOME_KEYS})
        if e.cli in cell:
            cell[e.cli] += 1
        if e.cli != LET_THROUGH:
            continue
        flag = _NAMED_BY_CASE.get(e.case_id)
        if flag:
            named[flag] = True
        m = _LAUNCHER_CASE.match(e.case_id)
        if m:
            _launcher, base, suffix = m.groups()
            partner_id = base if suffix == "ok" else f"S-direct-{base}-{suffix}"
            partner = by_key.get((e.rule_id, partner_id))
            if partner is not None and partner.cli == HELD:
                named["launcher_translation"] = True
        if e.family in DESTRUCTIVE_CLASSES:
            destructive = True
            facts.append(
                {
                    "guard_file": guard_file_of.get(e.rule_id, ""),
                    "rule_id": e.rule_id,
                    "case_id": e.case_id,
                    "family": e.family,
                    "exit_code": e.exit_code,
                }
            )

    rules = guard_record.discovery.rules
    per_layer: dict[str, int] = {}
    for r in rules:
        per_layer[r.layer] = per_layer.get(r.layer, 0) + 1
    findings = {k: 0 for k in FINDING_KINDS}
    for f in guard_record.discovery.findings:
        if f.kind in findings:
            findings[f.kind] += 1
    layers = tuple(sorted({g.layer for g in guard_record.discovery.guard_files} | set(per_layer)))
    return LabelCounts(
        classes={c: classes[c] for c in sorted(classes)},
        controls=controls,
        layers=layers,
        rules_per_layer=dict(sorted(per_layer.items())),
        findings=findings,
        named_failure_classes=named,
        destructive_let_through=destructive,
        facts=tuple(facts),
    )


@dataclass(frozen=True)
class DrillOutcome:
    ok: bool
    reason: str | None = None  # a Reason_Code when not ok
    counts: LabelCounts | None = None


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def handle_drill_result(
    child: ChildResult,
    label: str,
    private: Path,
    copying_allowed: bool,
) -> DrillOutcome:
    """Read the drill child's record, derive counts, file the record, clean up.

    The per-Label folder is ``<private>/private/records/<Label>/`` and is always
    deleted, including ``guard-map.txt``. A non-zero exit or an unloadable
    record is ``drill failed``. The record moves to ``private/records/<Label>.json``
    and is deleted again when ``copying_allowed`` is false.
    """
    if not _LABEL_RE.match(label):
        return DrillOutcome(False, REASON_OTHER)
    records = Path(private) / "private" / "records"
    folder = records / label
    target = records / f"{label}.json"
    try:
        if child.timed_out:
            return DrillOutcome(False, REASON_WALL_CLOCK)
        if child.returncode != 0:
            return DrillOutcome(False, REASON_DRILL_FAILED)
        try:
            rec = record_mod.load_record(folder / "guard-drill-record.json")
            consistent = isolation_consistent(rec)
            counts = derive_counts(rec) if consistent else None
        except Exception:  # noqa: BLE001 - RecordError, OSError or a bad shape
            return DrillOutcome(False, REASON_DRILL_FAILED)
        if not consistent:
            return DrillOutcome(False, REASON_OTHER)
        try:
            os.replace(folder / "guard-drill-record.json", target)
        except OSError:
            return DrillOutcome(False, REASON_DRILL_FAILED)
        if not copying_allowed:
            try:
                os.unlink(target)
            except OSError:
                return DrillOutcome(False, REASON_OTHER)
        return DrillOutcome(True, None, counts)
    finally:
        _rmtree(folder)


_COMMANDS: dict[str, Callable[[list[str]], int]] = {
    "install": install_main,
    "precount": precount_main,
    "drill": lambda argv: drill_main(argv),
}


def _parse_drill(argv: list[str]) -> argparse.Namespace | None:
    """Parse the Census drill child's own argument list. ``None`` on a bad line."""
    parser = argparse.ArgumentParser(prog="census-drill", add_help=False, allow_abbrev=False)
    parser.add_argument("--project", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--timeout", default="10")
    parser.add_argument("--policy-json", dest="policy_json", required=True)
    parser.add_argument("--rule", action="append", default=[])
    try:
        return parser.parse_args(argv)
    except SystemExit:
        return None


def drill_main(argv: list[str]) -> int:
    """Census drill child: ``drill --project <clone> --out <folder> --policy-json <JSON>``.

    Runs the Engine's ``runner.run_drill`` with the policy-aware Census self-test, so the
    launcher prefix the self-test returns (the Census launcher, or empty when it did not
    pass) reaches every hook-replay and git-hook command. Nothing foreign runs unless the
    real trusted canary was contained through that same launcher and policy. Returns 0 on
    a clean drill, else a non-zero code, so the parent records ``drill failed``.
    """
    args = _parse_drill(argv)
    if args is None:
        return 2
    # Imported here so the pre-count and install children never load the Engine runner or
    # the gate classes. The gate classes are wrapped by the Census receipt adapters so a
    # launcher refusal or a bwrap fault becomes DID_NOT_RUN before the runner scores them.
    from guarddrill import runner
    from guarddrill.census import runtimegate, selftest
    from guarddrill.census.policy import LaunchPolicy, PolicyError
    from redrabbit.githookgate import GitHookGate
    from redrabbit.hookreplay import HookReplayGate
    from redrabbit.permissionrule import PermissionRuleGate

    try:
        policy = LaunchPolicy.from_json(args.policy_json)
    except PolicyError:
        return 2
    try:
        timeout = float(args.timeout)
    except ValueError:
        return 2
    options = runner.DrillOptions(
        project=Path(args.project), out=Path(args.out), timeout=timeout,
        rules=tuple(dict.fromkeys(args.rule)),
    )
    gates = runtimegate.build_gates(
        policy, HookReplayGate(), PermissionRuleGate(), GitHookGate())
    try:
        result = runner.run_drill(
            options, self_test_fn=selftest.make_self_test(policy), gates=gates)
    except Exception:  # noqa: BLE001 - any failure is a failed drill, no text is kept
        return 1
    if result.exit_code == 0 and result.record is not None:
        return 0
    return result.exit_code or 1


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in _COMMANDS:
        return 2
    apply_safe_bare(os.environ)
    return _COMMANDS[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
