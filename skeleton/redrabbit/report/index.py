"""The index Page and the cards of its records.

A drill card takes its gates from ``MapView.columns`` and its strength summary from
the map page renderer, which excludes controls from ratings and counts.
It never reads the reviewer agent, config path, model or trusted tools.
"""

from __future__ import annotations

import re
from typing import Sequence

from redrabbit.maptext import control_ids, controls_notice, strength_lines
from redrabbit.report.drillpage import REVIEWER_NOTE, first_escapes, gate_line
from redrabbit.report.plan import Card, DrillSource, HardenSource
from redrabbit.report.shell import HOW_NAME, SPOT_NAME, Page, link
from redrabbit.report.text import NumberLedger, h

DEFAULT_TITLE = "Red Rabbit report"
ABOUT = (
    "Red Rabbit plants small changes, each aimed at one promise in your Kiro spec, "
    "in a throwaway copy of a project, sends them through the project's gates, and reports "
    "which gates noticed. "
    "Each card below is one stored record."
)
# Coverage is a separate measurement in exhibit-self/README.md, Results. Bind the
# case study to these exact record bytes so another drill cannot inherit its claims.
SELF_DRILL_SHA256 = "b15f143222f2da53a2af4a31125fb5f7c180dd2497594dcf4a495309a86d2de8"
SELF_COVERAGE_LINES = (140, 141)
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
    controls = control_ids(source.record)
    by_gate = {g.gate: g for g in strength_lines(view, source.record, controls)}
    targets = first_escapes(view, controls)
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
    if controls:
        rows += (("Controls", h(controls_notice(controls))),)
    return Card(
        kind="drill",
        heading=h("Drill ") + ledger.count(source.n, "position of the --drill argument"),
        rows=rows,
        link_name=f"map-{source.n}.html",
    )


HOLE_STATES = ("CLOSED", "NOT CLOSED", "NOT RUN")


def harden_card(source: HardenSource, ledger: NumberLedger) -> Card:
    """The card of one Harden_Record: spec, commit, date, Run_Id and the holes in each state."""
    view = source.view
    holes = ", ".join(
        h(state) + " " + ledger.count(sum(1 for hole in view.holes if hole.state == state), f"holes {state}")
        for state in HOLE_STATES
    )
    rows = (
        ("Spec", h(view.spec_folder)),
        ("Base commit", '<code class="rr-hash">' + h(view.base_commit[:12]) + "</code>"),
        ("Date", h(card_date(view.started_at))),
        ("Run id", '<code class="rr-hash">' + h(source.source.run_id) + "</code>"),
        ("Promises", holes),
    )
    return Card(
        kind="harden",
        heading=h("Hardener ") + ledger.count(source.n, "position of the --harden argument"),
        rows=rows,
        link_name=f"harden-{source.n}.html",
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


def _finding(source: DrillSource, base_url: str, ledger: NumberLedger) -> str:
    record = source.record
    tested = ledger.count(record.baseline_answers[("full", 0)].tests_executed, "self-drill full baseline tests")
    promises = {rabbit.promise_id for rabbit in record.rabbits}
    guarded = {rabbit.promise_id for rabbit in record.rabbits
               if record.answers[(rabbit.rabbit_id, "full", 0)].verdict == "CAUGHT"}
    caught = ledger.count(len(guarded), "self-drill promises caught by full")
    total = ledger.count(len(promises), "self-drill promises drilled")
    hits, lines = SELF_COVERAGE_LINES
    coverage = ledger.count(hits, "exhibit-self Results full line hits") + " of " + ledger.count(lines, "exhibit-self Results executable lines")
    percent = h(f"{100 * hits / lines:.1f}%")
    return "\n".join([
        '<section class="rr-finding">',
        '<h1>' + tested + ' green tests guarded ' + caught + ' of ' + total + ' promises.</h1>',
        '<p class="rr-hook">All green. That is the scary part.</p>',
        '<p class="rr-lede">We drilled Red Rabbit\'s own parser. Four planted changes passed both test gates.</p>',
        '<p class="rr-primary"><a href="' + link(base_url, SPOT_NAME) + '">Spot the rabbit</a></p>',
        '<div class="rr-contrast">',
        '<div><p><strong>' + coverage + '</strong> executable lines ran <strong>(' + percent + ')</strong>.</p>',
        '<div class="rr-track rr-track--coverage" aria-hidden="true"><span></span></div></div>',
        '<div><p><strong>' + caught + ' of ' + total + '</strong> drilled promises guarded. <strong>BLIND IN PLACES</strong>.</p>',
        '<div class="rr-track rr-track--promises" aria-hidden="true"><span></span></div></div>',
        '</div>',
        '<p class="rr-provenance">Recorded self-drill, full arm, seed 0. Line coverage was measured separately at the exhibit pin. '
        'These are six drilled promises, not the whole spec. '
        '<a href="' + link(base_url, f"map-{source.n}.html") + '">Read the recorded evidence</a>.</p>',
        '</section>',
        '<section class="rr-about"><h2>A fire drill for agent-written code.</h2>',
        '<p>' + h(ABOUT) + '</p>',
        '<p>Your tests, your Kiro reviewer and your hooks are the gates. '
        'A check that is asleep looks the same as a check with nothing to catch.</p></section>',
    ])


def build(cards: Sequence[Card], title: str, base_url: str, spot: bool = False,
          feature: DrillSource | None = None, ledger: NumberLedger | None = None) -> Page:
    """The index: a record-bound self-drill finding when available, then every evidence card.

    ``spot`` adds the link to ``spot.html`` (when the Site holds the spot the rabbit page).
    """
    featured = spot and feature is not None and feature.source.sha256 == SELF_DRILL_SHA256
    parts = ([_finding(feature, base_url, ledger if ledger is not None else NumberLedger())] if featured else
             ["<h1>" + h(title) + "</h1>", '<p class="rr-lede">' + h(ABOUT) + "</p>"])
    parts.extend(_card(card, base_url) for card in cards)
    if spot and not featured:
        parts.append('<p><a href="' + link(base_url, SPOT_NAME) + '">' + h("Spot the rabbit") + "</a></p>")
    parts.append('<p><a href="' + link(base_url, HOW_NAME) + '">' + h("How this was made") + "</a></p>")
    return Page(name="index.html", title=h(title), body="\n".join(parts))
