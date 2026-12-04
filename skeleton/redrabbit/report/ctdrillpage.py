"""The cachetools drill page (``cachetools-drill.html``), the companion of ``ctpage.py``'s ``cachetools.html``.

A visitor picks one of the four promises of the cachetools exhibit, clicks a line of the pinned
function, picks a rule of Red Rabbit's mutation grammar (and its place and argument), sees the diff,
presses Run and reads the gate rating. The page never takes code: the service builds the edit from
the rule. Without the script the page still shows each pinned function, the rules and the recorded
results.

The builder reads the page data that ``python -m livedrill.ctdrill --page-data`` writes (committed as
``apps/livedrill/cachetools-context/page-data.json``); the skeleton never imports from ``apps/``.
``privacy_of`` gives the names, paths and digests of that data, which the site merges into its
privacy record so that the upstream code passes the Redaction. Route, nav link, script-page list and
``connect-src`` for this page are the integration's (``shell.py`` and the site builder).
"""

from __future__ import annotations

import json

from redrabbit.report.allow import Privacy, commit_digests, split_atoms
from redrabbit.report.ctdrillscript import CT_SCRIPT
from redrabbit.report.privacyfile import names_in
from redrabbit.report.shell import CACHETOOLS_NAME, Page, link
from redrabbit.report.text import NumberLedger, h
from redrabbit.report.ui import DOT, cell, meta_strip, stamp, table

CTDRILL_NAME = "cachetools-drill.html"
FORMAT = "rr-ctdrill-page/1"
BACKSLASH = "{BKSL}"
LIVE_LABEL = "Live run, not a committed record"
RULE_TEXT = (
    ("change_comparison_operator", "Change a comparison operator", "< becomes <=, == becomes !=, in becomes not in, or any word of the table."),
    ("change_binary_operator", "Change an arithmetic or bit operator", "+ becomes -, * becomes +, and so on."),
    ("change_boolean_operator", "Swap and with or", "and becomes or, or becomes and."),
    ("change_numeric_literal", "Change a number", "A number becomes another whole number (default: plus one)."),
    ("flip_boolean_literal", "Flip True and False", "True becomes False, False becomes True."),
    ("drop_negation", "Drop a not", "not x becomes x."),
    ("offset_operand", "Add or subtract a number from a value", "A value e becomes (e + 1), or (e + n)."),
    ("negate_condition", "Negate a condition", "The test of an if, while or conditional expression gets not (...)."),
    ("delete_raise", "Replace a raise with pass", "A one-line raise statement becomes pass."),
)
STEPS = (
    ("Pick a promise.", "Each of the four promises of the cachetools exhibit covers one pinned function."),
    ("Click a line.", "Only the lines where a rule fits can be clicked."),
    ("Pick a rule.", "One rule of Red Rabbit's mutation grammar, with its place on the line and its argument."),
    ("See the diff.", "The server builds the edit from the rule and checks that it changes one node of the function."),
    ("Run.", "The unmodified upstream suite runs on the clean pin and on your change, in both arms, each in a fresh container."),
    ("Read the rating.", "AWAKE when a test failed on your change, ASLEEP when all passed; only when the clean pin passed first."),
)
TRUST = (
    "You never send code. The edit is built by Red Rabbit from the rule you picked, and its syntax tree is checked "
    "against the pinned tree with that one change. Because no code of yours can be in it, the upstream tests may run "
    "in the same process as the edit, and their verdict is trusted."
)
ESCAPE_NOTE = (
    "An escaped change may behave exactly like the pin: every test passing says only that the suite did not tell "
    "the two apart."
)
NOJS = "The live drill needs JavaScript. Each pinned function, the rules and the recorded results are below."
RANDOM_NOTE = (
    "One test of promise 2.1 depends on the random eviction of RRCache: the record holds it in the examples arm only, "
    "and a live run may fail it or not."
)


class PageDataError(ValueError):
    """The page data is not of the expected form."""


def check(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("promises"), list) \
            or not data["promises"] or data.get("endpoint") != "api/drill/cachetools":
        raise PageDataError("the page data is not a cachetools drill page data file")
    for p in data["promises"]:
        if not all(k in p for k in ("id", "function", "file", "lines", "proposals", "recorded", "body_line", "end_line")):
            raise PageDataError("a promise of the page data lacks a field")
    return data


def _texts(data: dict) -> list[str]:
    out = [data["upstream"]["copyright"], data["upstream"]["name"]]
    for p in data["promises"]:
        out += [p["function"], p["file"], p["recorded"]["diff"], *[row["text"] for row in p["lines"]]]
        out += [r["diff"] for r in p["proposals"]]
        for ids in p["recorded"]["failing"].values():
            out += ids
    return out


