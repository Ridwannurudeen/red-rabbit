"""The Line page (``line.html``): the self-drill before and after, the reviewer, the false alarms, the diffs.

One page replaces the three maps of a v1 site. Every verdict word, count and diff comes from the
exhibit records (``--drill``) and the controls folder; the coverage measurement is the one that
``index.py`` binds to the exact before and after records.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.records import CodeRabbit
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import Facts, ledger_n, number_word
from redrabbit.report.plan import Card, DrillSource
from redrabbit.report.rounds import promise_parts
from redrabbit.report.shell import LINE_NAME, Page
from redrabbit.report.text import NumberLedger, criterion, h, pre
from redrabbit.report.ui import percent, ratio, stamp

ARROW = " \u2192 "
CONTROL_PREFIX = "control clean (verified): "
INTRO_1 = "Red Rabbit drilled its own parser."
INTRO_2 = (
    "planted changes, each aimed at one promise of its own spec, went through the project's gates one at a "
    "time in a throwaway copy of the code. No planted change reached a branch."
)
TESTS_NOTE = "The parser, the spec and the planted changes did not change between the two runs."
COVERAGE_NOTE = (
    "Line coverage of the parser is a separate measurement of the full gate at the exhibit pin. "
    "It was the same before and after, so it did not see the gap."
)
REVIEWER_NOTE = "The Kiro reviewer agent read each change and its promise, on the same planted changes, in one record."
CONTROLS_NOTE_1 = "A clean change should pass. The reviewer ran once on"
CONTROLS_NOTE_2 = (
    "clean changes. CAUGHT would be a false alarm; ESCAPED is the right answer for a clean change. "
    "DID_NOT_RUN means the gate did not count a reply."
)
NOTE_CONTROLS = "Clean controls are unverified for every input: they were checked on the tested documents only."


def control_kind(claim: str) -> str:
    """The kind of a clean change, as its claim names it: ``control clean (verified): rename of ...: ...``."""
    text = claim[len(CONTROL_PREFIX):] if claim.startswith(CONTROL_PREFIX) else claim
    return text.split(":", 1)[0].strip() if ":" in text else text


def _words(source: DrillSource, rabbit_id: str, gates: Sequence[str]) -> list[str]:
    seen: list[str] = []
    for gate in gates:
        answer = source.record.answers.get((rabbit_id, gate, 0))
        if answer is not None and answer.verdict not in seen:
            seen.append(answer.verdict)
    return seen


def _stamps(words: Sequence[str]) -> str:
    return " ".join(stamp(w) for w in words)


def _title(source: DrillSource, promise_id: str) -> tuple[str, str]:
    text = next((c.text for c in source.record.criteria if c.id == promise_id), promise_id)
    return promise_parts(text)


def card(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> Card:
    """The proof card of the Play page."""
    hits, lines = facts.coverage
    return Card(
        kind="drill",
        heading=h("Line"),
        rows=(
            (h("Promises guarded"), ratio(facts.guarded_before, facts.promises, ledger, "card promises before")
             + h(ARROW) + ratio(facts.guarded_after, facts.promises, ledger, "card promises after")),
            (h("Tests"), ledger.count(facts.tests_before, "card tests before") + h(ARROW)
             + ledger.count(facts.tests_after, "card tests after")),
            (h("Coverage"), ratio(hits, lines, ledger, "card coverage before") + h(ARROW) + ratio(hits, lines, ledger, "card coverage after")),
        ),
        link_name=LINE_NAME,
    )


def _compare(facts: Facts, ledger: NumberLedger) -> str:
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    added = ledger.count(facts.tests_after - facts.tests_before, "tests that Kiro added, full gate")
    items = [
        ("Promises guarded", ratio(facts.guarded_before, facts.promises, ledger, "promises before"),
         ratio(facts.guarded_after, facts.promises, ledger, "promises after"),
         stamp(facts.rating_before, tilt=True), stamp(facts.rating_after, tilt=True)),
        ("Tests, full gate", ledger.count(facts.tests_before, "tests before"), ledger.count(facts.tests_after, "tests after"), "", ""),
        ("Tests, examples gate", ledger.count(facts.examples_before, "examples before"), ledger.count(facts.examples_after, "examples after"), "", ""),
        ("Line coverage", ratio(hits, lines, ledger, "lines before"),
         ratio(hits, lines, ledger, "lines after"), pct + " " + h("before and after"), ""),
    ]
    out = ['<div class="rr-compare">']
    for label, before, after, sb, sa in items:
        foot = '<p class="rr-stamps">' + sb + (" " + sa if sa else "") + "</p>" if sb else ""
        out.append(
            '<div class="rr-card"><p class="rr-eyebrow">' + h(label) + "</p>"
            '<p class="rr-figure">' + before + h(ARROW) + after + "</p>" + foot + "</div>"
        )
    out.append("</div>")
    out.append("<p>" + h("Kiro wrote") + " " + added + " " + h("new tests from the spec.") + " " + h(TESTS_NOTE) + "</p>")
    out.append("<p>" + h(COVERAGE_NOTE) + "</p>")
    return "\n".join(out)


def _map(exhibit: Exhibit, ledger: NumberLedger) -> str:
    before, after, reviewer = exhibit.before, exhibit.after, exhibit.reviewer
    gates = ("examples", "full")
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Promise", "Tests before", "Tests after", "Kiro reviewer"))
    rows = []
    for rabbit in before.record.rabbits:
        title, _clause = _title(before, rabbit.promise_id)
        rid = rabbit.rabbit_id
        rows.append(
            "<tr><th scope=\"row\"><span class=\"rr-label\">" + h("Promise") + " </span>" + h(rabbit.promise_id) + " " + h(title) + "</th>"
            "<td><span class=\"rr-label\">" + h("Tests before") + " </span>" + _stamps(_words(before, rid, gates)) + "</td>"
            "<td><span class=\"rr-label\">" + h("Tests after") + " </span>" + _stamps(_words(after, rid, gates)) + "</td>"
            "<td><span class=\"rr-label\">" + h("Kiro reviewer") + " </span>" + _stamps(_words(reviewer, rid, ("reviewer",))) + "</td></tr>"
        )
    return '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"


def _controls(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> str:
    source = exhibit.controls
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Clean change", "Promise", "Kiro reviewer"))
    rows = []
    for k, rabbit in enumerate(source.record.rabbits, start=1):
        claim = control_kind(rabbit.claim)
        answer = source.record.answers[(rabbit.rabbit_id, "reviewer", 0)]
        title, _clause = _title(source, rabbit.promise_id)
        cell = stamp(answer.verdict, neutral=answer.verdict != "DID_NOT_RUN")
        if answer.verdict == "DID_NOT_RUN":
            cell += ('<br><span class="rr-muted">' + h("The record says:") + " " + h(answer.reason) + ". "
                     + h("The reply it did not count:") + " " + h(str(answer.detail.get("agent_line", ""))) + "</span>")
        rows.append(
            "<tr><th scope=\"row\"><span class=\"rr-label\">" + h("Clean change") + " </span>" + ledger.count(k, "position of a control") + ". " + h(claim) + "</th>"
            "<td><span class=\"rr-label\">" + h("Promise") + " </span>" + h(rabbit.promise_id) + " " + h(title) + "</td>"
            "<td><span class=\"rr-label\">" + h("Kiro reviewer") + " </span>" + cell + "</td></tr>"
        )
    flagged = ledger.count(facts.controls_flagged, "controls flagged")
    total = ledger.count(facts.controls_total, "controls")
    escaped = ledger.count(facts.controls_escaped, "controls ESCAPED")
    not_run = ledger.count(len(facts.controls_not_run), "controls DID_NOT_RUN")
    summary = (
        "<p><strong>" + flagged + " " + h("of") + " " + total + " " + h("clean changes flagged.") + "</strong> " + escaped + " "
        + h("answered ESCAPED and") + " " + not_run + " " + h("answered DID_NOT_RUN. The gate did not count that reply as an answer.") + "</p>"
    )
    return (
        summary + '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"
        + '<p class="rr-note">' + h(NOTE_CONTROLS) + "</p>"
    )


def _drawers(source: DrillSource, label: str, ledger: NumberLedger) -> str:
    out = []
    for k, rabbit in enumerate(source.record.rabbits, start=1):
        if not isinstance(rabbit, CodeRabbit):
            continue
        title, clause = _title(source, rabbit.promise_id)
        out.append(
            '<details class="rr-drawer"><summary>' + h(label) + " " + ledger.count(k, "position of a diff") + ": " + h(rabbit.promise_id)
            + " " + h(title) + "</summary><div><p>" + h(rabbit.claim) + "</p><blockquote>" + criterion(clause) + "</blockquote>"
            + pre(rabbit.patch) + "</div></details>"
        )
    return "\n".join(out)


def build(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> Page:
    body = "\n".join([
        "<h1>" + h("Line: the self-drill") + "</h1>",
        '<p class="rr-sub">' + h(INTRO_1) + " " + h(number_word(ledger_n(ledger, facts.rabbits, "planted changes")))
        + " " + h(INTRO_2) + "</p>",
        "<h2>" + h("Before and after") + "</h2>",
        _compare(facts, ledger),
        _map(exhibit, ledger),
        "<h2>" + h("The reviewer column") + "</h2>",
        "<p>" + h(REVIEWER_NOTE) + " " + ratio(facts.reviewer_caught, facts.promises, ledger, "reviewer caught") + " "
        + h("promises guarded.") + " " + stamp(facts.rating_reviewer, tilt=True) + "</p>",
        "<h2>" + h("False alarms") + "</h2>",
        "<p>" + h(CONTROLS_NOTE_1) + " " + ledger.count(facts.controls_total, "clean controls") + " " + h(CONTROLS_NOTE_2) + "</p>",
        _controls(exhibit, facts, ledger),
        "<h2>" + h("The diffs") + "</h2>",
        "<h3>" + h("Planted changes") + "</h3>",
        _drawers(exhibit.before, "Planted change", ledger),
        "<h3>" + h("Clean changes") + "</h3>",
        _drawers(exhibit.controls, "Clean change", ledger),
    ])
    return Page(name=LINE_NAME, title=h("Line"), body=body)
