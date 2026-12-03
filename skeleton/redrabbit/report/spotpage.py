"""The "spot the rabbit" Page: two code blocks per round and an answer behind a ``<details>``.

Each round shows the file as it reads, in option A and option B, and one of them is the rabbit.
The answer, the diff, the claim, the criterion and the verdict of each gate sit in a closed
``<details class="rr-reveal">``. Rendered, the reveal hides them. The static markup holds them,
so a reader who views the source can find the answer; the page claims no more than that
(design D21). The round ids, the option ids, the option order of the markup, the file label and
the summary text are the same whichever option is the rabbit.

The page is complete without a script. ``SPOT_SCRIPT`` adds a start button and a ten-second
count to each reveal for a reader whose browser runs scripts, and opens the reveal at the end.
The renderer writes ``<script>``, ``SPOT_SCRIPT`` and ``</script>`` by concatenation, so the CSP
hash that ``script_hash`` returns covers exactly the bytes between the tags.
"""

from __future__ import annotations

from redrabbit.mapview import CellView, RabbitView, RowView, verdict_text
from redrabbit.report.plan import DrillSource, SpotInput
from redrabbit.report.redact import redact
from redrabbit.report.shell import SPOT_NAME, Page, link, script_source
from redrabbit.report.spot import Round
from redrabbit.report.text import NumberLedger, criterion, h, pre

# One inline script. It reads no storage, makes no request and builds no markup from text. The
# constant ten is the length of the count, in seconds.
SPOT_SCRIPT = (
    'for(const d of document.querySelectorAll(".rr-reveal")){'
    'const b=document.createElement("button"),o=document.createElement("output");'
    'b.type="button";b.textContent="Start ten seconds";'
    'b.addEventListener("click",()=>{b.disabled=true;let n=10;o.textContent=n;'
    "const t=setInterval(()=>{n--;o.textContent=n;if(n<1){clearInterval(t);d.open=true}},1000)});"
    'd.parentElement.querySelector(".rr-options").before(b,o)}'
)

LEDE = (
    "You are the gate. One block holds a planted change. The other is unchanged code "
    "from the same file. Take ten seconds. Find the planted change."
)
HOW_IT_READS = (
    "Option A and option B show the file as it reads. The diff is shown on the reveal."
)
NO_SCRIPT = "The page works without a script: open the answer by hand."
QUESTION = "Which one is the rabbit?"
REVEAL_SUMMARY = "Show the answer"
NOT_IN_SPEC = "(not in spec)"
NO_ANSWER = "no answer recorded"


def script_hash() -> str:
    """``sha256-<base64>`` of the exact UTF-8 bytes of ``SPOT_SCRIPT`` (the CSP source, unquoted)."""
    return script_source(SPOT_SCRIPT).strip("'")


def _located(view_rows: tuple[RowView, ...], rabbit_id: str) -> tuple[RowView, RabbitView] | None:
    for row in view_rows:
        for cell in row.cells:
            for rabbit in cell.rabbits:
                if rabbit.rabbit_id == rabbit_id:
                    return row, rabbit
    return None