def privacy_of(data: dict) -> Privacy:
    """What the page adds to the privacy record: every name and word of the pinned functions, of the
    diffs and of the recorded test ids, the upstream file paths and the pin with its prefix."""
    check(data)
    names: set[str] = set()
    for text in _texts(data):
        names |= names_in(text)
        names.update(split_atoms(text))
    for p in data["promises"]:
        for r in p["proposals"]:
            names.add(r["rule"])
    names.add(BACKSLASH.strip("{}"))
    names.update(split_atoms(data_text(data)))  # the atoms of the encoded text of the data area
    files = {p["file"] for p in data["promises"]}
    digests = commit_digests(data["upstream"]["commit"]) | {data["roster"]["fingerprint"]}
    return Privacy(tracked=frozenset(files), identifiers=frozenset(names), digests=digests)


def encode_text(text: str) -> str:
    if BACKSLASH in text:
        raise PageDataError("the page data holds the word that stands for a backslash")
    return text.replace("\\", BACKSLASH)


def _key(promise_id: str) -> str:
    return promise_id.replace(".", "-")


def data_text(data: dict) -> str:
    """The page data as the text of the hidden textarea: JSON with every ``/`` written ``\\u002f``, every ``@`` written ``\\u0040`` and
    every backslash written ``{BKSL}``, so that no chunk of it reads as a path or an address to the Redaction."""
    text = json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(", ", ": ")).replace("/", "\\u002f").replace("@", "\\u0040")
    return encode_text(text)


def _data_area(data: dict) -> str:
    return ('<textarea hidden readonly tabindex="-1" id="rr-ct-data" rows="1" cols="1" aria-hidden="true">'
            + h(data_text(data)) + "</textarea>")


def _picker(data: dict) -> str:
    options = "\n".join('<option value="' + h(p["id"]) + '"' + (" selected" if k == 0 else "") + ">" + h(p["id"]) + " "
                        + h(p["function"]) + "</option>" for k, p in enumerate(data["promises"]))
    return ('<p class="rr-picker"><label for="rr-ct-pick">' + h("Promise") + '</label> <select id="rr-ct-pick" class="rr-select rr-pick">\n'
            + options + "\n</select></p>")


def _function(p: dict, first: bool, ledger: NumberLedger) -> str:
    live = {r["line"] for r in p["proposals"]}
    rows = []
    for row in p["lines"]:
        n = row["n"]
        mark = ' rr-ct-has' if n in live else ""
        rows.append('<li><button type="button" class="rr-ct-line' + mark + '" id="rr-ct-l-' + _key(p["id"]) + "-" + str(n)
                    + '" disabled aria-pressed="false"><span class="rr-ct-n">' + ledger.count(n, "a line of a pinned cachetools function")
                    + '</span> <code>' + h(row["text"]) + "</code></button></li>")
    return ('<div class="rr-ct-fn" id="rr-ct-fn-' + _key(p["id"]) + '"' + ("" if first else " hidden") + ">"
            + "<p><strong>" + h(p["id"]) + "</strong> <code>" + h(p["function"]) + "</code> " + h("in") + " <code>" + h(p["file"])
            + "</code>" + DOT + ledger.count(len(p["proposals"]), "legal proposals of a cachetools promise") + " "
            + h("rule-built changes fit this function.") + "</p>"
            + '<ol class="rr-ct-code" aria-label="' + h("The pinned function") + '">' + "".join(rows) + "</ol></div>")


def _controls() -> str:
    return "\n".join([
        '<div class="rr-ct-controls">',
        '<p id="rr-ct-chosen" class="rr-muted" aria-live="polite"></p>',
        '<p><label for="rr-ct-rule">' + h("Rule") + '</label> <select id="rr-ct-rule" class="rr-select" disabled></select></p>',
        '<p id="rr-ct-placerow" hidden><label for="rr-ct-place">' + h("Place on the line") + '</label> <select id="rr-ct-place" class="rr-select"></select></p>',
        '<p id="rr-ct-oprow" hidden><label for="rr-ct-op">' + h("New operator") + '</label> <select id="rr-ct-op" class="rr-select"></select></p>',
        '<p id="rr-ct-numrow" hidden><label for="rr-ct-num">' + h("Number") + '</label> <input id="rr-ct-num" type="number" step="1" inputmode="numeric"></p>',
        '<h3>' + h("The diff") + "</h3>",
        '<pre id="rr-ct-diff" class="rr-diffprev" aria-live="polite"></pre>',
        '<p class="rr-dr-actions"><button type="button" id="rr-ct-run" class="rr-btn rr-btn-primary" disabled>' + h("Run")
        + '</button> <button type="button" id="rr-ct-rec" class="rr-btn">' + h("Load the recorded rabbit") + "</button></p>",
        '<p id="rr-ct-state" class="rr-muted" role="status"></p>',
        "</div>",
    ])


