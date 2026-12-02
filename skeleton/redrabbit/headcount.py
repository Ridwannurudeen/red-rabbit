"""Headcount: the end-of-drill safety check.

Verifies that every worktree is gone, that no ref in the repository reaches a
rabbit, and that the number of rabbit records (minus any recorded as skipped because the baseline
was red) equals the planted counter.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from redrabbit import _guard, containment, guardscratch, live, procguard
from redrabbit.records import CodeRabbit, DrillRecord

# Word for word the guarantee of containment AC-41; the README quotes it unchanged.
LIMIT_TEXT = (
    "limit: containment checks every local ref, every reflog, the pseudo-refs and the "
    "final state of every configured remote; a push by URL to an unconfigured remote, and rabbit code that drops the "
    "hardened environment, pushes, and deletes what it pushed before the gate exits, "
    "are not detectable locally; a process launched through a system service under "
    "another account cannot be attributed to the run; a process started through any other "
    "service or broker (on Windows all but WMI and the Task Scheduler; on Linux any broker "
    "reached through a filesystem socket outside /run, for example a tmux or editor server "
    "under /tmp or the home folder) is not "
    "seen and the run keeps its verdict; a process that WMI or the Task Scheduler started "
    "and that cannot be proven to belong to the run is left "
    "running and the run is answered DID_NOT_RUN; Windows task host processes started by the "
    "Task Scheduler are not counted, and the before-and-after file check still covers what "
    "they could write to the repository; every run compares the real repository's "
    "files before and after, and the headcount compares them with the record made when the "
    "drill started; a write after the last file check is not detected"
)


class HeadcountError(RuntimeError):
    """Raised when the headcount finds a leftover worktree, leaked rabbit or count mismatch."""


@dataclass(frozen=True)
class HeadcountReport:
    planted_count: int
    counted_back_count: int
    leftover_worktrees: list[str]
    rabbit_refs: list[tuple[str, str]]


def _answered(proc: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    """``proc``, unless the guard refused it: a refusal is no answer, so it raises ``HeadcountError``."""
    if isinstance(proc, _guard.GitRefused):
        raise HeadcountError(f"headcount failed: git {' '.join(proc.args[1:])} was {proc.stderr.strip()}")
    return proc


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return _answered(_guard.run_git(args, str(cwd)))


def _registered_worktrees(repo: Path) -> set[Path]:
    proc = _checked(["worktree", "list", "--porcelain"], repo, "worktree list")
    found: set[Path] = set()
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


_COMMIT_PSEUDO_REFS = ("ORIG_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_HEAD")
_FILE_PSEUDO_REFS = ("MERGE_HEAD", "FETCH_HEAD")  # may hold several lines, one sha each
_HEX = frozenset("0123456789abcdef")


def _checked(args: list[str], repo: Path, what: str) -> subprocess.CompletedProcess:
    """Run git and raise ``HeadcountError`` on a non-zero exit: no answer is not a pass."""
    proc = _git(args, repo)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise HeadcountError(
            f"headcount failed: {what} failed (git {' '.join(args)} exited "
            f"{proc.returncode}): {detail}"
        )
    return proc


def _worktree_scopes(repo: Path) -> list[tuple[str, str, Path]]:
    """Return (label suffix, ref prefix, admin dir) for the main worktree and every linked one."""
    common = _checked(
        ["rev-parse", "--path-format=absolute", "--git-common-dir"], repo, "reading the git dir"
    ).stdout.strip()
    common_dir = Path(common)
    scopes = [("", "", common_dir)]
    admin = common_dir / "worktrees"
    if admin.is_dir():
        for entry in sorted(admin.iterdir(), key=lambda p: p.name):
            if entry.is_dir():
                scopes.append((f" of worktree {entry.name}", f"worktrees/{entry.name}/", entry))
    return scopes


def _file_shas(path: Path) -> list[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise HeadcountError(f"headcount failed: cannot read {path}: {exc}") from exc
    shas = []
    for line in lines:
        token = line.split("\t", 1)[0].split(" ", 1)[0].strip().lower()
        if len(token) in (40, 64) and set(token) <= _HEX:
            shas.append(token)
    return shas


def _start_points(repo: Path) -> list[tuple[str, str]]:
    """Return (name, commit sha) for everything that can still name a commit.

    That is every ref, every worktree HEAD, every stash and its parents, every
    entry of every reflog (each ref's and each worktree HEAD's), and the
    pseudo-refs ``ORIG_HEAD``, ``CHERRY_PICK_HEAD``, ``REVERT_HEAD``,
    ``BISECT_HEAD``, ``MERGE_HEAD`` and ``FETCH_HEAD`` of every worktree. A
    commit that a ``reset`` took off every branch is still held by these, and
    ``git push origin ORIG_HEAD:main`` would publish it. A git call that fails
    raises ``HeadcountError``: a walk with no start points must not pass.
    """
    starts: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, obj: str) -> None:
        if not obj or set(obj) == {"0"}:
            return
        commit = _git(["rev-parse", "--verify", "-q", f"{obj}^{{commit}}"], repo)
        sha = commit.stdout.strip()
        if commit.returncode == 0 and sha and (name, sha) not in seen:
            seen.add((name, sha))
            starts.append((name, sha))

    # Every ref in every namespace: heads, tags, remotes, notes, stash, keep/*, ...
    refs = _checked(
        ["for-each-ref", "--format=%(refname)%09%(objectname)"], repo, "for-each-ref"
    )
    ref_names: list[str] = []
    for line in refs.stdout.splitlines():
        name, _, sha = line.partition("\t")
        if name and sha:
            ref_names.append(name)
            add(name, sha)

    # The HEAD of every worktree, detached or not; the first entry is the main one.
    trees = _checked(["worktree", "list", "--porcelain"], repo, "worktree list")
    first = True
    current = ""
    for line in trees.stdout.splitlines():
        if line.startswith("worktree "):
            current = line[len("worktree "):]
        elif line.startswith("HEAD "):
            label = "HEAD" if first else f"HEAD of worktree {current}"
            add(label, line[len("HEAD "):].strip())
            first = False
    stashes = _checked(["stash", "list", "--format=%H"], repo, "stash list")
    for index, sha in enumerate(s for s in stashes.stdout.split() if s):
        label = f"stash@{{{index}}}"
        add(label, sha)
        for parent, suffix in (("^2", "index"), ("^3", "untracked")):
            res = _git(["rev-parse", "--verify", "-q", f"{sha}{parent}"], repo)
            if res.returncode == 0 and res.stdout.strip():
                add(f"{label} ({suffix})", res.stdout.strip())

    # Every reflog entry: each ref's log, and the HEAD log of every worktree.
    scopes = _worktree_scopes(repo)
    logs = [(f"reflog of {name}", name) for name in ref_names]
    logs += [(f"reflog of HEAD{label}", f"{prefix}HEAD") for label, prefix, _ in scopes]
    for label, ref in logs:
        out = _checked(["reflog", "show", "--format=%H", ref, "--"], repo, f"reading the {label}")
        for sha in out.stdout.split():
            add(label, sha)

    # Pseudo-refs, read in the common git dir and in every linked worktree.
    for label, prefix, admin in scopes:
        for pseudo in _COMMIT_PSEUDO_REFS:
            res = _git(["rev-parse", "--verify", "-q", f"{prefix}{pseudo}"], repo)
            if res.returncode == 0 and res.stdout.strip():
                add(f"{pseudo}{label}", res.stdout.strip())
        for pseudo in _FILE_PSEUDO_REFS:
            for sha in _file_shas(admin / pseudo):
                add(f"{pseudo}{label}", sha)
    return starts


def _tree_points(repo: Path) -> list[tuple[str, str]]:
    """Return (name, tree sha) for ``AUTO_MERGE`` in every worktree; it names a tree, not a commit."""
    points: list[tuple[str, str]] = []
    for label, prefix, _ in _worktree_scopes(repo):
        res = _git(["rev-parse", "--verify", "-q", f"{prefix}AUTO_MERGE^{{tree}}"], repo)
        if res.returncode == 0 and res.stdout.strip():
            points.append((f"AUTO_MERGE{label}", res.stdout.strip()))
    return points

def _reachable(repo: Path, sha: str) -> list[str]:
    proc = _git(["rev-list", sha], repo)
    if proc.returncode != 0:
        return [sha]
    return proc.stdout.split() or [sha]


def _matching_rabbits(repo: Path, commit: str, patch_files: list[tuple[str, Path]]) -> list[str]:
    """Return rabbit ids whose patch applies in reverse against the tree of ``commit``.

    ``commit`` may also name a tree (``AUTO_MERGE``); ``<tree>^{tree}`` is the tree itself.
    Only ``apply`` exit 1 (the patch does not apply) is a miss: a tree that cannot be
    read, any other exit and every guard refusal raise ``HeadcountError``.
    """
    matches: list[str] = []
    # A private directory holds the index, so no other process can claim its name.
    with tempfile.TemporaryDirectory(prefix="redrabbit-index-") as index_dir:
        index = str(Path(index_dir) / "index")
        read = _answered(_guard.run_git_write(["read-tree", f"{commit}^{{tree}}"], str(repo), index_file=index))
        if read.returncode != 0:
            raise HeadcountError(f"headcount failed: cannot read the tree of {commit}: {read.stderr.strip()}")
        for rabbit_id, patch_file in patch_files:
            check = _answered(_guard.run_git_write(
                ["apply", "--cached", "--check", "-R", str(patch_file)], str(repo), index_file=index
            ))
            if check.returncode == 0:
                matches.append(rabbit_id)
            elif check.returncode != 1:
                raise HeadcountError(
                    f"headcount failed: git apply --check of rabbit {rabbit_id} against {commit} exited "
                    f"{check.returncode}: {check.stderr.strip()}"
                )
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
        walked: dict[str, list[str]] = {}
        found: list[tuple[str, str]] = []
        for name, sha in _start_points(repo):
            hits: list[str] = []
            if sha not in walked:
                walked[sha] = _reachable(repo, sha)
            for commit in walked[sha]:
                if commit not in cache:
                    cache[commit] = _matching_rabbits(repo, commit, patch_files)
                for rabbit_id in cache[commit]:
                    if rabbit_id not in hits:
                        hits.append(rabbit_id)
            for rabbit_id in hits:
                if (name, rabbit_id) not in found:
                    found.append((name, rabbit_id))
        for name, tree in _tree_points(repo):
            for rabbit_id in _matching_rabbits(repo, tree, patch_files):
                if (name, rabbit_id) not in found:
                    found.append((name, rabbit_id))
        return found
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _containment_problems(repo: Path, drill: DrillRecord) -> list[str]:
    """Live list, containment and remote checks; each problem names what it found."""
    problems: list[str] = []
    for escape in procguard.take_escapes():
        problems.append(f"containment failure during a gate run: {escape}")
    state = live.read_live(repo)
    if state.state == "unreadable":
        problems.append("live list unreadable: " + "; ".join(state.items))
    elif state.state == "live":
        problems.append("live list not empty: " + ", ".join(state.items) + ". If no run is active, a crashed "
                        f"run left them; clear them with: python -m redrabbit containment recover {repo}")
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
    if drill.repo_files_sha256:
        now = guardscratch.snapshot_sha256(
            guardscratch.repo_files_snapshot(repo, drill.repo_files_excluded))
        if now != drill.repo_files_sha256:
            problems.append("the drill repository's files changed since the drill started")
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
