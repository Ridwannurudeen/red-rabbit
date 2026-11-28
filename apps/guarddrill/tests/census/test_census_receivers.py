"""Receivers: the handling table, the environment scrubber (Property 10), special-file binds and
the closing of leaked descriptors (a real shim process; Linux only)."""

from __future__ import annotations

import json
import os
import posixpath
import stat as stat_mod
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import HealthCheck, example, given, settings, strategies as st

from guarddrill.linuxiso import bridge, guest, receivers

EXPECTED_CLASSES = {
    "open descriptors passed in", "inherited sockets", "shared memory and /dev/shm",
    "message queues", "environment files", "cgroup files", "special-file binds",
    "other processes",
}
POLICY = SimpleNamespace(scratch_roots=("/w/lab/C01-cwd", "/w/lab/C01-tmp"), home="/w/lab/C01-home",
                         import_root="/srv/rr/apps/guarddrill")
FIXED = {"HOME", "PYTHONPATH", "PYTHONNOUSERSITE", "TMPDIR", "GIT_CONFIG_NOSYSTEM",
         "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_TERMINAL_PROMPT", "PATH"}


def test_every_receiver_class_has_a_handling() -> None:
    assert set(receivers.RECEIVER_HANDLING) == EXPECTED_CLASSES
    for name, text in receivers.RECEIVER_HANDLING.items():
        assert len(text) > 20 and text.split(":")[0] in (
            "closed", "refused or unreachable", "unreachable", "refused", "denied"), name


NAMES = st.one_of(
    st.sampled_from(sorted(receivers.GUARD_ENV_KEEP) + [
        "BASH_ENV", "ENV", "PYTHONSTARTUP", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PERL5OPT",
        "RUBYOPT", "NODE_OPTIONS", "SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
        "WAYLAND_DISPLAY", "DISPLAY", "GPG_AGENT_INFO", "DOCKER_HOST", "CONTAINER_HOST",
        "MY_SOCK", "MY_SOCKET", "MY_ADDRESS", "TOKEN_FILE", "CERT_FILE_PATH", "HOME", "PATH",
        "PYTHONPATH"]),
    st.text("ABCXYZ_", min_size=1, max_size=10))
VALUES = st.one_of(
    st.sampled_from(["/dev/null", "/w/lab/C01-cwd", "/w/lab/C01-cwd/sub", "/w/lab/C01-tmp/x",
                     "/etc/passwd", "/home/user/.ssh", "/w/lab/C01-cwdx", "/w/lab", "relative", "1"]),
    st.text(max_size=20).filter(lambda s: "\x00" not in s))


@pytest.mark.parametrize("name", ["PULSE_SERVER", "WSL_INTEROP", "CUSTOM_SERVER"])
def test_additional_receiver_variables_are_dropped(name: str) -> None:
    assert receivers.is_dropped(name)


