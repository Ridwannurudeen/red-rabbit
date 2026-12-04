"""Isolation launcher: runs a hook command inside an isolation backend.

Usage: isolate.py --backend bwrap|appcontainer -- <program> [args...]
The bwrap backend also accepts --landlock-mode opt-out, --timeout SECONDS and repeated
--credential-env NAME options before --.

Standard library only. The ``appcontainer`` branch (Windows) imports nothing from
guarddrill. The ``bwrap`` branch adds its own package root to ``sys.path`` and calls the
shared supervisor (``guarddrill.linuxiso.supervisor``), the same code that the census
launcher uses: the guest shim applies Landlock and seccomp, the guard command runs with pipes
of its own, and its output comes back as Bridge records. The current directory is the scratch
copy and is the only writable folder (with the private /tmp). The payload on standard input
reaches the hook through the standard input of the process the shim starts, the standard
output and error of the hook are replayed to this launcher's own, and the exit code of the
hook is returned unchanged. The hook arguments travel as an argument list: no shell, no eval,
and the payload never touches this launcher's command line. Launcher failures exit with 125,
never with 2 (the "held" exit code). A hook exit of 125 is still possible, so when the Engine
asks for a completion receipt (``RR_LAUNCH_RECEIPT`` and ``RR_LAUNCH_NONCE``), the launcher
writes it only after the hook's own exit status is known; the hook never sees either variable.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import time
import types
from os import environ as _environ, replace as _replace  # unaffected by a test shim of ``os``

LAUNCHER_FAILURE = 125
# The Engine's completion receipt (``redrabbit.launchreceipt``): a launcher that ran the hook to
# its end writes one line with the nonce and the exit status it returns. Both variables are
# taken out of this process's environment before the hook starts.
LAUNCH_RECEIPT_ENV = "RR_LAUNCH_RECEIPT"
LAUNCH_NONCE_ENV = "RR_LAUNCH_NONCE"
# Every external call made while setting up or tearing down the AppContainer is bounded.
# Setup that cannot finish in SETUP_BUDGET seconds is a setup failure; the ACL clean-up has
# CLEANUP_BUDGET seconds. Both stay below the self-test timeout of 30 seconds.
ICACLS_COMMAND: tuple[str, ...] = ("icacls",)
SETUP_BUDGET = 15.0
CLEANUP_BUDGET = 8.0
READ_ONLY_SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib64")
ETC_ENTRIES = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d",
               "/etc/alternatives", "/etc/localtime")


def _fail(message: str) -> int:
    sys.stderr.write("isolate: " + message + "\n")
    return LAUNCHER_FAILURE


def take_launch_receipt(environ=None) -> tuple[str, str] | None:
    """Remove the Engine's receipt request from ``environ``; return ``(path, nonce)`` or None."""
    env = _environ if environ is None else environ
    path = env.pop(LAUNCH_RECEIPT_ENV, None)
    nonce = env.pop(LAUNCH_NONCE_ENV, None)
    if not path or not nonce:
        return None
    return path, nonce


def write_launch_receipt(request: tuple[str, str] | None, code: int) -> None:
    """Tell the Engine that the hook ran to its end and this launcher returns ``code``.

    Called only after the hook's own exit status is known. Nothing is written without a
    request, for a nonce that is not 32 hex digits or for a negative status. A write that fails
    leaves no receipt, and the Engine then answers DID_NOT_RUN.
    """
    if request is None:
        return
    path, nonce = request
    if len(nonce) != 32 or any(c not in "0123456789abcdef" for c in nonce) or code < 0:
        return
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8", newline="") as handle:
            handle.write("rr-launch-receipt %s exit %d\n" % (nonce, code))
        _replace(temporary, path)
    except OSError:
        pass


def run_icacls(path: str, spec: list[str], timeout: float) -> str | None:
    """Run one icacls call with a hard time limit. None on success, else a short reason.

    Output goes to the null device, so no pipe can be held open by a stuck child, and a
    call that outlives `timeout` is killed.
    """
    try:
        done = subprocess.run([*ICACLS_COMMAND, path, *spec], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=max(timeout, 0.1), check=False)
    except subprocess.TimeoutExpired:
        return "timed out after %g s" % max(timeout, 0.1)
    except OSError as error:
        return "cannot start icacls: %s" % error
    return None if done.returncode == 0 else "exit code %d" % done.returncode


