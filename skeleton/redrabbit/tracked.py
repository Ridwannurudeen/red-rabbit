"""Record what a drill drilled, for the privacy rule of the report (Requirement 15.13).

``python -m redrabbit.tracked --repo <worktree> --record <drill-record.json>`` writes the
Privacy_Sidecar next to the record. It holds:

* the Tracked_List: ``git ls-tree -r -z --name-only <base_commit>`` in the target repository;
* the Identifier_Set: each Python NAME that ``tokenize`` reads from a tracked ``.py`` file at
  ``<base_commit>`` and from the patches of the record.

The sidecar is keyed by the sha256 of the record, so a record that was edited needs a new one.
This module is the only place that runs git for the privacy rule. The report never does: it only
looks names up in the two lists. Every git call goes through ``_guard.run_git`` (an argument
list, a timeout, no repository config that starts a program, read-only commands only), and a
repository that ``_guard.reaches_network`` names is refused, because the drill target is hostile.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

from redrabbit import _guard
from redrabbit.report.privacyfile import SIDECAR_FORMAT, names_in, sidecar_path

GIT_TIMEOUT = 60
MAX_SOURCE_FILES = 5000
MAX_SOURCE_BYTES = 2_000_000


class TrackedError(Exception):
    """git could not list or read the target repository."""


def _git(repo: Path, *args: str) -> str:
    """Run a read-only git command in ``repo`` through ``_guard.run_git``: an argument list, a
    timeout, no repository config that starts a program (the drill target is hostile)."""
    try:
        done = _guard.run_git(list(args), str(repo), timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise TrackedError(f"git {args[0]} did not run: {exc}") from exc
    if done.returncode != 0:
        raise TrackedError(f"git {args[0]} failed: {(done.stderr or '').strip()}")
    return done.stdout


def check_repo(repo: Path) -> Path:
    """``repo`` as an absolute folder, refused when it names a network or device path."""
    repo = Path(repo)
    try:
        if _guard.reaches_network(str(repo)):
            raise TrackedError("the repository reaches the network; refused")
    except ValueError as exc:
        raise TrackedError(f"the repository cannot be checked: {exc}") from exc
    if not repo.is_dir():
        raise TrackedError("the repository is not a folder")
    return repo.absolute()


def _blob_text(repo: Path, base_commit: str, path: str) -> str | None:
    """The text of the tracked blob ``path`` at ``base_commit``, or None when git refuses it."""
    done = _guard.read_blob(f"{base_commit}:{path}", str(repo), timeout=GIT_TIMEOUT)
    if done.returncode != 0 or len(done.stdout) > MAX_SOURCE_BYTES:
        return None
    return done.stdout.decode("utf-8", "replace")


def list_tracked(repo: Path, base_commit: str) -> list[str]:
    """The tracked paths of ``base_commit`` in ``repo``, ``/`` separated."""
    if not base_commit or not all(ch in "0123456789abcdef" for ch in base_commit) or len(base_commit) not in (40, 64):
        raise TrackedError("the base commit is not a full object id")
    output = _git(repo, "ls-tree", "-r", "-z", "--name-only", base_commit)
    return sorted(path for path in output.split("\0") if path)


def identifiers_of(repo: Path, base_commit: str, tracked: Iterable[str], patches: Iterable[str]) -> list[str]:
    found: set[str] = set()
    sources = [path for path in tracked if path.endswith(".py")][:MAX_SOURCE_FILES]
    for path in sources:
        try:
            text = _blob_text(repo, base_commit, path)
        except (OSError, subprocess.SubprocessError, ValueError):
            text = None
        if text is not None:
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
    repo = check_repo(Path(repo))
    tracked = list_tracked(repo, record.base_commit)
    patches = [getattr(rabbit, "patch", "") or "" for rabbit in record.rabbits]
    identifiers = identifiers_of(repo, record.base_commit, tracked, patches)
    target = sidecar_path(record_path, digest[:12])
    target.write_text(sidecar_text(digest, tracked, identifiers), encoding="utf-8", newline="\n")
    return target


SPEC_PREFIX = ".kiro/specs/"
SPEC_SUFFIX = ".md"


def spec_words(repo: Path, rev: str, tracked: Iterable[str]) -> list[str]:
    """The words and ids of the tracked spec files at ``rev``: each run of ASCII letters and
    digits that starts with a letter (``AC``, ``SHALL``, ``requirements``). A word is only a
    candidate for the Identifier_Set; the Redaction still refuses a Login_Name or a hex atom."""
    found: set[str] = set()
    for path in tracked:
        if not (path.startswith(SPEC_PREFIX) and path.endswith(SPEC_SUFFIX)):
            continue
        text = _blob_text(repo, rev, path)
        if text is None:
            continue
        word = ""
        for ch in text + " ":
            if (ch.isascii() and ch.isalnum()) or (word and ch == "_"):
                word += ch
                continue
            if word and word[0].isalpha():
                found.add(word)
            word = ""
    return sorted(found)


def write_public_sidecar(record_path: Path, repo: Path, rev: str) -> Path:
    """Write the Privacy_Sidecar of the record from the public files of ``repo`` at ``rev``.

    For a site that publishes the repository's own text: the Tracked_List is
    ``git ls-tree -r -z --name-only <rev>`` of the repository itself, and the Identifier_Set holds
    the NAMEs of its tracked Python source, of the patches of the record, and the words and ids of
    its tracked spec files. The allowlist, scan and redaction rules of the report are unchanged.
    """
    from redrabbit.records import drill_record_from_dict

    record_path = Path(record_path)
    data = record_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    record = drill_record_from_dict(json.loads(data.decode("utf-8")))
    repo = check_repo(Path(repo))
    commit = _git(repo, "rev-parse", "--verify", rev + "^{commit}").strip()
    tracked = list_tracked(repo, commit)
    patches = [getattr(rabbit, "patch", "") or "" for rabbit in record.rabbits]
    identifiers = set(identifiers_of(repo, commit, tracked, patches)) | set(spec_words(repo, commit, tracked))
    tracked = sorted(set(tracked) | {record.spec_file})  # the spec folder that the record itself names
    try:  # the commit that the drill drilled, when this repository holds it (the exhibit does)
        base_tracked = list_tracked(repo, record.base_commit)
        identifiers |= set(identifiers_of(repo, record.base_commit, base_tracked, ()))
        tracked = sorted(set(tracked) | set(base_tracked))
    except TrackedError:
        pass
    target = sidecar_path(record_path, digest[:12])
    target.write_text(sidecar_text(digest, tracked, sorted(identifiers)), encoding="utf-8", newline="\n")
    return target


def sidecar_after_drill(record_path: Path, repo: Path) -> Path | None:
    """Write the Privacy_Sidecar right after the drill wrote its record (task 7.9).

    A failure is printed on standard error and never fails the drill: the record is valid
    without a sidecar, and the report then builds with an empty Tracked_List.
    """
    try:
        return write_sidecar(Path(record_path), Path(repo))
    except (OSError, ValueError, KeyError, TypeError, UnicodeError, TrackedError) as exc:
        print(f"warning: no privacy sidecar written: {exc}", file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m redrabbit.tracked",
        description="Write the Privacy_Sidecar (tracked paths and identifiers) of a drill record.",
        allow_abbrev=False,
    )
    parser.add_argument("--repo", required=True, metavar="FOLDER", help="the repository that the drill drilled")
    parser.add_argument("--record", required=True, metavar="FILE", help="the drill-record.json")
    parser.add_argument("--public", metavar="REV", help="take the tracked paths and words from the repository's own public files at REV (for a site that publishes the repository)")
    args = parser.parse_args(argv)
    try:
        if args.public:
            target = write_public_sidecar(Path(args.record), Path(args.repo), args.public)
        else:
            target = write_sidecar(Path(args.record), Path(args.repo))
    except (OSError, ValueError, KeyError, TypeError, TrackedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(target.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
