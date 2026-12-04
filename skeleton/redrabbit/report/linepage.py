"""The Line page (``line.html``): the self-drill before and after, the gate chart, the gate-vs-gate
compare view, the false alarms and the diffs (Requirement 23.12, 24.8 and 24.9).

Every verdict word, count, time and diff comes from the exhibit records (``--drill``); the coverage
measurement is the one that ``index.py`` binds to the exact before and after records. The compare
view is one table that is complete without a script; ``LINE_SCRIPT`` only hides and marks columns
and counts what the cells already say.
"""

from __future__ import annotations

from typing import Sequence

from redrabbit.records import CodeRabbit
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import Facts, ledger_n, number_word
from redrabbit.report.index import card_date
from redrabbit.report.plan import Card, DrillSource
from redrabbit.report.rounds import promise_parts
from redrabbit.report.shell import GUARD_NAME, HOW_NAME, LINE_NAME, Page, link
from redrabbit.report.text import NumberLedger, criterion, h
from redrabbit.report.ui import (
    DOT, DOWN, cell, chart, chart_row, gap, kpi, kpis, meta_strip, method_box, next_link, patch_card, percent, pin, ratio,
    stamp, table, tile, tile_row, tile_rows, time_range, width,
)

GUARD_NOTE_1 = "The guard hook is drilled on the"
GUARD_NOTE_2 = "Guard Drill page"
GUARD_NOTE_3 = "with attack probes, so it has no tile for each planted change."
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
HARDENER_GAP = "No hardener record is among the exhibit records, so the hardener's proofs are not shown here."
COMPARE_INTRO = (
    "Pick two gates to set them side by side. Rows where the two gates gave different answers are marked. "
    "Without a script every gate is shown."
)
CHART_METHOD = (
    "One planted change per promise. A test gate's verdict is the full gate's; the time range covers the "
    "examples and the full gate of every planted change, as the record holds it."
)
GATES = (
    ("col-before", "Tests before"),
    ("col-after", "Tests after"),
    ("col-reviewer", "Kiro reviewer"),
)
VERDICT_CLASS = {"CAUGHT": "rr-verdict-caught", "ESCAPED": "rr-verdict-escaped"}
TEST_GATES = ("examples", "full")

# The one inline script of the Line page (Requirement 24.10). It reads every verdict from the classes
# of the table, writes only with textContent and holds no figure, no URL and no storage.
LINE_SCRIPT = (
    '(function(){var d=document,q=function(s){return Array.prototype.slice.call(d.querySelectorAll(s))};'
    'd.documentElement.classList.add("rr-js");'
    'var a=d.getElementById("rr-gate-a"),b=d.getElementById("rr-gate-b"),all=d.getElementById("rr-gate-all"),'
    'out=d.getElementById("rr-gate-diff"),rows=q(".rr-cmp tbody tr"),'
    'cols=Array.prototype.map.call(a.options,function(o){return o.value});'
    'function verdict(row,col){var cell=row.querySelector("."+col);if(!cell){return ""}'
    'return cell.classList.contains("rr-verdict-caught")?"caught":cell.classList.contains("rr-verdict-escaped")?"escaped":"other"}'
    'function name(s){return s.options[s.selectedIndex].text}'
    'function draw(){var x=a.value,y=b.value,every=all.getAttribute("aria-pressed")==="true",diff=0,ca=0,cb=0,n=rows.length;'
    'cols.forEach(function(col){q(".rr-cmp ."+col).forEach(function(e){e.classList.toggle("rr-col-off",!every&&col!==x&&col!==y)})});'
    'rows.forEach(function(r){var p=verdict(r,x),s=verdict(r,y);if(p==="caught"){ca++}if(s==="caught"){cb++}'
    'var differ=x!==y&&p!==s;if(differ){diff++}r.classList.toggle("rr-row-delta",differ)});'
    'out.textContent=x===y?"The same gate on both sides: "+name(a)+", "+ca+"/"+n+" CAUGHT.":'
    'name(a)+": "+ca+"/"+n+" CAUGHT \\u00b7 "+name(b)+": "+cb+"/"+n+" CAUGHT \\u00b7 they differ on "+diff+" of "+n+" promises."}'
    'a.addEventListener("change",draw);b.addEventListener("change",draw);'
    'all.addEventListener("click",function(){all.setAttribute("aria-pressed",all.getAttribute("aria-pressed")==="true"?"false":"true");draw()});'
    'q(".rr-diff-link").forEach(function(link){link.addEventListener("click",function(){'
    'var t=d.getElementById(link.getAttribute("href").split("#")[1]);if(t){t.open=true}})});'
    'draw()})();'
)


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


