"""The launcher of the proof isolation (Requirement 22; design "Mechanism").

A stand-alone script: the standard library only, nothing of ``redrabbit`` (so importing it never
imports the package). ``OsBoundary.wrap_command`` turns the pytest command into::

    <python> -I -S isolate_launcher.py --plan <private>/plan.json --marker <private>/launch-<run id>-<phase>-<n>.json -- <command>

The launcher is Red Rabbit's own code and runs unsandboxed, before any test code is imported. It
reads the plan, applies the platform's sandbox, writes the launch marker, and then runs the command:

- Linux: ``setsid``, then the private namespaces; the launcher forks into the new PID namespace, and
  the parent only waits and relays the exit status. In the child, no-new-privs, Landlock and seccomp are
  applied and the command replaces it (``os.execv``). Every descendant inherits the restriction and it
  cannot be lifted.
- Windows: a per-run AppContainer is made, the grants are journalled and written, the command is
  started in the container with ``CreateProcessW``, and the grants and the profile are removed in
  ``finally``. The launcher returns the command's exit code.

The marker is opened before the sandbox is applied (Landlock checks a path when it is opened, not a
write to an open descriptor), so it can say what was applied. It is a file in the ``private`` folder,
which the sandbox never grants. ``finish`` of the boundary reads it: a missing marker, an error or a
grant that could not be removed is a mechanism error. If the sandbox cannot be applied the command is
**not** run and the launcher exits with ``REFUSED`` (125), never with the command's status.
"""

import importlib.util
import json
import os
import re
import sys

REFUSED = 125
LAUNCHER_FAILED = "the launcher failed"  # the same words as ``isolation_windows.T_LAUNCHER``
SANDBOX_FAILED = "the sandbox could not be set up"
_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, filename):
    path = os.path.join(_HERE, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load " + filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _parse(argv):
    plan = marker = None
    command = []
    i = 0
    while i < len(argv):
        word = argv[i]
        if word == "--":
            command = list(argv[i + 1:])
            break
        if word == "--plan" and i + 1 < len(argv):
            plan = argv[i + 1]
            i += 2
        elif word == "--marker" and i + 1 < len(argv):
            marker = argv[i + 1]
            i += 2
        else:
            raise ValueError("unknown launcher argument: " + word)
    if not plan or not marker or not command:
        raise ValueError("usage: isolate_launcher.py --plan <file> --marker <file> -- <command>")
    return plan, marker, command


def _open_marker(path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    return os.open(path, flags, 0o600)


def _write_marker(fd, data):
    if fd is None:
        return
    try:
        os.write(fd, json.dumps(data, sort_keys=True).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def main(argv, layer=None):
    """Run one command in the sandbox. ``layer`` replaces the Windows OS layer (tests only)."""
    fd = None
    try:
        plan_path, marker_path, command = _parse(argv)
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        fd = _open_marker(marker_path)
    except (OSError, ValueError, KeyError) as exc:
        sys.stderr.write("rr-isolation: bad launch: " + type(exc).__name__ + "\n")
        return REFUSED
    try:
        if os.name == "nt" or plan.get("platform") == "windows":
            return _run_windows(plan, command, fd, layer)
        return _run_posix(plan, command, fd)
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - nothing may start the command unsandboxed
        # Fixed text only (Requirement 23.15): the text of an exception may hold a path or a name.
        _write_marker(fd, {"ok": False, "error": LAUNCHER_FAILED})
        sys.stderr.write("rr-isolation: " + LAUNCHER_FAILED + "\n")
        return REFUSED


_PATHLESS = re.compile(r"[A-Za-z0-9_ ()+-]*")


def _leading_words(text):
    """The leading words of a launcher error up to the first character that may start a path or a quote."""
    match = _PATHLESS.match(str(text)[:200])
    words = match.group(0).strip() if match else ""
    return words or SANDBOX_FAILED


def _run_posix(plan, command, fd):
    mod = _load("rr_isolation_linux", "isolation_linux.py")
    sys.stdout.flush()
    sys.stderr.flush()
    keep = {fd}
    try:
        for name in os.listdir("/proc/self/fd"):
            n = int(name)
            if n > 2 and n not in keep:
                try:
                    os.close(n)
                except OSError:
                    pass
    except (OSError, ValueError):
        pass
    try:
        facts = mod.apply_all(plan)
    except mod.IsolationError as exc:
        text = _leading_words(exc)
        _write_marker(fd, {"ok": False, "error": text})
        sys.stderr.write("rr-isolation: " + text + "\n")
        return REFUSED
    facts["ok"] = True
    _write_marker(fd, facts)
    os.execv(command[0], command)  # replaces this process; never returns
    return REFUSED  # pragma: no cover


def _run_windows(plan, command, fd, layer):
    mod = _load("rr_isolation_windows", "isolation_windows.py")
    if layer is None:
        layer = mod.NativeLayer()
    journal = mod.Journal(plan["journal"])
    try:
        code, errors, facts = mod.run_sandboxed(plan, command, layer, journal)
    except mod.Unavailable as exc:
        text = str(exc) if mod.fixed_text(str(exc)) else mod.T_SANDBOX
        _write_marker(fd, {"ok": False, "error": text, "cleanup_errors": []})
        sys.stderr.write("rr-isolation: " + text + "\n")
        return REFUSED
    facts["ok"] = True
    facts["cleanup_errors"] = [e if mod.fixed_text(e) else mod.T_SANDBOX for e in errors]
    _write_marker(fd, facts)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
