"""Worktree preparation: the strip, the hiding of deleted paths and the leak scan (task 3.1).

``prepare_worktree(handle, role, material)`` runs in every worktree that the Hardener creates for a
promise (``agent``, ``apply-check``, ``base``, ``escape``, ``fresh``, ``collateral``), after any patch
is applied and before the first Gate_Run (Requirements 6.3, 6.5, 22.8). It deletes the
Forbidden_Material from the disk, hides the deleted tracked paths from ``git status`` in the
``agent`` role, and scans the disk for what is left. Nothing is copied or linked into a worktree
(Requirement 6.11).

Every git call on a worktree goes through ``redrabbit._guard.run_git`` or ``run_git_write``, with an
argument list, a timeout and bytes where the output is NUL separated.

``hide_deleted``: the design names ``git update-index --skip-worktree -z --stdin``. The two guarded
runners do not list ``update-index``, and ``_guard.py`` is not this module's to change. The
skip-worktree bit is set here by the one write that the runner does list: a ``read-tree -mu HEAD``
under a sparse-checkout pattern file that excludes exactly the deleted paths (``core.sparseCheckout``
is given as a ``-c`` value, so no config is written, and the pattern file is removed afterwards).
Git clears the excluded paths from the index's work-tree view and sets the same bit. The
spec text (task 3.1) records that allowing ``update-index`` in ``_guard.py`` (one line) would replace it.
"""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit import _guard

__all__ = [
    "AGENT_NOTES", "FORBIDDEN_DIR_NAMES", "FORBIDDEN_FILE_NAMES", "FORBIDDEN_SUFFIXES",
    "FORBIDDEN_TREES", "MAX_DIGEST_BYTES", "MAX_TEXT_BYTES", "MIN_NEEDLE", "OTHER_NOTES", "ROLES",
    "ForbiddenError", "Material", "UnseenPathError", "PrepFacts", "ScanResult", "StripResult", "delete_forbidden",
    "forbidden_paths", "hide_deleted", "isolation_notes", "leak_scan", "prepare_worktree",
]

FORBIDDEN_FILE_NAMES = ("drill-record.json", "planter-record.json", "harden-record.json",
                        "rabbits.json", "promise-map.txt", "promise-map.html")
FORBIDDEN_SUFFIXES = (".diff",)
FORBIDDEN_DIR_NAMES = ("witnesses", "rejected", "controls")
FORBIDDEN_TREES = (".kiro/red-rabbit", ".kiro/hooks")
MIN_NEEDLE = 20
MAX_TEXT_BYTES = 2 * 1024 * 1024  # a file over this is not text-scanned (counted in ``skipped_large``)
MAX_DIGEST_BYTES = 4 * 1024 * 1024  # a file over this is not hashed (it cannot be Forbidden_Material)
ROLES = ("agent", "apply-check", "base", "escape", "fresh", "collateral")
GIT_TIMEOUT = 300.0
_DELETED_LIST_LIMIT = 200

# Fixed texts (Requirement 6.9, design "Hardener worktree preparation").
AGENT_NOTES = (
    "Forbidden material (witnesses, rabbit diffs and manifests, drill, planter and harden records, "
    "repository hooks) is deleted from the disk of each hardener worktree and hidden from git status "
    "with skip-worktree, then a leak scan checks the disk. Reads outside the worktree are refused by "
    "the Kiro hook (--read-root), which Kiro treats as no block if the hook cannot start. Not covered: "
    "the worktree's .git entry links to the Repo; witness-like text inside a file with an unlisted "
    "name; example code inside docstrings of source files; what the model learned in training. On "
    "kiro-cli 3.5.0 (22 Nov 2026) a read_file of a ~ path outside the worktree succeeded before the "
    "read check existed."
)
OTHER_NOTES = (
    "Forbidden material is deleted from the disk of this worktree and a leak scan checks the disk "
    "before any test runs; the tree is exported without .git and the test runs in an operating-system "
    "sandbox that grants read access to the tree and the interpreter and write access to the "
    "Proof_Scratch only. Not covered: a test process controls its own verdict; the test may read its "
    "whole tree and the interpreter; a production package named witnesses, rejected or controls is "
    "deleted from every proof tree; CPU and memory are limited by the timeout only; a kernel or "
    "sandbox flaw defeats the boundary."
)


