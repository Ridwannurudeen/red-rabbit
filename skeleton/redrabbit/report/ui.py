"""Small pieces of markup shared by the pages of the site (Requirement 24): stamps, code cards,
times, pins, strips, KPI cards, method boxes and chart rows.

Every record string reaches markup through ``text.h`` (the Redaction first, then the escaping).
Every number goes through the Number_Ledger. No record text is put into an attribute: the classes,
ids and hrefs that these helpers write are fixed strings of the builder or numbers.
"""

from __future__ import annotations

from typing import Iterable, Sequence

from redrabbit.report.rounds import Card
from redrabbit.report.shell import HOW_NAME, link
from redrabbit.report.text import NumberLedger, h

BAD = frozenset({"ESCAPED", "BLIND IN PLACES", "ASLEEP", "LET THROUGH"})
GOOD = frozenset({"AWAKE", "CAUGHT", "HELD"})
WAIT = frozenset({"DID_NOT_RUN", "DID NOT RUN", "OPEN"})
CLEAN = frozenset({"ALLOWED"})
GLYPH = {"bad": "!", "good": "\u2713", "wait": "?", "clean": "\u25cb", "plain": ""}
# Fixed glyphs of the builder. The Redaction admits only printable ASCII and four symbols, so these
# are written as markup of the builder, never through ``text.h``; the scan admits them because they
# are characters of the builder's own strings.
DOT = " \u00b7 "
DASH = "\u2013"
DOWN = " \u2193"
EMPTY_SET = "\u2205"
SECONDS = "s"
# The longest time a page shows. Its seven digits stay well below the run of digits that the
# Redaction hides, so a shown time is never "<redacted>.0 s".
MAX_SECONDS = 1_000_000


def tone(word: str, *, clean: bool = False) -> str:
    """The tone of a verdict or rating word: ``bad``, ``good``, ``wait``, ``clean`` or ``plain``.

    ``clean`` says the word answers a clean change: ESCAPED is then the right answer (``clean``) and
    CAUGHT is a false alarm (``bad``)."""
    if clean:
        if word == "ESCAPED":
            return "clean"
        if word == "CAUGHT":
            return "bad"
    if word in BAD:
        return "bad"
    if word in GOOD:
        return "good"
    if word in WAIT:
        return "wait"
    if word in CLEAN:
        return "clean"
    return "plain"


def stamp(word: str, *, neutral: bool = False, clean: bool = False, tilt: bool = False) -> str:
    """A rectangular stamp of ``word``: ink, tint, border style and glyph of its tone.

    ``clean`` marks the answer to a clean change (Requirement 24.3); ``neutral`` keeps the ink colour."""
    kind = "plain" if neutral else tone(word, clean=clean)
    classes = "rr-stamp" + ("" if kind == "plain" else f" rr-stamp-{kind}") + (" rr-tilt" if tilt else "")
    glyph = GLYPH[kind]
    mark = '<span aria-hidden="true">' + glyph + "</span> " if glyph else ""
    return f'<span class="{classes}">' + mark + h(word) + "</span>"


def ratio(top: int, bottom: int, ledger: NumberLedger, source: str) -> str:
    """``top/bottom`` with both numbers written through the ledger."""
    return ledger.count(top, source + ", numerator") + "/" + ledger.count(bottom, source + ", denominator")


def percent(hits: int, lines: int, ledger: NumberLedger, source: str) -> str:
    """``99.3%`` from two counts that the ledger holds."""
    ledger.count(hits, source + ", numerator")
    ledger.count(lines, source + ", denominator")
    return h(f"{100 * hits / lines:.1f}%")


def seconds(value: float, ledger: NumberLedger, source: str) -> str:
    """A time of a record in seconds with one decimal: the tenths are the ledgered count.

    Raises ``ValueError`` for a time above ``MAX_SECONDS``: its digits would overflow or be redacted."""
    if not float(value) <= MAX_SECONDS:
        raise ValueError(f"{source}: a time of more than {MAX_SECONDS} seconds is too large to show")
    tenths = int(round(float(value) * 10))
    ledger.count(tenths, source + ", tenths of a second")
    return h(f"{tenths // 10}.{tenths % 10}")