def _verdict(source: DrillSource, rabbit_id: str, gate: str) -> str:
    answer = source.record.answers.get((rabbit_id, gate, 0))
    return "" if answer is None else answer.verdict


def _stamps(words: Sequence[str]) -> str:
    return " ".join(stamp(w) for w in words)


def _title(source: DrillSource, promise_id: str) -> tuple[str, str]:
    text = next((c.text for c in source.record.criteria if c.id == promise_id), promise_id)
    return promise_parts(text)


def _durations(source: DrillSource, gates: Sequence[str]) -> list[float]:
    return [a.duration_seconds for (rid, gate, seed), a in source.record.answers.items()
            if gate in gates and seed == 0 and a.duration_seconds is not None]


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
            (h("False alarms"), ledger.count(facts.controls_flagged, "card controls flagged") + " " + h("of") + " "
             + ledger.count(facts.controls_flagged + facts.controls_escaped, "card controls answered") + " " + h("answered")),
        ),
        link_name=LINE_NAME,
    )


def _head(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> str:
    before, after = exhibit.before.record, exhibit.after.record
    drilled = ledger.count(len(before.rabbits), "planted changes of the self-drill") + " " + h("of") + " " + ledger.count(
        len(before.criteria), "criteria of the spec")
    cells = (
        ("Spec", "<code>" + h(before.spec_file) + "</code>"),
        ("Criteria drilled", drilled),
        ("Before run", h(card_date(before.started_at))),
        ("After run", h(card_date(after.started_at))),
    )
    return "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Self-drill") + "</p>",
        "<h1>" + h("Line: the self-drill") + "</h1>",
        '<p class="rr-sub">' + h(INTRO_1) + " " + h(number_word(ledger_n(ledger, facts.rabbits, "planted changes")))
        + " " + h(INTRO_2) + "</p>",
        meta_strip(cells, "The run"),
        '<p class="rr-pins">' + pin("before", exhibit.before.source.run_id, "rec-self-before") + " "
        + pin("after", exhibit.after.source.run_id, "rec-self-after") + " "
        + pin("reviewer", exhibit.reviewer.source.run_id, "rec-self-reviewer") + " "
        + pin("controls", exhibit.controls.source.run_id, "rec-self-controls") + "</p>",
        "</header>",
    ])


def _compare(facts: Facts, ledger: NumberLedger) -> str:
    hits, lines = facts.coverage
    pct = percent(hits, lines, ledger, "coverage of the parser")
    added = ledger.count(facts.tests_after - facts.tests_before, "tests that Kiro added, full gate")
    cells = [
        kpi(h("Promises guarded"), ratio(facts.guarded_before, facts.promises, ledger, "promises before") + h(ARROW)
            + ratio(facts.guarded_after, facts.promises, ledger, "promises after"),
            stamp(facts.rating_before, tilt=True) + " " + stamp(facts.rating_after, tilt=True)),
        kpi(h("Tests, full gate"), ledger.count(facts.tests_before, "tests before") + h(ARROW)
            + ledger.count(facts.tests_after, "tests after"), h("Kiro wrote") + " " + added + " " + h("new tests from the spec.")),
        kpi(h("Tests, examples gate"), ledger.count(facts.examples_before, "examples before") + h(ARROW)
            + ledger.count(facts.examples_after, "examples after"), h(TESTS_NOTE)),
        kpi(h("Line coverage"), ratio(hits, lines, ledger, "lines before") + h(ARROW) + ratio(hits, lines, ledger, "lines after"),
            pct + " " + h("before and after.") + " " + '<span class="rr-stamp">' + h("unchanged") + "</span>"),
    ]
    return kpis(cells, "Before and after") + '<p class="rr-note-plain">' + h(COVERAGE_NOTE) + "</p>"


def _gate_row(label: str, source: DrillSource, gate: str, time_gates: Sequence[str], exhibit: Exhibit, ledger: NumberLedger) -> str:
    rabbits = exhibit.before.record.rabbits
    words = [_verdict(source, r.rabbit_id, gate) for r in rabbits]
    total = len(rabbits)
    caught = sum(1 for w in words if w == "CAUGHT")
    escaped = sum(1 for w in words if w == "ESCAPED")
    other = total - caught - escaped
    segments = [("caught", f"pct-{width(caught, total)}"), ("escaped", f"pct-{width(escaped, total)}")]
    if other:
        segments.append(("notrun", f"pct-{width(other, total)}"))
    numbers = (ledger.count(caught, label + " caught") + " " + h("CAUGHT") + DOT + ledger.count(escaped, label + " escaped")
               + " " + h("ESCAPED") + (DOT + ledger.count(other, label + " other") + " " + h("DID_NOT_RUN") if other else ""))
    sub = time_range(_durations(source, time_gates), ledger, label + " time")
    return chart_row(h(label), segments, numbers, sub)


