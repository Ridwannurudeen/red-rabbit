"""The Public_Source_Atoms: words of text that is already public in this repository (Requirement 15.11).

The Generator_Atoms cover the Site_Builder's own fixed strings. The pages also quote reviewer text,
diffs and spec sentences, whose ordinary words no fixed string holds. Those words are admitted from
text that the repository already publishes: the committed spec files under ``.kiro/specs``, the two
exhibit folders under ``apps/line`` (their spec, diffs and controls) and the pinned cachetools
context that the exhibit reads, and the front page ``README.md`` that the how page quotes. Each file is read as a git blob of ``PUBLIC_COMMIT``, in one bounded
``git diff`` against the empty tree, so the build does not depend on the work tree and stays
reproducible: a change to a spec is a new vocabulary only when the pin moves in a reviewed commit.

Only words are admitted, never text. A name that a path of a source puts after ``Users`` or ``home`` is a login name and is no word of any source. A source chunk (run of non-white-space) is skipped, and
contributes no atom, when it holds an e-mail address, a path character other than ``/``, a path
into a home, AppData or OneDrive folder, or a drive letter. An atom that reads as a secret (a
hexadecimal token of twelve or more characters, or a long mixed-case or digit-bearing run) is skipped.
Nothing here changes the order of ``Privacy.allowed``: an atom of a Login_Name is refused first, a
credit line is still ``<credits>``, and the publication scan still checks every private value.

The hexadecimal object ids of the ``index`` lines of the committed diffs are public git ids: an id of
12, 40 or 64 characters is admitted as a digest, a shorter one as an atom of its own.

A repository that lacks ``PUBLIC_COMMIT`` (a shallow or unrelated clone) adds nothing: the words
stay ``<redacted>`` and the build is not silently wider.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

from redrabbit import _guard
from redrabbit.report.allow import DIGEST_LENGTHS, HEX, Privacy, fold, has_address, hex_token, split_atoms
from redrabbit.report.gitblob import BlobReader, is_commit_id

# The commit whose blobs are read: trunk when this rule was admitted (4 Dec). Move it in a reviewed commit.
PUBLIC_COMMIT = "0fb60a8f37aa5a242d3c13f7e761cb9fa9ff7b3f"
# The public folders and files, repository-relative.
PUBLIC_PATHS = (
    ".kiro/specs",
    "apps/line/exhibit-self",
    "apps/line/exhibit-cachetools",
    "apps/livedrill/cachetools-context/page-data.json",
    "README.md",  # the front page, which the how page quotes (its Kiro features table)
)
# The discovery transcripts of the planter are not shown on a page: left out of the exhibit folders.
EXCLUDED = (":(exclude,glob)apps/line/exhibit-*/discovery/**",)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # SHA-1 object format (the pin is a 40-character id)
TIMEOUT_SECONDS = 60
MAX_OUTPUT_BYTES = 32_000_000  # the most that a diff of the public paths may print
MAX_ATOM_CHARS = 48
SHORT_ID_LENGTHS = range(7, 41)
_PRIVATE_PARTS = ("/users/", "/home/", "appdata", "onedrive", "~")


def _secret_shaped(atom: str) -> bool:
    if len(atom) > MAX_ATOM_CHARS or hex_token(atom):
        return True
    if len(atom) >= 16 and any(ch.isdigit() for ch in atom):
        return any(ch.isupper() for ch in atom) or "_" not in atom
    return False


def _private_chunk(chunk: str) -> bool:
    """Whether ``chunk`` may carry something private, so none of its atoms is taken."""
    if has_address(chunk) or "\\" in chunk or "@" in chunk:
        return True
    low = fold(chunk)
    if any(part in "/" + low for part in _PRIVATE_PARTS):
        return True
    drive = ":/" in chunk or (len(chunk) > 1 and chunk[1] == ":" and chunk[0].isalpha())
    return drive or "javascript:" in low


def _index_ids(text: str) -> set[str]:
    """The ids of the ``index <old>..<new> <mode>`` lines of the diffs in ``text`` (also inside JSON strings)."""
    found: set[str] = set()
    for line in text.replace("\\n", "\n").split("\n"):
        line = line.strip()
        if not line.startswith("index "):
            continue
        old, dots, new = line[6:].split(" ")[0].partition("..")
        if dots:
            found.update(x for x in (old, new) if len(x) in SHORT_ID_LENGTHS and all(ch in HEX for ch in x))
    return found


def _owners(chunk: str) -> set[str]:
    """The names that a path chunk puts after ``Users`` or ``home``: the Login_Names of a private path."""
    parts = chunk.replace("\\", "/").split("/")
    found: set[str] = set()
    for index, part in enumerate(parts[:-1]):
        if part.strip("\"'`([{<").lower() in ("users", "home"):
            found.update(a.lower() for a in split_atoms(parts[index + 1]))
    return found


def _harvest(text: str) -> tuple[set[str], set[str], set[str]]:
    """(word atoms in lower case, ids of index lines, names found after Users or home) of one public text."""
    atoms: set[str] = set()
    owners: set[str] = set()
    for line in text.split("\n"):
        for chunk in line.split():
            if _private_chunk(chunk):
                owners |= _owners(chunk)
            else:
                atoms.update(a.lower() for a in split_atoms(chunk) if not _secret_shaped(a))
    return atoms, _index_ids(text), owners


def atoms_of(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """(word atoms in lower case, ids of index lines) of one public text. A name that a path of the text puts
    after ``Users`` or ``home`` is a login name: it is no word of this text, even where it stands alone."""
    atoms, ids, owners = _harvest(text)
    return frozenset(atoms - owners), frozenset(ids)


def _added_files(output: bytes) -> list[str]:
    """The text of each file of a ``git diff --unified=0`` of the empty tree (every file is one added hunk)."""
    lines = output.decode("utf-8", "replace").split("\n")
    files: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.startswith("@@ -0,0 +1"):
            continue
        count = line[len("@@ -0,0 +1"):].split(" ")[0]
        count = count[1:] if count.startswith(",") else "1"
        if not count.isdigit():
            continue
        body = lines[index:index + int(count)]
        index += int(count)
        files.append("\n".join(row[1:] for row in body))
    return files


def public_texts(repo: Path | str, commit: str = PUBLIC_COMMIT, paths: Sequence[str] = PUBLIC_PATHS) -> list[str]:
    """The texts of the files of ``paths`` at ``commit``; an empty list on any refusal, fault or missing commit.

    ``gitblob.BlobReader`` first checks the commit through the bounded object capture of the shared Git helper,
    which reads no config, ref, hook or work-tree file and refuses a repository whose files name a network path
    or hold an unplain object store: when it refuses, nothing more is run. Only then one read-only ``diff`` of
    two trees runs through the same helper (``run_git``: no program that a repository config names can start,
    and a repository that names a network path is refused before Git starts). This module never starts Git itself.
    """
    if not is_commit_id(commit) or len(commit) != 40:
        return []
    reader = BlobReader(repo, commit)
    if reader.commit is None:
        return []
    try:
        result = _guard.run_git(
            ["diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--text", "--no-color", "--unified=0",
             EMPTY_TREE, commit, "--", *(":(literal)" + path for path in paths), *EXCLUDED],
            str(reader.repo), timeout=TIMEOUT_SECONDS, binary=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    if result.returncode != 0 or len(result.stdout) > MAX_OUTPUT_BYTES:
        return []
    return _added_files(result.stdout)


def privacy_of_texts(texts: Iterable[str]) -> Privacy:
    """What public ``texts`` add to a Privacy_Record: their word atoms and the object ids of their diffs.

    The names that any text puts after ``Users`` or ``home`` are removed from the words of every text."""
    words: set[str] = set()
    ids: set[str] = set()
    owners: set[str] = set()
    for text in texts:
        found, found_ids, found_owners = _harvest(text)
        words |= found
        ids |= found_ids
        owners |= found_owners
    digests = frozenset(i for i in ids if len(i) in DIGEST_LENGTHS)
    return Privacy(public_atoms=frozenset(words - owners) | (frozenset(ids) - digests), digests=digests)


def privacy_of(repo: Path | str, commit: str = PUBLIC_COMMIT, paths: Sequence[str] = PUBLIC_PATHS) -> Privacy:
    """The Privacy_Record part of the public sources of ``repo`` at ``commit`` (empty when they cannot be read)."""
    return privacy_of_texts(public_texts(repo, commit, paths))
