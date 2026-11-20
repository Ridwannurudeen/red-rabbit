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

from redrabbit import containment, live
from redrabbit.records import CodeRabbit, DrillRecord

LIMIT_TEXT = (
    "limit: the guarantee covers configured remotes and every local ref; a push by "
    "URL to a remote that is not configured cannot be detected locally, and neither "
    "can rabbit code that drops the hardened environment, pushes, and deletes what it "
    "pushed before the gate exits"
)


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
    """Return (name, commit sha) for every ref, every worktree HEAD and stash parents."""
    starts: list[tuple[str, str]] = []

    def add(name: str, obj: str) -> None:
        if not obj or set(obj) == {"0"}:
            return
        commit = _git(["rev-parse", "--verify", "-q", f"{obj}^{{commit}}"], repo)
        if commit.returncode == 0 and commit.stdout.strip():
            starts.append((name, commit.stdout.strip()))

    # Every ref in every namespace: heads, tags, remotes, notes, stash, keep/*, ...
    refs = _git(["for-each-ref", "--format=%(refname)%09%(objectname)"], repo)
    if refs.returncode == 0:
        for line in refs.stdout.splitlines():
            name, _, sha = line.partition("\t")
            if name and sha:
                add(name, sha)

    # The HEAD of every worktree, detached or not; the first entry is the main one.
    trees = _git(["worktree", "list", "--porcelain"], repo)
    if trees.returncode == 0:
        first = True
        current = ""
        for line in trees.stdout.splitlines():
            if line.startswith("worktree "):
                current = line[len("worktree "):]
            elif line.startswith("HEAD "):
                label = "HEAD" if first else f"HEAD of worktree {current}"
                add(label, line[len("HEAD "):].strip())
                first = False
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
    rabbits = [r for r in drill.rabbits if isinstance(r, CodeRabbit) and r.patch.strip()]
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


def _containment_problems(repo: Path, drill: DrillRecord) -> list[str]:
    """Live list, containment and remote checks; each problem names what it found."""
    problems: list[str] = []
    state = live.read_live(repo)
    if state.state == "unreadable":
        problems.append("live list unreadable: " + "; ".join(state.items))
    elif state.state == "live":
        problems.append("live list not empty: " + ", ".join(state.items))
    try:
        containment.verify(repo)
    except containment.ContainmentError as exc:
        problems.append(f"containment invalid: {exc}")
    try:
        fresh = containment.snapshot_remotes(repo, names=drill.remote_snapshot.keys())
    except containment.ContainmentError as exc:
        problems.append(f"remote check failed: {exc}")
    else:
        changed = containment.diff_remotes(drill.remote_snapshot, fresh)
        if changed:
            problems.append("remotes changed since the drill started: " + ", ".join(changed))
    if problems:
        problems.append(LIMIT_TEXT)
    return problems


def run_headcount(repo: Path, drill: DrillRecord) -> HeadcountReport:
    """Run every headcount check; return the report or raise ``HeadcountError``."""
    repo = Path(repo)
    # Rabbits recorded as skipped (red baseline) were never expected to be planted.
    code_ids = {r.rabbit_id for r in drill.rabbits if isinstance(r, CodeRabbit)}
    skipped = len(set(drill.skipped_rabbit_ids) & code_ids)
    report = HeadcountReport(
        planted_count=drill.planted_count,
        counted_back_count=len(code_ids) - skipped,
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
    problems.extend(_containment_problems(repo, drill))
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
