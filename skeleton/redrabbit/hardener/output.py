"""The Out_Folder of a hardener run (design "Output (output.py)").

The folder holds ``harden-record.json`` and, for each Selected_Hole whose failing proof is neither
``attempt check`` nor ``hardener session``, one ``p<n>-<id>/proposed-tests.diff``. An
Unselected_Hole never gets a folder. Diff files are written first and the record last, each by an
atomic replace. Nothing is ever written into the Repo, and no diff file is written when the run
stopped (any non-null ``stopped``), the headcount did not pass, or escapes were recorded.

Containment: nothing is written outside the Out_Folder. The write is refused, before any file is
created, when the Out_Folder, a promise folder or a target file is a symlink, a Windows junction or
another reparse point, or when the resolved folder of a target is outside the resolved Out_Folder.

Privacy: display text that the report site can read is scrubbed with the site's own
``redrabbit.report.redact`` (local paths, e-mail addresses, credit figures), after the home path of
the running process is replaced, and the user name of the running process is replaced by a token.
``PRIVATE_KEYS`` are the keys that ``report/hardenread.py`` never reads; they stay as written.
Promise ids, proof identifiers and generated diff names are kept exact; private identifiers
are refused. A private judge file is represented by its digest so two different files remain
different. A diff file is applied byte for byte, so a diff with the home path or user name is refused.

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
from collections.abc import Mapping
from pathlib import Path
from typing import Any

__all__ = [
    "DIFF_NAME", "NO_DIFF_PROOFS", "POSIX_NOTE", "PRIVATE_KEYS", "RECORD_NAME", "apply_lines",
    "atomic_write_bytes", "holds_private", "promise_folder_name", "scrub_identity", "scrub_text", "write_out_folder",
]

RECORD_NAME = "harden-record.json"
DIFF_NAME = "proposed-tests.diff"
NO_DIFF_PROOFS = ("attempt check", "hardener session")

# Keys of the record that the report site never reads (``report/hardenread.py`` skips them by design).
# They stay as the run wrote them, including when nested in a promise.
PRIVATE_KEYS = (
    "repo", "planter_out", "record_file", "usage", "session", "isolation", "guard_refusals",
    "escapes", "kiro_cli_prefix", "remote_snapshot",
)
USER_TOKEN = "<user>"
POSIX_NOTE = "# POSIX shell (sh, bash) commands. Do not paste them into PowerShell or cmd."
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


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


def scrub_identity(text: str) -> str:
    """``text`` with every home path form replaced by ``<path>`` and every user name by ``<user>``.

    The identity half of ``scrub_text`` without the report redaction, for short diagnostic text (the
    stderr tail of a failed self-test probe) whose plain words must stay readable.
    """
    from redrabbit.report.redact import PATH_TOKEN

    homes, users = _identity()
    for home in homes:
        text = re.sub(re.escape(home), PATH_TOKEN, text, flags=re.IGNORECASE)
    pattern = "|".join(_user_pattern(user).pattern for user in users)
    return re.sub(pattern, USER_TOKEN, text, flags=re.IGNORECASE) if pattern else text


def holds_private(text: str) -> bool:
    """True when ``text`` still holds a home path form, a user name or a private term of the allow list."""
    from redrabbit.report.allow import current, fold

    return _holds_identity(text.encode("utf-8", "replace")) or bool(current().private_matcher.any_in(fold(text)))


def scrub_text(text: str) -> str:
    """``text`` with the home path replaced, then ``report.redact`` applied, then the user name replaced."""
    from redrabbit.report.allow import current, fold
    from redrabbit.report.redact import PATH_TOKEN, REDACTED_TOKEN, redact

    if current().private_matcher.any_in(fold(text)):
        return REDACTED_TOKEN
    homes, users = _identity()
    for home in homes:
        text = re.sub(re.escape(home), PATH_TOKEN, text, flags=re.IGNORECASE)
    text = redact(text)
    pattern = "|".join(_user_pattern(user).pattern for user in users)
    return re.sub(pattern, USER_TOKEN, text, flags=re.IGNORECASE) if pattern else text


def _holds_identity(data: bytes) -> bool:
    homes, users = _identity()
    text = data.decode("utf-8", errors="replace")
    if any(home.lower() in text.lower() for home in homes):
        return True
    return any(_user_pattern(user).search(text) for user in users)


def _scrub_tree(node: Any, context: str = "record") -> Any:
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
                or ".." in path.split("/"))

    def check_id(text: str) -> None:
        if private(text) or outside(text) or has_address(text):
            raise ValueError("a proof identifier holds a private path or name")

    def visit(value: Any, scope: str) -> Any:
        if isinstance(value, list):
            return [visit(item, scope) for item in value]
        if not isinstance(value, dict):
            return value
        result = dict(value)
        if scope == "record":
            if "spec_folder" in value:
                result["spec_folder"] = scrub_text(value["spec_folder"])
            if "promises" in value:
                result["promises"] = visit(value["promises"], "promise")
        elif scope == "promise":
            pid = value.get("promise_id")
            if isinstance(pid, str) and (private(pid) or outside(pid) or has_address(pid)):
                raise ValueError("promise_id holds a private path, address or name")
            rel = value.get("diff_path")
            if rel is not None and (rel != _diff_rel(value) or private(rel)):
                raise ValueError("diff_path must be the generated, public Out_Folder-relative name")
            for key in ("proofs", "fresh_rabbits"):
                if key in value:
                    result[key] = visit(value[key], "evidence")
            if isinstance(value.get("reason"), str):
                result["reason"] = scrub_text(value["reason"])
        else:
            for key, field in value.items():
                if key == "file" and isinstance(field, str):
                    if private(field) or outside(field) or has_address(field):
                        # Item equality across phases is evidence. Distinct files must stay distinct.
                        result["file"] = "<private>:" + hashlib.sha256(field.encode("utf-8")).hexdigest()
                    if result["file"].startswith("<private>:"):
                        if masked_files.setdefault(result["file"], field) != field:
                            raise ValueError("private judge file mask collision")
                elif key in ("reason", "detail", "bug_shape", "quote", "diff", "fault") and isinstance(field, str):
                    result[key] = scrub_text(field) if field else field
                elif key == "errors" and isinstance(field, list):
                    result[key] = [scrub_text(error) for error in field]
                elif key in ("node_id", "rabbit_id", "planter_rabbit_id", "label") and isinstance(field, str):
                    check_id(field)
                elif key in ("added_test_ids", "selected_test_ids", "executed_test_ids", "failing_test_ids", "started"):
                    for item in field:
                        check_id(item)
                elif key == "outcomes":
                    for item, _ in field:
                        check_id(item)
                elif key == "phase_errors":
                    for _, item in field:
                        check_id(item)
                elif isinstance(field, (list, dict)):
                    result[key] = visit(field, "evidence")
        return result

    return visit(node, context)


def _record_text(record: Any) -> str:
    from redrabbit.hardener import hardenrecord

    parsed = hardenrecord.to_dict(dict(record) if isinstance(record, Mapping) else record)
    hardenrecord.validate(parsed)
    scrubbed = _scrub_tree(parsed)
    text = json.dumps(scrubbed, indent=2) + "\n"
    hardenrecord.loads(text)
    return text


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
