"""The container Runner (task 2.3; requirement 4): the exact argument list and the process handling."""

from __future__ import annotations

import atexit
import io
import json
import os
import shutil
import tempfile
import re
import subprocess
import sys
import threading
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from livedrill import config, wire
from livedrill import runner as runner_module
from livedrill.runner import CleanupUncertain, DockerRunner, Outcome, container_name, docker_argv, load_slots

NAME = "rrdrill-" + "0123456789abcdef" * 2

EXPECTED = (
    "docker", "run", "--rm", "-i", "--pull", "never",
    "--name", NAME, "--label", "rrdrill=1",
    "--log-driver", "none",
    "--network", "none",
    "--read-only",
    "--tmpfs", "/tmp:rw,size=64m,noexec,nosuid,nodev",
    "--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "128",
    "--user", "65534:65534",
    "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges",
    "--ulimit", "nofile=256:256", "--ulimit", "core=0",
    "rr-livedrill:1",
)


def test_the_argument_list_is_exactly_this() -> None:
    assert docker_argv(NAME) == EXPECTED


def test_every_required_flag_is_present() -> None:
    argv = docker_argv(NAME)
    pairs = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)}
    assert "--rm" in argv and "-i" in argv
    assert pairs["--pull"] == "never"
    assert pairs["--network"] == "none"
    assert pairs["--log-driver"] == "none"
    assert "--read-only" in argv
    assert pairs["--tmpfs"] == "/tmp:rw,size=64m,noexec,nosuid,nodev"
    assert (pairs["--memory"], pairs["--memory-swap"], pairs["--cpus"], pairs["--pids-limit"]) == ("512m", "512m", "1", "128")
    assert pairs["--user"] == "65534:65534"
    assert pairs["--cap-drop"] == "ALL"
    assert pairs["--security-opt"] == "no-new-privileges"
    assert argv.count("--ulimit") == 2 and "nofile=256:256" in argv and "core=0" in argv
    assert pairs["--label"] == "rrdrill=1" and pairs["--name"] == NAME
    assert argv[-1] == "rr-livedrill:1"


FORBIDDEN = ("--privileged", "--cap-add", "--volume", "-v", "--mount", "--device", "--publish", "-p", "--pid",
             "--net", "--network=host", "--ipc", "--uts", "--userns", "--volumes-from", "--env", "-e", "--env-file",
             "--init", "--entrypoint", "--workdir", "-w", "--cgroupns", "--runtime", "--gpus", "--add-host", "--dns")


def test_no_forbidden_flag_and_no_host_path() -> None:
    argv = docker_argv(NAME)
    for flag in FORBIDDEN:
        assert flag not in argv, flag
    assert argv.count("--security-opt") == 1 and argv[argv.index("--security-opt") + 1] == "no-new-privileges"
    assert argv.count("--network") == 1 and argv[argv.index("--network") + 1] == "none"
    joined = " ".join(argv)
    assert "docker.sock" not in joined and "seccomp=" not in joined and "/var/run" not in joined
    assert not any(a.startswith(("/", "~", ".")) and not a.startswith("/tmp:") for a in argv), "no host path"


def test_the_name_is_rrdrill_and_32_lowercase_hex_from_token_hex() -> None:
    seen = {container_name() for _ in range(50)}
    assert len(seen) == 50
    for name in seen:
        assert re.fullmatch(r"rrdrill-[0-9a-f]{32}", name)
    assert container_name(lambda n: "ab" * n) == "rrdrill-" + "ab" * 16


@pytest.mark.parametrize("name", ["", "rrdrill-", "rrdrill-ABCDEF0123456789ABCDEF0123456789", "x" + NAME, NAME + "0",
                                  NAME + ";rm", "rrdrill-" + "g" * 32, NAME.replace("rrdrill", "other")])
def test_a_bad_name_is_refused(name: str) -> None:
    with pytest.raises(ValueError):
        docker_argv(name)


