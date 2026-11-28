"""Regressions for the isolation review: bounded supervision and required evidence."""

from __future__ import annotations

import base64
import os
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

import _linuxiso_support as ls
from guarddrill.linuxiso import bridge, guest, landlock, receivers, seccomp, supervisor

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="the shim runs on Linux")
RUN = "a" * 32


def evidence_records():
    pairs = [
        ("hello", {"run": RUN, "pid": 7}),
        ("fds", {"open": [], "closed": []}),
        ("landlock", {"mode": "required", "abi": 3,
                      "handled": landlock.ordered(landlock.features(3).all), "applied": ["/tmp"],
                      "not_supported": [], "covered_by": {}}),
        ("seccomp", {"arch": seccomp.current_arch(),
                     "denied": list(seccomp.denied_for_arch(seccomp.current_arch())), "clone3": "ENOSYS"}),
        ("started", {"argv0": "guard"}),
        ("exit", {"code": 0, "signal": None}),
        ("end", {"records": 6}),
    ]
    return [{"v": 1, "seq": n, "kind": kind, **fields}
            for n, (kind, fields) in enumerate(pairs)]


@pytest.mark.parametrize("missing", ["all", "fds", "landlock", "seccomp"])
def test_started_requires_every_isolation_record(missing):
    reader = bridge.Reader()
    records = [r for r in evidence_records()
               if r["kind"] not in ({"fds", "landlock", "seccomp"} if missing == "all" else {missing})]
    with pytest.raises(bridge.BridgeError) as caught:
        for n, rec in enumerate(records):
            fields = {k: v for k, v in rec.items() if k not in ("v", "seq", "kind")}
            if rec["kind"] == "end":
                fields["records"] = n
            reader.feed(bridge.encode(n, rec["kind"], **fields))
    assert caught.value.code == "order"


@pytest.mark.parametrize("kind", ["fds", "landlock", "seccomp"])
@pytest.mark.parametrize("duplicate", [False, True])
def test_judge_requires_exactly_one_of_each_isolation_record(kind, duplicate):
    records = evidence_records()
    record = next(r for r in records if r["kind"] == kind)
    if duplicate:
        records.insert(4, dict(record))
    else:
        records.remove(record)
    with pytest.raises(supervisor.Refused) as caught:
        supervisor.judge(records, RUN, 0)
    assert caught.value.reason == "bridge refused: isolation evidence"


@pytest.mark.parametrize("change", ["mode", "abi", "denied"])
def test_judge_checks_landlock_mode_abi_and_expected_denials(change):
    records = evidence_records()
    land = next(r for r in records if r["kind"] == "landlock")
    sec = next(r for r in records if r["kind"] == "seccomp")
    if change == "mode":
        land.update(mode="opt-out", abi=0)
    elif change == "abi":
        land["abi"] = 0
    else:
        sec["denied"] = ["ptrace"]
    with pytest.raises(supervisor.Refused) as caught:
        supervisor.judge(records, RUN, 0)
    assert caught.value.reason == "bridge refused: isolation evidence"


@pytest.mark.parametrize("error", [OSError("read failed"), ValueError("closed stream")])
@pytest.mark.parametrize("partial", [False, True])
def test_payload_read_error_refuses_instead_of_returning_partial_bytes(error, partial):
    class Broken:
        first = partial

        def read(self, size):
            if self.first:
                self.first = False
                return b"partial"
            raise error

    with pytest.raises(supervisor.Refused) as caught:
        supervisor.read_payload(Broken())
    assert caught.value.reason == "payload unreadable"


def test_no_proc_descriptor_scan_reaches_the_actual_limit(monkeypatch):
    def no_proc(path):
        raise FileNotFoundError(path)

    def fstat(fd):
        if fd != 70000:
            raise OSError("closed")
        return SimpleNamespace()

    with monkeypatch.context() as patch:
        patch.setattr(guest.os, "listdir", no_proc)
        patch.setattr(guest.os, "sysconf", lambda name: 70010, raising=False)
        patch.setattr(guest.os, "fstat", fstat)
        found = guest._open_fds(9)
    assert found == [70000]


def test_signal_coverage_names_host_isolation_and_shim_refusal():
    coverage = landlock.COVERED_BY["SIGNAL"]
    handling = receivers.RECEIVER_HANDLING["other processes"]
    assert "host" in coverage and "deadline" in coverage and "shim" in coverage
    assert "shim" in handling and "refus" in handling and "deadline" in handling


