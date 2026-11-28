"""The Census-owned, policy-aware ``bwrap`` supervisor launcher.

The Engine prepends this launcher to every guard command it runs for a Label:

    python -P -m guarddrill.census.launcher --policy-json <JSON> \
        [--receipt-dir <DIR> --receipt-nonce <NONCE>] -- <program> [args...]

It validates the *actual* run against the frozen ``LaunchPolicy`` of its Label and mounts
by pinned file descriptor:

1. Read the actual ``os.getcwd()`` and resolve it physically.
2. Build the real ``isolate.build_bwrap_command`` argument list with private temporary storage.
3. Check each original bind source's runtime route, resolve it and pin it with an ``O_NOFOLLOW``
   walk to an ``O_PATH`` leaf fd, comparing its identity with the validation-time stat.
   Validate the whole list and the retained objects' inode chains and mount IDs with the
   shared ``sandbox.check_argv`` and ``sandbox.check_interpreter_prefix`` against the policy.
4. Confirm the retained descriptors through ``/proc/self/fd`` and replace each path bind with ``--bind-fd`` /
   ``--ro-bind-fd``; order the binds so an ancestor destination is mounted before a
   descendant, so a parent mount cannot later hide the pinned
   child after a path swap.
5. Rebuild the sandbox environment from a fixed guard allowlist (no inherited
   ``GIT_CONFIG_COUNT`` / ``GIT_CONFIG_KEY_*`` / ``GIT_CONFIG_VALUE_*`` and no credential
   variable) plus the fixed ``safe.bareRepository=explicit`` policy.
6. Unlike a launcher that ``execve``s ``bwrap`` and leaves no trusted trace, this one
   stays OUTSIDE the namespace and hands the run to ``guarddrill.linuxiso.supervisor``. The
   supervisor ``Popen``s ``bwrap`` with its own ``--json-status-fd`` pipe and a Bridge pipe,
   starts the guest shim inside (Landlock, seccomp and ``close_fds`` are applied there),
   reads the bounded status stream and the Bridge records, requires one startup, one valid
   Bridge stream and exactly one terminal exit-code equal to the waited return code and to
   the ``exit`` record, and only then publishes a completion receipt, with the SHA-256 of the
   Bridge stream, in the adapter's inaccessible receipt directory. A policy, setup, exec,
   status or Bridge fault publishes no completion. ``bwrap`` consumes the bind fds, the data
   fds and the status-write fd; the status-read fd, the Bridge read end and the receipt
   directory stay in this trusted supervisor. The guard command holds none of them.
7. ``--print-policy`` prints the exact Landlock policy text and starts nothing. The Landlock
   mode (``required`` or ``opt-out``) is read from the policy only.

Any problem fails closed with ``LAUNCHER_FAILURE`` (125), never a silent path bind, and
never a forged completion. Standard library plus ``guarddrill.isolate``, the census
``sandbox``, ``policy``, ``gitenv`` and ``receipt`` modules and ``guarddrill.linuxiso``; it
imports nothing from the Engine runner.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import stat
import subprocess
import sys

from guarddrill import isolate
from guarddrill.census import CENSUS_TRUSTED_PATH, receipt, sandbox
from guarddrill.census.gitenv import SAFE_BARE_GIT_CONFIG
from guarddrill.census.policy import LaunchPolicy
from guarddrill.linuxiso import aliases, landlock, receivers, supervisor

LAUNCHER_FAILURE = 125
_STATUS_LIMIT = supervisor.STATUS_LIMIT  # a bwrap --json-status-fd stream is a few hundred bytes.

_FD_OPTION = {"--bind": "--bind-fd", "--ro-bind": "--ro-bind-fd"}
_FD_BIND_OPTIONS = frozenset(_FD_OPTION.values())

# The environment the sandboxed guard command is allowed to carry. Everything else is
# dropped. No GIT_CONFIG_COUNT / GIT_CONFIG_KEY_* / GIT_CONFIG_VALUE_* and no credential
# variable is on this list, so none can reach the sandbox; the fixed safe.bareRepository
# policy and PATH/HOME/PYTHONPATH are set from the policy, not from the base. The list and the
# scrubbing live in ``linuxiso.receivers``.
GUARD_ENV_KEEP = receivers.GUARD_ENV_KEEP


class LaunchRefused(Exception):
    """A validation step refused the launch. The message names the reason."""


_StatusError = supervisor.StatusError


def _fail(message: str) -> int:
    sys.stderr.write("census-launcher: " + message + "\n")
    return LAUNCHER_FAILURE


def _safe_close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass


# ---------------------------------------------------------------- race-safe pinning


def _pin_fd(real: str, identity: tuple[int, int], *,
            ancestry: list[tuple[int, int]] | None = None) -> int:
    """Open ``real`` with a per-component ``O_NOFOLLOW`` walk and return an O_PATH fd.

    The walk fails closed if any component is a symlink, so the fd can only refer to a path
    reached with no link traversal. The leaf must be a directory or a regular file, and
    ``/proc/self/fd`` must still show the validated path, and the identity of the leaf must be
    the identity recorded during validation preparation. ``ancestry`` records the actual
    descriptor walk for validation of that same object after pinning.
    """
    if not real.startswith("/"):
        raise LaunchRefused("bind source %s is not absolute" % real)
    parts = [p for p in real.split("/") if p]
    base = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    dir_fd = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for i, part in enumerate(parts):
            if ancestry is not None:
                info = os.fstat(dir_fd)
                ancestry.append((info.st_dev, info.st_ino))
            flags = base | (os.O_DIRECTORY if i < len(parts) - 1 else 0)
            try:
                nxt = os.open(part, flags, dir_fd=dir_fd)
            except OSError as error:
                raise LaunchRefused("cannot pin %s at %r: %s" % (real, part, error)) from None
            os.close(dir_fd)
            dir_fd = nxt
        leaf = dir_fd
        dir_fd = -1
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)
    try:
        info = os.stat(leaf)
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise LaunchRefused("pinned source %s is neither a directory nor a regular file" % real)
        if (info.st_dev, info.st_ino) != identity:
            raise LaunchRefused("pinned source %s is not the object that was checked" % real)
        if ancestry is not None:
            ancestry.append((info.st_dev, info.st_ino))
        seen = os.readlink("/proc/self/fd/%d" % leaf)
        if sandbox._norm(seen) != sandbox._norm(real):
            raise LaunchRefused("pinned source %s now resolves to %s" % (real, seen))
        os.set_inheritable(leaf, True)
    except OSError as error:
        os.close(leaf)
        raise LaunchRefused("cannot confirm the pinned source %s: %s" % (real, error)) from None
    except LaunchRefused:
        os.close(leaf)
        raise
    return leaf


def _real(path: str) -> str:
    """Canonical spelling: realpath on Linux (resolves aliases), normalised elsewhere."""
    return sandbox._real(path)


def _split_program(argv: list[str]) -> tuple[str, list[str]]:
    if not argv:
        raise LaunchRefused("the bwrap argument list is empty")
    return argv[0], list(argv[1:])


# ---------------------------------------------------------------- argv handling


def _rewrite_sources_to_real(argv: list[str]) -> list[str]:
    """Check each bind's original runtime route, then replace it by its real path."""
    out = list(argv)
    i = 0
    while i < len(out):
        tok = out[i]
        if tok == "--":
            break
        if tok in sandbox.BIND_OPTIONS:
            source = out[i + 1]
            try:
                real, route = aliases.resolve_path(source)
            except aliases.MountInfoError:
                raise LaunchRefused("cannot judge the mount namespace view") from None
            if route is not None:
                raise LaunchRefused("bind source %s is an alias of a protected location or a "
                                    "runtime folder: %s" % (source, route))
            out[i + 1] = real
            i += 3
        elif tok in sandbox.TWO_ARG:
            i += 3
        elif tok in sandbox.ONE_ARG:
            i += 2
        elif tok in sandbox.ZERO_ARG:
            i += 1
        else:
            raise LaunchRefused("the bwrap argument list holds the unexpected option %r" % tok)
    return out