def _gate_words(columns: tuple[str, ...], row: RowView, rabbit_id: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for gate, cell in zip(columns, row.cells):
        cell_view: CellView = cell
        words = [
            verdict_text(a.verdict)
            for rabbit in cell_view.rabbits
            if rabbit.rabbit_id == rabbit_id
            for a in rabbit.answers
        ]
        out.append((gate, ", ".join(words) if words else NO_ANSWER))
    return out


def _block(lines: tuple[str, ...], ledger: NumberLedger) -> str:
    """The lines of one option, each numbered by its position in the block."""
    redacted = redact("\n".join(lines)).split("\n")
    numbered = [
        '<span class="rr-source-line"><span class="rr-ln">'
        + ledger.count(i, "line number in a block").rjust(len(str(len(redacted))))
        + '</span> <span class="rr-source-text">' + h(line) + "</span></span>"
        for i, line in enumerate(redacted, start=1)
    ]
    return '<pre class="rr-pre">' + "\n".join(numbered) + "</pre>"


def _reveal(rnd: Round, source: DrillSource, ledger: NumberLedger) -> str:
    record_rabbit = next((r for r in source.record.rabbits if r.rabbit_id == rnd.rabbit_id), None)
    found = _located(source.view.rows, rnd.rabbit_id)
    if found is not None:
        row, rabbit = found
        clause_id, clause_text = row.criterion_id, row.text or row.criterion_id
        claim, patch = rabbit.description, rabbit.patch
        gates = _gate_words(source.view.columns, row, rnd.rabbit_id)
    else:  # a rabbit that the Map_View does not hold: the record's own words
        clause_id = getattr(record_rabbit, "promise_id", NOT_IN_SPEC)
        row = next((row for row in source.view.rows if row.criterion_id == clause_id), None)
        clause_text = (row.text or row.criterion_id) if row is not None else NOT_IN_SPEC
        claim = getattr(record_rabbit, "claim", "")
        patch = getattr(record_rabbit, "patch", "")
        gates = [(gate, NO_ANSWER) for gate in source.view.columns]
    answer = "Option A" if rnd.rabbit_is_a else "Option B"
    out = [
        '<details class="rr-reveal">',
        "<summary>" + h(REVEAL_SUMMARY) + "</summary>",
        "<p>The rabbit is " + h(answer) + ".</p>",
        '<p class="rr-k">Planted change</p>',
        "<p>" + h(rnd.rabbit_id) + "</p>",
        '<p class="rr-k">Verdict by gate</p>',
    ]
    if gates:
        out.extend([
            "<ul>",
            *((('<li class="rr-cell--escaped">' if "ESCAPED" in words.split(", ") else "<li>")
               + "<span>" + h(gate) + "</span>: <span>" + h(words) + "</span></li>") for gate, words in gates),
            "</ul>",
        ])
    else:
        out.append("<p>no gate answered</p>")
    out.extend([
        '<p class="rr-k">What the planted change targets</p>',
        "<p>" + h(claim) + "</p>",
        '<p class="rr-k">Clause the rabbit targets, ' + h(clause_id) + "</p>",
        "<blockquote>" + criterion(clause_text) + "</blockquote>",
        '<p class="rr-k">Diff</p>',
        pre(patch),
    ])
    out.append("</details>")
    return "\n".join(out)


def _round(k: int, rnd: Round, source: DrillSource, ledger: NumberLedger) -> str:
    first, second = (rnd.rabbit_lines, rnd.decoy_lines) if rnd.rabbit_is_a else (rnd.decoy_lines, rnd.rabbit_lines)
    return "\n".join(
        [
            f'<section id="round-{k}">',
            "<h2>Round " + ledger.count(k, "position of a round") + "</h2>",
            "<p>File: <code>" + h(rnd.path) + "</code></p>",
            "<p>" + h(QUESTION) + "</p>",
            '<div class="rr-options">',
            f'<div id="round-{k}-option-a">',
            "<h3>Option A</h3>",
            _block(first, ledger),
            "</div>",
            f'<div id="round-{k}-option-b">',
            "<h3>Option B</h3>",
            _block(second, ledger),
            "</div>",
            "</div>",
            '<p class="rr-question">Would your tests notice?</p>',
            _reveal(rnd, source, ledger),
            "</section>",
        ]
    )


def build(spot: SpotInput, source: DrillSource, ledger: NumberLedger, *, base_url: str = "") -> Page:
    """The Page ``spot.html``. ``source`` is the DrillSource that ``spot.drill_n`` names."""
    out = [
        "<h1>Spot the rabbit</h1>",
        '<p class="rr-lede">' + h(LEDE) + "</p>",
        '<details class="rr-instructions"><summary>How to play</summary>',
        "<p>" + h(HOW_IT_READS) + "</p>",
        "<p>" + h(NO_SCRIPT) + "</p>",
        '</details>',
    ]
    out.extend(_round(k, rnd, source, ledger) for k, rnd in enumerate(spot.rounds, start=1))
    if len(spot.rounds) < len(source.record.rabbits):
        out.extend([
            '<p class="rr-provenance">This page has ' + ledger.count(len(spot.rounds), "playable spot rounds")
            + (' playable round from ' if len(spot.rounds) == 1 else ' playable rounds from ')
            + ledger.count(len(source.record.rabbits), "rabbits of the spot record")
            + ' planted changes. The other changes have no eligible pair of code excerpts.</p>',
        ])
    out.append('<p class="rr-go"><a href="' + link(base_url, f"map-{source.n}.html") + '">Read the promise map</a></p>')
    return Page(name=SPOT_NAME, title=h("Spot the rabbit"), body="\n".join(out), script=SPOT_SCRIPT)