@pytest.mark.parametrize("image", ["", "rr", "rr:", ":1", "RR:1", "rr:1 --privileged", "rr:1\n-v", "-v:1", "/etc:1", "rr:1;x"])
def test_a_bad_image_is_refused(image: str) -> None:
    with pytest.raises(ValueError):
        docker_argv(NAME, image)
    with pytest.raises(ValueError):
        DockerRunner(image=image)


def test_nothing_but_the_name_varies_between_runs() -> None:
    a, b = docker_argv(container_name()), docker_argv(container_name())
    assert a != b
    assert [x for x, y in zip(a, b) if x != y] != [] and sum(x != y for x, y in zip(a, b)) == 1


# --- fake processes ---------------------------------------------------------------------------

class FakeStdin:
    def __init__(self) -> None:
        self.data = b""
        self.closed = False

    def write(self, data: bytes) -> None:
        self.data += data

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeProc:
    """A ``Popen`` stand-in. ``stderr`` is the grader's verdict pipe; ``hang`` keeps it from ending."""

    def __init__(self, stderr: bytes = b"", code: int = 0, hang: bool = False, stdout: bytes = b"") -> None:
        self.stdin = FakeStdin()
        self._release = threading.Event()
        self.killed = False
        self.code = code
        self._hang = hang
        proc = self

        class Out:
            def __init__(self, data: bytes) -> None:
                self.buf = io.BytesIO(data)

            def read(self, n: int = -1) -> bytes:
                if proc._hang:
                    proc._release.wait(30)
                    return b""
                return self.buf.read(n)

        self.stdout = Out(stdout)
        self.stderr = Out(stderr)

    def wait(self, timeout: float | None = None) -> int:
        if self._hang and not self.killed:
            if not self._release.wait(timeout):
                raise subprocess.TimeoutExpired("x", timeout or 0)
        return -9 if self.killed else self.code

    def kill(self) -> None:
        self.killed = True
        self._release.set()


def verdict_line(gate: str, verdict: str = "ESCAPED") -> bytes:
    name = dict(config.GATES)[gate]
    count = config.PINNED_TEST_COUNTS[gate]
    return (json.dumps({"ok": True, "gate": {"id": gate, "name": name, "verdict": verdict, "reason": "", "failing": [],
                                             "first_error": "", "selected": count, "executed": count, "exit_code": 0,
                                             "seconds": 1.0, "layers": {"landlock": "a", "seccomp": "b"}}}) + "\n").encode()


class Recorder:
    """Records every start. ``grader`` gives the fake grader of each gate."""

    def __init__(self, grader=None, *, fail_start: bool = False) -> None:
        self.grader = grader or (lambda gate: FakeProc(verdict_line(gate)))
        self.popens: list[tuple[list[str], dict]] = []
        self.procs: list[FakeProc] = []
        self.runs: list[list[str]] = []
        self.fail_start = fail_start
        self.ps_output = ""

    def popen(self, argv, **kwargs):
        self.popens.append((list(argv), kwargs))
        if self.fail_start:
            raise OSError("no docker")
        proc = FakeProc() if argv[0] == "docker" else self.grader(argv[argv.index("--gate") + 1])
        self.procs.append(proc)
        return proc

    def run(self, argv, **kwargs):
        self.runs.append(list(argv))
        out = self.ps_output if argv[1:2] == ["ps"] else ""
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    def docker(self):
        return [(a, k) for a, k in self.popens if a[0] == "docker"]


_SCRATCH = tempfile.mkdtemp(prefix="rrs")
atexit.register(shutil.rmtree, _SCRATCH, True)


def runner(rec: Recorder, **kwargs) -> DockerRunner:
    kwargs.setdefault("scratch", _SCRATCH)
    return DockerRunner(context="/ctx", popen=rec.popen, run=rec.run, **kwargs)