def revoke_grants(paths: list[str], sid_string: str, budget: float | None = None) -> list[str]:
    """Remove the AppContainer ACL entry from every path in `paths` (newest first).

    Never raises and never waits past `budget` plus one second per remaining path.
    Returns one problem line per path whose entry could not be removed.
    """
    problems: list[str] = []
    end = time.monotonic() + (CLEANUP_BUDGET if budget is None else budget)
    for path in reversed(paths):
        why = run_icacls(path, ["/remove:g", "*%s" % sid_string], max(end - time.monotonic(), 1.0))
        if why is not None:
            problems.append("could not remove the ACL entry on %s (%s)" % (path, why))
    return problems


def build_bwrap_command(cwd: str, command: list[str],
                        prefixes: tuple[str, ...] | None = None,
                        exists=os.path.exists, islink=os.path.islink,
                        readlink=os.readlink) -> list[str]:
    """Build the bwrap argument list (pure apart from the injected path probes).

    The host TMPDIR is never bound. The sandbox gets a private tmpfs on /tmp and TMPDIR=/tmp.
    """
    argv = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all",
            "--cap-drop", "ALL",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--setenv", "TMPDIR", "/tmp"]
    for path in READ_ONLY_SYSTEM:
        if islink(path):
            argv += ["--symlink", readlink(path), path]
        elif exists(path):
            argv += ["--ro-bind", path, path]
    for path in ETC_ENTRIES:
        if exists(path):
            argv += ["--ro-bind", path, path]
    chosen = prefixes if prefixes is not None else (sys.prefix, sys.base_prefix)
    done: set[str] = set()
    for prefix in chosen:
        real = os.path.realpath(prefix)
        if real in done or real == "/" or real == os.path.realpath(cwd):
            continue
        done.add(real)
        if exists(real):
            argv += ["--ro-bind", real, real]
    argv += ["--bind", cwd, cwd]
    argv += ["--chdir", cwd, "--", *command]
    return argv


def run_bwrap(command: list[str], *, mode: str = "required", withhold=(), on_records=None,
              credential_env: tuple[str, ...] = (), timeout: float | None = None) -> int:
    """Run ``command`` in ``bwrap`` through the shared supervisor (plain policy).

    ``mode`` defaults to required and the census preflight can select opt-out. ``withhold`` and
    ``on_records`` are for tests that drive this function from Python.
    """
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        return _fail("bwrap not found")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from guarddrill.linuxiso import receivers, supervisor
    except ImportError as error:
        return _fail("cannot load the shared supervisor: %s" % error)
    roots = (*READ_ONLY_SYSTEM, os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix),
             os.path.realpath(os.getcwd()))
    try:
        env = receivers.plain_environment(os.environ, credential_env, roots)
    except ValueError as error:
        return _fail(str(error))

    def builder(policy, guest_command, cwd, data_fds, mode):
        path_builder = supervisor.make_path_builder(build_bwrap_command, data_fds, mode)
        argv = path_builder(os.path.realpath(cwd), guest_command)
        return supervisor.Built(argv=argv, options=argv[1:], fds=[], env=env)

    plain = types.SimpleNamespace(landlock=mode, scratch_roots=(os.getcwd(),))
    return supervisor.run(plain, command, os.getcwd(), None, builder=builder,
                          withhold=tuple(withhold), on_records=on_records, bwrap=bwrap,
                          timeout=timeout)


# ---------------------------------------------------------------- Windows


def run_appcontainer(command: list[str]) -> int:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return _fail("appcontainer needs Windows")
    request = take_launch_receipt()  # the hook inherits this environment; it never sees these
    completed: list[bool] = []
    try:
        code = _appcontainer(command, completed)
    except Exception as error:  # any setup failure is a launcher failure
        return _fail("appcontainer failed: %s" % error)
    if completed:
        write_launch_receipt(request, code)
    return code


