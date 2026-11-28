"""The only adapter between the hardener and the planter's stage functions.

Every call into ``redrabbit.planter`` sits in this file: ``pipeline.stage_witness``,
``stage_combined`` and ``stage_planter``, ``usage.read_usage`` and ``usage.credits_used``,
``rules.is_test_path``, ``claims.sanitize_promise_id`` and ``plantrecord.loads``. Planter
names are imported inside functions only, so this module loads (and the rest of the
hardener tests) without the planter.

Pinned against the planter as merged in this repository. The parameter lists below were
read from the merged sources, they are not taken from the planter design (which fixes the
names but not the lists). ``verify_pins()`` compares them with the live signatures.

    Merged planter commit: 30fb9dd3fe93b16d157525b986b9b5269abea09d
    (last commit that touched skeleton/redrabbit/planter on branch hardener-build:
    "Planter prompts: reword phrases shared with the lane C specs", 2026-11-24).
    ``git log`` on skeleton/redrabbit/planter also lists 9badb9a (group 5, the pipeline's
    last change) and 89b34cb (group 1, the first planter commit).

If the planter is not merged
----------------------------
``caps.check()`` reports the missing capabilities and a live run exits 1 with nothing
started (Requirement 4.1). If the bridge is reached anyway, ``PlanterBreeder`` starts no
planter session and returns a ``FreshResult`` with ``available`` false and the reason
``planter not merged``. The Fresh_Proof is then ``did not run`` with the cause
``unavailable`` (see ``fresh.fresh_proof_outcome``), the hole is NOT CLOSED with the failing
proof ``fresh``, and the Collateral_Proof still runs. The same result shape covers the other
unavailable reasons: no planter record, no witnesses, a planter record for another base
commit, and witnesses that are red on the base commit.

Proof evidence (Requirement 13.4)
---------------------------------
A candidate is judged against EVERY stored valid witness of the Planter_Out, as the planter's
own ``proof.run_proof`` does: all of them run together on the base commit, and the other
witnesses must stay green for the candidate. Each witness is read from
``witnesses/test_w<position>.py`` only (a plain file, never a link or reparse point), and
its bytes must hash to the sha256 that the planter record holds. A card the record names must
match too. A missing, altered or misplaced file gives the unavailable reason
``witness evidence inconsistent: ...`` and starts nothing. The whole ``planter-record.json``
is read without a size limit (``plantrecord.loads`` takes a valid record of any size); a single
witness or card keeps the planter's own limit (``WITNESS_FILE_LIMIT``, ``CARD_FILE_LIMIT``).

The combined check is global. The planter's ``stage_combined`` can drop a witness that fails
together with the others, run the survivors again and end green for them. The bridge keeps
that global result (the retained witnesses, the dropped ones with the planter's reason, and
green, red or error) under a fingerprint of the base commit and the verified witness set,
never under a promise id. Before it starts the planter stage of the requested promise, on the
first and on every cached evaluation alike, it decides that promise from the global result:
the promise breeds only when the check ended green, its own witness is retained and still
valid, and the run has not stopped. A dropped own witness is ``witnesses red on the base
commit`` for that promise alone; the other promises of the set may still breed. Only a
complete green or red result of a run that did not stop is cached: an infrastructure failure
(the planter's ``validity_did_not_run``), a worktree that could not be removed or a process
that escaped during the check is never cached and is never turned into red or green.
``FreshResult.evidence`` is the global evidence and is the same for every promise of the set;
the per-promise answer is ``unavailable_reason`` or ``error``.

Accounting
----------
The planter ledger is the authority on a candidate. ``planted_ids`` means the patch applied,
``plant_errors`` holds the real ``git apply`` message. ``reached_proof`` is set before the
patch is applied, so it proves nothing: a candidate with neither entry (for example a failure
before the apply) is reported in ``FreshResult.indeterminate`` with the planter's own reason,
is not a candidate attempt and gets no id, message or ledger entry. Worktree paths, commands
and retained entries always move to the hardener's ledger, also after an interrupt. Ids move
only through the explicit planter-to-fresh mapping; none is made up. (A merge helper in the
planter's headcount module is a later task and is not used here.)

Sessions and guard refusals
---------------------------
``stage_planter`` appends a ``SessionOutcome`` only after ``session.run_session`` returned. So
when the planter stage was started and raised before an outcome was recorded, an empty session
list proves nothing: ``sessions_started`` and ``guard_refusal_count`` are ``None``, their
``..._unavailable_reason`` says so, and ``sessions_started_seen`` keeps the known lower bound.
No planter stage, or a stage that returned without a session, is an exact 0. The planter
exposes at most a 2000-character output excerpt per session (empty when it discarded the
output) and a ``reason``, and nothing that proves the output is complete. So any planter
session makes ``guard_refusal_count`` ``None`` too; the snippets seen are kept. See
``fresh.refusal_report``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import importlib.util
import inspect
import re
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from redrabbit.hardener import proofarea
from redrabbit.hardener.fresh import (
    FRESH_PREFIX,
    REASON_BASE_DIFFERS,
    REASON_NOT_MERGED,
    REASON_WITNESSES_RED,
    UPSTREAM_EXCERPT_CHARS,
    FreshCandidate,
    FreshRequest,
    FreshResult,
    ProofEvidence,
    evidence_reason,
    no_witnesses_reason,
    refusal_report,
    unavailable,
)
from redrabbit.hardener.proofarea import ProofAreaError

__all__ = [
    "CARD_FILE_LIMIT", "CREDITS_USED_PARAMS", "DESCRIPTION_OF_PARAMS", "IS_TEST_PATH_PARAMS",
    "LIMITS_FIELDS", "LOADS_PARAMS", "PIPELINE_MODULE", "PLANTER_COMMIT", "PLANT_PLAN_FIELDS",
    "READ_USAGE_PARAMS", "RUN_CONTEXT_INIT_PARAMS", "SANITIZE_PROMISE_ID_PARAMS", "STAGE_COMBINED_PARAMS",
    "STAGE_PLANTER_PARAMS", "STAGE_WITNESS_PARAMS", "WITNESS_FILE_LIMIT", "WITNESS_STATE_FIELDS",
    "PlanterBreeder", "credits_used", "describe", "is_test_path", "load_planter_record",
    "planter_available", "read_usage", "sanitize_promise_id", "verify_pins",
]

# Merged planter commit these pins were read from (git log on skeleton/redrabbit/planter):
PLANTER_COMMIT = "30fb9dd3fe93b16d157525b986b9b5269abea09d"
PIPELINE_MODULE = "redrabbit.planter.pipeline"
REASON_CHARS = 300

# --- pinned parameter lists (names, in order), read from the merged planter -----------------
STAGE_WITNESS_PARAMS = ("ctx", "promise")        # pipeline.stage_witness(ctx, promise) -> WitnessState
STAGE_COMBINED_PARAMS = ("ctx",)                 # pipeline.stage_combined(ctx) -> bool
STAGE_PLANTER_PARAMS = ("ctx", "promise")        # pipeline.stage_planter(ctx, promise) -> PlanterState
READ_USAGE_PARAMS = ("repo", "kiro_cli", "timeout")   # usage.read_usage(...) -> CreditReading
CREDITS_USED_PARAMS = ("before", "after")        # usage.credits_used(before, after) -> (dict, float | None)
IS_TEST_PATH_PARAMS = ("path",)                  # rules.is_test_path(path) -> bool
SANITIZE_PROMISE_ID_PARAMS = ("promise_id",)     # claims.sanitize_promise_id(promise_id) -> str
LOADS_PARAMS = ("text",)                         # plantrecord.loads(text) -> PlanterRecord
DESCRIPTION_OF_PARAMS = ("bug_shape", "situation")    # output.description_of(...) -> str

# --- pinned shapes of the planter objects that the bridge builds ---------------------------
PLANT_PLAN_FIELDS = (
    "repo", "base_commit", "spec_folder", "requirements_sha256", "promises", "selected_ids", "out",
    "per_promise", "controls", "kiro_cli", "promise_option", "confirm_credits",
)
RUN_CONTEXT_INIT_PARAMS = ("plan", "ledger", "scratch_store", "limits")  # the first four fields
LIMITS_FIELDS = ("session", "witness", "usage")
WITNESS_STATE_FIELDS = (  # the fields that the bridge sets on a preloaded Valid_Witness
    "promise", "position", "session_state", "file_present", "valid", "original_source", "source",
    "card", "card_file", "store_file",
)

# Pinned planter constants: (module, name, value). The excerpt cap bounds the
# output a session keeps; it never makes a refusal count exact (see ``fresh.refusal_report``).
# The two size limits are the planter's own limits of a single file. The whole
# planter-record.json has none: ``plantrecord.loads`` reads a valid record of any size.
WITNESS_FILE_LIMIT = 65_536  # witness.MAX_WITNESS_BYTES: a larger witness fails the planter's check
CARD_FILE_LIMIT = 1_048_576  # session.MAX_FILE_BYTES: the planter never reads more of a card
_CONSTANT_PINS: tuple[tuple[str, str, object], ...] = (
    ("redrabbit.planter.session", "EXCERPT_CHARS", UPSTREAM_EXCERPT_CHARS),
    ("redrabbit.planter.witness", "MAX_WITNESS_BYTES", WITNESS_FILE_LIMIT),
    ("redrabbit.planter.session", "MAX_FILE_BYTES", CARD_FILE_LIMIT),
)

# --- where each pinned name lives ----------------------------------------------------------
_FUNCTION_PINS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (PIPELINE_MODULE, "stage_witness", STAGE_WITNESS_PARAMS),
    (PIPELINE_MODULE, "stage_combined", STAGE_COMBINED_PARAMS),
    (PIPELINE_MODULE, "stage_planter", STAGE_PLANTER_PARAMS),
    ("redrabbit.planter.usage", "read_usage", READ_USAGE_PARAMS),
    ("redrabbit.planter.usage", "credits_used", CREDITS_USED_PARAMS),
    ("redrabbit.planter.rules", "is_test_path", IS_TEST_PATH_PARAMS),
    ("redrabbit.planter.claims", "sanitize_promise_id", SANITIZE_PROMISE_ID_PARAMS),
    ("redrabbit.planter.plantrecord", "loads", LOADS_PARAMS),
    ("redrabbit.planter.output", "description_of", DESCRIPTION_OF_PARAMS),
)
_DATACLASS_PINS: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    # (module, class, names, how): "all" = exactly these fields, "prefix" = these come first,
    # "subset" = these exist
    ("redrabbit.planter.plan", "PlantPlan", PLANT_PLAN_FIELDS, "all"),
    ("redrabbit.planter.plan", "Limits", LIMITS_FIELDS, "all"),
    (PIPELINE_MODULE, "RunContext", RUN_CONTEXT_INIT_PARAMS, "prefix"),
    (PIPELINE_MODULE, "WitnessState", WITNESS_STATE_FIELDS, "subset"),
)


def planter_available() -> bool:
    """True when the planter's pipeline module can be found. Imports the package, not the pipeline."""
    try:
        return importlib.util.find_spec(PIPELINE_MODULE) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _module(name: str) -> Any:
    return importlib.import_module(name)


