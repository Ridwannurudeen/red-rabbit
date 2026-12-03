"""The map cell, the Evidence_Block and the legend of a map Page.

Everything here is built from the Map_View (``RowView``, ``CellView``, ``RabbitView``,
``AnswerView``). A verdict word is written as ``mapview.verdict_text`` spells it, an unknown
word is shown unchanged, and no function here decides a verdict, a rating or a count.

A record string reaches the markup through ``text.h``, ``text.pre`` and ``text.criterion`` only.
Fixed text and a fixed prefix come first, then the record string, so ``h(value)`` appears in the
page exactly as ``h`` makes it. A criterion text (the text of a row, and the clause that a rabbit
targets) is shown through ``text.criterion``, which turns its ``**strong**`` and inline code spans
into ``<strong>`` and ``<code>`` and escapes every fragment with ``h``. Ids are built from
positions, and the only attribute values are fixed.
"""

from __future__ import annotations

import json
import re
from typing import Mapping

from redrabbit.mapview import (
    BLOCKED_ELSEWHERE,
    AnswerView,
    CellView,
    MapView,
    RabbitView,
    RowView,
    verdict_text,
)
from redrabbit.report.allow import REDACTED_TOKEN, credit_word
from redrabbit.report.text import NumberLedger, criterion, h, visible_text
from redrabbit.report.tokens import CODE_LINES

ACCENT = "rr-cell--escaped"
NEUTRAL = "rr-cell--neutral"

NOT_TESTED_WORD = "NOT TESTED"
NO_RABBIT_WORD = "no rabbit"

# The one-line meaning of each Cell_Word. Fixed text, no digit. Each word of a gate answer is an
# observed result: what the gate did with the patch. None of them is a confirmed violation of the
# promise; see OBSERVED_VS_CONFIRMED_NOTE.
MEANINGS: tuple[tuple[str, str], ...] = (
    ("caught", "The gate rejected the rabbit. This is an observed result, not a confirmed violation of the clause."),
    ("escaped", "The gate passed the rabbit. This is an observed result, not a confirmed missed bug."),
    (
        verdict_text(BLOCKED_ELSEWHERE),
        "The gate blocked, but not at the changed lines of the rabbit. It is not counted as a catch.",
    ),
    ("did not run", "The gate gave no answer for the rabbit."),
    (NO_RABBIT_WORD, "No rabbit was planted for this promise."),
    (NOT_TESTED_WORD, "No rabbit was planted, and the record says why."),
)
COUNT_FORM_NOTE = "A cell with more than one answer lists each word with its count."
OBSERVED_VS_CONFIRMED_NOTE = (
    "A gate answer and a witness failure are observed results. A rabbit is a confirmed violation of its "
    "clause only with a real bug sign-off. A violation of the application, rather than of the witness, "
    "also needs a replay of the witnessed inputs through a neutral adapter."
)
EMPTY_EXCERPT = "empty"  # an excerpt that the record holds as an empty text

_SIGNOFF_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?P<id>[A-Za-z0-9][A-Za-z0-9._-]*):\s*"
    r"(?P<result>real bug|equivalent mutant|wrong clause),\s*"
    r"(?P<date>\d{4}-\d{2}-\d{2}),\s*(?P<name>\S.*)$"
)


def real_bug_signoffs(data: bytes) -> frozenset[str]:
    """Real-bug ids in a record's optional acceptance-format ``signoff_text``."""
    record = json.loads(data)
    text = record.get("signoff_text", "")
    if not isinstance(text, str):
        return frozenset()
    results: dict[str, str] = {}
    for line in text.splitlines():
        if len(line) > 4096:
            continue
        match = _SIGNOFF_RE.match(line)
        if match and match.group("name").rstrip().casefold() == "maintainer":
            results[match.group("id")] = match.group("result")
    known = {r["rabbit_id"] for r in record["rabbits"]}
    return frozenset(rid for rid, result in results.items() if result == "real bug" and rid in known)


def cell_class(cell: CellView) -> str:
    """The accent class when the Map_View ``escaped`` count is above zero, else the neutral one."""
    return ACCENT if cell.escaped > 0 else NEUTRAL