def time_range(values: Iterable[float], ledger: NumberLedger, source: str) -> str:
    """``0.8–2.2 s``: the shortest and the longest time of a gate, as the record holds them."""
    found = sorted(float(v) for v in values)
    if not found:
        return h("no time recorded")
    low, high = seconds(found[0], ledger, source + ", shortest"), seconds(found[-1], ledger, source + ", longest")
    return (low if low == high else low + DASH + high) + " " + h(SECONDS)


def _cl(kind: str, number: str, mark: str, text: str) -> str:
    return (
        f'<span class="rr-cl{kind}"><span class="rr-ln">' + number + '</span> <span class="rr-tag">'
        + h(mark) + '</span> <span class="rr-tx">' + h(text) + "</span></span>"
    )


def _code(head: str, rows: Sequence[str], label: str) -> str:
    return (
        '<div class="rr-code" role="group" aria-label="' + h(label) + '">'
        + '<p class="rr-code-head">' + head + "</p>"
        + '<code class="rr-lines-code" tabindex="0">' + "\n".join(rows) + "</code></div>"
    )


def code_card(card: Card, ledger: NumberLedger, label: str = "The candidate change") -> str:
    """A dark code card of ``card``: a header with the path and the count of lines, then each line
    with its number, its mark and its text (Requirement 24.14)."""
    rows = []
    for line in card.lines:
        kind = {"+": " rr-cl-add", "-": " rr-cl-del"}.get(line.tag, "")
        number = "" if line.number is None else ledger.count(line.number, "line number of a code card")
        rows.append(_cl(kind, number, line.tag if line.tag != " " else "", line.text))
    count = ledger.count(len(card.lines), "lines of a code card")
    head = '<span class="rr-code-path">' + h(card.path) + '</span> <span class="rr-code-n">' + count + " " + h("lines") + "</span>"
    return _code(head, rows, label)


def backdrop(card: Card, ledger: NumberLedger) -> str:
    """The decorative hero visual (Requirement 26.2, 26.3): the lines of ``card`` again, hidden from
    assistive technology, not focusable, and carrying no fact that the Play card does not."""
    rows = []
    for line in card.lines:
        kind = {"+": " rr-cl-add", "-": " rr-cl-del"}.get(line.tag, "")
        number = "" if line.number is None else ledger.count(line.number, "line number of a code card")
        rows.append(_cl(kind, number, line.tag if line.tag != " " else "", line.text))
    return '<div class="rr-vis" aria-hidden="true"><div class="rr-vis-code">' + "\n".join(rows) + "</div></div>"


def _hunk_start(line: str) -> int | None:
    """The first new-side line number of a ``@@ -a,b +c,d @@`` line, or None."""
    if not line.startswith("@@"):
        return None
    plus = line.find(" +")
    if plus < 0:
        return None
    digits = ""
    for ch in line[plus + 2:]:
        if not ch.isdigit():
            break
        digits += ch
    return int(digits) if digits and digits.isascii() else None


def patch_card(patch: str, ledger: NumberLedger, label: str = "The diff of the record") -> str:
    """A whole patch of a record as a dark code card. Each line goes through ``text.h`` on its own."""
    rows = []
    number: int | None = None
    lines = patch.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for raw in lines:
        line = raw[:-1] if raw.endswith("\r") else raw
        start = _hunk_start(line)
        if line.startswith("diff ") or line.startswith("index "):
            number = None
            rows.append(_cl(" rr-cl-meta", "", "", line))
        elif number is None and start is None:
            rows.append(_cl(" rr-cl-meta", "", "", line))
        elif start is not None:
            number = start
            rows.append(_cl(" rr-cl-hunk", "", "", line))
        elif line.startswith("-"):
            rows.append(_cl(" rr-cl-del", "", "-", line[1:]))
        elif line.startswith("+"):
            rows.append(_cl(" rr-cl-add", ledger.count(number, "line number of a diff"), "+", line[1:]))
            number += 1
        else:
            rows.append(_cl("", ledger.count(number, "line number of a diff"), "", line[1:] if line.startswith(" ") else line))
            number += 1
    count = ledger.count(len(rows), "lines of a diff")
    head = '<span class="rr-code-path">' + h("Diff, as the record holds it") + '</span> <span class="rr-code-n">' + count + " " + h("lines") + "</span>"
    return _code(head, rows, label)