def tiny_write_records(token, count, interval=0.0):
    reader = bridge.Reader()
    for rec in evidence_records()[:4]:
        fields = {k: v for k, v in rec.items() if k not in ("v", "seq", "kind")}
        reader.feed(bridge.encode(rec["seq"], rec["kind"], **fields))
    with tempfile.TemporaryDirectory() as folder:
        code = "import os,time\nfor _ in range(%d):\n    os.write(1, %r)\n" % (count, token)
        if interval:
            code += "    time.sleep(%r)\n" % interval
        ctx = guest.Context(["--bridge-fd", "9", "--cwd", folder, "--", sys.executable, "-B", "-c", code])
        ctx.seq = 4
        ctx.env = dict(os.environ)

        def send(kind, **fields):
            reader.feed(bridge.encode(ctx.seq, kind, **fields))
            ctx.seq += 1

        ctx.send = send
        guest.step_pipes(ctx)
        owned = list(ctx.pipes.values())
        guest.step_spawn(ctx)
        output_fds = {ctx.pipes["out_r"], ctx.pipes["err_r"]}
        read = os.read

        def tiny_read(fd, size):
            return read(fd, min(size, 1) if fd in output_fds else size)

        try:
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(guest.os, "read", tiny_read)
                guest.step_output(ctx)
                guest.step_wait(ctx)
        finally:
            if ctx.proc.poll() is None:
                ctx.proc.kill()
            ctx.proc.wait(timeout=3)
            for fd in owned:
                try:
                    os.close(fd)
                except OSError:
                    pass
    return reader.finish()


@LINUX
@settings(max_examples=10, deadline=None)
@given(token=st.binary(min_size=1, max_size=1))
def test_120000_one_byte_writes_are_coalesced_without_bridge_refusal(token):
    """Real writes and pipes; clamp each output read to one byte for the worst schedule."""
    records = tiny_write_records(token, 120000)
    outputs = [r for r in records if r["kind"] == "output"]
    assert b"".join(base64.b64decode(r["b64"]) for r in outputs) == token * 120000
    assert len(outputs) < 120000 and not any(r["truncated"] for r in outputs)
    assert records[-2]["code"] == 0


@LINUX
def test_output_record_budget_truncates_instead_of_refusing(monkeypatch):
    monkeypatch.setattr(guest, "MAX_OUTPUT_RECORDS", 8, raising=False)
    records = tiny_write_records(b"x", 20, interval=0.03)
    outputs = [r for r in records if r["kind"] == "output"]
    assert len(outputs) <= 8
    assert any(r["truncated"] for r in outputs)
    assert sum(len(base64.b64decode(r["b64"])) for r in outputs) < 20
    assert records[-2]["code"] == 0


@LINUX
def test_unreapable_supervisor_process_is_a_bounded_refusal(tmp_path):
    from test_census_launcher import _Harness

    harness = _Harness(tmp_path)
    waits = []
    kills = []

    class Unreapable:
        def wait(self, timeout=None):
            waits.append(timeout)
            raise subprocess.TimeoutExpired("bwrap", timeout)

        def kill(self):
            kills.append(True)

    spawn = harness.spawn

    def unreapable(*args, **kwargs):
        spawn(*args, **kwargs)
        return Unreapable()

    harness.spawn = unreapable
    assert harness.run() == 125
    assert harness.completed() is None
    assert harness.failure() == "isolation supervisor deadline exceeded"
    assert len(waits) == 2 and 0 <= waits[0] <= supervisor.RUN_TIMEOUT
    assert waits[1] == supervisor.REAP_TIMEOUT and len(kills) == 1


def test_judge_accepts_effective_required_mode_when_opt_out_is_ignored():
    assert supervisor.judge(evidence_records(), RUN, 0, mode="opt-out") == []


def test_judge_accepts_only_abi_zero_for_effective_opt_out():
    records = evidence_records()
    land = next(r for r in records if r["kind"] == "landlock")
    land.update(mode="opt-out", abi=0, handled=[], applied=[])
    assert supervisor.judge(records, RUN, 0, mode="opt-out") == []
    land["abi"] = 1
    with pytest.raises(supervisor.Refused, match="isolation evidence"):
        supervisor.judge(records, RUN, 0, mode="opt-out")


@LINUX
def test_detached_child_holding_stdout_does_not_hide_parent_exit():
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        (scratch / "target.py").write_text(
            "import os,time\nif os.fork() == 0:\n    os.setsid()\n    time.sleep(10)\n    os._exit(0)\n"
            "os.write(1,b'parent output')\nos._exit(0)\n", encoding="utf-8")
        start = time.monotonic()
        done = ls.run_supervised([sys.executable, "-B", "target.py"], scratch, timeout=3)
        assert done.rc == 0 and done.out == "parent output", done.err
        assert time.monotonic() - start < 2
        assert done.of_kind("exit")["code"] == 0
    finally:
        ls.remove(scratch)


@LINUX
@pytest.mark.parametrize("sig", [signal.SIGSTOP if hasattr(signal, "SIGSTOP") else 19,
                                  signal.SIGKILL if hasattr(signal, "SIGKILL") else 9,
                                  signal.SIGINT])
def test_stopped_or_signalled_shim_is_a_bounded_refusal(sig):
    ls.require_landlock()
    scratch = ls.scratch_dir()
    try:
        (scratch / "target.py").write_text(
            "import os,signal,time\nos.kill(os.getppid(), %d)\ntime.sleep(10)\n" % sig,
            encoding="utf-8")
        start = time.monotonic()
        done = ls.run_supervised([sys.executable, "-B", "target.py"], scratch,
                                 patch="deadline", timeout=3)
        assert done.rc == 125 and done.records is None, done.err
        assert time.monotonic() - start < 2
        assert ("deadline" in done.err or "bridge incomplete" in done.err), done.err
    finally:
        ls.remove(scratch)
