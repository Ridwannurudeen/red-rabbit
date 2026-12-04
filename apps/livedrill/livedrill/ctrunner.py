"""The runner of the cachetools drill: four fresh containers for one request, in one shared slot.

A run is four arms in order: (clean, examples), (clean, full), (mutant, examples), (mutant, full).
Each arm is one ``docker run`` of the cachetools image with the exact argument list of
``runner.docker_argv`` (constants, the slot's container name and the configured image). The request
frame (the arm, the edited file's path and its bytes, all built by trusted code) goes to the
container's standard input; the one result line comes back on its standard output. No byte of the
frame came from a visitor: the edit was built from a rule.

The slot comes from the ``SlotAllocator`` that the parser drill's ``DockerRunner`` holds too, and
the removal, absence check, reaping and start-up recovery are that runner's own methods: this class
only replaces the gate. A slot whose container may still exist is never given back.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from livedrill import config, ctconfig, wire
from livedrill.runner import _ENV, CleanupUncertain, DockerRunner, SlotAllocator, docker_argv


@dataclass(frozen=True)
class ArmRequest:
    phase: str  # "clean" or "mutant"
    arm: str  # "examples" or "full"
    file: str | None
    source: str | None

    def frame(self) -> bytes:
        return wire.encode({"arm": self.arm, "file": self.file, "source": self.source})


@dataclass(frozen=True)
class CtOutcome:
    """The gates of one run, in phase order, or a fixed reason that it did not complete."""

    phases: dict = field(default_factory=dict)  # phase -> list of gate dicts
    reason: str = ""


def dnr(arm: str, name: str, reason: str) -> dict:
    return {"id": arm, "name": name, "verdict": "DID_NOT_RUN", "reason": reason, "failing": [], "first_error": "",
            "selected": 0, "executed": 0, "exit_code": None, "seconds": 0.0, "mutant_sha256": ""}


def arms(file: str, edited: bytes) -> list[ArmRequest]:
    source = edited.decode("utf-8")
    return [ArmRequest(phase, arm, None if phase == "clean" else file, None if phase == "clean" else source)
            for phase in ctconfig.PHASES for arm, _name in ctconfig.GATES]


class CtRunner(DockerRunner):
    """``DockerRunner`` with the cachetools gate. ``allocator`` is the service's shared one."""

    def __init__(self, image: str = ctconfig.DEFAULT_IMAGE, docker: str = "docker", *,
                 allocator: SlotAllocator | None = None,
                 popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                 timeout: float = ctconfig.RUN_TIMEOUT_SECONDS,
                 arm_timeout: float = ctconfig.ARM_TIMEOUT_SECONDS,
                 max_output: int = ctconfig.MAX_OUTPUT_BYTES, **kwargs) -> None:
        super().__init__(image, docker, popen=popen, run=run, timeout=timeout, gate_timeout=arm_timeout,
                         max_output=max_output, allocator=allocator, **kwargs)

    def _arm(self, req: ArmRequest, budget: float, container: str) -> tuple[dict, bool]:
        """One arm in a fresh container. The second value: every child reaped, every thread stopped."""
        name = dict(ctconfig.GATES)[req.arm]
        argv = docker_argv(container, self.image, self.docker)
        procs: list[subprocess.Popen] = []
        threads: list[threading.Thread] = []
        got: list[bytes] = []
        reason, failed, code = "", False, None
        try:
            frame = req.frame()
            cand = self._popen(list(argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env=dict(_ENV))
            procs.append(cand)

            def feed() -> None:
                try:
                    cand.stdin.write(frame)
                    cand.stdin.flush()
                except (OSError, ValueError):
                    pass
                finally:
                    try:
                        cand.stdin.close()
                    except (OSError, ValueError):
                        pass

            def collect() -> None:
                try:
                    got.append(cand.stdout.read(self.max_output + 1))
                except (OSError, ValueError):
                    got.append(b"")

            for target in (feed, collect):
                thread = threading.Thread(target=target, daemon=True)
                thread.start()
                threads.append(thread)
            try:
                code = cand.wait(timeout=budget)
            except subprocess.TimeoutExpired:
                reason = config.REASONS["timeout"]
        except (OSError, RuntimeError, wire.WireError):
            failed = True
        finally:
            confirmed = self._reap(procs, threads)
        if failed:
            return dnr(req.arm, name, config.REASONS["failed"]), confirmed
        if reason:
            return dnr(req.arm, name, reason), confirmed
        if code != 0:  # the worker exits 0 after it wrote its one result line; any other status is no verdict
            return dnr(req.arm, name, config.REASONS["failed"]), confirmed
        raw = got[0] if got else b""
        if len(raw) > self.max_output:
            return dnr(req.arm, name, config.REASONS["output"]), confirmed
        try:
            lines = raw.decode("utf-8").splitlines()
            data = json.loads(lines[0], object_pairs_hook=wire._no_duplicates)
            if len(lines) != 1 or data["ok"] is not True or data["gate"]["id"] != req.arm:
                raise ValueError
            return data["gate"], confirmed
        except (ValueError, KeyError, IndexError, TypeError):
            return dnr(req.arm, name, config.REASONS["noreport"]), confirmed

    def run_arms(self, requests: list[ArmRequest]) -> CtOutcome:
        """Every arm, one after the other, in one slot, inside the run deadline."""
        slot = self.allocator.take()
        try:
            return self._arms(requests, slot)
        except CleanupUncertain:
            raise  # the slot is held on purpose
        except Exception:
            if self.release(slot):  # any other error: the slot comes back once its container is confirmed gone
                self.allocator.give(slot)
            raise

    def _arms(self, requests: list[ArmRequest], slot: str) -> CtOutcome:
        deadline = time.monotonic() + self.timeout
        phases: dict[str, list[dict]] = {}
        for req in requests:
            name = dict(ctconfig.GATES)[req.arm]
            left = deadline - time.monotonic()
            if left <= 0:
                phases.setdefault(req.phase, []).append(dnr(req.arm, name, config.REASONS["timeout"]))
                continue
            gate, reaped = self._arm(req, min(self.gate_timeout, left), slot)
            phases.setdefault(req.phase, []).append(gate)
            gone = self.release(slot)  # attempted even if the reap was not confirmed
            if not (reaped and gone):  # the slot is held; no later arm and no other run may use it
                raise CleanupUncertain("the container of a slot may still exist")
        self.allocator.give(slot)
        if time.monotonic() > deadline:
            return CtOutcome(phases={p: [dnr(a, n, config.REASONS["timeout"]) for a, n in ctconfig.GATES]
                                     for p in ctconfig.PHASES})
        return CtOutcome(phases=phases)

    def run_mutant(self, file: str, edited: bytes) -> CtOutcome:
        return self.run_arms(arms(file, edited))
