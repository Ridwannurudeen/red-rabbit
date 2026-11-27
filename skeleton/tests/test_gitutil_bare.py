"""``git_bare`` reads a bare repository under ``safe.bareRepository=explicit``."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from _gitutil import git_bare, make_bare_remote, make_repo, remove_tree

EXPLICIT = {"GIT_CONFIG_PARAMETERS": "'safe.bareRepository=explicit'"}


def test_git_bare_works_under_safe_bare_repository_explicit():
    repo, _sha = make_repo({"f.txt": "one\n"})
    bare = make_bare_remote(repo)
    try:
        # Control: discovering the bare repository by working directory is refused.
        implicit = subprocess.run(
            ["git", "for-each-ref"], cwd=str(bare), capture_output=True,
            encoding="utf-8", errors="replace", env={**__import__("os").environ, **EXPLICIT},
        )
        assert implicit.returncode == 128, implicit.stderr
        proc = git_bare(bare, "for-each-ref", "--format=%(refname)", env=EXPLICIT)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout == ""
    finally:
        remove_tree(repo)
        remove_tree(bare)