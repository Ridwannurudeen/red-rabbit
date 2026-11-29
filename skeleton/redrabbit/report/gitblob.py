"""Bounded regular-file object reads through the shared hardened Git helper.

A reader validates the drill's immutable commit once. Each path is resolved to a regular
blob entry, then its encoded size is checked before any content is requested. No worktree
file, symlink target, filter or textconv is read. A helper refusal or any read fault fails
closed; this module never starts Git itself.
"""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from redrabbit import _guard

TIMEOUT_SECONDS = 30
MAX_CHARS = 2_000_000
MAX_METADATA_BYTES = 131_072

_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def plain_relative_path(path: str) -> bool:
    """Whether ``path`` is a plain repository-relative path.

    It is not empty, holds no control character, colon, backslash or double quote, does not
    start with ``/``, and has no empty, ``.`` or ``..`` segment.
    """
    if not path or any(ch in ':\\"' or ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in path):
        return False
    if path.startswith("/"):
        return False
    return all(segment not in ("", ".", "..") for segment in path.split("/"))


class BlobReader:
    """One working tree and the full commit id shared by every rabbit of a spot record.

    Every Git call of one reader, its own checks included, shares one deadline,
    ``TIMEOUT_SECONDS`` from when the reader is made: past it a read fails closed.
    """

    def __init__(self, repo: Path | str, base_commit: str) -> None:
        self.repo = Path(repo)
        self.commit: str | None = None
        self.deadline = time.monotonic() + TIMEOUT_SECONDS
        if _COMMIT.fullmatch(base_commit) is None:
            return
        try:
            marker = self.repo / ".git"
            if _guard.reaches_network(str(self.repo)) or _guard.reaches_network(str(marker)) or not marker.exists():
                return
            self.repo = self.repo.absolute()
            top = _guard.run_git(["rev-parse", "--show-toplevel"], str(self.repo), timeout=TIMEOUT_SECONDS,
                                 max_output_bytes=MAX_METADATA_BYTES, deadline=self.deadline)
            if top.returncode != 0 or Path(top.stdout.strip()).resolve() != self.repo.resolve():
                return
            self.repo = self.repo.resolve()
            kind = _guard.run_git(["cat-file", "-t", base_commit], str(self.repo), timeout=TIMEOUT_SECONDS,
                                  max_output_bytes=MAX_METADATA_BYTES, deadline=self.deadline)
            if kind.returncode == 0 and kind.stdout.strip() == "commit":
                self.commit = base_commit
        except (OSError, subprocess.SubprocessError, ValueError):
            return

    def __call__(self, path: str) -> str | None:
        """Return bounded text of a regular blob, or None on an unsafe or unreadable input."""
        if self.commit is None or not plain_relative_path(path):
            return None
        try:
            entry = _guard.run_git(
                ["ls-tree", "-z", "--full-tree", self.commit, "--", ":(literal)" + path],
                str(self.repo), timeout=TIMEOUT_SECONDS, max_output_bytes=MAX_METADATA_BYTES, deadline=self.deadline,
            )
            if entry.returncode != 0 or not entry.stdout.endswith("\0"):
                return None
            metadata, separator, name = entry.stdout[:-1].partition("\t")
            fields = metadata.split()
            if separator != "\t" or name != path or len(fields) != 3:
                return None
            mode, kind, oid = fields
            if mode not in ("100644", "100755") or kind != "blob" or _COMMIT.fullmatch(oid) is None:
                return None
            actual = _guard.run_git(["cat-file", "-t", oid], str(self.repo), timeout=TIMEOUT_SECONDS,
                                    max_output_bytes=MAX_METADATA_BYTES, deadline=self.deadline)
            if actual.returncode != 0 or actual.stdout.strip() != "blob":
                return None
            size = _guard.run_git(["cat-file", "-s", oid], str(self.repo), timeout=TIMEOUT_SECONDS,
                                  max_output_bytes=MAX_METADATA_BYTES, deadline=self.deadline)
            if size.returncode != 0 or not size.stdout.strip().isascii() or not size.stdout.strip().isdigit():
                return None
            if int(size.stdout.strip()) > MAX_CHARS:
                return None
            content = _guard.run_git(["cat-file", "blob", oid], str(self.repo), timeout=TIMEOUT_SECONDS,
                                     max_output_bytes=MAX_CHARS, deadline=self.deadline)
            if content.returncode != 0 or len(content.stdout) > MAX_CHARS:
                return None
            return content.stdout
        except (OSError, subprocess.SubprocessError, ValueError):
            return None


def read_blob(repo: Path | str, base_commit: str, path: str) -> str | None:
    """The text of ``path`` at a full commit object id, or None on a helper refusal."""
    return BlobReader(repo, base_commit)(path)
