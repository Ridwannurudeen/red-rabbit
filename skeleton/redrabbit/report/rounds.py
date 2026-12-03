"""The four rounds of the Play page: pure, given the records and a blob reader.

Three recorded rabbits of the self-drill before record (two that both test gates let ESCAPE, one
that both CAUGHT) and one clean control. The choice and the order are a function of ``SEED`` and
the ids only: ``sha256(f"{SEED}:{id}")`` for the choice, ``sha256(f"order:{SEED}:{id}")`` for the
order. Nothing here uses ``random``, a clock or a file.

A code card is the first changed hunk of the patch, at most ``CARD_LINES`` lines, as the record
holds it. ``verify_card`` compares the old side of the hunk with the blob of the file, so a diff
that does not apply to the committed code stops the build (Requirement 23.11).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Callable, Sequence

from redrabbit.inputs import InputError
from redrabbit.records import CodeRabbit
from redrabbit.report.controls import ControlRound
from redrabbit.report.gitblob import plain_relative_path
from redrabbit.report.plan import DrillSource
from redrabbit.report.spot import Hunk, parse_patch

SEED = 7
CARD_LINES = 7
BUG_ESCAPED = 2
BUG_CAUGHT = 1
CLEAN = 1
TEST_GATES = ("examples", "full")
REVIEWER_GATE = "reviewer"
BUG = "bug"
CLEAN_KIND = "clean"


@dataclass(frozen=True)
class CardLine:
    tag: str  # " ", "+" or "-"
    number: int | None  # the line number after the change, None for a removed line
    text: str


@dataclass(frozen=True)
class Card:
    path: str
    lines: tuple[CardLine, ...]


@dataclass(frozen=True)
class Round2:
    rabbit_id: str
    kind: str  # BUG or CLEAN_KIND
    promise_id: str
    promise_text: str
    claim: str
    card: Card
    tests: tuple[tuple[str, str], ...]  # (gate, verdict) from the before record; empty for a control
    reviewer: str  # the verdict word of the reviewer record of this id
    reviewer_text: str  # the reviewer's reason in the record's words


def _key(label: str, seed: int, rabbit_id: str) -> str:
    return hashlib.sha256(f"{label}{seed}:{rabbit_id}".encode("utf-8")).hexdigest()


def _hunk_lines(hunk: Hunk) -> list[CardLine]:
    out: list[CardLine] = []
    number = hunk.new_start
    for tag, text in hunk.lines:
        if tag == "-":
            out.append(CardLine(tag, None, text))
        else:
            out.append(CardLine(tag, number, text))
            number += 1
    return out


def _window(lines: list[CardLine], size: int) -> list[CardLine]:
    """At most ``size`` lines that hold the changed lines when they fit, else start at the first one."""
    if len(lines) <= size:
        return lines
    changed = [i for i, line in enumerate(lines) if line.tag != " "]
    first, last = changed[0], changed[-1]
    span = last - first + 1
    start = max(0, first - 1) if span >= size else first - (size - span) // 2
    start = max(0, min(start, len(lines) - size))
    return lines[start:start + size]


def first_hunk(patch: str) -> tuple[str, str, Hunk] | None:
    """(new path, old path, hunk) of the first hunk with a changed line, or None."""
    try:
        files = parse_patch(patch)
    except ValueError:
        return None
    for file in files:
        if not plain_relative_path(file.path) or not plain_relative_path(file.old_path):
            continue
        for hunk in file.hunks:
            if any(tag != " " for tag, _ in hunk.lines):
                return file.path, file.old_path, hunk
    return None


def card_of(patch: str, size: int = CARD_LINES) -> Card | None:
    """The code card of ``patch``, or None when no hunk of it can be shown."""
    found = first_hunk(patch)
    if found is None:
        return None
    path, _old, hunk = found
    return Card(path, tuple(_window(_hunk_lines(hunk), size)))


def verify_card(patch: str, read_blob: Callable[[str], str | None]) -> str | None:
    """None when the old side of the first hunk equals the committed file, else the reason."""
    found = first_hunk(patch)
    if found is None:
        return "no hunk that can be shown"
    _path, old_path, hunk = found
    blob = read_blob(old_path)
    if blob is None:
        return "the file is not readable at the commit"
    committed = [line[:-1] if line.endswith("\r") else line for line in blob.split("\n")]
    old = [text for tag, text in hunk.lines if tag in (" ", "-")]
    start = hunk.old_start - 1
    if committed[start:start + len(old)] != old:
        return "the old side of the hunk is not the committed code"
    return None


def promise_parts(text: str) -> tuple[str, str]:
    """(title, clause) of a criterion text: ``1. **[AC-2] Title``, then the clause lines."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return "", ""
    first = lines[0]
    head = first.lstrip("0123456789")
    if head.startswith(". ") and len(head) < len(first):
        first = head[2:]
    if first.startswith("**") and first.count("**") >= 2:
        title = first[2:first.index("**", 2)]
        rest = first[first.index("**", 2) + 2:].strip()
        if title.startswith("[") and "]" in title:
            title = title[title.index("]") + 1:].strip()
        clause = " ".join([part for part in [rest, *lines[1:]] if part])
        return title, clause
    return "", " ".join([first, *lines[1:]])


