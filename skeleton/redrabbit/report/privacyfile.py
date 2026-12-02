"""The inputs of the privacy rule that come from a record: Login_Names, Known_Private_Values and
the Privacy_Sidecar (Requirement 15.12 to 15.14).

The sidecar ``<record file name>.<Run_Id>.privacy.json`` holds the Tracked_List and the
Identifier_Set of the repository that the drill drilled. It is keyed by the sha256 of the record,
because an edit of a record changes its Run_Id. This module reads a file and parses JSON; it runs
no git command and uses no regular expression.
"""

from __future__ import annotations

import io
import json
import os
import tokenize
from collections.abc import Iterable
from pathlib import Path

from redrabbit.inputs import InputError
from redrabbit.report import gitblob
from redrabbit.report.allow import MAX_VALUE_CHARS, Privacy, clean_tracked, commit_digests, fold, split_atoms

SIDECAR_FORMAT = "rr-privacy/1"
SIDECAR_KEYS = frozenset({"format", "record_sha256", "tracked_paths", "identifiers"})
_ROOT_SEGMENTS = ("users", "home")
_NOT_A_PERSON = frozenset({"public", "shared", "default", "all users"})
MAX_ENTRIES = 1_000_000


def sidecar_path(record_path: Path, run_id: str) -> Path:
    """Where the sidecar of the record at ``record_path`` with the Run_Id ``run_id`` lives."""
    record_path = Path(record_path)
    return record_path.with_name(f"{record_path.name}.{run_id}.privacy.json")


def _login_segments(strings: Iterable[str]) -> Iterable[tuple[list[str], int]]:
    for text in strings:
        if not isinstance(text, str):
            continue
        segments = text.replace("\\", "/").split("/")
        for index in range(len(segments) - 1):
            name = segments[index + 1]
            if segments[index].lower() in _ROOT_SEGMENTS and name and name.lower() not in _NOT_A_PERSON:
                yield segments, index + 1


def login_names(strings: Iterable[str]) -> frozenset[str]:
    """The segments that follow ``Users`` or ``home`` in ``strings`` (any letter case, either separator)."""
    return frozenset(segments[position] for segments, position in _login_segments(strings))


def login_atoms(strings: Iterable[str]) -> frozenset[str]:
    """The lower-case atoms of the Login_Names (a short run of digits is no name, as in ``~1``)."""
    atoms: set[str] = set()
    for name in login_names(strings):
        for atom in split_atoms(name):
            if atom.isdigit() and len(atom) < 3:
                continue
            atoms.add(atom.lower())
    return frozenset(atoms)


def _user_atoms(name: str) -> list[str]:
    """The runs of ASCII letters and digits of ``name``: a hyphen, an underscore, a dot, a space or
    any other character ends an atom."""
    atoms: list[str] = []
    word = ""
    for ch in name + " ":
        if ch.isascii() and ch.isalnum():
            word += ch
            continue
        if word:
            atoms.append(word)
        word = ""
    return atoms


def current_user_names() -> frozenset[str]:
    """The lower-case names of the current user, the way a candidate is compared: the whole of
    ``USERNAME``, ``USER``, ``LOGNAME`` and the home folder name, the whole name with every separator
    written as ``_`` (a spec word keeps its underscores), and every atom of it, split at any
    character that is not an ASCII letter or digit (hyphen, underscore, dot, space). Atoms of any
    length are kept: a short atom is refused too, so the rule fails closed (a user named ``j.doe``
    refuses a candidate ``j``). Empty values are dropped."""
    raw = {os.environ.get(key, "") for key in ("USERNAME", "USER", "LOGNAME")}
    home = os.path.expanduser("~")  # reads HOME or USERPROFILE; "~" itself when neither is set
    if home != "~":
        raw.add(os.path.basename(home.replace("\\", "/").rstrip("/")))
    names: set[str] = set()
    for value in raw:
        value = value.strip().lower()
        if not value:
            continue
        atoms = _user_atoms(value)
        names.add(value)
        if atoms:
            names.add("_".join(atoms))
            names.update(atoms)
    return frozenset(names)


