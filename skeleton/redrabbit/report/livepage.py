"""The live drill page (``drill.html``): "Plant your own rabbit".

The builder reads the pinned ``parser.py`` from the exhibit pin, the six recorded diffs from the
before record and the recorded verdicts of the three gates from the three records. Nothing is typed
by hand: the function that each promise covers is the one that its recorded diff changes
(``redrabbit.livespan``). The page holds each pinned function and each recorded rabbit's version in a
hidden ``<textarea>`` (the scan refuses ``data-*`` attributes and a second script, and the text of a
``<textarea>`` already goes through the Redaction), and one inline script (``drillscript``) that
posts a visitor's function to the relative ``api/drill``.

Every recorded figure comes from the records. A live answer is always labelled "Live run, not a
committed record". Without JavaScript the page says so and links to the recorded results.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable

from redrabbit import livespan
from redrabbit.records import CodeRabbit
from redrabbit.report.allow import Privacy, commit_digests, split_atoms
from redrabbit.report.drillscript import DRILL_SCRIPT
from redrabbit.report.exhibit import Exhibit
from redrabbit.report.facts import ledger_n, number_word
from redrabbit.report.plan import LiveInput, LivePromise
from redrabbit.report.privacyfile import names_in
from redrabbit.report.rounds import promise_parts
from redrabbit.report.shell import DRILL_NAME, HOW_NAME, LINE_NAME, Page, link
from redrabbit.report.text import NumberLedger, criterion, h
from redrabbit.report.ui import DOT, cell, gap, meta_strip, next_link, stamp, table

PARSER_PATH = "skeleton/redrabbit/parser.py"
TEST_GATE = "full"
REVIEWER_GATE = "reviewer"

SUB_1 = "Pick one of the"
SUB_2 = (
    "promises of the self-drill, edit the real parser function that guards it to plant a bug of your own, "
    "and press Run. Both live test gates answer in seconds: CAUGHT when a test fails on your change, "
    "ESCAPED when every test still passes."
)
STEPS = (
    ("Pick a promise", "Each one is an acceptance criterion of the Red Rabbit spec, with its text from the spec."),
    ("Edit the function", "The editor holds the pinned function that the promise covers, the same one the recorded rabbit touched."),
    ("Press Run", "A fresh container with no network runs the project's own tests on your file, then is removed."),
    ("Read the answer", "One row for each gate, with the failing tests and the first assertion error."),
)
NOJS_1 = "The live drill needs JavaScript. Without it you can still read the"
NOJS_2 = "recorded results"
NOJS_3 = "and try the whole tool in"
NOJS_4 = "Codespaces"
MEANS = (
    ("CAUGHT", "At least one test failed on your change, so this gate would have stopped it."),
    ("ESCAPED", "Every test passed on your change, so this gate would have let it through."),
    ("DID_NOT_RUN", "The gate did not report a result, for the reason shown. It is never counted as caught or escaped."),
)
SANDBOX = (
    "Your function is the only thing you send. The server puts it into the pinned file in place of the original, "
    "runs both test suites in a fresh container that has no network, a read-only disk, no capabilities and strict "
    "limits, and removes the container. Nothing you send is stored or logged."
)
REVIEWER_NOTE = (
    "The Kiro reviewer gate is not run live, because every run would spend one-time Kiro credits. "
    "Its recorded result is shown for the recorded rabbit only."
)
RECORDED_NOTE = (
    "Recorded: the committed drill records, not a live run. Tests before is the suite at the pin; "
    "Tests after is the suite after Kiro wrote more tests from the spec."
)
HELP = (
    "Edit only this function. Keep its name and signature, and write one function definition and nothing else. "
    "Ctrl+Enter runs. Escape returns to the promise picker. Tab moves on to the next control."
)
CODESPACES_STEPS = (
    "Open the repository on GitHub, choose Code, then Codespaces, then Create codespace on main.",
    "Wait for the setup to finish. It builds a virtual environment from requirements-dev.txt.",
    "Run the commands below in the terminal of the codespace.",
)
CODESPACES_COMMANDS = (
    ("Run the six recorded rabbits through both live test gates and compare each answer with its record",
     "python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py"),
    ("Re-check that the exhibit records and diffs are what the pin says",
     "python -m pytest -q apps/line/tests/test_exhibit_self.py"),
)
CODESPACES_CHECK = (
    "Then run the check command of the how page. It writes nothing and exits with code zero only when every "
    "file of the site is what the builder makes from the committed records."
)


BACKSLASH = "{BKSL}"  # stands for a backslash in the hidden texts: the Redaction turns any chunk with a backslash into <path>


class LiveInputError(ValueError):
    """The pinned file or the records do not give the live drill its inputs."""


def load_input(exhibit: Exhibit, read_blob: Callable[[str], str | None], pin: str, pin_json: str) -> LiveInput:
    """The live drill input: the pinned ``parser.py`` (checked against ``pin.json``), each promise's
    function and the recorded verdicts. Raises ``LiveInputError`` when anything does not agree."""
    text = read_blob(PARSER_PATH)
    if text is None:
        raise LiveInputError("the pinned parser is not readable at the exhibit pin")
    try:
        want = json.loads(pin_json)["files"][PARSER_PATH]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise LiveInputError("pin.json does not hold the digest of the pinned parser") from exc
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != want:
        raise LiveInputError("the pinned parser is not the file that pin.json names")
    before, after, reviewer = exhibit.before.record, exhibit.after.record, exhibit.reviewer.record
    rabbits = [r for r in before.rabbits if isinstance(r, CodeRabbit)]
    try:
        names = livespan.promise_functions(text, {r.promise_id: r.patch for r in rabbits})
        promises = []
        for rabbit in rabbits:
            name = names[rabbit.promise_id]
            patched = livespan.apply_unified_diff(text, rabbit.patch)
            verdicts = []
            for record, gate in ((before, TEST_GATE), (after, TEST_GATE), (reviewer, REVIEWER_GATE)):
                answer = record.answers.get((rabbit.rabbit_id, gate, 0))
                if answer is None:
                    raise LiveInputError(f"a record holds no answer of the {gate} gate for {rabbit.promise_id}")
                verdicts.append(answer.verdict)
            spec = next((c.text for c in before.criteria if c.id == rabbit.promise_id), "")
            if not spec:
                raise LiveInputError(f"the spec of the record has no text for {rabbit.promise_id}")
            promises.append(LivePromise(
                promise_id=rabbit.promise_id, spec_text=spec, rabbit_id=rabbit.rabbit_id, function=name,
                path=PARSER_PATH, pinned=livespan.top_level_function(text, name).text,
                recorded=livespan.top_level_function(patched, name).text,
                before=verdicts[0], after=verdicts[1], reviewer=verdicts[2],
            ))
    except livespan.SpanError as exc:
        raise LiveInputError("a recorded diff does not fit the pinned parser") from exc
    if not promises:
        raise LiveInputError("the before record holds no code rabbit")
    return LiveInput(pin=pin, promises=tuple(promises))


def privacy_of(live: LiveInput) -> Privacy:
    """What the page adds to the privacy record: the pinned file's path, the names of the pinned and
    recorded function texts, and the pin commit with its 12-character prefix."""
    names: set[str] = set()
    for promise in live.promises:
        names |= names_in(promise.pinned) | names_in(promise.recorded)
        for text in (promise.pinned, promise.recorded):
            names.update(split_atoms(text))  # the words of the comments of the pinned function
    names.add(BACKSLASH.strip("{}"))
    shown = {PARSER_PATH, *(command.split()[-1] for _what, command in CODESPACES_COMMANDS)}  # tracked test files
    return Privacy(tracked=frozenset(shown), identifiers=frozenset(names), digests=commit_digests(live.pin))


def encode_text(text: str) -> str:
    """``text`` with each backslash written as ``{BKSL}``; the script writes them back. Refuses a text
    that already holds the word, so the encoding stays one to one."""
    if BACKSLASH in text:
        raise LiveInputError("a pinned function holds the word that stands for a backslash")
    return text.replace("\\", BACKSLASH)


def _textarea(ident: str, text: str) -> str:
    # ``hidden`` keeps it out of the layout and the accessibility tree; no newline follows the tag,
    # because a browser drops one that does.
    return ('<textarea hidden readonly tabindex="-1" id="' + ident + '" rows="1" cols="1" aria-hidden="true">'
            + h(encode_text(text)) + "</textarea>")


def _title(promise: LivePromise) -> tuple[str, str]:
    return promise_parts(promise.spec_text)


def _picker(live: LiveInput) -> str:
    options = "\n".join(
        '<option value="' + h(p.promise_id) + '"' + (" selected" if k == 0 else "") + ">"
        + h(p.promise_id) + " " + h(_title(p)[0]) + "</option>"
        for k, p in enumerate(live.promises)
    )
    return ('<p class="rr-picker"><label for="rr-pick">' + h("Promise") + '</label> <select id="rr-pick" class="rr-select rr-pick">\n'
            + options + "\n</select></p>")


def _promise_blocks(live: LiveInput) -> str:
    blocks = []
    for k, p in enumerate(live.promises):
        title, clause = _title(p)
        blocks.append(
            '<div class="rr-pt" id="rr-pt-' + h(p.promise_id) + '"' + ("" if k == 0 else " hidden") + ">"
            + "<p><strong>" + h(p.promise_id) + "</strong> " + h(title) + "</p>"
            + "<blockquote>" + criterion(clause) + "</blockquote>"
            + '<p class="rr-muted">' + h("This promise is covered by") + ' <code id="rr-fnname-' + h(p.promise_id) + '">'
            + h(p.function) + "</code> " + h("in") + " <code>" + h(p.path) + "</code>.</p></div>"
        )
    return "\n".join(blocks)


def _hidden_texts(live: LiveInput) -> str:
    parts = []
    for p in live.promises:
        parts.append(_textarea("rr-src-" + p.promise_id, p.pinned))
        parts.append(_textarea("rr-rab-" + p.promise_id, p.recorded))
    return '<div class="rr-hidden-src">' + "\n".join(parts) + "</div>"


def _editor(live: LiveInput, ledger: NumberLedger) -> str:
    first = live.promises[0]
    return "\n".join([
        '<div class="rr-ed">',
        '<p class="rr-code-head"><span>' + h("Editing") + ' <code id="rr-editing">' + h(first.function) + "</code> "
        + h("in") + ' <span class="rr-code-path">' + h(first.path) + "</span></span>"
        + '<span id="rr-size" class="rr-size" aria-live="off"></span></p>',
        '<div class="rr-ed-body">',
        '<pre id="rr-gutter" class="rr-gutter" aria-hidden="true"></pre>',
        '<textarea id="rr-edit" class="rr-edit" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" '
        'aria-label="' + h("The pinned function, editable") + '" aria-describedby="rr-edit-help" rows="12"></textarea>',
        "</div>",
        "</div>",
        '<p id="rr-edit-help" class="rr-muted">' + h(HELP) + "</p>",
        '<p class="rr-ed-actions">'
        '<button type="button" id="rr-run" class="rr-btn rr-btn-ship">' + h("Run") + "</button> "
        '<button type="button" id="rr-load" class="rr-btn-sm">' + h("Load the recorded rabbit") + "</button> "
        '<button type="button" id="rr-reset" class="rr-btn-sm">' + h("Reset to the pinned function") + "</button> "
        '<span id="rr-state" class="rr-state" role="status"></span></p>',
        '<h3 id="change-h">' + h("Your change") + "</h3>",
        '<pre id="rr-diffprev" class="rr-diffprev" aria-labelledby="change-h"></pre>',
    ])


def _result() -> str:
    return "\n".join([
        '<section id="rr-result" class="rr-dr-result" aria-labelledby="result-h" tabindex="-1" hidden>',
        '<h3 id="result-h">' + h("Result") + "</h3>",
        '<div id="rr-result-body" aria-live="polite"></div>',
        "</section>",
    ])


def _means() -> str:
    items = "".join("<li>" + stamp(word) + " " + h(sentence) + "</li>" for word, sentence in MEANS)
    return ('<section class="rr-section" id="means" aria-labelledby="means-h"><h2 id="means-h">' + h("What this means") + "</h2>"
            '<ul class="rr-means">' + items + "</ul></section>")


def _recorded(live: LiveInput) -> str:
    rows = []
    for p in live.promises:
        title, _clause = _title(p)
        rows.append(
            '<tr class="rr-rec-row" id="rr-rec-' + h(p.promise_id) + '">'
            + cell("Promise", "<b>" + h(p.promise_id) + "</b> " + h(title), header=True)
            + cell("Tests before", stamp(p.before))
            + cell("Tests after", stamp(p.after))
            + cell("Kiro reviewer", stamp(p.reviewer))
            + "</tr>"
        )
    return "\n".join([
        '<section class="rr-section" id="recorded" aria-labelledby="recorded-h">',
        '<h2 id="recorded-h">' + h("Recorded results for each promise") + "</h2>",
        '<p class="rr-muted">' + h(RECORDED_NOTE) + "</p>",
        '<div class="rr-table-wrap">' + table(("Promise", "Tests before", "Tests after", "Kiro reviewer"), rows,
                                              "The recorded verdict of each gate for each promise") + "</div>",
        '<p class="rr-muted">' + h(REVIEWER_NOTE) + ' <a href="' + link("", LINE_NAME) + '">' + h("The whole self-drill") + "</a></p>",
        "</section>",
    ])


def _codespaces() -> str:
    steps = "".join("<li>" + h(text) + "</li>" for text in CODESPACES_STEPS)
    commands = []
    for what, command in CODESPACES_COMMANDS:
        commands.append("<li><p>" + h(what) + '.</p><pre class="rr-pre rr-cmd-pre">' + h(command) + "</pre></li>")
    return "\n".join([
        '<section class="rr-section" id="codespaces" aria-labelledby="codespaces-h">',
        '<h2 id="codespaces-h">' + h("Try it in Codespaces") + "</h2>",
        '<p class="rr-muted">' + h("The whole command line works in one browser tab, with nothing to install. "
                                   "The button is in the README of the repository.") + "</p>",
        '<ol class="rr-steps">' + steps + "</ol>",
        '<ul class="rr-cmds">' + "".join(commands) + "</ul>",
        '<p class="rr-muted">' + h(CODESPACES_CHECK) + ' <a href="' + link("", HOW_NAME, "codespaces") + '">'
        + h("The how page") + "</a>.</p>",
        "</section>",
    ])


def build(exhibit: Exhibit, live: LiveInput, ledger: NumberLedger, next_page: tuple[str, str] | None = None) -> Page:
    count = ledger_n(ledger, len(live.promises), "promises of the live drill")
    steps = "".join(
        "<li><b>" + h(head) + "</b> " + h(text) + "</li>" for head, text in STEPS
    )
    cells = (
        ("Pinned file", "<code>" + h(PARSER_PATH) + "</code>"),
        ("Pin", "<code>" + h(live.pin[:12]) + "</code>"),
        ("Live gates", ledger.count(2, "live gates") + " " + h("of") + " " + ledger.count(3, "gates of the exhibit")),
        ("Stored", h("nothing")),
    )
    head = "\n".join([
        '<header class="rr-dossier-head rr-drill-head">',
        '<p class="rr-eyebrow">' + h("Live drill") + DOT + h("Plant your own rabbit") + "</p>",
        "<h1>" + h("Drill it: plant a bug of your own") + "</h1>",
        '<p class="rr-sub">' + h(SUB_1) + " " + h(number_word(count).lower()) + " " + h(SUB_2) + "</p>",
        meta_strip(cells, "The live drill"),
        "</header>",
    ])
    nojs = (
        '<p class="rr-nojs rr-note-plain" id="nojs">' + h(NOJS_1) + ' <a href="' + link("", LINE_NAME) + '">' + h(NOJS_2) + "</a> "
        + h(NOJS_3) + ' <a href="' + link("", DRILL_NAME, "codespaces") + '">' + h(NOJS_4) + "</a>.</p>"
    )
    how = "\n".join([
        '<section class="rr-section rr-drill-first" id="how" aria-labelledby="how-h">',
        '<h2 id="how-h">' + h("How it works") + "</h2>",
        '<ol class="rr-steps">' + steps + "</ol>",
        '<p class="rr-muted">' + h(SANDBOX) + "</p>",
        "</section>",
    ])
    drill = "\n".join([
        '<section class="rr-section rr-jsonly" id="drill" aria-labelledby="drill-h">',
        '<h2 id="drill-h">' + h("The editor") + "</h2>",
        _picker(live),
        _promise_blocks(live),
        _editor(live, ledger),
        _result(),
        _hidden_texts(live),
        "</section>",
    ])
    body = "\n".join([
        head, nojs, how, drill, _means(), _recorded(live), _codespaces(),
        gap("A live answer is not a record: the page shows it once and nothing keeps it."),
        next_link(*next_page) if next_page else "",
    ])
    return Page(name=DRILL_NAME, title=h("Drill it"), body=body, script=DRILL_SCRIPT, connect_self=True)