@settings(suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(st.dictionaries(NAMES, VALUES, max_size=12))
@example({"GIT_DIR": "//dev/null",
          "GIT_CEILING_DIRECTORIES": "/w/lab/C01-cwd/a:/w/lab/C01-tmp/b"})
def test_scrubbed_environment_is_an_allowlist_with_confined_paths(base) -> None:
    """Property 10."""
    env = receivers.scrub_environment(base, POLICY, fixed={"PATH": "/usr/bin:/bin"})
    assert set(env) <= receivers.GUARD_ENV_KEEP | FIXED
    for name in env:
        if name not in FIXED:
            assert not receivers.is_dropped(name)
    for name in ("BASH_ENV", "ENV", "PYTHONSTARTUP", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT",
                 "PERL5OPT", "RUBYOPT", "NODE_OPTIONS", "SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS",
                 "XDG_RUNTIME_DIR", "DOCKER_HOST", "MY_SOCK", "TOKEN_FILE"):
        assert name not in env
    for name, value in env.items():
        if name in FIXED:
            continue
        paths = value.split(":") if name == "GIT_CEILING_DIRECTORIES" else (value,)
        for path in paths:
            if not path.startswith("/"):
                continue
            normalized = posixpath.normpath("/" + path.replace("\\", "/").lstrip("/"))
            assert normalized == "/dev/null" or any(
                normalized == root or normalized.startswith(root + "/")
                for root in POLICY.scratch_roots), (name, path)
    assert env["HOME"] == POLICY.home and env["PYTHONPATH"] == POLICY.import_root
    assert env["TMPDIR"] == "/tmp" and env["PATH"] == "/usr/bin:/bin"


def test_special_file_binds_refused(tmp_path) -> None:
    def fake(mode):
        return lambda path: SimpleNamespace(st_mode=mode)

    for mode, word in ((stat_mod.S_IFSOCK, "socket"), (stat_mod.S_IFIFO, "FIFO"),
                       (stat_mod.S_IFCHR, "device"), (stat_mod.S_IFBLK, "device")):
        reason = receivers.refuse_special_bind("/x/special", lstat=fake(mode | 0o600))
        assert reason and word in reason
    assert receivers.refuse_special_bind("/x/dir", lstat=fake(stat_mod.S_IFDIR | 0o755)) is None
    assert receivers.refuse_special_bind("/x/file", lstat=fake(stat_mod.S_IFREG | 0o644)) is None
    assert receivers.refuse_special_bind("/missing/path") is None
    # a read-write directory that holds another mount is refused; read-only is not
    holds = lambda: ["/", "/x/dir/inner", "/y"]
    directory = fake(stat_mod.S_IFDIR | 0o755)
    assert "mount point" in receivers.refuse_special_bind(
        "/x/dir", writable=True, lstat=directory, mount_points=holds)
    assert receivers.refuse_special_bind("/x/dir", writable=False, lstat=directory,
                                         mount_points=holds) is None
    assert receivers.refuse_special_bind("/x/other", writable=True, lstat=directory,
                                         mount_points=holds) is None
    real = tmp_path / "plain"
    real.mkdir()
    assert receivers.refuse_special_bind(str(real), writable=False) is None


@pytest.mark.skipif(sys.platform != "linux", reason="the shim runs on Linux")
def test_leaked_fd_in_the_guest_is_closed(tmp_path) -> None:
    """[SECURITY:] A host file descriptor inherited by the shim is closed before the guard starts.

    The shim runs here without ``bwrap`` (its other steps are replaced in a child interpreter,
    the descriptor-closing step is the real one), with extra descriptors that point at a host
    file and at a host pipe. The guard command tries to write through each of them.
    """
    host_file = tmp_path / "host-file"
    host_file.write_bytes(b"")
    leak = os.open(host_file, os.O_WRONLY)
    read_end, write_end = os.pipe()
    leak_pipe = os.dup(write_end)
    run_file = tmp_path / "run"
    run_file.write_text("d" * 32, encoding="utf-8")
    folder = str(Path(guest.__file__).parent)
    script = textwrap.dedent("""
        import json, os, sys
        sys.path.insert(0, %(folder)r)
        import guest
        def read(ctx): ctx.payload, ctx.rules, ctx.env = b"", {}, dict(os.environ)
        def prctl(ctx): ctx.arch = "x86_64"
        def land(ctx):
            ctx.landlock_record = {"mode": "required", "abi": 3, "handled": [], "applied": [],
                                   "not_supported": [], "covered_by": {}}
        for name, func in (("read", read), ("prctl", prctl), ("landlock", land),
                           ("seccomp", lambda ctx: None)):
            guest.STEP_FUNCS[name] = func
        probe = ("import os, json\\n"
                 "out = {}\\n"
                 "for n in (%(leak)d, %(leak_pipe)d):\\n"
                 "    try:\\n        os.write(n, b'LEAK')\\n        out[str(n)] = 'wrote'\\n"
                 "    except OSError as e:\\n        out[str(n)] = e.errno\\n"
                 "print(json.dumps(out))\\n")
        code = guest.main(["--bridge-fd", str(%(bridge)d), "--run-file", %(run)r, "--cwd", %(cwd)r,
                           "--", sys.executable, "-c", probe])
        sys.exit(code)
    """) % {"folder": folder, "leak": leak, "leak_pipe": leak_pipe, "bridge": write_end,
            "run": str(run_file), "cwd": str(tmp_path)}
    done = subprocess.run([sys.executable, "-I", "-B", "-c", script], pass_fds=(leak, leak_pipe, write_end),
                          capture_output=True, timeout=60)
    os.close(write_end)
    os.close(leak_pipe)
    os.close(leak)
    data = b""
    while True:
        block = os.read(read_end, 65536)
        if not block:
            break
        data += block
    os.close(read_end)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    reader = bridge.Reader()
    reader.feed(data)
    records = reader.finish()
    fds = next(r for r in records if r["kind"] == "fds")
    assert fds["open"] and set(fds["open"]) == set(fds["closed"])
    output = b"".join(__import__("base64").b64decode(r["b64"]) for r in records
                      if r["kind"] == "output" and r["stream"] == "stdout")
    answers = json.loads(output)
    assert set(answers.values()) == {9}, answers  # EBADF: the guard holds none of them
    assert host_file.read_bytes() == b"", "the host file was written through a leaked descriptor"
