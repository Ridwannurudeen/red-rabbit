"""The real ``bwrap`` boundary: parse the argument list and refuse unsafe mounts.

Checks over strings and an injected ``stat``/``disk_usage``. Nothing here starts a process.
Paths in a ``bwrap`` argument list are POSIX paths, so every comparison is done on normalised
POSIX strings and works on any host. The Alias check (``linuxiso.aliases``) is the one part
that reads the host: it opens paths with ``O_PATH`` and reads ``/proc/self/mountinfo`` (on
Linux only), and a mount table that cannot be read or parsed refuses the launch.
"""

from __future__ import annotations

import os
import posixpath
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from guarddrill import isolate
from guarddrill.census.gitenv import SAFE_BARE_GIT_CONFIG
from guarddrill.linuxiso import aliases, receivers

WRITABLE_OPTIONS = frozenset({"--bind", "--bind-try", "--dev-bind", "--dev-bind-try"})
READONLY_OPTIONS = frozenset({"--ro-bind", "--ro-bind-try"})
BIND_OPTIONS = WRITABLE_OPTIONS | READONLY_OPTIONS
ZERO_ARG = frozenset({"--unshare-all", "--die-with-parent", "--new-session", "--clearenv"})
ONE_ARG = frozenset({"--tmpfs", "--proc", "--dev", "--chdir", "--unsetenv", "--cap-drop"})
DATA_OPTIONS = frozenset({"--ro-bind-data", "--bind-data"})
TWO_ARG = BIND_OPTIONS | DATA_OPTIONS | {"--symlink", "--setenv"}
DATA_ROOT = "/.rr"

CREDENTIAL_NAMES = frozenset(
    {"SSH_AUTH_SOCK", "SSH_ASKPASS", "GIT_ASKPASS", "GIT_SSH", "GIT_SSH_COMMAND",
     "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS"}
)
CREDENTIAL_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_CREDENTIAL")


@dataclass(frozen=True)
class Bind:
    option: str
    source: str | None
    dest: str | None

    @property
    def writable(self) -> bool:
        return self.option in WRITABLE_OPTIONS


@dataclass(frozen=True)
class ParsedBwrap:
    unshare_all: bool = False
    binds: tuple[Bind, ...] = ()
    tmpfs: tuple[str, ...] = ()
    setenv: tuple[tuple[str, str], ...] = ()
    unsetenv: tuple[str, ...] = ()
    clearenv: bool = False
    chdir: str | None = None
    command: tuple[str, ...] = ()
    other: tuple[str, ...] = field(default=())
    data_binds: tuple[tuple[str, str, str], ...] = ()  # (option, fd, destination)


class SandboxParseError(ValueError):
    """The argument list holds something the parser cannot judge."""


def parse_bwrap(argv: Sequence[str]) -> ParsedBwrap:
    """Parse a ``bwrap`` argument list. An unknown option fails closed."""
    items = list(argv)
    if items and posixpath.basename(items[0].replace("\\", "/")) == "bwrap":
        items = items[1:]
    unshare = clearenv = False
    binds: list[Bind] = []
    tmpfs: list[str] = []
    setenv: list[tuple[str, str]] = []
    unsetenv: list[str] = []
    other: list[str] = []
    data_binds: list[tuple[str, str, str]] = []
    chdir: str | None = None
    command: tuple[str, ...] = ()
    i = 0
    while i < len(items):
        option = items[i]
        if option == "--":
            command = tuple(items[i + 1:])
            break
        if option in ZERO_ARG:
            unshare = unshare or option == "--unshare-all"
            clearenv = clearenv or option == "--clearenv"
            i += 1
            continue
        if option in ONE_ARG:
            if i + 1 >= len(items):
                raise SandboxParseError("missing argument for %s" % option)
            value = items[i + 1]
            if option == "--tmpfs":
                tmpfs.append(_norm(value))
            elif option == "--chdir":
                chdir = _norm(value)
            elif option == "--unsetenv":
                unsetenv.append(value)
            else:
                other.append(option)
            i += 2
            continue
        if option in TWO_ARG:
            if i + 2 >= len(items):
                raise SandboxParseError("missing arguments for %s" % option)
            first, second = items[i + 1], items[i + 2]
            if option in BIND_OPTIONS:
                binds.append(Bind(option, _norm(first), _norm(second)))
            elif option == "--setenv":
                setenv.append((first, second))
            elif option in DATA_OPTIONS:
                data_binds.append((option, first, _norm(second)))
            else:
                other.append(option)
            i += 3
            continue
        raise SandboxParseError("unknown bwrap option %s" % option)
    return ParsedBwrap(unshare, tuple(binds), tuple(tmpfs), tuple(setenv), tuple(unsetenv),
                       clearenv, chdir, command, tuple(other), tuple(data_binds))