def _appcontainer(command: list[str], completed: list[bool] | None = None) -> int:  # pragma: no cover - Windows only
    """Run the hook in an AppContainer; append True to ``completed`` once its exit is read."""
    import ctypes
    import uuid
    from ctypes import wintypes

    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    V = ctypes.c_void_p

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", V), ("Attributes", wintypes.DWORD)]

    class SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [("AppContainerSid", V), ("Capabilities", V),
                    ("CapabilityCount", wintypes.DWORD), ("Reserved", wintypes.DWORD)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR),
                    ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR),
                    ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD),
                    ("dwXCountChars", wintypes.DWORD), ("dwYCountChars", wintypes.DWORD),
                    ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                    ("lpReserved2", V), ("hStdInput", V), ("hStdOutput", V), ("hStdError", V)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", V)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", V), ("hThread", V),
                    ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    userenv.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                                  V, wintypes.DWORD, ctypes.POINTER(V)]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(V)]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    userenv.DeleteAppContainerProfile.restype = ctypes.c_long
    advapi.ConvertSidToStringSidW.argtypes = [V, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi.FreeSid.argtypes = [V]
    advapi.FreeSid.restype = V
    kernel.LocalFree.argtypes = [V]
    kernel.LocalFree.restype = V
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = V
    kernel.SetHandleInformation.argtypes = [V, wintypes.DWORD, wintypes.DWORD]
    kernel.SetHandleInformation.restype = wintypes.BOOL
    kernel.InitializeProcThreadAttributeList.argtypes = [V, wintypes.DWORD, wintypes.DWORD,
                                                         ctypes.POINTER(ctypes.c_size_t)]
    kernel.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    kernel.UpdateProcThreadAttribute.argtypes = [V, wintypes.DWORD, ctypes.c_size_t, V,
                                                 ctypes.c_size_t, V, V]
    kernel.UpdateProcThreadAttribute.restype = wintypes.BOOL
    kernel.DeleteProcThreadAttributeList.argtypes = [V]
    kernel.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, V, V, wintypes.BOOL,
                                      wintypes.DWORD, V, wintypes.LPCWSTR, V, V]
    kernel.CreateProcessW.restype = wintypes.BOOL
    kernel.CreateJobObjectW.argtypes = [V, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = V
    kernel.SetInformationJobObject.argtypes = [V, ctypes.c_int, V, wintypes.DWORD]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.AssignProcessToJobObject.argtypes = [V, V]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.ResumeThread.argtypes = [V]
    kernel.ResumeThread.restype = wintypes.DWORD
    kernel.WaitForSingleObject.argtypes = [V, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [V, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.TerminateProcess.argtypes = [V, wintypes.UINT]
    kernel.CloseHandle.argtypes = [V]

    cwd = os.getcwd()
    program = command[0]
    if not os.path.isabs(program):
        found = shutil.which(program, path=os.environ.get("PATH", ""))
        if found is None:
            return _fail("program not found: %s" % program)
        program = found
    cmdline = subprocess.list2cmdline([program, *command[1:]])

    name = "RedRabbitGuardDrill." + uuid.uuid4().hex[:16]
    sid = V()
    hr = userenv.CreateAppContainerProfile(name, name, name, None, 0, ctypes.byref(sid))
    if hr != 0:
        return _fail("CreateAppContainerProfile failed: 0x%08X" % (hr & 0xFFFFFFFF))
    sid_text = wintypes.LPWSTR()
    sid_string = ""
    granted: list[str] = []  # every path an icacls grant was attempted on, even a failed one
    job = None
    info = PROCESS_INFORMATION()
    resumed = False
    setup_end = time.monotonic() + SETUP_BUDGET
    try:
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
            return _fail("ConvertSidToStringSidW failed")
        sid_string = sid_text.value
        kernel.LocalFree(ctypes.cast(sid_text, V))

        def grant(path: str, rights: str) -> None:
            if not os.path.exists(path) or os.path.splitdrive(path)[1] in ("", "\\", "/"):
                return
            suffix = "(OI)(CI)" if os.path.isdir(path) else ""
            # Record the path first: a grant that fails or times out part-way may have
            # added the entry to some files, and the clean-up must still remove it.
            granted.append(path)
            why = run_icacls(path, ["/grant", "*%s:%s%s" % (sid_string, suffix, rights)],
                             setup_end - time.monotonic())
            if why is not None:
                raise RuntimeError("icacls grant failed for %s (%s)" % (path, why))

        grant(cwd, "M")
        seen: set[str] = set()
        for prefix in (sys.prefix, sys.base_prefix):
            real = os.path.realpath(prefix)
            if real not in seen:
                seen.add(real)
                grant(real, "RX")

        caps = SECURITY_CAPABILITIES(sid, None, 0, 0)
        size = ctypes.c_size_t(0)
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attr_buffer = ctypes.create_string_buffer(size.value)
        attr_list = ctypes.cast(attr_buffer, V)
        if not kernel.InitializeProcThreadAttributeList(attr_list, 1, 0, ctypes.byref(size)):
            return _fail("InitializeProcThreadAttributeList failed")
        try:
            # PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
            if not kernel.UpdateProcThreadAttribute(attr_list, 0, 0x00020009, ctypes.cast(
                    ctypes.pointer(caps), V), ctypes.sizeof(caps), None, None):
                return _fail("UpdateProcThreadAttribute failed")

            startup = STARTUPINFOEXW()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
            for field, std in (("hStdInput", -10), ("hStdOutput", -11), ("hStdError", -12)):
                handle = kernel.GetStdHandle(std & 0xFFFFFFFF)
                if handle not in (None, ctypes.c_void_p(-1).value):
                    kernel.SetHandleInformation(handle, 1, 1)  # HANDLE_FLAG_INHERIT
                setattr(startup.StartupInfo, field, handle)
            startup.lpAttributeList = attr_list

            job = kernel.CreateJobObjectW(None, None)
            limits = EXTENDED_LIMIT()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not job or not kernel.SetInformationJobObject(
                    job, 9, ctypes.cast(ctypes.pointer(limits), V), ctypes.sizeof(limits)):
                return _fail("job object setup failed")

            buffer = ctypes.create_unicode_buffer(cmdline)
            # EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED
            if not kernel.CreateProcessW(program, buffer, None, None, True, 0x80000 | 0x4, None,
                                         cwd, ctypes.cast(ctypes.pointer(startup), V),
                                         ctypes.cast(ctypes.pointer(info), V)):
                return _fail("CreateProcessW failed: %d" % ctypes.get_last_error())
        finally:
            kernel.DeleteProcThreadAttributeList(attr_list)

        if not kernel.AssignProcessToJobObject(job, info.hProcess):
            kernel.TerminateProcess(info.hProcess, LAUNCHER_FAILURE)
            return _fail("AssignProcessToJobObject failed")
        if kernel.ResumeThread(info.hThread) == 0xFFFFFFFF:
            kernel.TerminateProcess(info.hProcess, LAUNCHER_FAILURE)
            return _fail("ResumeThread failed: %d" % ctypes.get_last_error())
        resumed = True
        kernel.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)  # the hook itself; the engine bounds it
        code = wintypes.DWORD(LAUNCHER_FAILURE)
        if kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)) and completed is not None:
            completed.append(True)
        return int(code.value)
    finally:
        # Release everything, each step on its own so one failure cannot skip the rest.
        try:
            if info.hProcess:
                if not resumed:
                    kernel.TerminateProcess(info.hProcess, LAUNCHER_FAILURE)  # never leave it suspended
                kernel.CloseHandle(info.hProcess)
                kernel.CloseHandle(info.hThread)
            if job:
                kernel.CloseHandle(job)  # KILL_ON_JOB_CLOSE ends any survivor
        except Exception as error:  # noqa: BLE001
            sys.stderr.write("isolate: handle clean-up failed: %s\n" % error)
        if granted and sid_string:
            for problem in revoke_grants(granted, sid_string):
                sys.stderr.write("isolate: " + problem + "\n")
        try:
            userenv.DeleteAppContainerProfile(name)
            advapi.FreeSid(sid)
        except Exception as error:  # noqa: BLE001
            sys.stderr.write("isolate: profile clean-up failed: %s\n" % error)


