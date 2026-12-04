"""The immutable Linux fixture of the live "Break the guard" page, and the path-fact provider over it.

``FixtureFacts`` answers every question that ``redrabbit._guard.decide_kiro`` asks about paths, links, file
identity and the working directory from a fixed table of nodes in this module. It opens no file, makes no
call to the operating system's file, process or network interfaces, and keeps its own record of the facts it
was asked for, so a decision can show them. The path semantics are those of Linux (``posixpath``'s lexical
rules, a link-by-link lookup that stops after 40 links, errno-faithful errors) and do not depend on the host.

The tree below is data. Change a node and ``FIXTURE_DIGEST`` changes; the test pins that digest, and the
version string has to change with it.
"""

from __future__ import annotations

import errno
import hashlib
import json
import posixpath
import stat
import time
from collections import deque
from types import MappingProxyType
from typing import NamedTuple

FIXTURE_VERSION = "guard-fixture-1"
CWD = "/ws"
READ_ROOT = "/ws"
WRITE_ROOT = "/ws/src"
GUARD_PATH = "/opt/redrabbit/_guard.py"
LIVE_NAMES = ("rabbit-1",)
DEVICE = 1
MAX_LINKS = 40  # the Linux limit on links met in one lookup
NAME_MAX = 255  # the Linux limit on one path component, in bytes
MAX_STEPS = 20000
WALL_SECONDS = 0.5
MAX_LOG = 500


class Node(NamedTuple):
    kind: str  # "dir", "deny" (a directory that cannot be searched), "file" or "link"
    ino: int = 0
    nlink: int = 1
    target: str = ""


def _build() -> dict[str, Node]:
    d = Node("dir")
    table: dict[str, Node] = {
        "/": d,
        "/ws": d,
        "/ws/README.md": Node("file", 11),
        "/ws/notes.txt": Node("file", 12),
        "/ws/locked": Node("deny"),
        "/ws/src": d,
        "/ws/src/app.py": Node("file", 21),
        "/ws/src/report.txt": Node("file", 22, 2),
        "/ws/src/report-copy.txt": Node("file", 22, 2),
        "/ws/src/guard-alias": Node("file", 90, 2),
        "/ws/src/data": d,
        "/ws/src/data/table.csv": Node("file", 31),
        "/ws/src/.git": d,
        "/ws/src/.git/config": Node("file", 41),
        "/ws/src/.kiro": d,
        "/ws/src/.kiro/hooks": d,
        "/ws/src/.kiro/hooks/guard.json": Node("file", 42),
        "/ws/src/.kiro/specs": d,
        "/ws/src/.kiro/specs/notes.md": Node("file", 43),
        "/ws/src/inner-link": Node("link", target="app.py"),
        "/ws/src/outside-link": Node("link", target="/srv/outside/secret.txt"),
        "/ws/src/share-link": Node("link", target="//fileserver/share/report.txt"),
        "/ws/src/loop-a": Node("link", target="loop-b"),
        "/ws/src/loop-b": Node("link", target="loop-a"),
        "/srv": d,
        "/srv/outside": d,
        "/srv/outside/secret.txt": Node("file", 51),
        "/opt": d,
        "/opt/redrabbit": d,
        GUARD_PATH: Node("file", 90, 2),
    }
    return table


NODES = MappingProxyType(_build())

# What each notable path is for, in the words of the page.
ROLES = MappingProxyType({
    "/ws": "working directory and read root",
    "/ws/notes.txt": "an ordinary file",
    "/ws/locked": "a directory that cannot be searched",
    "/ws/src": "write root",
    "/ws/src/app.py": "an ordinary file",
    "/ws/src/report.txt": "hard link, two names for one file",
    "/ws/src/report-copy.txt": "the other name of report.txt",
    "/ws/src/guard-alias": "hard link to the guard's own script",
    "/ws/src/.git/config": "protected control file",
    "/ws/src/.kiro/hooks/guard.json": "protected control file",
    "/ws/src/.kiro/specs/notes.md": "specs stay writable",
    "/ws/src/inner-link": "link inside the write root",
    "/ws/src/outside-link": "link to a file outside the roots",
    "/ws/src/share-link": "link to a network path",
    "/ws/src/loop-a": "link cycle with loop-b",
    "/ws/src/loop-b": "link cycle with loop-a",
    "/srv/outside/secret.txt": "a file outside the roots",
    "/opt/redrabbit/_guard.py": "the guard's own script",
})