def _absolute(text: str) -> bool:    return (
        text.startswith(("/", "\\\\"))
        or (len(text) > 2 and text[0].isalpha() and text[1] == ":" and text[2] in "/\\")
    )


def _prefix_values(text: str) -> Iterable[str]:
    """The folded path up to each Login_Name of ``text``, each cut at ``MAX_VALUE_CHARS``.

    The matcher reads only the first ``MAX_VALUE_CHARS`` characters of a value, so a value is built
    up to that length and no further. Each folded value is a prefix of the next one, so one running
    string serves every position: the work is linear in the size of ``text``. Once the running
    string reaches the cut, every later value is the same cut string, so it is yielded once.
    """
    segments = text.replace("\\", "/").split("/")
    running = segments[0].rsplit("=", 1)[-1][:MAX_VALUE_CHARS].lower()
    capped = len(running) >= MAX_VALUE_CHARS
    for index in range(len(segments) - 1):
        position = index + 1
        part = segments[position][:MAX_VALUE_CHARS].lower()
        if not capped and part:
            running = f"{running}/{part}" if running else part
            capped = len(running) >= MAX_VALUE_CHARS
        root = segments[index]
        if root.lower() not in _ROOT_SEGMENTS:
            continue
        name = segments[position]
        if name and name.lower() not in _NOT_A_PERSON:
            yield running[:MAX_VALUE_CHARS]
            if capped:
                return


def known_private_values(strings: Iterable[str]) -> tuple[str, ...]:
    """The absolute paths among ``strings``, and the path up to each Login_Name, folded.

    A value is cut at ``MAX_VALUE_CHARS`` characters, which is all that the matcher reads, and the
    work is linear in the total size of ``strings``.
    """
    values: dict[str, None] = {}
    for text in strings:
        if not isinstance(text, str):
            continue
        if _absolute(text):
            values[fold(text)[:MAX_VALUE_CHARS]] = None
        for value in _prefix_values(text):
            values[value] = None
    return tuple(values)

def record_strings(record) -> list[str]:
    """Every string of a Drill_Record that can name a local path: ``worktree_paths`` and each command."""
    strings: list[str] = list(record.worktree_paths)
    groups = [record.commands]
    groups.extend(answer.commands for answer in record.answers.values())
    groups.extend(answer.commands for answer in record.baseline_answers.values())
    for group in groups:
        for command in group:
            strings.extend(command if isinstance(command, (list, tuple)) else [command])
    return [s for s in strings if isinstance(s, str)]


def privacy_of_record(record, tracked: Iterable[str] = (), identifiers: Iterable[str] = ()) -> Privacy:
    """The Privacy_Record of one Drill_Record and its sidecar lists. The record's ``base_commit``
    and its 12-character prefix are digests that the build tracks (the map Page shows the prefix)."""
    strings = record_strings(record)
    return Privacy(
        tracked=frozenset(tracked),
        identifiers=frozenset(identifiers),
        logins=login_atoms(strings),
        private_values=known_private_values(strings),
        digests=commit_digests(getattr(record, "base_commit", None)),
    )


def names_in(text: str) -> set[str]:
    """The NAME tokens of ``text``, read with ``tokenize``.

    A source that stops tokenizing keeps the names read so far and is then read line by line, so a
    patch or a diff (which is not a module) still gives its names.
    """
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


def admitted_path(path: object) -> bool:
    """Whether ``path`` is a path that the site can ever list: a plain relative path that the
    allowlist keeps (``allow.clean_tracked``: printable ASCII, no space, ``@``, ``~``, drive or backslash).

    This is the one test for every path that a record, a diff header or a patch contributes. A path
    that fails it is dropped before any identifier is built from it."""
    return isinstance(path, str) and gitblob.plain_relative_path(path) and path in clean_tracked((path,))


def _side(text: str, prefix: str) -> list[str] | None:
    """The path of one side of a header (``a/x``, ``b/x``, ``/dev/null``), or None when it is none of those."""
    if text == "/dev/null":
        return []
    if text.startswith(prefix) and admitted_path(text[len(prefix):]):
        return [text[len(prefix):]]
    return None


