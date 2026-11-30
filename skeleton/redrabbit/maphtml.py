"""The HTML promise map: a pure, self-contained page built from a Map_View.

Every string from the record passes through ``esc``; fixed template text is the
only literal markup. No script, link, image, frame, event attribute or URL.
"""

from __future__ import annotations

import html
import unicodedata
from dataclasses import dataclass

from redrabbit.maptext import control_ids, controls_notice, strength_lines
from redrabbit.mapview import (
    BLOCKED_ELSEWHERE,
    AnswerView,
    CellView,
    MapView,
    RabbitView,
    build_map_view,
    verdict_text,
)
from redrabbit.records import DrillRecord


@dataclass(frozen=True)
class Palette:
    fg: str
    bg: str


PALETTE_LIGHT = Palette(fg="#1a1a1a", bg="#ffffff")
PALETTE_DARK = Palette(fg="#ececec", bg="#161616")


def _channel(c: int) -> float:
    s = c / 255
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def _luminance(colour: str) -> float:
    h = colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(fg: str, bg: str) -> float:
    a, b = _luminance(fg), _luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def esc(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        "\ufffd" if (ch != "\n" and unicodedata.category(ch) == "Cc") else ch
        for ch in text
    )
    return html.escape(text, quote=True)


def _css(wrap_cells: bool = False) -> str:
    # BLOCKED ELSEWHERE is a long unbreakable word; let cells wrap so a narrow page fits.
    wrap = (
        "td { overflow-wrap: anywhere; }\n"
        "@media (max-width: 22em) { th { overflow-wrap: anywhere; } }\n"
        if wrap_cells
        else ""
    )
    return (
        f"body {{ color: {PALETTE_LIGHT.fg}; background: {PALETTE_LIGHT.bg}; "
        "font-family: sans-serif; margin: 1em; }\n"
        "table { border-collapse: collapse; }\n"
        "th, td { border: 1px solid currentColor; padding: 0.3em 0.6em; "
        "text-align: left; vertical-align: top; }\n"
        f"{wrap}"
        "pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: 0.3em 0; }\n"
        "summary { cursor: pointer; }\n"
        "@media (prefers-color-scheme: dark) {\n"
        f"  body {{ color: {PALETTE_DARK.fg}; background: {PALETTE_DARK.bg}; }}\n"
        "}"
    )


def _answer(a: AnswerView) -> list[str]:
    seed = "none" if a.seed is None else str(a.seed)
    out = [
        '<div class="answer">',
        f"<p>seed: {esc(seed)}; verdict: {esc(verdict_text(a.verdict))}</p>",
        f"<p>reason: {esc(a.reason)}</p>",
    ]
    if a.reply_form is not None:
        out.append(f"<p>reply form: {esc(a.reply_form)}</p>")
        out.append(f"<p>reply line: {esc(a.reply_line or '')}</p>")
    out.append(f"<p>stdout:</p><pre>{esc(a.stdout_excerpt)}</pre>")
    out.append(f"<p>stderr:</p><pre>{esc(a.stderr_excerpt)}</pre>")
    out.append("</div>")
    return out


def _rabbit(r: RabbitView) -> list[str]:
    out = [
        '<div class="rabbit">',
        f"<p>rabbit: {esc(r.rabbit_id)}</p>",
        f"<p>description: {esc(r.description)}</p>",
        f"<pre>{esc(r.patch)}</pre>",
    ]
    for a in r.answers:
        out.extend(_answer(a))
    out.append("</div>")
    return out


def _cell(r: int, c: int, cell: CellView) -> str:
    cid = f"cell-{r}-{c}"
    if not cell.rabbits and not cell.note:
        return f'<td id="{cid}">{esc(cell.label)}</td>'
    if not cell.rabbits:
        return (f'<td id="{cid}"><details><summary>{esc(cell.label)}</summary>'
                f"<p>reason: {esc(cell.note)}</p></details></td>")
    parts = [f'<td id="{cid}"><details><summary>{esc(cell.label)}</summary>']
    for rv in cell.rabbits:
        parts.extend(_rabbit(rv))
    parts.append("</details></td>")
    return "\n".join(parts)


def _header(view: MapView) -> list[str]:
    out = [
        "<header>",
        "<h1>Red Rabbit promise map</h1>",
        f"<p>spec: {esc(view.spec_folder)}</p>",
        f"<p>commit: {esc(view.commit12)}</p>",
        f"<p>started: {esc(view.started_at)}</p>",
    ]
    for i, line in enumerate(view.reviewer):
        label = "reviewer: " if i == 0 else ""
        out.append(f"<p>{label}{esc(line)}</p>")
    out.append("</header>")
    return out


def render_html(record: DrillRecord) -> str:
    view = build_map_view(record)
    controls = control_ids(record)
    gate_lines = strength_lines(view, record, controls)
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="color-scheme" content="light dark">',
        "<meta http-equiv=\"Content-Security-Policy\" "
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">",
        "<title>Red Rabbit promise map</title>",
        "<style>",
        _css(any(c.blocked_elsewhere for row in view.rows for c in row.cells)),
        "</style>",
        "</head>",
        "<body>",
    ]
    lines.extend(_header(view))
    if controls:
        lines.append(f"<p>{esc(controls_notice(controls))}</p>")
    lines.append("<table>")
    head = "".join(f"<th>{esc(g)}</th>" for g in view.columns)
    lines.append(f"<thead><tr><th>ID</th><th>Criterion</th>{head}</tr></thead>")
    lines.append("<tbody>")
    for ri, row in enumerate(view.rows, start=1):
        lines.append(f'<tr id="row-{ri}"><th scope="row">{esc(row.criterion_id)}</th>'
                     f"<td>{esc(row.text)}</td>")
        for ci, cell in enumerate(row.cells, start=1):
            lines.append(_cell(ri, ci, cell))
        lines.append("</tr>")
    lines.append("</tbody>")
    lines.append("</table>")
    if gate_lines or not controls:
        lines.append('<ul class="gates">')
    for g in gate_lines:
        blocked = (
            f", {verdict_text(BLOCKED_ELSEWHERE)} {g.blocked_elsewhere}"
            if g.blocked_elsewhere
            else ""
        )
        lines.append(
            f"<li>{esc(g.gate)}: {esc(g.rating)} - caught {g.caught}, "
            f"escaped {g.escaped}{blocked} | did not run {g.did_not_run}</li>"
        )
    if gate_lines or not controls:
        lines.append("</ul>")
    lines.append("</body>")
    lines.append("</html>")
    return "\n".join(lines) + "\n"
