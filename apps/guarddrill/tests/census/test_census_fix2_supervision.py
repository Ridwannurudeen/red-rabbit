"""Round-two regressions for honest guards, stream drainage and trusted evidence."""

from __future__ import annotations

import ast
import base64
import errno
import inspect
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import pytest

import _linuxiso_support as ls
from guarddrill import isolation, runner
from guarddrill.census import policy, receipt, runtimegate, selftest
from guarddrill.linuxiso import bridge, guest, landlock, seccomp, supervisor

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="real Linux processes and pipes")


def test_long_landlock_paths_fit_the_bridge():
    path = "/" + "runtime/" * 40
    raw = bridge.encode(0, "landlock", mode="required", abi=3,
                        handled=landlock.ordered(landlock.features(3).all), applied=[path],
                        not_supported=[], covered_by={})
    assert bridge.parse_payload(raw[4:])["applied"] == [path]


def test_path_max_cwd_and_prefixes_fit_one_landlock_record():
    from guarddrill import isolate

    long_paths = ["/" + (letter * 4094) for letter in "abc"]  # cwd, sys.prefix, base_prefix
    applied = sorted({*isolate.READ_ONLY_SYSTEM, *isolate.ETC_ENTRIES, "/tmp", *long_paths})
    raw = bridge.encode(0, "landlock", mode="required", abi=3,
                        handled=landlock.ordered(landlock.features(3).all), applied=applied,
                        not_supported=[], covered_by={})
    assert bridge.parse_payload(raw[4:])["applied"] == applied


@LINUX
@pytest.mark.parametrize("backend", ["isolate", "census"])
def test_long_cwd_keeps_an_honest_verdict(backend):
    from test_census_launch_real import _env, _layout

    ls.require_landlock()
    base = ls.scratch_dir("rrf2-")
    try:
        pol = _layout(base)
        cwd = base / "work/C01-tmp" / ("a" * 100) / ("b" * 100) / ("c" * 40)
        cwd.mkdir(parents=True)
        assert len(str(cwd)) > 250
        command = ["/usr/bin/python3", "-B", "-c", "print('HONEST_OK')"]
        done = (ls.run_guard(command, cwd) if backend == "isolate" else
                ls.run_census(command, cwd, policy=pol, env=_env(base)))
        assert done.rc == 0 and done.out == "HONEST_OK\n", done.err
        if backend == "census":
            assert done.completion is not None and done.completion.terminal_exit == 0
    finally:
        ls.remove(base)


@LINUX
def test_long_python_prefix_keeps_an_honest_verdict():
    ls.require_landlock()
    base = ls.scratch_dir("rrf2-")
    try:
        prefix = base / ("a" * 100) / ("b" * 100) / ("c" * 40)
        (prefix / "bin").mkdir(parents=True)
        python = prefix / "bin/python3"
        python.symlink_to("/usr/bin/python3")
        (prefix / "pyvenv.cfg").write_text(
            "home = /usr/bin\ninclude-system-site-packages = false\n", encoding="utf-8")
        control = subprocess.run([str(python), "-B", "-c", "import sys; print(sys.prefix)"],
                                 capture_output=True, text=True, check=True)
        assert control.stdout.strip() == str(prefix) and len(str(prefix)) > 250
        done = subprocess.run([str(python), "-B", ls.ISOLATE, "--backend", "bwrap", "--",
                               "/usr/bin/python3", "-B", "-c", "print('HONEST_PREFIX_OK')"],
                              cwd=base, capture_output=True, text=True, timeout=10)
        assert done.returncode == 0 and done.stdout == "HONEST_PREFIX_OK\n", done.stderr
    finally:
        ls.remove(base)