def _header(line: str) -> tuple[bool, list[str] | None]:
    """(is a header line, the admitted paths it names, or None when the header is rejected).

    A header is rejected when it names any path that is not admitted, or is not in the exact shape
    of its form. The forms are the ``diff --git``, ``diff --cc`` and ``diff --combined`` lines, the
    ``---`` and ``+++`` lines (also when a tab and a time stamp follow the path), ``rename from``,
    ``rename to``, ``copy from``, ``copy to``, ``Binary files A and B differ`` and ``Index:``.
    Leading white space and a trailing carriage return do not hide a header.
    """
    line = line.lstrip(" \t\v\f").rstrip("\r")
    if line.startswith("diff --git "):
        parts = line[len("diff --git "):].split(" ")
        if len(parts) == 2:
            old, new = _side(parts[0], "a/"), _side(parts[1], "b/")
            if old and new:
                return True, old + new
        return True, None
    for head in ("diff --cc ", "diff --combined ", "rename from ", "rename to ", "copy from ", "copy to ", "Index: "):
        if line.startswith(head):
            path = line[len(head):]
            return True, [path] if admitted_path(path) else None
    for head, prefix in (("--- ", "a/"), ("+++ ", "b/")):
        if line.startswith(head):
            path, tab, tail = line[len(head):].partition("\t")
            if tab and not _timestamp(tail):
                return True, None  # anything but a time stamp after the tab can hold a name: fail closed
            return True, _side(path, prefix)
    if line.startswith("Binary files "):
        body = line[len("Binary files "):]
        if body.endswith(" differ") and body.count(" and ") == 1:
            old_text, new_text = body[: -len(" differ")].split(" and ")
            old, new = _side(old_text, "a/"), _side(new_text, "b/")
            if old is not None and new is not None:
                return True, old + new
        return True, None
    return False, []


def _digits(text: str, shape: str) -> bool:
    """Whether ``text`` has the shape ``shape``, where ``d`` stands for one ASCII digit."""
    return len(text) == len(shape) and all(
        (c in "0123456789" and c.isascii()) if s == "d" else c == s for c, s in zip(text, shape)
    )


def _timestamp(text: str) -> bool:
    """Whether ``text`` is a well-formed time stamp after the tab of a ``---`` or ``+++`` header:
    ``YYYY-MM-DD``, then optionally `` HH:MM:SS`` with an optional ``.fraction``, then optionally
    `` +HHMM`` or `` -HHMM``."""
    parts = text.split(" ")
    if not 1 <= len(parts) <= 3 or not _digits(parts[0], "dddd-dd-dd"):
        return False
    if len(parts) >= 2:
        seconds, dot, fraction = parts[1].partition(".")
        if not _digits(seconds, "dd:dd:dd") or (dot and not (fraction.isascii() and fraction.isdigit())):
            return False
    if len(parts) == 3:
        return parts[2][:1] in ("+", "-") and _digits(parts[2][1:], "dddd")
    return True

def _without_absolute_path(line: str) -> str:
    """``line`` up to the first absolute path in it (a POSIX or UNC root, or a drive such as ``C:/``).

    A root counts where it follows no letter, digit, underscore, dot or hyphen, so ``a/b`` and
    ``b/ok.py`` are not roots, and where it is followed by a character that is not white space or
    ``=``. The rest of the line is dropped, because a path may hold a space; no name inside it
    reaches the identifiers."""
    for index, ch in enumerate(line):
        before = line[index - 1] if index else " "
        if before.isalnum() or before in "_.-":
            continue
        after = line[index + 1:index + 2]
        if ch in "/\\" and after and not after.isspace() and after != "=":
            return line[:index]
        if ch.isascii() and ch.isalpha() and line[index + 1:index + 2] == ":" and line[index + 2:index + 3] in ("/", "\\"):
            return line[:index]
    return line


