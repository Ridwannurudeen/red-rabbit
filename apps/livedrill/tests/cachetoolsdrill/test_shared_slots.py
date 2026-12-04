"""The cachetools runner and the shared slot allocator (milestone 2), with fake docker processes.

No test here starts a container: ``popen`` and ``run`` are fakes that answer like the worker."""

from __future__ import annotations

import json
import subprocess
import threading

import pytest

from livedrill import config, ctconfig, wire
from livedrill.ctrunner import ArmRequest, CtRunner, arms
from livedrill.runner import CleanupUncertain, DockerRunner, SlotAllocator, docker_argv

SLOTS = ("rrdrill-" + "a" * 32, "rrdrill-" + "b" * 32)
FILE = "src/cachetools/_cached.py"


class Stdin:
    def __init__(self, done: threading.Event) -> None:
        self.data, self.done = b"", done

    def write(self, data: bytes) -> None:
        self.data += data

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.done.set()


class Proc:
    """A container that reads its frame and answers one gate line, or hangs."""

    def __init__(self, argv, answer, hang: bool = False) -> None:
        self.argv, self.answer, self.hang = list(argv), answer, hang
        self.fed, self.stop = threading.Event(), threading.Event()
        self.stdin, self.stderr, self.killed = Stdin(self.fed), None, False
        proc = self

        class Out:
            def read(self, n: int = -1) -> bytes:
                if proc.hang:
                    proc.stop.wait(10)
                    return b""
                proc.fed.wait(10)
                return proc.answer(proc.request())[:n]

            def close(self) -> None:
                pass

        self.stdout = Out()

    def request(self) -> dict:
        return wire.loads_strict(self.stdin.data[4:])

    def wait(self, timeout=None):
        if self.hang and not self.stop.wait(timeout):
            raise subprocess.TimeoutExpired(self.argv, timeout)
        self.fed.wait(10)
        return 0

    def kill(self) -> None:
        self.killed = True
        self.stop.set()


def gate_line(req: dict, verdict: str = "ESCAPED", failing=()) -> bytes:
    name = dict(ctconfig.GATES)[req["arm"]]
    gate = {"id": req["arm"], "name": name, "verdict": verdict, "reason": "", "failing": list(failing), "first_error": "",
            "selected": 360, "executed": 360, "exit_code": 1 if failing else 0, "seconds": 1.0, "mutant_sha256": ""}
    return (json.dumps({"ok": True, "gate": gate}) + "\n").encode("utf-8")


class Docker:
    """Records every ``docker`` call; ``absent`` decides what the exact-name listing answers."""

    def __init__(self, answer=None, hang_arms: int = 0, absent: bool = True) -> None:
        self.procs: list[Proc] = []
        self.calls: list[list[str]] = []
        self.answer = answer or (lambda req: gate_line(req, "CAUGHT" if req["file"] else "ESCAPED",
                                                       ["tests/t.py::T::x"] if req["file"] else []))
        self.hang_arms, self.absent = hang_arms, absent
        self.running = 0
        self.peak = 0
        self.lock = threading.Lock()

    def popen(self, argv, **kwargs):
        with self.lock:
            hang = len(self.procs) < self.hang_arms
            proc = Proc(argv, self.answer, hang)
            self.procs.append(proc)
            self.running += 1
            self.peak = max(self.peak, self.running)
        return proc

    def run(self, argv, **kwargs):
        self.calls.append(list(argv))
        if argv[1] == "rm":
            with self.lock:
                self.running = max(0, self.running - 1)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if argv[1] == "ps":
            return subprocess.CompletedProcess(argv, 0, "" if self.absent else "abc123def4567\n", "")
        return subprocess.CompletedProcess(argv, 1, "", "")


def runner(docker: Docker, allocator: SlotAllocator | None = None, **kwargs) -> CtRunner:
    return CtRunner(allocator=allocator or SlotAllocator(SLOTS), popen=docker.popen, run=docker.run, **kwargs)


def test_one_run_is_four_fresh_containers_in_one_slot_with_the_exact_argument_list() -> None:
    docker = Docker()
    ct = runner(docker)
    out = ct.run_arms(arms(FILE, b"x = 1\n"))
    assert [p.argv for p in docker.procs] == [list(docker_argv(SLOTS[0], ctconfig.DEFAULT_IMAGE))] * 4
    reqs = [p.request() for p in docker.procs]
    assert reqs == [{"arm": "examples", "file": None, "source": None}, {"arm": "full", "file": None, "source": None},
                    {"arm": "examples", "file": FILE, "source": "x = 1\n"}, {"arm": "full", "file": FILE, "source": "x = 1\n"}]
    assert [g["verdict"] for g in out.phases["clean"]] == ["ESCAPED", "ESCAPED"]
    assert [g["verdict"] for g in out.phases["mutant"]] == ["CAUGHT", "CAUGHT"]
    assert sum(1 for c in docker.calls if c[1] == "rm") == 4  # every arm's container is removed and checked
    assert sorted(ct.allocator.free) == sorted(SLOTS)