def verify_pins() -> list[str]:
    """Differences between the pinned names and the live planter. ``[]`` when they all match."""
    if not planter_available():
        return [REASON_NOT_MERGED]
    problems: list[str] = []
    for module, name, expected in _FUNCTION_PINS:
        try:
            func = getattr(_module(module), name)
            actual = tuple(inspect.signature(func).parameters)
        except (ImportError, AttributeError, TypeError, ValueError) as exc:
            problems.append(f"{module}.{name}: {type(exc).__name__}: {exc}")
            continue
        if actual != expected:
            problems.append(f"{module}.{name}: parameters {actual} differ from the pinned {expected}")
    for module, cls_name, expected, how in _DATACLASS_PINS:
        try:
            names = tuple(f.name for f in dataclasses.fields(getattr(_module(module), cls_name)))
        except (ImportError, AttributeError, TypeError) as exc:
            problems.append(f"{module}.{cls_name}: {type(exc).__name__}: {exc}")
            continue
        if how == "all" and names != expected:
            problems.append(f"{module}.{cls_name}: fields {names} differ from the pinned {expected}")
        elif how == "prefix" and names[: len(expected)] != expected:
            problems.append(f"{module}.{cls_name}: first fields {names[: len(expected)]} differ from {expected}")
        elif how == "subset" and not set(expected) <= set(names):
            problems.append(f"{module}.{cls_name}: missing fields {sorted(set(expected) - set(names))}")
    for module, name, value in _CONSTANT_PINS:
        try:
            actual = getattr(_module(module), name)
        except (ImportError, AttributeError) as exc:
            problems.append(f"{module}.{name}: {type(exc).__name__}: {exc}")
            continue
        if actual != value:
            problems.append(f"{module}.{name}: value {actual!r} differs from the pinned {value!r}")
    return problems


