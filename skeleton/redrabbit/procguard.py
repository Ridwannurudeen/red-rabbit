"""Run one gate command so that nothing it starts can outlive the call.

Rabbit code runs inside the gate's ``pytest``. It can start a detached or
background child that keeps running after pytest exits and then touches git
after the headcount has looked. :func:`run_contained` closes that gap:

* Windows: the command runs inside a Job Object created with ``ctypes`` and
  ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``. Breakaway is not allowed. The process
  is created suspended, assigned to the job, and only then resumed, so it cannot
  spawn anything first. The job is terminated and closed before the call returns.
* Linux: the command runs inside a new PID and IPC namespace, started with
  ``bwrap --dev-bind / / --unshare-pid --unshare-ipc --unshare-net
  --unshare-cgroup-try --die-with-parent --proc /proc --tmpfs /run [--tmpfs /var/run]
  --chdir <cwd> -- <command>`` (``--tmpfs /var/run`` is added only when ``/var/run`` is
  a real directory). The kernel kills every process of a PID namespace when
  its init exits, so no descendant can outlive the call, whatever it changes about
  itself, and no descendant can be re-parented to the engine. The command runs in its
  own process group and the whole group is sent SIGKILL before the call returns; the
  engine is a child subreaper (``prctl(PR_SET_CHILD_SUBREAPER)``). These stay as a
  second layer that checks the namespace held. ``/run`` and ``/var/run`` are empty
  tmpfs and the network namespace is private, so the sockets of the user bus and of
  system services, and every abstract socket, are unreachable; a filesystem socket bound
  at any other path the bind exposes remains reachable (Requirement 12.3 hides only the
  bus and service sockets). ``DBUS_SESSION_BUS_ADDRESS``, ``XDG_RUNTIME_DIR`` and
  ``SSH_AUTH_SOCK`` are removed from the command's environment. When ``bwrap`` is not
  available or the user namespace cannot be created, :func:`run_contained` raises
  :class:`ContainError` with the reason ``pid namespace unavailable`` and the gate
  answers ``DID_NOT_RUN``; there is no fallback to the poll alone.
* Linux, inside an outer sandbox: where the engine itself runs under a seccomp filter that
  denies the calls ``bwrap`` needs for a PID namespace (``isolate.py --backend bwrap``), the
  command starts through ``pidns_init.py`` instead. That script makes the namespace with
  ``unshare(CLONE_NEWUSER | CLONE_NEWPID)``, the one namespace call the outer filter allows,
  and runs the command as process 2 of it, under its own seccomp filter that denies every
  namespace call, ``mount``, ``chroot`` and ``clone3``, with no capability. Process 1 of the
  namespace is a small init: the command, its descendants and anything made with
  ``CLONE_PARENT`` or a double fork stay inside, nothing outside has a process id the command
  can use (the engine and the guest shim cannot be signalled), and a process still alive when
  the command exits is killed with the namespace and reported as an escape. This mode is used
  only when ``bwrap`` cannot make the namespace, and only when the engine is already in a
  sandbox with ``no_new_privs``, a seccomp filter and a network namespace of its own; any
  other host answers ``pid namespace unavailable`` as before. There is no mode in which the
  command shares the engine's PID namespace.
* Windows, second layer: a process snapshot (``CreateToolhelp32Snapshot``) is taken
  before and after the run. A process that is new, belongs to the current user and
  is still alive afterwards is an escape only when it can be attributed to the run:
  (a) its parent chain, walked through the snapshot taken after the run, reaches a
  process that was in the job or in the run's process tree; or (b) its parent is a
  launcher used for remote process creation (the WMI provider host, the task host or
  the Task Scheduler's service host) and its command line names the run's working
  directory or another path given in ``attribution_paths``. The command line is read
  with ``NtQueryInformationProcess(ProcessCommandLineInformation)``. A process whose
  command line cannot be read is not attributed. An attributed process is killed with
  everything it started, and the call raises :class:`ContainError`.
* Windows, fail closed without killing: a new process of the current user that is still
  alive afterwards and whose parent is one of those launchers, but that cannot be
  attributed, is never killed and never touched. The call raises :class:`ContainError`
  anyway, naming the process id, the image name and the parent, so every caller answers
  ``DID_NOT_RUN``: the run cannot show that the command left nothing running. This failure
  is not written to the ledger of :func:`take_escapes`, because the process may belong
  to the user. An ordinary new process whose parent is not one of those launchers is
  ignored completely.
* Windows, task host housekeeping: Windows starts ``taskhostw.exe`` and
  ``backgroundTaskHost.exe`` from the Task Scheduler service on its own. Such a process is
  not counted as launcher-started when its image path (``QueryFullProcessImageNameW``,
  compared case-insensitively) is in ``%SystemRoot%\\System32`` and its parent is the
  service host that runs the Schedule service or a launcher. Anything it starts is judged
  as usual, and every other unattributed launcher child still fails the run. The
  before-and-after file check still covers what such a process could write.
* Linux: a poll thread walks ``/proc`` while the command runs and records the identity
  (pid plus start time from ``/proc/<pid>/stat``) of every descendant of the command. After
  the group kill, every recorded descendant that is still alive with the same start time
  is killed and reaped. This is a second-layer check on the namespace: because the kernel
  kills every process of the PID namespace when its init exits, no recorded descendant
  should remain. A survivor, or a process the engine could still adopt, is a containment
  failure.

* Windows, parent links: the poll thread records pid -> parent pid for each process first
  seen after the watch began. A new process counts as launcher-started when walking those
  links upward from its parent reaches a launcher, so a worker whose middle process (a
  ``cmd`` that WMI started) has exited is still tied to the launcher. The outcome is as for
  a direct child. A middle process that lives less than one poll (20 ms) is never recorded.
* Linux, adopted unknowns: because every descendant runs in the PID namespace and is
  re-parented to the namespace init, the engine cannot adopt a descendant, so an adopted
  unknown is impossible. If :func:`run_contained` ever sees a live child of the engine that
  is new since the run began and was never recorded, it raises :class:`ContainError` with
  the reason ``adopted child on a namespace run`` and writes nothing to the ledger.

Remaining limits: a process started through a system service under another account
cannot be attributed to the run. On Windows a process started through any other service or
broker than WMI and the Task Scheduler is not seen (the run keeps its verdict); on Linux
the same holds for any broker reached through a filesystem socket outside /run, for example
a tmux or editor server under /tmp or the home folder; a
launcher-started process that already exited before the run ended is not seen, and neither
is one that a service starts after the run has ended.
Every containment failure is also recorded in a ledger that the headcount reads
(:func:`take_escapes`).

One contained run at a time per machine and session (Windows): the watch cannot tell a
process that another run started through a launcher (a second copy of the suite, a test that
creates processes through WMI) from one the command started, because a launcher-created
process does not record its caller. Overlapping runs would therefore fail each other with
"cannot be attributed" whenever they happen to coincide, and the same drill would give a
different verdict on a busy machine. `run_contained` holds a named mutex from before the
first process snapshot until after the last one. The wait for it is not part of the command's
timeout; a wait of `LOCK_WAIT_SECONDS` raises :class:ContainError, so the answer is
`DID_NOT_RUN` with the reason, never a verdict. A command started inside a held run carries
`RR_RUN_LOCK_HELD` in its environment, so an engine running inside it does not wait for its
own parent. The lock does not cover processes that something other than a contained run
starts through a launcher (the user's scheduled tasks); those still fail closed, as above.

Output goes to temporary files, not pipes. A child that inherited a pipe would
keep ``communicate()`` waiting until the child exits.
"""

from __future__ import annotations

import ntpath
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from redrabbit import live as live_list
from redrabbit import pidns_init

__all__ = ["ContainError", "ContainedProcess", "escapes_pending", "exclusive_run", "not_started_message",
           "require_started", "reset_tree_state", "run_contained", "take_escapes", "tree_confirmed"]

JOB_KILL_WAIT_SECONDS = 10.0
# How long a run waits for another contained run on the machine to finish (Windows).
LOCK_WAIT_SECONDS = 1800.0
RUN_LOCK_ENV = "RR_RUN_LOCK_HELD"
_RUN_LOCK_NAME = "Local\\RedRabbit-contained-run"
# Windows: how long a console host (conhost.exe) that a run process caused may outlive the
# job before it counts as an escape. Windows ends it by itself once its last client is gone.
CONHOST_GRACE_SECONDS = 5.0
CONHOST_POLL_SECONDS = 0.05
_CONHOST_NAME = "conhost.exe"