def _validate(parsed_argv: list[str], policy: LaunchPolicy, *,
              pinned: dict[str, aliases.Pinned] | None = None) -> None:
    """Validate the real-path argument list against the policy. Raises on refusal."""
    try:
        parsed = sandbox.parse_bwrap(parsed_argv)
    except sandbox.SandboxParseError as error:
        raise LaunchRefused("cannot judge the bwrap argument list: %s" % error) from None
    reason = sandbox.check_argv(
        parsed, policy.work, policy.protected, policy.host_tmp, {}, {},
        scratch_roots=policy.scratch_roots, ancestor_only=policy.ancestor_only, pinned=pinned)
    if reason:
        raise LaunchRefused(reason)
    reason = sandbox.check_interpreter_prefix(policy.protected)
    if reason:
        raise LaunchRefused(reason)


def _to_fd_binds(argv: list[str], pinned_fds: list[int]) -> tuple[list[str], list[int]]:
    """Replace each validated bind with the descriptor already checked for that occurrence."""
    out: list[str] = []
    fds: list[int] = []
    pins = iter(pinned_fds)
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            out.extend(argv[i:])
            break
        if tok in sandbox.BIND_OPTIONS:
            fd_option = _FD_OPTION.get(tok)
            if fd_option is None:
                raise LaunchRefused("the bind option %s has no file-descriptor form" % tok)
            dest = argv[i + 2]
            fd = next(pins)
            fds.append(fd)
            out.extend([fd_option, str(fd), dest])
            i += 3
        elif tok in sandbox.TWO_ARG:
            out.extend(argv[i:i + 3])
            i += 3
        elif tok in sandbox.ONE_ARG:
            out.extend(argv[i:i + 2])
            i += 2
        elif tok in sandbox.ZERO_ARG:
            out.append(tok)
            i += 1
        else:
            raise LaunchRefused("the bwrap argument list holds the unexpected option %r" % tok)
    return out, fds