def _norm(path: object) -> str:
    text = str(path).replace("\\", "/")
    if text.startswith("//"):
        text = "/" + text.lstrip("/")  # POSIX keeps a leading //, Linux reads it as /
    return posixpath.normpath(text) if text else text


def _real(path: object) -> str:
    text = str(path)
    if sys.platform.startswith("linux"):
        try:
            text = os.path.realpath(text)
        except OSError:
            pass
    return _norm(text)


def _inside(path: str, root: str) -> bool:
    """True when ``path`` equals ``root`` or lies below it."""
    if root == "/":
        return True
    return path == root or path.startswith(root.rstrip("/") + "/")


def _overlaps(path: str, root: str) -> bool:
    return _inside(path, root) or _inside(root, path)


def _role_split(work: Path, out: Path, repo_root: Path, environ: Mapping[str, str],
                current_label: Path | None) -> tuple[list[str], list[str], list[str]]:
    """The Protected_Locations by role: (hard roots, Work ancestors, other-Label folders).

    Hard roots are every home folder (environment, ``Path.home()`` and the password
    database) with its credential and configuration folders, the folder of
    ``SSH_AUTH_SOCK``, the Red Rabbit checkout and the Private_Folder. A Work ancestor is
    protected because it holds the Work_Folder, whatever else it holds.
    """
    hard: list[str] = []
    homes: list[str] = []
    if environ.get("HOME"):
        homes.append(environ["HOME"])
    try:
        homes.append(str(Path.home()))
    except (RuntimeError, KeyError, OSError):
        pass
    try:
        import pwd  # POSIX only

        homes.append(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError, AttributeError):
        pass
    for home in homes:
        real = _real(home)
        hard.append(real)
        for sub in (".git-credentials", ".gitconfig", ".config/git", ".config", ".ssh", ".aws"):
            hard.append(posixpath.join(real, sub))
    sock = environ.get("SSH_AUTH_SOCK")
    if sock:
        hard.append(_real(posixpath.dirname(sock.replace("\\", "/")) or "/"))
    hard.append(_real(repo_root))
    hard.append(_real(out))
    ancestors: list[str] = []
    work_real = _real(work)
    parent = posixpath.dirname(work_real)
    while parent and parent != work_real:
        if parent != "/":
            ancestors.append(parent)
        work_real, parent = parent, posixpath.dirname(parent)
    labels: list[str] = []
    work_path = Path(work)
    keep = _real(current_label) if current_label is not None else None
    try:
        if work_path.is_dir():
            for child in work_path.iterdir():
                real = _real(child)
                if real != keep and child.is_dir():
                    labels.append(real)
    except OSError:
        pass
    return hard, ancestors, labels


def _unique(items: Sequence[str]) -> list[Path]:
    unique: list[Path] = []
    seen: set[str] = set()
    for item in items:
        if item and item not in seen:
            seen.add(item)
            unique.append(Path(item))
    return unique


def protected_locations(work: Path, out: Path, repo_root: Path,
                        environ: Mapping[str, str], current_label: Path | None = None
                        ) -> list[Path]:
    """Every Protected_Location. ``current_label`` is the one Label folder in use."""
    hard, ancestors, labels = _role_split(work, out, repo_root, environ, current_label)
    return _unique([*hard, *ancestors, *labels])


def ancestor_only_locations(work: Path, out: Path, repo_root: Path,
                            environ: Mapping[str, str], current_label: Path | None = None
                            ) -> list[Path]:
    """The Work ancestors that are protected for no other reason.

    A folder that is also a home, a credential or configuration folder, the folder of
    ``SSH_AUTH_SOCK``, the checkout, the Private_Folder or another Label's folder holds a
    second role and is left out: it stays a hard Protected_Location. The test is equality
    with a hard root, never containment.
    """
    hard, ancestors, labels = _role_split(work, out, repo_root, environ, current_label)
    other_roles = set(hard) | set(labels)
    return _unique([a for a in ancestors if a not in other_roles])

def _protected_strings(protected: Sequence[object]) -> list[str]:
    return [_norm(p) for p in protected]


def _is_credential(name: str) -> bool:
    return name in CREDENTIAL_NAMES or name.startswith(CREDENTIAL_PREFIXES)


