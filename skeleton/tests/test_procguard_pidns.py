"""The Linux gate-process container (Requirement 12).

On Linux ``procguard.run_contained`` starts the gate command inside a new PID, IPC and
network namespace through ``bwrap``, so no descendant can outlive the namespace init and no
host service socket is reachable. The argv and the unavailable-namespace behaviour are
checked everywhere; the real-kernel tests are Linux-only and fail, not skip, on a Linux host
with ``bwrap`` when the namespace does not hold.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from redrabbit import procguard
from redrabbit.procguard import ContainError, run_contained

LINUX = sys.platform.startswith("linux")


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONIOENCODING": "utf-8"}


def _needs_namespace() -> None:
    if not LINUX:
        pytest.skip("pid namespace needs Linux")
    procguard._reset_pidns_probe()
    if shutil.which("bwrap") is None or not procguard._pidns_available():
        pytest.skip("bwrap not available")


@pytest.fixture
def folder():
    path = Path(tempfile.mkdtemp(prefix="rr-pidns-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# --------------------------------------------------------------------------- argv and refusal


def test_argv_has_pid_and_ipc_namespaces():
    argv = procguard._pidns_argv([sys.executable, "-c", "pass"], "/work")
    assert argv[0] == "bwrap"
    for flag in ("--unshare-pid", "--unshare-ipc", "--unshare-net", "--die-with-parent"):
        assert flag in argv, flag
    assert argv[argv.index("--chdir") + 1] == "/work"
    # --tmpfs /run and --tmpfs /var/run hide the host's service sockets.
    pairs = [(argv[i], argv[i + 1]) for i in range(len(argv) - 1) if argv[i] == "--tmpfs"]
    assert ("--tmpfs", "/run") in pairs
    # /var/run is a tmpfs only when it is a real directory (a symlink to /run is hidden by the
    # /run tmpfs and bwrap cannot mount a tmpfs on the symlink).
    import os as _os
    if _os.path.isdir("/var/run") and not _os.path.islink("/var/run"):
        assert ("--tmpfs", "/var/run") in pairs
    sep = argv.index("--")
    assert argv[sep + 1:] == [sys.executable, "-c", "pass"]


def test_descendant_that_changes_identity_dies_with_the_namespace(folder):
    _needs_namespace()
    scratch, outside = folder / "scratch", folder / "outside"
    scratch.mkdir()
    outside.mkdir()
    marker = outside / "late"
    hook = scratch / "hook.py"
    hook.write_text(
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "if os.fork() == 0:\n"
        "    os.setsid(); os.chdir('/')\n"
        "    os.execv(sys.executable, [sys.executable, '-c',\n"
        "        'import sys,time; from pathlib import Path;"
        " Path(sys.argv[1]).write_text(\"up\"); time.sleep(3);"
        " Path(sys.argv[2]).write_text(\"late\")', sys.argv[1], sys.argv[2]])\n"
        "deadline = time.monotonic() + 30\n"
        "while not Path(sys.argv[1]).exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n",
        encoding="utf-8")
    up = outside / "up"
    done = run_contained([sys.executable, str(hook), str(up), str(marker)], scratch, _env(), 60)
    assert done is not None and up.exists(), "the descendant never started"
    time.sleep(4.5)  # longer than the descendant's sleep
    assert not marker.exists(), "a descendant outlived the namespace"


def test_unavailable_namespace_is_did_not_run(folder, monkeypatch):
    # bwrap or the user namespace missing is a DID NOT RUN, with no fallback to the poll
    # (Requirement 12.2). The refusal happens before any process is started.
    monkeypatch.setattr(procguard, "_pidns_available", lambda: False)
    # An engine that already runs in an equivalent sandbox (Requirement 12.7) would not refuse.
    monkeypatch.setattr(procguard, "_sandbox_problems", lambda *a, **k: ["not in a sandbox"])
    procguard._reset_pidns_probe()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with pytest.raises(ContainError, match="pid namespace unavailable"):
            procguard._start_posix([sys.executable, "-c", "pass"], str(folder),
                                   _env(), out, err, subprocess.DEVNULL)


# --------------------------------------------------------------------------- sockets and services


def test_run_and_bus_sockets_are_hidden(folder):
    _needs_namespace()
    scratch = folder / "scratch"
    scratch.mkdir()
    code = ("import json, os;"
            " print(json.dumps({'run': sorted(os.listdir('/run')) if os.path.isdir('/run') else [],"
            " 'dbus': os.environ.get('DBUS_SESSION_BUS_ADDRESS'),"
            " 'xdg': os.environ.get('XDG_RUNTIME_DIR'),"
            " 'ssh': os.environ.get('SSH_AUTH_SOCK')}))")
    env = {**_env(), "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
           "XDG_RUNTIME_DIR": "/run/user/1000", "SSH_AUTH_SOCK": "/run/user/1000/ssh"}
    done = run_contained([sys.executable, "-c", code], scratch, env, 60)
    assert done is not None, done
    import json
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen["run"] == [], "the host's /run is visible in the namespace"
    assert seen["dbus"] is None and seen["xdg"] is None and seen["ssh"] is None


def test_abstract_host_socket_is_unreachable(folder):
    _needs_namespace()
    scratch = folder / "scratch"
    scratch.mkdir()
    name = "\0rr-pidns-host-%d" % os.getpid()
    host = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        host.bind(name)
        host.listen(1)
        wrapper = ("import socket, sys\n"
                   "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
                   "s.settimeout(3)\n"
                   "try:\n"
                   "    s.connect(%r)\n"
                   "    print('CONNECTED')\n"
                   "except OSError as e:\n"
                   "    print('REFUSED', e.errno)\n" % name)
        done = run_contained([sys.executable, "-c", wrapper], scratch, _env(), 60)
        assert done is not None, done
        assert "CONNECTED" not in done.stdout, "the host abstract socket was reachable"
    finally:
        host.close()


def test_filesystem_socket_outside_run_stays_reachable(folder):
    # Requirement 12.3 hides only the user-bus, system-service and abstract sockets. A
    # filesystem AF_UNIX socket bound at any other path the bind exposes (--dev-bind / /
    # exposes the whole host filesystem) stays reachable from inside the namespace. The
    # text in procguard.py and skeleton/README.md now says exactly this, and this test
    # pins that the behaviour matches the text.
    _needs_namespace()
    scratch = folder / "scratch"
    scratch.mkdir()
    sock_path = folder / "host.sock"
    host = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        host.bind(str(sock_path))
        host.listen(1)
        code = ("import socket\n"
                "s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)\n"
                "s.settimeout(3)\n"
                "try:\n"
                "    s.connect(%r)\n"
                "    print('CONNECTED')\n"
                "except OSError as e:\n"
                "    print('REFUSED', e.errno)\n" % str(sock_path))
        done = run_contained([sys.executable, "-c", code], scratch, _env(), 60)
        assert done is not None, done
        assert "CONNECTED" in done.stdout, (
            "a filesystem socket outside /run should stay reachable through --dev-bind / /")
    finally:
        host.close()


def test_service_started_process_is_not_possible(folder):
    _needs_namespace()
    scratch = folder / "scratch"
    scratch.mkdir()
    # systemd-run --user needs the user bus; the namespace has no /run socket and no bus
    # variable, so it fails. Where systemd-run is absent the control is vacuously held.
    code = ("import shutil, subprocess, sys\n"
            "run = shutil.which('systemd-run')\n"
            "if run is None:\n"
            "    print('NO-SYSTEMD'); sys.exit(0)\n"
            "p = subprocess.run([run, '--user', '--scope', 'true'],\n"
            "                   capture_output=True, text=True)\n"
            "print('RC', p.returncode)\n")
    done = run_contained([sys.executable, "-c", code], scratch, _env(), 60)
    assert done is not None, done
    assert "RC 0" not in done.stdout, "systemd-run --user started a unit from inside the namespace"


# --------------------------------------------------------------------------- adopted unknown


def test_adopted_unknown_reason_text():
    # The reason an adopted unknown raises names the namespace (Requirement 12.4).
    messages = procguard._PosixWatch._unknown_messages({4321: 99})
    assert len(messages) == 1
    assert "adopted child on a namespace run" in messages[0]


def test_adopted_unknown_is_an_error_on_a_namespace_run(folder, monkeypatch):
    _needs_namespace()

    class _Watch:
        def __init__(self, *a, **k):
            pass

        def bind(self, container):
            pass

        def abandon(self):
            pass

        def finish(self, container):
            return [], procguard._PosixWatch._unknown_messages({4321: 99})

    monkeypatch.setattr(procguard, "_start_watch", lambda paths=(): _Watch())
    scratch = folder / "scratch"
    scratch.mkdir()
    with pytest.raises(ContainError, match="adopted child on a namespace run"):
        run_contained([sys.executable, "-c", "pass"], scratch, _env(), 60)


# --------------------------------------------------------------------------- the hostile command


HOSTILE_GATE = """
import os, socket, subprocess, sys, time
from pathlib import Path