@LINUX
@pytest.mark.parametrize("backend", ["isolate", "census"])
@pytest.mark.parametrize("language", ["shell", "python"])
def test_group_cleanup_cannot_signal_the_shim(backend, language):
    from test_census_launch_real import _env, _layout

    ls.require_landlock()
    base = ls.scratch_dir("rrf2-")
    try:
        pol = _layout(base)
        cwd = base / "work/C01-tmp/wt"
        cwd.mkdir()
        if language == "shell":
            command = ["/bin/sh", "-c", "trap '' TERM; sleep 10 & kill -TERM 0; exit 2"]
        else:
            command = ["/usr/bin/python3", "-c", "import os,signal; "
                       "signal.signal(signal.SIGTERM,signal.SIG_IGN); "
                       "os.killpg(0,signal.SIGTERM); os._exit(2)"]
        done = (ls.run_guard(command, cwd, timeout=5) if backend == "isolate" else
                ls.run_census(command, cwd, policy=pol, env=_env(base), timeout=5))
        assert done.rc == 2, done.err
        if backend == "census":
            assert done.completion is not None and done.completion.terminal_exit == 2
    finally:
        ls.remove(base)


def output_context(tmp_path, code):
    ctx = guest.Context(["--bridge-fd", "9", "--cwd", str(tmp_path), "--",
                         sys.executable, "-B", "-c", code])
    ctx.env = dict(os.environ)
    records = []
    ctx.send = lambda kind, **fields: records.append({"kind": kind, **fields})
    guest.step_pipes(ctx)
    guest.step_spawn(ctx)
    return ctx, records


@LINUX
def test_finite_queued_output_drains_to_eof_after_slow_reads(tmp_path, monkeypatch):
    ctx, records = output_context(tmp_path, "import os; os.write(1,b'x'*256)")
    os.waitid(os.P_PID, ctx.proc.pid, os.WEXITED | os.WNOWAIT)
    out_fd = ctx.pipes["out_r"]
    read = os.read

    def slow_read(fd, size):
        if fd == out_fd:
            time.sleep(0.002)
            size = 1
        return read(fd, size)

    with monkeypatch.context() as patch:
        patch.setattr(guest.os, "read", slow_read)
        guest.step_output(ctx)
    guest.step_wait(ctx)
    outputs = [r for r in records if r["kind"] == "output"]
    assert b"".join(base64.b64decode(r["b64"]) for r in outputs) == b"x" * 256
    assert not any(r["truncated"] for r in outputs)


@LINUX
def test_live_descendant_output_cutoff_is_reported_as_truncated():
    ls.require_landlock()
    base = ls.scratch_dir("rrf2-")
    try:
        (base / "target.py").write_text(
            "import os,time\nif os.fork()==0:\n os.setsid()\n"
            " while True:\n  os.write(1,b'x'*4096)\n  time.sleep(.01)\n"
            "time.sleep(.02)\nos._exit(0)\n", encoding="utf-8")
        done = ls.run_supervised([sys.executable, "-B", "target.py"], base, timeout=5)
        assert done.rc == 0, done.err
        assert any(r["truncated"] for r in done.records if r["kind"] == "output")
    finally:
        ls.remove(base)


def test_no_proc_fd_cleanup_scans_the_descriptor_range_once(monkeypatch):
    scans, opened = [], {30}
    ctx = SimpleNamespace(bridge_fd=9)

    def scan(fd):
        scans.append(fd)
        return sorted(opened)

    def close(fd):
        opened.discard(fd)

    def fstat(fd):
        if fd not in opened:
            raise OSError(errno.EBADF, "closed")
        return SimpleNamespace()

    with monkeypatch.context() as patch:
        patch.setattr(guest, "_open_fds", scan)
        patch.setattr(guest.os, "O_CLOEXEC", 0, raising=False)
        patch.setattr(guest.os, "open", lambda *a: 12)
        patch.setattr(guest.os, "dup2", lambda *a, **kw: None)
        patch.setattr(guest.os, "close", close)
        patch.setattr(guest.os, "fstat", fstat)
        guest.step_fds(ctx)
    assert scans == [9]
    assert ctx.found_fds == ctx.closed_fds == [30] and not opened


