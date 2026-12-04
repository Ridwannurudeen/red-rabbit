"""The Out_Folder of a hardener run (design "Output (output.py)").

The folder holds ``harden-record.json`` and, for each Selected_Hole whose failing proof is neither
``attempt check`` nor ``hardener session``, one ``p<n>-<id>/proposed-tests.diff``. An
Unselected_Hole never gets a folder. Diff files are written first and the record last, each by an
atomic replace. Nothing is ever written into the Repo, and no diff file is written when the run
stopped (any non-null ``stopped``), the headcount did not pass, or escapes were recorded.

Containment: nothing is written outside the Out_Folder. The write is refused, before any file is
created, when the Out_Folder, a promise folder or a target file is a symlink, a Windows junction or
another reparse point, or when the resolved folder of a target is outside the resolved Out_Folder.

Privacy (Requirement 24): the written record is the one that may be committed, so every field is made
public, the keys that ``report/hardenread.py`` never reads (``PRIVATE_KEYS``) included. Display text
of the evidence is scrubbed with the site's own ``redrabbit.report.redact`` (local paths, e-mail
addresses, credit figures), after each home path of the running process and the rest of its path is
replaced by ``<path>``, and the user name is replaced by a token. Other free text is scrubbed the same
way when it holds a private part. A location (``repo``, ``record_file``, ``planter_out``, a worktree
``path``, an item of ``kiro_cli_prefix``, ``launch_args`` and the path lists) is kept when it is
relative and safe, else it is ``<private>``. A proof identifier with a private part (a test id
parameter such as ``[http://x]``, ``[/etc/x]``, ``[a@example.com]``, ``[key=/v]``, or the user name)
gets one redacted form in every field (``_Ids``), so the proofs and the acceptance checker still
compare equal ids. Promise ids, rabbit ids and generated diff names are kept exact, and refused when
private. A private judge file is represented by its digest so two different files remain different.
A home path left anywhere after this refuses the record, and so does an absolute path in any form
(``_ABS_START``: after any separator character, ``-C/srv``, ``%2F``, ``/mnt/<drive>/Users/``) in any value
or key of the serialised record (Requirement 24.10). No private copy is written (Requirement
17.1); the console output is where the absolute paths are. A diff file is applied byte for byte, so a
diff with the home path or user name is refused.

``record`` is a ``HardenRecord`` (``redrabbit.hardener.hardenrecord``) or the plain mapping that
``hardenrecord.dumps`` writes. The final JSON is revalidated by ``hardenrecord.loads`` before writing.

Imports nothing from the planter at load time. ``claims.sanitize_promise_id`` is imported at call
time (Requirement 18.1 forbids a copy).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import shlex
import stat
import tempfile
from array import array
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "DIFF_NAME", "NO_DIFF_PROOFS", "POSIX_NOTE", "PRIVATE_KEYS", "RECORD_NAME", "apply_lines",
    "atomic_write_bytes", "promise_folder_name", "scrub_text", "write_out_folder",
]

RECORD_NAME = "harden-record.json"
DIFF_NAME = "proposed-tests.diff"
NO_DIFF_PROOFS = ("attempt check", "hardener session")

# Keys of the record that the report site never reads (``report/hardenread.py`` skips them by design).
# They are made public like every other field before the record is written (Requirement 24.4).
PRIVATE_KEYS = (
    "repo", "planter_out", "record_file", "usage", "session", "isolation", "guard_refusals",
    "escapes", "kiro_cli_prefix", "remote_snapshot",
)
USER_TOKEN = "<user>"
PRIVATE_TOKEN = "<private>"
POSIX_NOTE = "# POSIX shell (sh, bash) commands. Do not paste them into PowerShell or cmd."
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
# The rest of a path after a home path: up to white space, a quote, or a closing bracket or separator.
_PATH_REST = r"""[^\s"'<>|()\[\]{},;]*"""
# An absolute path, a drive, a UNC or home-relative path, or a scheme, at the start or after a separator.
_ABS_IN_TEXT = re.compile(r"""(?:^|[\s\[\](){}<>"'=:;,|])(?:[A-Za-z]:/|/|~/)""")
# A path separator, also URL-encoded (``%2F``, ``%5C``, ``%252F`` and further ``%25`` levels).
_SEP = r"(?:[/\\]|%(?:25)*(?:2[fF]|5[cC]))"
_NAME = r"A-Za-z0-9_.+"  # characters of a path name; a separator after one of them continues a relative path
# Where an absolute path starts (Requirement 24.8), wherever it is in a text:
# * a separator that does not follow a name character: at the start, after white space, a backtick, a
#   quote, ``-``, ``@``, ``*``, ``=``, ``:``, ``(`` or another separator (``/srv``, ```/srv``, ``-/srv``,
#   ``@/srv``, ``key=/srv``, ``C:\srv``, ``\\host``, ``%2Fsrv``);
# * an option word that runs into a separator after a letter (``-C/srv``, ``--dir/srv``);
# * ``/mnt/<drive>/Users/`` anywhere, after a letter too, so that a Windows user name that WSL does not
#   know never survives;
# * ``~/`` and ``~name/`` at the start of a word.
_ABS_START = re.compile(
    rf"(?<![{_NAME}]){_SEP}"
    rf"|(?<![{_NAME}\-])-[{_NAME}\-]*{_SEP}"
    rf"|(?i:{_SEP}mnt{_SEP}[a-z]{_SEP}users{_SEP})"
    rf"|(?<![{_NAME}])~[{_NAME}\-]*{_SEP}"
)
# The wrappers that ``report.redact`` keeps around a path chunk.
_LEADING = frozenset("\"'`([{<")
_TRAILING = frozenset("\"'`)]}>,;:.!?")
_SHORT = 16  # hex digits of a redacted proof identifier part
# The digest of a redacted part, left out when a form is checked (a short user name can be hex digits).
_DIGEST_FORM = re.compile(r"<(?:redacted|private)>:[0-9a-f]+")

# Fixed words, digests and times of the format: kept as written (a user name may equal one of them).
_FIXED_KEYS = frozenset({
    "version", "base_commit", "record_sha256", "started_at", "ended_at", "sha256", "prompt_sha256",
    "result", "cause", "arm", "verdict", "answer", "state", "failing_proof", "per_id_form", "role",
    "old_verdict", "new_verdict", "ran",
})
# Proof identifiers: kept when safe, else one redacted form (Requirement 24.2).
_ID_LIST_KEYS = ("added_test_ids", "selected_test_ids", "executed_test_ids", "failing_test_ids", "started")
# Names that are not test ids: refused when they hold a private part.
_NAME_KEYS = ("rabbit_id", "planter_rabbit_id", "label")
# Display text of the evidence: always scrubbed.
_DISPLAY_KEYS = ("reason", "detail", "bug_shape", "quote", "diff", "fault")
# Locations: kept when relative and safe, else ``<private>`` (Requirement 24.4).
_LOCATION_KEYS = frozenset({"repo", "planter_out", "record_file", "path"})
_LOCATION_LIST_KEYS = frozenset({
    "kiro_cli_prefix", "launch_args", "files_written", "paths", "deleted_paths", "readable_forbidden_paths",
    "writable_paths",
})
# Texts with a fixed word, or a fixed word and a ``: `` tail (hardenrecord's self_test, canary_result).
_STRUCTURED = {
    "self_test": (("passed", "not run"), ("failed: ", "not run: ")),
    "canary_result": (("unchanged", "not run", "not checked", "changed"), ("changed: ", "not run: ")),
    "leak_scan": (("clean",), ()),
}
_MAP_KEYS = ("by_name", "figures")  # objects whose keys are names, not fields of the format
_MAX_EXCERPT = 2000
_MAX_GUARD_LINE = 300


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def promise_folder_name(position: int, promise_id: str) -> str:
    """``p<position>-<sanitized id>``."""
    from redrabbit.planter.claims import sanitize_promise_id

    if isinstance(position, bool) or not isinstance(position, int) or position < 0:
        raise ValueError(f"promise position must be a non-negative integer, got {position!r}")
    return f"p{position}-{sanitize_promise_id(promise_id)}"


def _is_link(path: Path) -> bool:
    """True for a symlink, a Windows junction or any other reparse point. A missing path is not one."""
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        return True
    isjunction = getattr(os.path, "isjunction", None)
    return bool(isjunction and isjunction(path))


def _check_inside(root: Path, path: Path) -> None:
    """Refuse when ``root`` or a part of ``path`` below it is a link, or ``path`` resolves outside ``root``."""
    root, path = Path(root), Path(path)
    if ".." in root.parts or ".." in path.parts:
        raise ValueError("parent traversal is outside the out folder")
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        raise ValueError(f"{str(path)!r} is outside the out folder {str(root)!r}") from None
    current = root
    for part in ("",) + parts:
        if part:
            current = current / part
        if _is_link(current):
            raise ValueError(f"{str(current)!r} is a link (symlink, junction or reparse point); nothing was written")
    if not Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root))):
        raise ValueError(f"{str(path)!r} resolves outside the out folder {str(root)!r}")