# --- thin wrappers: usage, rules, claims, record --------------------------------------------

def is_test_path(path: str) -> bool:
    return bool(_module("redrabbit.planter.rules").is_test_path(path=path))


def sanitize_promise_id(promise_id: str) -> str:
    return _module("redrabbit.planter.claims").sanitize_promise_id(promise_id=promise_id)


def load_planter_record(text: str) -> Any:
    """``plantrecord.loads``. Raises ``ValueError`` for text that is not a planter record."""
    return _module("redrabbit.planter.plantrecord").loads(text=text)


def describe(bug_shape: str, situation: str) -> str:
    return _module("redrabbit.planter.output").description_of(bug_shape=bug_shape, situation=situation)


def _cut(text: str, n: int = REASON_CHARS) -> str:
    return text if len(text) <= n else text[:n]


def _null_reading(reason: str, text: str | None = None) -> dict[str, Any]:
    return {"text": text or None, "figures": {}, "reason": _cut(reason)}


def _world_attr(world: Any, name: str) -> Any:
    value = getattr(world, name, None)
    if value is None:
        value = getattr(getattr(world, "plan", None), name, None)
    return value


def read_usage(world: Any) -> dict[str, Any]:
    """One Credit_Reading as ``{"text", "figures", "reason"}``. Never raises.

    ``world`` names the repository and the ``--kiro-cli`` prefix, either directly (``repo`` and
    ``kiro_cli``) or through a ``plan`` attribute. ``figures`` maps a name to
    ``{"used": <float>, "total": <float>}``. A reading that could not be taken holds
    ``figures == {}`` and the reason.
    """
    try:
        if not planter_available():
            return _null_reading(REASON_NOT_MERGED)
        repo = _world_attr(world, "repo")
        kiro_cli = _world_attr(world, "kiro_cli")
        if repo is None or not kiro_cli:
            return _null_reading("no repository or kiro-cli command to read the usage with")
        usage = _module("redrabbit.planter.usage")
        reading = usage.read_usage(repo=Path(repo), kiro_cli=tuple(kiro_cli))
        figures = {
            str(name): {"used": float(used), "total": float(total)}
            for name, (used, total) in dict(reading.figures).items()
        }
        reason = str(reading.reason or "")
        text = str(reading.text) if reading.text else None
        if reason:
            return {"text": text, "figures": {}, "reason": _cut(reason)}
        return {"text": text, "figures": figures, "reason": ""}
    except Exception as exc:  # noqa: BLE001 - a reading never stops the run
        return _null_reading(f"the usage reading failed: {type(exc).__name__}: {exc}")


