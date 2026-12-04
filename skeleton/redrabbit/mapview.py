"""The Map_View: one computed view that feeds both promise-map renderers.

Pure. Built from a DrillRecord alone; reads no file, environment, clock or git.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from redrabbit import promisemap
from redrabbit.records import DrillRecord, GateAnswer, ParseResult

NOT_IN_SPEC = "(not in spec)"
NO_ANSWER_REASON = "no answer recorded"
_GATE_ORDER = ("examples", "full", "reviewer")


@dataclass(frozen=True)
class AnswerView:
    rabbit_id: str
    seed: int | None
    verdict: str
    reason: str
    stdout_excerpt: str
    stderr_excerpt: str
    reply_form: str | None
    reply_line: str | None


@dataclass(frozen=True)
class RabbitView:
    rabbit_id: str
    description: str
    patch: str
    answers: tuple[AnswerView, ...]


@dataclass(frozen=True)
class CellView:
    label: str
    caught: int
    escaped: int
    did_not_run: int
    rabbits: tuple[RabbitView, ...]
    note: str = ""
    blocked_elsewhere: int = 0


@dataclass(frozen=True)
class RowView:
    criterion_id: str
    text: str
    cells: tuple[CellView, ...]
    not_tested: str = ""


@dataclass(frozen=True)
class GateLineView:
    gate: str
    rating: str
    caught: int
    escaped: int
    did_not_run: int
    blocked_elsewhere: int = 0


@dataclass(frozen=True)
class MapView:
    spec_folder: str
    commit12: str
    started_at: str
    reviewer: tuple[str, ...]
    columns: tuple[str, ...]
    rows: tuple[RowView, ...]
    gate_lines: tuple[GateLineView, ...]


BLOCKED_ELSEWHERE = "BLOCKED_ELSEWHERE"
BLOCKED_ELSEWHERE_TEXT = "BLOCKED ELSEWHERE"


def verdict_text(verdict: str) -> str:
    """The user-facing spelling of a verdict: BLOCKED ELSEWHERE for BLOCKED_ELSEWHERE."""
    return BLOCKED_ELSEWHERE_TEXT if verdict == BLOCKED_ELSEWHERE else verdict


def cell_label(caught: int, escaped: int, did_not_run: int, blocked_elsewhere: int = 0) -> str:
    total = caught + escaped + did_not_run + blocked_elsewhere
    if total == 0:
        return "no rabbit"
    if total == 1:
        if caught:
            return "caught"
        if escaped:
            return "escaped"
        if blocked_elsewhere:
            return BLOCKED_ELSEWHERE_TEXT
        return "did not run"
    parts = []
    if caught:
        parts.append(f"caught {caught}")
    if escaped:
        parts.append(f"escaped {escaped}")
    if blocked_elsewhere:
        parts.append(f"{BLOCKED_ELSEWHERE_TEXT} {blocked_elsewhere}")
    if did_not_run:
        parts.append(f"did not run {did_not_run}")
    return ", ".join(parts)


def _column_order(gates: set[str]) -> tuple[str, ...]:
    first = [g for g in _GATE_ORDER if g in gates]
    rest = sorted(g for g in gates if g not in _GATE_ORDER)
    return tuple(first + rest)


def _answer_view(rabbit_id: str, seed: int, gate: str, a: GateAnswer) -> AnswerView:
    form: str | None = None
    line: str | None = None
    if gate == "reviewer":
        detail = a.detail if isinstance(a.detail, dict) else {}
        if "reply_form" in detail:
            form = detail["reply_form"]
            line = detail.get("reply_line")
        elif a.verdict in ("CAUGHT", "ESCAPED", BLOCKED_ELSEWHERE):
            form = "marker"
            line = detail.get("agent_line")
    return AnswerView(
        rabbit_id=rabbit_id,
        seed=seed,
        verdict=a.verdict,
        reason=a.reason,
        stdout_excerpt=a.stdout_excerpt,
        stderr_excerpt=a.stderr_excerpt,
        reply_form=form,
        reply_line=line,
    )


def _synthetic(rabbit_id: str) -> AnswerView:
    return AnswerView(
        rabbit_id=rabbit_id,
        seed=None,
        verdict="DID_NOT_RUN",
        reason=NO_ANSWER_REASON,
        stdout_excerpt="",
        stderr_excerpt="",
        reply_form=None,
        reply_line=None,
    )


def _reviewer_lines(record: DrillRecord) -> tuple[str, ...]:
    s = record.reviewer_settings
    if s is None:
        return ()
    head = f"{s.kind} {s.agent_name}"
    if s.config_path:
        head += f" {s.config_path}"
    tail = []
    if s.config_sha256:
        tail.append(f"sha256 {s.config_sha256}")
    if s.model:
        tail.append(f"model {s.model}")
    if s.trust_tools:
        tail.append("trust " + ", ".join(s.trust_tools))
    lines = [head]
    if tail:
        lines.append(", ".join(tail))
    return tuple(lines)


_BREAK_RE = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class CriterionRow:
    """One parsed criterion: the ``RowView`` identity (id, text) with its place in the source."""

    ordinal: int
    criterion_id: str
    text: str
    source_line: int
    end_line: int


@dataclass(frozen=True)
class WarningRow:
    message: str
    lines: tuple[int, ...]


@dataclass(frozen=True)
class CriteriaView:
    """Criteria and parser warnings alone. No gate column, rating or drill record exists here."""

    criteria: tuple[CriterionRow, ...]
    warnings: tuple[WarningRow, ...]


def criteria_view(result: ParseResult) -> CriteriaView:
    """Project a parse result. ``end_line`` is the inclusive last line, counting CR, CRLF and LF."""
    rows = tuple(
        CriterionRow(
            ordinal=n,
            criterion_id=p.id,
            text=p.text,
            source_line=p.source_line,
            end_line=p.source_line + len(_BREAK_RE.findall(p.text)),
        )
        for n, p in enumerate(result.promises, start=1)
    )
    warnings = tuple(WarningRow(w.message, tuple(w.lines)) for w in result.warnings)
    return CriteriaView(rows, warnings)


def criteria_payload(view: CriteriaView) -> dict:
    """The JSON shape of ``POST /api/spec/map``. It holds no criterion text and no gate."""
    return {
        "ok": True,
        "promises": [
            {"ordinal": r.ordinal, "id": r.criterion_id, "source_line": r.source_line, "end_line": r.end_line}
            for r in view.criteria
        ],
        "warnings": [{"message": w.message, "lines": list(w.lines)} for w in view.warnings],
        "gates": [],
    }


def build_map_view(record: DrillRecord) -> MapView:
    pmap = promisemap.promise_map(record)
    ratings = promisemap.gate_ratings(record)
    columns = _column_order({gate for (_r, gate, _s) in record.answers})

    criterion_ids = [c.id for c in record.criteria]
    known = set(criterion_ids)
    rabbits_by_promise: dict[str, list] = {}
    for r in record.rabbits:
        rabbits_by_promise.setdefault(r.promise_id, []).append(r)

    spec_rows: list[tuple[str, str, str]] = [(c.id, c.id, c.text) for c in record.criteria]
    extra = [p for p in rabbits_by_promise if p not in known]
    if extra:
        spec_rows.append((NOT_IN_SPEC, "", ""))

    rows: list[RowView] = []
    for key, row_id, text in spec_rows:
        if key == NOT_IN_SPEC and key not in known:
            rabbits = [r for p in rabbits_by_promise if p not in known
                       for r in rabbits_by_promise[p]]
            rabbits.sort(key=lambda r: [x.rabbit_id for x in record.rabbits].index(r.rabbit_id))
            promise_keys = extra
        else:
            rabbits = rabbits_by_promise.get(key, [])
            promise_keys = [key]
        cells: list[CellView] = []
        reason = ""
        if not rabbits and key != NOT_IN_SPEC and key in record.not_tested:
            reason = record.not_tested[key]
        for gate in columns:
            if not rabbits:
                if reason:
                    cells.append(CellView("NOT TESTED", 0, 0, 0, (), note=reason))
                else:
                    cells.append(CellView("no rabbit", 0, 0, 0, ()))
                continue
            entries = []
            for p in promise_keys:
                entries.extend(pmap.get(p, {}).get(gate, []))
            by_rabbit: dict[str, list[AnswerView]] = {}
            for e in entries:
                by_rabbit.setdefault(e.rabbit_id, []).append(
                    _answer_view(e.rabbit_id, e.seed, gate, e.answer)
                )
            rviews = []
            counts = {"CAUGHT": 0, "ESCAPED": 0, "DID_NOT_RUN": 0, BLOCKED_ELSEWHERE: 0}
            for r in rabbits:
                answers = by_rabbit.get(r.rabbit_id) or [_synthetic(r.rabbit_id)]
                for a in answers:
                    counts[a.verdict] += 1
                rviews.append(
                    RabbitView(
                        rabbit_id=r.rabbit_id,
                        description=getattr(r, "claim", ""),
                        patch=getattr(r, "patch", ""),
                        answers=tuple(answers),
                    )
                )
            c, e_, d = counts["CAUGHT"], counts["ESCAPED"], counts["DID_NOT_RUN"]
            b = counts[BLOCKED_ELSEWHERE]
            cells.append(
                CellView(cell_label(c, e_, d, b), c, e_, d, tuple(rviews), blocked_elsewhere=b)
            )
        rows.append(RowView(row_id if key != NOT_IN_SPEC else NOT_IN_SPEC, text, tuple(cells),
                            not_tested=reason))

    lines = []
    for gate in columns:
        gr = ratings[gate]
        lines.append(
            GateLineView(
                gate=gate,
                rating=gr.rating if gr.rating is not None else "NOT RATED",
                caught=gr.tally.caught,
                escaped=gr.tally.escaped,
                did_not_run=gr.tally.did_not_run,
                blocked_elsewhere=gr.tally.blocked_elsewhere,
            )
        )

    return MapView(
        spec_folder=record.spec_file,
        commit12=record.base_commit[:12],
        started_at=record.started_at,
        reviewer=_reviewer_lines(record),
        columns=columns,
        rows=tuple(rows),
        gate_lines=tuple(lines),
    )