def _chart(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> str:
    hits, lines = facts.coverage
    rows = [
        _gate_row("Tests before", exhibit.before, "full", TEST_GATES, exhibit, ledger),
        _gate_row("Tests after", exhibit.after, "full", TEST_GATES, exhibit, ledger),
        _gate_row("Kiro reviewer", exhibit.reviewer, "reviewer", ("reviewer",), exhibit, ledger),
        chart_row(h("Line coverage"), (("baseline", f"pct-{width(hits, lines)}"),),
                  ratio(hits, lines, ledger, "chart coverage") + " " + h("lines ran"), h("before and after")),
    ]
    graph = chart(h("Caught and escaped, by gate"), rows,
                  (("caught", "CAUGHT"), ("escaped", "ESCAPED"), ("notrun", "DID_NOT_RUN"), ("baseline", "Line coverage")),
                  h(CHART_METHOD))
    rules = (
        (stamp("CAUGHT"), h("A test failed on the planted change, or the reviewer flagged it with a heartbeat.")),
        (stamp("ESCAPED"), h("Every test passed, or the reviewer let the change through.")),
        (stamp("DID_NOT_RUN"), h("The gate did not run to the end, or it gave no counted reply. It is never folded into a count.")),
        (h("Guarded"), h("A promise is guarded when the full test gate CAUGHT its planted change.")),
    )
    return '<div class="rr-chart-grid">' + graph + method_box(h("How a gate is graded"), rules) + "</div>"


def _gate_cell(column: str, label: str, source: DrillSource, rabbit_id: str, gates: Sequence[str], key_gate: str) -> str:
    words = _words(source, rabbit_id, gates)
    verdict = _verdict(source, rabbit_id, key_gate)
    if len(words) > 1:
        value = " ".join(stamp(_verdict(source, rabbit_id, g)) + ' <span class="rr-muted">' + h(g) + "</span>" for g in gates)
    else:
        value = _stamps(words)
    cls = column + " " + VERDICT_CLASS.get(verdict, "rr-verdict-dnr")
    return cell(label, value, cls=cls)


def _compare_view(exhibit: Exhibit, ledger: NumberLedger) -> str:
    before, after, reviewer = exhibit.before, exhibit.after, exhibit.reviewer
    rows = []
    for k, rabbit in enumerate(before.record.rabbits, start=1):
        title, _clause = _title(before, rabbit.promise_id)
        rid = rabbit.rabbit_id
        position = ledger.count(k, "position of a planted change")
        evidence = (
            f'<a class="rr-diff-link" href="' + link("", LINE_NAME, f"planted-{k}") + '">' + h("Diff") + DOWN + "</a>"
            + DOT + '<a href="' + link("", HOW_NAME, "rec-self-before") + '">' + h("Record \u2192") + "</a>"
        )
        rows.append(
            "<tr>" + cell("Promise", "<b>" + h(rabbit.promise_id) + "</b> " + h(title)
                          + '<br><span class="rr-muted">' + h("Planted change") + " " + position + "</span>", header=True)
            + _gate_cell("col-before", "Tests before", before, rid, TEST_GATES, "full")
            + _gate_cell("col-after", "Tests after", after, rid, TEST_GATES, "full")
            + _gate_cell("col-reviewer", "Kiro reviewer", reviewer, rid, ("reviewer",), "reviewer")
            + cell("Evidence", evidence, cls="rr-evidence") + "</tr>"
        )
    head = '<th scope="col">' + h("Promise") + "</th>" + "".join(
        f'<th scope="col" class="{col}">' + h(name) + "</th>" for col, name in GATES) + '<th scope="col">' + h("Evidence") + "</th>"

    def options(selected: str) -> str:
        return "\n".join(f'<option value="{col}"' + (" selected" if col == selected else "") + ">" + h(name) + "</option>"
                       for col, name in GATES)

    bar = "\n".join([
        '<div class="rr-compare-bar rr-jsonly" role="group" aria-label="' + h("Compare two gates") + '">',
        '<p class="rr-picker"><label for="rr-gate-a">' + h("Gate A") + '</label> <select id="rr-gate-a" class="rr-select">'
        + options("col-before") + "</select></p>",
        '<span class="rr-vs" aria-hidden="true">' + h("vs") + "</span>",
        '<p class="rr-picker"><label for="rr-gate-b">' + h("Gate B") + '</label> <select id="rr-gate-b" class="rr-select">'
        + options("col-reviewer") + "</select></p>",
        '<button type="button" class="rr-btn-sm" id="rr-gate-all" aria-pressed="false">' + h("Show all gates") + "</button>",
        "</div>",
        '<p class="rr-compare-summary rr-jsonly" id="rr-gate-diff" aria-live="polite"></p>',
    ])
    return "\n".join([
        '<section class="rr-section" id="compare" aria-labelledby="compare-h">',
        '<h2 id="compare-h">' + h("Gate against gate") + "</h2>",
        '<p class="rr-muted">' + h(COMPARE_INTRO) + "</p>",
        bar,
        '<div class="rr-table-wrap"><table class="rr-table rr-cmp" aria-label="' + h("Every promise, every gate") + '"><thead><tr>'
        + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table></div>",
        "</section>",
    ])


def _controls(exhibit: Exhibit, facts: Facts, ledger: NumberLedger) -> str:
    source = exhibit.controls
    rows = []
    for k, rabbit in enumerate(source.record.rabbits, start=1):
        claim = control_kind(rabbit.claim)
        answer = source.record.answers[(rabbit.rabbit_id, "reviewer", 0)]
        title, _clause = _title(source, rabbit.promise_id)
        value = stamp(answer.verdict, clean=True)
        wait = answer.verdict == "DID_NOT_RUN"
        if wait:
            value += ('<br><span class="rr-reason">' + h("The record says:") + " " + h(answer.reason) + ". "
                      + h("The reply it did not count:") + " " + h(str(answer.detail.get("agent_line", ""))) + "</span>")
        evidence = (
            '<a class="rr-diff-link" href="' + link("", LINE_NAME, f"control-{k}") + '">' + h("Diff") + DOWN + "</a>"
            + DOT + '<a href="' + link("", HOW_NAME, "rec-self-controls") + '">' + h("Record \u2192") + "</a>"
        )
        rows.append(
            ('<tr class="rr-row-wait">' if wait else "<tr>")
            + cell("Clean change", ledger.count(k, "position of a control") + ". " + h(claim), header=True)
            + cell("Promise", h(rabbit.promise_id) + " " + h(title))
            + cell("Kiro reviewer", value)
            + cell("Evidence", evidence, cls="rr-evidence") + "</tr>"
        )
    flagged = ledger.count(facts.controls_flagged, "controls flagged")
    escaped = ledger.count(facts.controls_escaped, "controls ESCAPED")
    not_run = ledger.count(len(facts.controls_not_run), "controls DID_NOT_RUN")
    summary = kpis([
        kpi(h("Flagged (false alarms)"), flagged + " " + h("of") + " " + ledger.count(facts.controls_flagged + facts.controls_escaped, "controls answered"),
            h("answered") + (", " + not_run + " " + h("did not run") if facts.controls_not_run else "") + "."),
        kpi(h("Answered ESCAPED"), escaped, stamp("ESCAPED", clean=True) + " " + h("the right answer for a clean change")),
        kpi(h("Answered DID_NOT_RUN"), not_run, stamp("DID_NOT_RUN") + " " + h("not counted as an answer")),
    ], "False alarms")
    return (
        "<p><strong>" + flagged + " " + h("of") + " " + ledger.count(facts.controls_flagged + facts.controls_escaped, "controls answered, the base of the flagged count") + " " + h("answered clean changes flagged.") + "</strong> " + escaped + " "
        + h("answered ESCAPED and") + " " + not_run + " " + h("answered DID_NOT_RUN. The gate did not count that reply as an answer.") + "</p>"
        + summary
        + '<div class="rr-table-wrap">' + table(("Clean change", "Promise", "Kiro reviewer", "Evidence"), rows, "Every clean change") + "</div>"
        + '<p class="rr-note">' + h(NOTE_CONTROLS) + "</p>"
    )


def _drawers(exhibit: Exhibit, source: DrillSource, label: str, fragment: str, ledger: NumberLedger, *, clean: bool) -> str:
    out = []
    for k, rabbit in enumerate(source.record.rabbits, start=1):
        if not isinstance(rabbit, CodeRabbit):
            continue
        title, clause = _title(source, rabbit.promise_id)
        rid = rabbit.rabbit_id
        if clean:
            answer = source.record.answers.get((rid, "reviewer", 0))
            stamps = stamp(answer.verdict, clean=True) if answer is not None else ""
            said = [("Kiro reviewer", answer)] if answer is not None else []
        else:
            stamps = (stamp(_verdict(exhibit.before, rid, "full")) + h(ARROW) + stamp(_verdict(exhibit.after, rid, "full"))
                      + " " + stamp(_verdict(exhibit.reviewer, rid, "reviewer")))
            said = [("Kiro reviewer", exhibit.reviewer.record.answers.get((rid, "reviewer", 0)))]
        lines = []
        for who, answer in said:
            if answer is not None and answer.reason:
                lines.append("<li><b>" + h(who) + "</b> " + stamp(answer.verdict, clean=clean) + ' <span class="rr-muted">'
                             + h(answer.reason) + "</span></li>")
        if not clean:
            after = exhibit.after.record.answers.get((rid, "full", 0))
            failing = after.detail.get("failing_test_ids", []) if after is not None and isinstance(after.detail, dict) else []
            if isinstance(failing, list):
                lines.append("<li><b>" + h("Tests after, full gate") + "</b> " + ledger.count(len(failing), "failing tests after")
                             + " " + h("tests failed on this change.") + "</li>")
        out.append(
            f'<details class="rr-drawer" id="{fragment}-{k}"><summary><span class="rr-sum-t">' + h(label) + " "
            + ledger.count(k, "position of a diff") + ": " + h(rabbit.promise_id) + " " + h(title)
            + '</span> <span class="rr-sum-s">' + stamps + "</span></summary><div>"
            + '<p class="rr-truth">' + h(rabbit.claim) + "</p><blockquote>" + criterion(clause) + "</blockquote>"
            + patch_card(rabbit.patch, ledger)
            + ('<ul class="rr-lines">' + "".join(lines) + "</ul>" if lines else "") + "</div></details>"
        )
    return "\n".join(out)


def _tiles(exhibit: Exhibit, ledger: NumberLedger) -> str:
    """One row per planted change with a verdict tile per gate (Requirement 25.8)."""
    before, after, reviewer = exhibit.before, exhibit.after, exhibit.reviewer
    rows = []
    for k, rabbit in enumerate(before.record.rabbits, start=1):
        title, _clause = _title(before, rabbit.promise_id)
        rid = rabbit.rabbit_id
        position = ledger.count(k, "position of a planted change")
        tiles = (
            tile("Tests before", _verdict(before, rid, "full")),
            tile("Tests after", _verdict(after, rid, "full")),
            tile("Kiro reviewer", _verdict(reviewer, rid, "reviewer")),
        )
        rows.append(tile_row("<b>" + h(rabbit.promise_id) + "</b> " + h(title), h("Planted change") + " " + position, tiles))
    return "\n".join([
        '<section class="rr-section" id="rabbits" aria-labelledby="rabbits-h">',
        '<h2 id="rabbits-h">' + h("Every planted change") + "</h2>",
        tile_rows(rows, "Every planted change, every gate"),
        '<p class="rr-muted">' + h(GUARD_NOTE_1) + " <a href=\"" + link("", GUARD_NAME) + "\">" + h(GUARD_NOTE_2) + "</a> " + h(GUARD_NOTE_3) + "</p>",
        "</section>",
    ])


SPEC_MAP_NAME = "spec-map.html"
SPEC_MAP_LINK_1 = "Try the parser on a spec of your own:"
SPEC_MAP_LINK_2 = "Map your own spec"
SPEC_MAP_LINK_3 = "shows each promise beside the lines that produced it. No gate runs."
SPEC_MAP_SAMPLE = (
    "# Requirements: Greeter\n"
    "\n"
    "### Requirement 1\n"
    "\n"
    "#### Acceptance Criteria\n"
    "\n"
    "1. WHEN a visitor gives a name THE greeter SHALL answer with a greeting that holds the name.\n"
    "2. WHEN the name is empty THE greeter SHALL answer with a greeting for a friend.\n"
    "   An empty name is one that holds only spaces.\n"
    "\n"
    "### Requirement 2\n"
    "\n"
    "#### Acceptance Criteria\n"
    "\n"
    "1. IF the name is longer than 40 characters THEN THE greeter SHALL shorten it.\n"
)
SPEC_MAP_INTRO = (
    "Paste the requirements of a Kiro spec, or edit the small one below, and press Map spec. The page shows each "
    "promise the parser found beside the lines of your text that it came from, and the parser's warnings."
)
SPEC_MAP_CLAIM = "No gates have run on this spec."
SPEC_MAP_HELP = "Ctrl+Enter or Cmd+Enter maps. The text is sent only when you press Map spec. Nothing is stored."
SPEC_MAP_LIMITS = "At most 32 KiB, 1,000 lines and 2,048 bytes on a line."
SPEC_MAP_NOJS_1 = "The live map needs JavaScript. Without it you can still read the"
SPEC_MAP_NOJS_2 = "self-drill with its recorded promise map"

# The one inline script of the live spec-map page. It posts the text to the relative ``api/spec/map``
# and draws the answer with textContent only. The criterion text and the source lines come from the text
# that was captured when the request was sent, never from the editor, which the visitor may have edited
# since; a response that is not for the latest request is dropped. It holds no storage, no innerHTML,
# no eval and no URL but the one above. The limits repeat those of ``livedrill.specmap``.
SPEC_MAP_SCRIPT = r'''(function(){
"use strict";
var d=document,ENDPOINT="api/spec/map",MAX_BYTES=32768,MAX_LINES=1000,MAX_LINE_BYTES=2048,WAIT_MS=8000;
function $(i){return d.getElementById(i)}
function make(tag,cls,txt){var e=d.createElement(tag);if(cls){e.className=cls}if(txt!==undefined){e.textContent=txt}return e}
function clear(e){while(e.firstChild){e.removeChild(e.firstChild)}}
function split(s){return s.split(/\r\n|\r|\n/)}
function bytes(s){return typeof TextEncoder==="function"?new TextEncoder().encode(s).length:s.length}
d.documentElement.classList.add("rr-js");
var ed=$("rr-sm-edit"),runb=$("rr-sm-run"),state=$("rr-sm-state"),size=$("rr-sm-size"),res=$("rr-sm-result"),
list=$("rr-sm-list"),warn=$("rr-sm-warn"),src=$("rr-sm-src"),note=$("rr-sm-note"),
sent="",lines=[],rows=[],buttons=[],seq=0,busy=false;
var MESSAGE={400:"The text could not be sent as valid text.",413:"The text is too large.",
422:"The spec or its map is over a limit of this page.",429:"Too many requests. Wait a moment and try again.",
502:"The parser gave an invalid reply.",503:"The mapper is busy. Try again in a moment.",504:"The parser did not finish in time."};
function say(msg,bad){state.textContent=msg;state.classList.toggle("rr-over",!!bad)}
function measure(){
var n=split(ed.value).length,b=bytes(ed.value);
size.textContent=n+" of "+MAX_LINES+" lines, "+b+" of "+MAX_BYTES+" bytes";
size.classList.toggle("rr-over",n>MAX_LINES||b>MAX_BYTES);
if(sent!==""||res.hidden===false){note.hidden=ed.value===sent}
}
function tooBig(text){
var all=split(text),i;
if(bytes(text)>MAX_BYTES){return "The text is over 32 KiB."}
if(all.length>MAX_LINES){return "The text is over 1,000 lines."}
for(i=0;i<all.length;i++){if(bytes(all[i])>MAX_LINE_BYTES){return "Line "+(i+1)+" is over 2,048 bytes."}}
return ""}
function paint(on){
var i,mark={};
for(i=0;i<on.length;i++){mark[on[i]]=true}
for(i=0;i<rows.length;i++){rows[i].className="rr-dg "+(mark[i+1]?"rr-dg-add":"rr-dg-ctx")}
}
function range(a,b){var out=[],i;for(i=a;i<=b;i++){out.push(i)}return out}
function pick(button,on){
var i;
for(i=0;i<buttons.length;i++){buttons[i].setAttribute("aria-pressed",buttons[i]===button?"true":"false")}
paint(on);
if(on.length&&rows[on[0]-1]&&rows[on[0]-1].scrollIntoView){rows[on[0]-1].scrollIntoView({block:"nearest"})}
}
function source(){
clear(src);rows=[];
var i,r;
for(i=0;i<lines.length;i++){
r=make("span","rr-dg rr-dg-ctx");
r.appendChild(make("span","rr-dg-tag",String(i+1)));
r.appendChild(make("span","rr-dg-txt",lines[i]));
src.appendChild(r);rows.push(r)}
}
function fits(p){
return typeof p.source_line==="number"&&typeof p.end_line==="number"&&p.source_line>=1&&p.end_line>=p.source_line&&p.end_line<=lines.length}
function draw(data){
clear(list);clear(warn);buttons=[];source();
var ps=data.promises,ws=data.warnings,i,j,li,b,p,w,on;
if(!ps.length){list.appendChild(make("li","rr-muted","No criteria were recognised in this text."))}
for(i=0;i<ps.length;i++){
p=ps[i];
if(!fits(p)){throw new Error("fit")}
li=make("li","");
b=make("button","rr-btn-sm",String(p.id)+" \u00b7 "+(p.source_line===p.end_line?"line "+p.source_line:"lines "+p.source_line+"\u2013"+p.end_line));
b.type="button";b.setAttribute("aria-pressed","false");
(function(button,q){button.addEventListener("click",function(){pick(button,range(q.source_line,q.end_line))})})(b,p);
buttons.push(b);li.appendChild(b);
li.appendChild(make("pre","rr-diffprev",lines.slice(p.source_line-1,p.end_line).join("\n")));
list.appendChild(li)}
for(j=0;j<ws.length;j++){
w=ws[j];li=make("li","",String(w.message)+" ");
on=[];
for(i=0;i<w.lines.length;i++){if(typeof w.lines[i]==="number"&&w.lines[i]>=1&&w.lines[i]<=lines.length){on.push(w.lines[i])}}
if(on.length){b=make("button","rr-btn-sm","Go to line "+on[0]);b.type="button";
(function(button,set){button.addEventListener("click",function(){pick(null,set)})})(b,on);li.appendChild(b)}
warn.appendChild(li)}
if(!ws.length){warn.appendChild(make("li","rr-muted","The parser gave no warning."))}
res.hidden=false;note.hidden=ed.value===sent;
}
function failed(msg){res.hidden=true;say(msg,true)}
function run(){
if(busy){return}
var text=ed.value,big=tooBig(text),mine,ctl,timer,over=false;
if(big){failed(big);return}
if(typeof fetch!=="function"){failed("This browser cannot send the request.");return}
busy=true;runb.disabled=true;mine=++seq;say("Mapping...",false);
ctl=typeof AbortController==="function"?new AbortController():null;
timer=setTimeout(function(){over=true;if(ctl){ctl.abort()}},WAIT_MS);
fetch(ENDPOINT,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({requirements:text}),
credentials:"omit",cache:"no-store",signal:ctl?ctl.signal:undefined}).then(function(r){
return r.json().then(function(j){return {status:r.status,data:j}},function(){return {status:r.status,data:null}})})
.then(function(o){
if(mine!==seq){return}
if(o.status===200&&o.data&&o.data.ok===true&&Array.isArray(o.data.promises)&&Array.isArray(o.data.warnings)){
sent=text;lines=split(text);
try{draw(o.data);say("Mapped "+o.data.promises.length+(o.data.promises.length===1?" promise.":" promises."),false)}
catch(e){failed("The result does not fit the text that was sent.")}}
else{failed(MESSAGE.hasOwnProperty(o.status)?MESSAGE[o.status]:"The map could not be made.")}})
.catch(function(){if(mine===seq){failed(over?"The request took too long.":"The request failed.")}})
.then(function(){clearTimeout(timer);if(mine===seq){busy=false;runb.disabled=false}});
}
ed.addEventListener("input",measure);
ed.addEventListener("keydown",function(e){if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){e.preventDefault();run()}});
runb.addEventListener("click",run);
measure();
})();
'''


def _spec_map_body(next_page: tuple[str, str] | None) -> str:
    return "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Live") + DOT + h("Map your own spec") + "</p>",
        "<h1>" + h("Map your own spec") + "</h1>",
        '<p class="rr-sub">' + h(SPEC_MAP_INTRO) + "</p>",
        '<p class="rr-note-plain"><strong>' + h(SPEC_MAP_CLAIM) + "</strong></p>",
        "</header>",
        '<section class="rr-section" aria-labelledby="sm-edit-h">',
        '<h2 id="sm-edit-h">' + h("Your spec") + "</h2>",
        '<p class="rr-code-head"><span>' + h("requirements.md") + '</span><span id="rr-sm-size" class="rr-size" aria-live="off"></span></p>',
        '<textarea id="rr-sm-edit" class="rr-edit" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" '
        'aria-label="' + h("The requirements text, editable") + '" aria-describedby="rr-sm-help" rows="16">'
        + h(SPEC_MAP_SAMPLE) + "</textarea>",
        '<p id="rr-sm-help" class="rr-muted">' + h(SPEC_MAP_HELP) + " " + h(SPEC_MAP_LIMITS) + "</p>",
        '<p class="rr-ed-actions"><button type="button" id="rr-sm-run" class="rr-btn rr-btn-ship">' + h("Map spec") + "</button> "
        '<span id="rr-sm-state" class="rr-state" role="status"></span></p>',
        '<p class="rr-note-plain">' + h(SPEC_MAP_NOJS_1) + ' <a href="' + link("", LINE_NAME) + '">' + h(SPEC_MAP_NOJS_2) + "</a>.</p>",
        "</section>",
        '<section id="rr-sm-result" class="rr-section" aria-labelledby="sm-result-h" tabindex="-1" hidden>',
        '<h2 id="sm-result-h">' + h("The map") + "</h2>",
        '<p class="rr-note-plain"><strong>' + h(SPEC_MAP_CLAIM) + "</strong></p>",
        '<p id="rr-sm-note" class="rr-note" hidden>' + h("The text changed after it was mapped. The map shows the text that was sent.") + "</p>",
        "<h3>" + h("Promises") + "</h3>",
        '<ol id="rr-sm-list" class="rr-lines"></ol>',
        "<h3>" + h("Warnings") + "</h3>",
        '<ul id="rr-sm-warn" class="rr-lines"></ul>',
        "<h3>" + h("Source lines") + "</h3>",
        '<pre id="rr-sm-src" class="rr-diffprev" aria-label="' + h("The text that was sent, by line") + '"></pre>',
        "</section>",
        next_link(*next_page) if next_page else "",
    ])


