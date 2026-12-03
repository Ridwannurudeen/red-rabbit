"""The cachetools page (``cachetools.html``): a public library, its planted changes, two reviewer runs
(Requirement 23.14 and 24.12).

The test gates, the first reviewer record (with its DID_NOT_RUN, the reason and the agent status of
the record, and the reply that the gate refused) and the second reviewer record, all read from the
exhibit records. Every count and time goes through the Number_Ledger.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.maptext import control_ids, strength_lines
from redrabbit.records import CodeRabbit
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import ledger_n, number_word
from redrabbit.report.index import card_date
from redrabbit.report.plan import Card, DrillSource
from redrabbit.report.redact import redact
from redrabbit.report.rounds import promise_parts
from redrabbit.report.shell import CACHETOOLS_NAME, HOW_NAME, Page, link
from redrabbit.report.text import NumberLedger, criterion, h
from redrabbit.report.ui import (
    DOT, DOWN, cell, gap, kpi, kpis, meta_strip, method_box, next_link, patch_card, pin, ratio, seconds, stamp, table, time_range,
)

DID_NOT_RUN = "DID_NOT_RUN"
REVIEWER = "reviewer"
INTRO_1 = "Red Rabbit also drilled a public library, cachetools."
INTRO_2 = (
    "planted changes, each a bug that once shipped and broke a documented promise, went through the test gates "
    "and then through the Kiro reviewer agent, in a first and a second reviewer run."
)
HEARTBEAT = (
    "The reviewer gate counts a reply only when a Kiro hook proves that the agent opened the changed file. "
    "That proof is the heartbeat. Without it the gate refuses the reply, whatever the reply says, and the "
    "verdict is DID_NOT_RUN. The record keeps the reply it refused, shown here as it is. "
    "The first record is kept unchanged; the second record is a separate run."
)
CONTROLS_GAP = "The exhibit holds no clean-control record for cachetools, so no false-alarm figure is shown for it."
REDACTION_NOTE = (
    "A word of the library that is not in this repository's allowlist reads as <redacted>: that is the privacy rule "
    "of the site at work, not a broken diff."
)


def _caught(source: DrillSource, gate: str) -> int:
    record = source.record
    return sum(1 for r in record.rabbits if record.answers[(r.rabbit_id, gate, 0)].verdict == "CAUGHT")


def _not_run(source: DrillSource, gate: str) -> int:
    record = source.record
    return sum(1 for r in record.rabbits if record.answers[(r.rabbit_id, gate, 0)].verdict == DID_NOT_RUN)


def _rating(source: DrillSource, gate: str) -> str:
    lines = strength_lines(source.view, source.record, control_ids(source.record))
    return next(line.rating for line in lines if line.gate == gate)


def _title(source: DrillSource, promise_id: str) -> tuple[str, str]:
    text = next((c.text for c in source.record.criteria if c.id == promise_id), promise_id)
    return promise_parts(text)


def _run(n: int, ledger: NumberLedger) -> str:
    return h("Reviewer, run") + " " + ledger.count(n, "cachetools reviewer run")


def _durations(source: DrillSource, gates: Sequence[str]) -> list[float]:
    return [a.duration_seconds for (_rid, gate, seed), a in source.record.answers.items() if gate in gates and seed == 0]


def card(exhibit: Exhibit, ledger: NumberLedger) -> Card:
    """The proof card of the Play page."""
    tests, one, two = exhibit.ct_tests, exhibit.ct_reviewer_1, exhibit.ct_reviewer_2
    total = len(tests.record.rabbits)
    return Card(
        kind="drill",
        heading=h("cachetools"),
        rows=(
            (h("Test gates"), ratio(_caught(tests, "full"), total, ledger, "cachetools tests caught")),
            (_run(1, ledger), ratio(_caught(one, REVIEWER), len(one.record.rabbits), ledger, "cachetools reviewer 1 caught")
             + " " + h("and") + " " + ledger.count(_not_run(one, REVIEWER), "cachetools reviewer 1 not run") + " " + stamp(DID_NOT_RUN)),
            (_run(2, ledger), ratio(_caught(two, REVIEWER), len(two.record.rabbits), ledger, "cachetools reviewer 2 caught")),
        ),
        link_name=CACHETOOLS_NAME,
    )


def _cell(source: DrillSource, rabbit_id: str, gate: str, label: str) -> str:
    answer = source.record.answers[(rabbit_id, gate, 0)]
    extra = ""
    if answer.verdict == DID_NOT_RUN:
        extra = '<br><span class="rr-reason">' + h(answer.reason) + "</span>"
    return '<td><span class="rr-label">' + label + " </span>" + stamp(answer.verdict) + extra + "</td>"


def _all_table(exhibit: Exhibit, ledger: NumberLedger) -> str:
    tests, one, two = exhibit.ct_tests, exhibit.ct_reviewer_1, exhibit.ct_reviewer_2
    first, second = _run(1, ledger), _run(2, ledger)
    head = "".join('<th scope="col">' + x + "</th>" for x in (h("Planted change"), h("examples"), h("full"), first, second, h("Evidence")))
    rows = []
    for k, rabbit in enumerate(tests.record.rabbits, start=1):
        rid = rabbit.rabbit_id
        wait = any(s.record.answers[(rid, g, 0)].verdict == DID_NOT_RUN for s, g in ((one, REVIEWER), (two, REVIEWER)))
        evidence = (
            '<a href="' + link("", CACHETOOLS_NAME, f"ct-diff-{k}") + '">' + h("Diff") + DOWN + "</a>" + DOT
            + '<a href="' + link("", HOW_NAME, "rec-ct-tests") + '">' + h("Record \u2192") + "</a>"
        )
        rows.append(
            ('<tr class="rr-row-wait">' if wait else "<tr>")
            + '<th scope="row"><span class="rr-label">' + h("Planted change") + " </span><b>" + h(rabbit.promise_id) + "</b> "
            + h(rabbit.claim) + "</th>"
            + _cell(tests, rid, "examples", h("examples")) + _cell(tests, rid, "full", h("full"))
            + _cell(one, rid, REVIEWER, first) + _cell(two, rid, REVIEWER, second)
            + cell("Evidence", evidence, cls="rr-evidence") + "</tr>"
        )
    return ('<div class="rr-table-wrap"><table class="rr-table" aria-label="' + h("Every answer") + '"><thead><tr>' + head
            + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table></div>")


def _heartbeat(source: DrillSource) -> str:
    out = []
    for rabbit in source.record.rabbits:
        answer = source.record.answers[(rabbit.rabbit_id, REVIEWER, 0)]
        if answer.verdict != DID_NOT_RUN:
            continue
        status = answer.detail.get("agent_status", "")
        line = answer.detail.get("agent_line", "")
        out.append(
            '<div class="rr-refusal"><p class="rr-eyebrow">' + h("Refused reply") + "</p><h3>" + h(rabbit.promise_id) + " "
            + h(rabbit.claim) + "</h3><p>" + stamp(DID_NOT_RUN, tilt=True) + " " + h(answer.reason) + "</p>"
            + "<p>" + h(HEARTBEAT) + "</p>"
            + '<dl class="rr-dl"><dt>' + h("Agent status in the record") + "</dt><dd><code>" + h(str(status)) + "</code></dd>"
            + "<dt>" + h("The reply the gate refused, as the record holds it") + '</dt><dd class="rr-quote">' + h(str(line)) + "</dd></dl></div>"
        )
    return "\n".join(out)


def _drawers(source: DrillSource, ledger: NumberLedger) -> str:
    out = []
    for k, rabbit in enumerate(source.record.rabbits, start=1):
        if not isinstance(rabbit, CodeRabbit):
            continue
        title, clause = _title(source, rabbit.promise_id)
        answer = source.record.answers.get((rabbit.rabbit_id, "full", 0))
        stamps = stamp(answer.verdict) if answer is not None else ""
        out.append(
            f'<details class="rr-drawer" id="ct-diff-{k}"><summary><span class="rr-sum-t">' + h("Planted change") + " "
            + ledger.count(k, "position of a cachetools diff") + ": " + h(rabbit.promise_id) + " " + h(title or rabbit.claim)
            + '</span> <span class="rr-sum-s">' + stamps + "</span></summary><div>"
            + '<p class="rr-truth">' + h(rabbit.claim) + "</p><blockquote>" + criterion(clause) + "</blockquote>"
            + patch_card(rabbit.patch, ledger) + "</div></details>"
        )
    return "\n".join(out)


def build(exhibit: Exhibit, ledger: NumberLedger, next_page: tuple[str, str] | None = None) -> Page:
    tests, one, two = exhibit.ct_tests, exhibit.ct_reviewer_1, exhibit.ct_reviewer_2
    total = len(tests.record.rabbits)
    base = tests.record.baseline_answers[("full", 0)]
    baseline = ledger.count(base.tests_executed, "cachetools baseline tests, full gate")
    meta = meta_strip((
        ("Spec", "<code>" + h(tests.record.spec_file) + "</code>"),
        ("Planted changes", ledger.count(total, "cachetools planted changes, strip")),
        ("Baseline, full gate", ledger.count(base.tests_executed, "cachetools baseline tests, strip") + " " + h("tests")
         + DOT + seconds(base.duration_seconds, ledger, "cachetools baseline time") + " " + h("s")),
        ("Run date", h(card_date(tests.record.started_at))),
    ), "The run")
    pins = ('<p class="rr-pins">' + pin("tests", tests.source.run_id, "rec-ct-tests") + " "
            + pin("reviewer 1", one.source.run_id, "rec-ct-reviewer-1") + " "
            + pin("reviewer 2", two.source.run_id, "rec-ct-reviewer-2") + "</p>")
    stats = kpis([
        kpi(h("Test gates, examples and full"), ratio(_caught(tests, "full"), total, ledger, "cachetools tests caught"),
            stamp(_rating(tests, "full"), tilt=True) + ' <span class="rr-muted">' + baseline + " " + h("tests ran clean first.")
            + " " + time_range(_durations(tests, ("examples", "full")), ledger, "cachetools test gates time") + "</span>"),
        kpi(h("Kiro reviewer, run") + " " + ledger.count(1, "cachetools reviewer run"),
            ratio(_caught(one, REVIEWER), len(one.record.rabbits), ledger, "cachetools reviewer 1 caught"),
            stamp(DID_NOT_RUN, tilt=True) + ' <span class="rr-muted">' + ledger.count(_not_run(one, REVIEWER), "cachetools reviewer 1 not run")
            + " " + h("reply refused.") + " " + time_range(_durations(one, (REVIEWER,)), ledger, "cachetools reviewer 1 time") + "</span>",
            tone_class="wait"),
        kpi(h("Kiro reviewer, run") + " " + ledger.count(2, "cachetools reviewer run"),
            ratio(_caught(two, REVIEWER), len(two.record.rabbits), ledger, "cachetools reviewer 2 caught"),
            stamp(_rating(two, REVIEWER), tilt=True) + ' <span class="rr-muted">'
            + time_range(_durations(two, (REVIEWER,)), ledger, "cachetools reviewer 2 time") + "</span>"),
    ], "The three runs")
    rules = (
        (stamp("CAUGHT"), h("A test failed on the planted change, or the reviewer flagged it with a heartbeat.")),
        (stamp("ESCAPED"), h("Every test passed, or the reviewer let the change through.")),
        (stamp(DID_NOT_RUN), h("No heartbeat, so the reply was refused and not counted, whatever it said.")),
    )
    body = "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Public library") + "</p>",
        "<h1>" + h("cachetools: a public library") + "</h1>",
        '<p class="rr-sub">' + h(INTRO_1) + " " + h(number_word(ledger_n(ledger, total, "cachetools planted changes")))
        + " " + h(INTRO_2) + "</p>",
        meta,
        pins,
        "</header>",
        '<section class="rr-section" aria-labelledby="runs-h">',
        '<h2 id="runs-h">' + h("Three runs") + "</h2>",
        '<div class="rr-chart-grid">' + stats + method_box(h("How a gate is graded"), rules) + "</div>",
        gap(CONTROLS_GAP),
        "</section>",
        '<section class="rr-section" aria-labelledby="all-h">',
        '<h2 id="all-h">' + h("Every answer") + "</h2>",
        _all_table(exhibit, ledger),
        "</section>",
        '<section class="rr-section" id="heartbeat" aria-labelledby="hb-h">',
        '<h2 id="hb-h">' + h("The heartbeat refusal") + "</h2>",
        _heartbeat(one),
        "</section>",
        '<section class="rr-section" id="diffs" aria-labelledby="diffs-h">',
        '<h2 id="diffs-h">' + h("The diffs") + "</h2>",
        '<p class="rr-muted">' + h(REDACTION_NOTE) + "</p>" if any(redact(r.patch) != r.patch for r in tests.record.rabbits if isinstance(r, CodeRabbit)) else "",
        _drawers(tests, ledger),
        "</section>",
        next_link(*next_page) if next_page else "",
    ])
    return Page(name=CACHETOOLS_NAME, title=h("cachetools"), body=body)
