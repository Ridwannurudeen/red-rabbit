"""Small pieces of markup shared by the pages of a v2 site: stamps, code cards, ratios.

Every record string reaches markup through ``text.h`` (the Redaction first, then the escaping).
Every number goes through the Number_Ledger.
"""

from __future__ import annotations

from redrabbit.report.rounds import Card
from redrabbit.report.text import NumberLedger, h

BAD = frozenset({"ESCAPED", "BLIND IN PLACES", "LET THROUGH"})
GOOD = frozenset({"AWAKE", "CAUGHT", "HELD"})
WAIT = frozenset({"DID_NOT_RUN", "DID NOT RUN", "OPEN"})
GLYPH = {"bad": "!", "good": "\u2713", "wait": "?", "plain": ""}


def tone(word: str) -> str:
    """The class of a verdict or rating word: ``bad`` (red), ``good`` (green), ``wait`` (amber) or ``plain``."""
    if word in BAD:
        return "bad"
    if word in GOOD:
        return "good"
    if word in WAIT:
        return "wait"
    return "plain"


def stamp(word: str, *, neutral: bool = False, tilt: bool = False) -> str:
    """A rectangular stamp of ``word``. ``neutral`` keeps the ink colour (a clean change that ESCAPED is the good answer)."""
    kind = "plain" if neutral else tone(word)
    classes = "rr-stamp" + ("" if kind == "plain" else f" rr-stamp-{kind}") + (" rr-tilt" if tilt else "")
    glyph = GLYPH[kind]
    mark = '<span aria-hidden="true">' + h(glyph) + "</span> " if glyph else ""
    return f'<span class="{classes}">' + mark + h(word) + "</span>"


def ratio(top: int, bottom: int, ledger: NumberLedger, source: str) -> str:
    """``top/bottom`` with both numbers written through the ledger."""
    return ledger.count(top, source + ", numerator") + "/" + ledger.count(bottom, source + ", denominator")


def percent(hits: int, lines: int, ledger: NumberLedger, source: str) -> str:
    """``99.3%`` from two counts that the ledger holds."""
    ledger.count(hits, source + ", numerator")
    ledger.count(lines, source + ", denominator")
    return h(f"{100 * hits / lines:.1f}%")


def code_card(card: Card, ledger: NumberLedger) -> str:
    """A dark code card of the lines of ``card``: the line number, the mark, the text."""
    rows = []
    for line in card.lines:
        kind = {"+": " rr-cl-add", "-": " rr-cl-del"}.get(line.tag, "")
        number = "" if line.number is None else ledger.count(line.number, "line number of a code card")
        mark = line.tag if line.tag != " " else ""
        rows.append(
            f'<span class="rr-cl{kind}"><span class="rr-ln">' + number + '</span> <span class="rr-tag">'
            + h(mark) + '</span> <span class="rr-tx">' + h(line.text) + "</span></span>"
        )
    return '<div class="rr-code" role="group" aria-label="The candidate change"><code>' + "\n".join(rows) + "</code></div>"