def pin(label: str, digest: str, fragment: str | None = None) -> str:
    """A record or commit pin chip (Requirement 24.15): the role and a digest that the build tracks.

    With ``fragment``, the chip links to that row of the how page."""
    inner = '<span class="rr-pin-role">' + h(label) + '</span> <code class="rr-hash">' + h(digest) + "</code>"
    if fragment is None:
        return '<span class="rr-pin">' + inner + "</span>"
    return '<a class="rr-pin" href="' + link("", HOW_NAME, fragment) + '">' + inner + "</a>"


def meta_strip(cells: Sequence[tuple[str, str]], label: str) -> str:
    """The metadata strip of a dossier: (label, value) cells; the label is fixed, the value is markup."""
    items = "".join('<div><dt>' + h(name) + "</dt><dd>" + value + "</dd></div>" for name, value in cells)
    return '<dl class="rr-meta-strip" aria-label="' + h(label) + '">' + items + "</dl>"


def kpi(eyebrow: str, figure: str, foot: str = "", *, tone_class: str = "") -> str:
    """One KPI cell: an eyebrow, a figure and a foot line (all markup)."""
    extra = f" rr-kpi-{tone_class}" if tone_class else ""
    return (
        f'<div class="rr-kpi{extra}"><p class="rr-eyebrow">' + eyebrow + '</p><p class="rr-figure">' + figure + "</p>"
        + ('<p class="rr-kpi-foot">' + foot + "</p>" if foot else "") + "</div>"
    )


def kpis(cells: Sequence[str], label: str) -> str:
    return '<div class="rr-kpis" role="group" aria-label="' + h(label) + '">' + "".join(cells) + "</div>"


def method_box(heading: str, rules: Sequence[tuple[str, str]], fragment: str | None = None) -> str:
    """The method beside the numbers: a heading and (term, definition) rules, both markup."""
    ident = f' id="{fragment}"' if fragment else ""
    items = "".join("<dt>" + term + "</dt><dd>" + text + "</dd>" for term, text in rules)
    return (
        f'<aside class="rr-method"{ident} aria-label="' + h("Method") + '"><p class="rr-eyebrow">' + h("Method") + "</p>"
        + "<h3>" + heading + '</h3><dl class="rr-rules">' + items + "</dl></aside>"
    )


FILLS = {"caught": "CAUGHT", "escaped": "ESCAPED", "notrun": "DID NOT RUN", "control": "ALLOWED", "baseline": ""}


def legend(items: Sequence[tuple[str, str]]) -> str:
    """A chart legend: (fill name, fixed label) pairs, drawn with the same fills as the bars."""
    return '<ul class="rr-legend">' + "".join(
        f'<li><span class="rr-swatch rr-viz-{fill}" aria-hidden="true"></span>' + h(text) + "</li>" for fill, text in items
    ) + "</ul>"


def chart_row(label: str, segments: Sequence[tuple[str, str]], numbers: str, sub: str = "") -> str:
    """One row of a chart: a label, a track of (fill name, width class) segments, and the numbers as text.

    ``label``, ``numbers`` and ``sub`` are markup; the classes are fixed names of the builder."""
    spans = "".join(f'<span class="rr-seg rr-viz-{fill} rr-{width}"></span>' for fill, width in segments)
    return (
        '<li class="rr-chart-row"><span class="rr-chart-label">' + label + (
            ' <span class="rr-chart-sub">' + sub + "</span>" if sub else "") + "</span> "
        + '<span class="rr-track" aria-hidden="true">' + spans + "</span> "
        + '<span class="rr-chart-num">' + numbers + "</span></li>"
    )


def chart(heading: str, rows: Sequence[str], legend_items: Sequence[tuple[str, str]], method: str) -> str:
    """A chart deck: a heading, a legend, the rows and the grading rule beside the numbers."""
    return (
        '<figure class="rr-chart"><figcaption><h3>' + heading + "</h3></figcaption>" + legend(legend_items)
        + '<ul class="rr-chart-rows">' + "".join(rows) + "</ul>"
        + '<p class="rr-chart-method">' + method + "</p></figure>"
    )


def cell(label: str, value: str, *, cls: str = "", header: bool = False) -> str:
    """A table cell that carries its own label for the stacked layout at 600 px and below."""
    tag = "th" if header else "td"
    scope = ' scope="row"' if header else ""
    klass = f' class="{cls}"' if cls else ""
    return f"<{tag}{scope}{klass}>" + '<span class="rr-label">' + h(label) + " </span>" + value + f"</{tag}>"