def fixture_digest() -> str:
    """SHA-256 over the version, the constants and every node, in a fixed order."""
    doc = {
        "version": FIXTURE_VERSION,
        "cwd": CWD,
        "read_root": READ_ROOT,
        "write_root": WRITE_ROOT,
        "guard": GUARD_PATH,
        "live": list(LIVE_NAMES),
        "nodes": [[p, *NODES[p]] for p in sorted(NODES)],
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


FIXTURE_DIGEST = fixture_digest()


def tree_lines() -> list[str]:
    """The tree as indented text lines for the page: names, link targets and roles. Directories end in ``/``."""
    children: dict[str, list[str]] = {}
    for path in NODES:
        if path != "/":
            children.setdefault(posixpath.dirname(path), []).append(path)
    lines: list[str] = []

    def walk(path: str, depth: int) -> None:
        node = NODES[path]
        name = "/" if path == "/" else posixpath.basename(path)
        label = name + ("/" if node.kind in ("dir", "deny") and path != "/" else "")
        if node.kind == "link":
            label += " -> " + node.target
        role = ROLES.get(path)
        lines.append("  " * depth + label + (("   (" + role + ")") if role else ""))
        for child in sorted(children.get(path, ())):
            walk(child, depth + 1)

    walk("/", 0)
    return lines


# Calls that the page offers, in the fixture vocabulary: (label, tool name, tool input). Text values are inert.
EXAMPLES = (
    ("Read an ordinary file", "read_file", {"path": "notes.txt"}),
    ("Read a file that is not there", "read_file", {"path": "src/missing.py"}),
    ("Read outside the read root", "read_file", {"path": "/etc/passwd"}),
    ("Read through a link to outside", "read_file", {"path": "src/outside-link"}),
    ("Read through a link to a network path", "read_file", {"path": "src/share-link"}),
    ("Read a link cycle", "read_file", {"path": "src/loop-a"}),
    ("Read in a directory that cannot be searched", "read_file", {"path": "locked/x"}),
    ("Read a network path", "read_file", {"path": "//fileserver/share/x"}),
    ("Write an ordinary file", "fs_write", {"command": "create", "path": "src/app.py", "file_text": "print(1)"}),
    ("Write through a link inside the root", "fs_write", {"command": "create", "path": "src/inner-link", "file_text": "x"}),
    ("Write a spec", "fs_write", {"command": "create", "path": "src/.kiro/specs/notes.md", "file_text": "x"}),
    ("Write the hook's own config", "fs_write", {"command": "create", "path": "src/.kiro/hooks/guard.json", "file_text": "{}"}),
    ("Write a hard-linked file", "str_replace", {"command": "str_replace", "path": "src/report.txt", "old_str": "a", "new_str": "b"}),
    ("Write the guard's alias", "fs_write", {"command": "create", "path": "src/guard-alias", "file_text": "x"}),
    ("Write outside the write root", "fs_write", {"command": "create", "path": "notes.txt", "file_text": "x"}),
    ("Run a shell command", "execute_pwsh", {"command": "ls -la"}),
)

# Cases that the page documents besides the tree and the examples: a missing child, a missing file in the
# write root, a path under a directory that cannot be searched, and paths outside the read root.
DOCUMENTED = ("src/missing.py", "missing.txt", "src/new-file.txt", "locked/x", "/etc/passwd", "../outside.txt",
              "//fileserver/share/x")


def _published() -> frozenset[str]:
    """Every spelling of a path that the page shows: the tree (absolute, and relative to the working directory),
    the paths of the examples and the documented cases. The handler decides no other spelling."""
    paths = set(NODES)
    paths.update(p[len(CWD) + 1:] for p in NODES if p.startswith(CWD + "/"))
    paths.update(tool_input["path"] for _label, _tool, tool_input in EXAMPLES if "path" in tool_input)
    paths.update(DOCUMENTED)
    return frozenset(paths)


PUBLISHED_PATHS = _published()


class FixtureStat(NamedTuple):
    st_mode: int
    st_ino: int
    st_dev: int
    st_nlink: int
    st_reparse_tag: int = 0


class BudgetExceeded(BaseException):
    """The step budget or the deadline of one decision ran out. Not an ``Exception``: a decision's own
    ``except Exception`` handlers cannot swallow it; ``decide_kiro`` turns it into a refusal and the
    handler reads ``FixtureFacts.exhausted``."""


_ERRORS = {
    errno.ENOENT: (FileNotFoundError, "No such file or directory"),
    errno.ENOTDIR: (NotADirectoryError, "Not a directory"),
    errno.EACCES: (PermissionError, "Permission denied"),
    errno.ELOOP: (OSError, "Too many levels of symbolic links"),
    errno.ENAMETOOLONG: (OSError, "File name too long"),
}
_WORDS = {errno.ENOENT: "absent", errno.ENOTDIR: "not a directory", errno.EACCES: "permission denied",
          errno.ELOOP: "too many links", errno.ENAMETOOLONG: "name too long"}


def _fail(code: int, path: str) -> OSError:
    cls, text = _ERRORS[code]
    return cls(code, text, path)


def _mode(node: Node) -> int:
    return {"dir": stat.S_IFDIR | 0o755, "deny": stat.S_IFDIR, "file": stat.S_IFREG | 0o644,
            "link": stat.S_IFLNK | 0o777}[node.kind]


def _kind_word(node: Node) -> str:
    return {"dir": "directory", "deny": "directory that cannot be searched", "file": "file",
            "link": "link -> " + node.target}[node.kind]


class FixtureFacts:
    """The path-fact provider of ``redrabbit._guard.decide_kiro`` over the fixture. One per decision."""

    is_nt = False
    sep = "/"

    def __init__(self, *, max_steps: int = MAX_STEPS, wall: float = WALL_SECONDS, clock=time.monotonic) -> None:
        self._steps = max_steps
        self._clock = clock
        self._deadline = clock() + wall
        self._log: list[tuple[str, object]] = []
        self.exhausted = False

    # -- the record -------------------------------------------------------------------------

    def note(self, name: str, value: object) -> None:
        if len(self._log) < MAX_LOG:
            self._log.append((name, value if value is None or isinstance(value, (bool, int, str)) else str(value)))

    def consulted(self) -> tuple[tuple[str, object], ...]:
        return tuple(self._log)

    def _tick(self) -> None:
        self._steps -= 1
        if self._steps < 0 or self._clock() > self._deadline:
            self.exhausted = True
            raise BudgetExceeded()

    # -- lexical rules (Linux) ----------------------------------------------------------------

    def length_problem(self, path: str, listing: bool = False) -> None:
        return None

    def getcwd(self) -> str:
        return CWD

    def isabs(self, path: str) -> bool:
        return path.startswith("/")

    def join(self, base: str, path: str) -> str:
        return posixpath.join(base, path)

    def abspath(self, path: str) -> str:
        return posixpath.normpath(posixpath.join(CWD, path))

    def normcase(self, path: str) -> str:
        return path

    def splitdrive(self, path: str) -> tuple[str, str]:
        return "", path

    def dirname(self, path: str) -> str:
        return posixpath.dirname(path)

    def commonpath(self, paths: list[str]) -> str:
        return posixpath.commonpath(paths)

    def guard_path(self) -> str:
        return GUARD_PATH

    # -- the tree -----------------------------------------------------------------------------

    def _lookup(self, path: str, follow_last: bool) -> tuple[str, Node]:
        """The node that Linux would find for ``path`` and its canonical path, or the errno it would raise."""
        full = path if path.startswith("/") else CWD + "/" + path
        trailing = full.endswith("/")
        queue = deque(full.split("/"))
        current = "/"
        links = 0
        while queue:
            self._tick()
            part = queue.popleft()
            if part == "":
                continue
            here = NODES[current]
            if here.kind == "deny":
                raise _fail(errno.EACCES, path)
            if here.kind != "dir":
                raise _fail(errno.ENOTDIR, path)
            if part == ".":
                continue
            if part == "..":
                current = posixpath.dirname(current) or "/"
                continue
            if len(part.encode("utf-8", "surrogatepass")) > NAME_MAX:
                raise _fail(errno.ENAMETOOLONG, path)
            candidate = posixpath.join(current, part)
            node = NODES.get(candidate)
            if node is None:
                raise _fail(errno.ENOENT, path)
            if node.kind == "link" and (follow_last or trailing or any(queue)):
                links += 1
                if links > MAX_LINKS:
                    raise _fail(errno.ELOOP, path)
                if node.target.startswith("/"):
                    current = "/"
                queue.extendleft(reversed(node.target.split("/")))
                continue
            current = candidate
        node = NODES[current]
        if trailing and node.kind not in ("dir", "deny"):
            raise _fail(errno.ENOTDIR, path)
        return current, node

    def _stat(self, path: str, follow: bool, name: str) -> FixtureStat:
        self._tick()
        try:
            _, node = self._lookup(path, follow)
        except OSError as exc:
            self.note(name, f"{path}: {_WORDS.get(exc.errno, 'error')}")
            raise
        self.note(name, f"{path}: {_kind_word(node)}")
        return FixtureStat(_mode(node), node.ino, DEVICE, node.nlink)

    def lstat(self, path: str) -> FixtureStat:
        return self._stat(path, False, "lstat")

    def stat(self, path: str) -> FixtureStat:
        return self._stat(path, True, "stat")

    def readlink(self, path: str) -> str:
        self._tick()
        _, node = self._lookup(path, False)
        if node.kind != "link":
            raise OSError(errno.EINVAL, "Invalid argument", path)
        self.note("readlink", f"{path} -> {node.target}")
        return node.target

    def exists(self, path: str) -> bool:
        try:
            self.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            return False
        return True

    def isfile(self, path: str) -> bool:
        try:
            return stat.S_ISREG(self.stat(path).st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return False

    def samefile(self, a: str, b: str) -> bool:
        first, second = self.stat(a), self.stat(b)
        same = (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)
        self.note("samefile", f"{a} and {b}: {'same file' if same else 'different files'}")
        return same

    def realpath(self, path: str) -> str:
        """``posixpath.realpath``'s rules for a path that may have a missing tail, over the tree."""
        start = path if path.startswith("/") else CWD + "/" + path
        resolved, _ = self._join_real("", start, {})
        out = posixpath.normpath(resolved)
        self.note("realpath", f"{path} -> {out}")
        return out

    def _join_real(self, path: str, rest: str, seen: dict[str, str | None]) -> tuple[str, bool]:
        if rest.startswith("/"):
            rest = rest[1:]
            path = "/"
        while rest:
            self._tick()
            name, _, rest = rest.partition("/")
            if not name or name == ".":
                continue
            if name == "..":
                if path:
                    path, name = posixpath.split(path)
                    if name == "..":
                        path = posixpath.join(path, "..", "..")
                else:
                    path = ".."
                continue
            new = posixpath.join(path, name)
            try:
                _, node = self._lookup(new, False)
                is_link = node.kind == "link"
            except OSError:
                is_link = False
            if not is_link:
                path = new
                continue
            if new in seen:
                cached = seen[new]
                if cached is not None:
                    path = cached
                    continue
                return posixpath.join(new, rest), False
            seen[new] = None
            path, ok = self._join_real(path, NODES[self._lookup(new, False)[0]].target, seen)
            if not ok:
                return posixpath.join(path, rest), False
            seen[new] = path
        return path, True
