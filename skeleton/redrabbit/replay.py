"""Replay: run stored rabbit diffs through the seeded pytest gate.

``replay`` plants each ``.diff`` in a throwaway worktree, records what the gate
said, writes a drill record and finishes with the headcount.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from redrabbit.drill import DrillLedger, run_gate_with_baseline
from redrabbit.headcount import HeadcountError, HeadcountReport, run_headcount
from redrabbit.records import (
    DrillRecord,
    GateAnswer,
    Rabbit,
    drill_record_from_dict,
    drill_record_to_dict,
    rabbit_from_dict,
)
from redrabbit.worktree import WorktreeManager

ARMS = ("examples", "full")


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )


def _resolve_commit(repo: Path, commit: str) -> str:
    proc = _git(["rev-parse", "--verify", f"{commit}^{{commit}}"], repo)
    sha = proc.stdout.strip()
    if proc.returncode != 0 or not sha:
        raise ValueError(f"cannot resolve base commit {commit!r}: {proc.stderr.strip()}")
    return sha


def _load_rabbits(diff_folder: Path) -> list[tuple[Rabbit, str]]:
    if not diff_folder.is_dir():
        raise ValueError(f"diff folder does not exist: {diff_folder}")
    loaded: list[tuple[Rabbit, str]] = []
    for diff_path in sorted(diff_folder.glob("*.diff"), key=lambda p: p.name):
        json_path = diff_path.with_suffix(".json")
        if not json_path.is_file():
            raise ValueError(f"no rabbit record {json_path.name} for {diff_path.name}")
        with open(diff_path, encoding="utf-8", newline="") as fh:
            diff_text = fh.read()
        with open(json_path, encoding="utf-8") as fh:
            try:
                data = json.load(fh)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{json_path.name}: invalid JSON: {exc}") from exc
        if isinstance(data, dict):
            data = {**data, "patch": diff_text}
        loaded.append((rabbit_from_dict(data), diff_text))
    return loaded


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "unknown"


def _git_version(repo: Path) -> str:
    proc = _git(["--version"], repo)
    return proc.stdout.strip() or "unknown"


def _cleanup(ledger: DrillLedger) -> None:
    manager = WorktreeManager()
    for p in ledger.worktree_paths:
        if Path(p).exists():
            manager.remove(Path(p))


def replay(
    repo: Path,
    base_commit: str,
    diff_folder: Path,
    seeds: list[int],
    out: Path,
) -> tuple[DrillRecord, HeadcountReport]:
    repo = Path(repo)
    diff_folder = Path(diff_folder)
    out = Path(out)

    sha = _resolve_commit(repo, base_commit)
    rabbits = _load_rabbits(diff_folder)

    started_at = datetime.now(timezone.utc).isoformat()
    ledger = DrillLedger()
    answers: dict[tuple[str, str, int], GateAnswer] = {}
    try:
        for arm in ARMS:
            for seed in seeds:
                results = run_gate_with_baseline(repo, sha, arm, seed, rabbits, ledger)
                for rabbit_id, answer in results.items():
                    answers[(rabbit_id, arm, seed)] = answer
    finally:
        _cleanup(ledger)

    spec_hash = hashlib.sha256(
        "\n".join(text for _, text in rabbits).encode("utf-8")
    ).hexdigest()
    # Every rabbit loaded from the folder is one planted record; the ledger's own
    # counter is per mutant worktree, so it grows with arms and seeds.
    record = DrillRecord(
        base_commit=sha,
        spec_file=str(diff_folder),
        spec_hash=spec_hash,
        rabbits=[r for r, _ in rabbits],
        answers=answers,
        baseline_answers=dict(ledger.baseline_answers),
        worktree_paths=list(ledger.worktree_paths),
        planted_count=len(rabbits),
        started_at=started_at,
        ended_at=datetime.now(timezone.utc).isoformat(),
        commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0],
        pytest_version=_version("pytest"),
        hypothesis_version=_version("hypothesis"),
        git_version=_git_version(repo),
        reviewer_answers_present=False,
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(drill_record_to_dict(record), fh, indent=2)

    with open(out, encoding="utf-8") as fh:
        stored = drill_record_from_dict(json.load(fh))
    report = run_headcount(repo, stored)
    return stored, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="redrabbit")
    sub = parser.add_subparsers(dest="command", required=True)
    rp = sub.add_parser("replay", help="replay stored rabbit diffs through the gate")
    rp.add_argument("repo", type=Path)
    rp.add_argument("base_commit")
    rp.add_argument("diff_folder", type=Path)
    rp.add_argument("--seeds", type=int, nargs="+", default=[0])
    rp.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        record, report = replay(
            args.repo, args.base_commit, args.diff_folder, args.seeds, args.out
        )
    except HeadcountError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"replay complete: {len(record.rabbits)} rabbits, "
        f"{len(record.answers)} answers, record written to {args.out}"
    )
    return 0