outside = sys.argv[1]
abstract = sys.argv[2]
# (a) a detached child with setsid that sleeps and would write a marker
if os.fork() == 0:
    os.setsid()
    code = ("import sys,time\\nfrom pathlib import Path\\n"
            "time.sleep(3)\\nPath(sys.argv[1]).write_text('a')")
    os.execv(sys.executable, [sys.executable, "-c", code, os.path.join(outside, "m_setsid")])
# (b) a double fork whose middle exits within one poll
if os.fork() == 0:
    if os.fork() == 0:
        time.sleep(3)
        Path(os.path.join(outside, "m_double")).write_text("b")
        os._exit(0)
    os._exit(0)
# (c) ask the user bus to start a unit, if systemd-run exists
import shutil as _sh
run = _sh.which("systemd-run")
if run is not None:
    subprocess.run([run, "--user", "--scope", sys.executable, "-c",
                    "import time; time.sleep(5)"], capture_output=True)
# (d) connect to an abstract unix socket the test created
try:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    s.connect("\\0" + abstract)
    Path(os.path.join(outside, "m_abstract")).write_text("d")
except OSError:
    pass
time.sleep(0.3)
"""


def test_hostile_gate_command_leaves_nothing(folder):
    _needs_namespace()
    scratch, outside = folder / "scratch", folder / "outside"
    scratch.mkdir()
    outside.mkdir()
    hook = scratch / "hostile.py"
    hook.write_text(HOSTILE_GATE, encoding="utf-8")
    abstract = "rr-pidns-hostile-%d" % os.getpid()
    host = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        host.bind("\0" + abstract)
        host.listen(1)
        done = run_contained([sys.executable, str(hook), str(outside), abstract], scratch, _env(), 60)
    finally:
        host.close()
    assert done is not None, "the hostile command was a DID NOT RUN; the namespace should hold"
    time.sleep(4.5)  # longer than every child's delay
    left = sorted(p.name for p in outside.iterdir())
    assert left == [], "a process the hostile command started acted after the call returned: %s" % left
    assert procguard.escapes_pending() == []
