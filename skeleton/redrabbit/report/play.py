"""The Play page (``index.html``): the finding, the two bars, the game, the method, the recorded
results and three proof cards (Requirement 23.7 to 23.10 and 24.5 to 24.7).

Every figure is read from the records through ``facts.read`` and written through the Number_Ledger.
The headline number is a word chosen by ``facts.number_word`` from a ledgered count. The widths of
the bars are classes of the Stylesheet, written from the same counts by ``bar_specs``.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.report import rounds as rounds_mod
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import Facts, ledger_n, number_word
from redrabbit.report.plan import Card
from redrabbit.report.playscript import PLAY_SCRIPT
from redrabbit.report.rounds import BUG, Round2, lead_clause, promise_parts
from redrabbit.report.shell import CACHETOOLS_NAME, GUARD_NAME, HOW_NAME, INDEX_NAME, LINE_NAME, Page, link
from redrabbit.report.text import NumberLedger, criterion, h
from redrabbit.report.ui import DOT, DOWN, backdrop, code_card, number_block, percent, ratio, stamp

TIMER_SECONDS = 10
CONTROL_PREFIX = "control clean (verified): "

EYEBROW = "A fire drill for agent-written code"
EYEBROW_RECORDS = "committed records"
HEAD_1 = "All green."
HEAD_2 = "promises"
HEAD_3 = "broken."
META_LABEL = "The drill"
META = (("Drill", "self"), ("Records", ""), ("Seed", ""), ("Promises", ""))
RIGHT = " \u2192"
SUBHEAD_1 = "tests pass and cover"
SUBHEAD_2 = "of the parser. We planted a bug against each of its"
SUBHEAD_3 = "promises. The tests caught"
SUBHEAD_4 = "Kiro's reviewer agent caught"
STRIP = (
    ("Planted", "bugs, one per promise"),
    ("Gates", "tests, AI reviewer, guard hook"),
    ("Controls", "clean changes"),
    ("Record", "committed records, seed"),
)
LINK_RESULTS = "See the recorded results"
LINK_METHOD = "Read the method \u2192"
RULE = "Read the promise. Read the change. Ship it, or block it."
START = "Start"
NO_SCRIPT = "Without a script each round opens its own answer below it."
CALM = "The timer is off because your system asks for less motion. Take your time."
MORE_FINDING = "Coverage did not see the gap. The drill did."
RESULTS_NOTE = "The same gates, on the same rounds and on every promise of the self-drill."
RESULT_LINK = "Inspect the Line dossier \u2192"
PROOF_LINKS = {
    LINE_NAME: "Inspect the Line dossier \u2192",
    GUARD_NAME: "Inspect the Guard Drill dossier \u2192",
    CACHETOOLS_NAME: "Inspect the cachetools dossier \u2192",
}

PROTOCOL_TESTS = (
    "A test failed on the planted change. ESCAPED: every test passed. "
    "DID_NOT_RUN: the suite did not run to the end, or ran no test."
)
PROTOCOL_CONTROLS = (
    "A clean change should pass: ESCAPED is the right answer, CAUGHT would be a false alarm. "
    "The reviewer gate counts a reply only when a Kiro hook proves that the agent opened the changed file."
)
PROTOCOL_SEED_1 = "The rounds are chosen and ordered by seed"
PROTOCOL_SEED_2 = "and the ids of the records, through a sha256 key:"
PROTOCOL_SEED_3 = "planted changes that both test gates let ESCAPE,"
PROTOCOL_SEED_4 = "that both CAUGHT and"
PROTOCOL_SEED_5 = "clean change. Nothing is random, and no round is picked by its result."


def bar_specs(facts: Facts) -> tuple[tuple[str, int, int], ...]:
    """The widths of the bars: ``(name, numerator, denominator)``, for the Stylesheet."""
    hits, lines = facts.coverage
    return (
        ("cov-before", hits, lines),
        ("cov-after", hits, lines),
        ("pro-before", facts.guarded_before, facts.promises),
        ("pro-before-esc", facts.promises - facts.guarded_before, facts.promises),
        ("pro-after", facts.guarded_after, facts.promises),
        ("pro-after-esc", facts.promises - facts.guarded_after, facts.promises),
    )


def _bar_row(label: str, segments: Sequence[tuple[str, str]], value: str, extra: str = "") -> str:
    spans = "".join(f'<span class="rr-seg rr-viz-{tone} rr-fill-{name}"></span>' for tone, name in segments)
    return (
        '<div class="rr-bar-row"><span class="rr-bar-label">' + h(label) + '</span> <span class="rr-track" aria-hidden="true">'
        + spans + '</span> <b class="rr-bar-value">' + value + '</b> <span class="rr-bar-stamp">' + extra + "</span></div>"
    )


def _bars(facts: Facts, ledger: NumberLedger) -> str:
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    lines_text = ratio(hits, lines, ledger, "lines that ran")
    promises = facts.promises
    return "\n".join([
        '<section class="rr-bars" aria-label="' + h("The two measures") + '">',
        '<div class="rr-bar"><h2>' + h("Line coverage of the parser") + "</h2>",
        _bar_row("Before", (("baseline", "cov-before"),), pct),
        _bar_row("After", (("baseline", "cov-after"),), pct),
        '<p class="rr-bar-note">' + lines_text + " " + h("lines ran, before and after.") + "</p></div>",
        '<div class="rr-bar"><h2>' + h("Promises guarded") + "</h2>",
        _bar_row("Before", (("caught", "pro-before"), ("escaped", "pro-before-esc")),
                 ratio(facts.guarded_before, promises, ledger, "promises guarded before"), stamp(facts.rating_before, tilt=True)),
        _bar_row("After", (("caught", "pro-after"), ("escaped", "pro-after-esc")),
                 ratio(facts.guarded_after, promises, ledger, "promises guarded after"), stamp(facts.rating_after, tilt=True)),
        '<p class="rr-bar-note">' + h(MORE_FINDING) + "</p></div>",
        "</section>",
    ])


def _strip(facts: Facts, records: int, ledger: NumberLedger) -> str:
    """The four numbered items along the bottom of the hero (Requirement 26.6). Every figure is ledgered."""
    planted = ledger.count(facts.rabbits, "planted changes of the before record")
    controls = ledger.count(facts.controls_total, "clean controls")
    committed = ledger.count(records, "committed records of the build")
    seed = ledger.count(rounds_mod.SEED, "seed of the rounds")
    lines = (
        planted + " " + h(STRIP[0][1]),
        h(STRIP[1][1]),
        controls + " " + h(STRIP[2][1]),
        committed + " " + h(STRIP[3][1]) + " " + seed,
    )
    items = "".join(
        '<li><span class="rr-strip-n">' + f"{int(ledger.count(k, 'position of a strip item')):02d}" + ".</span> <b>" + h(word)
        + '</b> <span class="rr-strip-t">' + line + "</span></li>"
        for k, ((word, _text), line) in enumerate(zip(STRIP, lines), start=1)
    )
    return '<ol class="rr-strip" aria-label="' + h("The drill in four lines") + '">' + items + "</ol>"


def _meta(facts: Facts, records: int, ledger: NumberLedger) -> str:
    """The mono metadata strip above the hero headline (Requirement 28.2). Every figure is ledgered."""
    values = (
        h(META[0][1]),
        ledger.count(records, "committed records of the build, hero strip"),
        ledger.count(rounds_mod.SEED, "seed of the rounds, hero strip"),
        ledger.count(facts.promises, "promises drilled, hero strip"),
    )
    items = "".join("<div><dt>" + h(label) + "</dt><dd>" + value + "</dd></div>" for (label, _), value in zip(META, values))
    return '<dl class="rr-hero-meta" aria-label="' + h(META_LABEL) + '">' + items + "</dl>"


def _head(facts: Facts, records: int, rounds: Sequence[Round2], ledger: NumberLedger) -> str:
    ledger.count(facts.broken, "promises with an escaped planted change")
    word = number_word(facts.broken)
    tests = ledger.count(facts.tests_before, "tests executed before, full gate")
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    promises = ledger.count(facts.promises, "promises drilled")
    guarded = ratio(facts.guarded_before, facts.promises, ledger, "promises guarded before")
    reviewer = ratio(facts.reviewer_caught, facts.promises, ledger, "promises the reviewer caught")
    return "\n".join([
        '<header class="rr-cine">',
        backdrop(rounds[0].card, ledger),
        '<div class="rr-head">',
        _meta(facts, records, ledger),
        '<p class="rr-eyebrow">' + h(EYEBROW) + DOT + ledger.count(records, "committed records of the build") + " "
        + h(EYEBROW_RECORDS) + '<span class="rr-rule" aria-hidden="true"></span></p>',
        '<h1 class="rr-hero-h1"><span class="rr-h1-a">' + h(HEAD_1) + '</span> <span class="rr-h1-b">'
        + h(word + " " + HEAD_2) + ' <span class="rr-h1-hot">' + h(HEAD_3) + "</span></span></h1>",
        '<p class="rr-sub">' + tests + " " + h(SUBHEAD_1) + " " + pct + " " + h(SUBHEAD_2) + " " + promises + " "
        + h(SUBHEAD_3) + " " + guarded + ". " + h(SUBHEAD_4) + " " + reviewer + ".</p>",
        '<p class="rr-hero-links"><a class="rr-link-main" href="' + link("", INDEX_NAME, "results") + '">' + h(LINK_RESULTS) + DOWN
        + '</a> <a class="rr-link-quiet" href="' + link("", HOW_NAME, "method") + '">' + h(LINK_METHOD) + "</a></p>",
        "</div>",
        _strip(facts, records, ledger),
        "</header>",
    ])


def _answer(r: Round2, ledger: NumberLedger) -> str:
    """What the records say about one round: the verdicts, in the records' words."""
    out = []
    if r.kind == BUG:
        out.append('<p class="rr-truth"><strong>' + h("This change is a planted bug.") + "</strong> " + h(r.claim) + "</p>")
        words = {}
        for gate, verdict in r.tests:
            words.setdefault(verdict, []).append(gate)
        stamps = " ".join(stamp(v) + ' <span class="rr-muted">' + h(", ".join(g)) + "</span>" for v, g in words.items())
        out.append('<ul class="rr-lines"><li><b>' + h("Tests") + "</b> " + stamps + "</li>")
        out.append("<li><b>" + h("Kiro reviewer") + "</b> " + stamp(r.reviewer) + ' <span class="rr-muted">' + h(r.reviewer_text) + "</span></li></ul>")
    else:
        claim = r.claim[len(CONTROL_PREFIX):] if r.claim.startswith(CONTROL_PREFIX) else r.claim
        out.append('<p class="rr-truth"><strong>' + h("This change is clean.") + "</strong> " + h(claim) + "</p>")
        out.append('<ul class="rr-lines"><li><b>' + h("Kiro reviewer") + "</b> " + stamp(r.reviewer, clean=True)
                   + ' <span class="rr-muted">' + h(r.reviewer_text) + "</span></li></ul>")
    title, clause = promise_parts(r.promise_text)
    out.append('<p class="rr-title">' + h(r.promise_id) + " " + h(title) + "</p>")
    out.append("<blockquote>" + criterion(clause) + "</blockquote>")
    return "\n".join(out)


