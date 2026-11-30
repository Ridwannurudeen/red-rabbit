"""The map Page of one drill, built from its Map_View.

Verdicts, labels and observed counts come from the Map_View. Strength summaries exclude
controls identified in the record; the record also supplies each rabbit's ``situation``.
Human real-bug signoffs select the evidence wording without changing the Map_View. The
reviewer lines of the Map_View (agent name, config path, model, trusted tools) are never read;
the page holds the fixed text ``reviewer settings are not published`` in their place.
"""

from __future__ import annotations

from datetime import datetime, timezone

from redrabbit.maptext import control_ids, controls_notice, strength_lines
from redrabbit.mapview import BLOCKED_ELSEWHERE, MapView, verdict_text
from redrabbit.records import DrillRecord
from redrabbit.report import cells
from redrabbit.report.shell import Page
from redrabbit.report.text import NumberLedger, h

REVIEWER_NOTE = "reviewer settings are not published"
NO_GATE_SENTENCE = "No gate has an answer in this record."
VERDICT_HEADING = "Verdict by gate"
LEDE = (
    "Each row is a promise of the spec and each column is a gate. A cell says what the gate did "
    "with the rabbit planted for that promise. Open a cell for its evidence."
)
# The form of a gate card for each rating word of the Map_View; an unknown word keeps the plain form.
RATING_FORM = {"ASLEEP": " rr-gate--asleep", "BLIND IN PLACES": " rr-gate--blind", "NOT RATED": " rr-gate--unrated"}


def situations(record: DrillRecord) -> dict[str, str]:
    """The ``situation`` of each rabbit by rabbit id (an empty text when the rabbit has none)."""
    return {r.rabbit_id: getattr(r, "situation", "") for r in record.rabbits}


def first_escapes(view: MapView, excluded: frozenset[str] = frozenset()) -> dict[str, str]:
    """The first escaped cell of each gate, using the map's positional ids."""
    targets: dict[str, str] = {}
    for c, gate in enumerate(view.columns, start=1):
        for r, row in enumerate(view.rows, start=1):
            cell = row.cells[c - 1]
            if cell.escaped > 0 and (not excluded or any(
                rabbit.rabbit_id not in excluded and any(a.verdict == "ESCAPED" for a in rabbit.answers)
                for rabbit in cell.rabbits
            )):
                targets[gate] = f"cell-{r}-{c}-evidence"
                break
    return targets


def started_time(value: str) -> str:
    """A readable UTC instant, or the escaped recorded text when no instant is known."""
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.utcoffset() is None:
            return h(value)
        stamp = stamp.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return h(value)
    shown = (
        f"{stamp.year:04d}-{stamp.month:02d}-{stamp.day:02d} "
        f"{stamp.hour:02d}:{stamp.minute:02d}:{stamp.second:02d} UTC"
    )
    return '<time datetime="' + h(stamp.isoformat(timespec="seconds")) + '">' + shown + "</time>"


def gate_line(g, ledger: NumberLedger, last: str = " | ", href: str = "") -> str:
    """One gate of the verdict summary, in the words of ``maphtml``.

    Its text is ``gate: rating - caught n, escaped n | did not run n`` (with ``, BLOCKED ELSEWHERE n``
    before the last part when the gate has one, and ``last`` as the last separator). The gate,
    the rating and each count are spans that the Stylesheet lays out as a card; the separators
    are kept for a screen reader and for copied text, and hidden from view.
    """
    def tally(word: str, n: int, source: str) -> str:
        tag = "strong" if word == "escaped" and n > 0 else "span"
        return "<" + tag + ">" + h(word) + ' <span class="rr-num">' + ledger.count(n, source) + "</span></" + tag + ">"

    def sep(text: str) -> str:
        return '<span class="rr-sr">' + h(text) + "</span>"

    parts = [tally("caught", g.caught, f"{g.gate} caught"), sep(", "),
             tally("escaped", g.escaped, f"{g.gate} escaped")]
    blocked_elsewhere = getattr(g, "blocked_elsewhere", 0)
    if blocked_elsewhere:
        parts += [sep(", "), tally(verdict_text(BLOCKED_ELSEWHERE), blocked_elsewhere, f"{g.gate} blocked elsewhere")]
    parts += [sep(last), tally("did not run", g.did_not_run, f"{g.gate} did not run")]
    opening = '<a class="rr-gate-body" href="' + href + '">' if href else '<div class="rr-gate-body">'
    closing = "</a>" if href else "</div>"
    return (
        f'<li class="rr-gate{RATING_FORM.get(g.rating, "")}">'
        + opening + '<span class="rr-gate-name">' + h(g.gate) + "</span>" + sep(": ")
        + '<span class="rr-rating">' + h(g.rating) + "</span>" + sep(" - ")
        + '<span class="rr-tallies">' + "".join(parts) + "</span>" + closing + "</li>"
    )


def build(view: MapView, record: DrillRecord, n: int, ledger: NumberLedger,
          *, real_bugs: frozenset[str] = frozenset()) -> Page:
    """The Page ``map-<n>.html``: the verdict of each gate first, then the map, then the legend."""
    by_rabbit = situations(record)
    controls = control_ids(record)
    lines = strength_lines(view, record, controls)
    targets = first_escapes(view, controls)
    legend = cells.legend(view, real_bugs=real_bugs)
    out = [
        "<h1>Promise map</h1>",
        '<p class="rr-lede">' + h(LEDE) + "</p>",
        '<dl class="rr-meta">',
        "<div><dt>Spec folder</dt><dd>" + h(view.spec_folder) + "</dd></div>",
        '<div><dt>Commit</dt><dd><code class="rr-hash">' + h(view.commit12) + "</code></dd></div>",
        "<div><dt>Started</dt><dd>" + started_time(view.started_at) + "</dd></div>",
        "<div><dt>Reviewer</dt><dd>" + h(REVIEWER_NOTE) + "</dd></div>",
        "</dl>",
    ]
    if controls:
        out.append("<p>" + h(controls_notice(controls)) + "</p>")
    if lines or not controls:
        out.append("<h2>" + h(VERDICT_HEADING) + "</h2>")
    if lines:
        out.append('<ul class="rr-gates rr-gates--map">')
        out.extend(gate_line(g, ledger, href="#" + targets[g.gate] if g.gate in targets else "") for g in lines)
        out.append("</ul>")
    elif not controls:
        out.append("<p>" + h(NO_GATE_SENTENCE) + "</p>")
    out += ['<h2 id="map" tabindex="-1">Map</h2>', f'<div class="rr-map rr-map--gates-{len(view.columns)}">', '<table class="rr-table">', "<thead><tr>"
            '<th scope="col">ID</th><th scope="col">Criterion</th>'
            + "".join('<th scope="col">' + h(g) + "</th>" for g in view.columns)
            + "</tr></thead>", "<tbody>"]
    for r, row in enumerate(view.rows, start=1):
        out.append(f'<tr id="row-{r}">')
        out.append('<th scope="row">' + h(row.criterion_id) + "</th>")
        out.append(cells.criterion_cell(row))
        for c, (gate, cell) in enumerate(zip(view.columns, row.cells), start=1):
            out.append(cells.map_cell(r, c, gate, row, cell, by_rabbit, ledger, real_bugs=real_bugs))
        out.append("</tr>")
    out += ["</tbody>", "</table>", "</div>"]
    if legend:
        out += ["<h2>Legend</h2>", legend]
    return Page(
        name=f"map-{n}.html",
        title=h("Promise map ") + ledger.count(n, "position of the --drill argument"),
        body="\n".join(out),
        skip_to_map=True,
    )