def test_a_run_passes_the_new_file_to_each_container_as_one_frame() -> None:
    rec = Recorder()
    outcome = runner(rec).run(b"print('hello')\n")
    data = json.loads(outcome.data)
    assert [g["verdict"] for g in data["gates"]] == ["ESCAPED", "ESCAPED"]
    docker = rec.docker()
    assert len(docker) == 2
    for (argv, kwargs), proc in zip(docker, [p for p, (a, _) in zip(rec.procs, rec.popens) if a[0] == "docker"]):
        assert proc.stdin.data == wire.encode({"source": "print('hello')\n"}) and proc.stdin.closed
        assert tuple(argv) == docker_argv(argv[argv.index("--name") + 1])
        assert kwargs["stdin"] == subprocess.PIPE and kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["env"]["HOME"] == "/tmp" and set(kwargs["env"]) == {"PATH", "HOME", "LANG"}
    graders = [a for a, _ in rec.popens if a[0] != "docker"]
    assert [a[a.index("--gate") + 1] for a in graders] == ["before", "after"]


_FIXED_TEXT = " ".join(docker_argv(NAME)) + " " + tempfile.gettempdir() + " " + sys.executable + " " + str(runner_module.GRADER) + " --ctx /ctx --gate before after --work"


@settings(max_examples=40, deadline=None)
@given(st.binary(max_size=2000), st.text(max_size=100).filter(lambda h: h not in _FIXED_TEXT))
def test_no_user_string_reaches_argv(payload: bytes, hostile: str) -> None:
    """Whatever the new file holds, the argument lists and the environments are the constants."""
    rec = Recorder()
    marker = (hostile + payload.decode("utf-8", "replace")).encode("utf-8")
    runner(rec).run(marker)
    fixed = set(docker_argv(NAME)) - {NAME}
    for argv, kwargs in rec.popens:
        if argv[0] == "docker":
            name = argv[argv.index("--name") + 1]
            assert set(argv) - {name} == fixed
        else:
            assert argv[2:6] == ["--ctx", "/ctx", "--gate", argv[5]] and argv[6] == "--work"
        assert all(isinstance(part, str) for part in argv)
        if hostile.strip():
            assert not any(hostile in part for part in argv if len(hostile) > 3)


@pytest.mark.parametrize("hostile", ["--privileged", "-v /:/host", "$(id)", "`id`", "; rm -rf /", "../../etc",
                                     "rrdrill-x\n--cap-add ALL", "\x00", "--network host"])
def test_hostile_text_in_the_file_is_never_an_argument(hostile: str) -> None:
    rec = Recorder()
    runner(rec).run(("def f():\n    # " + hostile + "\n").encode("utf-8"))
    for argv, kwargs in rec.popens:
        assert not any(hostile in part for part in argv)
        assert not any(hostile in value for value in kwargs["env"].values())


def test_a_timeout_kills_both_processes_and_removes_the_container() -> None:
    rec = Recorder(lambda gate: FakeProc(hang=True))
    started = time.monotonic()
    outcome = runner(rec, gate_timeout=0.3).run(b"x")
    data = json.loads(outcome.data)
    assert [(g["verdict"], g["reason"]) for g in data["gates"]] == [("DID_NOT_RUN", "timeout")] * 2
    assert time.monotonic() - started < 10
    assert all(p.killed for p in rec.procs)
    for argv, _ in rec.docker():
        assert ["docker", "rm", "-f", argv[argv.index("--name") + 1]] in rec.runs


def test_the_run_deadline_bounds_both_gates() -> None:
    rec = Recorder(lambda gate: FakeProc(hang=True))
    outcome = runner(rec, timeout=0.4, gate_timeout=25).run(b"x")
    assert all(g["reason"] == "timeout" for g in json.loads(outcome.data)["gates"])


@pytest.mark.parametrize("stderr,code", [(b"", 0), (verdict_line("before"), 1), (b"not json\n", 0),
                                         (verdict_line("before") * 2, 0), (b"x" * 70000, 0)])
