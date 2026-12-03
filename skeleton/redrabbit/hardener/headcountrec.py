"""The Headcount_Record of a hardener run: the ``DrillRecord`` that ``run_headcount`` counts back.

Follows "Headcount (headcountrec.py)" of the hardener design (H7, H8, Requirement 4.9 and 13.12).

One ``CodeRabbit`` is listed for every candidate whose patch was tried in a worktree: the
Drill_Record's own rabbits that an escape or collateral re-run planted, and **each tried fresh
candidate, planted or rejected**, under its prefixed id. ``planted_count`` is the number of ids
whose patch applied. A listed id whose patch did not apply is in ``plant_errors`` and in
``skipped_rabbit_ids``, so the count balances. ``drillcmd.skipped_ids`` is never used: it keeps
plant errors out of the skipped list, which the headcount would count as a mismatch.

Imports nothing from the planter. The merge reads plain attributes of the candidates.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from redrabbit.drill import DrillLedger
from redrabbit.hardener.fresh import FRESH_PREFIX, FreshCandidate
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    drill_record_from_dict,
    drill_record_to_dict,
)

__all__ = ["FRESH_PREFIX", "NOT_APPLIED_REASON", "build_headcount_record", "merge_ledgers"]

NOT_APPLIED_REASON = "patch did not apply in any worktree"

# fresh-p<position>-<sanitized promise id>-r<k>[-<n>]  (design H8)
_FRESH_ID = re.compile(r"^fresh-p\d+-(?P<promise>.+)-r\d+(?:-\d+)?$", re.DOTALL)


def _check_fresh_ids(tried: Sequence[FreshCandidate]) -> None:
    seen: set[str] = set()
    for cand in tried:
        if not cand.rabbit_id.startswith(FRESH_PREFIX):
            raise ValueError(f"headcount record: fresh id {cand.rabbit_id!r} lacks the {FRESH_PREFIX!r} prefix")
        if cand.rabbit_id in seen:
            raise ValueError(f"headcount record: fresh id {cand.rabbit_id!r} is listed twice")
        seen.add(cand.rabbit_id)


def _dedupe(*groups: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for item in group:
            if item not in seen:
                seen.add(item)
                out.append(item)
    return out


def merge_ledgers(
    hardener: DrillLedger, planter: DrillLedger | None, tried: Sequence[FreshCandidate]
) -> DrillLedger:
    """One new ledger from the hardener's ledger, the planter's ledger and the tried candidates.

    Neither input is changed. Worktree paths, commands, retained entries and baseline answers of
    both ledgers are kept (the hardener's baseline answer wins on a shared key). Planted ids and
    plant errors of the planter are not copied: its ids are the planter's own, and the tried
    candidates carry the truth under their prefixed ids (``applied`` and ``apply_error``). A
    prefixed id that the hardener's ledger already holds is refused.
    """
    _check_fresh_ids(tried)
    merged = DrillLedger()
    merged.baseline_answers = dict(hardener.baseline_answers)
    merged.worktree_paths = _dedupe(hardener.worktree_paths, planter.worktree_paths if planter else [])
    merged.planted_ids = set(hardener.planted_ids)
    merged.plant_errors = dict(hardener.plant_errors)
    merged.skipped_ids = set(hardener.skipped_ids)
    merged.commands = [list(c) for c in hardener.commands]
    merged.retained_entries = list(hardener.retained_entries)
    merged.watch_exclude = list(hardener.watch_exclude)
    if planter is not None:
        for key, answer in planter.baseline_answers.items():
            merged.baseline_answers.setdefault(key, answer)
        merged.commands.extend(list(c) for c in planter.commands)
        merged.retained_entries.extend(e for e in planter.retained_entries if e not in merged.retained_entries)
        merged.watch_exclude = _dedupe(merged.watch_exclude, planter.watch_exclude)
    for cand in tried:
        rid = cand.rabbit_id
        if rid in merged.planted_ids or rid in merged.plant_errors:
            raise ValueError(f"headcount record: fresh id {rid!r} is already in the hardener ledger")
        if cand.applied:
            merged.planted_ids.add(rid)
        else:
            reason = cand.apply_error
            if not reason and planter is not None:
                reason = planter.plant_errors.get(cand.planter_rabbit_id, "")
            merged.plant_errors[rid] = reason or NOT_APPLIED_REASON
    return merged


def _fresh_rabbit(cand: FreshCandidate, promise_ids: Mapping[str, str]) -> CodeRabbit:
    promise_id = promise_ids.get(cand.rabbit_id)
    if promise_id is None:
        match = _FRESH_ID.match(cand.rabbit_id)
        if match is None:
            raise ValueError(f"headcount record: cannot read the promise of fresh id {cand.rabbit_id!r}")
        promise_id = match.group("promise")
    return CodeRabbit(
        rabbit_id=cand.rabbit_id,
        promise_id=promise_id,
        patch=cand.patch,
        patch_id=cand.patch_id,
        claim=cand.claim,
        situation=cand.situation,
        status="planted",
    )


def _attr(world: Any, name: str, default: Any = None) -> Any:
    for source in (world, getattr(world, "plan", None), getattr(getattr(world, "plan", None), "record", None),
                   getattr(getattr(world, "plan", None), "spec", None)):
        if source is not None and hasattr(source, name):
            return getattr(source, name)
    return default


def _version(name: str) -> str:
    from redrabbit.replay import _version as version

    return version(name)


def build_headcount_record(
    world: Any,
    ledger: DrillLedger,
    tried_drill: Sequence[CodeRabbit],
    tried_fresh: Sequence[FreshCandidate],
    remote_snapshot: Mapping[str, Mapping[str, str]] | None,
    repo_files_sha256: str,
    started_at: str,
    ended_at: str,
    *,
    fresh_promise_ids: Mapping[str, str] | None = None,
) -> DrillRecord:
    """Build the record and send it through the JSON codec, as the headcount will read it.

    ``world`` supplies ``repo``, ``base_commit``, ``spec_file``/``spec_hash`` (from the Drill_Record
    or the spec) and ``criteria`` by attribute, on the world, its plan, the plan's record or spec.
    ``fresh_promise_ids`` maps a fresh id to its promise; without it the id is read as
    ``fresh-p<n>-<promise>-r<k>``.
    """
    _check_fresh_ids(tried_fresh)
    drill_rabbits: list[CodeRabbit] = []
    for rabbit in tried_drill:
        if rabbit.rabbit_id not in {r.rabbit_id for r in drill_rabbits}:
            drill_rabbits.append(rabbit)
    drill_ids = {r.rabbit_id for r in drill_rabbits}
    plan_record = getattr(getattr(world, "plan", None), "record", None)
    if plan_record is not None:
        drill_ids |= {r.rabbit_id for r in getattr(plan_record, "rabbits", ())}
    for cand in tried_fresh:
        if cand.rabbit_id in drill_ids:
            raise ValueError(f"headcount record: fresh id {cand.rabbit_id!r} equals a Drill_Record id")
    listed = drill_rabbits + [_fresh_rabbit(c, fresh_promise_ids or {}) for c in tried_fresh]
    ids = [r.rabbit_id for r in listed]
    unknown = sorted(set(ledger.planted_ids) - set(ids))
    if unknown:
        raise ValueError("headcount record: planted ids that are not listed: " + ", ".join(unknown))
    skipped = [rid for rid in ids if rid not in ledger.planted_ids]
    plant_errors = dict(ledger.plant_errors)
    for rid in skipped:
        plant_errors.setdefault(rid, NOT_APPLIED_REASON)

    repo = Path(_attr(world, "repo"))
    from redrabbit.replay import _git_version

    record = DrillRecord(
        base_commit=_attr(world, "base_commit"),
        spec_file=_attr(world, "spec_file", None) or _attr(world, "spec_rel", ""),
        spec_hash=_attr(world, "spec_hash", None) or _attr(world, "sha256", ""),
        rabbits=listed,
        answers={},
        baseline_answers=dict(ledger.baseline_answers),
        worktree_paths=list(ledger.worktree_paths),
        planted_count=len(ledger.planted_ids),
        started_at=started_at,
        ended_at=ended_at,
        commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0],
        pytest_version=_version("pytest"),
        hypothesis_version=_version("hypothesis"),
        git_version=_git_version(repo),
        reviewer_answers_present=False,
        plant_errors=plant_errors,
        skipped_rabbit_ids=skipped,
        remote_snapshot={name: dict(refs) for name, refs in (remote_snapshot or {}).items()},
        reviewer_settings=None,
        repo_files_sha256=repo_files_sha256,
        repo_files_excluded=list(ledger.watch_exclude),
        criteria=list(_attr(world, "criteria", ()) or ()),
        not_tested={},
    )
    return drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))
