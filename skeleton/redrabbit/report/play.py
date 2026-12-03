"""The Play page (``index.html``): the finding, the two bars, the game, the recorded results, three proof cards.

Every figure is read from the records through ``facts.read`` and written through the Number_Ledger.
The headline number is a word chosen by ``facts.number_word`` from a ledgered count. The widths of
the bars are classes of the Stylesheet, written from the same counts by ``bar_specs``.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import Facts, ledger_n, number_word
from redrabbit.report.plan import Card
from redrabbit.report.playscript import PLAY_SCRIPT
from redrabbit.report.rounds import BUG, Round2, lead_clause, promise_parts
from redrabbit.report.shell import INDEX_NAME, Page
from redrabbit.report.text import NumberLedger, criterion, h
from redrabbit.report.ui import code_card, percent, ratio, stamp

TIMER_SECONDS = 10
CONTROL_PREFIX = "control clean (verified): "

EYEBROW = "A fire drill for agent-written code"
SUBHEAD_1 = "tests pass and cover"
SUBHEAD_2 = "of the parser. We planted a bug against each of its"
SUBHEAD_3 = "promises. The tests caught"
SUBHEAD_4 = "Kiro's reviewer agent caught"
RULE = "Read the promise. Read the change. Ship it, or block it."
START = "Start"
NO_SCRIPT = "Without a script each round opens its own answer below it."
CALM = "The timer is off because your system asks for less motion. Take your time."
MORE_FINDING = "Coverage did not see the gap. The drill did."
RESULTS_NOTE = "The same gates, on the same rounds and on every promise of the self-drill."


def bar_specs(facts: Facts) -> tuple[tuple[str, int, int], ...]:
    """The widths of the four bars: ``(name, numerator, denominator)``, for the Stylesheet."""
    hits, lines = facts.coverage
    return (
        ("cov-before", hits, lines),
        ("cov-after", hits, lines),
        ("pro-before", facts.guarded_before, facts.promises),
        ("pro-after", facts.guarded_after, facts.promises),
    )


def _bar_row(label: str, name: str, value: str, extra: str = "") -> str:
    return (
        '<div class="rr-bar-row"><span class="rr-muted">' + h(label) + '</span> <span class="rr-track" aria-hidden="true">'
        f'<span class="rr-fill rr-fill-{name}"></span></span> <b>' + value + '</b> <span class="rr-bar-stamp">' + extra + "</span></div>"
    )


def _bars(facts: Facts, ledger: NumberLedger) -> str:
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    lines_text = ratio(hits, lines, ledger, "lines that ran")
    promises = facts.promises
    return "\n".join([
        '<section class="rr-bars" aria-label="' + h("The two measures") + '">',
        '<div class="rr-bar"><h2>' + h("Line coverage of the parser") + "</h2>",
        _bar_row("Before", "cov-before", pct),
        _bar_row("After", "cov-after", pct),
        '<p class="rr-muted">' + lines_text + " " + h("lines ran, before and after.") + "</p></div>",
        '<div class="rr-bar"><h2>' + h("Promises guarded") + "</h2>",
        _bar_row("Before", "pro-before", ratio(facts.guarded_before, promises, ledger, "promises guarded before"),
                 stamp(facts.rating_before, tilt=True)),
        _bar_row("After", "pro-after", ratio(facts.guarded_after, promises, ledger, "promises guarded after"),
                 stamp(facts.rating_after, tilt=True)),
        '<p class="rr-muted">' + h(MORE_FINDING) + "</p></div>",
        "</section>",
    ])


def _head(facts: Facts, ledger: NumberLedger) -> str:
    ledger.count(facts.broken, "promises with an escaped planted change")
    word = number_word(facts.broken)
    tests = ledger.count(facts.tests_before, "tests executed before, full gate")
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    promises = ledger.count(facts.promises, "promises drilled")
    guarded = ratio(facts.guarded_before, facts.promises, ledger, "promises guarded before")
    reviewer = ratio(facts.reviewer_caught, facts.promises, ledger, "promises the reviewer caught")
    return "\n".join([
        '<div class="rr-head">',
        "<p class=\"rr-eyebrow\">" + h(EYEBROW) + "</p>",
        "<h1>" + h("All green. " + word + " promises broken.") + "</h1>",
        '<p class="rr-sub">' + tests + " " + h(SUBHEAD_1) + " " + pct + " " + h(SUBHEAD_2) + " " + promises + " "
        + h(SUBHEAD_3) + " " + guarded + ". " + h(SUBHEAD_4) + " " + reviewer + ".</p>",
        "</div>",
    ])


def _answer(r: Round2, ledger: NumberLedger) -> str:
    """What the records say about one round: the verdicts, in the records' words."""
    out = []
    if r.kind == BUG:
        out.append("<p><strong>" + h("This change is a planted bug.") + "</strong> " + h(r.claim) + "</p>")
        words = {}
        for gate, verdict in r.tests:
            words.setdefault(verdict, []).append(gate)
        stamps = " ".join(stamp(v) + ' <span class="rr-muted">' + h(", ".join(g)) + "</span>" for v, g in words.items())
        out.append('<ul class="rr-lines"><li><b>' + h("Tests") + "</b> " + stamps + "</li>")
        out.append("<li><b>" + h("Kiro reviewer") + "</b> " + stamp(r.reviewer) + ' <span class="rr-muted">' + h(r.reviewer_text) + "</span></li></ul>")
    else:
        claim = r.claim[len(CONTROL_PREFIX):] if r.claim.startswith(CONTROL_PREFIX) else r.claim
        out.append("<p><strong>" + h("This change is clean.") + "</strong> " + h(claim) + "</p>")
        out.append('<ul class="rr-lines"><li><b>' + h("Kiro reviewer") + "</b> " + stamp(r.reviewer, neutral=True)
                   + ' <span class="rr-muted">' + h(r.reviewer_text) + "</span></li></ul>")
    title, clause = promise_parts(r.promise_text)
    out.append('<p class="rr-title">' + h(r.promise_id) + " " + h(title) + "</p>")
    out.append("<blockquote>" + criterion(clause) + "</blockquote>")
    return "\n".join(out)


