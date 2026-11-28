"""Receivers: objects that can take a write from target code without being a Scratch path.

Standard library only. ``RECEIVER_HANDLING`` is the table of the eight classes and the one
handling each has; the README prints it and a test compares the two. ``scrub_environment``
builds the environment of the guard from an allowlist, and ``refuse_special_bind`` refuses a
bind source that is a socket, a FIFO, a device node or a read-write directory that holds
another mount.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import stat as stat_mod
from collections.abc import Callable, Mapping

from .. import credentials
from . import aliases

# class name -> handling text (design, "Receiver handling").
RECEIVER_HANDLING: dict[str, str] = {
    "open descriptors passed in": (
        "closed: pass_fds is exact, the shim closes all but the Bridge, the guard starts with "
        "close_fds"),
    "inherited sockets": (
        "refused or unreachable: no socket is passed, socket and bus variables are dropped, a "
        "socket bind is refused, abstract sockets live in the network namespace and are "
        "scoped by Landlock from ABI 6"),
    "shared memory and /dev/shm": (
        "unreachable: own IPC namespace, own /dev/shm, no host bind, no Landlock rule"),
    "message queues": (
        "unreachable: own IPC namespace, no mqueue mount, a bind of /dev/mqueue is refused"),
    "environment files": (
        "refused: the environment is rebuilt from an allowlist, path values are confined to "
        "Scratch or /dev/null, startup-file variables are dropped"),
    "cgroup files": (
        "unreachable: no /sys, own cgroup namespace, no Landlock rule, a bind under /sys is "
        "refused"),
    "special-file binds": (
        "refused: only directories and regular files can be bound, a read-write directory "
        "that holds another mount is refused"),
    "other processes": (
        "refused or unreachable: host processes isolated by the PID namespace; ptrace and process_vm_* denied by "
        "seccomp. The shim shares the guard's PID namespace and Landlock domain; a signalled "
        "shim or a shim stopped past the supervisor deadline is a refusal"),
}

# Environment variables the guard may inherit (a subset of them survives, see scrub below).
GUARD_ENV_KEEP = frozenset({
    "LANG", "LC_ALL",
    "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_ATTR_NOSYSTEM",
    "GIT_TERMINAL_PROMPT", "GIT_LFS_SKIP_SMUDGE", "GIT_OPTIONAL_LOCKS", "GIT_PAGER",
    "GIT_ALLOW_PROTOCOL", "GIT_ASKPASS", "SSH_ASKPASS",
    "GIT_CEILING_DIRECTORIES", "GIT_DIR", "PWD", "PYTHONNOUSERSITE",
})

PLAIN_ENV_KEEP = GUARD_ENV_KEEP | frozenset({
    "USER", "LOGNAME", "SHELL", "TERM", "LC_COLLATE", "LC_CTYPE", "LC_MESSAGES", "LC_MONETARY",
    "LC_NUMERIC", "LC_TIME", "LC_ADDRESS", "LC_IDENTIFICATION", "LC_MEASUREMENT", "LC_NAME", "LC_PAPER",
    "LC_TELEPHONE",
})

# Names that never reach the guard, even if someone adds them to the allowlist.
DROP_EXACT = frozenset({
    "BASH_ENV", "ENV", "PYTHONSTARTUP", "PERL5OPT", "PERL5LIB", "RUBYOPT", "RUBYLIB",
    "NODE_OPTIONS", "NODE_PATH", "PYTHONINSPECT", "PYTHONHOME", "PYTHONPATH",
    "SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "DISPLAY", "GPG_AGENT_INFO",
    "DOCKER_HOST", "CONTAINER_HOST", "WSL_INTEROP",
})
DROP_PREFIXES = ("LD_", "DBUS_")
DROP_SUFFIXES = ("_SOCK", "_SOCKET", "_ADDRESS", "_FILE", "_FILE_PATH", "_SERVER")

_SAFE_VALUE = re.compile(r"^[^\x00]*$")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")


def is_dropped(name: str) -> bool:
    return (name in DROP_EXACT or name.startswith(DROP_PREFIXES)
            or name.endswith(DROP_SUFFIXES))


def _norm(path: str) -> str:
    text = str(path).replace("\\", "/")
    text = re.sub(r"^/{2,}", "/", text)
    return posixpath.normpath(text)


def _confined(value: str, scratch: tuple[str, ...]) -> bool:
    if not value.startswith("/"):
        return True  # not a path value
    norm = _norm(value)
    if norm == "/dev/null":
        return True
    return any(aliases._inside(norm, root) for root in scratch)


def _sandbox_path(value: str | None, roots: tuple[str, ...]) -> str:
    """The entries of ``value`` that lie under one of the sandbox's bound ``roots``."""
    kept = []
    for entry in (value or "").split(":"):
        norm = _norm(entry)
        if (entry.startswith("/") and norm not in kept
                and any(aliases._inside(norm, root) for root in roots)):
            kept.append(norm)
    path = ":".join(kept)
    return path if path and len(path) <= 8192 else "/usr/bin:/bin"


