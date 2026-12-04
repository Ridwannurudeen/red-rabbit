"""The how Page: how the site was made and how to check it.

Template text holds no digit. The rebuild command is written for PowerShell. It is built from
flag names, ``--out docs``, the repo-relative location of each record, and the effective
``--title``, ``--base-url`` and ``--repo-url`` of the build (a default value needs no flag).
Every value is one single-quoted PowerShell string, so no character of it is read as code.

A value that the page cannot show exactly takes a fixed positional placeholder such as
``<drill-1>`` or ``<title>``: a record held outside the repository, and a location or option
that Redaction would change (it is not a tracked path or an allowed word) or that holds a character outside printable ASCII, a double quote,
a backslash, an angle bracket or a leading ``-``. The command is then labelled as a template, and
the page says what replaces each placeholder. No private value is encoded to get past the privacy
rule. No command, ``kiro_cli_prefix`` or engine command of a record is ever read.
"""

from __future__ import annotations

import re
from typing import Mapping, Sequence

from redrabbit.report.index import DEFAULT_TITLE
from redrabbit.report.plan import DrillSource, SourceInfo
from redrabbit.report.redact import redact
from redrabbit.report.shell import Page, readme_url
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger, h, pre

REDRABBIT_COMMAND = "python -m redrabbit.report"
GUARD_COMMAND = "python -m guarddrill.report"
SITE_FOLDER = "docs"
SHELL = "PowerShell"

RECORD_SUMMARY = {
    "drill": (
        "A drill record is the stored result of one drill. It holds the candidate changes "
        "(rabbits), the diff of each rabbit and the answer of each gate. The map page is built from it."
    ),
    "guard": (
        "A guard record is the stored result of one Guard Drill. It holds the forbidden actions "
        "that were tried and what each layer of the guard answered. The guard page is built from it."
    ),
    "harden": (
        "A hardener record is the stored result of one hardener run. It holds, for each recorded promise, the "
        "proofs and the proposed test. The hardener page is built from it."
    ),
}
FLAG = {"drill": "--drill", "harden": "--harden", "guard": "--guard"}
RECORD_WORD = {"drill": "drill", "harden": "hardener", "guard": "guard"}
KIND_ORDER = ("drill", "harden", "guard")

NUMBERS = "Every number on this site comes from a record file. The records are listed below."
HASH_NOTE = (
    "Each hash is the checksum of a whole file, in lower-case hexadecimal. The manifest "
    "rr-site.json lists every file of the site, and how.html is the one file whose hash this "
    "page cannot hold."
)
EXACT_NOTE = (
    "Run this command in PowerShell from the root of the repository. It writes the site folder "
    "again from the records listed below, with the options this site was built with. Each value "
    "is in single quotes, so PowerShell passes it as it is."
)
TEMPLATE_NOTE = (
    "This command is a template for PowerShell, not the exact command: this page does not show "
    "every value that the site was built with. Replace each placeholder in angle brackets with its "
    "value, in single quotes, and run the command from the root of the repository."
)
CHECK_NOTE = "The same command with --check writes nothing and says which file differs."
PLACEHOLDERS_HEADING = "The placeholders of the command"
OUTSIDE_NOTE = (
    "is held outside the repository. Give the path of your copy of it; the table of records "
    "below holds the hash that the copy must have."
)
HIDDEN_NOTE = (
    "is held at a path that this command does not show exactly. The table of records below "
    "holds its hash."
)
TITLE_NOTE = "the title of the site, which this page does not show exactly."
BASE_URL_NOTE = "the path prefix that every link of this site starts with."
REPO_URL_NOTE = (
    "the address of the repository: the start of the README link on this page, up to the "
    "repository name."
)
FEATURES = (
    "A drill uses Kiro specs (the acceptance criteria of a spec are the promises) and a headless "
    "Kiro reviewer agent as one of its gates. A Guard Drill also drills hooks and agent "
    "permission rules."
)
PRIVACY = (
    "Record text is filtered through an allowlist before publication. It admits numbers, the commit ids that the records hold, the "
    "hashes of the record files and of the files of this site, the names that the source of the drilled "
    "repository and the patches of the drill hold, Python and pytest words, a list of common English "
    "words, the fixed words of these pages, and the words of text that is already public in this repository "
    "(its committed specs, the two exhibit folders, the pinned cachetools source and the README), with "
    "the object ids of the index lines of the committed diffs. Those words are read from one "
    "pinned commit. A login name, an e-mail address, a home path and a figure of credits are refused "
    "even when a public source holds them. "
    "Numbered labels pass only as the exact guard rule labels "
    "generated for this build. Every other word was replaced by <redacted>. A hexadecimal atom of "
    "twelve or more characters passes only as one of the recorded or computed hashes, even if it is "
    "all digits or all letters, or occurs in a tracked path. A chunk of text with a "
    "slash, a backslash or a tilde passes only as a repository-relative path recorded for this build; any "
    "other became <path>, so a web address with a slash is shown as <path> and is never a link. A chunk "
    "with an @ that has a letter, a digit or an underscore anywhere before it, or a character that an "
    "e-mail address may end with right before it, became <email>, and so did any dotted name after an @. "
    "A line that holds the letters credit in any atom, or a character that "
    "this site does not show, is a credit line: on it and on the lines next to it every word or number "
    "with a digit became <credits>, and every path with a digit became <path>. A chunk of text with a "
    "character outside printable ASCII, other than a dash, an arrow, a tick and a cross, was replaced "
    "whole. Login names are inferred from the path segment after Users or home in recorded worktree "
    "paths and commands; their atoms never pass, even inside a tracked path. Before publication the "
    "scan independently checks allowed decoded text, known private paths and login atoms. It checks "
    "credit figures within each text node, comment, attribute, JSON string and other text file. "
    "The limits: names that are allowed words or source identifiers can pass unless inferred as logins; a "
    "chunk that holds a path is replaced whole, so text between two paths on one line can be swallowed; "
    "a word that no list and no public source holds is shown as <redacted>; a web address without a slash is read as "
    "words; and a figure two lines away from a credit line is not read as a credit."
)
REVIEWER_PRIVACY = "The settings of the reviewer agent are not published."

