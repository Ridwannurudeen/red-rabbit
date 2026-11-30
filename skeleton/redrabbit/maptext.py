"""The text promise map: a pure rendering of the Map_View, 100 columns wide, LF only."""

from __future__ import annotations

from redrabbit.mapview import BLOCKED_ELSEWHERE, GateLineView, MapView, build_map_view, verdict_text
from redrabbit.promisemap import gate_rating
from redrabbit.records import DrillRecord

WIDTH = 100
_ID_CAP = 20
_GATE_W = 12
_MIN_CRIT = 20
_GAP = 2
_MAX_TABLE_GATES = 6
_LABEL_W = 11
CONTROLS_NOTICE = (
    "Clean controls are unverified; gate verdicts are observations, not proof of cleanliness. "
    "Controls are excluded from gate strength ratings and tallies."
)


def control_ids(record: DrillRecord) -> frozenset[str]:
    """Controls marked by their stored id or manifest description."""
    return frozenset(
        r.rabbit_id for r in record.rabbits
        if r.rabbit_id.startswith("ctl-") or getattr(r, "claim", "").lower().startswith("control ")
    )


def controls_notice(controls: frozenset[str]) -> str:
    return CONTROLS_NOTICE + " Excluded rabbit ids: " + ", ".join(sorted(controls))


def strength_lines(view: MapView, record: DrillRecord, controls: frozenset[str]) -> tuple[GateLineView, ...]:
    """Strength summaries for ordinary rabbits; the map keeps every observed answer."""
    if not controls:
        return view.gate_lines
    if all(r.rabbit_id in controls for r in record.rabbits):
        return ()
    by_gate: dict[str, list[str]] = {gate: [] for gate in view.columns}
    for (rid, gate, _seed), answer in record.answers.items():
        if rid not in controls:
            by_gate[gate].append(answer.verdict)
    lines = []
    for gate, verdicts in by_gate.items():
        result = gate_rating(gate, verdicts)
        tally = result.tally
        lines.append(GateLineView(
            gate, result.rating or "NOT RATED", tally.caught, tally.escaped,
            tally.did_not_run, tally.blocked_elsewhere,
        ))
    return tuple(lines)


def _clean(value: object) -> str:
    text = "".join(c if c.isprintable() else " " for c in str(value))
    return " ".join(text.split())


def _cut(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def wrap_cell(text: str, width: int) -> list[str]:
    """Wrap on spaces; a word longer than width is cut to width-3 chars plus '...'."""
    width = max(1, width)
    lines: list[str] = []
    current = ""
    for word in _clean(text).split(" "):
        if not word:
            continue
        word = _cut(word, width)
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _hanging(first: str, rest: str, text: str) -> list[str]:
    width = WIDTH - len(first)
    lines = wrap_cell(text, width)
    return [(first if i == 0 else rest) + line for i, line in enumerate(lines)]


def _wrap_whole(first: str, rest: str, text: str) -> list[str]:
    """Like ``_hanging`` but lossless: a word longer than the line is split, never cut."""
    width = max(1, WIDTH - len(first))
    lines: list[str] = []
    current = ""
    for word in _clean(text).split(" "):
        if not word:
            continue
        while len(word) > width:
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:width])
            word = word[width:]
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return [(first if i == 0 else rest) + line for i, line in enumerate(lines)]


def _header(view: MapView) -> list[str]:
    out = ["Red Rabbit promise map"]

    def field(label: str, value: str) -> None:
        out.extend(_hanging(label.ljust(_LABEL_W), " " * _LABEL_W, value))

    field("spec:", _clean(view.spec_folder))
    field("commit:", _clean(view.commit12))
    field("started:", _clean(view.started_at))
    if view.reviewer:
        for i, line in enumerate(view.reviewer):
            field("reviewer:" if i == 0 else "", _clean(line))
    else:
        field("reviewer:", "none")
    return out


def _not_tested_line(reason: str, indent: int) -> str:
    return " " * indent + _cut("not tested: " + _clean(reason), WIDTH - indent)


