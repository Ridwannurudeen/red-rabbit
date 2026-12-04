"""Acceptance of the cachetools drill in real containers. Skips without Docker or without the image.

The driver runs it on the server after building the image (``cachetools-context/Dockerfile``):

    RR_CTDRILL_CONTEXT=<Context_Dir> RR_CT_IMAGE=rr-ctdrill:1 python -m pytest -q -p no:cacheprovider \
        apps/livedrill/tests/cachetoolsdrill/test_acceptance_docker.py

Every test goes through ``CtService.drill`` with a ``CtRunner`` on a shared ``SlotAllocator``, and
checks at the end that no container with the drill's label is left. The time of each four-arm run is
printed (``-s`` shows it) so that the deadlines can be set from a measurement.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time

import pytest

from livedrill import config, ctconfig, ctmutate
from livedrill.ctdrill import CtService
from livedrill.ctrunner import CtRunner
from livedrill.runner import SlotAllocator, container_name
from livedrill.service import Gate

IMAGE = os.environ.get("RR_CT_IMAGE", ctconfig.DEFAULT_IMAGE)


def _docker_ready() -> str:
    if shutil.which("docker") is None:
        return "docker is not on PATH"
    try:
        done = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return "docker did not answer"
    if done.returncode != 0:
        return "the image %s is not available to this user" % IMAGE
    return ""


_WHY = _docker_ready()
pytestmark = pytest.mark.skipif(bool(_WHY), reason=_WHY or "docker is ready")


def _left() -> str:
    done = subprocess.run(["docker", "ps", "-aq", "--filter", "label=" + config.LABEL], capture_output=True,
                          encoding="utf-8", errors="replace", timeout=30, check=False)
    return done.stdout.strip()


@pytest.fixture(scope="module")
def service(ct_pin):
    allocator = SlotAllocator(tuple(container_name() for _ in range(config.MAX_RUNNING)))
    runner = CtRunner(IMAGE, allocator=allocator)
    assert runner.recover()
    fatal: list[int] = []
    svc = CtService(ct_pin, runner, gate=Gate(), fatal=lambda: fatal.append(1))
    yield svc
    assert not fatal and _left() == ""


def _drill(svc: CtService, obj: dict) -> dict:
    started = time.monotonic()
    status, answer, _ = svc.drill(json.dumps(obj).encode("utf-8"))
    print("four-arm run", obj, round(time.monotonic() - started, 1), "s")
    assert status == 200, answer
    return answer


def test_the_clean_pin_runs_360_of_360_in_both_arms_in_containers(service) -> None:
    answer = _drill(service, {"promise": "3.1", "recorded": True})
    for gate in answer["phases"]["clean"]:
        assert gate["verdict"] == "ESCAPED" and gate["selected"] == gate["executed"] == 360 and gate["exit_code"] == 0


@pytest.mark.parametrize("promise", ["1.1", "2.1", "3.1", "4.1"])
def test_each_recorded_rabbit_matches_its_record_in_containers(service, promise: str) -> None:
    answer = _drill(service, {"promise": promise, "recorded": True})
    assert [g["verdict"] for g in answer["gates"]] == ["CAUGHT", "CAUGHT"]
    # exact per-arm equality, except the one reviewed flaky id of rabbit 2.1, which is a known variation
    ok = ("match", "known variation") if promise == "2.1" else ("match",)
    assert all(a["result"] in ok for a in answer["record"]["arms"]), answer["record"]
    assert [r["rating"] for r in answer["rating"]] == ["AWAKE", "AWAKE"]


def test_a_fresh_rule_built_edit_is_graded(service, ct_pin) -> None:
    p = ct_pin.promises["3.1"]
    text = ct_pin.files[p.file].decode("utf-8").splitlines()
    line = next(n for n in range(p.body_line, p.end_line + 1) if "if not keys" in text[n - 1])
    answer = _drill(service, {"promise": "3.1", "line": line, "rule": "drop_negation"})
    assert [g["verdict"] for g in answer["gates"]] == ["CAUGHT", "CAUGHT"]
    assert all(g["failing"] and g["executed"] == 360 for g in answer["gates"])
    assert [r["rating"] for r in answer["rating"]] == ["AWAKE", "AWAKE"]


def test_concurrent_requests_share_two_slots_and_leave_no_container(service, ct_pin) -> None:
    row = ctmutate.legal_proposals(ct_pin, "4.1")[0]
    answers: list[tuple[int, dict]] = []

    def one() -> None:
        status, answer, _ = service.drill(json.dumps({"promise": "4.1", "line": row["line"], "rule": row["rule"],
                                                      "index": row["index"]}).encode("utf-8"))
        answers.append((status, answer))

    threads = [threading.Thread(target=one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(300)
    assert [s for s, _ in answers] == [200, 200, 200]
    assert sorted(service.runner.allocator.free) == sorted(service.runner.allocator.names)
    assert _left() == ""