def screen_diff(text: str) -> tuple[str, list[str]]:
    """(``text`` without the header lines that are rejected, the admitted paths of the headers that remain).

    Lines are split the way ``str.splitlines`` splits them (a form feed, a vertical tab and the
    Unicode line breaks end a line too), because the tokenizer and the line-by-line fallback of
    ``names_in`` read a text that way: a header line that git would not see still never hides a path
    from this screen."""
    kept: list[str] = []
    paths: list[str] = []
    for line in text.splitlines():
        is_header, named = _header(line)
        if named is None:
            continue
        kept.append(_without_absolute_path(line))
        paths.extend(named)
    return "\n".join(kept), paths

def _diff_paths(text: str) -> list[str]:
    """The admitted relative paths of the headers of a unified diff (``screen_diff``)."""
    return screen_diff(text)[1]


def diff_names(text: str) -> set[str]:
    """The NAMEs of a diff or patch, read after every header that names a path that is not admitted
    has been dropped."""
    return names_in(screen_diff(text)[0])


def privacy_of_harden(harden) -> Privacy:
    """What a Harden_Record adds (Requirement 15.13): the NAMEs of each Proposed_Diff and of its
    paths, the relative paths that the diff names (a diff file and the files it changes), and its
    ``base_commit`` with the 12-character prefix that the hardener Page shows.

    A path counts only when it is admitted (``admitted_path``), and a ``diff_path`` only when the
    diff file beside the record was accepted (its text is not None). A path that fails these tests,
    such as an absolute one, is neither tracked nor read for names, so no name inside it becomes an
    identifier. Every header of a diff is screened before any name is read from the diff.
    """
    identifiers: set[str] = set()
    tracked: list[str] = []
    for hole in harden.view.holes:
        accepted = harden.diff_text_by_promise.get(hole.promise_id) is not None
        if accepted and admitted_path(hole.diff_path):
            tracked.append(hole.diff_path)
            identifiers |= names_in(hole.diff_path)
    for text in harden.diff_text_by_promise.values():
        if not text:
            continue
        kept, paths = screen_diff(text)
        identifiers |= names_in(kept)
        for path in paths:
            tracked.append(path)
            identifiers |= names_in(path)
    return Privacy(tracked=frozenset(tracked), identifiers=frozenset(identifiers),
                   digests=commit_digests(getattr(harden.view, "base_commit", None)))

def privacy_of_spot(spot) -> Privacy:
    """What the spot inputs add: each rabbit file that the command read as a blob of the drill's
    base_commit is a tracked path, and the NAMEs of the excerpts read from it are identifiers."""
    identifiers: set[str] = set()
    tracked: list[str] = []
    for round_ in spot.rounds:
        if admitted_path(round_.path):
            tracked.append(round_.path)
            identifiers |= names_in(round_.path)
        identifiers |= names_in("\n".join((*round_.rabbit_lines, *round_.decoy_lines)))
    return Privacy(tracked=frozenset(tracked), identifiers=frozenset(identifiers))


def load_sidecar(record_path: Path, record_sha256: str, run_id: str, *, argument: str = "--drill") -> tuple[list[str], list[str]]:
    """(tracked paths, identifiers) from the sidecar of the record, or two empty lists when there is none.

    Raises InputError for a sidecar that cannot be read, is not of format ``rr-privacy/1``, holds
    other keys or values, or is keyed to another record.
    """
    path = sidecar_path(record_path, run_id)
    label = f"{argument} {Path(record_path).name}: privacy sidecar {path.name}"
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InputError(f"{label}: cannot be read as UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != SIDECAR_KEYS:
        raise InputError(f"{label}: must be an object with exactly the keys {sorted(SIDECAR_KEYS)}")
    if data["format"] != SIDECAR_FORMAT:
        raise InputError(f"{label}: format must be {SIDECAR_FORMAT!r}")
    if data["record_sha256"] != record_sha256:
        raise InputError(f"{label}: belongs to another record (its record_sha256 is not the sha256 of this file)")
    lists = []
    for key in ("tracked_paths", "identifiers"):
        value = data[key]
        if not isinstance(value, list) or len(value) > MAX_ENTRIES or not all(isinstance(x, str) for x in value):
            raise InputError(f"{label}: {key} must be a list of strings")
        lists.append(value)
    return lists[0], lists[1]
