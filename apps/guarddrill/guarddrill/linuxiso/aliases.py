"""Alias detection: does a path reach a Protected_Location by another route?

Standard library only. The three checks are independent and any one refuses:

1. Lexical and ``/proc`` routes: a path under ``/proc``, ``/sys``, ``/run``, ``/var/run``,
   ``/dev/shm``, ``/dev/mqueue`` or ``/dev/fd`` is refused whatever it names, and a spelling
   with extra slashes, ``/./`` or ``a/..`` is judged after normalisation.
2. Identity: the ``(st_dev, st_ino)`` of the candidate, and of each ancestor of it (walked with
   ``..`` through descriptors), against the identity of each Protected_Location and of each
   ancestor of that location. A bind mount shows the same pair at two paths.
3. The mount table (``/proc/self/mountinfo``): the same ``major:minor`` with a ``root`` that
   equals, contains or lies inside the Protected_Location's root, and overlay mounts whose
   layer directories overlap a Protected_Location. A table that cannot be read or parsed is a
   ``MountInfoError``, and the caller refuses (fail closed).

``/proc/self/mountinfo`` is read only on Linux. The module imports and its parsing runs on any
host, which is why the tests of the pure parts run on Windows too.
"""

from __future__ import annotations

import os
import posixpath
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

RUNTIME_FOLDERS = ("/proc", "/sys", "/run", "/var/run", "/dev/shm", "/dev/mqueue", "/dev/fd")
_PROC_ROUTES = (
    (re.compile(r"^/proc/(self|\d+|thread-self)/root(/|$)"), "/proc/<pid>/root"),
    (re.compile(r"^/proc/(self|\d+|thread-self)/cwd(/|$)"), "/proc/<pid>/cwd"),
    (re.compile(r"^/proc/(self|\d+|thread-self)/fd(/|$)"), "/proc/<pid>/fd"),
    (re.compile(r"^/proc/(self|\d+|thread-self)/map_files(/|$)"), "/proc/<pid>/map_files"),
)
_MAJMIN = re.compile(r"^\d+:\d+$")


class MountInfoError(Exception):
    """The mount table or a source's resolved route cannot be confirmed."""


@dataclass(frozen=True)
class MountEntry:
    mount_id: int
    parent_id: int
    major_minor: str
    root: str
    mount_point: str
    options: str
    optional: tuple[str, ...]
    fstype: str
    source: str
    super_options: str


@dataclass(frozen=True)
class Pinned:
    fd: int
    chain: tuple[tuple[int, int], ...]
    mount_id: int


