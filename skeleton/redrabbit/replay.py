"""Replay: run stored rabbit diffs through the seeded pytest gate.

``replay`` plants each ``.diff`` in a throwaway worktree, records what the gate
said, writes a drill record and finishes with the headcount.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from redrabbit import containment, guardscratch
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
        stdin=subprocess.DEVNULL,  # never inherit the MCP protocol pipe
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


def _patch_id(repo: Path, diff_text: str, name: str) -> str:
    """First field of ``git patch-id --stable`` for the diff, computed on its exact bytes."""
    proc = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=str(repo),
        shell=False,
        input=diff_text.encode("utf-8"),
        capture_output=True,
        text=False,
    )
    fields = proc.stdout.decode("utf-8", errors="replace").split()
    if proc.returncode != 0 or not fields:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(
            f"{name}: git patch-id produced no id; the diff must be in 'git diff' "
            f"format with a 'diff --git' header {stderr}".rstrip()
        )
    return fields[0]


def _load_rabbits(diff_folder: Path, repo: Path) -> list[tuple[Rabbit, str]]:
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
        if isinstance(data, dict) and data.get("kind") == "guard":
            raise ValueError(
                f"{json_path.name}: a guard rabbit cannot be replayed from a diff folder"
            )
        if isinstance(data, dict):
            patch_id = _patch_id(repo, diff_text, diff_path.name)
            declared = data.get("patch_id")
            if isinstance(declared, str) and declared and declared != patch_id:
                raise ValueError(
                    f"{json_path.name}: patch_id {declared!r} does not match "
                    f"git patch-id {patch_id!r} of {diff_path.name}"
                )
            data = {**data, "patch": diff_text, "patch_id": patch_id}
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


def _cleanup(ledger: DrillLedger, repo: Path) -> None:
    """Remove and prune every worktree the drill created, even one already deleted on disk."""
    manager = WorktreeManager()
    for p in ledger.worktree_paths:
        manager.remove(Path(p), repo)


def _output_exclusion(repo: Path, out: Path) -> list[str]:
    """Repository-relative path of the drill's output folder, when it lies inside ``repo``.

    When the output file sits directly in the repository root, only that file is left out.
    """
    try:
        rel = Path(os.path.abspath(out)).resolve().relative_to(Path(os.path.abspath(repo)).resolve())
    except (ValueError, OSError):
        return []
    parent = rel.parent
    return [(rel if parent == Path(".") else parent).as_posix()]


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

    # Containment must already be installed by a human; replay never installs it.
    containment.verify(repo)
    sha = _resolve_commit(repo, base_commit)
    rabbits = _load_rabbits(diff_folder, repo)
    # Remote refs before the first worktree exists; raises when a remote cannot be queried.
    remote_snapshot = containment.snapshot_remotes(repo)
    # The repository's files before the first worktree exists, without the drill's output.
    excluded = _output_exclusion(repo, out)
    repo_files_sha256 = guardscratch.snapshot_sha256(
        guardscratch.repo_files_snapshot(repo, excluded))

    started_at = datetime.now(timezone.utc).isoformat()
    ledger = DrillLedger(watch_exclude=list(excluded))
    answers: dict[tuple[str, str, int], GateAnswer] = {}
    try:
        for arm in ARMS:
            for seed in seeds:
                results = run_gate_with_baseline(repo, sha, arm, seed, rabbits, ledger)
                for rabbit_id, answer in results.items():
                    answers[(rabbit_id, arm, seed)] = answer
    finally:
        _cleanup(ledger, repo)

    # No spec file exists in a replay: spec_file is the diff folder and spec_hash is
    # the SHA-256 of the diff texts in lexicographic file-name order, joined by "\n".
    spec_hash = hashlib.sha256(
        "\n".join(text for _, text in rabbits).encode("utf-8")
    ).hexdigest()
    # planted_count is the number of distinct rabbits whose patch really applied.
    # A rabbit whose patch failed stays in ``rabbits`` and is listed in plant_errors,
    # so the headcount sees the gap. Rabbits skipped by a red baseline are listed
    # separately because they were never meant to be planted.
    skipped = [
        r.rabbit_id
        for r, _ in rabbits
        if r.rabbit_id in ledger.skipped_ids
        and r.rabbit_id not in ledger.planted_ids
        and r.rabbit_id not in ledger.plant_errors
    ]
    record = DrillRecord(
        base_commit=sha,
        spec_file=str(diff_folder),
        spec_hash=spec_hash,
        rabbits=[r for r, _ in rabbits],
        answers=answers,
        baseline_answers=dict(ledger.baseline_answers),
        worktree_paths=list(ledger.worktree_paths),
        planted_count=ledger.planted_count,
        started_at=started_at,
        ended_at=datetime.now(timezone.utc).isoformat(),
        commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0],
        pytest_version=_version("pytest"),
        hypothesis_version=_version("hypothesis"),
        git_version=_git_version(repo),
        reviewer_answers_present=False,
        plant_errors=dict(ledger.plant_errors),
        skipped_rabbit_ids=skipped,
        remote_snapshot=remote_snapshot,
        repo_files_sha256=repo_files_sha256,
        repo_files_excluded=list(excluded),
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
    from redrabbit import drillcmd, rendercmd

    drillcmd.add_subparsers(sub)
    try:
        from redrabbit.planter import cli as plantcli
    except ModuleNotFoundError as exc:
        if exc.name not in ("redrabbit.planter", "redrabbit.planter.cli"):
            raise
        plantcli = None
    if plantcli is not None:
        plantcli.add_subparsers(sub)
    args = parser.parse_args(argv)

    if args.command == "drill":
        return drillcmd.run_drill(args)
    if args.command == "plant":
        return plantcli.run_plant(args)
    if args.command == "render":
        return rendercmd.run_render(args)

    try:
        record, report = replay(
            args.repo, args.base_commit, args.diff_folder, args.seeds, args.out
        )
    except containment.ContainmentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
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