class ContainedProcess(subprocess.CompletedProcess):
    """A ``CompletedProcess`` that also says whether the target command really started.

    ``target_exec`` is True when the operating system ran the command (``execve`` succeeded, or
    Windows created the process). It is False when the start was refused or failed (no such
    file, no permission, a launcher that never reached ``execve``). On Linux the launcher
    confirms the exec through ``/proc`` and reports it on its own descriptor (``pidns_init.py``),
    so the command cannot forge it and a command that really exits with 127 is still
    ``target_exec`` True. A ``returncode`` is the command's own only when ``target_exec`` is True;
    every caller routes ``target_exec`` False to its did-not-run path first
    (:func:`require_started`).
    """

    def __init__(self, args, returncode, stdout=None, stderr=None, target_exec: bool = True) -> None:
        super().__init__(args, returncode, stdout, stderr)
        self.target_exec = target_exec


def require_started(cmd, done):
    """Return ``done``; raise :class:`ContainError` when the target command never started.

    ``done`` is what :func:`run_contained` returned. ``None`` (a timeout of a started command)
    and a ``CompletedProcess`` without ``target_exec`` (a test double) pass unchanged.
    """
    if done is not None and getattr(done, "target_exec", True) is False:
        raise ContainError(not_started_message(cmd, done))
    return done


def not_started_message(cmd, done) -> str:
    """Why a command with ``target_exec`` False never ran: the first line the launcher printed."""
    name = cmd if isinstance(cmd, str) else (cmd[0] if cmd else "")
    lines = [l.strip() for l in (done.stderr or "").splitlines() if l.strip()]
    return f"could not start {name}: " + (lines[0] if lines else "the launcher never reached the command")[:200]


class ContainError(OSError):
    """The command could not be contained: it was not run, or something escaped the container."""


# What this thread knows of the process trees of its contained runs. A run that returns or raises says whether
# its job was *confirmed* empty (a positive count of zero, never a failed query). A caller that must not undo
# the access it gave the tree (the Windows boundary revokes its grants) asks ``tree_confirmed`` first: with no
# run recorded since ``reset_tree_state``, or one run that was not confirmed, the answer is False.
_tree_state = threading.local()


def reset_tree_state() -> None:
    """Forget the tree state of this thread: no contained run is recorded."""
    _tree_state.seen = False
    _tree_state.all_drained = True
    _tree_state.prior = True


def _begin_launch() -> None:
    """A launch is pending from before its process starts: until its own end is seen (``_kill_noting``), nothing is
    confirmed, so an interrupt anywhere after the start can never leave an earlier phase's confirmation standing."""
    _tree_state.prior = bool(getattr(_tree_state, "all_drained", True))
    _tree_state.seen = True
    _tree_state.all_drained = False


def _note_tree(drained: bool) -> None:
    _tree_state.seen = True
    _tree_state.all_drained = bool(getattr(_tree_state, "all_drained", True)) and bool(drained)


def tree_confirmed() -> bool:
    """True when this thread ran at least one contained command since ``reset_tree_state`` and every one of
    them ended with a job that was confirmed to hold no process."""
    return bool(getattr(_tree_state, "seen", False)) and bool(getattr(_tree_state, "all_drained", False))


_ESCAPES: list[str] = []


def _record_escape(message: str) -> None:
    _ESCAPES.append(message)


def _conhost_qualifies(image_path, system_root, parent, tree, job_active, resolve=None) -> bool:
    """True when a suspect may be given the console host grace wait.

    All of these must hold: its image path is exactly ``%SystemRoot%\\System32\\conhost.exe``
    (case-insensitive, after ``resolve``); its parent pid is in the run's tree; and the job
    has no active process. A name alone never qualifies.
    """
    if job_active or not image_path or not system_root or parent not in tree:
        return False
    fix = resolve or (lambda path: path)

    def norm(path: str) -> str:
        return ntpath.normcase(ntpath.normpath(fix(path).replace("/", "\\")))

    return norm(image_path) == norm(ntpath.join(system_root, "System32", _CONHOST_NAME))


def _settle_suspects(suspects, qualifies, alive, terminate, clock, sleep, grace=None) -> list[str]:
    """Judge the suspects and return the escape messages; each reported process is killed.

    A qualifying console host that exits within the grace wait is dropped without a message.
    One that is still alive afterwards is killed, and the message says it outlived the wait.
    ``suspects`` maps ``(pid, creation time)`` to ``(parent pid, name, sid)``. ``alive`` takes
    ``(pid, creation time)``, so a reused pid is never mistaken for the console host.
    """
    wait = CONHOST_GRACE_SECONDS if grace is None else grace
    graced = {key for key, info in suspects.items() if qualifies(key, info)}
    outlived: set = set()
    if graced:
        deadline = clock() + wait
        waiting = set(graced)
        while True:
            waiting = {key for key in waiting if alive(*key)}
            if not waiting or clock() >= deadline:
                break
            sleep(CONHOST_POLL_SECONDS)
        outlived = waiting
    problems = []
    for key, (ppid, name, _sid) in sorted(suspects.items()):
        if key in graced and key not in outlived:
            continue
        terminate(*key)
        reason = "started outside the job while the command ran"
        if key in outlived:
            reason += f", outlived the {wait:g}s grace wait for a console host,"
        problems.append(f"process {key[0]} ({name}, parent {ppid}) {reason} and was killed")
    return problems


def _extra_variants(text: str) -> set[str]:
    """Other spellings of an existing path (Windows short names); none elsewhere."""
    return set()


def _fold(text: str) -> str:
    return text.replace("/", "\\").lower() if sys.platform == "win32" else text


def _path_needles(paths: Sequence[Path | str]) -> tuple[str, ...]:
    """Normalised spellings of the run's paths, for matching command lines."""
    found: set[str] = set()
    for item in paths:
        text = str(item)
        variants = {text, os.path.abspath(text), os.path.realpath(text)}
        for variant in list(variants):
            variants |= _extra_variants(variant)
        for variant in variants:
            folded = _fold(variant).rstrip("\\/")
            if len(folded) >= 4:  # never match "c:" or "/"
                found.add(folded)
    return tuple(sorted(found))


_PATH_END = frozenset("\\/\"' \t;,)")


def _names_path(text: str, needles: tuple[str, ...]) -> bool:
    """True when ``text`` contains one of the paths as a whole path prefix."""
    hay = _fold(text)
    for needle in needles:
        start = 0
        while True:
            at = hay.find(needle, start)
            if at < 0:
                break
            end = at + len(needle)
            if end >= len(hay) or hay[end] in _PATH_END:
                return True
            start = at + 1
    return False


def take_escapes() -> list[str]:
    """Return and clear the containment failures recorded since the last call."""
    taken = list(_ESCAPES)
    _ESCAPES.clear()
    return taken


def escapes_pending() -> list[str]:
    """Return a copy of the containment failures recorded so far, without clearing them."""
    return list(_ESCAPES)


@contextmanager
def exclusive_run(env: Mapping[str, str]) -> Iterator[dict[str, str]]:
    """Hold the machine-wide run lock (Windows) and yield the environment for the command.

    The yielded environment is a copy of `env` that carries `RR_RUN_LOCK_HELD`. An
    engine started inside the run sees the marker and does not wait for the lock its own
    parent holds (it would otherwise wait until the parent's timeout). Elsewhere, and when
    the marker is already present, nothing is locked.
    """
    run_env = dict(env)
    if sys.platform != "win32" or run_env.get(RUN_LOCK_ENV):
        yield run_env
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.CreateMutexW(None, False, _RUN_LOCK_NAME)
    if not handle:
        raise ContainError(f"cannot create the run lock: error {ctypes.get_last_error()}")
    try:
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            # WAIT_OBJECT_0, or WAIT_ABANDONED (the holder died; the lock is ours now).
            if k32.WaitForSingleObject(handle, 250) in (0x00000000, 0x00000080):
                break
            if time.monotonic() >= deadline:
                raise ContainError(
                    f"another contained run held the run lock for {LOCK_WAIT_SECONDS:.0f}s; "
                    "the command was not started")
        try:
            run_env[RUN_LOCK_ENV] = "1"
            yield run_env
        finally:
            k32.ReleaseMutex(handle)
    finally:
        k32.CloseHandle(handle)


