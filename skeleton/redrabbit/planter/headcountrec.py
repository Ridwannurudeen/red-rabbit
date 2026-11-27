"""Build the Headcount_Record: the ``DrillRecord`` that ``run_headcount`` counts back.

Follows the "Headcount_Record" table of the planter design. One ``CodeRabbit`` is
listed for every candidate or control for which a worktree was created and a patch
tried, whether it applied or not. A candidate refused before a worktree exists
is never passed in. A listed rabbit whose patch applied nowhere is put in
``plant_errors`` and in ``skipped_rabbit_ids`` by this module, so the count
balances. ``drillcmd.skipped_ids`` is deliberately not used: it keeps plant
errors out of the skipped list, which the headcount would count as a mismatch.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from redrabbit.drill import DrillLedger
from redrabbit.records import (
    CodeRabbit,
    Promise,
    drill_record_from_dict,
    drill_record_to_dict,
    DrillRecord,
)
from redrabbit.replay import _git_version, _patch_id, _version

NOT_APPLIED_REASON = "patch did not apply in any worktree"


def make_listed_rabbit(
    repo: Path, rabbit_id: str, promise_id: str, diff: str, claim: str, situation: str
) -> CodeRabbit:
    """A ``CodeRabbit`` for a candidate or control whose patch was tried."""
    return CodeRabbit(
        rabbit_id=rabbit_id,
        promise_id=promise_id,
        patch=diff,
        patch_id=_patch_id(Path(repo), diff, rabbit_id),
        claim=claim,
        situation=situation,
        status="planted",
    )


def build_headcount_record(
    *,
    repo: Path,
    base_commit: str,
    spec_file: str,
    spec_hash: str,
    listed: Sequence[CodeRabbit],
    ledger: DrillLedger,
    criteria: Sequence[Promise] = (),
    remote_snapshot: Mapping[str, Mapping[str, str]] | None = None,
    repo_files_sha256: str = "",
    started_at: str = "",
    ended_at: str = "",
) -> DrillRecord:
    """Build the record and send it through the JSON codec, as the headcount will read it."""
    ids = [r.rabbit_id for r in listed]
    if len(set(ids)) != len(ids):
        raise ValueError("headcount record: a rabbit id is listed twice")
    unknown = sorted(set(ledger.planted_ids) - set(ids))
    if unknown:
        raise ValueError(
            "headcount record: planted ids that are not listed: " + ", ".join(unknown)
        )
    skipped = [rid for rid in ids if rid not in ledger.planted_ids]
    plant_errors = dict(ledger.plant_errors)
    for rid in skipped:
        plant_errors.setdefault(rid, NOT_APPLIED_REASON)
    record = DrillRecord(
        base_commit=base_commit,
        spec_file=spec_file,
        spec_hash=spec_hash,
        rabbits=list(listed),
        answers={},
        baseline_answers=dict(ledger.baseline_answers),
        worktree_paths=list(ledger.worktree_paths),
        planted_count=ledger.planted_count,
        started_at=started_at,
        ended_at=ended_at,
        commands=[list(c) for c in ledger.commands],
        python_version=sys.version.split()[0],
        pytest_version=_version("pytest"),
        hypothesis_version=_version("hypothesis"),
        git_version=_git_version(Path(repo)),
        reviewer_answers_present=False,
        plant_errors=plant_errors,
        skipped_rabbit_ids=skipped,
        remote_snapshot={name: dict(refs) for name, refs in (remote_snapshot or {}).items()},
        reviewer_settings=None,
        repo_files_sha256=repo_files_sha256,
        repo_files_excluded=[],
        criteria=list(criteria),
        not_tested={},
    )
    return drill_record_from_dict(json.loads(json.dumps(drill_record_to_dict(record))))
