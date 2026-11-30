"""Record what a drill drilled, for the privacy rule of the report (Requirement 15.13).

``python -m redrabbit.tracked --repo <worktree> --record <drill-record.json>`` writes the
Privacy_Sidecar next to the record. It holds:

* the Tracked_List: ``git ls-tree -r -z --name-only <base_commit>`` in the target repository;
* the Identifier_Set: each Python NAME that ``tokenize`` reads from a tracked ``.py`` file at
  ``<base_commit>`` and from the patches of the record.

The sidecar is keyed by the sha256 of the record, so a record that was edited needs a new one.
This module is the only place that runs git for the privacy rule. The report never does: it only
looks names up in the two lists. Argument lists only, ``shell`` never, UTF-8 with replacement.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tokenize
from collections.abc import Iterable
from pathlib import Path

from redrabbit.report.privacyfile import SIDECAR_FORMAT, sidecar_path

GIT_TIMEOUT = 60
MAX_SOURCE_FILES = 5000
MAX_SOURCE_BYTES = 2_000_000


class TrackedError(Exception):
    """git could not list or read the target repository."""


def _git(repo: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise TrackedError(f"git {args[0]} did not run: {exc}") from exc
    if done.returncode != 0:
        raise TrackedError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def list_tracked(repo: Path, base_commit: str) -> list[str]:
    """The tracked paths of ``base_commit`` in ``repo``, ``/`` separated."""
    output = _git(repo, "ls-tree", "-r", "-z", "--name-only", base_commit)
    return sorted(path for path in output.split("\0") if path)


def names_in(text: str) -> set[str]:
    """The NAME tokens of ``text``. A source that stops tokenizing keeps the names read so far and is
    then read line by line, so a patch (which is not a module) still gives its names."""
    found: set[str] = set()

    def read(source: str) -> bool:
        try:
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if token.type == tokenize.NAME:
                    found.add(token.string)
        except (tokenize.TokenError, SyntaxError, ValueError):
            return False
        return True

    if not read(text):
        for line in text.splitlines():
            read(line + "\n")
    return found


def identifiers_of(repo: Path, base_commit: str, tracked: Iterable[str], patches: Iterable[str]) -> list[str]:
    found: set[str] = set()
    sources = [path for path in tracked if path.endswith(".py")][:MAX_SOURCE_FILES]
    for path in sources:
        try:
            text = _git(repo, "show", f"{base_commit}:{path}")
        except TrackedError:
            continue
        if len(text) <= MAX_SOURCE_BYTES:
            found |= names_in(text)
    for patch in patches:
        found |= names_in(patch)
    return sorted(found)


def sidecar_text(record_sha256: str, tracked: list[str], identifiers: list[str]) -> str:
    document = {
        "format": SIDECAR_FORMAT,
        "identifiers": identifiers,
        "record_sha256": record_sha256,
        "tracked_paths": tracked,
    }
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def write_sidecar(record_path: Path, repo: Path) -> Path:
    """Write the Privacy_Sidecar of the drill record at ``record_path``; return its path."""
    from redrabbit.records import drill_record_from_dict

    record_path = Path(record_path)
    data = record_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    record = drill_record_from_dict(json.loads(data.decode("utf-8")))
    tracked = list_tracked(Path(repo), record.base_commit)
    patches = [getattr(rabbit, "patch", "") for rabbit in record.rabbits]
    identifiers = identifiers_of(Path(repo), record.base_commit, tracked, patches)
    target = sidecar_path(record_path, digest[:12])
    target.write_text(sidecar_text(digest, tracked, identifiers), encoding="utf-8", newline="\n")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m redrabbit.tracked",
        description="Write the Privacy_Sidecar (tracked paths and identifiers) of a drill record.",
        allow_abbrev=False,
    )
    parser.add_argument("--repo", required=True, metavar="FOLDER", help="the repository that the drill drilled")
    parser.add_argument("--record", required=True, metavar="FILE", help="the drill-record.json")
    args = parser.parse_args(argv)
    try:
        target = write_sidecar(Path(args.record), Path(args.repo))
    except (OSError, ValueError, KeyError, TypeError, TrackedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(target.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
