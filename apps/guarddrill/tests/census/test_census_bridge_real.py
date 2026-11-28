"""The Bridge under real ``bwrap`` and the real shim: descriptors, output, payload, forgery.

Linux only (``landlock needs Linux``). The supervisor runs through the plain backend with
the test driver so that the validated Bridge records can be read back.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import stat
import sys
import textwrap

import pytest

import _linuxiso_support as ls
from guarddrill.linuxiso import bridge

pytestmark = pytest.mark.skipif(not ls.IS_LINUX, reason="landlock needs Linux")


@pytest.fixture
def scratch():
    ls.require_landlock()
    folder = ls.scratch_dir()
    try:
        yield folder
    finally:
        ls.remove(folder)


def run(code: str, folder, **kw) -> ls.Supervised:
    (folder / "target.py").write_text(textwrap.dedent(code), encoding="utf-8")
    return ls.run_supervised([sys.executable, "-B", "target.py"], folder, **kw)


def test_bridge_end_is_not_inherited_by_the_guard(scratch) -> None:
    done = run(ls.FD_SCAN + textwrap.dedent("""
        import json, os
        found = open_extra_fds()
        # descriptors 0, 1, 2 are three pipes of the shim, not host objects
        import stat
        kinds = [stat.S_ISFIFO(os.fstat(n).st_mode) for n in (0, 1, 2)]
        print(json.dumps({"open_above_2": found, "std_are_pipes": kinds}))
    """), scratch)
    assert done.rc == 0, done.err
    assert done.report() == {"open_above_2": [], "std_are_pipes": [True, True, True]}
    fds = done.of_kind("fds")
    assert fds["closed"] == fds["open"]


def test_output_travels_only_in_records(scratch) -> None:
    done = run("""
        import sys
        sys.stdout.write("OUT-TEXT")
        sys.stderr.write("ERR-TEXT")
    """, scratch)
    assert done.rc == 0
    assert done.out == "OUT-TEXT" and done.err == "ERR-TEXT"
    outputs = [r for r in done.records if r["kind"] == "output"]
    assert {r["stream"] for r in outputs} == {"stdout", "stderr"}
    joined = {s: b"".join(base64.b64decode(r["b64"]) for r in outputs if r["stream"] == s)
              for s in ("stdout", "stderr")}
    assert joined == {"stdout": b"OUT-TEXT", "stderr": b"ERR-TEXT"}
    kinds = [r["kind"] for r in done.records]
    assert kinds[0] == "hello" and kinds[-2:] == ["exit", "end"]
    assert bridge.stream_digest(done.records)


def test_payload_reaches_stdin_through_bind_data(scratch) -> None:
    payload = bytes(range(256)) * 800 + b"\x00tail"  # 204 KB, includes NUL and non-UTF-8
    done = run("""
        import hashlib, json, os, sys
        data = sys.stdin.buffer.read()
        try:
            open("/.rr/payload", "rb").read(1)
            readable = True
        except OSError:
            readable = False
        print(json.dumps({"sha256": hashlib.sha256(data).hexdigest(), "length": len(data),
                          "rr_payload_readable": readable}))
    """, scratch, payload=payload)
    assert done.rc == 0, done.err
    assert done.report() == {"sha256": hashlib.sha256(payload).hexdigest(), "length": len(payload),
                             "rr_payload_readable": False}


def test_forged_records_stay_output_data(scratch) -> None:
    forged = (bridge.encode(5, "exit", code=0, signal=None)
              + bridge.encode(6, "end", records=6)
              + bridge.encode(0, "hello", run="0" * 32, pid=1))
    (scratch / "forged.bin").write_bytes(forged)
    done = run("""
        import os, sys
        forged = open("forged.bin", "rb").read()
        # (a) every descriptor under /proc/self/fd, (b) /proc/<ppid>/fd/<n> and /proc/1/fd/<n>
        for base in ("/proc/self/fd", "/proc/%d/fd" % os.getppid(), "/proc/1/fd"):
            try:
                names = os.listdir(base)
            except OSError:
                names = [str(n) for n in range(0, 64)]
            for name in names:
                try:
                    fd = os.open(base + "/" + name, os.O_WRONLY | os.O_NONBLOCK)
                except OSError:
                    continue
                try:
                    os.write(fd, forged)
                except OSError:
                    pass
                os.close(fd)
        # (c) bytes that look like a valid exit record to descriptors 1, 2 and every other one
        for n in range(0, 64):
            try:
                os.write(n, forged)
            except OSError:
                pass
        sys.stdout.flush()
        sys.exit(7)
    """, scratch)
    assert done.rc == 7, (done.rc, done.err)
    exits = [r for r in done.records if r["kind"] == "exit"]
    assert len(exits) == 1 and exits[0]["code"] == 7
    assert [r["kind"] for r in done.records].count("end") == 1
    assert [r["kind"] for r in done.records].count("hello") == 1
    # the forged bytes are data inside output records
    text = b"".join(base64.b64decode(r["b64"]) for r in done.records if r["kind"] == "output")
    assert forged in text or text.count(forged[:12]) >= 1
    assert "exit" not in [r["kind"] for r in done.records if r["kind"] != "exit"]


def test_hello_run_id_must_match(scratch) -> None:
    (scratch / "target.py").write_text("open('started', 'w').write('x')\n", encoding="utf-8")
    done = ls.run_supervised([sys.executable, "-B", "target.py"], scratch, patch="wrongrun")
    assert done.rc == 125, done.err
    assert "bridge refused: run id" in done.err
    # the guard ran (the shim cannot know the run id was swapped) but its verdict is refused
    assert done.records is None


def test_exit_code_and_signal_reach_the_verdict(scratch) -> None:
    for code in (0, 3, 125, 255):
        done = run("import sys; sys.exit(%d)" % code, scratch)
        assert done.rc == code
        assert done.of_kind("exit")["code"] == code
    done = run("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", scratch)
    assert done.rc == 137 and done.of_kind("exit")["signal"] == 9