class ForbiddenError(OSError):
    """A strip or a git step that could not be completed; ``path`` names the file it concerned."""

    def __init__(self, message: str, path: str = "") -> None:
        super().__init__(message)
        self.path = path
        self.deleted: tuple[str, ...] = ()  # the files really deleted before this fault (set before the re-raise)


class UnseenPathError(ForbiddenError):
    """A path that could not be listed, stat-ed, read or measured safely (fail closed, never skipped)."""


@dataclass(frozen=True)
class Material:
    """What the leak scan compares with."""

    digests: frozenset[str] = frozenset()  # sha256 of every diff, witness, manifest and record file
    needles: tuple[str, ...] = ()  # patch, claim and situation texts of every Code_Rabbit
    extra_paths: tuple[str, ...] = ()  # Record_File and Planter_Out, repo-relative, when inside the Repo


@dataclass(frozen=True)
class StripResult:
    deleted: tuple[str, ...]  # repo-relative POSIX paths of every deleted file
    hidden: tuple[str, ...]  # the paths marked skip-worktree (the tracked ones of ``deleted``)


@dataclass(frozen=True)
class ScanResult:
    clean: bool
    first: str | None  # the first matching path, repo-relative POSIX
    scanned: int  # files read or hashed
    skipped_large: int  # files over the size limits, counted and not read


@dataclass(frozen=True)
class PrepFacts:
    """The facts of one preparation (Requirement 6.9, 16.11)."""

    role: str
    deleted_count: int
    deleted_paths: tuple[str, ...]  # the first 200
    leak_scan: str  # "clean", the first matching path, or "not run: <reason>"
    fault: str  # "" or the setup fault
    isolation_notes: str
    scanned: int = 0
    skipped_large: int = 0
    hidden_count: int = 0
    deleted_all: tuple[str, ...] = field(default=(), compare=False, repr=False)
    hidden_all: tuple[str, ...] = field(default=(), compare=False, repr=False)


def isolation_notes(role: str) -> str:
    """The fixed ``isolation_notes`` text of a role."""
    return AGENT_NOTES if role == "agent" else OTHER_NOTES


# ---------------------------------------------------------------------------
# the pure rule
# ---------------------------------------------------------------------------


def _fold(path: str) -> str:
    return str(path).replace("\\", "/").casefold()


def _is_forbidden(path: str, extras: Sequence[str]) -> bool:
    folded = _fold(path)
    comps = [c for c in folded.split("/") if c]
    if not comps:
        return False
    if len(comps) > 2 and comps[0] == ".kiro" and comps[1] in ("red-rabbit", "hooks"):
        return True
    name = comps[-1]
    if name in FORBIDDEN_FILE_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
        return True
    if any(c in FORBIDDEN_DIR_NAMES for c in comps[:-1]):
        return True
    joined = "/".join(comps)
    return any(joined == e or joined.startswith(e + "/") for e in extras)


def forbidden_paths(tracked: Sequence[str], extra_paths: Sequence[str]) -> list[str]:
    """Every path of ``tracked`` that is Forbidden_Material. Pure.

    Compared with ``casefold`` and ``\\`` read as ``/``. A path is forbidden when it lies under
    ``.kiro/red-rabbit/`` or ``.kiro/hooks/``, when its file name is one of ``FORBIDDEN_FILE_NAMES``
    or ends in ``.diff``, when a folder of its path is named ``witnesses``, ``rejected`` or
    ``controls``, or when it equals or lies under an ``extra_paths`` entry. The order of ``tracked``
    is kept and a path appears once.
    """
    extras = [e for e in (_fold(p).strip("/") for p in extra_paths) if e]
    out: list[str] = []
    seen: set[str] = set()
    for path in tracked:
        if path in seen:
            continue
        if _is_forbidden(path, extras):
            seen.add(path)
            out.append(path)
    return out