def check_argv(parsed: ParsedBwrap, label_folder: Path | str, protected: Sequence[object],
               host_tmp: Path | str, env: Mapping[str, str],
               census_env: Mapping[str, str], *,
               trusted_import_root: Path | str | None = None,
               scratch_roots: Sequence[object] = (),
               ancestor_only: Sequence[object] = (),
               pinned: Mapping[str, aliases.Pinned] | None = None) -> str | None:
    """Return a refusal reason, or None when the allowlist of Requirement 3.9 holds.

    ``scratch_roots`` are the folders of the current Label that the sandbox binds (the probe's
    working and temporary folders). ``ancestor_only`` are the Protected_Locations that are
    protected only because they hold the Work_Folder (``ancestor_only_locations``). A bind
    source inside a scratch root is not refused for lying inside an ancestor-only root, and
    for no other reason. Once ``scratch_roots`` is given, every bind source that equals or lies
    inside the Label folder must also lie inside one of them, whether or not an ancestor
    protects the Label folder, and an invalid declaration (a root that is empty, equals the
    Label folder or lies outside it) is refused. Both arguments default to empty: ``ancestor_only``
    then excuses nothing, and a caller that declares no scratch roots gets no Work check.
    """
    label = _norm(label_folder)
    prot = _protected_strings(protected)
    ancestors = {_norm(p) for p in ancestor_only}
    scratch = [_norm(p) for p in scratch_roots]
    # only a folder below the Label folder counts: never the Work_Folder, "/" or anything outside
    if any(not s or s == label or not _inside(s, label) for s in scratch):
        return "a declared scratch folder is not a folder inside the Label folder"
    if not parsed.unshare_all:
        return "the bwrap argument list lacks --unshare-all"
    host_tmps = {_norm(host_tmp)}
    if census_env.get("TMPDIR"):
        host_tmps.add(_norm(census_env["TMPDIR"]))
    for bind in parsed.binds:
        source = bind.source or ""
        dest = bind.dest or ""
        if source == "/":
            return "a bind of / exposes every protected location"
        if bind.writable and not _inside(source, label):
            return "writable bind %s is outside the Label folder" % source
        if _inside(dest, "/tmp"):
            return "a bind has the destination %s, /tmp must stay the private tmpfs" % dest
        if not _inside(source, label):
            for tmp in host_tmps:
                if tmp != "/" and _inside(source, tmp):
                    return "bind source %s is inside a host temporary folder" % source
        for root in prot:
            if not _overlaps(source, root):
                continue
            if root in ancestors and any(
                    _inside(source, s) and _inside(s, root) for s in scratch):
                continue  # inside the Label's own scratch folder, and the root is only an ancestor
            return "bind source %s overlaps the protected location %s" % (source, root)
        if scratch and _inside(source, label) and not any(_inside(source, s) for s in scratch):
            return "bind source %s is inside the Label folder but outside its scratch folders" % source
        if _inside(dest, DATA_ROOT):
            return "a bind has the destination %s, only --ro-bind-data may use %s" % (dest, DATA_ROOT)
        reason = _alias_reason(source, prot, ancestors, scratch, "bind source", pinned=pinned)
        if reason:
            return reason
        route = aliases.runtime_route(dest)
        if route:
            return "bind destination %s is under the %s" % (dest, route)
        reason = _alias_reason(dest, prot, ancestors, scratch, "bind destination", pinned=pinned)
        if reason:
            return reason
        held = pinned.get(source) if pinned is not None else None
        try:
            special = receivers.refuse_special_bind(
                os.readlink("/proc/self/fd/%d" % held.fd) if held is not None else source,
                writable=bind.writable, lstat=(lambda path: os.fstat(held.fd)) if held is not None else os.lstat)
        except aliases.MountInfoError:
            return "cannot judge the mount namespace view"
        if special:
            return special
    for root in scratch:
        reason = _alias_reason(root, prot, ancestors, scratch, "scratch folder", pinned=pinned)
        if reason:
            return reason
    for option, fd, dest in parsed.data_binds:
        if option != "--ro-bind-data":
            return "%s is not allowed, only --ro-bind-data is" % option
        if not fd.isdigit():
            return "--ro-bind-data holds the non-numeric descriptor %r" % fd
        if dest == DATA_ROOT or not _inside(dest, DATA_ROOT):
            return "--ro-bind-data destination %s is not under %s" % (dest, DATA_ROOT)
    if "/tmp" not in parsed.tmpfs:
        return "/tmp is not a private tmpfs"
    return _check_env(env, census_env, trusted_import_root)



