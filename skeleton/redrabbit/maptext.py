"""The text promise map: a pure rendering of the Map_View, 100 columns wide, LF only."""

from __future__ import annotations

from redrabbit.mapview import MapView, build_map_view
from redrabbit.records import DrillRecord

WIDTH = 100
_ID_CAP = 20
_GATE_W = 12
_MIN_CRIT = 20
_GAP = 2
_MAX_TABLE_GATES = 6
_LABEL_W = 11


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


def _gate_lines(view: MapView) -> list[str]:
    out: list[str] = []
    for g in view.gate_lines:
        text = (
            f"{_clean(g.gate)}: {_clean(g.rating)} - caught {g.caught}, "
            f"escaped {g.escaped} | did not run {g.did_not_run}"
        )
        out.extend(_hanging("", "  ", text))
    return out


def render_text(record: DrillRecord) -> str:
    view = build_map_view(record)
    lines = _header(view) + [""] + _table(view)
    gate_lines = _gate_lines(view)
    if gate_lines:
        lines += [""] + gate_lines
    return "\n".join(lines) + "\n"