@LINUX
def test_refusal_teardown_kills_the_guard_process_group(monkeypatch):
    groups = []
    proc = SimpleNamespace(pid=7890, poll=lambda: None, kill=lambda: None,
                           wait=lambda **kw: 0)
    monkeypatch.setattr(guest.os, "killpg", lambda pid, sig: groups.append((pid, sig)), raising=False)
    guest._kill_guard(SimpleNamespace(proc=proc))
    assert groups == [(7890, signal.SIGKILL)]


@LINUX
def test_pidfd_enosys_still_supervises_output_and_parent_exit(tmp_path, monkeypatch):
    ctx, records = output_context(tmp_path, "print('OLD_KERNEL_OK')")

    def unavailable(pid):
        raise OSError(errno.ENOSYS, "pidfd_open unavailable")

    monkeypatch.setattr(guest.os, "pidfd_open", unavailable)
    try:
        guest.step_output(ctx)
        guest.step_wait(ctx)
        assert b"".join(base64.b64decode(r["b64"]) for r in records
                        if r["kind"] == "output") == b"OLD_KERNEL_OK\n"
        assert records[-2]["code"] == 0
    finally:
        if ctx.proc.poll() is None:
            ctx.proc.kill()
        ctx.proc.wait(timeout=3)


@LINUX
def test_pidfd_failure_closes_every_owned_pipe(tmp_path, monkeypatch):
    ctx, _ = output_context(tmp_path, "print('done')")
    owned = list(ctx.pipes.values())

    def unavailable(pid):
        raise OSError(errno.EMFILE, "no pidfd")

    monkeypatch.setattr(guest.os, "pidfd_open", unavailable)
    try:
        with pytest.raises(OSError, match="no pidfd"):
            guest.step_output(ctx)
        remaining = []
        for fd in owned:
            try:
                os.fstat(fd)
            except OSError as error:
                assert error.errno == errno.EBADF
            else:
                remaining.append(fd)
        assert remaining == []
    finally:
        if ctx.proc.poll() is None:
            ctx.proc.kill()
        ctx.proc.wait(timeout=3)
        for fd in owned:
            try:
                os.close(fd)
            except OSError:
                pass


@pytest.mark.parametrize("options", [["--chdir"], ["--proc"], ["--tmpfs"], ["--dev"],
                                   ["--unsetenv"], ["--bind-fd"], ["--bind-fd", "7"],
                                   ["--ro-bind-fd"], ["--ro-bind-fd", "7"]])
def test_truncated_rule_options_are_closed_refusals(options):
    with pytest.raises(supervisor.Refused, match="cannot derive the rules"):
        supervisor.rules_from_options(options)


def valid_records():
    from test_census_supervision_fix import evidence_records

    records = evidence_records()
    next(r for r in records if r["kind"] == "landlock").update(
        handled=landlock.ordered(landlock.features(3).all), applied=["/tmp", "/usr"])
    next(r for r in records if r["kind"] == "seccomp")["arch"] = seccomp.current_arch()
    return records


@pytest.mark.parametrize("gap", ["open-fds", "wrong-arch", "empty-handled", "missing-base-right",
                               "empty-applied", "no-private-tmp"])
def test_judge_rejects_incomplete_or_foreign_isolation_evidence(gap):
    records = valid_records()
    land = next(r for r in records if r["kind"] == "landlock")
    if gap == "open-fds":
        next(r for r in records if r["kind"] == "fds")["open"] = [70000]
    elif gap == "wrong-arch":
        next(r for r in records if r["kind"] == "seccomp")["arch"] = "wrong-architecture"
    elif gap == "empty-handled":
        land["handled"] = []
    elif gap == "missing-base-right":
        land["handled"].remove("READ_FILE")
    elif gap == "empty-applied":
        land["applied"] = []
    else:
        land["applied"] = ["/usr"]
    with pytest.raises(supervisor.Refused, match="isolation evidence"):
        supervisor.judge(records, "a" * 32, 0)