def _pin_folders(root: Path, path: Path) -> dict[Path, tuple[int, int]]:
    _check_inside(root, path)
    pins: dict[Path, tuple[int, int]] = {}
    folder = path.parent
    while True:
        try:
            info = os.stat(folder, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            pins[folder] = (info.st_dev, info.st_ino)
        if folder == root.parent or folder == folder.parent:
            break
        folder = folder.parent
    return pins


def _check_folders(root: Path, path: Path, pins: Mapping[Path, tuple[int, int]]) -> None:
    _check_inside(root, path)
    for folder, identity in pins.items():
        try:
            info = os.stat(folder, follow_symlinks=False)
        except FileNotFoundError:
            raise ValueError("out folder changed during the write") from None
        if (info.st_dev, info.st_ino) != identity:
            raise ValueError("out folder changed during the write")


def atomic_write_bytes(path: Path, data: bytes, root: Path) -> None:
    """Replace ``path`` with exactly ``data``: temp file in the same folder, then ``os.replace``.

    ``root`` is the explicit folder that nothing may leave. The write is
    refused when ``root``, a folder between it and ``path``, or ``path`` is a symlink, a junction or
    a reparse point, and when the resolved folder of the temp file or of ``path`` is outside ``root``.
    """
    target = Path(path)
    base = Path(root)
    pins = _pin_folders(base, target)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            _check_folders(base, Path(tmp_name), pins)
            handle.write(data)
        _check_folders(base, target, pins)
        os.replace(tmp_name, target)
        _check_folders(base, target, pins)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _identity() -> tuple[list[str], list[str]]:
    """The home path forms and all user names of the running process."""
    homes: list[str] = []
    users = [os.environ.get(key) for key in ("USERNAME", "USER", "LOGNAME")]
    candidates = [os.environ.get("USERPROFILE"), os.environ.get("HOME")]
    try:
        home_path = Path.home()
        candidates.append(str(home_path))
        users.append(home_path.name)
    except (RuntimeError, KeyError, OSError):
        pass
    for home in candidates:
        if home and len(Path(home).parts) >= 2:
            for form in (home, home.replace("\\", "/"), home.replace("/", "\\")):
                if form not in homes:
                    homes.append(form)
    try:
        users.append(getpass.getuser())
    except (OSError, KeyError, ImportError):
        pass
    return sorted(homes, key=len, reverse=True), sorted({user for user in users if user}, key=len, reverse=True)


def _user_pattern(user: str) -> re.Pattern[str]:
    return re.compile(re.escape(user), re.IGNORECASE)


def _has_absolute(text: str) -> bool:
    """True when an absolute path starts anywhere in ``text`` (``_ABS_START``)."""
    return bool(_ABS_START.search(text))


def _mask_absolute(text: str, cr_apart: bool = True) -> str:
    """``text`` with each space-separated chunk that holds an absolute path replaced as ``report.redact``
    replaces an untracked path chunk: its wrappers stay, its core becomes ``<path>``. A chunk with a
    character outside the text set is left to ``redact``, which replaces it whole. With ``cr_apart`` false
    a CR before the LF stays in its chunk, so that chunk is left unmasked: the text trunk classified from."""
    from redrabbit.report.allow import PATH_TOKEN, TEXT_CHARS

    if not _ABS_START.search(text):
        return text
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if not _ABS_START.search(line):
            continue
        # A CRLF line ends in "\r", which is outside the text set: keep it apart so the last chunk is masked.
        line, cr = (line[:-1], "\r") if cr_apart and line.endswith("\r") else (line, "")
        chunks = line.split(" ")
        for k, chunk in enumerate(chunks):
            if not chunk or not _ABS_START.search(chunk) or any(ch not in TEXT_CHARS for ch in chunk):
                continue
            start, end = 0, len(chunk)
            while start < end and chunk[start] in _LEADING:
                start += 1
            while end > start and chunk[end - 1] in _TRAILING:
                end -= 1
            if not _ABS_START.search(chunk[start:end]):
                start, end = 0, len(chunk)
            chunks[k] = chunk[:start] + PATH_TOKEN + chunk[end:]
        lines[index] = " ".join(chunks) + cr
    return "\n".join(lines)


def _redact_after_mask(original: str, masked: str, partial: str | None = None) -> str:
    """``report.redact`` of ``masked``, with the credit lines and their neighbours taken from ``original``,
    from ``masked`` and from ``partial`` (the text as trunk masked it, a CR kept in its chunk). Masking a
    path can remove the word ``credit`` (``/credits/latest``), and an unmasked path can extend a multiline
    credit figure, so a line is a credit line when any of the three reads says so. Masking never adds or
    removes a line break."""
    from redrabbit.report.allow import current
    from redrabbit.report.redact import _credit_lines, _line

    if not masked:
        return masked
    privacy = current()

    def split(value: str) -> tuple[list[str], list[str]]:
        lines = value.split("\n")
        last = len(lines) - 1
        # A CR right before an LF is part of that line break, as in ``report.redact``.
        endings = ["\r" if k < last and line.endswith("\r") else "" for k, line in enumerate(lines)]
        return [line[:-1] if end else line for line, end in zip(lines, endings)], endings

    bodies, endings = split(masked)
    credit = _credit_lines(bodies)
    for other in (original, partial):
        if other is None:
            continue
        before, _ = split(other)
        if len(before) == len(bodies):
            credit = [a or b for a, b in zip(credit, _credit_lines(before))]
    return "\n".join(_line(body, privacy, credit[k]) + endings[k] for k, body in enumerate(bodies))


def scrub_text(text: str) -> str:
    """``text`` with each home path and the rest of the path after it replaced by one ``<path>``, each
    chunk that holds another absolute path (``_ABS_START``) replaced the way ``report.redact`` replaces a
    path, then ``report.redact`` applied, then the user name replaced (Requirement 24.6 and 24.8)."""
    from redrabbit.report.allow import current, fold
    from redrabbit.report.redact import PATH_TOKEN, REDACTED_TOKEN, redact

    if current().private_matcher.any_in(fold(text)):
        return REDACTED_TOKEN
    homes, users = _identity()
    for home in homes:
        text = re.sub(re.escape(home) + _PATH_REST, PATH_TOKEN, text, flags=re.IGNORECASE)
    text = _redact_after_mask(text, _mask_absolute(text), _mask_absolute(text, cr_apart=False))
    pattern = "|".join(_user_pattern(user).pattern for user in users)
    return re.sub(pattern, USER_TOKEN, text, flags=re.IGNORECASE) if pattern else text


def _holds_identity(data: bytes) -> bool:
    homes, users = _identity()
    text = data.decode("utf-8", errors="replace")
    if any(home.lower() in text.lower() for home in homes):
        return True
    return any(_user_pattern(user).search(text) for user in users)


def _scrub_tree(node: Any, context: str = "record") -> Any:
    """The record with every field made public (Requirement 24). Raises ``ValueError`` when it cannot be.

    Proof identifiers that hold a private part get one redacted form (``_Ids``); promise ids, rabbit ids
    and run labels that hold one are refused. Locations become ``<private>`` unless relative and safe.
    Display text of the evidence is always scrubbed; other free text is scrubbed when it holds a private
    part. Fixed words, digests and times stay. A home path left anywhere refuses the record.
    """
    from redrabbit.report.allow import current, fold, has_address

    privacy = current()
    homes, users = _identity()
    identity = tuple(part.casefold() for part in (*homes, *users))
    masked_files: dict[str, str] = {}

    def private(text: str) -> bool:
        folded = text.casefold()
        return (any(part in folded for part in identity) or privacy.has_login(text)
                or privacy.private_matcher.any_in(fold(text)))

    def outside(text: str) -> bool:
        path = text.replace("\\", "/")
        return (path.startswith(("~", "/")) or bool(re.match(r"^[a-zA-Z]:", path))
                or bool(re.search(r"""[\s\[("'=:;,](?:[A-Za-z]:/|/|~/|\.\./)""", path))
                or ".." in path.split("/") or _has_absolute(text))

    def unsafe(text: str) -> bool:
        """A name or a location with a private part: a path that is not relative, an address, an identity."""
        return private(text) or outside(text) or has_address(text)

    def unsafe_text(text: str) -> bool:
        """Free text with a private part: an identity, an address, or an absolute path anywhere in it."""
        path = text.replace("\\", "/")
        return (private(text) or has_address(text) or bool(_ABS_IN_TEXT.search(path))
                or ".." in path.split("/") or _has_absolute(text))

    def check_name(text: str) -> None:
        if unsafe(text):
            raise ValueError("a proof identifier holds a private path or name")

    def mask_file(text: str) -> str:
        """The ``<private>:<sha256>`` mask of a file. Item equality across phases is evidence, so distinct
        files stay distinct, and a literal mask in another place cannot stand for a different file."""
        mask = "<private>:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
        if masked_files.setdefault(mask, text) != text:
            raise ValueError("private judge file mask collision")
        return mask

    ids = _Ids(unsafe, mask_file)

    def plain(text: str) -> str:
        return scrub_text(text) if text and unsafe_text(text) else text

    def location(text: str) -> str:
        return PRIVATE_TOKEN if text and unsafe(text) else text

    def display(text: str) -> str:
        return scrub_text(ids.swap(text)) if text else text

    def name_key(text: str) -> str:
        return text if not (unsafe(text) or unsafe_text(text)) else f"<private>:{_short(text)}"

    def structured(key: str, text: str) -> str:
        words, prefixes = _STRUCTURED[key]
        if text in words:
            return text
        for prefix in prefixes:
            if text.startswith(prefix):
                return prefix + plain(text[len(prefix):])
        return plain(text)

    def public(value: Any, key: str | None = None) -> Any:
        """The plain walk: every key that the site never reads."""
        if isinstance(value, dict):
            if key in _MAP_KEYS:
                return {name_key(k): public(v) for k, v in value.items()}
            return {k: public(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [public(item, key) for item in value]
        if not isinstance(value, str) or key in _FIXED_KEYS:
            return value
        if key in _LOCATION_KEYS or key in _LOCATION_LIST_KEYS:
            return location(value)
        if key in _STRUCTURED:
            return structured(key, value)
        if key == "output_excerpt":
            return plain(value)[:_MAX_EXCERPT]
        if key == "first":
            return plain(value)[:_MAX_GUARD_LINE]
        return plain(value)

    def session(value: dict) -> dict:
        result = public({k: v for k, v in value.items() if k != "prompt_text"})
        text = value.get("prompt_text")
        if isinstance(text, str) and text and unsafe_text(text):
            text = scrub_text(text)
            result["prompt_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            result["prompt_length"] = len(text)
        result["prompt_text"] = text
        return {k: result[k] for k in value}

    def evidence(value: Any) -> Any:
        if isinstance(value, list):
            return [evidence(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = dict(value)
        for key, field in value.items():
            if key == "file" and isinstance(field, str):
                result["file"] = mask_file(field) if unsafe(field) else field
                if result["file"].startswith("<private>:"):
                    if masked_files.setdefault(result["file"], field) != field:
                        raise ValueError("private judge file mask collision")
            elif key in _DISPLAY_KEYS and isinstance(field, str):
                result[key] = display(field)
            elif key == "errors" and isinstance(field, list):
                result[key] = [scrub_text(ids.swap(error)) for error in field]
            elif key == "node_id" and isinstance(field, str):
                result[key] = ids.public(field)
            elif key in _NAME_KEYS and isinstance(field, str):
                check_name(field)
            elif key in _ID_LIST_KEYS:
                result[key] = [ids.public(item) for item in field]
            elif key == "outcomes":
                result[key] = [[ids.public(item), word] for item, word in field]
            elif key == "phase_errors":
                result[key] = [[phase, ids.public(item)] for phase, item in field]
            elif key == "patch_id" and isinstance(field, str):
                result[key] = field if not unsafe(field) else f"<redacted>:{_short(field)}"
            elif isinstance(field, (list, dict)):
                result[key] = evidence(field)
            elif isinstance(field, str) and key not in _FIXED_KEYS:
                result[key] = plain(field)
        return result

    def promise(value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        pid = value.get("promise_id")
        if isinstance(pid, str) and unsafe(pid):
            raise ValueError("promise_id holds a private path, address or name")
        rel = value.get("diff_path")
        if rel is not None and (rel != _diff_rel(value) or private(rel)):
            raise ValueError("diff_path must be the generated, public Out_Folder-relative name")
        result = dict(value)
        for rid in value.get("escaped_rabbit_ids", ()):
            check_name(rid)
        for key in ("proofs", "fresh_rabbits"):
            if key in value:
                result[key] = evidence(value[key])
        if isinstance(value.get("session"), dict):
            result["session"] = session(value["session"])
        for key in ("files_written", "attempt", "guard_refusals", "isolation"):
            if key in value:
                result[key] = public(value[key], key)
        if isinstance(value.get("reason"), str):
            result["reason"] = scrub_text(value["reason"])
        return result

    def record(value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        result = dict(value)
        if "spec_folder" in value:
            result["spec_folder"] = scrub_text(value["spec_folder"])
        for key in ("repo", "record_file", "planter_out", "tests_path", "kiro_cli_prefix", "usage",
                    "headcount", "escapes", "isolation_notes", "stopped"):
            if key in value:
                result[key] = public(value[key], key)
        if "promises" in value:
            result["promises"] = [promise(p) for p in value["promises"]]
        return result

    ids.learn(node)
    scrubbed = record(node) if context == "record" else evidence(node) if context == "evidence" else promise(node)
    lowered = tuple(home.casefold() for home in homes)
    for text in _texts(scrubbed):
        folded = text.casefold()
        if any(home in folded for home in lowered):
            raise ValueError("a home path is still in the record after scrubbing")
    return scrubbed


def _short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:_SHORT]


def _texts(node: Any):
    """Every text of a decoded record: values and object keys."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _texts(value)


class _Ids:
    """The public form of each proof identifier of one record (Requirement 24.2).

    A safe identifier is kept. An unsafe one keeps its safe parts: the file part (or the ``<private>``
    mask that a judge ``file`` of the same file gets), each ``::`` name (or ``<redacted>:<16 hex>``),
    and the parameter part becomes ``[<redacted>:<16 hex of the parameter text>]``. The form depends
    only on the identifier, so equal ids stay equal and ``node_file`` still names the item's file. A
    junit spelling (``a.b.test[...]``) of a node id of the record becomes the junit spelling of the
    node id's form. Two identifiers with one form refuse the record.
    """

    def __init__(self, unsafe, mask_file) -> None:
        self._unsafe = unsafe
        self._mask_file = mask_file
        self._forms: dict[str, str] = {}  # identifier -> form
        self._owners: dict[str, str] = {}  # form -> identifier
        self._junit: dict[str, str] = {}  # junit spelling of an unsafe node id -> junit spelling of its form
        self._swaps = _Prefixes(())

    def learn(self, node: Any) -> None:
        """Give every identifier of ``node`` its form, node ids first, then the junit spellings."""
        from redrabbit.hardener.proofs import _junit_spelling

        found: list[str] = []
        _collect_ids(node, found)
        nodes = [i for i in found if "::" in i.split("[", 1)[0]]
        for item in nodes:
            form = self.public(item)
            if form != item:
                self._junit.setdefault(_junit_spelling(item), _junit_spelling(form))
        for item in found:
            self.public(item)
        self._swaps = _Prefixes((raw, form) for raw, form in self._forms.items() if raw != form)

    def public(self, text: str) -> str:
        form = self._forms.get(text)
        if form is None:
            if not self._unsafe(text):
                form = text
            elif text in self._junit:
                form = self._junit[text]
            else:
                form = self._build(text)
            if self._unsafe(_DIGEST_FORM.sub("<x>", form)):
                raise ValueError("a proof identifier holds a private path or name")
            self._forms[text] = form
        if self._owners.setdefault(form, text) != text:
            raise ValueError("two proof identifiers have one redacted form")
        return form

    def _build(self, text: str) -> str:
        head, bracket, params = text.partition("[")
        parts = head.split("::")
        first = parts[0]
        if self._unsafe(first):
            first = self._mask_file(first) if len(parts) > 1 else f"<redacted>:{_short(first)}"
        names = [name if not self._unsafe(name) else f"<redacted>:{_short(name)}" for name in parts[1:]]
        form = "::".join([first, *names])
        if bracket:
            inner = params[:-1] if params.endswith("]") else params
            form += f"[{inner}]" if not self._unsafe(f"x[{inner}]") else f"[<redacted>:{_short(inner)}]"
        return form if not self._unsafe(_DIGEST_FORM.sub("<x>", form)) else f"<redacted>:{_short(text)}"

    def swap(self, text: str) -> str:
        """``text`` with each unsafe identifier replaced by its form (before the display scrub). One pass
        from left to right: at each place the longest identifier that starts there is replaced, so the cost
        does not grow with the number of identifiers (Requirement 24.11), and it is linear in the text plus
        the identifiers whatever prefixes they share (``_Prefixes``, Requirement 24.12)."""
        return self._swaps.replace(text)


class _Prefixes:
    """An Aho-Corasick automaton over the reversed raw identifiers that ``_Ids.swap`` replaces
    (Requirement 24.12).

    ``replace`` gives, from left to right, at each place the longest identifier that starts there, with
    no overlap, and leaves the rest of the text as it is. One pass over the reversed text finds, for each
    place, the longest identifier that starts there: a match of a reversed identifier that ends at a
    place of the reversed text is an identifier that starts at that place of the text, and each node keeps
    the deepest identifier of its failure chain. A second pass from left to right takes the matches that
    do not overlap. Each reversed identifier is inserted into the trie directly, with no sort and no
    comparison of one identifier with another, so building costs one step per character of the
    identifiers. The scan is driven by the root transition dictionary and the goto and failure links: one
    dictionary lookup per character at the root, so its cost does not grow with the number of identifiers
    or of their distinct last characters, and at most two steps per character of the text in all (one
    forward move, failure moves paid by earlier forward moves), whatever prefixes the identifiers share.
    """

    def __init__(self, pairs) -> None:
        table: dict[str, str] = {}
        for raw, form in pairs:
            if raw:
                table[raw] = form
        goto: list[dict[str, int]] = [{}]  # node -> character -> child; node 0 is the root
        depth = [0]  # length of the reversed prefix that a node stands for
        forms: list[str | None] = [None]  # the form of the identifier that ends at a node, if any
        for raw, form in table.items():
            node = 0
            for ch in reversed(raw):
                child = goto[node].get(ch)
                if child is None:
                    child = len(goto)
                    goto[node][ch] = child
                    goto.append({})
                    depth.append(depth[node] + 1)
                    forms.append(None)
                node = child
            forms[node] = form
        fail = [0] * len(goto)
        best = [0] * len(goto)  # the deepest node with a form in a node's failure chain, or 0
        queue = deque()
        for child in goto[0].values():
            best[child] = child if forms[child] is not None else 0
            queue.append(child)
        while queue:  # breadth first, so the failure target of a child is done before the child
            node = queue.popleft()
            for ch, child in goto[node].items():
                link = fail[node]
                while link and ch not in goto[link]:
                    link = fail[link]
                link = goto[link].get(ch, 0)
                fail[child] = link
                best[child] = child if forms[child] is not None else best[link]
                queue.append(child)
        self._goto, self._fail, self._best, self._depth, self._forms = goto, fail, best, depth, forms

    def replace(self, text: str) -> str:
        goto, fail, best, depth, forms = self._goto, self._fail, self._best, self._depth, self._forms
        root = goto[0].get
        if not goto[0] or not text:
            return text
        reverse = text[::-1]
        last = len(reverse) - 1
        # Matches by place of the text, in decreasing order: the start and the node of the identifier.
        starts, nodes = array("q"), array("q")
        state = 0
        for index, ch in enumerate(reverse):
            if state:
                while state and ch not in goto[state]:
                    state = fail[state]
                state = goto[state].get(ch, 0)
            else:
                state = root(ch, 0)
            if state:
                hit = best[state]
                if hit:
                    starts.append(last - index)
                    nodes.append(hit)
        if not starts:
            return text
        parts: list[str] = []
        done = 0
        for k in range(len(starts) - 1, -1, -1):
            start = starts[k]
            if start < done:
                continue
            node = nodes[k]
            parts.append(text[done:start])
            parts.append(forms[node])
            done = start + depth[node]
        parts.append(text[done:])
        return "".join(parts)

def _collect_ids(node: Any, found: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "node_id" and isinstance(value, str):
                found.append(value)
            elif key in _ID_LIST_KEYS and isinstance(value, list):
                found.extend(item for item in value if isinstance(item, str))
            elif key == "outcomes" and isinstance(value, list):
                found.extend(pair[0] for pair in value if isinstance(pair, (list, tuple)) and pair
                             and isinstance(pair[0], str))
            elif key == "phase_errors" and isinstance(value, list):
                found.extend(pair[1] for pair in value if isinstance(pair, (list, tuple)) and len(pair) == 2
                             and isinstance(pair[1], str))
            else:
                _collect_ids(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_ids(value, found)


def _record_text(record: Any) -> str:
    from redrabbit.hardener import hardenrecord

    parsed = hardenrecord.to_dict(dict(record) if isinstance(record, Mapping) else record)
    hardenrecord.validate(parsed)
    scrubbed = _scrub_tree(parsed)
    text = json.dumps(scrubbed, indent=2) + "\n"
    _refuse_absolute(json.loads(text))
    hardenrecord.loads(text)
    return text


def _refuse_absolute(data: Any) -> None:
    """The final guard (Requirement 24.10): every value and key of the serialised record, the
    ``PRIVATE_KEYS`` included, is read again, and an absolute path in any form refuses the record."""
    for text in _texts(data):
        if _has_absolute(text):
            raise ValueError("an absolute path is still in the record after scrubbing; "
                             "the record was not written")


def _run_stopped_for_diffs(record: Any) -> bool:
    if _get(record, "stopped") is not None:
        return True
    headcount = _get(record, "headcount")
    return _get(headcount, "result") != "passed" or bool(_get(record, "escapes"))


def _diff_rel(entry: Any) -> str:
    return f"{promise_folder_name(_get(entry, 'promise_position'), _get(entry, 'promise_id'))}/{DIFF_NAME}"


def _wants_diff(entry: Any) -> bool:
    return bool(_get(entry, "selected")) and _get(entry, "failing_proof") not in NO_DIFF_PROOFS


def write_out_folder(out: Path, record: Any, diffs: Mapping[str, bytes]) -> list[Path]:
    """Write the diff files, then the record. Return the paths in write order.

    ``diffs`` maps a promise id to the bytes of its Proposed_Diff. A diff for a promise that may
    not have a file (unselected, ``attempt check``, ``hardener session``, or an unknown id) is a
    bug and raises ``ValueError`` before anything is written, and so is a diff that holds the home
    path or user name of the running process. A stopped run (any non-null ``stopped``, or a
    headcount that did not pass, or a recorded escape) writes the record only. Nothing is written when ``out``, a promise folder or
    a target file is a link, or resolves outside ``out``.
    """
    out = Path(out)
    entries = {_get(e, "promise_id"): e for e in _get(record, "promises", ())}
    text = _record_text(record)
    if "\r" in text:
        raise ValueError("the record text must not contain a carriage return")
    stopped_run = _run_stopped_for_diffs(record)
    plan: list[tuple[Path, bytes]] = []
    for promise_id, data in diffs.items():
        if stopped_run:
            continue
        entry = entries.get(promise_id)
        if entry is None or not _wants_diff(entry):
            raise ValueError(f"no diff file is allowed for promise {promise_id!r}")
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError(f"the diff of promise {promise_id!r} is not bytes")
        rel = _diff_rel(entry)
        stored = _get(entry, "diff_path")
        if stored is not None and stored != rel:
            raise ValueError(f"diff_path {stored!r} of promise {promise_id!r} is not {rel!r}")
        if _holds_identity(bytes(data)):
            raise ValueError(f"the diff of promise {promise_id!r} holds a private home path or user name")
        plan.append((out / rel, bytes(data)))
    record_path = out / RECORD_NAME
    for path in [p for p, _ in plan] + [record_path]:
        _check_inside(out, path)
    pins = _pin_folders(out, record_path)
    out.mkdir(parents=True, exist_ok=True)
    _check_folders(out, record_path, pins)
    pins.update(_pin_folders(out, record_path))
    written: list[Path] = []
    for path, data in plan:
        _check_folders(out, path, pins)
        pins.update(_pin_folders(out, path))
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_folders(out, path, pins)
        pins.update(_pin_folders(out, path))
        atomic_write_bytes(path, data, root=out)
        _check_folders(out, path, pins)
        written.append(path)
    _check_folders(out, record_path, pins)
    atomic_write_bytes(record_path, text.encode("utf-8"), root=out)
    _check_folders(out, record_path, pins)
    written.append(record_path)
    return written


def apply_lines(record: Any, repo: Path, out: Path | None = None) -> list[str]:
    """``POSIX_NOTE``, then one ``git -C <repo> apply <diff>`` line per selected CLOSED entry.

    The lines are POSIX shell commands (``shlex`` quoting); the first line is a comment that says so.
    Nothing is returned for a stopped run (non-null ``stopped``, headcount not passed, or escapes) and when
    no entry is selected and CLOSED. The diff path is the entry's ``diff_path``, made absolute
    under ``out`` when ``out`` is given.
    """
    if _run_stopped_for_diffs(record):
        return []
    lines: list[str] = []
    for entry in _get(record, "promises", ()):
        if not (_get(entry, "selected") is True and _get(entry, "state") == "CLOSED"):
            continue
        rel = _get(entry, "diff_path")
        if not rel:
            raise ValueError(f"promise {_get(entry, 'promise_id')!r} is CLOSED without a diff path")
        diff = str(Path(out) / rel) if out is not None else str(rel)
        lines.append(f"git -C {shlex.quote(str(repo))} apply {shlex.quote(diff)}")
    return [POSIX_NOTE, *lines] if lines else []