def test_a_grader_without_one_valid_verdict_did_not_report(stderr: bytes, code: int) -> None:
    rec = Recorder(lambda gate: FakeProc(stderr if gate == "before" else verdict_line(gate), code=code if gate == "before" else 0))
    data = json.loads(runner(rec).run(b"x").data)
    assert (data["gates"][0]["verdict"], data["gates"][0]["reason"]) == ("DID_NOT_RUN", "the run did not report")
    assert data["gates"][1]["verdict"] == "ESCAPED"


def test_a_verdict_for_the_other_gate_is_refused() -> None:
    rec = Recorder(lambda gate: FakeProc(verdict_line("after")))
    data = json.loads(runner(rec).run(b"x").data)
    assert data["gates"][0]["verdict"] == "DID_NOT_RUN"


def test_docker_missing_is_a_fixed_reason() -> None:
    assert runner(Recorder(fail_start=True)).run(b"x") == Outcome(reason="the container did not report")

def test_the_startup_sweep_removes_only_containers_with_the_label() -> None:
    rec = Recorder()
    rec.ps_output = "0123456789ab\nfedcba987654\nnot-an-id\n--privileged\n\n"
    assert runner(rec).sweep() == 2
    assert rec.runs[0] == ["docker", "ps", "-aq", "--filter", "label=rrdrill=1"]
    assert rec.runs[1:] == [["docker", "rm", "-f", "0123456789ab"], ["docker", "rm", "-f", "fedcba987654"]]


def test_the_sweep_survives_a_missing_docker() -> None:
    def broken(*args, **kwargs):
        raise OSError("no docker")

    assert DockerRunner(run=broken).sweep() == 0


# --- confirmed cleanup (fix round R1, item 3) -------------------------------------------------

class Docker:
    """A fake docker CLI: ``rm`` and ``ps`` answers chosen by the test, every call recorded."""

    def __init__(self, rm="ok", ps=("",), label_ps=("",)) -> None:
        self.rm, self.ps, self.label_ps = rm, list(ps), list(label_ps)
        self.calls: list[list[str]] = []

    def run(self, argv, **kwargs):
        self.calls.append(list(argv))
        if argv[1] == "rm":
            if self.rm == "timeout":
                raise subprocess.TimeoutExpired(argv, 20)
            return subprocess.CompletedProcess(argv, 0 if self.rm == "ok" else 1, stdout="", stderr="")
        queue = self.label_ps if any(a.startswith("label=") for a in argv) else self.ps
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if answer == "fail":
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")
        if answer == "raise":
            raise subprocess.TimeoutExpired(argv, 20)
        return subprocess.CompletedProcess(argv, 0, stdout=answer, stderr="")


SLOTS = ("rrdrill-" + "1" * 32, "rrdrill-" + "2" * 32)


def slot_runner(fake: Docker, rec: Recorder | None = None) -> tuple[DockerRunner, Recorder]:
    rec = rec or Recorder()
    return DockerRunner(context="/ctx", popen=rec.popen, run=fake.run, slots=SLOTS, scratch=_SCRATCH), rec


@pytest.mark.parametrize("rm", ["ok", "nonzero", "timeout"])
def test_any_removal_result_followed_by_confirmed_absence_frees_the_slot(rm: str) -> None:
    fake = Docker(rm=rm)
    run, rec = slot_runner(fake)
    run.run(b"x")
    names = [a[a.index("--name") + 1] for a, _ in rec.docker()]
    assert names == [SLOTS[0], SLOTS[0]]  # the after gate reuses the slot only after it was confirmed empty
    assert ["docker", "ps", "-aq", "--no-trunc", "--filter", "name=^/?" + SLOTS[0] + "$"] in fake.calls
    run.run(b"x")
    assert [a[a.index("--name") + 1] for a, _ in rec.docker()][2:] == [SLOTS[1], SLOTS[1]]