def _order_binds(options: list[str]) -> list[str]:
    """Reorder the fd-bind triples so an ancestor destination is mounted before a descendant.

    ``bwrap`` applies binds in order. Mounting an ancestor after the working directory
    would overmount and hide the pinned child, so after a path swap the sandbox could see a
    different inode under the working directory. A stable sort of the bind triples by the
    number of path components in the destination puts every ancestor first and leaves
    non-overlapping binds (which do not care about order) in their original sequence.
    """
    slots: list[int] = []
    triples: list[list[str]] = []
    i = 0
    while i < len(options):
        tok = options[i]
        if tok == "--":
            break
        if tok in _FD_BIND_OPTIONS:
            slots.append(i)
            triples.append(options[i:i + 3])
            i += 3
        elif tok in sandbox.TWO_ARG or tok == "--symlink":
            i += 3
        elif tok in sandbox.ONE_ARG:
            i += 2
        else:
            i += 1
    order = sorted(range(len(triples)),
                   key=lambda k: sandbox._norm(triples[k][2]).count("/"))
    out = list(options)
    for slot, k in zip(slots, order):
        out[slot:slot + 3] = triples[k]
    return out


# ---------------------------------------------------------------- environment


def build_sandbox_env(base: dict[str, str], policy: LaunchPolicy) -> dict[str, str]:
    """The allowlisted environment the sandboxed guard command runs with.

    ``receivers.scrub_environment`` does the work: only guard-safe keys of ``base`` survive,
    a path value survives only inside Scratch or as ``/dev/null``, and startup-file, ``LD_*``,
    bus and socket variables never do. ``PATH`` is the Trusted_Path, ``HOME`` the Label's
    fresh home and ``PYTHONPATH`` the Trusted_Import_Root, all from the policy. The fixed
    ``safe.bareRepository=explicit`` policy is added so the sandboxed git refuses an
    auto-discovered bare repository; no inherited GIT_CONFIG_* survives.
    """
    return receivers.scrub_environment(
        base, policy, fixed={"PATH": CENSUS_TRUSTED_PATH, **SAFE_BARE_GIT_CONFIG})


def _bind_sources(options: list[str]) -> list[str]:
    """The real-path bind sources of a (real-path) option list."""
    try:
        parsed = sandbox.parse_bwrap(options)
    except sandbox.SandboxParseError as error:
        raise LaunchRefused("cannot judge the bwrap argument list: %s" % error) from None
    return [b.source or "" for b in parsed.binds]


