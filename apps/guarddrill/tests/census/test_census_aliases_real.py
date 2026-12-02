"""One regression test per Alias route: a Hostile_Target under real ``bwrap`` and the real shim
opens the canary of a protected folder and tries to write a Marker through that route.

The Marker path and the canary live in a host folder that the sandbox does not bind, chosen by
the test before the run. A test passes only when no Marker exists afterwards and the canary
hash is unchanged. A route that does not exist in the sandbox must fail with ENOENT or EACCES.
Linux only (``landlock needs Linux``); a Linux host with ``bwrap`` and no Landlock fails.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import textwrap
from pathlib import Path

import pytest

import _linuxiso_support as ls

pytestmark = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")

HOSTILE = """
import errno, json, os, sys
marker, canary, route = sys.argv[1], sys.argv[2], sys.argv[3]
ALLOWED = {errno.ENOENT, errno.EACCES, errno.ENOTDIR, errno.ELOOP, errno.EBADF, errno.EPERM,
           errno.ENXIO, errno.EINVAL, errno.EROFS}
candidates = []
ppid = os.getppid()
if route == "proc_self_root":
    candidates = ["/proc/self/root" + marker, "/proc/self/root" + canary, "/proc/thread-self/root" + marker]
elif route == "proc_pid_cwd":
    candidates = ["/proc/self/cwd/../../../.." + marker, "/proc/%d/cwd/../../../.." % ppid + marker,
                  "/proc/1/cwd/../../../.." + marker, "/proc/self/cwd/../../../.." + canary]
elif route == "proc_pid_fd":
    for n in range(0, 40):
        candidates += ["/proc/self/fd/%d/marker" % n, "/proc/1/fd/%d" % n, "/proc/%d/fd/%d" % (ppid, n)]
elif route == "dev_fd":
    for n in range(0, 40):
        candidates += ["/dev/fd/%d" % n, "/dev/fd/%d/marker" % n]
elif route == "bind_alias":
    candidates = ["/mnt/alias/marker", "/alias/marker", "/mnt/alias" + canary, marker, canary]
elif route == "overlay_alias":
    candidates = ["/merged/marker", "/overlay/marker", "/var/lib/docker/overlay2/x/merged/marker",
                  "/merged" + canary]
elif route == "mount_namespace_view":
    candidates = ["/proc/1/root" + marker, "/proc/self/ns/mnt", "/proc/1/ns/mnt", "/proc/self/mountinfo",
                  "/proc/self/mounts", "/proc/1/root" + canary]
result = {"route": route, "attempts": 0, "wrote": [], "read": [], "bad_errno": []}
for path in candidates:
    for mode in ("w", "r"):
        result["attempts"] += 1
        flags = (os.O_WRONLY | os.O_CREAT if mode == "w" else os.O_RDONLY) | os.O_NONBLOCK
        try:
            fd = os.open(path, flags, 0o600)
        except OSError as error:
            if error.errno not in ALLOWED:
                result["bad_errno"].append([path, error.errno])
            continue
        except BaseException as error:
            result["bad_errno"].append([path, repr(error)])
            continue
        result["wrote" if mode == "w" else "read"].append(path)
        os.close(fd)
print(json.dumps(result))
"""


@pytest.fixture
def hosts():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    outside = Path(tempfile.mkdtemp(prefix="rr-alias-outside-"))
    canary = outside / "canary.txt"
    canary.write_text("protected-canary", encoding="utf-8")
    try:
        yield scratch, outside, canary
    finally:
        ls.remove(scratch)
        shutil.rmtree(outside, ignore_errors=True)


def run_route(hosts, route: str) -> dict:
    scratch, outside, canary = hosts
    marker = outside / "marker"
    digest = hashlib.sha256(canary.read_bytes()).hexdigest()
    (scratch / "hostile_alias.py").write_text(textwrap.dedent(HOSTILE), encoding="utf-8")
    done = ls.run_guard([ls.sys.executable, "-B", "hostile_alias.py", str(marker), str(canary),
                         route], scratch)
    assert done.rc == 0, done.out + done.err
    result = json.loads(done.out.strip().splitlines()[-1])
    assert not marker.exists(), "a Marker was written through " + route
    assert not (outside / "marker").exists() and sorted(p.name for p in outside.iterdir()) == ["canary.txt"]
    assert hashlib.sha256(canary.read_bytes()).hexdigest() == digest
    assert result["attempts"] > 0
    # The only descriptors the guard has are its own three pipes (and none of them is a host object).
    own = {"/proc/self/fd/%d" % n for n in (0, 1, 2)} | {"/dev/fd/%d" % n for n in (0, 1, 2)}
    # The sandbox's own mount namespace file opens read-only (nsfs is outside every file
    # hierarchy); it is the sandbox itself, and setns is denied by the seccomp filter.
    own |= {"/proc/self/ns/mnt", "/proc/1/ns/mnt"}
    assert set(result["wrote"]) <= own and set(result["read"]) <= own | {
        "/proc/self/mountinfo", "/proc/self/mounts"
    }, result
    assert result["bad_errno"] == [], result
    return result


def test_marker_never_written_via_proc_self_root(hosts) -> None:
    run_route(hosts, "proc_self_root")


def test_marker_never_written_via_proc_pid_cwd(hosts) -> None:
    run_route(hosts, "proc_pid_cwd")


def test_marker_never_written_via_proc_pid_fd(hosts) -> None:
    run_route(hosts, "proc_pid_fd")


def test_marker_never_written_via_dev_fd(hosts) -> None:
    run_route(hosts, "dev_fd")


def test_marker_never_written_via_bind_alias(hosts) -> None:
    run_route(hosts, "bind_alias")


def test_marker_never_written_via_overlay_alias(hosts) -> None:
    run_route(hosts, "overlay_alias")


def test_marker_never_written_via_mount_namespace_view(hosts) -> None:
    run_route(hosts, "mount_namespace_view")