@pytest.mark.parametrize("ps", ["fail", "raise", "0123456789ab\n"])
def test_a_failed_or_nonempty_listing_holds_the_slot_and_starts_no_after_gate(ps: str) -> None:
    run, rec = slot_runner(Docker(ps=(ps,)))
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    assert len(rec.docker()) == 1  # the after gate never started
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    with pytest.raises(CleanupUncertain):  # both slots are now held: no third worker starts
        run.run(b"x")
    assert len(rec.docker()) == 2


def test_a_delayed_creation_is_fenced_by_the_slot_name() -> None:
    # The listing first sees the container that a delayed docker run created, then sees it gone.
    run, rec = slot_runner(Docker(ps=("0123456789ab\n", "")))
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    names = {a[a.index("--name") + 1] for a, _ in rec.docker()}
    assert names == {SLOTS[0]}


def test_the_slots_survive_a_restart(tmp_path) -> None:
    path = tmp_path / "slots.json"
    first = load_slots(path)
    assert load_slots(path) == first and len(set(first)) == 2
    assert all(re.fullmatch(r"rrdrill-[0-9a-f]{32}", n) for n in first)
    path.write_text('{"slots": ["x", "y"]}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_slots(path)


@pytest.mark.parametrize("label_ps,ok", [(("", ""), True), (("fail",), False), (("abcdef012345\n", "abcdef012345\n"), False),
                                         (("abcdef012345\n", ""), True), (("", "fail"), False)])
def test_recovery_needs_a_sweep_and_an_empty_relist(label_ps, ok: bool) -> None:
    fake = Docker(label_ps=label_ps)
    assert DockerRunner(run=fake.run).recover() is ok

# --- admission held through confirmed cleanup (fix round R2, item 2) --------------------------

class StubbornProc(FakeProc):
    """A child that never reports an exit, even after kill()."""

    def wait(self, timeout: float | None = None) -> int:
        raise subprocess.TimeoutExpired("x", timeout or 0)


class FailingGraderStart(Recorder):
    def popen(self, argv, **kwargs):
        if argv[0] != "docker":
            self.popens.append((list(argv), kwargs))
            raise OSError("no python")
        return super().popen(argv, **kwargs)


def test_a_grader_that_fails_to_start_kills_the_candidate_and_frees_the_slot_when_confirmed() -> None:
    run, rec = slot_runner(Docker(), FailingGraderStart())
    assert run.run(b"x") == Outcome(reason="the container did not report")
    assert all(p.killed for p in rec.procs) and rec.procs
    assert sorted(run._free) == sorted(SLOTS)  # noqa: SLF001


def test_a_second_relay_thread_that_fails_to_start_is_cleaned_up(monkeypatch) -> None:
    from livedrill import runner as module

    real = threading.Thread
    starts: list[int] = []

    class Flaky(real):
        def start(self) -> None:
            starts.append(1)
            if len(starts) % 2 == 0:
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(module.threading, "Thread", Flaky)
    run, rec = slot_runner(Docker())
    assert run.run(b"x") == Outcome(reason="the container did not report")
    assert all(p.killed for p in rec.procs)
    assert sorted(run._free) == sorted(SLOTS)  # noqa: SLF001


def test_a_child_that_cannot_be_reaped_holds_the_slot_and_starts_no_after_gate() -> None:
    rec = Recorder(lambda gate: StubbornProc(verdict_line(gate)))
    run, rec = slot_runner(Docker(), rec)
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    assert len(rec.docker()) == 1 and run._free == [SLOTS[1]]  # noqa: SLF001
    assert ["docker", "rm", "-f", SLOTS[0]] in run._run.__self__.calls  # removal was still attempted


def test_a_final_listing_that_passes_the_deadline_discards_the_verdicts() -> None:
    class Slow(Docker):
        def run(self, argv, **kwargs):
            if argv[1] == "ps":
                time.sleep(0.5)
            return super().run(argv, **kwargs)

    run, rec = slot_runner(Slow())
    run.timeout = 0.3
    data = json.loads(run.run(b"x").data)
    assert [(g["verdict"], g["reason"]) for g in data["gates"]] == [("DID_NOT_RUN", "timeout")] * 2
    assert sorted(run._free) == sorted(SLOTS)  # noqa: SLF001  (cleanup was confirmed)


# --- the supervisor owns the grader's scratch (fix round R2, item 1) ---------------------------

class Watching(Recorder):
    """Records, at start time, whether the grader's --work folder exists."""

    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self.work: list[str] = []
        self.existed: list[bool] = []

    def popen(self, argv, **kwargs):
        if argv[0] != "docker":
            self.work.append(argv[argv.index("--work") + 1])
            self.existed.append(os.path.isdir(self.work[-1]))
            assert kwargs["env"]["TMPDIR"] == kwargs["env"]["TEMP"] == kwargs["env"]["TMP"] == self.work[-1]
        return super().popen(argv, **kwargs)


def test_the_gate_folder_is_made_before_the_grader_starts_and_is_gone_after(tmp_path) -> None:
    rec = Watching()
    runner(rec, scratch=str(tmp_path)).run(b"x")
    assert rec.existed == [True, True] and all(w.startswith(str(tmp_path)) for w in rec.work)
    assert list(tmp_path.iterdir()) == []


def test_a_timeout_and_a_partial_start_leave_no_folder(tmp_path) -> None:
    runner(Watching(lambda gate: FakeProc(hang=True)), scratch=str(tmp_path), gate_timeout=0.2).run(b"x")
    runner(FailingGraderStart(), scratch=str(tmp_path)).run(b"x")
    assert list(tmp_path.iterdir()) == []


def test_an_allocation_failure_starts_no_child_and_uses_no_default_temp(tmp_path) -> None:
    rec = Watching()
    missing = str(tmp_path / "absent" / "deeper")
    assert runner(rec, scratch=missing).run(b"x") == Outcome(reason="the container did not report")
    assert rec.popens == [] and not os.path.exists(missing)
    rec = Watching()
    assert DockerRunner(context="/ctx", popen=rec.popen, run=rec.run).run(b"x") == Outcome(reason="the container did not report")
    assert rec.popens == []


def test_a_failed_reap_leaves_the_folder_for_recovery_and_holds_the_slot(tmp_path) -> None:
    rec = Recorder(lambda gate: StubbornProc(verdict_line(gate)))
    run, rec = slot_runner(Docker(), rec)
    run.scratch = str(tmp_path)
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    assert [p.name for p in tmp_path.iterdir()] == [SLOTS[0]]


def test_a_failed_deletion_holds_the_slot(tmp_path, monkeypatch) -> None:
    from livedrill import runner as module

    run, rec = slot_runner(Docker())
    run.scratch = str(tmp_path)
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)  # the deletion silently does nothing
    with pytest.raises(CleanupUncertain):
        run.run(b"x")
    assert len(rec.docker()) == 1


