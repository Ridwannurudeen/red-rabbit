"""Gate-run records and constants (task 2.1 part; ``run_arm`` is added by task 3.3).

This module holds only the ``GateRunRecord`` and ``PerIdRun`` dataclasses and the constants, so that the pure
judges (``states.py``, ``proofs.py``) and their tests import it without the gate, git or any
boundary. It imports nothing at run time beyond the standard library.

``GateRunRecord`` keeps the verdict word exactly as the gate gave it. The four result words of
the engine are supported: ``CAUGHT``, ``ESCAPED``, ``DID_NOT_RUN`` and ``BLOCKED_ELSEWHERE``.
Any other word is refused at construction. A ``BLOCKED_ELSEWHERE`` record is never turned into
``ESCAPED``, ``CAUGHT`` or ``DID_NOT_RUN`` by this module.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.hardener.collection import JudgeRecord
    from redrabbit.hardener.isolation import IsolationFacts

__all__ = ["ARMS", "GATE_TIMEOUT_SECONDS", "PER_ID_ANSWERS", "SESSION_TIMEOUT_SECONDS", "VERDICTS",
           "CatchRuns", "GateRunRecord", "PerIdRun"]

GATE_TIMEOUT_SECONDS = 900.0
SESSION_TIMEOUT_SECONDS = 600
ARMS = ("examples", "full")
VERDICTS = ("CAUGHT", "ESCAPED", "DID_NOT_RUN", "BLOCKED_ELSEWHERE")
PER_ID_ANSWERS = ("executed", "not executed", "caught", "no evidence")


@dataclass(frozen=True)
class GateRunRecord:
    """One Gate_Run of a hardener proof, as the proofs store it."""

    arm: str
    seed: int
    label: str
    verdict: str
    exit_code: int | None
    tests_executed: int
    failing_test_ids: tuple[str, ...]
    reason: str
    executed_test_ids: tuple[str, ...] = ()  # from detail["executed_test_ids"] (H13)
    isolation: IsolationFacts | None = None  # None only for a run that needed no boundary
    selected_test_ids: tuple[str, ...] = ()  # node ids of the collect phase's judge record (H13, H14)
    judge: tuple[JudgeRecord, JudgeRecord] | None = None  # (collect phase, run phase) records (H14)

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise ValueError(f"unknown gate verdict: {self.verdict!r}")
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")


@dataclass(frozen=True)
class PerIdRun:
    """One per-id Gate_Run of Requirement 11.7 (H14): one sealed id in its own child process.

    ``answer`` is ``collection.per_id_answer`` of that run: the child's OS exit status (0 executed,
    1 caught, 97 not executed, else no evidence) read with the run's collect record.
    """

    node_id: str
    arm: str
    seed: int
    answer: str  # "executed" | "not executed" | "caught" | "no evidence"
    detail: str
    run: GateRunRecord

    def __post_init__(self) -> None:
        if self.answer not in PER_ID_ANSWERS:
            raise ValueError(f"unknown per-id answer: {self.answer!r}")
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")

@dataclass(frozen=True)
class CatchRuns:
    """The one-id runs that a catch of one sealed id needs (design H14, (4)).

    ``rabbit`` is the id alone on the rabbit tree; ``base_before`` and ``base_after`` are the same
    id alone on the base tree (the Proposed_Diff without the rabbit), run before and after the
    rabbit's runs. Each run has its own opaque run label.
    """

    rabbit_id: str
    node_id: str
    arm: str
    rabbit: PerIdRun
    base_before: PerIdRun
    base_after: PerIdRun

    def __post_init__(self) -> None:
        if self.arm not in ARMS:
            raise ValueError(f"unknown gate arm: {self.arm!r}")