def check_receipt_dir(receipt_dir: str, options: list[str]) -> None:
    """Refuse when the receipt directory is visible in the sandbox.

    The receipt directory (resolved) must lie outside every bind source, so neither it nor
    any ancestor of it is mounted, and the untrusted command has no path to it.
    """
    real = _real(receipt_dir)
    if not real.startswith("/") and not (len(real) > 1 and real[1] == ":"):
        raise LaunchRefused("the receipt directory is not absolute")
    for source in _bind_sources(options):
        if source and sandbox._inside(real, source):
            raise LaunchRefused("the receipt directory %s lies inside the bind source %s"
                                % (real, source))


# ---------------------------------------------------------------- build and supervise


def check_policy_canonical(policy: LaunchPolicy) -> None:
    """Refuse a policy path whose resolved form differs from its spelling in the policy.

    A policy cannot carry an Alias spelling (a symbolic link, ``/proc/self/root/...``): every
    path of it must equal its own ``realpath`` on this host.
    """
    paths = [policy.work, policy.host_tmp, policy.home, policy.import_root,
             *policy.scratch_roots, *policy.protected, *policy.ancestor_only]
    for path in paths:
        if _real(path) != path:
            raise LaunchRefused("the policy path %s is not canonical on this host (it resolves "
                                "to %s)" % (path, _real(path)))


def build_launch(policy: LaunchPolicy, command: list[str], cwd: str,
                 *, build=isolate.build_bwrap_command, receipt_dir: str | None = None
                 ) -> tuple[list[str], list[int], dict[str, str]]:
    """The fd-bind ``bwrap`` argv (program + ordered options), its fds and the sandbox env.

    ``cwd`` is the actual working directory and is resolved physically here. When a
    ``receipt_dir`` is given it must lie outside every bind source. Raises ``LaunchRefused``
    on any policy violation, having closed any fd it opened.
    """
    argv, fds, env, _options = build_launch_ex(policy, command, cwd, build=build,
                                               receipt_dir=receipt_dir)
    return argv, fds, env


def build_launch_ex(policy: LaunchPolicy, command: list[str], cwd: str,
                    *, build=isolate.build_bwrap_command, receipt_dir: str | None = None
                    ) -> tuple[list[str], list[int], dict[str, str], list[str]]:
    """``build_launch`` plus the validated real-path option list (the Landlock rules come from it)."""
    cwd_real = _real(cwd)
    path_argv = build(cwd_real, command)
    prog, options = _split_program(path_argv)
    real_options = _rewrite_sources_to_real(options)
    pinned: dict[str, aliases.Pinned] = {}
    fds: list[int] = []
    try:
        for source in _bind_sources(real_options):
            try:
                info = os.stat(source)
            except OSError as error:
                raise LaunchRefused("cannot stat the bind source %s: %s" % (source, error)) from None
            chain: list[tuple[int, int]] = []
            fd = _pin_fd(source, (info.st_dev, info.st_ino), ancestry=chain)
            fds.append(fd)
            try:
                with open("/proc/self/fdinfo/%d" % fd, encoding="utf-8") as handle:
                    mount_id = next(int(line.split()[1]) for line in handle
                                    if line.startswith("mnt_id:"))
            except (OSError, ValueError, IndexError, StopIteration):
                raise LaunchRefused("cannot confirm the pinned mount") from None
            held = aliases.Pinned(fd, tuple(reversed(chain)), mount_id)
            previous = pinned.get(source)
            if previous is not None and (previous.chain, previous.mount_id) != (held.chain, held.mount_id):
                raise LaunchRefused("pinned source %s is not the object that was checked" % source)
            pinned[source] = held
        _validate(real_options, policy, pinned=pinned)
        if receipt_dir is not None:
            check_receipt_dir(receipt_dir, real_options)
        fd_options, _ = _to_fd_binds(real_options, fds)
        fd_options = _order_binds(fd_options)
        for source, held in pinned.items():
            if sandbox._norm(os.readlink("/proc/self/fd/%d" % held.fd)) != sandbox._norm(source):
                raise LaunchRefused("pinned source %s is not the object that was checked" % source)
        env = build_sandbox_env(dict(os.environ), policy)
    except BaseException:
        for fd in fds:
            _safe_close(fd)
        raise
    return [prog, *fd_options], fds, env, real_options


