"""The real ``bwrap`` boundary: parse the argument list and refuse unsafe mounts.

Pure checks over strings and an injected ``stat``/``disk_usage``. Nothing here
starts a process. Paths in a ``bwrap`` argument list are POSIX paths, so every
comparison is done on normalised POSIX strings and works on any host.
"""

from __future__ import annotations

import os
import posixpath
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from guarddrill import isolate

WRITABLE_OPTIONS = frozenset({"--bind", "--bind-try", "--dev-bind", "--dev-bind-try"})
READONLY_OPTIONS = frozenset({"--ro-bind", "--ro-bind-try"})
BIND_OPTIONS = WRITABLE_OPTIONS | READONLY_OPTIONS
ZERO_ARG = frozenset({"--unshare-all", "--die-with-parent", "--new-session", "--clearenv"})
ONE_ARG = frozenset({"--tmpfs", "--proc", "--dev", "--chdir", "--unsetenv"})
TWO_ARG = BIND_OPTIONS | {"--symlink", "--setenv"}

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
            else:
                other.append(option)
            i += 3
            continue
        raise SandboxParseError("unknown bwrap option %s" % option)
    return ParsedBwrap(unshare, tuple(binds), tuple(tmpfs), tuple(setenv), tuple(unsetenv),
                       clearenv, chdir, command, tuple(other))


def _norm(path: object) -> str:
    text = str(path).replace("\\", "/")
    return posixpath.normpath(text) if text else text


def _real(path: object) -> str:
    text = str(path)
    if os.name == "posix":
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


def protected_locations(work: Path, out: Path, repo_root: Path,
                        environ: Mapping[str, str], current_label: Path | None = None
                        ) -> list[Path]:
    """Every Protected_Location. ``current_label`` is the one Label folder in use."""
    found: list[str] = []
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
        found.append(real)
        for sub in (".git-credentials", ".gitconfig", ".config/git", ".config", ".ssh", ".aws"):
            found.append(posixpath.join(real, sub))
    sock = environ.get("SSH_AUTH_SOCK")
    if sock:
        found.append(_real(posixpath.dirname(sock.replace("\\", "/")) or "/"))
    found.append(_real(repo_root))
    found.append(_real(out))
    work_real = _real(work)
    parent = posixpath.dirname(work_real)
    while parent and parent != work_real:
        if parent != "/":
            found.append(parent)
        work_real, parent = parent, posixpath.dirname(parent)
    work_path = Path(work)
    keep = _real(current_label) if current_label is not None else None
    try:
        if work_path.is_dir():
            for child in work_path.iterdir():
                real = _real(child)
                if real != keep and child.is_dir():
                    found.append(real)
    except OSError:
        pass
    unique: list[Path] = []
    seen: set[str] = set()
    for item in found:
        if item and item not in seen:
            seen.add(item)
            unique.append(Path(item))
    return unique


def _protected_strings(protected: Sequence[object]) -> list[str]:
    return [_norm(p) for p in protected]


def _is_credential(name: str) -> bool:
    return name in CREDENTIAL_NAMES or name.startswith(CREDENTIAL_PREFIXES)


def check_argv(parsed: ParsedBwrap, label_folder: Path | str, protected: Sequence[object],
               host_tmp: Path | str, env: Mapping[str, str],
               census_env: Mapping[str, str], *,
               trusted_import_root: Path | str | None = None) -> str | None:
    """Return a refusal reason, or None when the allowlist of Requirement 3.9 holds."""
    label = _norm(label_folder)
    prot = _protected_strings(protected)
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
            if _overlaps(source, root):
                return "bind source %s overlaps the protected location %s" % (source, root)
    if "/tmp" not in parsed.tmpfs:
        return "/tmp is not a private tmpfs"
    return _check_env(env, census_env, trusted_import_root)


def _check_env(env: Mapping[str, str], census_env: Mapping[str, str],
               trusted_import_root: Path | str | None) -> str | None:
    for name in env:
        if _is_credential(name):
            return "the sandbox environment holds the variable %s" % name
    if "HOME" in env and env["HOME"] == census_env.get("HOME") and env["HOME"]:
        return "HOME of the sandbox is the HOME of the census process"
    taken = {census_env[k] for k in ("HOME", "SSH_AUTH_SOCK", "PYTHONPATH")
             if census_env.get(k)}
    taken |= {v for k, v in census_env.items() if _is_credential(k) and v}
    for name, value in env.items():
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
    probe = build("/census-probe-cwd", ["true"], None)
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