def build_spec_map(next_page: tuple[str, str] | None = None) -> Page:
    """The live page ``spec-map.html``. It needs no record: the engine answers every request.

    The integration pass registers the page name for the inline script, adds its hash to the page's policy
    and wires the route ``POST /api/spec/map`` to ``livedrill.specmap.handle``."""
    return Page(name=SPEC_MAP_NAME, title=h("Map your own spec"), body=_spec_map_body(next_page),
                script=SPEC_MAP_SCRIPT, connect_self=True)


def build(exhibit: Exhibit, facts: Facts, ledger: NumberLedger, next_page: tuple[str, str] | None = None,
          spec_map: bool = False) -> Page:
    """The Line page. ``spec_map`` adds the link to ``spec-map.html``; it is off until that page is built."""
    parts = [
        _head(exhibit, facts, ledger),
        '<section class="rr-section" aria-labelledby="ba-h">',
        '<h2 id="ba-h">' + h("Before and after") + "</h2>",
        _compare(facts, ledger),
        _chart(exhibit, facts, ledger),
        "</section>",
        _tiles(exhibit, ledger),
        _compare_view(exhibit, ledger),
        '<section class="rr-section" aria-labelledby="rv-h">',
        '<h2 id="rv-h">' + h("The reviewer column") + "</h2>",
        "<p>" + h(REVIEWER_NOTE) + " " + ratio(facts.reviewer_caught, facts.promises, ledger, "reviewer caught") + " "
        + h("promises caught.") + " " + stamp(facts.rating_reviewer, tilt=True) + "</p>",
        "</section>",
        '<section class="rr-section" id="false-alarms" aria-labelledby="fa-h">',
        '<h2 id="fa-h">' + h("False alarms") + "</h2>",
        "<p>" + h(CONTROLS_NOTE_1) + " " + ledger.count(facts.controls_total, "clean controls") + " " + h(CONTROLS_NOTE_2) + "</p>",
        _controls(exhibit, facts, ledger),
        "</section>",
        '<section class="rr-section" id="diffs" aria-labelledby="diffs-h">',
        '<h2 id="diffs-h">' + h("The diffs") + "</h2>",
        gap(HARDENER_GAP),
        "<h3>" + h("Planted changes") + "</h3>",
        _drawers(exhibit, exhibit.before, "Planted change", "planted", ledger, clean=False),
        "<h3>" + h("Clean changes") + "</h3>",
        _drawers(exhibit, exhibit.controls, "Clean change", "control", ledger, clean=True),
        "</section>",
        next_link(*next_page) if next_page else "",
    ]
    if spec_map:
        at = next(i for i, part in enumerate(parts) if part.startswith('<section class="rr-section" id="rabbits"'))
        parts.insert(at + 1, '<p class="rr-muted">' + h(SPEC_MAP_LINK_1) + ' <a href="' + link("", SPEC_MAP_NAME) + '">'
                     + h(SPEC_MAP_LINK_2) + "</a> " + h(SPEC_MAP_LINK_3) + "</p>")
    body = "\n".join(parts)
    return Page(name=LINE_NAME, title=h("Line"), body=body, script=LINE_SCRIPT)