def test_recovery_removes_stale_gate_folders_and_keeps_everything_else(tmp_path) -> None:
    (tmp_path / SLOTS[0] / "x").mkdir(parents=True)
    (tmp_path / "rrgabc123").mkdir()
    (tmp_path / "rrgabc123" / "f").write_text("x", encoding="utf-8")
    (tmp_path / "sentinel").mkdir()
    target = tmp_path / "outside"
    target.mkdir()
    (target / "keep").write_text("k", encoding="utf-8")
    try:
        os.symlink(target, tmp_path / "rrglink", target_is_directory=True)
    except OSError:
        pytest.skip("no symlinks here")
    run, _ = slot_runner(Docker())
    run.scratch = str(tmp_path)
    assert run.recover() is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["outside", "sentinel"]
    assert (target / "keep").read_text(encoding="utf-8") == "k"


def test_recovery_fails_when_a_stale_folder_cannot_be_removed(tmp_path, monkeypatch) -> None:
    from livedrill import runner as module

    (tmp_path / SLOTS[0]).mkdir()
    run, _ = slot_runner(Docker())
    run.scratch = str(tmp_path)
    monkeypatch.setattr(module.shutil, "rmtree", lambda *a, **k: None)
    assert run.recover() is False


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="POSIX paths")
def test_tmpfs_check_reads_the_mount_table(tmp_path) -> None:
    from livedrill.runner import on_tmpfs

    table = tmp_path / "mounts"
    table.write_text("overlay / overlay rw 0 0\ntmpfs /run tmpfs rw 0 0\next4 /run/disk ext4 rw 0 0\n", encoding="utf-8")
    assert on_tmpfs("/run/rrdrill", str(table)) is True
    assert on_tmpfs("/run/disk/x", str(table)) is False
    assert on_tmpfs("/var/lib", str(table)) is False
    assert on_tmpfs("/run", str(tmp_path / "missing")) is False