_PRINTABLE_ASCII = re.compile(r"[ -~]+")
# PowerShell reads each of these as a single quote, so each is doubled inside a quoted string.
_POWERSHELL_QUOTES = "'\u2018\u2019\u201a\u201b"


def powershell_literal(value: str) -> str:
    """``value`` as one literal PowerShell argument: in single quotes, each quote doubled.

    Inside single quotes PowerShell expands nothing: ``$``, a backtick, ``;``, ``&`` and the
    other operators are plain text.
    """
    return "'" + "".join(ch * 2 if ch in _POWERSHELL_QUOTES else ch for ch in value) + "'"


def shown_exactly(value: str) -> bool:
    """Whether the how Page can show ``value`` as an argument exactly as the command needs it.

    The value must be printable ASCII that Redaction leaves unchanged, so the reader sees the
    value itself. It holds no double quote and no backslash, which Windows PowerShell does not
    pass to a program unchanged, no angle bracket, which marks a placeholder, and does not start
    with ``-``, which the command would read as a flag.
    """
    return (
        _PRINTABLE_ASCII.fullmatch(value) is not None
        and not any(ch in value for ch in '"\\<>')
        and not value.startswith("-")
        and redact(value) == value
    )


def rebuild_command(
    infos: Sequence[SourceInfo],
    ledger: NumberLedger,
    *,
    title: str = DEFAULT_TITLE,
    base_url: str = "",
    repo_url: str | None = None,
) -> tuple[str, tuple[tuple[str, str], ...]]:
    """The rebuild command without ``--check``, and each placeholder it holds with its meaning.

    The command has no placeholder when every value can be shown exactly. When a value cannot
    be shown next to the others (Redaction reads the whole line), every value is a placeholder.
    """
    module = GUARD_COMMAND if any(i.kind == "guard" for i in infos) else REDRABBIT_COMMAND

    def compose(every_value_hidden: bool) -> tuple[str, tuple[tuple[str, str], ...]]:
        words = [module, "--out", SITE_FOLDER]
        notes: list[tuple[str, str]] = []
        for kind in KIND_ORDER:
            position = 0
            for info in infos:
                if info.kind != kind:
                    continue
                position += 1
                if not every_value_hidden and info.location != OUTSIDE and shown_exactly(info.location):
                    words += [FLAG[kind], powershell_literal(info.location)]
                    continue
                n = ledger.count(position, f"position of the {FLAG[kind]} argument")
                mark = f"<{kind}-{n}>"
                record = f"{RECORD_WORD[kind]} record {n}"
                words += [FLAG[kind], mark]
                notes.append((mark, record + " " + (OUTSIDE_NOTE if info.location == OUTSIDE else HIDDEN_NOTE)))
        options = (
            ("--title", "<title>", title if title != DEFAULT_TITLE else None, TITLE_NOTE),
            ("--base-url", "<base-url>", base_url or None, BASE_URL_NOTE),
            ("--repo-url", "<repo-url>", repo_url, REPO_URL_NOTE),
        )
        for flag, mark, value, note in options:
            if value is None:
                continue
            if not every_value_hidden and shown_exactly(value):
                words += [flag, powershell_literal(value)]
            else:
                words += [flag, mark]
                notes.append((mark, note))
        return " ".join(words), tuple(notes)

    command, notes = compose(False)
    if redact(command) != command:
        command, notes = compose(True)
    return command, notes