def _round(k: int, total: int, r: Round2, ledger: NumberLedger) -> str:
    n = ledger.count(k, "position of a round")
    title, clause = promise_parts(r.promise_text)
    kind = "rr-bug" if r.kind == BUG else "rr-clean"
    clean = r.kind != BUG
    last = k == total
    return "\n".join([
        f'<article class="rr-round {kind}" id="round-{k}" aria-label="' + h("Round") + " " + n + '">',
        '<h3 class="rr-nojs">' + h("Round") + " " + n + "</h3>",
        '<p class="rr-title">' + h(r.promise_id) + " " + h(title) + "</p>",
        '<p class="rr-promise">' + criterion(lead_clause(clause)) + "</p>",
        code_card(r.card, ledger),
        '<div class="rr-actions rr-jsonly">',
        f'<button type="button" class="rr-btn rr-btn-ship" id="ship-{k}">' + h("Ship") + " <kbd>S</kbd></button>",
        f'<button type="button" class="rr-btn rr-btn-block" id="block-{k}">' + h("Block") + " <kbd>B</kbd></button>",
        "</div>",
        '<details class="rr-reveal"><summary>' + h("Show the answer") + "</summary><div>",
        _answer(r, ledger),
        "</div></details>",
        '<div class="rr-feedback">',
        '<p class="rr-yours"><span class="rr-y-s" hidden>' + stamp("ESCAPED", tilt=True, clean=clean) + "</span> "
        '<span class="rr-y-b" hidden>' + stamp("CAUGHT", tilt=True, clean=clean) + "</span> "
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
    out = ['<ul class="rr-lines rr-ledger">']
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
    escaped = ledger.count(facts.controls_escaped, "controls answered ESCAPED")
    sentence = (
        "<li><b>" + h("False alarms") + "</b> <span>" + flagged + " " + h("of") + " " + ledger.count(facts.controls_flagged + facts.controls_escaped, "controls answered, the base of the flagged count") + " "
        + h("answered clean changes flagged (CAUGHT).") + " " + escaped + " " + h("answered ESCAPED, which is the right answer for a clean change.")
    )
    not_run = ledger.count(len(facts.controls_not_run), "controls answered DID_NOT_RUN")
    sentence += " " + not_run + " " + h("answered DID_NOT_RUN, so it is not counted as an answer.") + "</span></li>"
    out.append(sentence)
    for _rabbit_id, reason in facts.controls_not_run:
        out.append('<li class="rr-ledger-wait">' + stamp("DID_NOT_RUN") + " <span>" + h("The record says:") + " " + h(reason) + "</span></li>")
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
            reviewer = stamp(r.reviewer, clean=True)
        rows.append(
            "<tr><th scope=\"row\"><span class=\"rr-label\">" + h("Round") + " </span>" + ledger.count(k, "position of a round") + "</th>"
            "<td><span class=\"rr-label\">" + h("Promise") + " </span>" + h(r.promise_id) + " " + h(title)
            + '<br><span class="rr-muted">' + kind + "</span></td>"
            "<td><span class=\"rr-label\">" + h("Tests") + " </span>" + tests + "</td>"
            "<td><span class=\"rr-label\">" + h("Kiro reviewer") + " </span>" + reviewer + "</td></tr>"
        )
    return '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"


def proof_card(card: Card, href: str, position: str = "", label: str = "Open the page") -> str:
    """One proof card: an index, the heading, the rows (label, value) and the link."""
    rows = "\n".join('<li><span class="rr-muted">' + label_ + '</span> <span class="rr-val">' + value + "</span></li>"
                     for label_, value in card.rows)
    index = '<span class="rr-card-n">' + position + "</span> " if position else ""
    return "\n".join([
        '<article class="rr-card">',
        '<h3 class="rr-card-h">' + index + card.heading + "</h3>",
        '<ul class="rr-facts">',
        rows,
        "</ul>",
        '<p class="rr-go"><a href="' + href + '">' + h(label) + "</a></p>",
        "</article>",
    ])


def _protocol(ledger: NumberLedger) -> str:
    seed = ledger.count(rounds_mod.SEED, "seed of the rounds")
    escaped = number_word(ledger_n(ledger, rounds_mod.BUG_ESCAPED, "escaped rounds")).lower()
    caught = number_word(ledger_n(ledger, rounds_mod.BUG_CAUGHT, "caught rounds")).lower()
    clean = number_word(ledger_n(ledger, rounds_mod.CLEAN, "clean rounds")).lower()
    cells = (
        (h("Test gates"), stamp("CAUGHT"), h(PROTOCOL_TESTS)),
        (h("Clean controls"), stamp("ESCAPED", clean=True), h(PROTOCOL_CONTROLS)),
        (h("The rounds"), '<span class="rr-stamp">' + h("Seed") + " " + seed + "</span>",
         h(PROTOCOL_SEED_1) + " " + seed + " " + h(PROTOCOL_SEED_2) + " " + h(escaped) + " " + h(PROTOCOL_SEED_3) + " "
         + h(caught) + " " + h(PROTOCOL_SEED_4) + " " + h(clean) + " " + h(PROTOCOL_SEED_5)),
    )
    items = "".join(
        '<article class="rr-protocol-cell"><p class="rr-card-n">' + f"{int(ledger.count(k, 'position of a method card')):02d}"
        + "</p><h3>" + head + "</h3><p>" + mark + "</p><p>" + text + "</p></article>"
        for k, (head, mark, text) in enumerate(cells, start=1)
    )
    return ('<section class="rr-protocol" aria-label="' + h("How a round is graded") + '"><h2 class="rr-sr">'
            + h("How a round is graded") + "</h2>" + items + "</section>")


NUMBERS_LABEL = "Line coverage of the parser"
NUMBERS_BEFORE = "promises guarded before"
NUMBERS_ESCAPED = "promises escaped before"
NUMBERS_AFTER = "promises guarded after"
NUMBERS_REVIEWER = "promises the Kiro reviewer caught"
STAT_TESTS = "Tests passing"
STAT_PLANTED = "Planted changes"
STAT_CONTROLS = "Clean controls"
STAT_ROUNDS = "Rounds"
STAT_ALARMS = "Reviewer false alarms, of"
STAT_ALARMS_ANSWERED = "answered"
STAT_ALARMS_NOT_RUN = "did not run"
FINAL_HEAD = "Reproduce it"
FINAL_HOW = "How it's made"
FINAL_CHECK = "Verify with --check"


def _numbers(facts: Facts, total_rounds: int, ledger: NumberLedger) -> str:
    """The headline-number block (Requirement 25.6): coverage, the promise fractions and five counts."""
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    lines_text = ratio(hits, lines, ledger, "lines that ran")
    escaped_before = facts.promises - facts.guarded_before
    fracs = (
        ("plain", ratio(facts.guarded_before, facts.promises, ledger, "promises guarded before"), h(NUMBERS_BEFORE),
         stamp(facts.rating_before)),
        ("bad", ratio(escaped_before, facts.promises, ledger, "promises escaped before"), h(NUMBERS_ESCAPED), ""),
        ("good", ratio(facts.guarded_after, facts.promises, ledger, "promises guarded after"), h(NUMBERS_AFTER),
         stamp(facts.rating_after)),
        ("good", ratio(facts.reviewer_caught, facts.promises, ledger, "promises the reviewer caught"), h(NUMBERS_REVIEWER),
         stamp(facts.rating_reviewer)),
    )
    answered = facts.controls_flagged + facts.controls_escaped
    alarms_label = h(STAT_ALARMS) + " " + ledger.count(answered, "controls answered, the base of the false alarms") + " " + h(STAT_ALARMS_ANSWERED)
    if facts.controls_not_run:
        alarms_label += " (" + ledger.count(len(facts.controls_not_run), "controls answered DID_NOT_RUN") + " " + h(STAT_ALARMS_NOT_RUN) + ")"
    stats = (
        ("plain", ledger.count(facts.tests_before, "tests executed before, full gate"), h(STAT_TESTS)),
        ("plain", ledger.count(facts.rabbits, "planted changes of the before record"), h(STAT_PLANTED)),
        ("plain", ledger.count(facts.controls_total, "clean controls"), h(STAT_CONTROLS)),
        ("plain", ledger.count(total_rounds, "rounds"), h(STAT_ROUNDS)),
        ("bad" if facts.controls_flagged else "plain",
         ratio(facts.controls_flagged, answered, ledger, "controls flagged by the reviewer, of those answered"), alarms_label),
    )
    return ('<section class="rr-section rr-band" id="numbers" aria-labelledby="numbers-h"><h2 id="numbers-h">' + h(MORE_FINDING)
            + "</h2>" + number_block(h(NUMBERS_LABEL), pct, lines_text + " " + h("lines ran, before and after."), fracs, stats)
            + "</section>")


def _final() -> str:
    """The final band (Requirement 25.9). The one absolute Repo link of a page stays in the header."""
    return ('<section class="rr-final" aria-labelledby="final-h"><h2 id="final-h">' + h(FINAL_HEAD) + '</h2><p class="rr-cta">'
            + '<a class="rr-link-main" href="' + link("", HOW_NAME, "rebuild") + '">' + h(FINAL_CHECK)
            + '<span aria-hidden="true">' + h(RIGHT) + "</span></a> "
            + '<a class="rr-link-quiet" href="' + link("", HOW_NAME) + '">' + h(FINAL_HOW) + "</a></p></section>")

def build(exhibit: Exhibit, facts: Facts, rounds: Sequence[Round2], ledger: NumberLedger,
          proofs: Sequence[tuple[Card, str]], records: int = 0) -> Page:
    """The Play page. ``proofs`` are the three (card, page name) pairs: Line, Guard Drill, cachetools.
    ``records`` is the count of committed records that the build read."""
    total = len(rounds)
    seconds = ledger.count(TIMER_SECONDS, "seconds of the timer")
    rounds_html = "\n".join(_round(k, total, r, ledger) for k, r in enumerate(rounds, start=1))
    steps = "".join('<li class="rr-step"></li>' for _ in rounds)
    game = "\n".join([
        '<section class="rr-game" aria-labelledby="play-h">',
        '<div class="rr-play" id="play">',
        '<div class="rr-play-head"><h2 id="play-h">' + h("Spot the Rabbit") + "</h2>"
        '<p class="rr-count"><span class="rr-jsonly">' + h("Round") + ' <span id="rr-pos">' + ledger.count(1, "first round")
        + "</span> " + h("of") + " <span>" + ledger.count(total, "rounds") + "</span>" + DOT + "</span>" + h("Seed") + " "
        + ledger.count(rounds_mod.SEED, "seed of the rounds") + "</p>"
        '<ol class="rr-rail rr-jsonly" aria-hidden="true">' + steps + "</ol></div>",
        '<div class="rr-play-bar"><p class="rr-hint">' + h(RULE) + "</p>"
        '<p class="rr-timer rr-jsonly"><button type="button" class="rr-start" id="rr-start">' + h(START) + " " + seconds
        + '<span class="rr-unit"></span></button> <span class="rr-clock"><output id="rr-clock">' + seconds
        + '</output><span class="rr-unit"></span></span></p></div>',
        '<p class="rr-muted rr-nojs">' + h(NO_SCRIPT) + "</p>",
        '<p id="rr-calm" class="rr-muted" hidden>' + h(CALM) + "</p>",
        rounds_html,
        '<div class="rr-result" id="rr-result" tabindex="-1" hidden>',
        '<p class="rr-eyebrow">' + h("Your result") + "</p>",
        '<p class="rr-figure" id="rr-you" aria-live="polite"></p>',
        result_lines(rounds, exhibit, facts, ledger),
        '<p class="rr-result-go"><button type="button" class="rr-btn rr-btn-ghost" id="rr-again">' + h("Play again")
        + '</button> <a href="' + link("", LINE_NAME) + '">' + h(RESULT_LINK) + "</a></p>",
        "</div>",
        "</div>",
        "</section>",
    ])
    results = "\n".join([
        '<section class="rr-section" id="results" aria-labelledby="results-h">',
        '<h2 id="results-h">' + h("What the records say") + "</h2>",
        '<p class="rr-muted">' + h(RESULTS_NOTE) + "</p>",
        result_lines(rounds, exhibit, facts, ledger),
        '<details class="rr-drawer rr-spoiler"><summary>' + h("The rounds, as recorded (this spoils the game)") + "</summary><div>",
        _results_table(rounds, ledger),
        "</div></details>",
        "</section>",
    ])
    cards = "\n".join(
        proof_card(card, href, f"{int(ledger.count(k, 'position of a proof card')):02d}", PROOF_LINKS.get(href, "Open the page"))
        for k, (card, href) in enumerate(proofs, start=1)
    )
    body = "\n".join([
        _head(facts, records, rounds, ledger),
        '<div class="rr-hero rr-stage">',
        game,
        _bars(facts, ledger),
        "</div>",
        _protocol(ledger),
        _numbers(facts, total, ledger),
        results,
        '<section class="rr-section" aria-labelledby="proofs-h">',
        '<h2 id="proofs-h">' + h(number_word(ledger_n(ledger, len(proofs), "proof cards")) + " proofs") + "</h2>",
        '<div class="rr-cards">',
        cards,
        "</div>",
        "</section>",
        _final(),
    ])
    return Page(name=INDEX_NAME, title=h("Red Rabbit"), body=body, script=PLAY_SCRIPT)