def _table(view: MapView) -> list[str]:
    ids = [_cut(_clean(r.criterion_id), _ID_CAP) for r in view.rows]
    id_w = min(_ID_CAP, max([2] + [len(i) for i in ids]))
    gates = [_cut(_clean(g), _GATE_W) for g in view.columns]
    n = len(gates)
    crit_w = WIDTH - id_w - _GAP - n * (_GAP + _GATE_W)
    stacked = n > _MAX_TABLE_GATES or crit_w < _MIN_CRIT
    sep = " " * _GAP
    out: list[str] = []

    if not stacked:
        head = [ "ID".ljust(id_w), "Criterion".ljust(crit_w)] + [g.ljust(_GATE_W) for g in gates]
        out.append(sep.join(head).rstrip())
        rule = ["-" * id_w, "-" * crit_w] + ["-" * _GATE_W] * n
        out.append(sep.join(rule))
        for row, rid in zip(view.rows, ids):
            crit = wrap_cell(row.text, crit_w)
            labels = [wrap_cell(c.label, _GATE_W) for c in row.cells]
            height = max([len(crit)] + [len(x) for x in labels])
            for i in range(height):
                parts = [(rid if i == 0 else "").ljust(id_w)]
                parts.append((crit[i] if i < len(crit) else "").ljust(crit_w))
                for lab in labels:
                    parts.append((lab[i] if i < len(lab) else "").ljust(_GATE_W))
                out.append(sep.join(parts).rstrip())
            if row.not_tested:
                out.append(_not_tested_line(row.not_tested, id_w + _GAP))
        return out

    out.append("ID".ljust(id_w) + sep + "Criterion")
    out.append("-" * id_w + sep + "-" * (WIDTH - id_w - _GAP))
    text_w = WIDTH - id_w - _GAP
    indent = " " * (id_w + _GAP)
    for row, rid in zip(view.rows, ids):
        for i, line in enumerate(wrap_cell(row.text, text_w)):
            out.append(((rid if i == 0 else "").ljust(id_w) + sep + line).rstrip())
        for gate, cell in zip(gates, row.cells):
            for line in wrap_cell(f"{gate}: {cell.label}", text_w):
                out.append(indent + line)
        if row.not_tested:
            out.append(_not_tested_line(row.not_tested, id_w + _GAP))
    return out


def _gate_lines(lines: tuple[GateLineView, ...]) -> list[str]:
    out: list[str] = []
    for g in lines:
        blocked = (
            f", {verdict_text(BLOCKED_ELSEWHERE)} {g.blocked_elsewhere}"
            if g.blocked_elsewhere
            else ""
        )
        text = (
            f"{_clean(g.gate)}: {_clean(g.rating)} - caught {g.caught}, "
            f"escaped {g.escaped}{blocked} | did not run {g.did_not_run}"
        )
        out.extend(_hanging("", "  ", text))
    return out


def _blocked_lines(view: MapView) -> list[str]:
    """One entry per BLOCKED ELSEWHERE answer, with the reviewer's path:line and reason."""
    out: list[str] = []
    for row in view.rows:
        for gate, cell in zip(view.columns, row.cells):
            for rabbit in cell.rabbits:
                for a in rabbit.answers:
                    if a.verdict == BLOCKED_ELSEWHERE:
                        who = f"{_clean(row.criterion_id)} {_clean(gate)} {_clean(a.rabbit_id)}"
                        first = f"{verdict_text(a.verdict)}: "
                        out.extend(_wrap_whole(first, " " * len(first), f"{who}: {_clean(a.reason)}"))
    return out


def render_text(record: DrillRecord) -> str:
    view = build_map_view(record)
    controls = control_ids(record)
    lines = _header(view)
    if controls:
        lines += [""] + _wrap_whole("", "", controls_notice(controls))
    lines += [""] + _table(view)
    blocked_lines = _blocked_lines(view)
    if blocked_lines:
        lines += [""] + blocked_lines
    gate_lines = _gate_lines(strength_lines(view, record, controls))
    if gate_lines:
        lines += [""] + gate_lines
    return "\n".join(lines) + "\n"
