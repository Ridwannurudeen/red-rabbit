"""The figures of the v2 site, read once from the exhibit records (Requirement 23.7).

Every integer here is a count of a record or the measurement bound to the exact self-drill records
in ``index.py``. A page writes each one through the Number_Ledger. Nothing is typed in a template.
"""

from __future__ import annotations

from dataclasses import dataclass

from redrabbit.maptext import control_ids, strength_lines
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.index import SELF_COVERAGE_LINES
from redrabbit.report.plan import DrillSource

FULL = "full"
EXAMPLES = "examples"
REVIEWER = "reviewer"
CAUGHT = "CAUGHT"
ESCAPED = "ESCAPED"
DID_NOT_RUN = "DID_NOT_RUN"


@dataclass(frozen=True)
class Facts:
    promises: int
    rabbits: int  # planted changes of the before record
    guarded_before: int
    guarded_after: int
    broken: int  # promises whose planted change both test gates let ESCAPE, before
    tests_before: int  # baseline tests executed, full gate
    tests_after: int
    examples_before: int
    examples_after: int
    coverage: tuple[int, int]  # (lines that ran, executable lines), measured and bound to the self records
    rating_before: str
    rating_after: str
    rating_reviewer: str
    reviewer_caught: int
    controls_total: int
    controls_flagged: int
    controls_escaped: int
    controls_not_run: tuple[tuple[str, str], ...]  # (rabbit id, the reason of the record)


def _guarded(source: DrillSource, gate: str) -> int:
    record = source.record
    return len({r.promise_id for r in record.rabbits if record.answers[(r.rabbit_id, gate, 0)].verdict == CAUGHT})


def _rating(source: DrillSource, gate: str) -> str:
    lines = strength_lines(source.view, source.record, control_ids(source.record))
    return next(line.rating for line in lines if line.gate == gate)


def _green(source: DrillSource) -> None:
    """The headline says all green: every clean baseline run of the record exited 0."""
    for answer in source.record.baseline_answers.values():
        if answer.exit_code != 0:
            raise ValueError("a clean baseline run of the self-drill record did not exit 0")


def read(exhibit: Exhibit) -> Facts:
    before, after, reviewer, controls = exhibit.before, exhibit.after, exhibit.reviewer, exhibit.controls
    _green(before)
    _green(after)
    promises = {r.promise_id for r in before.record.rabbits}
    guarded_before = _guarded(before, FULL)
    ids = sorted(r.rabbit_id for r in controls.record.rabbits)
    words = {i: controls.record.answers[(i, REVIEWER, 0)] for i in ids}
    return Facts(
        promises=len(promises),
        rabbits=len(before.record.rabbits),
        guarded_before=guarded_before,
        guarded_after=_guarded(after, FULL),
        broken=len(promises) - guarded_before,
        tests_before=before.record.baseline_answers[(FULL, 0)].tests_executed,
        tests_after=after.record.baseline_answers[(FULL, 0)].tests_executed,
        examples_before=before.record.baseline_answers[(EXAMPLES, 0)].tests_executed,
        examples_after=after.record.baseline_answers[(EXAMPLES, 0)].tests_executed,
        coverage=SELF_COVERAGE_LINES,
        rating_before=_rating(before, FULL),
        rating_after=_rating(after, FULL),
        rating_reviewer=_rating(reviewer, REVIEWER),
        reviewer_caught=_guarded(reviewer, REVIEWER),
        controls_total=len(ids),
        controls_flagged=sum(1 for a in words.values() if a.verdict == CAUGHT),
        controls_escaped=sum(1 for a in words.values() if a.verdict == ESCAPED),
        controls_not_run=tuple((i, a.reason) for i, a in words.items() if a.verdict == DID_NOT_RUN),
    )


NUMBER_WORDS = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve")


def ledger_n(ledger, n: int, source: str) -> int:
    """``n``, after the Number_Ledger has recorded it (for a count that a page writes as a word)."""
    ledger.count(n, source)
    return n


def number_word(n: int) -> str:
    """The English word of a small count (a count above twelve is written in digits)."""
    return NUMBER_WORDS[n] if 0 <= n < len(NUMBER_WORDS) else str(n)