_exclusive_run = exclusive_run  # the old name stays


def run_contained(
    cmd: Sequence[str] | str,
    cwd: Path | str,
    env: Mapping[str, str],
    timeout: float | None = None,
    stdin_bytes: bytes | None = None,
    command_string: bool = False,
    attribution_paths: Sequence[Path | str] = (),
) -> subprocess.CompletedProcess | None:
    """Run `cmd` and kill everything it started before returning (see `_run_contained`).

    On Windows only one contained run per machine and session is in progress at a time;
    the wait is outside `timeout`. Raises :class:ContainError when the wait runs out.
    """
    with _exclusive_run(env) as run_env:
        return _run_contained(
            cmd, cwd, run_env, timeout, stdin_bytes, command_string, attribution_paths)


def _kill_noting(container) -> None:
    """Kill the container and record whether its job was confirmed empty (an exception of the kill counts as
    not confirmed). A POSIX container ends in a namespace or a process group and has no job to confirm."""
    prior = bool(getattr(_tree_state, "prior", True))
    _tree_state.seen = True
    _tree_state.all_drained = False  # stays False when the kill raises
    container.kill()
    _tree_state.all_drained = prior and bool(getattr(container, "drained", True))


def _run_contained(
    cmd: Sequence[str] | str,
    cwd: Path | str,
    env: Mapping[str, str],
    timeout: float | None = None,
    stdin_bytes: bytes | None = None,
    command_string: bool = False,
    attribution_paths: Sequence[Path | str] = (),
) -> subprocess.CompletedProcess | None:
    """Run ``cmd`` and kill everything it started before returning.

    Returns ``None`` on a timeout once the target command was confirmed started (on Windows the
    process was created; on Linux the launcher reported ``exec``); a timeout before that raises
    :class:`ContainError`, so ``None`` always means the command ran and was stopped. Otherwise
    it returns a ``ContainedProcess`` whose output is decoded as UTF-8 with ``errors="replace"``
    and whose ``returncode`` on Linux is the wait status from the launcher's terminal report.
    Raises :class:`ContainError` when the container cannot be set up (the command is then not
    left running) or when the launcher gave no terminal report.

    ``stdin_bytes`` is written to a temporary file that becomes the child's stdin;
    ``None`` keeps stdin closed (DEVNULL). A ``str`` command is accepted only with
    ``command_string=True`` and only on Windows, where it goes to ``Popen``
    unchanged (``shell=False``).

    ``attribution_paths`` are extra paths (besides ``cwd``) that tie a process started
    through a system service to this run when its command line names one of them.
    """
    if isinstance(cmd, str):
        if not command_string:
            raise TypeError("a str command needs command_string=True")
        if sys.platform != "win32":
            raise TypeError("command_string=True is supported on Windows only")
        popen_cmd: object = cmd
    else:
        popen_cmd = list(cmd)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, \
            tempfile.TemporaryFile() as stdin_file:
        stdin = subprocess.DEVNULL
        if stdin_bytes is not None:
            stdin_file.write(stdin_bytes)
            stdin_file.flush()
            stdin_file.seek(0)
            stdin = stdin_file
        watch = _start_watch([cwd, *attribution_paths])
        container = None
        try:
            _begin_launch()
            live_list.process_launching()
            container = _start(popen_cmd, str(cwd), dict(env), out, err, stdin)
            if sys.platform != "win32":
                live_list.record_process(container.proc.pid, pgid=container.proc.pid, session=container.proc.pid)
            live_list.process_launched()
        except BaseException as exc:
            watch.abandon()
            if container is not None:
                _kill_noting(container)
                container.escape_messages()  # closes the report descriptor
            else:
                _note_tree(False)  # the start failed half way: no job was confirmed empty
            if isinstance(exc, live_list.LiveListError):
                raise ContainError(f"the run cannot be recorded in the live list: {exc}") from exc
            raise
        timed_out = False
        try:
            try:
                watch.bind(container)  # covered by the teardown below: an interrupt here still kills the tree
                container.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        except BaseException:
            watch.abandon()  # stop the poll thread; the container is killed below
            _kill_noting(container)
            container.escape_messages()  # closes the report descriptor
            raise
        finally:
            _kill_noting(container)
        escaped, unattributed = watch.finish(container)
        escaped = escaped + container.escape_messages()
        if escaped:
            message = "a process escaped the container: " + "; ".join(escaped)
            _record_escape(message)
            if unattributed:
                message += "; " + "; ".join(unattributed)
            raise ContainError(message)
        if unattributed:
            # Nothing was killed and nothing is recorded: the process may belong to the user.
            raise ContainError("; ".join(unattributed))
        if timed_out:
            if not getattr(container, "target_exec", True):
                # The launcher never confirmed that the command started (a setup that hung, a
                # launcher killed before the exec). A timeout is a launch only once it did.
                raise ContainError(
                    f"timed out after {timeout:g}s before the target command was confirmed "
                    "started; the run is refused")
            return None
        if getattr(container, "report_missing", False):
            # The launcher never gave a terminal report holding the command's wait status: it
            # was stopped, killed or failed to start (a signal to the launcher or to the
            # ``bwrap`` monitor, an unshare that failed at run time). Its own exit status is not
            # the command's, so the run is refused instead of answered.
            raise ContainError(
                "the PID namespace init gave no report (exit status "
                f"{container.proc.returncode}); the run is refused")
        status = getattr(container, "status", None)
        out.seek(0)
        err.seek(0)
        return ContainedProcess(
            popen_cmd if isinstance(popen_cmd, list) else [popen_cmd],
            container.proc.returncode if status is None else status,
            out.read().decode("utf-8", errors="replace"),
            err.read().decode("utf-8", errors="replace"),
            target_exec=getattr(container, "target_exec", True),
        )


# The bwrap arguments that put the gate command in a new PID, IPC, network and cgroup
# namespace, so no descendant can outlive the namespace init and no host service socket
# under /run is reachable (Requirement 12). The command's working folder is the one it needs.
_BWRAP_NAMESPACE = (
    "--dev-bind", "/", "/", "--unshare-pid", "--unshare-ipc", "--unshare-net",
    "--unshare-cgroup-try", "--die-with-parent", "--proc", "/proc", "--tmpfs", "/run",
)
_HIDDEN_SOCKET_ENV = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK")
_pidns_probe: bool | None = None


def _namespace_args() -> list[str]:
    """The namespace arguments, with ``--tmpfs /var/run`` only when it is a real directory.

    On most systems ``/var/run`` is a symlink to ``/run``; the fresh tmpfs on ``/run`` already
    hides it, and bwrap cannot mount a tmpfs on the symlink. Where ``/var/run`` is a real
    directory the tmpfs is added so its sockets are hidden too.
    """
    args = list(_BWRAP_NAMESPACE)
    try:
        if os.path.isdir("/var/run") and not os.path.islink("/var/run"):
            args += ["--tmpfs", "/var/run"]
    except OSError:
        pass
    return args


def _pidns_argv(cmd, cwd) -> list[str]:
    """The ``bwrap`` PID-namespace argument list wrapping ``cmd`` (Requirement 12.1)."""
    return ["bwrap", *_namespace_args(), "--chdir", str(cwd), "--", *list(cmd)]


def _pidns_available() -> bool:
    """True when ``bwrap`` can create the PID namespace here. Probed once and cached."""
    global _pidns_probe
    if _pidns_probe is None:
        try:
            done = subprocess.run(
                ["bwrap", *_namespace_args(), "--chdir", "/", "--", sys.executable, "-c", ""],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=30, check=False)
            _pidns_probe = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _pidns_probe = False
    return _pidns_probe


def _reset_pidns_probe() -> None:
    """Forget the cached probe results (tests only)."""
    global _pidns_probe, _init_probe
    _pidns_probe = None
    _init_probe = None