def lead_clause(clause: str) -> str:
    """The first clause of a promise: up to the first ``; AND`` or the first full stop and space."""
    cut = len(clause)
    found = clause.find("; AND ")
    if found >= 0:
        cut = found
    position = 0
    while True:
        found = clause.find(". ", position)
        if found < 0 or found >= cut:
            break
        word = clause[:found].rsplit(" ", 1)[-1].lstrip("(").lower()
        if word not in ABBREVIATIONS:
            cut = found + 1
            break
        position = found + 2
    return clause[:cut].strip()


ABBREVIATIONS = frozenset({"e.g", "i.e", "etc", "cf", "vs"})  # a full stop that ends no sentence


def _verdicts(source: DrillSource, rabbit_id: str, gates: Sequence[str]) -> tuple[tuple[str, str], ...]:
    out = []
    for gate in gates:
        answer = source.record.answers.get((rabbit_id, gate, 0))
        if answer is not None:
            out.append((gate, answer.verdict))
    return tuple(out)


def _promise_text(source: DrillSource, promise_id: str) -> str:
    return next((c.text for c in source.record.criteria if c.id == promise_id), promise_id)


def pick_rounds(
    before: DrillSource,
    reviewer: DrillSource,
    controls: DrillSource,
    control_rounds: Sequence[ControlRound],
    read_blob: Callable[[str], str | None] | None = None,
    seed: int = SEED,
    shows: Callable[[str], bool] | None = None,
) -> tuple[Round2, ...]:
    """The four rounds, in play order. Raises ``InputError`` when the records cannot give them.

    ``shows(text)`` is True when the Redaction leaves ``text`` as it is. When it is given, a
    candidate whose code card would show a redaction mark is not eligible: the mark would sit on
    the changed line and give the answer away (Requirement 23.8)."""

    def eligible(patch: str) -> bool:
        if shows is None:
            return True
        card = card_of(patch)
        return card is not None and shows("\n".join(line.text for line in card.lines))

    code = [r for r in before.record.rabbits if isinstance(r, CodeRabbit) and eligible(r.patch)]

    def both(rabbit_id: str, word: str) -> bool:
        words = [v for _, v in _verdicts(before, rabbit_id, TEST_GATES)]
        return len(words) == len(TEST_GATES) and all(w == word for w in words)

    escaped = sorted((r for r in code if both(r.rabbit_id, "ESCAPED")), key=lambda r: _key("pick:", seed, r.rabbit_id))
    caught = sorted((r for r in code if both(r.rabbit_id, "CAUGHT")), key=lambda r: _key("pick:", seed, r.rabbit_id))
    answered = [c for c in control_rounds
                if eligible(c.patch)
                and controls.record.answers.get((c.rabbit_id, REVIEWER_GATE, 0)) is not None
                and controls.record.answers[(c.rabbit_id, REVIEWER_GATE, 0)].verdict == "ESCAPED"]
    clean = sorted(answered, key=lambda c: _key("pick:", seed, c.rabbit_id))
    if len(escaped) < BUG_ESCAPED or len(caught) < BUG_CAUGHT or len(clean) < CLEAN:
        raise InputError("--site-v2: the records do not hold two escaped and one caught planted change and one answered control")
    chosen: list[tuple[str, str, str, str, str]] = []  # (kind, id, promise id, claim, patch)
    for rabbit in [*escaped[:BUG_ESCAPED], *caught[:BUG_CAUGHT]]:
        chosen.append((BUG, rabbit.rabbit_id, rabbit.promise_id, rabbit.claim, rabbit.patch))
    for control in clean[:CLEAN]:
        record_rabbit = next(r for r in controls.record.rabbits if r.rabbit_id == control.rabbit_id)
        chosen.append((CLEAN_KIND, control.rabbit_id, control.promise_id, getattr(record_rabbit, "claim", ""), control.patch))
    chosen.sort(key=lambda item: _key("order:", seed, item[1]))
    rounds: list[Round2] = []
    for kind, rabbit_id, promise_id, claim, patch in chosen:
        card = card_of(patch)
        if card is None:
            raise InputError(f"--site-v2: the diff of {rabbit_id!r} has no hunk that can be shown")
        if read_blob is not None:
            problem = verify_card(patch, read_blob)
            if problem is not None:
                raise InputError(f"--spot-ref: the diff of {rabbit_id!r}: {problem}")
        if kind == BUG:
            tests = _verdicts(before, rabbit_id, TEST_GATES)
            answer = reviewer.record.answers[(rabbit_id, REVIEWER_GATE, 0)]
            text = _promise_text(before, promise_id)
        else:
            tests = ()
            answer = controls.record.answers[(rabbit_id, REVIEWER_GATE, 0)]
            text = _promise_text(controls, promise_id)
        rounds.append(Round2(rabbit_id, kind, promise_id, text, claim, card, tests, answer.verdict, answer.reason))
    return tuple(rounds)