# ---------------------------------------------------------------------------
# the disk
# ---------------------------------------------------------------------------


def _refuse_long(path: str, rel: str, *, listing: bool = False) -> None:
    """Raise ``UnseenPathError`` when ``path`` is too long to check safely (Windows only)."""
    problem = _guard._length_problem(path, listing=listing)
    if not problem and os.name == "nt":
        # Windows counts UTF-16 code units, so a path with characters outside the BMP is longer than len() says
        limit = _guard._WIN_LIST_LIMIT if listing else _guard._WIN_LIMIT
        if len(os.path.abspath(path).encode("utf-16-le", "surrogatepass")) // 2 >= limit:
            problem = f"path too long to check safely (UTF-16 units): {path}"
    if problem:
        raise UnseenPathError(f"cannot check {rel}: {problem}", rel)


def _walk(root: Path) -> Iterable[tuple[str, os.stat_result]]:
    """Every non-folder entry below ``root`` as ``(repo-relative POSIX path, lstat)``.

    The top-level ``.git`` entry is skipped and no link is followed (a link is listed as itself).
    Fails closed: a folder that cannot be listed, an entry that cannot be stat-ed and a path at or
    over the Windows length limits, counted in characters and in UTF-16 code units (which Python reads as "absent"
    without long-path support), raise
    ``UnseenPathError`` naming the path, so the strip never reports a tree clean that it did not see.
    """
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        folder, rel = stack.pop()
        _refuse_long(str(folder), rel or ".", listing=True)
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise UnseenPathError(
                f"cannot list {rel or chr(46)}: {type(exc).__name__}", rel or ".") from exc
        for entry in entries:
            if not rel and entry.name == ".git":
                continue
            child = f"{rel}/{entry.name}" if rel else entry.name
            _refuse_long(entry.path, child)
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise UnseenPathError(f"cannot stat {child}: {type(exc).__name__}", child) from exc
            is_link = stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)
            if stat.S_ISDIR(st.st_mode) and not is_link:
                stack.append((Path(entry.path), child))
            else:
                yield child, st


def _git_text(args: list[str], cwd: Path, *, binary: bool = False) -> subprocess.CompletedProcess:
    proc = _guard.run_git(args, str(cwd), protected=True, timeout=GIT_TIMEOUT, binary=binary)
    if isinstance(proc, _guard.GitRefused) or proc.returncode != 0:
        err = proc.stderr
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        raise ForbiddenError(f"git {args[0]} failed: {str(err).strip()[:300]}")
    return proc


def tracked_paths(worktree: Path) -> list[str]:
    """The paths of the index of ``worktree`` (``git ls-files -s -z``), in git's order."""
    proc = _git_text(["ls-files", "-s", "-z"], worktree, binary=True)
    paths: list[str] = []
    for record in bytes(proc.stdout).split(b"\0"):
        if not record:
            continue
        _meta, _tab, name = record.partition(b"\t")
        if name:
            paths.append(name.decode("utf-8", errors="replace"))
    return paths


def _remove_file(path: Path) -> None:
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # clear a read-only bit first
        os.remove(path)


def _prune_empty(root: Path, folders: Iterable[Path]) -> None:
    """Remove the folders that the strip emptied, deepest first, never ``root`` and never ``.git``."""
    for folder in sorted(set(folders), key=lambda p: len(p.parts), reverse=True):
        current = folder
        while current != root and root in current.parents:
            try:
                os.rmdir(current)
            except OSError:
                break
            current = current.parent


def _is_reparse_or_link(info: os.stat_result) -> bool:
    """True when ``info`` (from ``lstat``) is a symbolic link, a junction or any other reparse point.

    On POSIX only ``S_ISLNK`` applies. On Windows a junction and a symlink both carry the
    reparse-point attribute and a non-zero reparse tag, so checking either catches every kind
    (including an app-exec link), which is the fail-closed answer: refuse any reparse point.
    """
    if stat.S_ISLNK(info.st_mode):
        return True
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    return getattr(info, "st_reparse_tag", 0) != 0


def _norm_real(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(str(path))).replace("\\", "/")


