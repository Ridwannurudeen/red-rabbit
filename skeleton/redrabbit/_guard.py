"""Standalone guard script run by the git hooks and the Kiro hook.

Stdlib only and no import from ``redrabbit``, so a broken or moved package
cannot make the guard fail open. Run it as::

    python -I _guard.py git <hook-name> --live-dir <abs> [--baseline <abs>] [hook args...]
    python -I _guard.py kiro --live-dir <abs> --heartbeat <abs> [--write-root <abs>] [--read-root <abs>]

Git mode exits 0 to allow and 1 to refuse. Kiro mode exits 0 to allow and 2 to refuse.
``kiro --portable`` (or ``--nonce``/``--proof``) allows with exit 17 after writing the
nonce to the proof file; its wrapper maps that pair, and only that pair, to 0.
Every unexpected error refuses.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

GIT_HOOKS = frozenset(
    {"pre-commit", "pre-push", "pre-merge-commit", "pre-applypatch", "reference-transaction"}
)
_OBJECT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ZERO_RE = re.compile(r"0{40}|0{64}")
_REF_COMPONENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._+=@,-]*")


AUTO_MERGE_REF = "AUTO_MERGE"
GIT_OVERRIDES = (
    "core.fsmonitor=", "core.pager=cat", "core.sshCommand=", "core.askPass=", "credential.helper=",
    "diff.external=", "protocol.allow=never", "safe.bareRepository=explicit", "log.showSignature=false",
    "log.mailmap=false", "gc.auto=0", "maintenance.auto=false", "submodule.recurse=false",
)

_TRANSPORT_FROM_PROTECTED = ("core.sshCommand=", "core.askPass=", "credential.helper=", "protocol.allow=never")
TRANSPORT_PROTOCOLS = "file:ssh:http:https"
GIT_LOCATION_ENV = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE", "GIT_NAMESPACE")
# The read-only builtins ``run_git`` runs, each with the verbs it may take (``None``: any
# arguments; ``()``: none). None of them writes, so no hook, auto gc or maintenance runs.
READ_ONLY_GIT = {
    "cat-file": ("-t",), "rev-parse": None, "rev-list": None, "for-each-ref": None, "worktree": ("list",),
    "stash": ("list",), "config": ("--get",), "ls-files": ("--error-unmatch",), "remote": (),
    "ls-remote": ("--get-url",),
}


def network_path(path: str) -> bool:
    """True unless ``path`` is local in shape: relative, a drive path, or rooted at a single ``/``.

    UNC paths (``\\\\server\\share``, ``//server/share``), the ``\\\\?\\`` and ``\\\\.\\``
    device forms (``\\\\?\\UNC\\`` too) and the NT ``\\??\\`` namespace all start with two
    separators or with ``\\??\\``, whichever separator is used. A pure string test.
    """
    text = path.replace("\\", "/")
    return text.startswith("//") or text.startswith("/??/")


def _link_target(target: str) -> str | None:
    """A link target in plain form; ``None`` for a network, device or volume target."""
    if target.replace("\\", "/").startswith(("//?/", "/??/")):
        rest = target[4:]
        if not re.match(r"[A-Za-z]:[\\/]", rest):
            return None  # UNC\server, a volume GUID or a device
        target = rest
    return None if network_path(target) else target


def reaches_network(path: str) -> bool:
    """True when ``path``, or any link met on the way to it, names a network or device path.

    The walk resolves the path one component at a time, as ``realpath`` would, but it
    only calls ``lstat`` and ``readlink`` on components already known to be local, so
    it never opens a share. A missing component, or a name no file can have, is not a
    link. A component that cannot be inspected otherwise, or too many links, counts
    as reaching the network.
    """
    import errno
    import stat

    if network_path(path):
        return True
    full = os.path.abspath(path) if os.name == "nt" else os.path.join(os.getcwd(), path)
    drive, rest = os.path.splitdrive(full)
    parts = re.split(r"[\\/]+", rest)
    current = drive + os.sep
    hops = 0
    while parts:
        part = parts.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            current = os.path.dirname(current)
            continue
        candidate = os.path.join(current, part)
        try:
            info = os.lstat(candidate)
        except OSError as exc:
            if not isinstance(exc, (FileNotFoundError, NotADirectoryError)) and exc.errno not in (
                    errno.EINVAL, errno.ENAMETOOLONG):
                return True
            current = candidate
            continue
        if stat.S_ISLNK(info.st_mode) or (os.name == "nt" and os.path.isjunction(candidate)):
            hops += 1
            target = _link_target(os.readlink(candidate))
            if target is None or hops > 40:
                return True
            target_drive, target_rest = os.path.splitdrive(target)
            if target_drive or os.path.isabs(target):
                current = (target_drive or os.path.splitdrive(current)[0]) + os.sep
            parts = re.split(r"[\\/]+", target_rest) + parts
            continue
        current = candidate
    return False


def _local_text(path: str) -> str | None:
    """Text of the file at ``path``; ``None`` when it is absent or a directory.

    ``ValueError`` when the path leads to the network, or is a FIFO, socket or
    device, whose read would leak or hang.
    """
    import stat

    if reaches_network(path):
        raise ValueError(f"{path} leads to a network or device path")
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if stat.S_ISDIR(info.st_mode):
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path} is not a regular file")
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t", "b": "\b"}.get(m.group(1), m.group(1)), value)


def _config_problem(path: str, depth: int = 0) -> str | None:
    """A reason when the config file at ``path``, or a file it includes, names a network path.

    Git never reads the file for this: it is read here as text, over-approximately.
    Every ``key = value`` line counts, in any section, both as written and with
    continuation lines joined; escapes are undone and quotes dropped first. A
    ``path`` value is followed as an include, relative to the including file, up to
    ten levels deep. ``url`` and ``pushurl`` are skipped: no command ``run_git`` runs
    opens them.
    """
    text = _local_text(path)
    if text is None:
        return None
    joined = re.sub(r"\\\r?\n", "", text)
    for line in (text + "\n" + joined).splitlines():
        before, sep, value = line.partition("=")
        if not sep or before.lstrip().startswith(("#", ";")):
            continue
        name = (re.findall(r"[A-Za-z0-9-]+", before) or [""])[-1].lower()
        value = _unescape(value).replace('"', "").strip()
        if name in ("url", "pushurl") or not value:
            continue
        if network_path(value):
            return f"{path} names a network or device path: {name} = {value}"
        if name in ("path", "worktree"):
            target = os.path.expanduser(value) if value.startswith("~") else os.path.join(os.path.dirname(path), value)
            if reaches_network(target):
                return f"{path}: {name} = {value} leads to a network or device path"
            if name == "path" and depth < 10:
                problem = _config_problem(target, depth + 1)
                if problem is not None:
                    return problem
    return None


def repo_network_problem(cwd: str | None) -> str | None:
    """A reason when the repository at ``cwd`` makes git open a network or device path.

    Git opens such a path while it finds the repository (a gitfile, ``commondir``),
    while it reads config (``include.path``, ``includeIf.*.path``, ``core.worktree``)
    and while it reads objects and worktrees (``objects/info/alternates``,
    ``worktrees/*/gitdir``). No ``-c`` value or variable stops that, so these files
    are read here first, as text, without following any link to a share. ``None``
    when ``cwd`` is in no repository. ``ValueError`` for a FIFO or similar file.
    """
    start = os.path.abspath(cwd or os.curdir)
    if os.environ.get("GIT_DIR"):
        git_dir = os.path.join(start, os.environ["GIT_DIR"])
    else:
        folder = start
        while not os.path.lexists(os.path.join(folder, ".git")):
            if os.path.dirname(folder) == folder:
                return None
            folder = os.path.dirname(folder)
        git_dir = os.path.join(folder, ".git")
    if reaches_network(git_dir):
        return f"the git dir leads to a network or device path: {git_dir}"
    if os.path.isfile(git_dir):
        line = (_local_text(git_dir) or "").split("\n", 1)[0].strip()
        target = line[len("gitdir:"):].strip() if line.startswith("gitdir:") else ""
        git_dir = os.path.join(os.path.dirname(git_dir), target)
        if network_path(target) or reaches_network(git_dir):
            return f"the gitfile names a network or device path: {target}"
    common = git_dir
    named = (_local_text(os.path.join(git_dir, "commondir")) or "").strip()
    if named:
        common = os.path.join(git_dir, named)
        if network_path(named) or reaches_network(common):
            return f"commondir names a network or device path: {named}"
    for config in (os.path.join(common, "config"), os.path.join(git_dir, "config.worktree")):
        problem = _config_problem(config)
        if problem is not None:
            return problem
    objects = os.path.join(common, "objects")
    for line in (_local_text(os.path.join(objects, "info", "alternates")) or "").splitlines():
        line = _unescape(line.strip()).strip('"')
        if line and not line.startswith("#") and (network_path(line) or reaches_network(os.path.join(objects, line))):
            return f"objects/info/alternates names a network or device path: {line}"
    worktrees = os.path.join(common, "worktrees")
    if os.path.isdir(worktrees):
        for entry in sorted(os.listdir(worktrees)):
            for name in ("gitdir", "commondir"):
                line = (_local_text(os.path.join(worktrees, entry, name)) or "").strip()
                if line and (network_path(line) or reaches_network(os.path.join(worktrees, entry, line))):
                    return f"worktrees/{entry}/{name} names a network or device path: {line}"
    return None


def _read_only(args: list[str], transport: bool) -> bool:
    if transport:
        return len(args) == 3 and args[:2] == ["ls-remote", "--"]
    if not args or args[0] not in READ_ONLY_GIT:
        return False
    verbs = READ_ONLY_GIT[args[0]]
    if verbs is None:
        return True
    return len(args) == 1 if not verbs else len(args) > 1 and args[1] in verbs


def run_git(args: list[str], cwd: str | None = None, input: str | None = None, *, protected: bool = False,
            transport: bool = False, timeout: float | None = None) -> subprocess.CompletedProcess:
    """Run a read-only builtin ``git`` command that no repository config can make start a program.

    Only the commands and verbs in ``READ_ONLY_GIT`` run (``ValueError`` otherwise).
    None of them writes, so no hook (``core.hooksPath`` or ``hook.<name>.command``),
    auto gc or maintenance runs, and none runs a filter, textconv or alias. System
    and global config are skipped (the global file is the empty null device) and so
    are system attributes. ``-c`` values win over every config file and include, and
    switch off fsmonitor, the pager, ssh, askpass, credential helpers, external diff,
    signature checks, the mailmap, auto gc, maintenance and submodule recursion;
    hooks point at a fresh empty folder outside the repository. The environment
    allows no transport at all (``GIT_ALLOW_PROTOCOL``, which beats every
    ``protocol.<name>.allow``), turns off lazy fetches of missing objects, replace
    refs, grafts and every trace target. A repository whose files name a network or
    device path (``repo_network_problem``) gets exit 128 and git never starts, since
    git would open that path while reading them. ``GIT_CONFIG_PARAMETERS`` and the
    git location variables pass through.

    ``protected=True`` also reads system and global config, which only the user
    and the administrator can write, and leaves ``core.hooksPath`` alone: the
    reads that locate the hooks folder must see the folder real git runs. Every
    other ``-c`` value and variable stays.

    ``transport=True`` is for ``ls-remote -- <url>`` of an already resolved URL. It
    runs in the fresh empty folder with the location variables removed and
    discovery stopped at that folder, so no repository config is read at all. It
    reads protected config, so the user's ssh, askpass and credential helper work,
    and allows only the ``file``, ``ssh``, ``http`` and ``https`` transports: no
    ``ext::``, no ``git://`` proxy command, no remote helper.
    """
    import tempfile

    if not _read_only(args, transport):
        raise ValueError(f"run_git runs read-only commands only, not {args[:2]!r}")
    if not transport:
        try:
            problem = repo_network_problem(cwd)
        except (OSError, ValueError) as exc:
            problem = f"cannot check the repository files: {exc}"
        if problem is not None:
            return subprocess.CompletedProcess(["git", *args], 128, "", f"red-rabbit: refused: {problem}\n")
    with tempfile.TemporaryDirectory(prefix="redrabbit-git-") as empty:
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_TRACE")}
        env.update(GIT_ATTR_NOSYSTEM="1", GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0",
                   GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull,
                   GIT_ALLOW_PROTOCOL=TRANSPORT_PROTOCOLS if transport else "none",
                   GIT_TRACE2="0", GIT_TRACE2_PERF="0", GIT_TRACE2_EVENT="0")
        overrides = list(GIT_OVERRIDES)
        if not (protected or transport):
            env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        if not protected:
            overrides.append(f"core.hooksPath={empty}")
        if transport:
            for name in GIT_LOCATION_ENV:
                env.pop(name, None)
            env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(empty)
            overrides = [value for value in overrides if value not in _TRANSPORT_FROM_PROTECTED]
            overrides.append("protocol.ext.allow=never")
            cwd = empty
        argv = ["git", "--no-pager"]
        for value in overrides:
            argv += ["-c", value]
        return subprocess.run(
            [*argv, *args],
            cwd=cwd,
            env=env,
            input=input,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=timeout,
        )


def _is_tree(obj: str) -> bool:
    """True when ``obj`` is a tree object. ``git stash branch`` and merges write one to AUTO_MERGE."""
    proc = run_git(["cat-file", "-t", obj])
    return proc.returncode == 0 and proc.stdout.strip() == "tree"

def _symref_target(value: str) -> str | None:
    """The full refname of a strictly valid ``ref:<refname>`` value, else ``None``.

    Git reports a symbolic-ref update (``git checkout -b``, ``git stash branch``,
    ``git symbolic-ref``) as ``<old> ref:refs/heads/x HEAD``. The refname must start
    with ``refs/`` and every component must be plain: no empty component, no
    leading dot, no ``..``, no ``@{``, no ``.lock`` suffix, no characters git bans.
    """
    if not value.startswith("ref:"):
        return None
    name = value[len("ref:"):]
    if not name.startswith("refs/") or name.endswith(("/", ".")) or "@{" in name or ".." in name:
        return None
    parts = name.split("/")
    if len(parts) < 3:
        return None
    for part in parts:
        if not _REF_COMPONENT_RE.fullmatch(part) or part.endswith(".lock") or part.endswith("."):
            return None
    return name



def read_live(live_dir: str | None) -> tuple[str, list[str]]:
    """``("empty", [])``, ``("live", [names])`` or ``("unreadable", [reason])``. Never raises."""
    try:
        if not live_dir:
            return ("unreadable", ["no live dir given"])
        with os.scandir(live_dir) as it:
            names = sorted(entry.name for entry in it)
    except (OSError, ValueError) as exc:
        return ("unreadable", [f"{type(exc).__name__}: {exc}"])
    return ("live", names) if names else ("empty", [])


def _split_args(argv: list[str]) -> tuple[str | None, str | None, list[str]]:
    """Take ``--live-dir`` and ``--baseline`` from the front; the rest are hook arguments."""
    live_dir: str | None = None
    baseline: str | None = None
    i = 0
    while i + 1 < len(argv) and argv[i] in ("--live-dir", "--baseline"):
        if argv[i] == "--live-dir":
            live_dir = argv[i + 1]
        else:
            baseline = argv[i + 1]
        i += 2
    return live_dir, baseline, argv[i:]


def _baseline_tips(path: str | None) -> list[str] | None:
    """Tips from ``baseline.json``; ``None`` when missing, unreadable or malformed."""
    import json

    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            tips = json.load(fh)["tips"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(tips, list) or not all(
        isinstance(t, str) and _OBJECT_RE.fullmatch(t) for t in tips
    ):
        return None
    return tips


def _reference_transaction(args: list[str], stdin_bytes: bytes, baseline: str | None) -> int:
    if not args:
        return 1
    state = args[0]
    if state in ("committed", "aborted", "preparing"):
        # Git 2.46+ also calls the hook in state "preparing", before any update is
        # known and with no ref lines. The "prepared" call that follows carries them.
        return 0
    if state != "prepared":
        return 1
    text = stdin_bytes.decode("utf-8")
    news: list[str] = []
    symrefs = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not parts[2]:
            print(f"red-rabbit: malformed reference-transaction line: {line!r}", file=sys.stderr)
            return 1
        old, new, ref = parts
        for obj in (old, new):
            if not (
                _OBJECT_RE.fullmatch(obj)
                or _ZERO_RE.fullmatch(obj)
                or _symref_target(obj) is not None
            ):
                print(f"red-rabbit: bad object name in line: {line!r}", file=sys.stderr)
                return 1
        if _symref_target(new) is not None:
            if ref != ref.strip() or any(c.isspace() for c in ref):
                print(f"red-rabbit: bad ref name in symref line: {line!r}", file=sys.stderr)
                return 1
            symrefs += 1  # a symbolic-ref update; it names a ref, never an object
            continue
        if _ZERO_RE.fullmatch(new):
            continue  # a deletion
        if ref == AUTO_MERGE_REF and _is_tree(new):
            continue  # git's merge diagnostic pseudo-ref holds a tree; no commit is reachable
        news.append(new)
    if not news and not symrefs:
        return 0
    tips = _baseline_tips(baseline)
    if tips is None:
        print("red-rabbit: baseline missing or unreadable; refusing ref update", file=sys.stderr)
        return 1
    if not news:
        return 0  # symref-only transaction, baseline readable
    for new in dict.fromkeys(news):
        peel = run_git(["rev-parse", "--verify", "--quiet", f"{new}^{{commit}}"])
        if peel.returncode != 0:
            print(f"red-rabbit: {new} is not a commit; refused", file=sys.stderr)
            return 1
        request = "\n".join([new, "--not", *tips]) + "\n"
        proc = run_git(["rev-list", "-n", "1", "--stdin"], input=request)
        if proc.returncode != 0 or proc.stdout.strip():
            print(f"red-rabbit: ref update to {new} reaches a new commit; refused", file=sys.stderr)
            return 1
    return 0


def git_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[hook-name, --live-dir, X, [--baseline, Y], hook args...]``."""
    try:
        if not argv or argv[0] not in GIT_HOOKS:
            print(f"red-rabbit: unknown hook {argv[:1]!r}", file=sys.stderr)
            return 1
        hook = argv[0]
        live_dir, baseline, hook_args = _split_args(argv[1:])
        state, items = read_live(live_dir)
        if state == "empty":
            return 0
        if hook == "reference-transaction":
            if state == "unreadable":
                # An unreadable list still guards, but only new commits are refused.
                print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
            return _reference_transaction(hook_args, stdin_bytes, baseline)
        if state == "unreadable":
            print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
        else:
            print("red-rabbit: a rabbit is live: " + ", ".join(items), file=sys.stderr)
        return 1
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 1

ALLOWED_TOOLS = frozenset({"read_file", "fs_write", "str_replace"})
WRITE_TOOLS = frozenset({"fs_write", "str_replace"})


def _kiro_args(argv: list[str]) -> dict[str, str]:
    """Parse ``--live-dir``, ``--heartbeat``, ``--write-root`` and ``--read-root`` pairs; ignore anything else."""
    out: dict[str, str] = {}
    i = 0
    while i + 1 < len(argv):
        if argv[i] in ("--live-dir", "--heartbeat", "--write-root", "--read-root", "--nonce", "--proof"):
            out[argv[i][2:]] = argv[i + 1]
            i += 2
        else:
            i += 1
    return out


def _beat(path: str | None) -> None:
    """Write the heartbeat file. Best effort: a failure never changes the decision.

    A fresh file is written beside it and renamed over it, so a link or a hard link
    planted at the heartbeat path is replaced, never followed or truncated.
    """
    if not path:
        return
    temp = None
    try:
        import time

        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        name = f"{path}.{os.getpid()}.{time.monotonic_ns()}.tmp"
        with open(name, "x", encoding="utf-8") as fh:
            temp = name
            fh.write(f"{time.time()}\n")
        os.replace(temp, path)
        temp = None
    except BaseException:  # noqa: BLE001
        pass
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except BaseException:  # noqa: BLE001
                pass


def _norm(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _under(root_n: str, path_n: str) -> bool:
    try:
        return os.path.commonpath([root_n, path_n]) == root_n
    except ValueError:  # different drives, or a mix of absolute and relative
        return False


def _inside(root: str, path: str) -> bool:
    return _under(_norm(root), _norm(path))


def _contained(root: str, path: str) -> bool:
    """``_inside`` for an untrusted ``path``, with no filesystem call that can reach a share first.

    ``path`` must be local in shape and lexically inside ``root`` (the root as given
    or resolved: it is trusted), and no link on the way may name a network path.
    Only then does ``realpath`` run.
    """
    if network_path(path):
        return False
    lexical = os.path.normcase(os.path.abspath(path))
    if not any(_under(base, lexical) for base in (os.path.normcase(os.path.abspath(root)), _norm(root))):
        return False
    return not reaches_network(path) and _inside(root, path)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [text for item in items for text in _strings(item)]


def _read_allowed(root: str | None, payload: dict) -> str | None:
    """``None`` when a ``read_file`` payload may proceed, else the refusal reason.

    Any string in ``tool_input``, and the payload ``cwd``, shaped like a network or
    device path is refused first, with or without a read root, before any
    filesystem call. With a read root the path must also be plain, need no
    expansion, lie inside the root (``_contained``) and exist.
    """
    tool_input = payload.get("tool_input")
    for value in [*_strings(tool_input), payload.get("cwd")]:
        if isinstance(value, str) and network_path(value):
            return f"read of a network or device path: {value}"
    if root is None:
        return None
    target = tool_input.get("path") if isinstance(tool_input, dict) else None
    if not isinstance(target, str) or not target or target != target.strip():
        return "read without a plain path"
    first = target.replace("\\", "/").split("/", 1)[0]
    if first.startswith("~") or "$" in target or "%" in target:
        return f"read path needs expansion: {target}"
    if not os.path.isabs(target):
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            return "relative read path without an absolute cwd"
        target = os.path.join(cwd, target)
    if not _contained(root, target):
        return f"read outside {root}: {target}"
    if not os.path.exists(target):
        return f"read of a path that does not exist: {target}"
    return None


CONTROL_DIRS = frozenset({
    ".git", ".vscode", ".vscode-insiders", ".vs", ".idea", ".zed", ".cursor", ".windsurf",
    ".claude", ".continue", ".fleet", ".devcontainer", ".amazonq", ".gemini",
})
CONTROL_FILES = frozenset({
    ".dir-locals.el", ".dir-locals-2.el", ".vimrc", ".exrc", ".nvimrc", ".nvim.lua", ".lvimrc",
    ".envrc", ".mcp.json",
})
CONTROL_SUFFIXES = (".code-workspace", ".sublime-project", ".sublime-workspace", ".sublime-build",
                    ".sublime-settings")


def _protected_write(target: str) -> bool:
    """True for git, agent and editor control paths, the guard itself, or a multi-link file.

    Names compare case-insensitively without trailing dots, spaces or a stream
    suffix, on every platform. Under ``.kiro`` only ``specs`` is writable: hooks,
    agents, settings and anything Kiro adds there later can run commands.
    """
    for path in (os.path.abspath(target), _norm(target)):
        parts = [part.split(":", 1)[0].rstrip(" .").lower() for part in path.replace("\\", "/").split("/")]
        if any(part in CONTROL_DIRS for part in parts):
            return True
        for i, part in enumerate(parts):
            if part == ".kiro" and parts[i + 1:i + 2] != ["specs"]:
                return True
        if parts[-1] in CONTROL_FILES or parts[-1].endswith(CONTROL_SUFFIXES):
            return True
    if os.path.isfile(target) and (os.path.samefile(target, __file__) or os.stat(target).st_nlink > 1):
        return True  # a hard link can alias the guard, a launcher or a file outside the root
    return _norm(target) == _norm(__file__)


PORTABLE_LIVE_DIR = ".git/red-rabbit/live"


def portable_layout_problem(root: str, live_dir: str | None) -> str | None:
    """``None`` when ``root`` keeps its live folder in its own plain ``.git`` directory.

    The portable hook reads ``.git/red-rabbit/live`` relative to the workspace
    root and ``live.register`` writes there too, so ``.git`` must be a real
    directory (not a gitfile, symlink or junction) and nothing in it may send
    git elsewhere: no ``commondir`` and no object ``alternates``. The red-rabbit
    folders, when present, must be real directories as well.
    """
    if live_dir is None or live_dir.replace("\\", "/") != PORTABLE_LIVE_DIR:
        return f"portable live dir must be {PORTABLE_LIVE_DIR}, got {live_dir!r}"
    import stat

    git_dir = os.path.join(root, ".git")
    for index, path in enumerate((git_dir, os.path.join(git_dir, "red-rabbit"),
                                  os.path.join(git_dir, "red-rabbit", "live"))):
        if index and not os.path.lexists(path):
            continue
        if (not os.path.lexists(path) or not stat.S_ISDIR(os.lstat(path).st_mode) or os.path.islink(path)
                or os.path.isjunction(path)):
            return f"{path} is not a plain directory"
    for name in ("commondir", os.path.join("objects", "info", "alternates")):
        if os.path.lexists(os.path.join(git_dir, name)):
            return f"git indirection in the workspace: {os.path.join(git_dir, name)}"
    return None


def _json_object(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key: {key!r}")
        out[key] = value
    return out


def kiro_main(argv: list[str], stdin_bytes: bytes) -> int:
    """``argv`` is ``[--live-dir X, --heartbeat Y, [--write-root Z]]``. Exit 0 allow, 2 refuse.

    Order: heartbeat, parse payload, live list, allowlist, path check. Nothing in
    ``tool_input`` other than ``path`` is read, and never ``command``.
    """
    try:
        args = _kiro_args(argv)
        _beat(args.get("heartbeat"))
        import json

        payload = json.loads(stdin_bytes.decode("utf-8"), object_pairs_hook=_json_object)
        if not isinstance(payload, dict) or not isinstance(payload.get("tool_name"), str):
            print("red-rabbit: payload has no string tool_name", file=sys.stderr)
            return 2
        tool = payload["tool_name"]
        state, items = read_live(args.get("live-dir"))
        if state == "unreadable":
            print(f"red-rabbit: live list unreadable: {items[0]}", file=sys.stderr)
            return 2
        if state == "empty":
            return 0
        if tool not in ALLOWED_TOOLS:
            print(f"red-rabbit: tool {tool!r} is not allowed while a rabbit is live", file=sys.stderr)
            return 2
        if tool == "read_file":
            reason = _read_allowed(args.get("read-root"), payload)
            if reason is not None:
                print(f"red-rabbit: {reason}", file=sys.stderr)
                return 2
        if tool in WRITE_TOOLS:
            root = args.get("write-root")
            tool_input = payload.get("tool_input")
            target = tool_input.get("path") if isinstance(tool_input, dict) else None
            if not root or not isinstance(target, str) or not target:
                print("red-rabbit: write without a write root or a path", file=sys.stderr)
                return 2
            parts = target.replace("\\", "/").split("/")
            if any(part != part.strip() or part.startswith("~") for part in parts) or "$" in target or "%" in target:
                print(f"red-rabbit: write path needs expansion: {target}", file=sys.stderr)
                return 2
            for part in parts:
                stem = part.split(":", 1)[0].rstrip(" .").split(".", 1)[0].rstrip(" ").upper()
                if stem in {"NUL", "CON", "PRN", "AUX", "CONIN$", "CONOUT$"} or re.fullmatch(r"(?:COM|LPT)[0-9¹²³]", stem):
                    print(f"red-rabbit: write to a Windows device: {target}", file=sys.stderr)
                    return 2
            if network_path(target):
                print(f"red-rabbit: write to a network or device path: {target}", file=sys.stderr)
                return 2
            if not os.path.isabs(target):
                cwd = payload.get("cwd")
                if not isinstance(cwd, str) or not os.path.isabs(cwd):
                    print("red-rabbit: relative path without an absolute cwd", file=sys.stderr)
                    return 2
                target = os.path.join(cwd, target)
            if network_path(target):
                print(f"red-rabbit: write to a network or device path: {target}", file=sys.stderr)
                return 2
            if not _contained(root, target):
                print(f"red-rabbit: write outside {root}: {target}", file=sys.stderr)
                return 2
            if _protected_write(target):
                print(f"red-rabbit: write to guard control path: {target}", file=sys.stderr)
                return 2
        return 0
    except BaseException as exc:  # noqa: BLE001 - every error refuses
        try:
            print(f"red-rabbit: guard error: {type(exc).__name__}: {exc}", file=sys.stderr)
        except BaseException:  # noqa: BLE001
            pass
        return 2


def _main() -> int:
    try:
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    except BaseException:  # noqa: BLE001
        pass
    argv = sys.argv[1:]
    if argv and argv[0] == "git":
        return git_main(argv[1:], sys.stdin.buffer.read())
    if argv and argv[0] == "kiro":
        portable = "--portable" in argv[1:]
        if portable and _inside(os.getcwd(), sys.executable):
            return 2
        if portable:
            problem = portable_layout_problem(os.curdir, _kiro_args(argv[1:]).get("live-dir"))
            if problem is not None:
                print(f"red-rabbit: {problem}", file=sys.stderr)
                return 2
            if "read-root" not in _kiro_args(argv[1:]):
                print("red-rabbit: the portable guard needs --read-root", file=sys.stderr)
                return 2
        try:
            data = sys.stdin.buffer.read()
        except BaseException:  # noqa: BLE001
            return 2
        code = kiro_main(argv[1:], data)
        args = _kiro_args(argv[1:])
        if code == 0 and (portable or "proof" in args or "nonce" in args):
            nonce = args.get("nonce", "")
            if not re.fullmatch(r"[0-9]+(?:-[0-9]+){3,5}", nonce) or "proof" not in args:
                return 2
            with open(args["proof"], "x", encoding="utf-8") as fh:
                fh.write(nonce + "\n")
            return 17
        return code
    print(f"red-rabbit: unknown guard mode {argv[:1]!r}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    try:
        code = _main()
    except BaseException:  # noqa: BLE001
        code = 2 if sys.argv[1:2] == ["kiro"] else 1
    sys.exit(code)