def _unescape(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def parse_mountinfo(text: str) -> list[MountEntry]:
    """Parse ``/proc/self/mountinfo``. Any malformed line raises ``MountInfoError``."""
    entries: list[MountEntry] = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(" ")
        if "-" not in parts[6:]:
            raise MountInfoError("line %d has no separator" % number)
        sep = parts.index("-", 6)
        head, tail = parts[:sep], parts[sep + 1:]
        if len(head) < 6 or len(tail) != 3:
            raise MountInfoError("line %d has the wrong field count" % number)
        if not (head[0].isdigit() and head[1].isdigit()) or not _MAJMIN.match(head[2]):
            raise MountInfoError("line %d has a bad id or major:minor" % number)
        if not head[3].startswith("/") or not head[4].startswith("/"):
            raise MountInfoError("line %d has a relative root or mount point" % number)
        entries.append(MountEntry(
            int(head[0]), int(head[1]), head[2], _unescape(head[3]), _unescape(head[4]), head[5],
            tuple(head[6:]), tail[0], _unescape(tail[1]), tail[2]))
    return entries


def overlay_dirs(entry: MountEntry) -> list[str]:
    """The layer directories of an overlay entry (lower, upper, work), in that order."""
    if entry.fstype != "overlay":
        return []
    out: list[str] = []
    for option in entry.super_options.split(","):
        key, _, value = option.partition("=")
        if key == "lowerdir":
            out.extend(p for p in value.split(":") if p)
        elif key in ("upperdir", "workdir") and value:
            out.append(value)
    return out


def read_mountinfo() -> list[MountEntry] | None:
    """The table of this process, or None where there is none (not Linux)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as handle:
            return parse_mountinfo(handle.read())
    except OSError as error:
        raise MountInfoError("cannot read the mount table: %s" % error) from None


def _norm(path: str) -> str:
    text = str(path).replace("\\", "/")
    text = re.sub(r"^/{2,}", "/", text)  # POSIX keeps a leading //, Linux reads it as /
    return posixpath.normpath(text) if text else text


def _inside(path: str, root: str) -> bool:
    if root == "/":
        return True
    return path == root or path.startswith(root.rstrip("/") + "/")


def runtime_route(path: str) -> str | None:
    """The route name when ``path`` (after normalisation) is under a runtime folder."""
    norm = _norm(path)
    for pattern, name in _PROC_ROUTES:
        if pattern.match(norm):
            return name
    for folder in RUNTIME_FOLDERS:
        if _inside(norm, folder):
            return "runtime folder " + folder
    return None


def resolve_path(path: str) -> tuple[str, str | None]:
    """Resolve a source in lookup order, stopping before following a runtime route."""
    spelling = str(path).replace("\\", "/")
    prefix: list[str] = []
    for component in spelling.split("/"):
        if component == "..":
            break
        if component and component != ".":
            prefix.append(component)
    route = runtime_route("/" + "/".join(prefix)) if spelling.startswith("/") else None
    if route is not None:
        return _norm(spelling), route
    if os.name != "posix":
        norm = _norm(spelling)
        return norm, runtime_route(norm)
    norm = "/" if spelling.startswith("/") else os.getcwd()
    route = runtime_route(norm)
    if route is not None:
        return norm, route
    pending = list(reversed(spelling.split("/")))
    followed = 0
    while pending:
        component = pending.pop()
        if not component or component == ".":
            continue
        if component == "..":
            norm = posixpath.dirname(norm)
            continue
        current = posixpath.join(norm, component)
        route = runtime_route(current)
        if route is not None:
            prefix = [current]
            for part in reversed(pending):
                if part == "..":
                    break
                if part and part != ".":
                    prefix.append(part)
            return current, runtime_route("/".join(prefix))
        if not os.path.islink(current):
            norm = current
            continue
        followed += 1
        if followed > 40:  # Linux path_resolution(7): at most 40 links per lookup.
            raise MountInfoError("the source has too many symbolic links")
        try:
            target = os.readlink(current)
        except OSError:
            raise MountInfoError("cannot resolve the symbolic link in the source") from None
        if target.startswith("/"):
            norm = "/"
        pending.extend(reversed(target.split("/")))
    return _norm(norm), runtime_route(norm)


Stat = Callable[[str], "os.stat_result"]


def resolve_identity(path: str, *, stat: Stat | None = None) -> tuple[int, int] | None:
    """``(st_dev, st_ino)`` of the object ``path`` ends on, or None when it does not exist.

    The default opens the path with ``O_PATH | O_NOFOLLOW`` (no link is followed on the last
    component) and reads the identity from the descriptor.
    """
    try:
        if stat is not None:
            info = stat(path)
        else:
            flags = (getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0)
                     | getattr(os, "O_NOFOLLOW", 0))
            if getattr(os, "O_PATH", 0):
                fd = os.open(path, flags)
                try:
                    info = os.fstat(fd)
                finally:
                    os.close(fd)
            else:
                info = os.stat(path)
    except (OSError, ValueError):
        return None
    return (info.st_dev, info.st_ino)


def _chain(path: str, stat: Stat | None) -> list[tuple[int, int]]:
    """The identities of ``path`` and of each ancestor of it.

    With the default ``stat`` and a Linux host the walk goes through descriptors (``..`` of the
    open object), so it follows the kernel's parent chain and not the spelling of the path.
    With an injected ``stat`` it walks the lexical parents.
    """
    out: list[tuple[int, int]] = []
    o_path = getattr(os, "O_PATH", 0)
    if stat is None and o_path:
        try:
            fd = os.open(path, o_path | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            return out
        try:
            previous = None
            for _ in range(4096):
                info = os.fstat(fd)
                ident = (info.st_dev, info.st_ino)
                if ident == previous:
                    break
                out.append(ident)
                previous = ident
                try:
                    up = os.open("..", o_path | os.O_CLOEXEC | os.O_DIRECTORY, dir_fd=fd)
                except OSError:
                    break
                os.close(fd)
                fd = up
        finally:
            os.close(fd)
        return out
    if resolve_identity(path, stat=stat) is None:
        return out  # a path that does not exist has no identity, and no ancestor stands for it
    current = path
    seen: set[str] = set()
    while current not in seen:
        seen.add(current)
        ident = resolve_identity(current, stat=stat)
        if ident is not None:
            out.append(ident)
        parent = posixpath.dirname(current)
        if parent == current:
            break
        current = parent
    return out


def _entry_for(path: str, entries: Sequence[MountEntry]) -> MountEntry | None:
    best: MountEntry | None = None
    for entry in entries:
        if _inside(path, entry.mount_point):
            if best is None or len(entry.mount_point) >= len(best.mount_point):
                best = entry
    return best


def _fs_root(path: str, entry: MountEntry) -> str:
    """The path inside the file system that ``path`` names, given the mount that holds it."""
    if entry.mount_point == "/":
        rel = path.lstrip("/")
    else:
        rel = path[len(entry.mount_point):].lstrip("/")
    return _norm(posixpath.join(entry.root, rel)) if rel else _norm(entry.root)


def is_alias_of(candidate: str, protected: Sequence[str], *, mountinfo: str | None = None,
                stat: Stat | None = None, entries: Sequence[MountEntry] | None = None,
                pinned: Pinned | None = None
                ) -> str | None:
    """The route by which ``candidate`` reaches a Protected_Location, or None.

    ``mountinfo`` is the text of a mount table (default: this process's, on Linux);
    ``entries`` is a parsed table. ``stat`` replaces the descriptor walk (tests).
    Raises ``MountInfoError`` when the table or source route cannot be confirmed.
    """
    norm, route = resolve_path(candidate)
    if route is not None:
        return route
    if pinned is not None:
        try:
            resolved = os.readlink("/proc/self/fd/%d" % pinned.fd)
        except OSError:
            raise MountInfoError("cannot confirm the pinned source") from None
        if _norm(resolved) != _norm(candidate):
            raise MountInfoError("the pinned source changed its path")
        norm = _norm(resolved)
    route = runtime_route(norm)
    if route is not None:
        return route
    prot = [_norm(os.path.realpath(p) if os.name == "posix" else p) for p in protected]
    for root in prot:
        if root == "/":
            continue
        if _inside(norm, root) or _inside(root, norm):
            return "path overlaps the protected location " + root
    top = resolve_identity("/", stat=stat)
    candidate_chain = [i for i in (pinned.chain if pinned is not None else _chain(norm, stat))
                       if i != top]
    if candidate_chain:
        for root in prot:
            chain = [i for i in _chain(root, stat) if i != top]
            if not chain:
                continue
            if chain[0] in candidate_chain:
                return "identity of the protected location " + root
            if candidate_chain[0] in chain[1:]:
                return "identity inside the protected location " + root
    if entries is None:
        if mountinfo is not None:
            entries = parse_mountinfo(mountinfo)
        else:
            entries = read_mountinfo()
    if entries is None:
        return None
    if pinned is not None:
        mine = next((entry for entry in entries if entry.mount_id == pinned.mount_id), None)
        if mine is None or not _inside(norm, mine.mount_point):
            raise MountInfoError("cannot find the pinned mount in the mount table")
    else:
        mine = _entry_for(norm, entries)
    if mine is not None:
        mine_root = _fs_root(norm, mine)
        for root in prot:
            theirs = _entry_for(root, entries)
            if theirs is None or theirs.major_minor != mine.major_minor:
                continue
            their_root = _fs_root(root, theirs)
            if their_root == "/" and theirs.mount_point == "/":
                continue  # the root file system itself: every other path of it would match
            if _inside(mine_root, their_root) or _inside(their_root, mine_root):
                return "mount table: same device as the protected location " + root
    for entry in entries:
        if entry.fstype != "overlay" or not _inside(norm, entry.mount_point):
            continue
        for layer in overlay_dirs(entry):
            layer_norm = _norm(layer)
            for root in prot:
                if root != "/" and (_inside(layer_norm, root) or _inside(root, layer_norm)):
                    return "overlay layer of the protected location " + root
                layer_id = resolve_identity(layer_norm, stat=stat)
                root_id = resolve_identity(root, stat=stat)
                if layer_id is not None and layer_id == root_id:
                    return "overlay layer of the protected location " + root
    return None