def plain_environment(base: Mapping[str, str], credential_env: tuple[str, ...] = (),
                      path_roots: tuple[str, ...] = ()) -> dict[str, str]:
    """Keep bounded host settings and only the Engine's explicitly named synthetic values.

    HOME is the sandbox's private /tmp, never the host value. PATH keeps only the host entries
    under ``path_roots`` (the folders bound into the sandbox). The fixed git entries preserve
    the Engine's disabled credential helper. Ambient settings that exceed the guest's
    per-value, entry-count or JSON-file bounds are dropped intact.
    """
    env = {"PATH": _sandbox_path(base.get("PATH"), path_roots), "HOME": "/tmp", "TMPDIR": "/tmp",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper", "GIT_CONFIG_VALUE_0": ""}
    synthetic = credentials.value_of("api_key")
    for name in credential_env:
        if (_ENV_NAME.fullmatch(name) and not is_dropped(name) and name not in env
                and base.get(name) == synthetic):
            env[name] = synthetic
    if len(env) > 512:
        raise ValueError("too many synthetic credential variables for the guest environment")
    for name in sorted(PLAIN_ENV_KEEP):
        value = base.get(name)
        if (not isinstance(value, str) or len(value) > 8192 or is_dropped(name)
                or not _SAFE_VALUE.match(value)):
            continue
        candidate = {**env, name: value}
        if len(candidate) <= 512 and len(json.dumps(candidate).encode("utf-8")) <= 262144:
            env = candidate
    return env


def scrub_environment(base: Mapping[str, str], policy, *,
                      fixed: Mapping[str, str] | None = None,
                      keep: frozenset[str] = GUARD_ENV_KEEP) -> dict[str, str]:
    """The environment of the guard command.

    Only allowlisted names survive. A kept value that is an absolute path survives only inside
    a scratch root of the policy or as ``/dev/null``. Startup-file, ``LD_*``, bus and socket
    variables never survive. Then the fixed entries are set: ``PATH`` and the git policy come
    from ``fixed`` (the caller owns them), ``HOME`` and ``PYTHONPATH`` from the policy,
    ``TMPDIR=/tmp``.
    """
    scratch = tuple(_norm(p) for p in getattr(policy, "scratch_roots", ()))
    env: dict[str, str] = {}
    for name, value in base.items():
        if name not in keep or not isinstance(value, str) or is_dropped(name):
            continue
        paths = value.split(":") if name == "GIT_CEILING_DIRECTORIES" else (value,)
        if not _SAFE_VALUE.match(value) or not all(_confined(path, scratch) for path in paths):
            continue
        env[name] = value
    env["HOME"] = policy.home
    env["PYTHONPATH"] = policy.import_root
    env["PYTHONNOUSERSITE"] = "1"
    env["TMPDIR"] = "/tmp"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull if os.name == "posix" else "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = os.devnull if os.name == "posix" else "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if fixed:
        env.update(fixed)
    return env


def refuse_special_bind(path: str, *, writable: bool = False,
                        lstat: Callable[[str], os.stat_result] = os.lstat,
                        mount_points: Callable[[], list[str] | None] | None = None) -> str | None:
    """A reason when ``path`` must not be bound, else None.

    A socket, a FIFO, a character or block device is refused. A directory that is bound
    read-write and holds a mount point of another file system below it is refused.
    ``mount_points()`` returns the mount points of the host (default: ``/proc/self/mountinfo``).
    A path that does not exist is left to the other checks.
    """
    try:
        info = lstat(path)
    except OSError:
        return None
    mode = info.st_mode
    if stat_mod.S_ISSOCK(mode):
        return "bind source %s is a socket" % path
    if stat_mod.S_ISFIFO(mode):
        return "bind source %s is a FIFO" % path
    if stat_mod.S_ISCHR(mode) or stat_mod.S_ISBLK(mode):
        return "bind source %s is a device node" % path
    if writable and stat_mod.S_ISDIR(mode):
        points = mount_points() if mount_points is not None else _host_mount_points()
        base = _norm(path)
        for point in points or ():
            if point != base and aliases._inside(point, base):
                return "bind source %s holds the mount point %s and is read-write" % (path, point)
    return None


def _host_mount_points() -> list[str] | None:
    entries = aliases.read_mountinfo()
    if entries is None:
        return None
    return [entry.mount_point for entry in entries]