def table(columns: Sequence[str], rows: Sequence[str], label: str, *, cls: str = "") -> str:
    """A ``.rr-table`` with fixed column heads (already plain words) and the given row markup."""
    head = "".join('<th scope="col">' + h(c) + "</th>" for c in columns)
    extra = " " + cls if cls else ""
    return (
        f'<table class="rr-table{extra}" aria-label="' + h(label) + '"><thead><tr>' + head + "</tr></thead><tbody>\n"
        + "\n".join(rows) + "\n</tbody></table>"
    )


def width(top: int, bottom: int) -> int:
    """A whole percent of ``top`` over ``bottom`` for a width class (0 to 100)."""
    if bottom <= 0:
        return 0
    return max(0, min(100, int(round(100 * top / bottom))))


def gap(text: str) -> str:
    """A plain gap: a fixed sentence that names what the exhibit does not hold (Requirement 24.16)."""
    return '<p class="rr-gap"><span class="rr-gap-mark" aria-hidden="true">' + EMPTY_SET + "</span> " + h(text) + "</p>"


def next_link(page: str, text: str) -> str:
    return '<p class="rr-next-dossier"><a href="' + link("", page) + '">' + h(text) + "</a></p>"


TILE_KINDS = {"CAUGHT": ("caught", "\u2713"), "ESCAPED": ("escaped", "!"), "DID_NOT_RUN": ("dnr", "?"), "DID NOT RUN": ("dnr", "?")}


def tile(gate: str, word: str) -> str:
    """A verdict tile (Requirement 25.8): the gate, a glyph and the state as a word, never colour alone.

    Every tile has one size; only the fill and the outline change with the state."""
    kind, glyph = TILE_KINDS.get(word, ("other", ""))
    shown = "DID NOT RUN" if word == "DID_NOT_RUN" else word
    mark = '<span class="rr-tile-mark" aria-hidden="true">' + glyph + "</span> " if glyph else ""
    return (
        f'<li class="rr-tile rr-tile-{kind}"><span class="rr-tile-gate">' + h(gate) + '</span><span class="rr-tile-word">'
        + mark + h(shown) + "</span></li>"
    )


def tile_row(promise: str, detail: str, tiles: Sequence[str]) -> str:
    """One planted change as a row: the promise (markup), a detail line (markup) and its verdict tiles."""
    return (
        '<li class="rr-rabbit"><div class="rr-rabbit-t"><p class="rr-rabbit-p">' + promise + "</p>"
        + ('<p class="rr-rabbit-d">' + detail + "</p>" if detail else "") + "</div>"
        + '<ul class="rr-tiles">' + "".join(tiles) + "</ul></li>"
    )


def tile_rows(rows: Sequence[str], label: str) -> str:
    return '<ul class="rr-rabbits" aria-label="' + h(label) + '">' + "\n".join(rows) + "</ul>"


def number_block(label: str, big: str, big_note: str, fracs: Sequence[tuple[str, str, str, str]],
                 stats: Sequence[tuple[str, str, str]]) -> str:
    """The headline-number block (Requirement 25.6).

    ``fracs`` are (tone, figure, label, stamp) with markup values and tone ``good`` or ``bad``; ``stats`` are
    (tone, figure, label). A ``bad`` figure and a ``good`` figure have the same size."""
    fr = "".join(
        f'<li class="rr-frac rr-frac-{tone}"><span class="rr-frac-n">' + fig + '</span> <span class="rr-frac-l">' + text
        + "</span> " + mark + "</li>" for tone, fig, text, mark in fracs
    )
    st = "".join(
        f'<div class="rr-stat rr-stat-{tone}"><dt class="rr-stat-l">' + text + '</dt><dd class="rr-stat-n">' + fig + "</dd></div>"
        for tone, fig, text in stats
    )
    return (
        '<div class="rr-numbers"><p class="rr-eyebrow">' + label + '</p><p class="rr-big">' + big + "</p>"
        + '<p class="rr-big-note">' + big_note + '</p><ul class="rr-fracs">' + fr + "</ul>"
        + '<dl class="rr-stats">' + st + "</dl></div>"
    )
