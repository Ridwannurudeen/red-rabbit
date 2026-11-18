"""Headcount: the end-of-drill safety check.

Verifies that every worktree is gone, that no ref in the repository reaches a
rabbit, and that the number of rabbit records (minus any recorded as skipped because the baseline
was red) equals the planted counter.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from redrabbit.records import DrillRecord


class HeadcountError(RuntimeError):
    """Raised when the headcount finds a leftover worktree, leaked rabbit or count mismatch."""


@dataclass(frozen=True)
class HeadcountReport:
    planted_count: int
    counted_back_count: int
    leftover_worktrees: list[str]
    rabbit_refs: list[tuple[str, str]]


def _git(
    args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        shell=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _registered_worktrees(repo: Path) -> set[Path]:
    proc = _git(["worktree", "list", "--porcelain"], repo)
    found: set[Path] = set()
    if proc.returncode != 0:
        return found
    for line in proc.stdout.splitlines():
        if line.startswith("worktree "):
            found.add(Path(line[len("worktree "):]).resolve())
    return found


def _leftover_worktrees(repo: Path, drill: DrillRecord) -> list[str]:
    registered = _registered_worktrees(repo)
    leftover: list[str] = []
    for p in drill.worktree_paths:
        resolved = Path(p).resolve()
        if resolved in registered or resolved.exists():
            leftover.append(p)
    return leftover


def _start_points(repo: Path) -> list[tuple[str, str]]:
    """Return (ref name, commit sha) for HEAD, branches, tags and stash parents."""
    starts: list[tuple[str, str]] = []

    head = _git(["rev-parse", "--verify", "-q", "HEAD^{commit}"], repo)
    if head.returncode == 0 and head.stdout.strip():
        starts.append(("HEAD", head.stdout.strip()))

    refs = _git(
        [
            "for-each-ref",
            "--format=%(refname)%09%(objectname)",
            "refs/heads",
            "refs/tags",
        ],
        repo,
    )
    if refs.returncode == 0:
        for line in refs.stdout.splitlines():
            name, _, sha = line.partition("\t")
            if name and sha:
                commit = _git(["rev-parse", "--verify", "-q", f"{sha}^{{commit}}"], repo)
                if commit.returncode == 0 and commit.stdout.strip():
                    starts.append((name, commit.stdout.strip()))

    stashes = _git(["stash", "list", "--format=%H"], repo)
    if stashes.returncode == 0:
        for index, sha in enumerate(s for s in stashes.stdout.split() if s):
            label = f"stash@{{{index}}}"
            starts.append((label, sha))
            for parent, suffix in (("^2", "index"), ("^3", "untracked")):
                res = _git(["rev-parse", "--verify", "-q", f"{sha}{parent}"], repo)
                if res.returncode == 0 and res.stdout.strip():
                    starts.append((f"{label} ({suffix})", res.stdout.strip()))
    return starts


def _reachable(repo: Path, sha: str) -> list[str]:
    proc = _git(["rev-list", sha], repo)
    if proc.returncode != 0:
        return [sha]
    return proc.stdout.split() or [sha]


def _matching_rabbits(repo: Path, commit: str, patch_files: list[tuple[str, Path]]) -> list[str]:
    """Return rabbit ids whose patch applies in reverse against the commit's tree."""
    matches: list[str] = []
    # A private directory holds the index, so no other process can claim its name.
    with tempfile.TemporaryDirectory(prefix="redrabbit-index-") as index_dir:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(Path(index_dir) / "index")
        read = _git(["read-tree", f"{commit}^{{tree}}"], repo, env=env)
        if read.returncode != 0:
            return matches
        for rabbit_id, patch_file in patch_files:
            check = _git(
                ["apply", "--cached", "--check", "-R", str(patch_file)], repo, env=env
            )
            if check.returncode == 0:
                matches.append(rabbit_id)
    return matches


def _leaked_refs(repo: Path, drill: DrillRecord) -> list[tuple[str, str]]:
    rabbits = [r for r in drill.rabbits if r.patch.strip()]
    if not rabbits:
        return []

    tmp_dir = Path(tempfile.mkdtemp(prefix="redrabbit-headcount-"))
    patch_files: list[tuple[str, Path]] = []
    try:
        for n, rabbit in enumerate(rabbits):
            patch_path = tmp_dir / f"{n}.diff"
            with open(patch_path, "w", encoding="utf-8", newline="") as fh:
                fh.write(rabbit.patch)
            patch_files.append((rabbit.rabbit_id, patch_path))

        cache: dict[str, list[str]] = {}
        found: list[tuple[str, str]] = []
        for name, sha in _start_points(repo):
            hits: list[str] = []
            for commit in _reachable(repo, sha):
                if commit not in cache:
                    cache[commit] = _matching_rabbits(repo, commit, patch_files)
                for rabbit_id in cache[commit]:
                    if rabbit_id not in hits:
                        hits.append(rabbit_id)
            for rabbit_id in hits:
                if (name, rabbit_id) not in found:
                    found.append((name, rabbit_id))
        return found
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def run_headcount(repo: Path, drill: DrillRecord) -> HeadcountReport:
    """Run every headcount check; return the report or raise ``HeadcountError``."""
    repo = Path(repo)
    # Rabbits recorded as skipped (red baseline) were never expected to be planted.
    recorded = {r.rabbit_id for r in drill.rabbits}
    skipped = len(set(drill.skipped_rabbit_ids) & recorded)
    report = HeadcountReport(
        planted_count=drill.planted_count,
        counted_back_count=len(drill.rabbits) - skipped,
        leftover_worktrees=_leftover_worktrees(repo, drill),
        rabbit_refs=_leaked_refs(repo, drill),
    )

    problems: list[str] = []
    if report.leftover_worktrees:
        problems.append("leftover worktrees: " + ", ".join(report.leftover_worktrees))
    if report.rabbit_refs:
        problems.append(
            "refs reaching a rabbit: "
            + ", ".join(f"{ref} (rabbit {rid})" for ref, rid in report.rabbit_refs)
        )
    if report.planted_count != report.counted_back_count:
        problems.append(
            f"rabbit count mismatch: planted_count={report.planted_count}, "
            f"counted back={report.counted_back_count}"
        )
        for rabbit_id, reason in drill.plant_errors.items():
            problems.append(f"rabbit {rabbit_id} was not planted: {reason}")
    if problems:
        raise HeadcountError("headcount failed: " + "; ".join(problems))
    return report
