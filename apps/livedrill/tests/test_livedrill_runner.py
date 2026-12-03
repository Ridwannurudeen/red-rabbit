"""The container Runner (task 2.3; requirement 4): the exact argument list and the process handling."""

from __future__ import annotations

import io
import re
import subprocess
import threading
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from livedrill import config
from livedrill.runner import DockerRunner, Outcome, container_name, docker_argv

NAME = "rrdrill-" + "0123456789abcdef" * 2

EXPECTED = (
    "docker", "run", "--rm", "-i", "--pull", "never",
    "--name", NAME, "--label", "rrdrill=1",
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


# --- a fake process ---------------------------------------------------------------------------

class FakeStdin:
    def __init__(self) -> None:
        self.data = b""
        self.closed = False

    def write(self, data: bytes) -> None:
        self.data += data

    def close(self) -> None:
        self.closed = True


class FakeProc:
    """A ``Popen`` stand-in. ``output`` is what the container prints; ``hang`` keeps stdout open."""

    def __init__(self, output: bytes = b"", code: int = 0, hang: bool = False) -> None:
        self.stdin = FakeStdin()
        self._release = threading.Event()
        self.killed = False
        self.code = code
        self._hang = hang
        proc = self

        class Out:
            def __init__(self) -> None:
                self.buf = io.BytesIO(output)

            def read(self, n: int) -> bytes:
                if proc._hang:
                    proc._release.wait(30)
                    return b""
                return self.buf.read(n)

        self.stdout = Out()

    def wait(self, timeout: float | None = None) -> int:
        if self._hang and not self.killed:
            if not self._release.wait(timeout):
                raise subprocess.TimeoutExpired("docker", timeout or 0)
        return -9 if self.killed else self.code

    def kill(self) -> None:
        self.killed = True
        self._release.set()


class Recorder:
    def __init__(self, proc: FakeProc | None = None, *, fail_start: bool = False) -> None:
        self.proc = proc or FakeProc()
        self.popens: list[tuple[list[str], dict]] = []
        self.runs: list[list[str]] = []
        self.fail_start = fail_start
        self.ps_output = ""

    def popen(self, argv, **kwargs):
        self.popens.append((list(argv), kwargs))
        if self.fail_start:
            raise OSError("no docker")
        return self.proc

    def run(self, argv, **kwargs):
        self.runs.append(list(argv))
        out = self.ps_output if argv[1:2] == ["ps"] else ""
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")


def runner(rec: Recorder, **kwargs) -> DockerRunner:
    return DockerRunner(popen=rec.popen, run=rec.run, **kwargs)


def test_a_run_passes_the_new_file_on_stdin_only() -> None:
    rec = Recorder(FakeProc(b'{"ok":true}\n'))
    outcome = runner(rec).run(b"print('hello')\n")
    assert outcome == Outcome(data=b'{"ok":true}\n')
    assert rec.proc.stdin.data == b"print('hello')\n" and rec.proc.stdin.closed
    argv, kwargs = rec.popens[0]
    assert tuple(argv)[:3] == ("docker", "run", "--rm") and argv[-1] == "rr-livedrill:1"
    assert re.fullmatch(r"rrdrill-[0-9a-f]{32}", argv[argv.index("--name") + 1])
    assert tuple(argv) == docker_argv(argv[argv.index("--name") + 1])
    assert kwargs["stdin"] == subprocess.PIPE and kwargs["stdout"] == subprocess.PIPE
    assert kwargs["env"]["HOME"] == "/tmp" and set(kwargs["env"]) == {"PATH", "HOME", "LANG"}
    assert rec.runs == []  # a clean run needs no docker rm: --rm removed the container


@settings(max_examples=40, deadline=None)
@given(st.binary(max_size=2000), st.text(max_size=100))
def test_no_user_string_reaches_argv(payload: bytes, hostile: str) -> None:
    """Whatever the new file holds, the argument list and the environment are the constants."""
    rec = Recorder(FakeProc(b'{"ok":true}\n'))
    marker = hostile.encode("utf-8", "replace") + payload
    runner(rec).run(marker)
    argv, kwargs = rec.popens[0]
    name = argv[argv.index("--name") + 1]
    assert tuple(argv) == docker_argv(name)
    assert all(isinstance(part, str) for part in argv)
    fixed = set(docker_argv(NAME)) - {NAME}
    assert set(argv) - {name} == fixed
    assert rec.proc.stdin.data == marker


@pytest.mark.parametrize("hostile", ["--privileged", "-v /:/host", "$(id)", "`id`", "; rm -rf /", "../../etc",
                                     "rrdrill-x\n--cap-add ALL", "\x00", "--network host"])
def test_hostile_text_in_the_file_is_never_an_argument(hostile: str) -> None:
    rec = Recorder(FakeProc(b'{"ok":true}\n'))
    runner(rec).run(("def f():\n    # " + hostile + "\n").encode("utf-8"))
    argv, kwargs = rec.popens[0]
    assert not any(hostile in part for part in argv)
    assert not any(hostile in value for value in kwargs["env"].values())


def test_a_timeout_kills_the_process_and_removes_the_container() -> None:
    rec = Recorder(FakeProc(hang=True))
    started = time.monotonic()
    outcome = runner(rec, timeout=0.3).run(b"x")
    assert outcome == Outcome(reason="timeout")
    assert time.monotonic() - started < 5
    assert rec.proc.killed
    name = rec.popens[0][0][rec.popens[0][0].index("--name") + 1]
    assert ["docker", "rm", "-f", name] in rec.runs


def test_output_over_the_cap_kills_the_run() -> None:
    rec = Recorder(FakeProc(b"x" * 5000))
    outcome = runner(rec, max_output=1000).run(b"x")
    assert outcome == Outcome(reason="output too large")
    assert rec.proc.killed and any(r[1:3] == ["rm", "-f"] for r in rec.runs)


def test_the_default_cap_is_262144_bytes() -> None:
    assert config.MAX_OUTPUT_BYTES == 262144 and config.RUN_TIMEOUT_SECONDS == 60
    rec = Recorder(FakeProc(b"x" * 262144))
    assert runner(rec).run(b"x").reason == ""  # exactly the cap is fine
    rec = Recorder(FakeProc(b"x" * 262145))
    assert runner(rec).run(b"x").reason == "output too large"


def test_a_failed_exit_or_empty_output_is_a_fixed_reason() -> None:
    for proc in (FakeProc(b"", code=0), FakeProc(b'{"ok":true}\n', code=125), FakeProc(b"", code=1)):
        rec = Recorder(proc)
        assert runner(rec).run(b"x") == Outcome(reason="the container did not report")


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