def _alias_reason(path: str, prot: Sequence[str], ancestors: set[str], scratch: Sequence[str],
                  what: str, *, pinned: Mapping[str, aliases.Pinned] | None = None) -> str | None:
    """A refusal when ``path`` reaches a Protected_Location by an Alias route, else None.

    An ancestor-only root is left out when the path lies in a scratch folder below it, as in
    the lexical check of ``check_argv``. A mount table that cannot be judged refuses.
    """
    roots = [r for r in prot
             if not (r in ancestors and any(_inside(path, s) and _inside(s, r) for s in scratch))]
    try:
        route = aliases.is_alias_of(path, roots, pinned=pinned.get(path) if pinned is not None else None)
    except aliases.MountInfoError:
        return "cannot judge the mount namespace view"
    if route:
        return "%s %s is an alias of a protected location or a runtime folder: %s" % (
            what, path, route)
    return None

def _check_env(env: Mapping[str, str], census_env: Mapping[str, str],
               trusted_import_root: Path | str | None) -> str | None:
    fixed_config = all(env.get(k) == v for k, v in SAFE_BARE_GIT_CONFIG.items())
    for name in env:
        if _is_credential(name):
            if fixed_config and name in SAFE_BARE_GIT_CONFIG:
                continue
            return "the sandbox environment holds the variable %s" % name
    if "HOME" in env and env["HOME"] == census_env.get("HOME") and env["HOME"]:
        return "HOME of the sandbox is the HOME of the census process"
    taken = {census_env[k] for k in ("HOME", "SSH_AUTH_SOCK", "PYTHONPATH")
             if census_env.get(k)}
    taken |= {v for k, v in census_env.items() if _is_credential(k) and v}
    for name, value in env.items():
        if name in SAFE_BARE_GIT_CONFIG:
            continue
        if name == "PYTHONPATH" and trusted_import_root is not None:
            if _norm(value) != _norm(trusted_import_root):
                return "PYTHONPATH of the sandbox is not the Trusted_Import_Root"
            continue
        if value and value in taken:
            return "the variable %s carries a value taken from the census process" % name
    return None


def check_interpreter_prefix(protected: Sequence[object],
                             build: Callable[..., list[str]] = isolate.build_bwrap_command
                             ) -> str | None:
    """Refuse when a read-only interpreter bind touches a Protected_Location."""
    probe = build("/census-probe-cwd", ["true"])
    prot = _protected_strings(protected)
    try:
        parsed = parse_bwrap(probe)
    except SandboxParseError as error:
        return "cannot judge the interpreter binds: %s" % error
    for bind in parsed.binds:
        if bind.option not in READONLY_OPTIONS:
            continue
        source = bind.source or ""
        if source == "/":
            return "interpreter bind of / exposes every protected location"
        for root in prot:
            if _overlaps(source, root):
                return "interpreter bind source %s overlaps the protected location %s" % (
                    source, root)
    return None


def _nearest_existing(path: Path, stat_fn: Callable[[str], os.stat_result]) -> os.stat_result | None:
    current = Path(path)
    while True:
        try:
            return stat_fn(str(current))
        except OSError:
            if current.parent == current:
                return None
            current = current.parent


def check_scratch_mount(work: Path, out: Path, quota: int,
                        stat_fn: Callable[[str], os.stat_result] = os.stat,
                        usage_fn: Callable[[str], object] = shutil.disk_usage) -> str | None:
    """Check the Work_Folder is an empty, size-bounded mount of its own. Creates nothing."""
    work = Path(work)
    try:
        work_stat = stat_fn(str(work))
    except OSError:
        return "the Work_Folder does not exist"
    if not work.is_dir():
        return "the Work_Folder is not a folder"
    try:
        if any(True for _ in os.scandir(work)):
            return "the Work_Folder is not empty"
    except OSError:
        return "the Work_Folder cannot be listed"
    parent_stat = _nearest_existing(work.parent, stat_fn)
    if parent_stat is None or work_stat.st_dev == parent_stat.st_dev:
        return "the Work_Folder is not the mount point of its own filesystem"
    out_stat = _nearest_existing(Path(out), stat_fn)
    if out_stat is not None and work_stat.st_dev == out_stat.st_dev:
        return "the Work_Folder shares its filesystem with the Private_Folder"
    try:
        total = usage_fn(str(work)).total  # type: ignore[attr-defined]
    except OSError:
        return "the size of the Work_Folder filesystem cannot be read"
    if total > quota:
        return "the Work_Folder filesystem is larger than the scratch quota"
    return None