def _round(k: int, total: int, r: Round2, ledger: NumberLedger) -> str:
    n = ledger.count(k, "position of a round")
    title, clause = promise_parts(r.promise_text)
    kind = "rr-bug" if r.kind == BUG else "rr-clean"
    last = k == total
    return "\n".join([
        f'<article class="rr-round {kind}" id="round-{k}" aria-label="' + h("Round") + " " + n + '">',
        '<h3 class="rr-nojs">' + h("Round") + " " + n + "</h3>",
        '<p class="rr-title">' + h(r.promise_id) + " " + h(title) + "</p>",
        '<p class="rr-promise">' + criterion(lead_clause(clause)) + "</p>",
        '<p class="rr-path">' + h(r.card.path) + "</p>",
        code_card(r.card, ledger),
        '<div class="rr-actions rr-jsonly">',
        f'<button type="button" class="rr-btn rr-btn-ship" id="ship-{k}">' + h("Ship") + " <kbd>S</kbd></button>",
        f'<button type="button" class="rr-btn rr-btn-block" id="block-{k}">' + h("Block") + " <kbd>B</kbd></button>",
        "</div>",
        '<details class="rr-reveal"><summary>' + h("Show the answer") + "</summary><div>",
        _answer(r, ledger),
        "</div></details>",
        '<div class="rr-feedback">',
        '<p class="rr-yours"><span class="rr-y-s" hidden>' + stamp("ESCAPED", tilt=True, neutral=r.kind != BUG) + "</span> "
        '<span class="rr-y-b" hidden>' + stamp("CAUGHT", tilt=True, neutral=r.kind != BUG) + "</span> "
        '<span class="rr-verdict" aria-live="polite"></span></p>',
        _answer(r, ledger),
        '<button type="button" class="rr-btn rr-btn-ghost rr-next">' + h("See the result" if last else "Next round") + " <kbd>Enter</kbd></button>",
        "</div>",
        "</article>",
    ])


