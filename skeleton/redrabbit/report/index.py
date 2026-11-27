"""The index Page and the cards of its records.

A drill card takes its gates from ``MapView.columns`` and its ratings and counts from
``MapView.gate_lines``, in that order. It never calls ``promisemap`` and computes no rating.
It never reads the reviewer agent, config path, model or trusted tools.
"""

from __future__ import annotations

import re
from typing import Sequence

from redrabbit.report.drillpage import REVIEWER_NOTE, first_escapes, gate_line
from redrabbit.report.plan import Card, DrillSource
from redrabbit.report.shell import HOW_NAME, Page, link
from redrabbit.report.text import NumberLedger, h

DEFAULT_TITLE = "Red Rabbit report"
ABOUT = (
    "Red Rabbit plants one small, known bug in a throwaway copy of a project for each acceptance "
    "criterion of a spec, sends it through the gates of the project, and reports which gates let "
    "it through. Each card below is one stored record."
)
NO_GATE = "No gate ran."
LINK_TEXT = {
    "drill": "Open the promise map",
    "harden": "Open the hardener page",
    "guard": "Open the guard map",
}
DEFAULT_LINK_TEXT = "Open the page"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def card_date(started_at: str) -> str:
    """The date part of ``started_at`` when it starts with ``YYYY-MM-DD``, else the whole text."""
    return started_at[:10] if _DATE.match(started_at) else started_at


def _gate_item(gate: str, line, ledger: NumberLedger, href: str) -> str:
    """``gate: rating - caught n, escaped n, did not run n``, laid out as the map Page lays it out."""
    if line is None:
        return '<li class="rr-gate"><span class="rr-gate-name">' + h(gate) + "</span></li>"
    return gate_line(line, ledger, last=", ", href=href)


def drill_card(source: DrillSource, ledger: NumberLedger, base_url: str) -> Card:
    """The card of one drill: spec, commit, date, Run_Id, and one line per gate."""
    view = source.view
    by_gate = {g.gate: g for g in view.gate_lines}
    targets = first_escapes(view)
    if view.columns:
        gates = '<ul class="rr-gates">\n' + "\n".join(
            _gate_item(g, by_gate.get(g), ledger,
                       link(base_url, f"map-{source.n}.html", targets[g]) if g in targets else "")
            for g in view.columns
        ) + "\n</ul>"
    else:
        gates = h(NO_GATE)
    rows = (
        ("Spec", h(view.spec_folder)),
        ("Base commit", '<code class="rr-hash">' + h(view.commit12) + "</code>"),
        ("Date", h(card_date(view.started_at))),
        ("Run id", '<code class="rr-hash">' + h(source.source.run_id) + "</code>"),
        ("Reviewer", h(REVIEWER_NOTE)),
        ("Gates", gates),
    )
    return Card(
        kind="drill",
        heading=h("Drill ") + ledger.count(source.n, "position of the --drill argument"),
        rows=rows,
        link_name=f"map-{source.n}.html",
    )


def _card(card: Card, base_url: str) -> str:
    rows = "\n".join("<dt>" + label + "</dt><dd>" + value + "</dd>" for label, value in card.rows)
    text = LINK_TEXT.get(card.kind, DEFAULT_LINK_TEXT)
    return "\n".join(
        [
            '<section class="rr-card">',
            "<h2>" + card.heading + "</h2>",
            "<dl>",
            rows,
            "</dl>",
            '<p class="rr-go"><a href="' + link(base_url, card.link_name) + '">' + h(text) + "</a></p>",
            "</section>",
        ]
    )


def build(cards: Sequence[Card], title: str, base_url: str) -> Page:
    """The Page ``index.html``: the title as its one ``h1``, one sentence, one card per record."""
    parts = ["<h1>" + h(title) + "</h1>", '<p class="rr-lede">' + h(ABOUT) + "</p>"]
    parts.extend(_card(card, base_url) for card in cards)
    parts.append('<p><a href="' + link(base_url, HOW_NAME) + '">' + h("How this was made") + "</a></p>")
    return Page(name="index.html", title=h(title), body="\n".join(parts))
