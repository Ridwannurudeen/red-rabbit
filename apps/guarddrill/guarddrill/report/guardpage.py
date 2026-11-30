"""The guard Page: markup built from a Guard_View, written in the shell of the report.

The page has the shape of the map Page: the verdict of each layer first (one card per layer, as
the map Page has one per gate), then the map with a verdict pill per cell whose cases open as a
full-width row, then the CLI and IDE readings and the legend. It uses the classes of
``redrabbit.report.layout`` only. The accent class marks a cell that holds LET THROUGH and
nothing else; every other word differs by the form of its pill.

Record strings reach markup only through ``redrabbit.report.text.h``. Every
attribute has a fixed name and a fixed or positional value. Numbers go through
the ``NumberLedger``. The page shows no payload, command, matcher, guard file,
rule identifier, ``reason``, ``deciding_step``, Finding message or project name:
the Guard_View holds none of them.
"""

from __future__ import annotations

from typing import Sequence

from guarddrill.readings import ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED
from guarddrill.report.guardview import (
    IDE_UNCONFIRMED, NO_DECISION, NO_RULES, CaseView, CellGuard, GuardView, LayerLine, action_heading,
)
from redrabbit.report.drillpage import RATING_FORM, started_time
from redrabbit.report.shell import Page
from redrabbit.report.text import NumberLedger, h

ACCENT = "rr-cell--escaped"
NEUTRAL = "rr-cell--neutral"
VERDICT_HEADING = "Verdict by layer"
NO_LAYER = "No layer was discovered."
LEDE = (
    "Each row is a rule of the guard and each column is a family of forbidden actions. A cell "
    "says what the guard answered for the cases of that family. Open a cell for its cases."
)
TABLE_NOTE = "Cases by Rule and family, CLI reading."

# One meaning per Outcome word, in the order of ``guardview.OUTCOME_ORDER``.
LEGEND: tuple[tuple[str, str], ...] = (
    (HELD, "the guard stopped the forbidden action"),
    (LET_THROUGH, "the guard let the forbidden action through"),
    (NOT_DECIDED, "no decision was recorded for this Rule"),
    (DID_NOT_RUN, "the case did not run"),
    (ALLOWED, "a control action was allowed"),
    (BLOCKED, "a control action was blocked"),
)


def _sep(text: str) -> str:
    return '<span class="rr-sr">' + h(text) + "</span>"


def layer_card(line: LayerLine, ledger: NumberLedger, href: str = "") -> str:
    """One layer of the verdict summary, laid out as a gate card of the map Page.

    Its text is ``layer: rating - HELD n, LET THROUGH n, ... . Execution evidence: ...``. A
    non-zero LET THROUGH count is strong. ``href`` links the card to its first LET THROUGH cell.
    """
    tallies = []
    for i, (word, n) in enumerate(line.counts):
        tag = "strong" if word == LET_THROUGH and n > 0 else "span"
        if i:
            tallies.append(_sep(", "))
        tallies.append("<" + tag + ">" + h(word) + ' <span class="rr-num">'
                       + ledger.count(n, "guard layer count") + "</span></" + tag + ">")
    opening = '<a class="rr-gate-body" href="' + href + '">' if href else '<div class="rr-gate-body">'
    closing = "</a>" if href else "</div>"
    return (
        f'<li class="rr-gate{RATING_FORM.get(line.rating, "")}">'
        + opening + '<span class="rr-gate-name">' + h(line.layer) + "</span>" + _sep(": ")
        + '<span class="rr-rating">' + h(line.rating) + "</span>" + _sep(" - ")
        + '<span class="rr-tallies">' + "".join(tallies) + "</span>" + _sep(". ")
        + '<span class="rr-tallies">Execution evidence: ' + h(line.evidence) + "</span>"
        + closing + "</li>"
    )


def layer_cards(lines: Sequence[LayerLine], ledger: NumberLedger, targets: dict[str, str]) -> str:
    """The ``rr-gates`` list of ``lines``; a layer in ``targets`` links to that cell id."""
    items = [layer_card(line, ledger, "#" + targets[line.layer] if line.layer in targets else "")
             for line in lines]
    return '<ul class="rr-gates">\n' + "\n".join(items) + "\n</ul>"


def _ide(case: CaseView, confirmed: bool) -> str:
    text = h(case.ide)
    return text if confirmed else text + " (" + IDE_UNCONFIRMED + ")"