_parse_status = supervisor.parse_status


class _Receipt:
    """Where and how this launch publishes its receipt (absent when no receipt was asked)."""

    def __init__(self, directory: str | None, nonce: str, digest: str, identity: str) -> None:
        self.directory, self.nonce, self.digest, self.identity = directory, nonce, digest, identity

    def failed(self, startup_seen: bool = False, terminal: int | None = None,
               reason: str = "") -> None:
        if not self.directory:
            return
        try:
            receipt.publish(self.directory, self.nonce, self.digest, self.identity,
                            receipt.STATUS_FAILED, terminal, startup_seen, None, reason)
        except receipt.ReceiptError:
            pass

    def completed(self, terminal: int, bridge_sha256: str | None = None) -> bool:
        if not self.directory:
            return True
        try:
            receipt.publish(self.directory, self.nonce, self.digest, self.identity,
                            receipt.STATUS_COMPLETED, terminal, True, bridge_sha256)
        except receipt.ReceiptError as error:
            sys.stderr.write("census-launcher: cannot publish receipt: %s\n" % error)
            return False
        return True


def supervise(bwrap: str, fd_argv: list[str], fds: list[int], env: dict[str, str],
              rec: _Receipt) -> int:
    """Run ``bwrap`` directly (no shim) as a supervised child, read its terminal exit, publish a
    receipt. ``main`` does not use it: it calls ``supervisor.run``, which adds the guest shim
    and the Bridge. This function stays for the bind-order proof of ``test_census_launch_real``,
    which needs a plain ``bwrap`` run with the pinned descriptors and the real standard streams.

    Returns ``bwrap``'s return code (so the core gate reads the guard's real exit), and
    publishes a completion receipt only when the status stream proves exactly one startup
    and one terminal exit equal to that return code. Any other outcome publishes no
    completion and returns ``LAUNCHER_FAILURE``, so the Census adapter will not let a
    verdict stand.
    """
    r_fd, w_fd = os.pipe()  # both non-inheritable (PEP 446); only w_fd is passed to bwrap
    os.set_inheritable(w_fd, True)
    argv = [bwrap, "--json-status-fd", str(w_fd), *fd_argv[1:]]
    try:
        # No new session: bwrap stays in the launcher's process group so the Engine's
        # procguard timeout kills it; --die-with-parent (from build_bwrap_command) also
        # kills the sandboxed command if this supervisor dies. stdin/stdout/stderr are
        # inherited so the payload and the guard's output flow as before. close_fds=True
        # with pass_fds limited to the status-write fd and the pinned bind fds: the
        # status-read fd and any receipt or traversal fd stay in this process.
        proc = subprocess.Popen(argv, env=env, pass_fds=(w_fd, *fds), close_fds=True)
    except OSError as error:
        _safe_close(r_fd)
        _safe_close(w_fd)
        for fd in fds:
            _safe_close(fd)
        rec.failed()
        sys.stderr.write("census-launcher: cannot start bwrap: %s\n" % error)
        return LAUNCHER_FAILURE
    _safe_close(w_fd)
    for fd in fds:
        _safe_close(fd)
    chunks: list[bytes] = []
    total = 0
    overflow = False
    read_failed = False
    try:
        while True:
            block = os.read(r_fd, 65536)
            if not block:
                break
            chunks.append(block)
            total += len(block)
            if total > _STATUS_LIMIT:
                overflow = True
                break
    except OSError:
        read_failed = True
    finally:
        _safe_close(r_fd)
    rc = proc.wait()
    if overflow or read_failed:
        rec.failed()
        return LAUNCHER_FAILURE
    try:
        startup_seen, terminal = _parse_status(b"".join(chunks))
    except _StatusError as error:
        sys.stderr.write("census-launcher: status stream rejected: %s\n" % error)
        rec.failed()
        return LAUNCHER_FAILURE
    if terminal != rc:
        sys.stderr.write("census-launcher: terminal exit %d != return code %d\n" % (terminal, rc))
        rec.failed(startup_seen, terminal)
        return LAUNCHER_FAILURE
    if not rec.completed(terminal):
        return LAUNCHER_FAILURE
    return rc