def _cell(label: str, value: str) -> str:
    return '<td class="rr-cell rr-cell--neutral"><span class="rr-label">' + h(label) + "</span>\n" + value + "</td>"


def _sources_table(infos: Sequence[SourceInfo]) -> str:
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Kind", "Run id", "Hash", "File"))
    rows = []
    for info in infos:
        where = info.name + ": " + OUTSIDE if info.location == OUTSIDE else info.location
        rows.append(
            "<tr>"
            + _cell("Kind", h(info.kind))
            + _cell("Run id", h(info.run_id))
            + _cell("Hash", '<code class="rr-hash">' + h(info.sha256) + "</code>")
            + _cell("File", h(where))
            + "</tr>"
        )
    return '<table class="rr-table">\n<thead><tr>' + head + "</tr></thead>\n<tbody>\n" + "\n".join(rows) + "\n</tbody>\n</table>"


def _files_table(hashes: Mapping[str, str]) -> str:
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("File", "Hash"))
    rows = [
        "<tr>" + _cell("File", h(name)) + _cell("Hash", '<code class="rr-hash">' + h(digest) + "</code>") + "</tr>"
        for name, digest in sorted(hashes.items(), key=lambda kv: kv[0].encode("utf-8"))
    ]
    return '<table class="rr-table">\n<thead><tr>' + head + "</tr></thead>\n<tbody>\n" + "\n".join(rows) + "\n</tbody>\n</table>"


def _versions(drills: Sequence[DrillSource], ledger: NumberLedger) -> list[str]:
    out: list[str] = []
    for d in drills:
        fields = (
            ("Python", d.record.python_version),
            ("pytest", d.record.pytest_version),
            ("Hypothesis", d.record.hypothesis_version),
            ("Git", d.record.git_version),
        )
        shown = [(label, value) for label, value in fields if value]
        if not shown:
            continue
        out.append("<h3>" + h("Drill ") + ledger.count(d.n, "position of the --drill argument") + "</h3>")
        out.append("<dl>")
        out.extend("<dt>" + h(label) + "</dt><dd>" + h(value) + "</dd>" for label, value in shown)
        out.append("</dl>")
    return out


def build(
    drills: Sequence[DrillSource],
    infos: Sequence[SourceInfo],
    hashes: Mapping[str, str],
    repo_url: str | None,
    ledger: NumberLedger,
    *,
    title: str = DEFAULT_TITLE,
    base_url: str = "",
) -> Page:
    """The Page ``how.html``. ``hashes`` holds every file of the Site but ``how.html`` and the manifest."""
    command, placeholders = rebuild_command(infos, ledger, title=title, base_url=base_url, repo_url=repo_url)
    out = [
        "<h1>How this was made</h1>",
        "<p>" + h(NUMBERS) + "</p>",
        "<h2>Rebuild it</h2>",
        "<p>" + h(TEMPLATE_NOTE if placeholders else EXACT_NOTE) + "</p>",
        pre(command),
        "<p>" + h(CHECK_NOTE) + "</p>",
        pre(command + " --check"),
    ]
    if placeholders:
        out.append("<h3>" + h(PLACEHOLDERS_HEADING) + "</h3>")
        out.append("<ul>")
        out.extend("<li>" + h(mark) + ": " + h(note) + "</li>" for mark, note in placeholders)
        out.append("</ul>")
    out += [
        "<h2>The records</h2>",
        _sources_table(infos),
    ]
    kinds = [k for k in KIND_ORDER if any(i.kind == k for i in infos)]
    out.append("<h2>What each record is</h2>")
    out.append("<ul>")
    out.extend("<li>" + h(RECORD_SUMMARY[k]) + "</li>" for k in kinds)
    out.append("</ul>")
    versions = _versions(drills, ledger)
    if versions:
        out.append("<h2>Versions</h2>")
        out.extend(versions)
    out.append("<h2>Kiro features</h2>")
    out.append("<p>" + h(FEATURES) + "</p>")
    if repo_url is None:
        out.append("<p>" + h("The Kiro feature table is in README.md at the root of the repository.") + "</p>")
    else:
        out.append(
            "<p>"
            + h("The Kiro feature table is in the repository: ")
            + '<a href="' + readme_url(repo_url) + '">' + h("README.md") + "</a></p>"
        )
    out += [
        "<h2>Privacy</h2>",
        "<p>" + h(PRIVACY) + "</p>",
        "<p>" + h(REVIEWER_PRIVACY) + "</p>",
        "<h2>The files of this site</h2>",
        "<p>" + h(HASH_NOTE) + "</p>",
        _files_table(hashes),
    ]
    return Page(name="how.html", title=h("How this was made"), body="\n".join(out))