def _assert_unlinked_ancestors(root: Path, rel: str) -> None:
    """Refuse the whole strip unless every ancestor of ``rel`` under ``root`` is a real directory.

    The candidate paths come from the git index, which is stale: a patch can delete a tracked file
    and replace its parent folder with a symbolic link (a junction on Windows) to an outside folder,
    so that deleting or chmod-ing the "tracked" path would reach outside the worktree. Before any
    strip mutation this walks from ``root`` down to the candidate's parent with ``lstat``, never
    following a link, and raises ``ForbiddenError`` (so the strip fails closed) when the root or any
    ancestor is a symlink, a junction or another reparse point, or when the parent resolves outside
    ``root``. A missing ancestor is not a fault: the candidate cannot be reached, so there is nothing
    to delete and ``delete_forbidden`` treats it as an already-deleted tracked path.
    """
    parts = [p for p in rel.split("/") if p and p != "."]
    entry = root
    for depth, component in enumerate(("", *parts[:-1])):
        if component:
            entry = entry / component
        _refuse_long(str(entry), rel)
        try:
            info = os.lstat(entry)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise ForbiddenError(f"cannot check an ancestor of {rel}: {type(exc).__name__}", rel) from exc
        if _is_reparse_or_link(info):
            where = "the worktree root" if depth == 0 else f"ancestor {entry.relative_to(root).as_posix()!r}"
            raise ForbiddenError(
                f"refusing the strip: {where} of {rel} is a symlink, junction or reparse point", rel)
    parent = root.joinpath(*parts[:-1]) if len(parts) > 1 else root
    real_root = _norm_real(root)
    real_parent = _norm_real(parent)
    if real_parent != real_root and not real_parent.startswith(real_root + "/"):
        raise ForbiddenError(f"refusing the strip: {rel} resolves outside the worktree", rel)


def delete_forbidden(worktree: Path, tracked: Sequence[str], extra: Sequence[str]) -> StripResult:
    """Delete every forbidden file from the disk of ``worktree``.

    The candidates are the tracked paths and every file that is on the disk (a patch can have made
    one that git does not track). Before each candidate is touched, every ancestor from the worktree
    root down is checked with ``lstat`` (``_assert_unlinked_ancestors``): a symlink, junction or
    reparse-point ancestor, or a parent that resolves outside the worktree, refuses the whole strip,
    so the strip never deletes or chmods through a link into an outside folder. A link is deleted as
    itself, never followed. Folders that the deletion emptied are removed. Raises ``ForbiddenError``
    naming the path that could not be deleted. Nothing is copied or linked in.
    """
    root = Path(worktree)
    on_disk = [rel for rel, _st in _walk(root)]
    on_disk_set = set(on_disk)
    candidates = forbidden_paths([*tracked, *on_disk], extra)
    tracked_set = set(tracked)
    listed_as: dict[str, int] = {}  # how many distinct spellings of each normcase name the walk listed
    for name in on_disk_set:
        listed_as[os.path.normcase(name)] = listed_as.get(os.path.normcase(name), 0) + 1
    removed: set[str] = set()  # normcase of every file really removed
    deleted: list[str] = []
    emptied: list[Path] = []
    try:
        for rel in candidates:
            target = root.joinpath(*rel.split("/"))
            _refuse_long(str(target), rel)  # a long path reads as absent: refuse, never count it deleted
            _assert_unlinked_ancestors(root, rel)  # fail closed before any unlink or chmod
            try:
                st = os.lstat(target)
            except FileNotFoundError as exc:
                key = os.path.normcase(rel)
                alias = key in removed and listed_as.get(key) == 1
                if rel in on_disk_set and not alias:
                    # the walk listed this exact spelling, so it is there: lstat cannot see it (a long path).
                    # normcase alone is no proof of an alias (a directory can hold both spellings). The skip needs
                    # evidence: a spelling of this name was removed and the walk listed only this one spelling,
                    # so the removed file and this name are one entry. Otherwise fail closed.
                    raise UnseenPathError(f"cannot check {rel}: listed but not found by lstat", rel) from exc
                if rel in tracked_set:
                    deleted.append(rel)  # already gone from the disk: it is still a deleted tracked path
                continue
            except OSError as exc:
                raise ForbiddenError(f"cannot read {rel}: {type(exc).__name__}", rel) from exc
            if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                continue
            try:
                _remove_file(target)
            except OSError as exc:
                raise ForbiddenError(f"cannot delete {rel}: {type(exc).__name__}", rel) from exc
            deleted.append(rel)
            removed.add(os.path.normcase(rel))
            emptied.append(target.parent)
    except ForbiddenError as exc:
        exc.deleted = tuple(deleted)  # the deletions already made are still reported
        raise
    _prune_empty(root, emptied)
    hidden = tuple(p for p in deleted if p in tracked_set)
    return StripResult(deleted=tuple(deleted), hidden=hidden)