def credits_used(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> dict[str, Any]:
    """Per-name differences and their sum for two ``read_usage`` results.

    Returns ``{"by_name": {...}, "total": <float or None>}``. The total is ``None`` when it
    cannot be computed (a missing or null reading, a changed name set or a negative
    difference), and also when the planter is not merged. Never raises.
    """
    empty: dict[str, Any] = {"by_name": {}, "total": None}
    try:
        if before is None or after is None or not planter_available():
            return empty
        usage = _module("redrabbit.planter.usage")

        def rebuild(reading: Mapping[str, Any]) -> Any:
            figures = {
                name: (float(f["used"]), float(f["total"])) for name, f in dict(reading["figures"]).items()
            }
            return usage.CreditReading(
                text=str(reading.get("text") or ""), figures=figures, reason=str(reading.get("reason") or ""),
            )

        by_name, total = usage.credits_used(before=rebuild(before), after=rebuild(after))
        return {"by_name": {k: float(v) for k, v in by_name.items()}, "total": total}
    except Exception:  # noqa: BLE001 - a difference never stops the run
        return empty


# --- the breeder -----------------------------------------------------------------------------

def _fresh_id(position: int, promise_id: str, k: int, taken: set[str]) -> str:
    """``fresh-p<position>-<sanitized id>-r<k>``, with ``-<n>`` appended until it is free."""
    base = f"{FRESH_PREFIX}p{position}-{sanitize_promise_id(promise_id)}-r{k}"
    candidate, n = base, 0
    while candidate in taken:
        n += 1
        candidate = f"{base}-{n}"
    taken.add(candidate)
    return candidate


@dataclasses.dataclass(frozen=True)
class _Verified:
    """One stored valid witness whose bytes were checked against the planter record."""

    promise_id: str
    position: int
    data: bytes
    sha256: str
    card: bytes | None


@dataclasses.dataclass(frozen=True)
class _Located:
    evidence: ProofEvidence
    witnesses: tuple[_Verified, ...]


@dataclasses.dataclass(frozen=True)
class _Attempts:
    candidates: tuple[FreshCandidate, ...]
    mapping: dict[str, str]  # planter rabbit id -> fresh id, for every id the ledger transfer maps
    indeterminate: tuple[tuple[str, str], ...]


@dataclasses.dataclass(frozen=True)
class _Combined:
    """The global result of one combined check of one verified witness set on one base commit.

    ``state`` is ``green`` (the check ended green for ``retained``), ``red`` (the planter's
    ``base red``: the base commit is red for the set) or ``error`` (a run did not complete, or
    the check ended without a result; ``detail`` is the planter error). ``dropped`` are the
    witnesses the check excluded, with the planter's reason. The result is the same for every
    promise of the set; which promise may breed is decided per request (``_eligibility``).
    ``cacheable`` is true only for a green or red result of a run that did not stop.
    """

    state: str
    retained: tuple[str, ...]
    dropped: tuple[tuple[str, str], ...]
    detail: str = ""
    cacheable: bool = False


_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
# Why a planter stage that raised leaves the session record incomplete (``FreshResult``).
_STAGE_RAISED = (
    "the planter stage raised before it recorded the outcome of its session, so a session may "
    "have run without a record"
)


def _transfer(target: Any, source: Any, mapping: Mapping[str, str]) -> None:
    """Add the planter's private ledger to the hardener's ledger through the explicit mapping.

    Worktree paths, commands and retained entries are appended so the headcount sees every
    worktree, also those of a run that stopped half way. A planted id or an apply error moves
    only under the fresh id that ``mapping`` names; an id without a mapping is not moved and
    no id is made up for it (the caller lists it as indeterminate).
    """
    for path in source.worktree_paths:
        if path not in target.worktree_paths:
            target.worktree_paths.append(path)
    target.planted_ids.update(mapping[rid] for rid in source.planted_ids if rid in mapping)
    for rid, message in source.plant_errors.items():
        if rid in mapping:
            target.plant_errors[mapping[rid]] = message
    target.commands.extend(source.commands)
    target.retained_entries.extend(source.retained_entries)


class PlanterBreeder:
    """The real ``FreshBreeder``. ``plan`` (the hardener's plan) is kept for later tasks and not read."""

    def __init__(self, plan: Any = None) -> None:
        self.plan = plan
        # Evidence fingerprint -> the global result of the combined check. The combined stage is a
        # property of the base commit and the exact verified witness set, not of a promise id, so
        # the key is the fingerprint of ``ProofEvidence`` and the value holds no per-promise answer.
        self._combined: dict[str, _Combined] = {}

    # keyword-only wrappers of the pinned stage functions
    def stage_witness(self, *, ctx: Any, promise: Any) -> Any:
        return _module(PIPELINE_MODULE).stage_witness(ctx=ctx, promise=promise)

    def stage_combined(self, *, ctx: Any) -> bool:
        return bool(_module(PIPELINE_MODULE).stage_combined(ctx=ctx))

    def stage_planter(self, *, ctx: Any, promise: Any) -> Any:
        return _module(PIPELINE_MODULE).stage_planter(ctx=ctx, promise=promise)

    # availability ------------------------------------------------------------------------
    def _locate(self, req: FreshRequest) -> FreshResult | _Located:
        """Every stored valid witness, verified against the planter record, or an unavailable result.

        Requirement 13.4 judges a candidate against all valid witnesses of the Planter_Out, so
        all of them are loaded. Each one must be at the one place the planter writes it
        (``witnesses/test_w<position>.py``), be a plain file (no link or reparse point), and
        hash to the sha256 of the record (the planter hashes the exported bytes). A card that
        the record names must be at ``witnesses/card_w<position>.json`` and hold the recorded
        situations. Anything else is a refusal, and nothing outside the verified folder is read.

        The parent comes first: the Planter_Out must be a plain folder, then the witnesses folder, then the
        record is read, and no descendant is probed, opened or listed before its parent has been
        checked. Only an actual ``FileNotFoundError`` (the ``__cause__`` of the ``ProofAreaError``) in
        this first block means that the optional evidence is not there (``no witnesses at <path>``).
        A permission error, a link, a file where a folder belongs or any other fault is inconsistent
        evidence, never absence: a cheap exists check would call all of them absent. A witness that is
        missing or altered once a valid record has been read is inconsistent evidence as well.
        """
        out = Path(req.planter_out)
        record_file, folder = out / "planter-record.json", out / "witnesses"
        try:
            proofarea.require_plain_dir(out, "planter out")
            proofarea.require_plain_dir(folder, "witnesses folder")
            text = proofarea.read_regular(record_file)  # no limit: the planter's loader has none
        except ProofAreaError as exc:
            if isinstance(exc.__cause__, FileNotFoundError):
                return unavailable(no_witnesses_reason(out))
            return unavailable(evidence_reason(str(exc)))
        try:
            record = load_planter_record(text.decode("utf-8"))
        except (UnicodeError, ValueError):
            return unavailable(no_witnesses_reason(out))
        if record.run.base_commit != req.base_commit:
            return unavailable(REASON_BASE_DIFFERS)

        criteria = tuple(req.spec.criteria)
        default = folder / f"test_w{req.position}.py"
        entry = next((p for p in record.promises if p.promise_id == req.promise.id), None)
        own = entry.witness if entry is not None else None
        if entry is None or own is None or not own.valid:
            return unavailable(no_witnesses_reason(default))
        if req.position < 1 or req.position > len(criteria) or criteria[req.position - 1].id != req.promise.id \
                or entry.position != req.position:
            return unavailable(evidence_reason(
                f"position {req.position} of {req.promise.id!r} does not match the planter record"))

        verified: list[_Verified] = []
        excluded: list[tuple[str, str]] = []
        seen_ids: set[str] = set()
        seen_positions: set[int] = set()
        for p in sorted(record.promises, key=lambda e: e.position):
            w = p.witness
            if w is None:
                excluded.append((p.promise_id, "no witness"))
                continue
            if not w.valid:
                excluded.append((p.promise_id, _cut(w.invalid_reason or "invalid")))
                continue
            try:
                verified.append(self._verify(out, folder, p, w, criteria, seen_ids, seen_positions))
            except (ProofAreaError, UnicodeError, ValueError) as exc:
                return unavailable(evidence_reason(f"{p.promise_id}: {exc}"))
        evidence = ProofEvidence(
            base_commit=req.base_commit,
            witnesses=tuple((v.promise_id, v.position, v.sha256) for v in verified),
            excluded=tuple(excluded),
        )
        return _Located(evidence, tuple(verified))

    @staticmethod
    def _verify(out: Path, folder: Path, p: Any, w: Any, criteria: tuple[Any, ...],
                seen_ids: set[str], seen_positions: set[int]) -> _Verified:
        pos = p.position
        if not isinstance(pos, int) or pos < 1 or pos > len(criteria) or criteria[pos - 1].id != p.promise_id:
            raise ValueError(f"position {pos!r} does not match the spec")
        if p.promise_id in seen_ids or pos in seen_positions:
            raise ValueError("duplicate promise or position in the record")
        seen_ids.add(p.promise_id)
        seen_positions.add(pos)
        expected = f"witnesses/test_w{pos}.py"
        if w.file != expected:
            raise ValueError(f"witness path {w.file!r} is not {expected!r}")
        if not isinstance(w.sha256, str) or not _SHA256.match(w.sha256):
            raise ValueError("the record holds no sha256 for the witness")
        data = proofarea.read_regular(folder / f"test_w{pos}.py", WITNESS_FILE_LIMIT)
        if hashlib.sha256(data).hexdigest() != w.sha256:
            raise ValueError(f"witness bytes differ from the sha256 of the planter record ({expected})")
        data.decode("utf-8")
        card: bytes | None = None
        if w.card is not None:
            card_expected = f"witnesses/card_w{pos}.json"
            if w.card.file != card_expected:
                raise ValueError(f"card path {w.card.file!r} is not {card_expected!r}")
            card = proofarea.read_regular(folder / f"card_w{pos}.json", CARD_FILE_LIMIT)
            if _card_situations(card) != list(w.card.situations):
                raise ValueError(f"card situations differ from the planter record ({card_expected})")
        return _Verified(p.promise_id, pos, data, w.sha256, card)

    # the run -------------------------------------------------------------------------------
    def breed(self, req: FreshRequest) -> FreshResult:
        if not planter_available():
            return unavailable(REASON_NOT_MERGED)
        located = self._locate(req)
        if isinstance(located, FreshResult):
            return located
        return self._run(req, located)

    def _run(self, req: FreshRequest, located: _Located) -> FreshResult:
        pipeline = _module(PIPELINE_MODULE)
        plan_mod = _module("redrabbit.planter.plan")
        procguard = _module("redrabbit.procguard")
        from redrabbit.drill import DrillLedger

        store = Path(tempfile.mkdtemp(prefix="rr-fresh-"))
        planter_ledger = DrillLedger()
        attempts: _Attempts | None = None
        evidence = located.evidence
        error = unavailable_reason = stopped = cleanup_error = sessions_note = ""
        escapes: list[str] = []
        sessions_seen = 0
        report = refusal_report(())
        ctx: Any = None
        stage = "not started"  # of the planter stage: "not started", "raised" or "returned"
        stage_from = 0  # sessions recorded before the planter stage started
        try:
            try:
                criteria = tuple(req.spec.criteria)
                plan = plan_mod.PlantPlan(
                    repo=Path(req.repo), base_commit=req.base_commit, spec_folder=req.spec.spec_rel,
                    requirements_sha256=req.spec.sha256, promises=criteria,
                    selected_ids=tuple(v.promise_id for v in located.witnesses), out=store / "out",
                    per_promise=req.count, controls=False, kiro_cli=tuple(req.kiro_cli),
                    promise_option=None, confirm_credits=True,
                )
                ctx = pipeline.RunContext(plan, planter_ledger, store, plan_mod.Limits())
                self._preload(ctx, req, located)
                baseline = len(procguard.escapes_pending())
                fingerprint = evidence.fingerprint
                combined = self._combined.get(fingerprint)
                if combined is None:
                    combined = self._check(procguard, ctx, located, baseline)
                    if combined.cacheable:
                        self._combined[fingerprint] = combined
                else:
                    self._restore(ctx, combined)
                evidence = self._settle(evidence, combined)
                # The answer for this promise, decided again from the global result each time.
                answer, detail = self._eligibility(pipeline, ctx, combined, req.promise.id)
                if answer == "red":
                    unavailable_reason = REASON_WITNESSES_RED
                elif answer == "error":
                    error = detail
                elif answer == "eligible":
                    stage_from, stage = len(ctx.sessions), "raised"
                    planted = self.stage_planter(ctx=ctx, promise=req.promise)
                    stage = "returned"
                    if planted.session_state == "did not run":
                        error = f"planter error: SessionDidNotRun: {_cut(planted.reason)}"
                # "stopped": no planter stage; ``stopped`` below says why
                pending = procguard.escapes_pending()
                escapes.extend(pending[baseline:])
            except Exception as exc:  # noqa: BLE001 - reported, partial candidates are kept
                error = f"planter error: {type(exc).__name__}: {exc}"
            if ctx is not None:
                attempts = self._attempts(req, ctx, planter_ledger)
                for session in ctx.sessions:
                    escapes.extend(e for e in session.escapes if e not in escapes)
                stopped = str(ctx.stop or "")
                cleanup_error = str(ctx.removal_error or "")
                if escapes and not stopped:
                    stopped = _cut(f"a process escaped a contained session: {escapes[0]}")
                # A raised planter stage with no recorded planter outcome proves no count.
                incomplete = ""
                if stage == "raised" and not any(s.role == "planter" for s in ctx.sessions[stage_from:]):
                    incomplete = _STAGE_RAISED
                report = refusal_report((s for s in ctx.sessions if s.role == "planter"), incomplete=incomplete)
                sessions_seen = int(ctx.sessions_started)
                if incomplete:
                    sessions_note = (
                        f"exact number of started sessions unknown: {incomplete}; "
                        "sessions_started_seen is a lower bound"
                    )
        finally:
            # Also on an interrupt: what the planter's ledger holds is real evidence.
            try:
                if attempts is None and ctx is not None:
                    try:
                        attempts = self._attempts(req, ctx, planter_ledger)
                    except Exception:  # noqa: BLE001 - the worktree evidence below still moves
                        attempts = None
                _transfer(req.ledger, planter_ledger, attempts.mapping if attempts is not None else {})
            finally:
                shutil.rmtree(store, ignore_errors=True)
        return FreshResult(
            available=True, unavailable_reason=unavailable_reason, error=error,
            candidates=attempts.candidates if attempts is not None else (),
            sessions_started=None if sessions_note else sessions_seen, escapes=tuple(dict.fromkeys(escapes)),
            stopped=stopped, guard_refusals=report.lines, guard_refusal_count=report.count,
            guard_refusal_seen=report.seen, guard_refusal_unavailable_reason=report.unavailable_reason,
            evidence=evidence, indeterminate=attempts.indeterminate if attempts is not None else (),
            cleanup_error=cleanup_error, sessions_started_seen=sessions_seen,
            sessions_started_unavailable_reason=sessions_note,
        )

    def _check(self, procguard: Any, ctx: Any, located: _Located, baseline: int) -> _Combined:
        """Run the planter's combined stage once and read its global result from the context.

        ``stage_combined`` returns True when the check ended green for the witnesses it kept;
        it may have dropped some (``COMBINED_REASON``) and run the survivors again. A witness
        with ``validity_did_not_run`` means a run did not complete: the result is ``error``. As
        the pipeline does between its stages, a process that escaped during the check stops the
        run. Only a green or red result of a run that did not stop is cacheable.
        """
        green = self.stage_combined(ctx=ctx)
        states = [(v.promise_id, ctx.witnesses[v.promise_id]) for v in located.witnesses]
        retained = tuple(pid for pid, w in states if w.valid)
        dropped = tuple(
            (pid, _cut(w.reason or w.validity_did_not_run or "invalid")) for pid, w in states if not w.valid
        )
        infra = next((w.validity_did_not_run for _pid, w in states if w.validity_did_not_run), "")
        if infra:
            state, detail = "error", f"planter error: {_cut(infra)}"
        elif green:
            state, detail = "green", ""
        elif ctx.stop_reason == "base red":
            state, detail = "red", ""
        else:
            state, detail = "error", "planter error: the combined check ended without a result"
        pending = procguard.escapes_pending()
        if len(pending) > baseline and not ctx.stop:
            ctx.stop = _cut(f"a process escaped a contained session: {pending[baseline]}")
        cacheable = state in ("green", "red") and not ctx.stop
        return _Combined(state, retained, dropped, detail, cacheable)

    @staticmethod
    def _restore(ctx: Any, combined: _Combined) -> None:
        """Put a cached global result into this run's context, as the planter's stage left it."""
        for pid, reason in combined.dropped:
            w = ctx.witnesses.get(pid)
            if w is not None:
                w.valid = False
                w.reason = reason
        if combined.state == "red":
            ctx.stop_reason = "base red"

    @staticmethod
    def _eligibility(pipeline: Any, ctx: Any, combined: _Combined, promise_id: str) -> tuple[str, str]:
        """The answer for ``promise_id``, read from the global result before any planter stage.

        ``("eligible", "")`` only when the check ended green, this promise's witness is one of
        the retained ones and still valid in the context, and the run has not stopped.
        ``("red", "")`` when the base commit is red for the set, or when this witness failed on
        the base commit in a combined run that completed (the planter's own reasons).
        ``("error", <planter error>)`` when the check did not complete for this witness or left
        it in no known state. ``("stopped", "")`` when the run stopped during the check.
        """
        w = ctx.witnesses.get(promise_id)
        if combined.state == "red":
            return "red", ""
        if w is not None and not w.valid and w.reason in (pipeline.COMBINED_REASON, pipeline.BASE_RED_REASON):
            return "red", ""
        if w is not None and w.validity_did_not_run:
            return "error", f"planter error: {_cut(w.validity_did_not_run)}"
        if combined.state != "green":
            return "error", combined.detail or "planter error: the combined check ended without a result"
        if w is None or not w.valid or promise_id not in combined.retained:
            reason = (w.reason if w is not None else "") or "the witness is not valid"
            return "error", f"planter error: WitnessNotValid: {_cut(reason)}"
        if ctx.stop:
            return "stopped", ""
        return "eligible", ""

    @staticmethod
    def _settle(evidence: ProofEvidence, combined: _Combined) -> ProofEvidence:
        """The global evidence after the check: the retained witnesses, the dropped ones moved to
        ``excluded`` with the planter's reason, and the result of the whole check."""
        keep = set(combined.retained)
        return dataclasses.replace(
            evidence,
            witnesses=tuple(w for w in evidence.witnesses if w[0] in keep),
            excluded=evidence.excluded + combined.dropped,
            combined=combined.state,
        )

    @staticmethod
    def _preload(ctx: Any, req: FreshRequest, located: _Located) -> None:
        """Preload every verified witness, as the planter left it, as a Valid_Witness. No stage runs."""
        pipeline = _module(PIPELINE_MODULE)
        store = Path(ctx.scratch_store)
        criteria = tuple(req.spec.criteria)
        for v in located.witnesses:
            state = pipeline.WitnessState(promise=criteria[v.position - 1], position=v.position)
            state.session_state = "ran"
            state.file_present = True
            state.valid = True
            state.original_source = v.data
            state.source = v.data.decode("utf-8")
            state.store_file = store / state.file_name
            state.store_file.write_bytes(v.data)
            if v.card is not None:
                state.card_file = store / f"card_w{v.position}.json"
                state.card_file.write_bytes(v.card)
                state.card = _card_situations(v.card)
            ctx.witnesses[v.promise_id] = state

    @staticmethod
    def _attempts(req: FreshRequest, ctx: Any, planter_ledger: Any) -> _Attempts:
        """One ``FreshCandidate`` for every candidate the planter's ledger records as tried.

        The ledger is the authority: ``planted_ids`` (the patch applied) and ``plant_errors``
        (``git apply`` refused it, with the real message). ``reached_proof`` is set before the
        patch is applied, so it is not evidence of an attempt. A candidate with neither
        record, or with both, is indeterminate; so is a ledger entry no candidate owns.
        Nothing indeterminate gets a fresh id, a git message or a ledger entry.
        """
        state = ctx.planters.get(req.promise.id)
        planted, errors = set(planter_ledger.planted_ids), dict(planter_ledger.plant_errors)
        taken: set[str] = set(req.taken_ids) | set(req.ledger.planted_ids) | set(req.ledger.plant_errors) \
            | set(getattr(req.ledger, "skipped_ids", ()))
        mapping: dict[str, str] = {}
        out: list[FreshCandidate] = []
        indeterminate: list[tuple[str, str]] = []
        owned: set[str] = set()
        for c in (state.candidates if state is not None else ()):
            owned.add(c.rabbit_id)
            in_planted, in_errors = c.rabbit_id in planted, c.rabbit_id in errors
            if in_planted and in_errors:
                indeterminate.append((c.rabbit_id, "the planter ledger holds both an applied and an error entry"))
                continue
            if not (in_planted or in_errors):
                if c.reached_proof and c.diff:
                    indeterminate.append((c.rabbit_id, _cut(c.reason) or "no worktree outcome was recorded"))
                continue
            fresh_id = _fresh_id(req.position, req.promise.id, c.k, taken)
            mapping[c.rabbit_id] = fresh_id
            applied = in_planted
            novel = bool(c.patch_id) and c.patch_id not in req.drill_patch_ids
            accepted = applied and c.kind == "rabbit" and novel
            if accepted:
                stage = ""
            elif applied and c.kind == "rabbit":
                stage = "novelty"
            elif not applied:
                stage = c.stage or "apply"
            else:
                stage = c.stage or "did not run"
            claim = c.claim
            bug_shape = claim.bug_shape if claim is not None else ""
            situation = claim.situation if claim is not None else ""
            out.append(FreshCandidate(
                rabbit_id=fresh_id, planter_rabbit_id=c.rabbit_id, patch=c.diff or "", patch_id=c.patch_id,
                claim=describe(bug_shape, situation) if claim is not None else "", situation=situation,
                bug_shape=bug_shape, quote=c.quote or c.quote_given, accepted=accepted, reject_stage=stage,
                applied=applied, apply_error="" if applied else errors[c.rabbit_id],
            ))
        for rid in sorted((planted | set(errors)) - owned):
            indeterminate.append((rid, "no candidate of the planter state owns this ledger entry"))
        return _Attempts(tuple(out), mapping, tuple(indeterminate))


def _card_situations(card_bytes: bytes) -> list[str] | None:
    """The situations of a witness card, or None when the card is not the planter's shape."""
    import json

    try:
        data = json.loads(card_bytes.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError):
        return None
    items = data.get("situations") if isinstance(data, dict) else None
    if isinstance(items, list) and all(isinstance(s, str) for s in items):
        return list(items)
    return None
