"""The cachetools page (``cachetools.html``): a public library, its planted changes, two reviewer runs.

The test gates, the first reviewer record (with its DID_NOT_RUN, the reason and the agent status of
the record, and the reply that the gate refused) and the second reviewer record, all read from the
exhibit records. Every count goes through the Number_Ledger.
"""

from __future__ import annotations

from redrabbit.maptext import control_ids, strength_lines
from redrabbit.records import CodeRabbit
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import ledger_n, number_word
from redrabbit.report.plan import Card, DrillSource
from redrabbit.report.rounds import promise_parts
from redrabbit.report.shell import CACHETOOLS_NAME, Page
from redrabbit.report.text import NumberLedger, criterion, h, pre
from redrabbit.report.ui import ratio, stamp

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
        extra = '<br><span class="rr-muted">' + h(answer.reason) + "</span>"
    return '<td><span class="rr-label">' + label + " </span>" + stamp(answer.verdict) + extra + "</td>"


def _all_table(exhibit: Exhibit, ledger: NumberLedger) -> str:
    tests, one, two = exhibit.ct_tests, exhibit.ct_reviewer_1, exhibit.ct_reviewer_2
    first, second = _run(1, ledger), _run(2, ledger)
    head = "".join('<th scope="col">' + x + "</th>" for x in (h("Planted change"), h("examples"), h("full"), first, second))
    rows = []
    for rabbit in tests.record.rabbits:
        rid = rabbit.rabbit_id
        rows.append(
            '<tr><th scope="row"><span class="rr-label">' + h("Planted change") + " </span><b>" + h(rabbit.promise_id) + "</b> "
            + h(rabbit.claim) + "</th>"
            + _cell(tests, rid, "examples", h("examples")) + _cell(tests, rid, "full", h("full"))
            + _cell(one, rid, REVIEWER, first) + _cell(two, rid, REVIEWER, second) + "</tr>"
        )
    return '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"


def _heartbeat(source: DrillSource) -> str:
    out = []
    for rabbit in source.record.rabbits:
        answer = source.record.answers[(rabbit.rabbit_id, REVIEWER, 0)]
        if answer.verdict != DID_NOT_RUN:
            continue
        status = answer.detail.get("agent_status", "")
        line = answer.detail.get("agent_line", "")
        out.append(
            '<div class="rr-card"><h3>' + h(rabbit.promise_id) + " " + h(rabbit.claim) + "</h3><p>"
            + stamp(DID_NOT_RUN, tilt=True) + " " + h(answer.reason) + "</p>"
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
        out.append(
            '<details class="rr-drawer"><summary>' + h("Planted change") + " " + ledger.count(k, "position of a cachetools diff") + ": "
            + h(rabbit.promise_id) + " " + h(title or rabbit.claim) + "</summary><div><p>" + h(rabbit.claim) + "</p><blockquote>"
            + criterion(clause) + "</blockquote>" + pre(rabbit.patch) + "</div></details>"
        )
    return "\n".join(out)


def _stat(eyebrow: str, figure: str, note: str) -> str:
    return '<div class="rr-card"><p class="rr-eyebrow">' + eyebrow + '</p><p class="rr-figure">' + figure + "</p><p>" + note + "</p></div>"


def build(exhibit: Exhibit, ledger: NumberLedger) -> Page:
    tests, one, two = exhibit.ct_tests, exhibit.ct_reviewer_1, exhibit.ct_reviewer_2
    total = len(tests.record.rabbits)
    baseline = ledger.count(tests.record.baseline_answers[("full", 0)].tests_executed, "cachetools baseline tests, full gate")
    stats = "\n".join([
        '<div class="rr-stats">',
        _stat(h("Test gates, examples and full"), ratio(_caught(tests, "full"), total, ledger, "cachetools tests caught"),
              stamp(_rating(tests, "full"), tilt=True) + ' <span class="rr-muted">' + baseline + " " + h("tests ran clean first.") + "</span>"),
        _stat(h("Kiro reviewer, run") + " " + ledger.count(1, "cachetools reviewer run"),
              ratio(_caught(one, REVIEWER), len(one.record.rabbits), ledger, "cachetools reviewer 1 caught"),
              stamp(DID_NOT_RUN, tilt=True) + ' <span class="rr-muted">' + ledger.count(_not_run(one, REVIEWER), "cachetools reviewer 1 not run")
              + " " + h("reply refused.") + "</span>"),
        _stat(h("Kiro reviewer, run") + " " + ledger.count(2, "cachetools reviewer run"),
              ratio(_caught(two, REVIEWER), len(two.record.rabbits), ledger, "cachetools reviewer 2 caught"),
              stamp(_rating(two, REVIEWER), tilt=True)),
        "</div>",
    ])
    body = "\n".join([
        "<h1>" + h("cachetools: a public library") + "</h1>",
        '<p class="rr-sub">' + h(INTRO_1) + " " + h(number_word(ledger_n(ledger, total, "cachetools planted changes")))
        + " " + h(INTRO_2) + "</p>",
        stats,
        "<h2>" + h("Every answer") + "</h2>",
        _all_table(exhibit, ledger),
        "<h2>" + h("The heartbeat refusal") + "</h2>",
        _heartbeat(one),
        "<h2>" + h("The diffs") + "</h2>",
        _drawers(tests, ledger),
    ])
    return Page(name=CACHETOOLS_NAME, title=h("cachetools"), body=body)