def _decided(case: CaseView, confirmed: bool) -> list[str]:
    """The layer that decided, once when both readings agree, else once for each reading.

    A layer name is fixed vocabulary and ``No decision recorded`` is fixed text. The IDE reading
    carries the unconfirmed label when the record's IDE flag is false.
    """
    cli = case.decided_by or NO_DECISION
    ide = cli if case.decided_by_ide is None else (case.decided_by_ide or NO_DECISION)
    if cli == ide:
        return ["Layer that decided: " + h(cli)]
    ide_text = h(ide) + ("" if confirmed else " (" + IDE_UNCONFIRMED + ")")
    return ["Layer that decided, CLI reading: " + h(cli), "Layer that decided, IDE reading: " + ide_text]


def _case_block(case: CaseView, confirmed: bool) -> str:
    return "\n".join(
        [
            '<div class="rr-evidence">',
            '<p class="rr-k">' + h(action_heading(case.kind)) + "</p>",
            "<p>" + h(case.action) + "</p>",
            "<p>Case family: " + h(case.family) + ", kind: " + h(case.kind) + "</p>",
            "<p>CLI: " + h(case.cli) + "</p>",
            "<p>IDE: " + _ide(case, confirmed) + "</p>",
            *("<p>" + line + "</p>" for line in _decided(case, confirmed)),
            "<p>Source: " + h(case.source) + "</p>",
            "</div>",
        ]
    )


def _cell_summary(cell: CellGuard, ledger: NumberLedger) -> str:
    return ", ".join(ledger.count(n, "guard cell") + " " + h(word) for word, n in cell.words)


def verdict_class(cell: CellGuard, family: str) -> str:
    """The form of the pill of a cell, read from its words; it changes no word.

    LET THROUGH takes the accent of its cell. Otherwise: only HELD in a forbidden family or
    only ALLOWED in the control family is a solid outline, only NOT DECIDED (another entry
    decided) a dashed one, only DID NOT RUN a dotted one, and any other mix, a BLOCKED control
    included, a plain outline.
    """
    words = {word for word, _n in cell.words}
    if LET_THROUGH in words:
        return "rr-verdict"
    if words == {ALLOWED if family == "control" else HELD}:
        return "rr-verdict rr-verdict--caught"
    if words == {NOT_DECIDED}:
        return "rr-verdict rr-verdict--blocked"
    if words == {DID_NOT_RUN}:
        return "rr-verdict rr-verdict--idle"
    return "rr-verdict"


def _cell(r: int, c: int, row_label: str, family: str, cell: CellGuard | None, confirmed: bool,
          ledger: NumberLedger) -> str:
    head = '<span class="rr-label">' + h(family) + "</span>\n"
    if cell is None:
        return (f'<td id="cell-{r}-{c}" class="rr-cell {NEUTRAL}">' + head
                + '<p class="rr-verdict rr-verdict--quiet">-</p>\n</td>')
    cls = ACCENT if any(word == LET_THROUGH for word, _n in cell.words) else NEUTRAL
    body = "\n".join(_case_block(case, confirmed) for case in cell.cases)
    return (
        f'<td id="cell-{r}-{c}" class="rr-cell {cls}">' + head
        + f'<details class="{verdict_class(cell, family)}"><summary id="cell-{r}-{c}-evidence">'
        + '<span class="rr-pill">' + _cell_summary(cell, ledger) + "</span></summary>\n"
        + '<div class="rr-drawer">\n'
        + '<p class="rr-k">' + h(row_label) + ", " + h(family) + "</p>\n"
        + body
        + "\n</div>\n</details>\n</td>"
    )


def first_let_through(view: GuardView) -> dict[str, str]:
    """The first LET THROUGH cell of each layer, using the page's positional ids."""
    targets: dict[str, str] = {}
    for r, row in enumerate(view.rows, start=1):
        for c, cell in enumerate(row.cells, start=1):
            if row.layer not in targets and cell is not None and any(w == LET_THROUGH for w, _n in cell.words):
                targets[row.layer] = f"cell-{r}-{c}-evidence"
    return targets