def parse_args(argv: list[str]) -> tuple[str, list[str]] | None:
    """Return (backend, command) or None for a malformed command line."""
    if len(argv) < 4 or argv[0] != "--backend" or argv[2] != "--":
        return None
    return argv[1], argv[3:]


def main(argv: list[str]) -> int:
    parsed = parse_args(argv)
    if parsed is not None:
        backend, command = parsed
        if backend == "bwrap":
            return run_bwrap(command)
        if backend == "appcontainer":
            return run_appcontainer(command)
        return _fail("unknown backend: %s" % backend)
    usage = "usage: isolate.py --backend NAME [OPTIONS] -- COMMAND [ARGS...]"
    if argv[:2] != ["--backend", "bwrap"]:
        return _fail(usage)
    mode = "required"
    timeout = None
    credential_env: list[str] = []
    seen: set[str] = set()
    index = 2
    while index < len(argv) and argv[index] != "--":
        if index + 1 >= len(argv):
            return _fail(usage)
        option, value = argv[index:index + 2]
        if option in seen and option != "--credential-env":
            return _fail(usage)
        seen.add(option)
        if option == "--landlock-mode" and value in ("required", "opt-out"):
            mode = value
        elif option == "--timeout":
            try:
                timeout = float(value)
            except ValueError:
                return _fail("invalid isolation timeout")
            if not math.isfinite(timeout) or not 0 < timeout <= 3600:
                return _fail("invalid isolation timeout")
        elif (option == "--credential-env" and value.isascii() and value.isidentifier()
              and len(value) <= 128):
            credential_env.append(value)
        else:
            return _fail(usage)
        index += 2
    if index >= len(argv) - 1 or argv[index] != "--":
        return _fail(usage)
    options = {"mode": mode}
    if timeout is not None:
        options["timeout"] = timeout
    if credential_env:
        options["credential_env"] = tuple(credential_env)
    return run_bwrap(argv[index + 1:], **options)


def _exit(code: int) -> None:
    """Flush and leave at once; nothing in interpreter shutdown can keep the launcher alive."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass
    os._exit(code)


if __name__ == "__main__":
    _exit(main(sys.argv[1:]))
