"""The guest shim: step order, refusal at each step, no start after a failure.

The tests run ``guest.main`` in this process with the steps that would change the process
itself (closing descriptors, ``prctl``, Landlock, seccomp) replaced by harmless stand-ins, and
the steps that start and feed the guard command left real. The effect of the real steps on a
real kernel is tested in ``test_census_landlock_real.py`` and ``test_census_seccomp_real.py``.
Marker files are created by a fixture command; every refusal test asserts that none exists.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from guarddrill.linuxiso import bridge, guest, landlock

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the shim runs on Linux")
FAILABLE = ("fds", "report-fds", "read", "prctl", "landlock", "report-landlock", "seccomp",
            "report-seccomp", "pipes", "spawn")
EXPECTED_STEPS = ("hello", "fds", "report-fds", "read", "prctl", "landlock", "report-landlock",
                  "seccomp", "report-seccomp", "pipes", "spawn", "output", "wait")


def test_step_order() -> None:
    """Requirement 10.1: thirteen steps in one fixed order."""
    assert guest.STEPS == EXPECTED_STEPS
    assert list(guest.STEP_FUNCS) == list(guest.STEPS)


def test_step_functions_run_in_the_order_of_the_steps(monkeypatch, tmp_path) -> None:
    calls: list[str] = []

    def recorder(name):
        def step(ctx):
            calls.append(name)
        return step

    for name in guest.STEPS:
        monkeypatch.setitem(guest.STEP_FUNCS, name, recorder(name))
    code = guest.main(["--bridge-fd", "9", "--", "true"])
    assert calls == list(EXPECTED_STEPS) and code == guest.REFUSED  # no exit record: default 125


def test_bad_command_line_exits_without_a_record() -> None:
    for argv in ([], ["--bridge-fd", "x", "--", "true"], ["--bridge-fd", "5"],
                 ["--bridge-fd", "1", "--", "true"], ["--mode", "maybe", "--bridge-fd", "5", "--", "a"],
                 ["--bogus", "1", "--bridge-fd", "5", "--", "a"]):
        assert guest.main(argv) == guest.REFUSED


class Run:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.marker = tmp_path / "marker"
        self.run_file = tmp_path / "run"
        self.run_file.write_text("b" * 32, encoding="utf-8")
        self.r, self.w = os.pipe()

    def command(self) -> list[str]:
        code = "open(%r, 'w').write('ran')" % str(self.marker)
        return [sys.executable, "-c", code]

    def records(self) -> list[dict]:
        os.close(self.w)
        chunks = []
        while True:
            block = os.read(self.r, 65536)
            if not block:
                break
            chunks.append(block)
        os.close(self.r)
        reader = bridge.Reader()
        reader.feed(b"".join(chunks))
        return reader.records


def _stand_ins(monkeypatch) -> None:
    def fds(ctx):
        ctx.found_fds, ctx.closed_fds = [], []

    def read(ctx):
        ctx.payload, ctx.rules, ctx.env = b"", {}, dict(os.environ)

    def prctl(ctx):
        ctx.arch = "x86_64"

    def land(ctx):
        ctx.landlock_record = {"mode": "required", "abi": 3, "handled": [], "applied": [],
                               "not_supported": [], "covered_by": {}}

    for name, func in (("fds", fds), ("read", read), ("prctl", prctl), ("landlock", land),
                       ("seccomp", lambda ctx: None)):
        monkeypatch.setitem(guest.STEP_FUNCS, name, func)


def _run(monkeypatch, tmp_path, *, fail: str | None = None, error: BaseException | None = None):
    run = Run(tmp_path)
    _stand_ins(monkeypatch)
    if fail is not None:
        original = guest.STEP_FUNCS[fail]
        raiser = error if error is not None else guest.Refuse("injected failure at " + fail)

        def failing(ctx):
            if fail == "spawn":
                monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(raiser))
                return original(ctx)
            raise raiser

        monkeypatch.setitem(guest.STEP_FUNCS, fail, failing)
    code = guest.main(["--bridge-fd", str(run.w), "--run-file", str(run.run_file), "--cwd",
                       str(tmp_path), "--", *run.command()])
    return run, code, run.records()


@linux_only
def test_a_clean_run_sends_the_records_in_order(monkeypatch, tmp_path) -> None:
    run, code, records = _run(monkeypatch, tmp_path)
    assert code == 0 and run.marker.exists()
    kinds = [r["kind"] for r in records]
    assert kinds == ["hello", "fds", "landlock", "seccomp", "started", "exit", "end"]
    assert records[-2]["code"] == 0 and records[0]["run"] == "b" * 32


@linux_only
@pytest.mark.parametrize("step", FAILABLE)
def test_each_step_failure_refuses_and_starts_nothing(monkeypatch, tmp_path, step) -> None:
    run, code, records = _run(monkeypatch, tmp_path, fail=step)
    assert code == 125
    assert not run.marker.exists()
    kinds = [r["kind"] for r in records]
    assert kinds[0] == "hello" and kinds[-2:] == ["refused", "end"]
    assert "started" not in kinds and "exit" not in kinds
    assert records[-2]["step"] == step and len(records[-2]["reason"]) <= 300


@linux_only
def test_unexpected_exception_refuses(monkeypatch, tmp_path) -> None:
    run, code, records = _run(monkeypatch, tmp_path, fail="pipes", error=RuntimeError("boom\nx"))
    assert code == 125 and not run.marker.exists()
    refused = records[-2]
    assert refused["kind"] == "refused" and refused["step"] == "pipes"
    assert "RuntimeError" in refused["reason"] and "\n" not in refused["reason"]


@linux_only
@settings(max_examples=10, deadline=None)
@given(step=st.sampled_from(FAILABLE), text=st.text(max_size=400))
def test_a_refused_step_starts_nothing(step, text) -> None:
    """Property 11."""
    import tempfile

    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as mp:
        run, code, records = _run(mp, Path(folder), fail=step, error=guest.Refuse(text))
        assert code == 125 and not run.marker.exists()
        assert records[-2]["kind"] == "refused" and records[-2]["step"] == step
        assert "\n" not in records[-2]["reason"] and len(records[-2]["reason"]) <= 300


def test_clean_reason_replaces_control_characters_and_cuts() -> None:
    assert guest.clean_reason("a\nb\x00c\x7fd") == "a b c d"
    assert len(guest.clean_reason("x" * 1000)) == 300


@linux_only
def test_output_is_cut_at_the_cap_and_payload_reaches_stdin(monkeypatch, tmp_path) -> None:
    run = Run(tmp_path)
    _stand_ins(monkeypatch)
    payload = b"payload-bytes"
    monkeypatch.setitem(guest.STEP_FUNCS, "read", lambda ctx: (
        setattr(ctx, "payload", payload), setattr(ctx, "rules", {}), setattr(ctx, "env", dict(os.environ))))
    monkeypatch.setattr(guest, "GUARD_OUTPUT_CAP", 100)
    code_text = textwrap.dedent("""
        import sys
        data = sys.stdin.buffer.read()
        sys.stdout.write(data.decode() + '|')
        sys.stdout.write('x' * 500)
        sys.stderr.write('E')
    """)
    code = guest.main(["--bridge-fd", str(run.w), "--run-file", str(run.run_file), "--cwd",
                       str(tmp_path), "--", sys.executable, "-c", code_text])
    records = run.records()
    assert code == 0
    out = b"".join(__import__("base64").b64decode(r["b64"]) for r in records
                   if r["kind"] == "output" and r["stream"] == "stdout")
    assert out.startswith(b"payload-bytes|") and len(out) == 100
    assert any(r["kind"] == "output" and r["truncated"] for r in records)
    err = b"".join(__import__("base64").b64decode(r["b64"]) for r in records
                   if r["kind"] == "output" and r["stream"] == "stderr")
    assert err == b"E"


@linux_only
def test_signal_exit_is_recorded_and_mapped(monkeypatch, tmp_path) -> None:
    run = Run(tmp_path)
    _stand_ins(monkeypatch)
    code = guest.main(["--bridge-fd", str(run.w), "--run-file", str(run.run_file), "--cwd",
                       str(tmp_path), "--", sys.executable, "-c",
                       "import os,signal; os.kill(os.getpid(), signal.SIGKILL)"])
    records = run.records()
    assert code == 128 + 9
    assert records[-2] == {"v": 1, "seq": records[-2]["seq"], "kind": "exit", "code": None,
                           "signal": 9}


@linux_only
def test_shim_imports_everything_before_landlock(tmp_path) -> None:
    """A fresh interpreter runs the steps; once the Landlock step starts, any import fails."""
    folder = str(Path(guest.__file__).parent)
    code = textwrap.dedent("""
        import json, os, sys
        sys.path.insert(0, %(folder)r)
        import guest
        hits = []

        class Tripwire:
            def find_spec(self, name, path=None, target=None):
                hits.append(name)
                raise ImportError("import after landlock: " + name)

        def fds(ctx): ctx.found_fds, ctx.closed_fds = [], []
        def read(ctx): ctx.payload, ctx.rules, ctx.env = b"", {}, dict(os.environ)
        def prctl(ctx): ctx.arch = "x86_64"
        def land(ctx):
            ctx.landlock_record = {"mode": "required", "abi": 3, "handled": [], "applied": [],
                                   "not_supported": [], "covered_by": {}}
            sys.meta_path.insert(0, Tripwire())
        for name, func in (("fds", fds), ("read", read), ("prctl", prctl), ("landlock", land),
                           ("seccomp", lambda ctx: None)):
            guest.STEP_FUNCS[name] = func
        r, w = os.pipe()
        run = %(run)r
        code = guest.main(["--bridge-fd", str(w), "--run-file", run, "--cwd", %(cwd)r, "--",
                           sys.executable, "-c", "print('ok')"])
        print(json.dumps({"code": code, "hits": hits}))
    """)
    run_file = tmp_path / "run"
    run_file.write_text("c" * 32, encoding="utf-8")
    script = code % {"folder": folder, "run": str(run_file), "cwd": str(tmp_path)}
    done = subprocess.run([sys.executable, "-I", "-B", "-c", script], capture_output=True,
                          encoding="utf-8", errors="replace", timeout=60)
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {"code": 0, "hits": []}, (result, done.stderr)


def test_shim_module_imports_only_the_standard_library_and_its_siblings() -> None:
    import ast

    tree = ast.parse(Path(guest.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "relative").split(".")[0])
    assert not names & {"guarddrill", "redrabbit"}, names
    assert landlock.MAX_ABI == 6