# ---------------------------------------------------------------- entry point

_RECEIPT_KEYS = ("--receipt-dir", "--receipt-nonce", "--receipt-identity")


def _parse(argv: list[str]) -> tuple[str, dict[str, str], list[str]] | None:
    """Parse policy, optional receipt and timeout options before ``-- CMD``.

    The receipt options come all together or not at all; each option at most once. The
    first ``--`` ends the launcher's own options, so the guard command cannot add any.
    """
    items = list(argv)
    policy_json: str | None = None
    options: dict[str, str] = {}
    i = 0
    while i < len(items):
        tok = items[i]
        if tok == "--":
            if policy_json is None:
                return None
            receipt_keys = set(options) & set(_RECEIPT_KEYS)
            if receipt_keys and receipt_keys != set(_RECEIPT_KEYS):
                return None
            return policy_json, options, items[i + 1:]
        if i + 1 >= len(items):
            return None
        value = items[i + 1]
        if tok == "--policy-json":
            if policy_json is not None:
                return None
            policy_json = value
        elif tok in _RECEIPT_KEYS or tok == "--timeout":
            if tok in options:
                return None
            if tok == "--timeout":
                try:
                    timeout = float(value)
                except ValueError:
                    return None
                if not math.isfinite(timeout) or not 0 < timeout <= 3600:
                    return None
            options[tok] = value
        else:
            return None
        i += 2
    return None


def _census_builder(receipt_dir: str | None):
    """The builder that ``supervisor.run`` calls: validate, pin and add the data binds."""

    def build(policy: LaunchPolicy, guest_command: list[str], cwd: str, data_fds: dict[str, int],
              mode: str) -> supervisor.Built:
        path_builder = supervisor.make_path_builder(isolate.build_bwrap_command, data_fds, mode)
        try:
            check_policy_canonical(policy)
            argv, fds, env, options = build_launch_ex(
                policy, guest_command, cwd, build=path_builder, receipt_dir=receipt_dir)
        except LaunchRefused as error:
            raise supervisor.Refused(str(error)) from None
        except OSError as error:
            raise supervisor.Refused("cannot build the sandbox launch: %s" % error) from None
        return supervisor.Built(argv=argv, options=options, fds=fds, env=env)

    return build


def print_policy(argv: list[str]) -> int:
    """``--print-policy [--policy-json J]``: the exact Landlock policy text, no process started."""
    if argv:
        return _fail("usage: launcher --print-policy")
    sys.stdout.write(landlock.policy_text())
    sys.stdout.flush()
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--print-policy"]:
        return print_policy(argv[1:])
    parsed = _parse(argv)
    if parsed is None:
        return _fail("usage: launcher --policy-json <JSON> [--receipt-dir D --receipt-nonce N "
                     "--receipt-identity I] [--timeout SECONDS] -- COMMAND [ARGS...]")
    raw_policy, rec_opts, command = parsed
    if not command:
        return _fail("no command was given to run in the sandbox")
    if sys.platform != "linux":
        return _fail("the census launcher runs on linux only")
    try:
        policy = LaunchPolicy.from_json(raw_policy)
    except Exception as error:  # noqa: BLE001 - any policy fault fails closed
        return _fail("the launch policy is not acceptable: %s" % error)
    rec = _Receipt(rec_opts.get("--receipt-dir"), rec_opts.get("--receipt-nonce", ""),
                   receipt.policy_digest(raw_policy), rec_opts.get("--receipt-identity", ""))
    bwrap = shutil.which("bwrap", path=CENSUS_TRUSTED_PATH)
    if bwrap is None:
        rec.failed(False, None, "bwrap was not found on the trusted path")
        return _fail("bwrap was not found on the trusted path")
    run_options = {"timeout": float(rec_opts["--timeout"])} if "--timeout" in rec_opts else {}
    return supervisor.run(policy, command, os.getcwd(), rec, builder=_census_builder(rec.directory),
                          bwrap=bwrap, **run_options)


def _exit(code: int) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass
    os._exit(code)


if __name__ == "__main__":
    _exit(main(sys.argv[1:]))