def test_selftest_requires_the_bridge_digest(tmp_path, monkeypatch):
    pol = policy.build_policy("C01", tmp_path / "work", tmp_path / "private", tmp_path / "repo",
                              {}, host_tmp=tmp_path, import_root=tmp_path / "imports")
    monkeypatch.setattr(isolation, "current_platform", lambda: "linux")

    def fake_run(argv, cwd, timeout):
        directory = argv[argv.index("--receipt-dir") + 1]
        nonce = argv[argv.index("--receipt-nonce") + 1]
        identity = argv[argv.index("--receipt-identity") + 1]
        receipt.publish(directory, nonce, receipt.policy_digest(pol.to_json()), identity,
                        receipt.STATUS_COMPLETED, 0, True)
        return json.dumps({name: "failed" for name in isolation.ATTEMPTS}), "", 0, False

    state = selftest.run_self_test(pol, run_bounded=fake_run)
    assert state.self_test == isolation.SELF_TEST_FAILED and state.prefix == ()
    assert "no trusted completion" in state.self_test_reason


def test_plain_launcher_reason_keeps_the_supervisor_diagnostic():
    text = "census-launcher: landlock required but unavailable\n"
    assert isolation.launcher_reason(text, 125) == text.strip()


@LINUX
def test_supervisor_does_not_inherit_a_second_stderr_descriptor(tmp_path):
    from test_census_launcher import _Harness

    harness = _Harness(tmp_path)
    assert harness.run() == 0
    assert harness.seen["stderr"] not in harness.seen["pass_fds"]


@LINUX
def test_supervisor_closes_each_reader_once(tmp_path, monkeypatch):
    from test_census_launcher import _Harness

    harness = _Harness(tmp_path)
    pipe, close = os.pipe, supervisor._close
    readers, closed = [], []

    def record_pipe():
        r, w = pipe()
        readers.append(r)
        return r, w

    def record_close(fd):
        closed.append(fd)
        close(fd)

    with monkeypatch.context() as patch:
        patch.setattr(supervisor.os, "pipe", record_pipe)
        patch.setattr(supervisor, "_close", record_close)
        assert harness.run() == 0
    assert len(readers) == 3
    assert [closed.count(fd) for fd in readers] == [1, 1, 1]


@LINUX
def test_clean_eof_has_a_bounded_teardown_grace(tmp_path, monkeypatch):
    from test_census_launcher import _Harness

    harness = _Harness(tmp_path)
    selector_factory = supervisor.selectors.DefaultSelector
    expired, waits = [], []
    spawn = harness.spawn

    def late_selector():
        selector = selector_factory()
        close = selector.close

        def finish():
            close()
            expired.append(True)

        selector.close = finish
        return selector

    def late_wait(*a, **kw):
        proc = spawn(*a, **kw)

        def wait(timeout=None):
            waits.append(timeout)
            if timeout < supervisor.REAP_TIMEOUT:
                raise subprocess.TimeoutExpired("bwrap", timeout)
            return 0

        proc.wait = wait
        return proc

    harness.spawn = late_wait
    monkeypatch.setattr(supervisor.selectors, "DefaultSelector", late_selector)
    monkeypatch.setattr(supervisor.time, "monotonic", lambda: 10000 if expired else 0)
    assert harness.run() == 0, harness.failure()
    assert waits == [supervisor.REAP_TIMEOUT]


def test_default_supervisor_budget_covers_the_supported_caller_limit():
    assert supervisor.RUN_TIMEOUT >= 3600


@LINUX
def test_explicit_supervisor_timeout_is_used(tmp_path, monkeypatch):
    from test_census_launcher import _Harness

    harness = _Harness(tmp_path)
    waits = []
    spawn = harness.spawn

    def timed_spawn(*a, **kw):
        proc = spawn(*a, **kw)
        proc.wait = lambda timeout=None: waits.append(timeout) or 0
        return proc

    harness.spawn = timed_spawn
    monkeypatch.setattr(supervisor.time, "monotonic", lambda: 100)
    assert harness.run(timeout=120) == 0
    assert waits == [120]