def _sparse_pattern(path: str) -> str:
    """A sparse-checkout line that excludes exactly ``path`` (a gitignore pattern, anchored)."""
    if "\n" in path or "\r" in path or "\0" in path:
        raise ForbiddenError("a path with a line break cannot be hidden", path)
    out = []
    for ch in path:
        out.append("\\" + ch if ch in "\\*?[]!#" else ch)
    text = "".join(out)
    if text.endswith(" "):
        text = text[:-1] + "\\ "
    return "!/" + text


def hide_deleted(worktree: Path, paths: Sequence[str]) -> None:
    """Mark every path of ``paths`` skip-worktree in the index of the linked worktree ``worktree``.

    See the module docstring: one guarded ``read-tree -mu HEAD`` under a temporary pattern file.
    The paths must be tracked and already deleted from the disk. Raises ``ForbiddenError`` when git
    refuses or fails. With no path nothing is run.
    """
    if not paths:
        return
    root = Path(worktree)
    gitdir = Path(_git_text(["rev-parse", "--absolute-git-dir"], root).stdout.strip())
    lines = ["/*", *(_sparse_pattern(p) for p in paths)]
    info = gitdir / "info"
    pattern_file = info / "sparse-checkout"
    try:
        info.mkdir(exist_ok=True)
        with open(pattern_file, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as exc:
        raise ForbiddenError(f"cannot write the hiding pattern: {type(exc).__name__}") from exc
    try:
        proc = _guard.run_git_write(
            ["read-tree", "-mu", "HEAD"], str(root), timeout=GIT_TIMEOUT,
            config=("core.sparseCheckout=true", "core.sparseCheckoutCone=false"), binary=True)
    finally:
        try:
            os.remove(pattern_file)
        except OSError:
            pass
    if isinstance(proc, _guard.GitRefused) or proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace") if isinstance(proc.stderr, bytes) else str(proc.stderr)
        raise ForbiddenError(f"hiding the deleted paths failed: {err.strip()[:300]}")


def _status_first(worktree: Path) -> str:
    """The first entry of ``git status --porcelain=v1 -z --untracked-files=all``, or ``""``."""
    proc = _git_text(["status", "--porcelain=v1", "-z", "--untracked-files=all"], worktree, binary=True)
    data = bytes(proc.stdout)
    if not data:
        return ""
    return data.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def leak_scan(worktree: Path, material: Material) -> ScanResult:
    """Walk the disk of ``worktree`` and report the first file that is Forbidden_Material.

    The top-level ``.git`` entry is skipped and no link is followed. A file is flagged when its path
    is forbidden by name, folder or location, when the sha256 of the whole file is in
    ``material.digests``, or when its text (UTF-8, ``errors="replace"``, files up to 2 MB) holds a
    needle of at least ``MIN_NEEDLE`` characters. A shorter needle matches only a file that is equal
    to it. Files over the size limits are counted in ``skipped_large``.
    Raises ``UnseenPathError`` when any folder or file cannot be listed, stat-ed or read: the disk is
    never reported clean over a part of the tree that was not seen.
    """
    root = Path(worktree)
    extras = [e for e in (_fold(p).strip("/") for p in material.extra_paths) if e]
    needles = [n for n in material.needles if isinstance(n, str) and n.strip()]
    long_needles = [n for n in needles if len(n) >= MIN_NEEDLE]
    short_needles = {n.strip() for n in needles if len(n) < MIN_NEEDLE}
    scanned = skipped = 0
    first: str | None = None
    for rel, st in _walk(root):
        if first is None and _is_forbidden(rel, extras):
            first = rel
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_size == 0:
            continue
        if st.st_size > MAX_DIGEST_BYTES:
            skipped += 1
            continue
        try:
            data = (root.joinpath(*rel.split("/"))).read_bytes()
        except OSError as exc:
            raise UnseenPathError(f"cannot read {rel}: {type(exc).__name__}", rel) from exc
        scanned += 1
        if first is None and hashlib.sha256(data).hexdigest() in material.digests:
            first = rel
        if first is None and (long_needles or short_needles):
            if len(data) > MAX_TEXT_BYTES:
                skipped += 1
            else:
                text = data.decode("utf-8", errors="replace")
                if text.strip() in short_needles or any(n in text for n in long_needles):
                    first = rel
        if first is not None:
            break
    return ScanResult(clean=first is None, first=first, scanned=scanned, skipped_large=skipped)


def _facts(role: str, strip: StripResult | None, leak: str, fault: str, scan: ScanResult | None) -> PrepFacts:
    deleted = strip.deleted if strip is not None else ()
    return PrepFacts(
        role=role, deleted_count=len(deleted), deleted_paths=tuple(deleted[:_DELETED_LIST_LIMIT]),
        leak_scan=leak, fault=fault, isolation_notes=isolation_notes(role),
        scanned=scan.scanned if scan is not None else 0,
        skipped_large=scan.skipped_large if scan is not None else 0,
        hidden_count=len(strip.hidden) if strip is not None else 0, deleted_all=tuple(deleted),
        hidden_all=tuple(strip.hidden) if strip is not None else ())


def prepare_worktree(handle: object, role: str, material: Material) -> PrepFacts:
    """Strip, hide (``agent`` only), check the status (``agent`` only) and leak-scan one worktree.

    ``handle`` is the object that ``drill.live_worktree`` yields (or a path). Never raises for a
    fault of the worktree: the fault is in ``PrepFacts.fault``. In a proof role a strip fault and a
    leak-scan match both read ``forbidden material on disk: <first path>`` (Requirement 22.8); in the
    ``agent`` role a match reads the same, a status that is not empty after the strip reads
    ``worktree not clean after the strip: <first entry>``, and any other fault names the step.
    """
    if role not in ROLES:
        raise ValueError(f"unknown worktree role: {role!r}")
    root = Path(os.fspath(getattr(handle, "path", handle)))  # type: ignore[call-overload]
    strip: StripResult | None = None
    try:
        tracked = tracked_paths(root)
        strip = delete_forbidden(root, tracked, material.extra_paths)
        if role != "agent":
            strip = StripResult(deleted=strip.deleted, hidden=())  # only the agent role hides what it deleted
        else:
            hide_deleted(root, strip.hidden)
            entry = _status_first(root)
            if entry:
                return _facts(role, strip, "not run: status not empty", f"worktree not clean after the strip: {entry}", None)
    except UnseenPathError as exc:
        strip = strip or StripResult(exc.deleted, ())
        return _facts(role, strip, "not run: unseen path", f"cannot check the worktree: {exc}", None)
    except ForbiddenError as exc:
        strip = strip or StripResult(exc.deleted, ())
        if role == "agent":
            return _facts(role, strip, "not run: strip failed", f"strip failed: {exc}", None)
        return _facts(role, strip, "not run: strip failed",
                      f"forbidden material on disk: {exc.path or 'unknown path'}", None)
    try:
        scan = leak_scan(root, material)
    except UnseenPathError as exc:
        return _facts(role, strip, "not run: unseen path", f"cannot check the worktree: {exc}", None)
    if not scan.clean:
        return _facts(role, strip, str(scan.first), f"forbidden material on disk: {scan.first}", scan)
    return _facts(role, strip, "clean", "", scan)