# The second way to a PID namespace, for an engine that runs inside an outer sandbox whose
# seccomp filter denies what ``bwrap`` needs (AC-49 of .kiro/specs/containment). ``pidns_init.py`` starts the
# command as process 2 of a namespace made with ``unshare(CLONE_NEWUSER | CLONE_NEWPID)``,
# the one namespace call that filter allows.
_PIDNS_INIT = Path(__file__).with_name("pidns_init.py")
_init_probe: bool | None = None
_PROBE_COMMAND = (
    "import ctypes, os, sys\n"
    "libc = ctypes.CDLL(None, use_errno=True)\n"
    "caps = [l for l in open('/proc/self/status') if l.startswith('CapEff')][0].split()[1]\n"
    "both = libc.unshare(0x30000000)\n"
    "user = libc.unshare(0x10000000)\n"
    "ok = (os.getpid() == 2 and os.getppid() == 1 and int(caps, 16) == 0\n"
    "      and both == -1 and user == -1)\n"
    "sys.exit(0 if ok else 3)\n"
)


def _read_proc(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _outer_sandbox_problems() -> list[str]:
    """Why this engine is not inside an outer sandbox that already isolates network and IPC.

    ``pidns_init.py`` gives the command a PID namespace and nothing else, so these facts must
    hold already: ``no_new_privs``, a seccomp filter (the one that denies the rest of the
    namespace calls to the engine) and a network namespace with no interface but loopback.
    """
    problems: list[str] = []
    try:
        status = dict(
            line.split(":", 1) for line in _read_proc("/proc/self/status").splitlines() if ":" in line)
        if status.get("NoNewPrivs", "").strip() != "1":
            problems.append("NoNewPrivs is not 1")
        if status.get("Seccomp", "").strip() != "2":
            problems.append("no seccomp filter")
    except OSError as exc:
        problems.append(f"/proc/self/status unreadable: {exc}")
    try:
        names = [line.split(":", 1)[0].strip()
                 for line in _read_proc("/proc/net/dev").splitlines()[2:] if ":" in line]
        if names != ["lo"]:
            problems.append("a network interface other than lo exists")
    except OSError as exc:
        problems.append(f"/proc/net/dev unreadable: {exc}")
    return problems

def _exec_report_argv(report_fd: int, cmd) -> list[str]:
    """``cmd`` behind the launcher that reports on ``report_fd`` whether ``cmd`` was exec'd."""
    return [sys.executable, "-I", "-B", str(_PIDNS_INIT), "--exec-report", str(report_fd), "--", *list(cmd)]


def _init_argv(report_fd: int, cmd) -> list[str]:
    return [sys.executable, "-I", "-B", str(_PIDNS_INIT), str(report_fd), "--", *list(cmd)]


def _init_available() -> bool:
    """True when the outer sandbox facts hold and ``pidns_init.py`` makes a namespace here."""
    global _init_probe
    if _init_probe is None:
        _init_probe = False
        if sys.platform.startswith("linux") and not _outer_sandbox_problems():
            try:
                read, write = os.pipe()
                try:
                    done = subprocess.run(
                        _init_argv(write, [sys.executable, "-c", _PROBE_COMMAND]),
                        pass_fds=(write,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=30, check=False)
                finally:
                    os.close(write)
                    os.close(read)
                _init_probe = done.returncode == 0
            except (OSError, subprocess.SubprocessError):
                _init_probe = False
    return _init_probe


def containment_mode() -> str | None:
    """``"bwrap"``, ``"pidns-init"`` or ``None`` (the run is refused). ``bwrap`` is preferred."""
    if _pidns_available():
        return "bwrap"
    return "pidns-init" if _init_available() else None

class _PosixContainer:
    def __init__(self, proc: subprocess.Popen, report_fd: int | None = None,
                 init_report: bool = True) -> None:
        self.proc = proc
        self.report_fd = report_fd
        self.init_report = init_report  # False: ``bwrap`` mode, the report comes from the monitor
        self.report_missing = False
        self.status: int | None = None  # the command's wait status from the terminal frame
        self.target_exec = report_fd is None  # no report channel: nothing to say, as on Windows

    def escape_messages(self) -> list[str]:
        """Read the report of the launcher; return the escape it reported, if any.

        The report is parsed by ``pidns_init.parse_report``: a start frame, then a terminal frame
        that holds the command's wait status. ``target_exec`` is True only for a valid ``exec``
        start frame; ``report_missing`` is True without a valid terminal frame; ``status`` is the
        command's return code from the terminal frame (``-N`` for a signal).
        """
        fd, self.report_fd = self.report_fd, None
        if fd is None:
            return []
        data = b""
        try:
            os.set_blocking(fd, False)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and len(data) <= pidns_init.REPORT_LIMIT:
                try:
                    chunk = os.read(fd, 256)
                except BlockingIOError:
                    time.sleep(0.01)
                    continue
                if not chunk:
                    break
                data += chunk
        except OSError:
            pass
        finally:
            os.close(fd)
        executed, terminal = pidns_init.parse_report(data, monitor=not self.init_report)
        self.target_exec = executed
        self.report_missing = terminal is None
        if terminal is None:
            return []
        word, kind, number = terminal
        self.status = -number if kind == "signal" else number
        if word != "escape":
            return []
        return [
            "a process was still alive in the PID namespace when the command ended (it was "
            "re-parented to the namespace init, or its parent exited); the namespace ended "
            "and killed it"
        ]

    def kill(self) -> None:
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.proc.wait()


def _start_posix(cmd, cwd, env, out, err, stdin) -> _PosixContainer:
    mode = containment_mode()
    if mode is None:
        raise ContainError("pid namespace unavailable")
    guarded = {k: v for k, v in env.items() if k not in _HIDDEN_SOCKET_ENV}
    report_read, report_write = os.pipe()
    if mode == "bwrap":
        cmd = _exec_report_argv(report_write, cmd)  # the exec status comes back on the pipe
        namespaced = _pidns_argv(cmd, cwd)
    else:
        namespaced = _init_argv(report_write, cmd)
    # live_list.launch adds the run marker and, with a delegated cgroup, the stop-exec
    # wrapper around the whole bwrap command, so the namespace starts inside the run cgroup.
    try:
        launched, run_env, cgroup = live_list.launch(namespaced, guarded)
        proc = subprocess.Popen(
            launched, cwd=cwd, env=run_env, shell=False, stdin=stdin,
            stdout=out, stderr=err, start_new_session=True,
            pass_fds=(report_write,),
        )
    except BaseException:
        if report_read is not None:
            os.close(report_read)
        raise
    finally:
        if report_write is not None:
            os.close(report_write)
    if cgroup is not None:
        try:
            live_list.join_cgroup(proc.pid, cgroup)
        except live_list.LiveListError:
            proc.wait()  # join_cgroup killed it
            if report_read is not None:
                os.close(report_read)
            raise
    return _PosixContainer(proc, report_read, init_report=mode != "bwrap")


# ---------------------------------------------------------------- Linux watch

_PR_SET_CHILD_SUBREAPER = 36


def _become_subreaper() -> None:
    import ctypes

    try:
        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        err = ctypes.get_errno()
    except (OSError, AttributeError) as exc:
        raise ContainError(f"cannot become a child subreaper: {exc}") from exc
    if rc != 0:
        raise ContainError(f"prctl(PR_SET_CHILD_SUBREAPER) failed: errno {err}")


def _read_stat(pid: int) -> tuple[str, int, int, int, int] | None:
    """Return (state, parent, process group, session, start time) from /proc, or None."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            rest = fh.read().rsplit(")", 1)[-1].split()
        return rest[0], int(rest[1]), int(rest[2]), int(rest[3]), int(rest[19])
    except (OSError, IndexError, ValueError):
        return None


def _proc_table() -> dict[int, tuple[int, int, str]]:
    """Map pid to (parent pid, start time, state) for every process in /proc."""
    table: dict[int, tuple[int, int, str]] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return table
    for name in names:
        if not name.isdigit():
            continue
        info = _read_stat(int(name))
        if info is not None:
            table[int(name)] = (info[1], info[4], info[0])
    return table


def _children_of_self() -> dict[int, int]:
    """Map pid to start time for every process whose parent is this process."""
    me = os.getpid()
    return {pid: start for pid, (ppid, start, _state) in _proc_table().items() if ppid == me}


def _stat_fields(pid: int) -> tuple[int, int] | None:
    """Return (process group, session) of pid from /proc, or None."""
    info = _read_stat(pid)
    return None if info is None else (info[2], info[3])


def _kill_if_same(pid: int, start: int) -> None:
    """SIGKILL pid only while it is still the process that started at the given time.

    A pidfd, when the kernel has one, pins the process between the check and the
    signal, so a recycled pid cannot be hit. Without it the window is a few
    microseconds wide.
    """
    fd: int | None = None
    try:
        fd = os.pidfd_open(pid)
    except (AttributeError, OSError):
        fd = None
    try:
        info = _read_stat(pid)
        if info is None or info[4] != start:
            return
        try:
            send = getattr(signal, "pidfd_send_signal", None)
            if fd is not None and send is not None:
                send(fd, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    finally:
        if fd is not None:
            os.close(fd)


_DEAD_STATES = ("Z", "X")


class _PosixWatch:
    """Find, kill and reap every descendant of the command.

    While the command runs a poll thread records each descendant as (pid, start
    time): a process whose parent is the command or an already recorded descendant.
    The start time makes the record immune to pid reuse. After the group kill, each
    recorded process that is still alive with the same start time is killed and reaped,
    whatever session, working directory or command line it has by then. These are
    proven descendants.

    The poll also writes to the live entry each child the engine adopted during the
    run that is in a session other than the engine's (the command's session is new,
    so no run process can be in the engine's), and everything below it. A run
    process that double-forked, so that the engine adopted it, is then known to
    ``containment recover`` even when the engine dies before it can judge it.

    A process that was never recorded is touched only when it is a child the engine
    adopted during the run (new since the run began) and it is attributed to the run:
    same process group or session as the command, or a working directory or command
    line that names the run's paths. Any other process is left alone.
    """

    POLL_SECONDS = 0.005

    def __init__(self, paths: Sequence[Path | str] = ()) -> None:
        _become_subreaper()
        self.needles = _path_needles(paths)
        self.root: int | None = None
        self.before = set(_children_of_self().items())
        self.session = os.getsid(0)
        self._lock = threading.Lock()
        self.recorded: set[tuple[int, int]] = set()
        # Adopted children in another session, and their descendants: written to the
        # live entry for recovery, judged as unknowns (never killed) by finish.
        self.adopted: set[tuple[int, int]] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def bind(self, container) -> None:
        self.root = container.proc.pid
        info = _read_stat(self.root)
        if info is not None:
            with self._lock:
                self.recorded.add((self.root, info[4]))
        self._thread = threading.Thread(target=self._poll, daemon=True)
        self._thread.start()

    def abandon(self) -> None:
        """The command never started; nothing to watch."""
        self._stop.set()

    def _poll(self) -> None:
        while not self._stop.wait(self.POLL_SECONDS):
            try:
                self._scan()
            except Exception:  # noqa: BLE001 - a failed scan must not end the watch
                pass

    def _scan(self) -> dict[int, tuple[int, int, str]]:
        """Record every process whose parent is a recorded or adopted process; return the table."""
        table = _proc_table()
        me = os.getpid()
        with self._lock:
            grew = True
            while grew:
                grew = False
                for pid, (ppid, start, _state) in table.items():
                    key = (pid, start)
                    if pid == me or key in self.recorded or key in self.adopted or ppid not in table:
                        continue
                    parent = (ppid, table[ppid][1])
                    if parent in self.recorded:
                        live_list.record_process(pid, start)
                        self.recorded.add(key)
                        grew = True
                    elif parent in self.adopted or (ppid == me and self._adopted(pid, start)):
                        live_list.record_process(pid, start)
                        self.adopted.add(key)
                        grew = True
        return table

    def _adopted(self, pid: int, start: int) -> bool:
        """A child of the engine, new since the run began, in a session other than the engine's."""
        fields = _stat_fields(pid)
        return (pid, start) not in self.before and fields is not None and fields[1] != self.session

    def _attributed(self, pid: int) -> bool:
        fields = _stat_fields(pid)
        if fields is not None and self.root is not None and self.root in fields:
            return True
        try:
            if _names_path(os.readlink(f"/proc/{pid}/cwd"), self.needles):
                return True
        except OSError:
            pass
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                line = fh.read().replace(bytes([0]), b" ").decode("utf-8", errors="replace")
        except OSError:
            return False
        return _names_path(line, self.needles)

    def finish(self, container) -> tuple[list[str], list[str]]:
        """Kill and reap every descendant; return (escaped, unattributed) messages."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        deadline = time.monotonic() + JOB_KILL_WAIT_SECONDS
        me = os.getpid()
        claimed: dict[int, int] = {}
        pending: dict[int, int] = {}
        unknown: dict[int, int] = {}
        my_session = os.getsid(0)
        while True:
            table = self._scan()
            with self._lock:
                recorded = set(self.recorded)
            targets: dict[int, tuple[int, int, str]] = {}
            unknown = {}
            for pid, (ppid, start, state) in table.items():
                if pid == me or pid == container.proc.pid:
                    continue
                member = (pid, start) in recorded or claimed.get(pid) == start
                if not member and ppid == me and (pid, start) not in self.before:
                    member = self._attributed(pid)
                    if member:
                        claimed[pid] = start
                    elif state not in _DEAD_STATES:
                        # A live child of the engine, new since the run began, never recorded,
                        # not attributed and in a session other than the engine's. The PID
                        # namespace re-parents every descendant to its own init, so the engine
                        # cannot adopt one; if it ever sees this, the run proves nothing and
                        # the caller raises ContainError ("adopted child on a namespace run").
                        fields = _stat_fields(pid)
                        if fields is not None and fields[1] != my_session:
                            unknown[pid] = start
                if member:
                    targets[pid] = (ppid, start, state)
            for pid, (ppid, start, state) in targets.items():
                if state not in _DEAD_STATES:
                    _kill_if_same(pid, start)
                if ppid == me:
                    try:
                        os.waitpid(pid, os.WNOHANG)
                    except ChildProcessError:
                        pass
            # A zombie that is not our child is for its parent to reap; it is dead.
            pending = {
                pid: start for pid, (ppid, start, state) in targets.items()
                if state not in _DEAD_STATES or ppid == me
            }
            if not pending:
                return [], self._unknown_messages(unknown)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        return [
            f"process {pid} descended from the command and could not be killed"
            for pid in sorted(pending)
        ], self._unknown_messages(unknown)

    @staticmethod
    def _unknown_messages(unknown: dict[int, int]) -> list[str]:
        return [
            f"process {pid} (parent {os.getpid()}) was adopted by the engine during a "
            "namespace run, which the PID namespace makes impossible: adopted child on a "
            "namespace run; it was left running and untouched, so the run proves nothing"
            for pid in sorted(unknown)
        ]

# ---------------------------------------------------------------- Windows

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
    _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS = 1
    _CREATE_SUSPENDED = 0x00000004
    _CREATE_NO_WINDOW = 0x08000000

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _BasicAccounting(ctypes.Structure):
        _fields_ = [
            ("TotalUserTime", ctypes.c_int64),
            ("TotalKernelTime", ctypes.c_int64),
            ("ThisPeriodTotalUserTime", ctypes.c_int64),
            ("ThisPeriodTotalKernelTime", ctypes.c_int64),
            ("TotalPageFaultCount", wintypes.DWORD),
            ("TotalProcesses", wintypes.DWORD),
            ("ActiveProcesses", wintypes.DWORD),
            ("TotalTerminatedProcesses", wintypes.DWORD),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL("ntdll")
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    _k32.QueryInformationJobObject.restype = wintypes.BOOL
    _k32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.TerminateJobObject.restype = wintypes.BOOL
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.CloseHandle.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _ntdll.NtResumeProcess.restype = ctypes.c_long
    _ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", wintypes.DWORD),
            ("lpSecurityDescriptor", wintypes.LPVOID),
            ("bInheritHandle", wintypes.BOOL),
        ]

    _sddl = ctypes.WinDLL("advapi32", use_last_error=True)
    _sddl.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _sddl.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.ULONG)]
    # A protected DACL whose only ACE denies everything to OWNER RIGHTS: nobody, the
    # owner included (whose implicit READ_CONTROL and WRITE_DAC the ACE removes), can
    # open the job by name. Only the creating handle has access, so no run process can
    # hold the job open and outlive the runner through KILL_ON_JOB_CLOSE.
    _JOB_SDDL = "D:P(D;;GA;;;OW)"

    class _WindowsContainer:
        def __init__(self, proc: subprocess.Popen, job) -> None:
            self.proc = proc
            self.job = job
            self.drained = False  # True once the job had no active process

        def escape_messages(self) -> list[str]:
            return []  # the Job Object has no namespace init to report

        def _active(self) -> int:
            info = _BasicAccounting()
            ok = _k32.QueryInformationJobObject(
                self.job, _JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION_CLASS,
                ctypes.byref(info), ctypes.sizeof(info), None)
            return int(info.ActiveProcesses) if ok else -1  # a failed query is not "no process" (-1: unknown)

        def kill(self) -> None:
            job = self.job
            if job is None:
                return
            deadline = time.monotonic() + JOB_KILL_WAIT_SECONDS
            try:
                _k32.TerminateJobObject(job, 1)
                while self._active() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.drained = self._active() == 0
            finally:
                self.job = None
                _k32.CloseHandle(job)  # KILL_ON_JOB_CLOSE is the backstop
            try:
                self.proc.wait(max(0.0, deadline - time.monotonic()))  # inside the drain deadline, never unbounded
            except subprocess.TimeoutExpired:
                self.drained = False  # a process that cannot be seen to exit is not a confirmed empty tree
    def _start_windows(cmd, cwd, env, out, err, stdin) -> _WindowsContainer:
        job_name = "Local\\RedRabbit-" + uuid.uuid4().hex
        descriptor = wintypes.LPVOID()
        if not _sddl.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            _JOB_SDDL, 1, ctypes.byref(descriptor), None  # SDDL_REVISION_1
        ):
            raise ContainError(f"cannot build the job security descriptor: {ctypes.get_last_error()}")
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            job = _k32.CreateJobObjectW(ctypes.byref(attributes), job_name)
            error = ctypes.get_last_error()
        finally:
            _k32.LocalFree(descriptor)
        if not job:
            raise ContainError(f"CreateJobObject failed: {error}")
        try:
            limits = _ExtendedLimit()
            # Kill on close only. BREAKAWAY_OK and SILENT_BREAKAWAY_OK stay unset.
            limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _k32.SetInformationJobObject(
                job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(limits), ctypes.sizeof(limits),
            ):
                raise ContainError(f"SetInformationJobObject failed: {ctypes.get_last_error()}")
            proc = subprocess.Popen(
                cmd, cwd=cwd, env=env, shell=False, stdin=stdin,
                stdout=out, stderr=err, creationflags=_CREATE_SUSPENDED | _CREATE_NO_WINDOW,
            )
        except BaseException:
            _k32.CloseHandle(job)
            raise
        try:
            handle = wintypes.HANDLE(int(proc._handle))  # noqa: SLF001 - no public accessor
            if not _k32.AssignProcessToJobObject(job, handle):
                raise ContainError(f"AssignProcessToJobObject failed: {ctypes.get_last_error()}")
            live_list.record_process(proc.pid, job=job_name)
            status = _ntdll.NtResumeProcess(handle)
            if status != 0:
                raise ContainError(f"NtResumeProcess failed: {status:#x}")
        except BaseException as exc:
            _k32.TerminateJobObject(job, 1)
            _k32.CloseHandle(job)
            proc.kill()
            proc.wait()
            if isinstance(exc, live_list.LiveListError):
                raise ContainError(f"the run cannot be recorded in the live list: {exc}") from exc
            raise
        return _WindowsContainer(proc, job)


    # ------------------------------------------------------------ process snapshot

    _TH32CS_SNAPPROCESS = 0x00000002
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _TOKEN_QUERY = 0x0008
    _TOKEN_USER_CLASS = 1
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.Process32FirstW.restype = wintypes.BOOL
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.Process32NextW.restype = wintypes.BOOL
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.GetCurrentProcess.argtypes = []
    _k32.GetProcessTimes.restype = wintypes.BOOL
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
    _k32.TerminateProcess.restype = wintypes.BOOL
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.LocalFree.restype = wintypes.HANDLE
    _k32.LocalFree.argtypes = [wintypes.HANDLE]
    _adv.OpenProcessToken.restype = wintypes.BOOL
    _adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _adv.GetTokenInformation.restype = wintypes.BOOL
    _adv.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _adv.ConvertSidToStringSidW.restype = wintypes.BOOL
    _adv.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]

    # Parents that start a process outside the job: the WMI provider host and the
    # task host. The service host that runs the Schedule service is matched by pid
    # (see _schedule_service_pid), so other service hosts do not count.
    _LAUNCHER_PARENTS = frozenset({"wmiprvse.exe", "taskhostw.exe", "taskeng.exe"})
    # Windows starts these from the Task Scheduler service on its own (housekeeping).
    _HOUSEKEEPING_IMAGES = frozenset({"taskhostw.exe", "backgroundtaskhost.exe"})

    class _ServiceStatusProcess(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in (
            "dwServiceType", "dwCurrentState", "dwControlsAccepted", "dwWin32ExitCode",
            "dwServiceSpecificExitCode", "dwCheckPoint", "dwWaitHint", "dwProcessId",
            "dwServiceFlags")]

    _adv.OpenSCManagerW.restype = wintypes.HANDLE
    _adv.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _adv.OpenServiceW.restype = wintypes.HANDLE
    _adv.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    _adv.QueryServiceStatusEx.restype = wintypes.BOOL
    _adv.QueryServiceStatusEx.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD)]
    _adv.CloseServiceHandle.restype = wintypes.BOOL
    _adv.CloseServiceHandle.argtypes = [wintypes.HANDLE]

    def _schedule_service_pid() -> int | None:
        """Return the pid of the service host running the Task Scheduler, if readable."""
        manager = _adv.OpenSCManagerW(None, None, 0x0001)  # SC_MANAGER_CONNECT
        if not manager:
            return None
        try:
            service = _adv.OpenServiceW(manager, "Schedule", 0x0004)  # SERVICE_QUERY_STATUS
            if not service:
                return None
            try:
                status = _ServiceStatusProcess()
                needed = wintypes.DWORD(0)
                if not _adv.QueryServiceStatusEx(
                    service, 0, ctypes.byref(status), ctypes.sizeof(status), ctypes.byref(needed)
                ):
                    return None
                return int(status.dwProcessId) or None
            finally:
                _adv.CloseServiceHandle(service)
        finally:
            _adv.CloseServiceHandle(manager)

    def _process_sid(handle) -> str | None:
        token = wintypes.HANDLE()
        if not _adv.OpenProcessToken(handle, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            size = wintypes.DWORD(0)
            _adv.GetTokenInformation(token, _TOKEN_USER_CLASS, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buf = ctypes.create_string_buffer(size.value)
            if not _adv.GetTokenInformation(
                token, _TOKEN_USER_CLASS, buf, size, ctypes.byref(size)
            ):
                return None
            sid_ptr = ctypes.c_void_p.from_buffer(buf).value
            text = wintypes.LPWSTR()
            if not _adv.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text)):
                return None
            try:
                return text.value
            finally:
                _k32.LocalFree(ctypes.cast(text, wintypes.HANDLE))
        finally:
            _k32.CloseHandle(token)

    def _creation_time(handle) -> int | None:
        created, exited, kernel, user = (ctypes.c_uint64() for _ in range(4))
        ok = _k32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel), ctypes.byref(user))
        return int(created.value) if ok else None

    _k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]

    def _image_path(pid: int) -> str | None:
        """The full image path of a process (``QueryFullProcessImageNameW``), or None."""
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if not _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return None
            return buf.value or None
        finally:
            _k32.CloseHandle(handle)

    def _is_housekeeping_image(name: str, image_path: str | None, system_root: str | None) -> bool:
        """True for ``taskhostw.exe`` or ``backgroundTaskHost.exe`` run from %SystemRoot%\\System32.

        The path is the real one from ``QueryFullProcessImageNameW`` and is compared
        case-insensitively; a path that cannot be read, or the same name in any other
        folder, is not housekeeping.
        """
        if name.lower() not in _HOUSEKEEPING_IMAGES or not image_path or not system_root:
            return False
        folder, _, leaf = os.path.normpath(image_path).replace("/", "\\").rpartition("\\")
        wanted = os.path.normpath(os.path.join(system_root, "System32")).replace("/", "\\")
        return leaf.lower() == name.lower() and folder.lower() == wanted.lower()

    def _process_alive(pid: int, created: int) -> bool:
        """True while ``pid`` is still the process created at ``created`` (no pid reuse).

        When the process cannot be opened for a reason other than "no such process", it is
        taken to be alive, so the answer errs towards reporting it.
        """
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | 0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such pid
        try:
            if _creation_time(handle) != created:
                return False
            return _k32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            _k32.CloseHandle(handle)

    def _snapshot() -> dict[tuple[int, int], tuple[int, str, str | None]]:
        """Map ``(pid, creation time)`` to ``(parent pid, exe name, owner SID)``."""
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == _INVALID_HANDLE:
            raise ContainError(f"CreateToolhelp32Snapshot failed: {ctypes.get_last_error()}")
        found: dict[tuple[int, int], tuple[int, str, str | None]] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = int(entry.th32ProcessID)
                handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
                if handle:
                    try:
                        created = _creation_time(handle)
                        sid = _process_sid(handle)
                    finally:
                        _k32.CloseHandle(handle)
                    if created is not None:
                        found[(pid, created)] = (
                            int(entry.th32ParentProcessID), entry.szExeFile.lower(), sid)
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        return found

    def _own_sid() -> str:
        sid = _process_sid(_k32.GetCurrentProcess())
        if not sid:
            raise ContainError("cannot read the current user's SID")
        return sid

    def _terminate(pid: int, created: int) -> None:
        """Kill ``pid`` only if it is still the process created at ``created`` (no pid reuse)."""
        access = _PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION | 0x00100000  # SYNCHRONIZE
        handle = _k32.OpenProcess(access, False, pid)
        if not handle:
            return
        try:
            if _creation_time(handle) != created:
                return
            _k32.TerminateProcess(handle, 1)
            _k32.WaitForSingleObject(handle, int(JOB_KILL_WAIT_SECONDS * 1000))
        finally:
            _k32.CloseHandle(handle)

    _PROCESS_COMMAND_LINE_INFORMATION = 60
    _JOB_OBJECT_PID_LIST_CLASS = 3
    # STATUS_INFO_LENGTH_MISMATCH, STATUS_BUFFER_TOO_SMALL, STATUS_BUFFER_OVERFLOW
    _STATUS_RETRY = frozenset({0xC0000004, 0xC0000023, 0x80000005})

    class _UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", ctypes.c_ushort),
            ("MaximumLength", ctypes.c_ushort),
            ("Buffer", ctypes.c_void_p),
        ]

    class _PidList(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * 512),
        ]

    _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG)]
    _k32.GetShortPathNameW.restype = wintypes.DWORD
    _k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]

    def _extra_variants(text: str) -> set[str]:  # noqa: F811 - Windows override
        """The 8.3 short spelling of an existing path, which a command line may use."""
        buf = ctypes.create_unicode_buffer(32768)
        size = _k32.GetShortPathNameW(text, buf, 32768)
        return {buf.value} if 0 < size < 32768 else set()

    def _command_line(pid: int) -> str | None:
        """Read a process's command line with NtQueryInformationProcess.

        Uses ``ProcessCommandLineInformation`` (class 60, Windows 8.1 and later),
        which needs only ``PROCESS_QUERY_LIMITED_INFORMATION``. Returns None when
        the process cannot be opened or the line cannot be read.
        """
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = 2048
            for _ in range(4):
                buf = ctypes.create_string_buffer(size)
                needed = wintypes.ULONG(0)
                status = _ntdll.NtQueryInformationProcess(
                    handle, _PROCESS_COMMAND_LINE_INFORMATION, buf, size, ctypes.byref(needed))
                status &= 0xFFFFFFFF
                if status == 0:
                    text = _UnicodeString.from_buffer(buf)
                    if not text.Buffer or not text.Length:
                        return ""
                    return ctypes.wstring_at(text.Buffer, text.Length // 2)
                if status not in _STATUS_RETRY:
                    return None
                size = max(int(needed.value), size * 2)
            return None
        finally:
            _k32.CloseHandle(handle)

    def _job_pids(job) -> list[int]:
        """Process ids currently in the job (empty when the job is closed or too large)."""
        if not job:
            return []
        info = _PidList()
        if not _k32.QueryInformationJobObject(
            job, _JOB_OBJECT_PID_LIST_CLASS, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return []
        count = min(int(info.NumberOfProcessIdsInList), 512)
        return [int(info.ProcessIdList[i]) for i in range(count)]

    def _pid_created(pid: int) -> int | None:
        """Creation time of a running process, or None when it cannot be opened."""
        handle = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return _creation_time(handle)
        finally:
            _k32.CloseHandle(handle)

    def _procs_now() -> dict[int, tuple[int, str]]:
        """Map pid to ``(parent pid, exe name)`` for every running process; opens no handles."""
        snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snap is None or snap == _INVALID_HANDLE:
            return {}
        procs: dict[int, tuple[int, str]] = {}
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                procs[int(entry.th32ProcessID)] = (
                    int(entry.th32ParentProcessID), entry.szExeFile.lower())
                ok = _k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
        return procs

    class _WindowsWatch:
        """Find processes the job cannot hold, and attribute each one to the run.

        A new process counts as an escape only when it can be attributed:

        (a) its parent chain, walked through the snapshot taken after the run,
            reaches a process that was in the job or in the run's process tree
            (recorded by a poll thread while the command runs); or
        (b) its parent is a launcher used for remote process creation (WMI provider
            host, task host, the Task Scheduler's service host) and its command
            line names the run's paths. A command line that cannot be read does
            not attribute.

        Anything else is ignored: it is never killed and never reported.
        """

        POLL_SECONDS = 0.02

        def __init__(self, paths: Sequence[Path | str] = ()) -> None:
            self.sid = _own_sid()
            schedule_pid = _schedule_service_pid()
            self.scheduler = (schedule_pid, _pid_created(schedule_pid) or 0) if schedule_pid else None
            self.needles = _path_needles(paths)
            self.before = set(_snapshot())
            self._lock = threading.Lock()
            self.seen: dict[tuple[int, int], set[str]] = {}
            # Zero denotes an unreadable birth time. Keep all links in that ambiguous case.
            self.parents: dict[tuple[int, int], set[tuple[int, int]]] = {}
            self.tree: dict[int, frozenset[int]] = {}  # all run creation times for each pid
            # Tree members not yet written to the live entry (a reader may hold it open).
            self.unrecorded: list[tuple[int, int]] = []
            self.record_error: str | None = None
            self.poll_error: str | None = None
            self.container = None
            self._note(_procs_now(), first=True)
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()

        def bind(self, container) -> None:
            """Record the command's root process once it exists."""
            created = 0
            try:
                created = _creation_time(wintypes.HANDLE(int(container.proc._handle))) or 0  # noqa: SLF001
            except (OSError, ValueError, TypeError):
                pass
            with self._lock:
                self.container = container
                pid = container.proc.pid
                self.tree[pid] = self.tree.get(pid, frozenset()) | {created}

        def _note(self, procs: dict[int, tuple[int, str]], first: bool = False) -> None:
            with self._lock:
                births = {pid: _pid_created(pid) or 0 for pid in procs}
                for pid, (ppid, name) in procs.items():
                    key = (pid, births[pid])
                    self.seen.setdefault(key, set()).add(name)
                    if first or key in self.before:
                        continue
                    if ppid not in births:
                        births[ppid] = _pid_created(ppid) or 0
                    parent = (ppid, births[ppid])
                    links = self.parents.setdefault(key, set())
                    if not key[1]:
                        links.add(parent)
                    elif not links or (ppid, 0) in links:
                        # A younger owner cannot be the parent. Leave the birth
                        # unknown so the walk can consult earlier observations.
                        if parent[1] > key[1]:
                            parent = (ppid, 0)
                        links.discard((ppid, 0))
                        links.add(parent)
                self._grow_tree(procs)

        def _grow_tree(self, procs: dict[int, tuple[int, str]]) -> None:
            """Add job members and descendants of the run's processes (lock held)."""
            me = os.getpid()
            in_job = set(_job_pids(self.container.job)) if self.container is not None else set()
            grew = True
            while grew:
                grew = False
                for pid, (ppid, _name) in procs.items():
                    if pid == me or not (ppid in self.tree or pid in in_job):
                        continue
                    created = _pid_created(pid)
                    times = self.tree.get(pid, frozenset())
                    if created is None or created in times or (pid, created) in self.before:
                        continue
                    if pid not in in_job and self._parent_reused(pid, created, ppid):
                        continue
                    self.tree[pid] = times | {created}
                    self.unrecorded.append((pid, created))
                    grew = True
            self._flush(retry=False)  # one attempt per poll, so a held entry never stalls the watch

        def _parent_reused(self, pid: int, child_created: int | None, ppid: int) -> bool:
            """True when the parent pid of the child ``(pid, child_created)`` named another process then (lock held).

            The record must be this child's own (same pid and creation time, same parent
            pid). The other process must also be no younger than the child: a parent pid
            taken over after the child's birth proves nothing. Any unreadable time attributes.
            """
            want = self.tree.get(ppid)
            if not want or 0 in want or not child_created:
                return False
            if min(want) > child_created:
                return True
            # Run owner, stranger, run owner on one PID: if the first observation
            # sees only the younger run owner, the older one could be the parent.
            # Attribute the child even though the intervening stranger may have started it.
            links = self.parents.get((pid, child_created))
            return bool(links) and all(
                parent == ppid and 0 < born <= child_created and born not in want
                for parent, born in links
            )

        def _flush(self, retry: bool) -> None:
            """Write the unrecorded tree members to the live entry; keep the rest on failure (lock held)."""
            while self.unrecorded:
                pid, created = self.unrecorded[0]
                try:
                    live_list.record_process(pid, created, retry=retry)
                except OSError as exc:
                    self.record_error = str(exc)
                    return
                self.unrecorded.pop(0)
            self.record_error = None

        def abandon(self) -> None:
            """The command never started: stop the poll thread."""
            self._stop.set()
            self._thread.join(timeout=2)

        def _poll(self) -> None:
            while not self._stop.wait(self.POLL_SECONDS):
                try:
                    self._note(_procs_now())
                except Exception as exc:  # noqa: BLE001 - reported by finish, so the run proves nothing
                    self.poll_error = f"{type(exc).__name__}: {exc}"

        def _suspects(self) -> tuple[
            dict[tuple[int, int], tuple[int, str, str | None]],
            dict[tuple[int, int], tuple[int, str, str | None, str]],
        ]:
            """Return ``(attributed, unattributed)``.

            ``attributed`` are processes that belong to the run and are killed.
            ``unattributed`` are new processes of the current user that a launcher
            started and that cannot be attributed; they are reported, never touched.
            """
            self._note(_procs_now())
            after = _snapshot()
            by_pid = {key[0]: key for key in after}
            me = os.getpid()
            with self._lock:
                tree = dict(self.tree)
                parents = {key: set(links) for key, links in self.parents.items()}
                names = {key: set(images) for key, images in self.seen.items()}
            for key, (ppid, image, _sid) in after.items():
                names.setdefault(key, set()).add(image)
                if key not in self.before and not parents.get(key):
                    parents[key] = {(ppid, 0)}

            owners: dict[int, set[int]] = {}
            for pid, times in tree.items():
                owners[pid] = set(times)
            for pid, born in names:
                owners.setdefault(pid, set()).add(born)

            def parent_keys(child):
                keys = set()
                links = parents.get(child) or parents.get((child[0], 0), ())
                for pid, born in links:
                    if born:
                        keys.add((pid, born))
                        continue
                    live_parent = by_pid.get(pid)
                    if live_parent and live_parent[1] and (not child[1] or live_parent[1] <= child[1]):
                        keys.add(live_parent)
                        continue
                    # A missing birth time leaves every observed owner old enough to
                    # be the parent possible, including one that has since exited.
                    possible = {t for t in owners.get(pid, ()) if not child[1] or t <= child[1]}
                    keys.update((pid, t) for t in possible or {0})
                return keys

            def is_launcher(key):
                images = names.get(key) or names.get((key[0], 0), set())
                return bool(images & _LAUNCHER_PARENTS) or (
                    self.scheduler is not None and key[0] == self.scheduler[0]
                    and (not key[1] or not self.scheduler[1] or key == self.scheduler))

            def ancestry(key):
                pending = [(key, parent) for parent in parent_keys(key)]
                visited = {key}
                while pending:
                    child, parent = pending.pop()
                    yield child, parent
                    if parent in visited:
                        continue
                    visited.add(parent)
                    if parent not in self.before:
                        pending.extend((parent, grandparent) for grandparent in parent_keys(parent))

            new = {
                key: info for key, info in after.items()
                if key not in self.before and info[2] == self.sid and key[0] != me
            }
            # (b) started by a remote-creation launcher and naming the run's paths.
            launched: dict[tuple[int, int], tuple[int, str, str | None]] = {}
            launcher_children = {key for key in new if key[1] not in tree.get(key[0], ())
                                 and any(is_launcher(parent) for _, parent in ancestry(key))}
            for key, info in new.items():
                if key not in launcher_children:
                    continue
                line = _command_line(key[0])
                if line is not None and _names_path(line, self.needles):
                    launched[key] = info

            def chain_attributed(key):
                for child, parent in ancestry(key):
                    if parent in launched:
                        return True
                    times = tree.get(parent[0])
                    if not times:
                        continue
                    if child[1] and 0 not in times and min(times) > child[1]:
                        continue
                    if not parent[1] or not child[1] or 0 in times or parent[1] in times:
                        return True
                return False

            flagged = dict(launched)
            for key, info in new.items():
                if key not in flagged and chain_attributed(key):
                    flagged[key] = info
            unattributed: dict[tuple[int, int], tuple[int, str, str | None, str]] = {}
            system_root = os.environ.get("SystemRoot")
            for key, info in new.items():
                if key in flagged or key not in launcher_children:
                    continue
                # Windows task host housekeeping: started directly by the Task Scheduler's
                # service host or by a launcher, image in System32. Anything it starts
                # still counts (its parent is then a launcher and it is judged as usual).
                if (
                    _is_housekeeping_image(info[1], _image_path(key[0]), system_root)
                    and all(is_launcher(parent) for parent in parent_keys(key))
                ):
                    continue
                images = {image for parent in parent_keys(key) for image in names.get(parent, ())}
                unattributed[key] = (*info, "/".join(sorted(images)) or "unknown image")
            return flagged, unattributed

        def finish(self, container) -> tuple[list[str], list[str]]:
            """Return ``(escaped, unattributed)`` messages; only ``escaped`` processes are killed."""
            try:
                suspects, unknown = self._suspects()
                if suspects or unknown:
                    time.sleep(0.5)  # let processes the job just killed finish dying
                    again, unknown_again = self._suspects()
                    suspects = {k: v for k, v in again.items() if k in suspects}
                    unknown = {k: v for k, v in unknown_again.items() if k in unknown}
            finally:
                self._stop.set()
                self._thread.join(timeout=2)
            with self._lock:
                self._flush(retry=True)
                tree = dict(self.tree)
                unrecorded = [pid for pid, _created in self.unrecorded]
                record_error, poll_error = self.record_error, self.poll_error
            drained = bool(getattr(container, "drained", False))
            system_root = os.environ.get("SystemRoot")

            def qualifies(key, info) -> bool:
                # Only a console host in System32 whose parent is a run process, and only once
                # the run's own processes are all gone. The path is read now, while it is alive.
                if info[1] != _CONHOST_NAME:
                    return False
                return _conhost_qualifies(
                    _image_path(key[0]), system_root, info[0], tree, not drained,
                    os.path.realpath)

            problems = _settle_suspects(
                suspects, qualifies, _process_alive, _terminate, time.monotonic, time.sleep)
            left = [
                f"process {pid} ({name}, parent {ppid} {parent_image}) was started by a "
                "remote-creation launcher while the command ran and cannot be attributed to the "
                "run; it was left running and untouched, so the run proves nothing"
                for (pid, _created), (ppid, name, _sid, parent_image) in sorted(unknown.items())
            ]
            if unrecorded:
                left.append(f"processes {unrecorded} of the run could not be written to the live entry "
                            f"({record_error}), so recovery after a crash could not have seen them; "
                            "the run proves nothing")
            if poll_error is not None:
                left.append(f"the process watch failed ({poll_error}); the run proves nothing")
            return problems, left


def _start_watch(paths: Sequence[Path | str] = ()):
    if sys.platform == "win32":
        return _WindowsWatch(paths)
    return _PosixWatch(paths)


def _start(cmd, cwd, env, out, err, stdin):
    if sys.platform == "win32":
        return _start_windows(cmd, cwd, env, out, err, stdin)
    return _start_posix(cmd, cwd, env, out, err, stdin)