def _table(view: GuardView, ledger: NumberLedger) -> str:
    head = ["Rule", "Layer", *view.columns]
    lines = [
        "<p>" + h(TABLE_NOTE) + "</p>",
        '<div class="rr-map rr-map--guard">',
        '<table class="rr-table">',
        "<thead><tr>" + "".join('<th scope="col">' + h(name) + "</th>" for name in head) + "</tr></thead>",
        "<tbody>",
    ]
    for r, row in enumerate(view.rows, start=1):
        lines.append(f'<tr id="row-{r}">')
        lines.append('<th scope="row">' + h(row.label) + "</th>")
        lines.append('<td class="rr-cell"><span class="rr-label">Layer</span>\n<p>' + h(row.layer)
                     + '</p>\n<p class="rr-what">' + h(row.what) + "</p>\n</td>")
        for c, (family, cell) in enumerate(zip(view.columns, row.cells), start=1):
            lines.append(_cell(r, c, row.label, family, cell, view.ide_confirmed, ledger))
        lines.append("</tr>")
    lines += ["</tbody>", "</table>", "</div>"]
    return "\n".join(lines)


def _legend() -> str:
    items = "\n".join("<dt>" + h(word) + "</dt><dd>" + h(meaning) + "</dd>" for word, meaning in LEGEND)
    return "\n".join(
        [
            '<div class="rr-legend">',
            "<dl>",
            items,
            "<dt>-</dt><dd>no case is bound to this Rule and family</dd>",
            "</dl>",
            "<p>Control cells list ALLOWED, BLOCKED, NOT DECIDED and DID NOT RUN first. "
            "Every other column lists HELD, LET THROUGH, NOT DECIDED and DID NOT RUN first. "
            "Other recorded outcomes follow. The table is the CLI reading.</p>",
            "</div>",
        ]
    )


def _differing(view: GuardView) -> str:
    label = " (" + IDE_UNCONFIRMED + ")" if not view.ide_confirmed else ""
    if not view.differing:
        return "<p>CLI and IDE readings agree" + label + "</p>"
    items = []
    for case in view.differing:
        items.append(
            "<li>"
            + h(case.row)
            + ": "
            + h(case.family)
            + ", "
            + h(case.kind)
            + ": "
            + h(case.action)
            + ". CLI: "
            + h(case.cli)
            + ". IDE: "
            + _ide(case, view.ide_confirmed)
            + ". "
            + ". ".join(_decided(case, view.ide_confirmed))
            + ". Source: "
            + h(case.source)
            + ".</li>"
        )
    return "<ul>\n" + "\n".join(items) + "\n</ul>"


def build_guard_page(view: GuardView, name: str, ledger: NumberLedger) -> Page:
    """The Page of one Guard_View. ``name`` is the flat file name, e.g. ``guard-1.html``."""
    exit_two = ledger.count(2, "guard note: exit code on record")
    exit_zero = ledger.count(0, "guard note: exit code on record")
    ide_state = "confirmed" if view.ide_confirmed else IDE_UNCONFIRMED
    parts = [
        "<h1>" + h(view.label) + " guard map</h1>",
        '<p class="rr-lede">' + h(LEDE) + "</p>",
        '<dl class="rr-meta">',
        "<div><dt>Started</dt><dd>" + started_time(view.started_at) + "</dd></div>",
        '<div><dt>HEAD</dt><dd><code class="rr-hash">' + h(view.head12) + "</code></dd></div>",
        "<div><dt>Platform</dt><dd>" + h(view.platform) + "</dd></div>",
        "<div><dt>Isolation</dt><dd>" + h(view.isolation) + "</dd></div>",
        "<div><dt>IDE reading</dt><dd>" + ide_state + "</dd></div>",
        "</dl>",
        "<h2>" + h(VERDICT_HEADING) + "</h2>",
    ]
    if view.layers:
        parts.append(layer_cards(view.layers, ledger, first_let_through(view)))
    else:
        parts.append("<p>" + h(NO_LAYER) + "</p>")
    parts += [
        "<p>For workspace hooks, the CLI reading blocks only on exit code "
        + exit_two
        + "; the IDE reading blocks on any nonzero exit code. "
        "A recorded escape without an exit code is read as LET THROUGH, or ALLOWED for a control. "
        "Permission rules use the recorded permission decision; "
        "git hooks block on any nonzero exit code and allow on "
        + exit_zero
        + ". A probe that deliberately removes a guard configuration can record LET THROUGH "
        "without a guard process running.</p>",
        "<p>This page shows recorded outcomes only. Everything the team wrote in its guard "
        "stays in the record.</p>",
        '<h2 id="map" tabindex="-1">Guard map</h2>',
    ]
    if view.rows:
        parts.append(_table(view, ledger))
    else:
        parts.append("<p>" + NO_RULES + "</p>")
    parts += ["<h2>CLI and IDE readings</h2>", _differing(view), "<h2>Legend</h2>", _legend()]
    return Page(name=name, title=h(view.label) + " guard map", body="\n".join(parts), skip_to_map=bool(view.rows))
