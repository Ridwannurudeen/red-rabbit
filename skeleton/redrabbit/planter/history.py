"""History check: does a candidate diff already live in the repository's history?

``run_headcount`` raises when the reverse of any rabbit patch applies to a commit
that a ref, reflog entry, stash or pseudo-ref can still reach, or to an
``AUTO_MERGE`` tree. That discards every proven rabbit of the run. This module
runs the same walk (the headcount's own ``_start_points``, ``_reachable``,
``_tree_points`` and ``_matching_rabbits``) before any rabbit is kept, in one
batch for the candidates of a promise, and caches what it learns for the run.
``headcount.py`` is not edited.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

from redrabbit import headcount


class HistoryIndex:
    """Answers, per diff, which refs or commits already hold it.

    The start points, the tree points and the commits behind each start point
    are read once. Whether a diff matches a commit is remembered by the commit
    and the diff's digest, so a diff that was asked about is never run again.
    """

    def __init__(self, repo: Path) -> None:
        self._repo = Path(repo)
        self._starts: list[tuple[str, str]] | None = None
        self._trees: list[tuple[str, str]] | None = None
        self._walked: dict[str, list[str]] = {}
        # (commit or tree sha, diff digest) -> does the reverse of the diff apply there
        self._matches: dict[tuple[str, str], bool] = {}

    def find(self, diffs: Mapping[str, str]) -> dict[str, list[tuple[str, str]]]:
        """Return, for each diff id that is already held, a list of (ref name, commit).

        For an ``AUTO_MERGE`` tree the second item is the tree sha. A diff that is
        held nowhere has no key in the result. A git failure raises
        ``HeadcountError`` like the headcount: no answer is not a pass.
        """
        diffs = {k: v for k, v in diffs.items() if v.strip()}
        if not diffs:
            return {}
        if self._starts is None:
            self._starts = headcount._start_points(self._repo)
        if self._trees is None:
            self._trees = headcount._tree_points(self._repo)

        digests = {k: hashlib.sha256(v.encode("utf-8")).hexdigest() for k, v in diffs.items()}
        by_commit: dict[str, list[str]] = {}
        point_commits: list[tuple[str, list[str]]] = []
        for name, sha in self._starts:
            if sha not in self._walked:
                self._walked[sha] = headcount._reachable(self._repo, sha)
            point_commits.append((name, self._walked[sha]))
        for _name, commits in point_commits:
            for commit in commits:
                by_commit.setdefault(commit, [])
        tree_commits = [tree for _name, tree in self._trees]
        for tree in tree_commits:
            by_commit.setdefault(tree, [])

        tmp_dir = Path(tempfile.mkdtemp(prefix="redrabbit-history-"))
        try:
            patch_files: dict[str, Path] = {}
            for n, (key, text) in enumerate(diffs.items()):
                path = tmp_dir / f"{n}.diff"
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                patch_files[key] = path
            for commit in by_commit:
                todo = [
                    (key, patch_files[key])
                    for key in diffs
                    if (commit, digests[key]) not in self._matches
                ]
                if not todo:
                    continue
                hit = set(headcount._matching_rabbits(self._repo, commit, todo))
                for key, _path in todo:
                    self._matches[(commit, digests[key])] = key in hit
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        found: dict[str, list[tuple[str, str]]] = {}

        def note(key: str, name: str, where: str) -> None:
            holders = found.setdefault(key, [])
            if (name, where) not in holders:
                holders.append((name, where))

        for name, commits in point_commits:
            for commit in commits:
                for key in diffs:
                    if self._matches[(commit, digests[key])]:
                        note(key, name, commit)
        for name, tree in self._trees:
            for key in diffs:
                if self._matches[(tree, digests[key])]:
                    note(key, name, tree)
        return found