def verdict_class(cell: CellView) -> str:
    """The form of the word of a cell, read from the Map_View counts; it changes no word.

    An escape takes the accent of its cell. Otherwise: ``caught`` only is a solid outline, any
    other mix that holds a catch a plain outline, a block elsewhere a dashed one, did not run a
    dotted one, and a cell with no answer (no rabbit, NOT TESTED) no outline.
    """
    blocked = getattr(cell, "blocked_elsewhere", 0)
    if cell.escaped > 0:
        tone = ""
    elif cell.caught > 0:
        tone = "" if blocked or cell.did_not_run else " rr-verdict--caught"
    elif blocked > 0:
        tone = " rr-verdict--blocked"
    elif cell.did_not_run > 0:
        tone = " rr-verdict--idle"
    else:
        tone = " rr-verdict--quiet"
    return "rr-verdict" + tone


def _pane(excerpt: str, label: str, suffix: str = "") -> str:
    shown = h(excerpt).replace("\r\n", "\n").replace("\r", "\n")
    lines = shown.removeprefix("\n").removesuffix("\n").count("\n") + 1
    scroll = lines > CODE_LINES
    cls = "rr-pre rr-pre--scroll" if scroll else "rr-pre"
    focus = ' tabindex="0"' if scroll else ""
    redacted_label = visible_text(label)
    if suffix and credit_word(redacted_label):
        redacted_label = label.partition(",")[0] + ", " + REDACTED_TOKEN
    name = h(redacted_label) + (" , " + h(suffix) if suffix else "")
    return f'<pre class="{cls}"{focus} role="region" aria-label="' + name + '">' + shown + "</pre>"


def _answer(gate: str, a: AnswerView, context: str, suffix: str) -> str:
    seed = "none" if a.seed is None else str(a.seed)
    out = [
        '<div class="rr-answer">',
        "<p>gate: <span>" + h(gate) + "</span>; seed: " + h(seed) + "; verdict: " + h(verdict_text(a.verdict)) + "</p>",
        "<p>reason: " + h(a.reason) + "</p>",
    ]
    if a.reply_form is not None:
        out.append("<p>reply form: " + h(a.reply_form) + "</p>")
        out.append("<p>reply line: " + h(a.reply_line or "") + "</p>")
    for stream, excerpt in (("stdout", a.stdout_excerpt), ("stderr", a.stderr_excerpt)):
        if excerpt:
            out.append('<p class="rr-k">' + stream + "</p>")
            out.append(_pane(excerpt, stream + ", " + context, suffix))
        else:
            out.append('<p class="rr-k">' + stream + ": " + EMPTY_EXCERPT + "</p>")
    out.append("</div>")
    return "\n".join(out)


def evidence(rabbit: RabbitView, clause: str, gate: str, situation: str, context: str = "", suffix: str = "",
             *, real_bugs: frozenset[str] = frozenset()) -> str:
    """The Evidence_Block of one rabbit in one gate column.

    Order: the targeted clause, the claimed bug shape (and the situation when not empty), the diff,
    then each gate answer.
    """
    out = [
        '<div class="rr-evidence">',
        "<h3>" + h(rabbit.rabbit_id) + "</h3>",
        '<p class="rr-k">' + ("Clause it breaks" if rabbit.rabbit_id in real_bugs else "Clause the rabbit targets") + "</p>",
        "<blockquote>" + criterion(clause) + "</blockquote>",
        '<p class="rr-k">Planted change</p>',
        "<p>" + h(rabbit.description) + "</p>",
    ]
    if situation:
        out.append("<p>Situation: " + h(situation) + "</p>")
    context = (context + ", " if context else "") + gate + ", " + rabbit.rabbit_id
    out.append('<p class="rr-k">Diff</p>')
    out.append(_pane(rabbit.patch, "Diff, " + context, suffix))
    out.append('<p class="rr-k">Gate answers</p>')
    out.extend(_answer(gate, a, context, (suffix + ", " if suffix else "") + f"answer {i}")
               for i, a in enumerate(rabbit.answers, start=1))
    out.append("</div>")
    return "\n".join(out)