def result_lines(rounds: Sequence[Round2], exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> str:
    """The tests' result, the reviewer's result and the false alarms, on the same rounds and in all."""
    bugs = [r for r in rounds if r.kind == BUG]
    tests_hit = sum(1 for r in bugs if all(v == "CAUGHT" for _, v in r.tests))
    reviewer_hit = sum(1 for r in bugs if r.reviewer == "CAUGHT")
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    out = ['<ul class="rr-lines">']
    out.append(
        "<li><b>" + h("Tests") + "</b> <span>" + ratio(tests_hit, len(bugs), ledger, "tests caught on the rounds") + " "
        + h("caught on these rounds, with") + " " + pct + " " + h("line coverage.") + " </span><span class=\"rr-muted\">"
        + ratio(facts.guarded_before, facts.promises, ledger, "tests guarded promises") + " " + h("promises guarded in all.")
        + "</span> " + stamp(facts.rating_before, tilt=True) + "</li>"
    )
    out.append(
        "<li><b>" + h("Kiro reviewer") + "</b> <span>" + ratio(reviewer_hit, len(bugs), ledger, "reviewer caught on the rounds") + " "
        + h("caught on these rounds.") + " </span><span class=\"rr-muted\">"
        + ratio(facts.reviewer_caught, facts.promises, ledger, "reviewer caught promises") + " " + h("promises guarded in all.")
        + "</span> " + stamp(facts.rating_reviewer, tilt=True) + "</li>"
    )
    flagged = ledger.count(facts.controls_flagged, "controls flagged by the reviewer")
    total = ledger.count(facts.controls_total, "clean controls")
    escaped = ledger.count(facts.controls_escaped, "controls answered ESCAPED")
    sentence = (
        "<li><b>" + h("False alarms") + "</b> <span>" + flagged + " " + h("of") + " " + total + " "
        + h("clean changes flagged (CAUGHT).") + " " + escaped + " " + h("answered ESCAPED, which is the right answer for a clean change.")
    )
    not_run = ledger.count(len(facts.controls_not_run), "controls answered DID_NOT_RUN")
    sentence += " " + not_run + " " + h("answered DID_NOT_RUN, so it is not counted as an answer.") + "</span></li>"
    out.append(sentence)
    for k, (_rabbit_id, reason) in enumerate(facts.controls_not_run, start=1):
        out.append('<li class="rr-muted">' + stamp("DID_NOT_RUN") + " " + h("The record says:") + " " + h(reason) + "</li>")
    out.append("</ul>")
    return "\n".join(out)


def _results_table(rounds: Sequence[Round2], ledger: NumberLedger) -> str:
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Round", "Promise", "Tests", "Kiro reviewer"))
    rows = []
    for k, r in enumerate(rounds, start=1):
        title, _clause = promise_parts(r.promise_text)
        if r.kind == BUG:
            words = {}
            for gate, verdict in r.tests:
                words.setdefault(verdict, []).append(gate)
            tests = " ".join(stamp(v) for v in words)
            kind = h("A planted bug.")
            reviewer = stamp(r.reviewer)
        else:
            tests = h("Not drilled on clean changes.")
            kind = h("A clean change.")
            reviewer = stamp(r.reviewer, neutral=True)
        rows.append(
            "<tr><th scope=\"row\"><span class=\"rr-label\">" + h("Round") + " </span>" + ledger.count(k, "position of a round") + "</th>"
            "<td><span class=\"rr-label\">" + h("Promise") + " </span>" + h(r.promise_id) + " " + h(title)
            + '<br><span class="rr-muted">' + kind + "</span></td>"
            "<td><span class=\"rr-label\">" + h("Tests") + " </span>" + tests + "</td>"
            "<td><span class=\"rr-label\">" + h("Kiro reviewer") + " </span>" + reviewer + "</td></tr>"
        )
    return '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"


def proof_card(card: Card, href: str) -> str:
    """One proof card: the heading, the rows (label, value) and the link."""
    rows = "\n".join('<li><span class="rr-muted">' + label + '</span> <span class="rr-val">' + value + "</span></li>" for label, value in card.rows)
    return "\n".join([
        '<article class="rr-card">',
        "<h3>" + card.heading + "</h3>",
        '<ul class="rr-facts">',
        rows,
        "</ul>",
        '<p class="rr-go"><a href="' + href + '">' + h("Open the page") + "</a></p>",
        "</article>",
    ])


def build(exhibit: Exhibit, facts: Facts, rounds: Sequence[Round2], ledger: NumberLedger,
          proofs: Sequence[tuple[Card, str]]) -> Page:
    """The Play page. ``proofs`` are the three (card, page name) pairs: Line, Guard Drill, cachetools."""
    total = len(rounds)
    seconds = ledger.count(TIMER_SECONDS, "seconds of the timer")
    rounds_html = "\n".join(_round(k, total, r, ledger) for k, r in enumerate(rounds, start=1))
    game = "\n".join([
        '<section class="rr-game" aria-labelledby="play-h">',
        '<div class="rr-play" id="play">',
        '<div class="rr-play-head"><h2 id="play-h">' + h("Spot the Rabbit") + "</h2>"
        '<span class="rr-count rr-jsonly">' + h("Round") + ' <span id="rr-pos">' + ledger.count(1, "first round")
        + "</span> " + h("of") + " <span>" + ledger.count(total, "rounds") + "</span></span></div>",
        '<p class="rr-muted rr-hint">' + h(RULE) + "</p>",
        '<p class="rr-muted rr-nojs">' + h(NO_SCRIPT) + "</p>",
        '<p class="rr-timer rr-jsonly"><button type="button" class="rr-start" id="rr-start">' + h(START) + " " + seconds + '<span class="rr-unit"></span></button>'
        ' <span><output id="rr-clock">' + seconds + '</output><span class="rr-unit"></span></span></p>',
        '<p id="rr-calm" class="rr-muted" hidden>' + h(CALM) + "</p>",
        rounds_html,
        '<div class="rr-result" id="rr-result" tabindex="-1" hidden>',
        "<h3>" + h("Your result") + "</h3>",
        '<p class="rr-figure" id="rr-you" aria-live="polite"></p>',
        result_lines(rounds, exhibit, facts, ledger),
        '<button type="button" class="rr-btn rr-btn-ghost" id="rr-again">' + h("Play again") + "</button>",
        "</div>",
        "</div>",
        "</section>",
    ])
    results = "\n".join([
        '<section id="results" aria-labelledby="results-h">',
        '<h2 id="results-h">' + h("What the records say") + "</h2>",
        '<p class="rr-muted">' + h(RESULTS_NOTE) + "</p>",
        result_lines(rounds, exhibit, facts, ledger),
        '<details class="rr-drawer"><summary>' + h("The rounds, as recorded (this spoils the game)") + "</summary><div>",
        _results_table(rounds, ledger),
        "</div></details>",
        "</section>",
    ])
    cards = "\n".join(proof_card(card, href) for card, href in proofs)
    body = "\n".join([
        '<div class="rr-hero">',
        _head(facts, ledger),
        game,
        _bars(facts, ledger),
        "</div>",
        results,
        "<h2>" + h(number_word(ledger_n(ledger, len(proofs), "proof cards")) + " proofs") + "</h2>",
        '<section class="rr-cards" aria-label="' + h("Proofs") + '">',
        cards,
        "</section>",
    ])
    return Page(name=INDEX_NAME, title=h("Red Rabbit"), body=body, script=PLAY_SCRIPT)
