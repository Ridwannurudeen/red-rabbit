"""Shared helpers for tests that need a real temporary git repository."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

_real_run = subprocess.run


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return _real_run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def make_repo(files: dict[str, str | bytes]) -> tuple[Path, str]:
    """Create a repo in the system temp dir with one commit; return (path, sha)."""
    repo = Path(tempfile.mkdtemp(prefix="rr-test-repo-"))
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "T")
    git(repo, "config", "core.autocrlf", "false")
    for name, data in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo, git(repo, "rev-parse", "HEAD").stdout.strip()