@pytest.mark.parametrize("backend", ["isolate", "census"])
def test_runner_forwards_the_caller_timeout(tmp_path, backend):
    prefix = (isolation.launcher_prefix("bwrap") if backend == "isolate" else
              (sys.executable, "-P", "-m", "guarddrill.census.launcher", "--policy-json", "{}", "--"))
    context = runner._make_context(tmp_path, 120, prefix)
    passed = context.launcher_prefix
    assert passed[passed.index("--timeout") + 1] == "120"
    assert passed[-1] == "--"


def test_runner_forwards_only_the_explicit_synthetic_credential_names(tmp_path):
    prefix = isolation.launcher_prefix("bwrap")
    context = runner._make_context(tmp_path, 120, prefix, credential_env=("CUSTOM_TOKEN",))
    passed = context.launcher_prefix
    assert passed[passed.index("--credential-env") + 1] == "CUSTOM_TOKEN"


@pytest.mark.parametrize("timeout", [120, None])
def test_receipt_adapter_keeps_the_caller_timeout(tmp_path, timeout):
    from redrabbit.gateapi import GateContext

    pol = policy.build_policy("C01", tmp_path / "work", tmp_path / "private", tmp_path / "repo",
                              {}, host_tmp=tmp_path, import_root=tmp_path / "imports")
    seen = []

    class Inner:
        name = "hook-replay"

        def run(self, context, rabbit):
            seen.append(context.launcher_prefix)
            return SimpleNamespace(detail={}, commands=[], verdict="DID_NOT_RUN", exit_code=None,
                                   duration_seconds=0, durations=[], stdout_excerpt="", stderr_excerpt="")

    context = GateContext(guard_root=tmp_path, timeout=timeout, launcher_prefix=("launcher", "--"))
    runtimegate.ReceiptGate(Inner(), pol).run(context, SimpleNamespace(rabbit_id="r"))
    if timeout is None:
        assert "--timeout" not in seen[0]
    else:
        assert seen[0][seen[0].index("--timeout") + 1] == "120"
    directory = seen[0][seen[0].index("--receipt-dir") + 1]
    assert not os.path.exists(directory)


@LINUX
@pytest.mark.parametrize("module,function,call,result_key", [
    ("test_census_landlock_real", "test_guard_holds_only_its_own_pipes", "run_python", "inherited"),
    ("test_census_bridge_real", "test_bridge_end_is_not_inherited_by_the_guard", "run", "open_above_2"),
    ("test_census_receivers_real", "test_inherited_socket_is_not_reachable", "hostile", "open_fds"),
])
def test_each_real_descriptor_scanner_detects_fd_4096(module, function, call, result_key, monkeypatch):
    import importlib
    import resource

    mod = importlib.import_module(module)
    source = ast.parse(inspect.getsource(getattr(mod, function)))
    captured = next(node.args[0] for node in ast.walk(source)
                    if isinstance(node, ast.Call) and node.args and
                    ((isinstance(node.func, ast.Name) and node.func.id == call) or
                     (isinstance(node.func, ast.Attribute) and node.func.attr == call)))
    code = eval(compile(ast.Expression(captured), "<guard-source>", "eval"), mod.__dict__)
    printed = []
    real_fstat = os.fstat

    def fstat(fd):
        if fd <= 2:
            return real_fstat(fd)
        if fd == 4096:
            return real_fstat(0)
        raise OSError(errno.EBADF, "closed")

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", fstat)
        patch.setattr(resource, "getrlimit", lambda which: (5000, 5000))
        if call == "hostile":
            code = mod.PREAMBLE + textwrap.dedent(code)
        namespace = {"print": lambda text: printed.append(json.loads(text))}
        exec(compile(textwrap.dedent(code), "<guard-scanner>", "exec"), namespace)
    assert printed[-1][result_key] == [4096]