def _register_counts(r: int, c: int, cell: CellView, ledger: NumberLedger) -> None:
    """The label of a cell carries its counts; each count is a number the builder shows."""
    where = f"cell {r}-{c}"
    ledger.count(cell.caught, where + " caught")
    ledger.count(cell.escaped, where + " escaped")
    ledger.count(getattr(cell, "blocked_elsewhere", 0), where + " blocked elsewhere")
    ledger.count(cell.did_not_run, where + " did not run")


def map_cell(
    r: int,
    c: int,
    gate: str,
    row: RowView,
    cell: CellView,
    situations: Mapping[str, str],
    ledger: NumberLedger,
    *,
    real_bugs: frozenset[str] = frozenset(),
) -> str:
    """One ``<td>`` of the map: id ``cell-<r>-<c>``, the class, a leading label text node, the word.

    A cell without a rabbit and without a note holds its word as text. Any other cell is a
    ``<details>`` whose summary is the word.
    """
    _register_counts(r, c, cell, ledger)
    note = getattr(cell, "note", "")
    clause = row.text or row.criterion_id
    head = (
        f'<td id="cell-{r}-{c}" class="rr-cell {cell_class(cell)}">'
        '<span class="rr-label">' + h(gate) + "</span>\n"
    )
    verdict = verdict_class(cell)
    if not cell.rabbits and not note:
        body = f'<p class="{verdict}">' + h(cell.label) + "</p>"
    else:
        inner = [f'<details class="{verdict}"><summary id="cell-{r}-{c}-evidence"><span class="rr-pill">' + h(cell.label) + "</span></summary>",
                 '<div class="rr-drawer">',
                 '<p class="rr-k"><span>' + h(row.criterion_id) + "</span>, " + h(gate) + "</p>"]
        if note:
            inner.append("<p>reason: " + h(note) + "</p>")
        for i, rabbit in enumerate(cell.rabbits, start=1):
            suffix = f"cell {r}-{c}, rabbit {i}"
            inner.append(evidence(rabbit, clause, gate, situations.get(rabbit.rabbit_id, ""), row.criterion_id, suffix,
                                  real_bugs=real_bugs))
        inner.extend(["</div>", "</details>"])
        body = "\n".join(inner)
    return head + body + "\n</td>"


def criterion_cell(row: RowView) -> str:
    """The text cell of a row: the criterion text, and the not-tested reason when the row holds one."""
    parts = ['<td class="rr-cell"><span class="rr-label">Criterion</span>', "<p>" + criterion(row.text) + "</p>"]
    not_tested = getattr(row, "not_tested", "")
    if not_tested:
        parts.append("<p>not tested: " + h(not_tested) + "</p>")
    parts.append("</td>")
    return "\n".join(parts)


def legend(view: MapView, *, real_bugs: frozenset[str] = frozenset()) -> str:
    """One line for each Cell_Word the page uses, as ``<dt>word</dt><dd>meaning</dd>``."""
    cells = [cell for row in view.rows for cell in row.cells]
    used = {
        "caught": any(x.caught for x in cells),
        "escaped": any(x.escaped for x in cells),
        verdict_text(BLOCKED_ELSEWHERE): any(getattr(x, "blocked_elsewhere", 0) for x in cells),
        "did not run": any(x.did_not_run for x in cells),
        NO_RABBIT_WORD: any(x.label == NO_RABBIT_WORD for x in cells),
        NOT_TESTED_WORD: any(x.label == NOT_TESTED_WORD for x in cells),
    }
    escaped = {rabbit.rabbit_id for cell in cells for rabbit in cell.rabbits
               if any(a.verdict == "ESCAPED" for a in rabbit.answers)}
    lines = [
        "<dt>" + h(word) + "</dt><dd>" + h(
            "The gate passed the rabbit. The planted change got through."
            if word == "escaped" and escaped and escaped <= real_bugs else meaning
        ) + "</dd>"
        for word, meaning in MEANINGS
        if used.get(word)
    ]
    if not lines:
        return ""
    lines.append("<dt>counts</dt><dd>" + h(COUNT_FORM_NOTE) + "</dd>")
    lines.append("<dt>observed or confirmed</dt><dd>" + h(OBSERVED_VS_CONFIRMED_NOTE) + "</dd>")
    return '<div class="rr-legend">\n<dl>\n' + "\n".join(lines) + "\n</dl>\n</div>"
