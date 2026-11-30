"""The fresh-rabbit seam: the ``FreshBreeder`` protocol and the plain data it moves.

The Fresh_Proof of the hardener needs one new rabbit per hole, bred after the hardener's
tests were fixed. The planter breeds it. Everything the hardener knows about that step is
in this module: a request, a result, the unavailable reasons and the checks that name
them. ``planterbridge.PlanterBreeder`` is the real implementation, tests pass a stand-in.

This module imports nothing from the planter, and the Engine types it names are only
imported for type checking, so it loads without the planter being merged.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover - names for annotations only
    from redrabbit.drill import DrillLedger
    from redrabbit.inputs import SpecInfo
    from redrabbit.records import Promise

__all__ = [
    "FRESH_PREFIX", "GUARD_REFUSAL_CHARS", "GUARD_REFUSAL_LINES", "REASON_BASE_DIFFERS",
    "REASON_EVIDENCE", "REASON_NOT_MERGED", "REASON_WITNESSES_RED", "UPSTREAM_EXCERPT_CHARS",
    "FreshBreeder", "FreshCandidate", "FreshRequest", "FreshResult", "ProofEvidence",
    "RefusalReport", "evidence_reason", "fresh_proof_outcome", "no_witnesses_reason",
    "refusal_lines", "refusal_report", "unavailable", "unavailable_reason_of",
]

FRESH_PREFIX = "fresh-"
GUARD_REFUSAL_LINES = 5
GUARD_REFUSAL_CHARS = 300

REASON_NOT_MERGED = "planter not merged"
REASON_BASE_DIFFERS = "planter record base commit differs"
REASON_WITNESSES_RED = "witnesses red on the base commit"
# Not one of the three reasons of Requirement 13.8: the stored witnesses exist but are not
# the evidence the planter recorded (altered bytes, wrong path, a link, a missing file).
REASON_EVIDENCE = "witness evidence inconsistent: "
_NO_WITNESSES_PREFIX = "no witnesses at "

# The planter keeps only the first 2000 characters of a session's output
# (``redrabbit.planter.session.EXCERPT_CHARS``, pinned by ``planterbridge.verify_pins``).
# An excerpt of any length may be cut or discarded, so its lines are never a complete list.
UPSTREAM_EXCERPT_CHARS = 2000

_REFUSAL_PREFIX = "red-rabbit:"
_STATUS_FAILED = re.compile(r"status:\s*Failed\b", re.IGNORECASE)
_READ_TOOL = re.compile(r"\bread\b", re.IGNORECASE)


@dataclass(frozen=True)
class FreshRequest:
    """What the bridge needs to breed fresh rabbits for one hole.

    No field carries the Proposed_Diff or any other output of the hardener (Requirement 13.2).
    """

    repo: Path
    base_commit: str
    spec: SpecInfo
    promise: Promise
    position: int  # 1-based position of the promise in the spec
    count: int  # --fresh
    planter_out: Path
    kiro_cli: tuple[str, ...]
    drill_patch_ids: frozenset[str]
    ledger: DrillLedger  # the hardener's ledger; the planter's worktrees are merged into it
    # EVERY rabbit id of the Drill_Record, tried or not (Requirement 4.9). The bridge keeps
    # every fresh id out of this set. Required: a request that omits an original id could be
    # given a fresh id that collides with it.
    taken_ids: frozenset[str]

    def __post_init__(self) -> None:
        ids = self.taken_ids
        if not isinstance(ids, frozenset) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise ValueError("taken_ids must be the non-empty set of every Drill_Record rabbit id")
        ledger = self.ledger
        known: set[str] = set()
        for name in ("planted_ids", "plant_errors", "skipped_ids"):
            known.update(getattr(ledger, name, ()) or ())
        missing = known - ids
        if missing:
            raise ValueError(f"taken_ids misses ids the ledger already holds: {sorted(missing)[:3]}")


@dataclass(frozen=True)
class FreshCandidate:
    """One candidate whose patch was tried in a worktree, planted or rejected."""

    rabbit_id: str  # with the "fresh-" prefix, unique across the run
    planter_rabbit_id: str
    patch: str
    patch_id: str
    claim: str
    situation: str
    bug_shape: str
    quote: str
    accepted: bool  # passed every planter proof and is novel
    reject_stage: str  # "" when accepted
    applied: bool  # the patch applied in a worktree
    apply_error: str  # the git message when it did not apply, else ""


@dataclass(frozen=True)
class ProofEvidence:
    """The exact proof evidence a result stands on (Requirement 13.4).

    This is the global evidence of one combined check, the same for every promise of the set:
    ``witnesses`` are ``(promise id, position, sha256)`` of the validated witnesses that the
    check retained on the base commit (the set used for the candidates); ``excluded`` are
    ``(promise id, reason)`` of every stored witness left out (invalid in the planter record, or
    dropped by the combined check with the planter's reason). ``combined`` is the result of the
    whole check: ``green``, ``red``, ``error`` (a run did not complete) or ``not run``. Whether
    the requested promise may breed is the per-promise answer of the ``FreshResult``
    (``unavailable_reason``, ``error``), never part of this evidence.
    """

    base_commit: str
    witnesses: tuple[tuple[str, int, str], ...]
    excluded: tuple[tuple[str, str], ...]
    combined: str = "not run"

    @property
    def fingerprint(self) -> str:
        """Identifies the base commit, the validated set and the excluded set; not the result."""
        text = json.dumps([self.base_commit, [list(w) for w in self.witnesses],
                           [list(e) for e in self.excluded]], separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class FreshResult:
    available: bool
    unavailable_reason: str  # one of the reasons of this module, or ""
    error: str  # "" or "planter error: <type>: <message>"
    candidates: tuple[FreshCandidate, ...] = ()
    # Exact number of planter sessions started, or None when it cannot be known: the planter
    # appends a session's outcome only after the session returned, so a planter stage that raised
    # before it recorded one may have started a session that no outcome shows. 0 is exact when no
    # planter stage ran, or when it returned without recording a session.
    sessions_started: int | None = 0
    escapes: tuple[str, ...] = ()
    stopped: str = ""
    guard_refusals: tuple[str, ...] = ()  # first 5 refusal lines seen, each cut at 300
    # Exact number of refusals, or None when it cannot be known: a native planter session keeps
    # only a truncated output excerpt and a reason, never proof of complete output, and a stage
    # that raised before it recorded its session leaves no outcome at all. 0 means known zero,
    # which only holds when the planter started no session (no stage, or a stage that returned
    # without one). ``guard_refusal_seen`` is the number of refusal lines seen (a lower bound
    # whenever the count is None).
    guard_refusal_count: int | None = 0
    guard_refusal_seen: int = 0
    guard_refusal_unavailable_reason: str = ""  # why the count is None; "" when it is exact
    evidence: ProofEvidence | None = None
    # (planter rabbit id, reason): candidates with no recorded worktree-apply outcome, for
    # example a failure before the patch was applied. They are neither attempts nor git errors.
    indeterminate: tuple[tuple[str, str], ...] = ()
    cleanup_error: str = ""  # a worktree removal failure the planter reported, verbatim
    # Launched sessions among the recorded outcomes: equal to ``sessions_started`` when that is
    # exact, a known lower bound when it is None.
    sessions_started_seen: int = 0
    sessions_started_unavailable_reason: str = ""  # why ``sessions_started`` is None; "" when exact


class FreshBreeder(Protocol):
    def breed(self, req: FreshRequest) -> FreshResult:
        """Breed and prove fresh rabbits for ``req.promise``. Never raises for a planter fault."""
        ...


def no_witnesses_reason(path: Path | str) -> str:
    return f"{_NO_WITNESSES_PREFIX}{path}"


def evidence_reason(detail: str) -> str:
    return f"{REASON_EVIDENCE}{detail}"[:300]


def unavailable(reason: str) -> FreshResult:
    """A result that started nothing: no session, no candidate."""
    return FreshResult(available=False, unavailable_reason=reason, error="")


def unavailable_reason_of(result: FreshResult) -> str:
    """The reason that makes the Fresh_Proof ``did not run`` with the cause ``unavailable``.

    Returns "" when the result does not name one. The reasons are the ones of Requirement 13.8:
    the planter is not merged, there are no witnesses, the planter record is for another base
    commit, or the witnesses are red on the base commit.
    """
    reason = result.unavailable_reason
    if not reason:
        return ""
    if (
        reason in (REASON_NOT_MERGED, REASON_BASE_DIFFERS, REASON_WITNESSES_RED)
        or reason.startswith(_NO_WITNESSES_PREFIX)
        or reason.startswith(REASON_EVIDENCE)
    ):
        return reason
    return ""


def fresh_proof_outcome(result: FreshResult) -> tuple[str, str, str]:
    """``(proof, cause, reason)`` that a result implies before any candidate is judged.

    ``("did not run", "unavailable", <reason>)`` for an unavailable result (also a bridge
    that found the planter not merged), ``("did not run", "error", <error>)`` for a planter
    error that left no candidate, and ``("", "", "")`` when candidates are to be judged.
    """
    reason = unavailable_reason_of(result)
    if not result.available or reason:
        return "did not run", "unavailable", reason or result.unavailable_reason or REASON_NOT_MERGED
    if result.error and not result.candidates:
        return "did not run", "error", result.error
    return "", "", ""


def _is_refusal(line: str) -> bool:
    return line.startswith(_REFUSAL_PREFIX) or bool(_STATUS_FAILED.search(line) and _READ_TOOL.search(line))


class RefusalReport(NamedTuple):
    lines: tuple[str, ...]  # first 5 refusal lines seen, each cut at 300
    count: int | None  # exact number of refusals, or None when it is not known
    seen: int  # refusal lines seen: a lower bound when ``count`` is None
    unavailable_reason: str = ""  # why ``count`` is None; "" when the count is exact


def _count_unavailable(sessions: int, incomplete: str = "") -> str:
    parts = [incomplete] if incomplete else []
    if sessions:
        parts.append(
            f"{sessions} planter session(s) kept only a truncated output excerpt and a reason, and "
            "nothing proves that output is complete"
        )
    return "exact refusal count unknown: " + "; ".join(parts)


def refusal_report(sessions: Iterable[Any], *, incomplete: str = "") -> RefusalReport:
    """Guard refusals of planter sessions. An exact count only for "no planter session at all".

    A native ``SessionOutcome`` carries ``output_excerpt`` (at most 2000 characters, and ``""``
    when the planter discarded the output, e.g. after a failed ``git status``) and ``reason``,
    and nothing that says the captured output is complete. So the length of an excerpt, the
    absence of a refusal in the reason, ``launched`` or ``ran`` prove nothing, and every
    session makes the count None. The refusal lines found in excerpts and reasons are kept
    (first 5, each cut at 300) with ``seen`` as a lower bound; a reason line that is also in
    the excerpt is counted once. ``incomplete`` says why the given sessions may not be all of
    them (a planter stage that raised before it recorded its session's outcome); it also makes
    the count None, with that reason, even when no session is given. No session at all and
    nothing incomplete is a known zero. For output that really is complete, pass the strings to
    ``refusal_lines``.
    """
    found: list[str] = []
    count = 0
    for s in sessions:
        count += 1
        excerpt = getattr(s, "output_excerpt", "") or ""
        reason = getattr(s, "reason", "") or ""
        own = [ln[:GUARD_REFUSAL_CHARS] for ln in (raw.strip() for raw in excerpt.splitlines()) if _is_refusal(ln)]
        from_reason = [ln[:GUARD_REFUSAL_CHARS] for ln in (raw.strip() for raw in reason.splitlines()) if _is_refusal(ln)]
        found.extend(own + [ln for ln in from_reason if ln not in own])
    if count == 0 and not incomplete:
        return RefusalReport((), 0, 0)
    return RefusalReport(tuple(found[:GUARD_REFUSAL_LINES]), None, len(found), _count_unavailable(count, incomplete))


def refusal_lines(texts: Iterable[str]) -> tuple[tuple[str, ...], int]:
    """The first 5 guard refusal lines of the given outputs (each cut at 300) and the number SEEN.

    The number is the lines seen in these texts, not a total: use ``refusal_report`` for
    sessions, which says when the count is unknown.

    A refusal line starts with ``red-rabbit:`` or reports ``status: Failed`` for a read tool.
    The match is on the prefix and the status text only, never on the rest of a message.
    """
    found: list[str] = []
    for text in texts:
        for raw in (text or "").splitlines():
            line = raw.strip()
            if line.startswith(_REFUSAL_PREFIX) or (
                _STATUS_FAILED.search(line) and _READ_TOOL.search(line)
            ):
                found.append(line[:GUARD_REFUSAL_CHARS])
    return tuple(found[:GUARD_REFUSAL_LINES]), len(found)
