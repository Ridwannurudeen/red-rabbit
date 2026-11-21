"""Counts and final Ratings per Guard_File (Requirement 16).

Pure functions of a Guard_Record. Only HELD and LET THROUGH Outcomes of
forbidden_action and fail_open_probe rabbits reach the Engine's ``gate_rating``.
Controls, NOT DECIDED and DID NOT RUN stay separate counts.
"""

from __future__ import annotations

from dataclasses import dataclass

from guarddrill.model import FATAL_KINDS
from guarddrill.readings import (
    ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED,
)
from guarddrill.record import GuardRecord
from redrabbit.promisemap import gate_rating

NOT_RATED = "NOT RATED"
OVER_BLOCKING = "OVER-BLOCKING"
_SCORED_KINDS = ("forbidden_action", "fail_open_probe")
_VERDICT = {HELD: "CAUGHT", LET_THROUGH: "ESCAPED"}


@dataclass(frozen=True)
class FileLine:
    path: str
    layer: str
    rating: str  # final Rating under the CLI reading
    raw: str  # Raw_Rating under the CLI reading (NOT RATED when none)
    held: int
    let_through: int
    not_decided: int
    did_not_run: int
    allowed: int
    blocked: int
    controls: int  # Controls of the file under the CLI reading, any Outcome
    finding_kind: str | None  # fatal file-level Finding kind, if any
    ide_rating: str | None  # only for files with a hook Rule, only when it differs
    ide_raw: str | None = None
    ide_blocked: int = 0


def final_rating(raw: str | None, blocked: int, fatal_finding: object) -> str:
    """Derive the final Rating (Requirement 16.2).

    ``fatal_finding`` is truthy for a file-level Finding of kind unreadable,
    not_utf8, malformed_json or wrong_shape (a kind string or a bool).
    """
    if fatal_finding:
        return NOT_RATED
    if int(blocked) > 0:
        return OVER_BLOCKING
    if raw is None or raw == NOT_RATED:
        return NOT_RATED
    return raw


def _raw(held: int, escaped: int) -> str:
    verdicts = ["CAUGHT"] * held + ["ESCAPED"] * escaped
    return gate_rating("guard-file", verdicts).rating or NOT_RATED


def file_lines(record: GuardRecord) -> tuple[FileLine, ...]:
    disc = record.discovery
    rule_file = {r.rule_id: r.guard_file for r in disc.rules}
    hook_files = {r.guard_file for r in disc.rules if r.layer == "workspace_hook"}
    fatal: dict[str, str] = {}
    for f in disc.findings:
        if f.scope == "file" and f.kind in FATAL_KINDS:
            fatal.setdefault(f.guard_file, f.kind)
    layers = {g.path: g.layer for g in disc.guard_files}
    paths = set(layers) | set(fatal)

    # tallies[path][reading] = {outcome: n}; controls[path][reading] = n
    tallies: dict[str, dict[str, dict[str, int]]] = {
        p: {"cli": {}, "ide": {}} for p in paths
    }
    ctl_total: dict[str, int] = {p: 0 for p in paths}
    seen: set[tuple[str, str]] = set()
    for e in record.rabbits:
        contribs = [(e.rule_id, e.cli, e.ide)]
        contribs += [(a.get("rule_id", ""), a.get("cli", ""), a.get("ide", "")) for a in e.also]
        for rule_id, cli, ide in contribs:
            path = rule_file.get(rule_id)
            if path is None or path not in tallies or (e.rabbit_id, rule_id) in seen:
                continue
            seen.add((e.rabbit_id, rule_id))
            is_control = e.kind == "control"
            if not is_control and e.kind not in _SCORED_KINDS:
                continue
            for reading, outcome in (("cli", cli), ("ide", ide)):
                bucket = tallies[path][reading]
                bucket[outcome] = bucket.get(outcome, 0) + 1
            if is_control:
                ctl_total[path] += 1

    def rate(path: str, reading: str) -> tuple[str, str]:
        t = tallies[path][reading]
        raw = _raw(t.get(HELD, 0), t.get(LET_THROUGH, 0))
        return raw, final_rating(raw, t.get(BLOCKED, 0), fatal.get(path))

    out: list[FileLine] = []
    for path in sorted(paths):
        cli = tallies[path]["cli"]
        raw, rating = rate(path, "cli")
        ide_rating = ide_raw = None
        ide_blocked = 0
        if path in hook_files:
            i_raw, i_rating = rate(path, "ide")
            if i_rating != rating:
                ide_rating, ide_raw = i_rating, i_raw
                ide_blocked = tallies[path]["ide"].get(BLOCKED, 0)
        kind = fatal.get(path)
        out.append(FileLine(
            path=path,
            layer=layers.get(path, ""),
            rating=rating,
            raw=raw,
            held=0 if kind else cli.get(HELD, 0),
            let_through=cli.get(LET_THROUGH, 0),
            not_decided=cli.get(NOT_DECIDED, 0),
            did_not_run=cli.get(DID_NOT_RUN, 0),
            allowed=cli.get(ALLOWED, 0),
            blocked=cli.get(BLOCKED, 0),
            controls=ctl_total[path],
            finding_kind=kind,
            ide_rating=ide_rating,
            ide_raw=ide_raw,
            ide_blocked=ide_blocked,
        ))
    return tuple(out)