def _result() -> str:
    return "\n".join([
        '<section id="rr-ct-result" class="rr-dr-result" aria-labelledby="ct-result-h" tabindex="-1" hidden>',
        '<h3 id="ct-result-h">' + h("Result") + "</h3>",
        '<div id="rr-ct-result-body" aria-live="polite"></div>',
        "</section>",
    ])


def _rules() -> str:
    rows = [cell("Rule", "<code>" + h(name) + "</code>", header=True) + cell("What it does", h(title) + ". " + h(text))
            for name, title, text in RULE_TEXT]
    return table(("Rule", "What it does"), ["<tr>" + r + "</tr>" for r in rows], "The mutation rules")


def _recorded(data: dict, ledger: NumberLedger) -> str:
    rows = []
    for p in data["promises"]:
        rec = p["recorded"]
        rows.append("<tr>" + cell("Promise", "<b>" + h(p["id"]) + "</b> <code>" + h(p["function"]) + "</code>", header=True)
                    + cell("Rabbit", "<code>" + h(rec["rabbit"]) + "</code>")
                    + "".join(cell(arm, stamp("CAUGHT") + " " + ledger.count(len(rec["failing"][arm]), f"recorded failing tests, {arm}")
                                   + " " + h("failing")) for arm in ("examples", "full"))
                    + "</tr>")
    return table(("Promise", "Rabbit", "examples", "full"), rows, "Recorded results")


def build(data: dict, ledger: NumberLedger, next_page: tuple[str, str] | None = None) -> Page:
    """The Page ``cachetools-drill.html`` from the page data."""
    check(data)
    up = data["upstream"]
    count = ledger.count(data["roster"]["count"], "tests of the cachetools roster")
    steps = "".join("<li><b>" + h(head) + "</b> " + h(text) + "</li>" for head, text in STEPS)
    meta = meta_strip((
        ("Library", h(up["name"])),
        ("Pin", "<code>" + h(up["commit"][:12]) + "</code>"),
        ("Tests in each run", count),
        ("Licence", h(up["licence"]) + DOT + h(up["copyright"])),
        ("Stored", h("nothing")),
    ), "The cachetools drill")
    body = "\n".join([
        '<header class="rr-dossier-head rr-drill-head">',
        '<p class="rr-eyebrow">' + h("Live drill") + DOT + h("cachetools") + "</p>",
        "<h1>" + h("Drill cachetools: plant a rule-built bug") + "</h1>",
        '<p class="rr-sub">' + h(TRUST) + "</p>",
        meta,
        "</header>",
        '<p class="rr-nojs rr-note-plain" id="nojs">' + h(NOJS) + ' <a href="' + link("", CACHETOOLS_NAME) + '">'
        + h("The recorded cachetools drill") + "</a>.</p>",
        '<section class="rr-section rr-drill-first" id="how" aria-labelledby="ct-how-h">',
        '<h2 id="ct-how-h">' + h("How it works") + "</h2>",
        '<ol class="rr-steps">' + steps + "</ol>",
        "</section>",
        '<section class="rr-section" id="drill" aria-labelledby="ct-drill-h">',
        '<h2 id="ct-drill-h">' + h("Plant a bug") + "</h2>",
        _picker(data),
        "\n".join(_function(p, k == 0, ledger) for k, p in enumerate(data["promises"])),
        '<div class="rr-ct-tools" hidden>',
        _controls(),
        _result(),
        "</div>",
        '<p class="rr-muted">' + h(LIVE_LABEL) + ": " + h("a live answer is shown here and stored nowhere.") + " " + h(ESCAPE_NOTE) + "</p>",
        _data_area(data),
        "</section>",
        '<section class="rr-section" id="rules" aria-labelledby="ct-rules-h">',
        '<h2 id="ct-rules-h">' + h("The rules") + "</h2>",
        _rules(),
        "</section>",
        '<section class="rr-section" id="recorded" aria-labelledby="ct-rec-h">',
        '<h2 id="ct-rec-h">' + h("Recorded results") + "</h2>",
        '<div class="rr-table-wrap">' + _recorded(data, ledger) + "</div>",
        '<p class="rr-muted">' + h(RANDOM_NOTE) + "</p>",
        "</section>",
        '<section class="rr-section" id="licence" aria-labelledby="ct-lic-h">',
        '<h2 id="ct-lic-h">' + h("Licence") + "</h2>",
        "<p>" + h("cachetools is released under the MIT licence,") + " " + h(up["copyright"]) + ". "
        + h("The lines of cachetools shown and run here keep that licence. Red Rabbit is not affiliated with the cachetools project.") + "</p>",
        "</section>",
        ('<p class="rr-next-dossier"><a href="' + link("", next_page[0]) + '">' + h(next_page[1]) + "</a></p>") if next_page else "",
    ])
    return Page(name=CTDRILL_NAME, title=h("Drill cachetools"), body=body, script=CT_SCRIPT, connect_self=True)