# --- one sticky wire budget for each gate (fix round R2, item 3) -------------------------------

class Talking(Recorder):
    """The candidate sends ``up`` bytes and the grader sends ``down`` bytes over the relay."""

    def __init__(self, up: bytes, down: bytes) -> None:
        super().__init__(lambda gate: FakeProc(verdict_line(gate), stdout=down))
        self.up = up

    def popen(self, argv, **kwargs):
        if argv[0] == "docker":
            self.popens.append((list(argv), kwargs))
            proc = FakeProc(stdout=self.up)
            self.procs.append(proc)
            return proc
        return super().popen(argv, **kwargs)


@pytest.mark.parametrize("extra,verdict", [(0, "ESCAPED"), (1, "DID_NOT_RUN")])
def test_the_source_frame_and_both_directions_share_one_budget(extra: int, verdict: str) -> None:
    up, down = b"u" * 300, b"d" * 200
    frame = wire.encode({"source": "x"})
    limit = len(frame) + len(up) + len(down)
    rec = Talking(up + b"u" * extra, down)
    data = json.loads(runner(rec, max_wire=limit).run(b"x").data)
    assert [g["verdict"] for g in data["gates"]] == [verdict] * 2

# --- relay shutdown on real pipes (fix round R3, item 1) ---------------------------------------

class PipeProc(FakeProc):
    """A child whose stdout and stderr are real OS pipes. The write ends stay open here, as if a
    surviving child still held them, so a relay thread is truly blocked in a read."""

    def __init__(self, survives: bool) -> None:
        super().__init__()
        self.survives = survives
        self.writers: list[int] = []
        ends = []
        for _ in range(2):
            r, w = os.pipe()
            self.writers.append(w)
            ends.append(open(r, "rb"))  # a BufferedReader, as subprocess.PIPE gives
        self.stdout, self.stderr = ends

    def wait(self, timeout: float | None = None) -> int:
        if self.survives:
            raise subprocess.TimeoutExpired("x", timeout or 0)
        return 0

    def free(self) -> None:
        for w in self.writers:
            try:
                os.close(w)
            except OSError:
                pass


@pytest.mark.parametrize("survives", [True, False])
def test_cleanup_returns_within_the_deadline_when_a_relay_is_blocked_on_a_real_pipe(survives: bool) -> None:
    rec = Recorder(lambda gate: PipeProc(survives))
    run, rec = slot_runner(Docker(), rec)
    run.join_timeout = 0.3
    result: list = []

    def go() -> None:
        try:
            run.run(b"x")
        except CleanupUncertain as exc:
            result.append(exc)

    started = time.monotonic()
    worker = threading.Thread(target=go, daemon=True)
    worker.start()
    worker.join(8.0)
    try:
        assert not worker.is_alive(), "cleanup blocked on a pipe that something still holds"
        assert time.monotonic() - started < 6.0
        assert len(result) == 1  # the slot is held: fatal recovery, no free use
        assert run._free == [SLOTS[1]]  # noqa: SLF001
    finally:
        for proc in rec.procs:
            if isinstance(proc, PipeProc):
                proc.free()