def test_the_parser_runner_and_the_cachetools_runner_share_one_allocator() -> None:
    shared = SlotAllocator(SLOTS)
    docker = Docker()
    parser = DockerRunner(allocator=shared, popen=docker.popen, run=docker.run)
    ct = runner(docker, shared)
    assert parser.allocator is ct.allocator is shared
    assert parser._free is shared.free  # noqa: SLF001  (the same list object)
    taken = shared.take()
    assert parser._free == ct._free == [s for s in SLOTS if s != taken]  # noqa: SLF001
    ct.run_arms(arms(FILE, b"x = 1\n"))
    assert docker.procs[0].argv[docker.procs[0].argv.index("--name") + 1] != taken
    shared.give(taken)
    assert sorted(parser._free) == sorted(SLOTS)  # noqa: SLF001


def test_two_drills_at_once_never_hold_more_than_two_slots() -> None:
    shared = SlotAllocator(SLOTS)
    first, second = shared.take(), shared.take()
    with pytest.raises(CleanupUncertain):
        runner(Docker(), shared).run_arms(arms(FILE, b"x\n"))
    with pytest.raises(CleanupUncertain):
        DockerRunner(allocator=shared, run=Docker().run, popen=Docker().popen).run(b"def f(): pass\n")
    shared.give(first)
    shared.give(second)
    with pytest.raises(ValueError):
        shared.give(first)  # a name that is free already is not given twice
    with pytest.raises(ValueError):
        shared.give("rrdrill-" + "c" * 32)


def test_concurrent_runs_of_both_kinds_use_at_most_two_containers() -> None:
    shared = SlotAllocator(SLOTS)
    docker = Docker()
    ct = runner(docker, shared)
    errors: list[BaseException] = []
    gate = threading.BoundedSemaphore(2)  # the service's admission gate keeps runs at two

    def one() -> None:
        with gate:
            try:
                ct.run_arms(arms(FILE, b"x\n"))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

    threads = [threading.Thread(target=one) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not errors and docker.peak <= 2 and sorted(shared.free) == sorted(SLOTS)


def test_a_slot_whose_container_may_still_exist_stays_held() -> None:
    shared = SlotAllocator(SLOTS)
    docker = Docker(absent=False)
    with pytest.raises(CleanupUncertain):
        runner(docker, shared).run_arms(arms(FILE, b"x\n"))
    assert shared.free == [SLOTS[1]]
    assert len(docker.procs) == 1  # no later arm ran in the uncertain slot


def test_an_arm_that_hangs_is_killed_and_reported_as_a_timeout() -> None:
    docker = Docker(hang_arms=1)
    ct = runner(docker, arm_timeout=0.3)
    out = ct.run_arms(arms(FILE, b"x\n"))
    assert docker.procs[0].killed
    assert out.phases["clean"][0]["verdict"] == "DID_NOT_RUN" and out.phases["clean"][0]["reason"] == config.REASONS["timeout"]
    assert out.phases["clean"][1]["verdict"] == "ESCAPED"
    assert sorted(ct.allocator.free) == sorted(SLOTS)


@pytest.mark.parametrize("raw", [b"", b"not json\n", b'{"ok": true}\n', b'{"ok": false, "gate": {}}\n',
                                 b'{"ok": true, "gate": {"id": "full"}}\n' + b'{"ok": true}\n'])
def test_an_answer_that_is_not_one_gate_line_of_the_arm_does_not_run(raw: bytes) -> None:
    docker = Docker(answer=lambda req: raw)
    out = runner(docker).run_arms([ArmRequest("clean", "examples", None, None)])
    gate = out.phases["clean"][0]
    assert gate["verdict"] == "DID_NOT_RUN" and gate["reason"] == config.REASONS["noreport"]


def test_an_answer_over_the_output_cap_does_not_run() -> None:
    docker = Docker(answer=lambda req: b"x" * 100)
    out = runner(docker, max_output=10).run_arms([ArmRequest("clean", "examples", None, None)])
    assert out.phases["clean"][0]["reason"] == config.REASONS["output"]


def test_a_runner_given_slots_and_another_allocator_is_refused() -> None:
    with pytest.raises(ValueError):
        DockerRunner(slots=SLOTS[::-1], allocator=SlotAllocator(SLOTS))
    with pytest.raises(ValueError):
        SlotAllocator(("bad",))
    with pytest.raises(ValueError):
        SlotAllocator((SLOTS[0], SLOTS[0]))
