"""The how page of a v2 site (``how.html``): the rebuild command, the Kiro trail, the proof table, the pins.

The rebuild command is the one of ``howpage.rebuild_command`` with the v2 flags added, written for
PowerShell, exact or a labelled template (Property 14). The Kiro trail and the proof table are read
from the working tree by ``trail.py``. The authorship ledger of the project is private and is no
committed record, so this page does not show it.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from redrabbit.report import howpage, livepage
from redrabbit.report.exhibit import ROLE_DIGESTS, Exhibit
from redrabbit.report.plan import SourceInfo
from redrabbit.report.redact import redact
from redrabbit.report.redactionpage import (REDACTION_CLAIM, REDACTION_HELP, REDACTION_INTRO, REDACTION_LIMITS,  # noqa: F401
                                            REDACTION_LINK_1, REDACTION_LINK_2, REDACTION_LINK_3, REDACTION_NAME,
                                            REDACTION_NOJS_1, REDACTION_NOJS_2, REDACTION_PROFILES, REDACTION_SCRIPT,
                                            build_redaction, link_paragraph)
from redrabbit.report.rounds import SEED
from redrabbit.report.shell import HOW_NAME, Page, link
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger, h, pre
from redrabbit.report.trail import Trail
from redrabbit.report.ui import DOT, cell, kpi, kpis, method_box, stamp, table

INTRO = (
    "This site is built from stored records by one command. Every figure, verdict word, line of code and "
    "count on it comes from a committed record, a diff of the exhibit or a file of the repository."
)
SEED_NOTE = (
    "The rounds of the game are a function of one fixed seed and of the ids of the records: planted changes "
    "that both test gates let ESCAPE, planted changes that both CAUGHT and clean changes, chosen and ordered "
    "by a sha256 key. Nothing is random."
)
TRAIL_INTRO = "Red Rabbit is built with Kiro. This is the trail it left in the repository."
POWERS = "Both powers, the Line power and the Guard Drill power, loaded in kiro-cli"
GUARD_NOTE = "The Guard Drill page is built from two Guard Drill records, a before run and an after run."
PINS_INTRO = "The drill checks out one pinned commit of this repository and adds one setup commit on top of it. The records name the setup commit."
PIN_LABEL = "Exhibit pin"
AFTER_LABEL = "Source of the after tests"
NO_LEDGER_NOTE = "The authorship ledger of the project is private and is not a committed record, so it is not shown here."
FLAGS = (
    ("--spot", "<spot>", "the path of the drill record whose planted changes the game shows; its bytes must match the listed before record."),
    ("--rabbits", "<rabbits>", "the path of the Rabbit_Folder whose diffs match that drill record."),
    ("--repo", "<repo>", "the path of the working tree that holds the exhibit files, the README and the trial notes."),
    ("--controls", "<controls>", "the path of the folder of clean changes and their evidence."),
)
SPOT_REF_NOTE = "the pinned commit of the exhibit; a clone that holds it needs no setup commit."


def _command(infos: Sequence[SourceInfo], ledger: NumberLedger, *, title: str, repo_url: str | None,
             paths: Mapping[str, str], spot_ref: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    command, notes = howpage.rebuild_command(infos, ledger, title=title, base_url="", repo_url=repo_url)
    words = [command, "--site-v2"]
    placeholders = list(notes)
    for flag, mark, note in FLAGS:
        location = paths.get(flag, OUTSIDE)
        if location != OUTSIDE and howpage.shown_exactly(location):
            words.extend((flag, howpage.powershell_literal(location)))
        else:
            words.extend((flag, mark))
            placeholders.append((mark, note))
    if howpage.shown_exactly(spot_ref):
        words.extend(("--spot-ref", howpage.powershell_literal(spot_ref)))
    else:
        words.extend(("--spot-ref", "<spot-ref>"))
        placeholders.append(("<spot-ref>", SPOT_REF_NOTE))
    line = " ".join(words)
    if redact(line) != line:
        line = words[0] + " --site-v2 " + " ".join(flag + " " + mark for flag, mark, _ in FLAGS) + " --spot-ref <spot-ref>"
        placeholders = [*notes, *((mark, note) for _, mark, note in FLAGS), ("<spot-ref>", SPOT_REF_NOTE)]
    return line, tuple(placeholders)


JUMPS = (
    ("rebuild", "Rebuild and check"),
    ("codespaces", "Try it in Codespaces"),
    ("method", "Method"),
    ("kiro-trail", "Kiro trail"),
    ("kiro-proofs", "Proof table"),
    ("pins", "Commit pins"),
    ("records", "Records"),
    ("privacy", "Privacy"),
    ("checksums", "File hashes"),
)
# The anchor of each record row: a fixed id of the builder for each exhibit role and guard side.
RECORD_IDS = {
    "self before": "rec-self-before",
    "self after": "rec-self-after",
    "self reviewer": "rec-self-reviewer",
    "self controls": "rec-self-controls",
    "cachetools tests": "rec-ct-tests",
    "cachetools reviewer 1": "rec-ct-reviewer-1",
    "cachetools reviewer 2": "rec-ct-reviewer-2",
}
GUARD_IDS = (("guard before", "rec-guard-before"), ("guard after", "rec-guard-after"))
GUARD_PIN_LABELS = ("Guard Drill before run, head commit", "Guard Drill after run, head commit")
COMMAND_LABEL = "The rebuild command, PowerShell"
CHECK_LABEL = "The check command, PowerShell"
METHOD_RULES = (
    ("CAUGHT", "On a test gate: a test failed on the planted change. On the reviewer gate: the agent flagged it and a Kiro hook proved that it opened the changed file."),
    ("ESCAPED", "Every test passed, or the reviewer let the change through. On a clean change, ESCAPED is the right answer."),
    ("DID_NOT_RUN", "The suite did not run to the end, ran no test, or the reply had no heartbeat. It is stated, never folded into a count."),
    ("HELD", "Guard Drill: the hook blocked the recorded payload. LET THROUGH: the hook let a forbidden action through."),
    ("ALLOWED", "Guard Drill: the control action, which the hook should let through, went through."),
)


def _list(items: Sequence[str]) -> str:
    return '<ul class="rr-files">' + "".join("<li><code>" + h(item) + "</code></li>" for item in items) + "</ul>"


def _jump() -> str:
    return '<div class="rr-jump" role="navigation" aria-label="' + h("On this page") + '"><ul>' + "".join(
        '<li><a href="' + link("", HOW_NAME, fragment) + '">' + h(label) + "</a></li>" for fragment, label in JUMPS
    ) + "</ul></div>"


def _cmd(command: str, label: str) -> str:
    return ('<div class="rr-cmd" role="region" tabindex="0" aria-label="' + h(label) + '"><p class="rr-cmd-head">' + h(SHELL_NAME)
            + "</p>" + pre(command, "rr-pre rr-cmd-pre") + "</div>")


SHELL_NAME = "PowerShell"


HOW_CHECK = (
    "It writes nothing and exits with code zero only when every file of the site is what the builder makes "
    "from the committed records. Its single quotes work in the shell of a codespace as they do in PowerShell."
)


def _codespaces() -> str:
    """The "Try it in Codespaces" section (Requirement 13.2): the steps in words, the two exact test
    commands and a link to the check command of this page. No absolute link: the button is in the README."""
    steps = "".join("<li>" + h(text) + "</li>" for text in livepage.CODESPACES_STEPS)
    commands = "".join("<li><p>" + h(what) + ".</p>" + pre(command, "rr-pre rr-cmd-pre") + "</li>"
                       for what, command in livepage.CODESPACES_COMMANDS)
    return "\n".join([
        '<section class="rr-section" id="codespaces" aria-labelledby="codespaces-h">',
        '<h2 id="codespaces-h">' + h("Try it in Codespaces") + "</h2>",
        "<p>" + h("A codespace is a ready Python environment in a browser tab. Nothing is installed on your machine. "
                  "The Open in Codespaces button is at the top of the README of the repository.") + "</p>",
        '<ol class="rr-steps">' + steps + "</ol>",
        '<ul class="rr-cmds">' + commands + "</ul>",
        "<p>" + h("Then run the check command in") + ' <a href="' + link("", HOW_NAME, "rebuild") + '">'
        + h("Rebuild and check") + "</a>. " + h(HOW_CHECK) + "</p>",
        "</section>",
    ])


def _trail(trail: Trail, ledger: NumberLedger) -> str:
    def folder(prefix: str, names: Sequence[str]) -> list[str]:
        return [f"{prefix}/{name}" for name in names]

    groups = (
        ("specs", ".kiro/specs", trail.specs, "spec folders"),
        ("steering files", ".kiro/steering", trail.steering, "steering files"),
        ("hooks", ".kiro/hooks", trail.hooks, "hook files"),
        ("custom agent", ".kiro/agents", trail.agents, "agent files"),
    )
    counts = [(label, ledger.count(len(names), source)) for label, _prefix, names, source in groups]
    strip = kpis([kpi(h(label), n) for label, n in counts], "The Kiro trail")
    lists = "".join(
        '<div class="rr-trail-group"><h3>' + n + " " + h(label) + "</h3>" + _list(folder(prefix, names)) + "</div>"
        for (label, prefix, names, _source), (_label, n) in zip(groups, counts)
    )
    return "\n".join([
        '<section class="rr-section" id="kiro-trail" aria-labelledby="trail-h">',
        '<h2 id="trail-h">' + h("The Kiro trail") + "</h2>",
        "<p>" + h(TRAIL_INTRO) + "</p>",
        strip,
        '<div class="rr-trail">' + lists + "</div>",
        '<div class="rr-powers"><p class="rr-eyebrow">' + h("The powers") + "</p><p>" + h(POWERS) + " "
        + h(trail.kiro_cli_version) + ". " + h("The trial notes say:") + " <q>" + h(trail.powers_trial) + "</q></p></div>",
        "</section>",
    ])


def _proofs(trail: Trail, repo_url: str | None) -> str:
    rows = []
    for row in trail.proofs:
        evidence = " ".join("<code>" + h(path) + "</code>" for path in row.evidence) if row.evidence else h("none yet")
        status = stamp("OPEN") if row.pending else '<span class="rr-stamp">' + h("in the repository") + "</span>"
        rows.append(
            "<tr>" + cell("Kiro feature", h(row.feature), header=True) + cell("How it is used", h(row.how))
            + cell("Evidence", evidence) + cell("Status", status) + "</tr>"
        )
    if repo_url is None:
        where = "<p>" + h("The Kiro feature table is in README.md at the root of the repository.") + "</p>"
    else:
        from redrabbit.report.shell import readme_url
        where = ("<p>" + h("The Kiro feature table is in the repository: ")
                 + '<a href="' + readme_url(repo_url) + '">' + h("README.md") + "</a></p>")
    return "\n".join([
        '<section class="rr-section" id="kiro-proofs" aria-labelledby="proofs-h">',
        '<h2 id="proofs-h">' + h("The Kiro proof table") + "</h2>",
        where,
        table(("Kiro feature", "How it is used", "Evidence", "Status"), rows, "The Kiro proof table"),
        "</section>",
    ])


def _pins(exhibit: Exhibit, trail: Trail, guard_commits: Sequence[str]) -> str:
    sources = {
        "self before": exhibit.before, "self after": exhibit.after, "self reviewer": exhibit.reviewer,
        "self controls": exhibit.controls, "cachetools tests": exhibit.ct_tests,
        "cachetools reviewer 1": exhibit.ct_reviewer_1, "cachetools reviewer 2": exhibit.ct_reviewer_2,
    }

    def row(label: str, commit: str) -> str:
        return "<tr>" + cell("What", h(label), header=True) + cell("Commit", '<code class="rr-hash">' + h(commit) + "</code>") + "</tr>"

    rows = [row(PIN_LABEL, trail.pin), row(AFTER_LABEL, trail.after_setup_commit)]
    for role, _digest in ROLE_DIGESTS:
        rows.append(row(role, sources[role].record.base_commit))
    for label, commit in zip(GUARD_PIN_LABELS, guard_commits):
        rows.append(row(label, commit))
    return "\n".join([
        '<section class="rr-section" id="pins" aria-labelledby="pins-h">',
        '<h2 id="pins-h">' + h("Commit pins") + "</h2><p>" + h(PINS_INTRO) + "</p>",
        table(("What", "Commit"), rows, "Commit pins"),
        "</section>",
    ])


def _records(exhibit: Exhibit, infos: Sequence[SourceInfo]) -> str:
    by_digest = {digest: role for role, digest in ROLE_DIGESTS}
    guards = iter(GUARD_IDS)
    rows = []
    for info in infos:
        role = by_digest.get(info.sha256) if info.kind == "drill" else None
        if role is not None:
            label, ident = role, RECORD_IDS[role]
        elif info.kind == "guard":
            label, ident = next(guards, ("guard", ""))
        else:
            label, ident = info.kind, ""
        where = info.name + ": " + OUTSIDE if info.location == OUTSIDE else info.location
        attr = f' id="{ident}"' if ident else ""
        rows.append(
            f"<tr{attr}>" + cell("Role", h(label), header=True) + cell("Kind", h(info.kind)) + cell("Run id", "<code>" + h(info.run_id) + "</code>")
            + cell("Hash", '<code class="rr-hash">' + h(info.sha256) + "</code>") + cell("File", "<code>" + h(where) + "</code>") + "</tr>"
        )
    return "\n".join([
        '<section class="rr-section" id="records" aria-labelledby="records-h">',
        '<h2 id="records-h">' + h("The records") + "</h2>",
        "<p>" + h(howpage.NUMBERS) + "</p>",
        table(("Role", "Kind", "Run id", "Hash", "File"), rows, "The records", cls="rr-table-wide"),
        _versions(exhibit),
        "</section>",
    ])


def _versions(exhibit: Exhibit) -> str:
    seen: list[tuple[str, str, str, str]] = []
    for source in (exhibit.before, exhibit.after, exhibit.reviewer, exhibit.controls, exhibit.ct_tests,
                   exhibit.ct_reviewer_1, exhibit.ct_reviewer_2):
        r = source.record
        key = (r.python_version, r.pytest_version, r.hypothesis_version, r.git_version)
        if key not in seen:
            seen.append(key)
    names = ("Python", "pytest", "Hypothesis", "Git")
    rows = ["<tr>" + "".join(cell(n, "<code>" + h(v) + "</code>") for n, v in zip(names, key)) + "</tr>" for key in seen]
    return "<h3>" + h("Versions") + "</h3>" + table(names, rows, "Versions")


def _files(hashes: Mapping[str, str]) -> str:
    rows = [
        "<tr>" + cell("File", "<code>" + h(name) + "</code>", header=True) + cell("Hash", '<code class="rr-hash">' + h(digest) + "</code>") + "</tr>"
        for name, digest in sorted(hashes.items(), key=lambda kv: kv[0].encode("utf-8"))
    ]
    return table(("File", "Hash"), rows, "The files of this site")


def build(exhibit: Exhibit, trail: Trail, infos: Sequence[SourceInfo], hashes: Mapping[str, str],
          repo_url: str | None, ledger: NumberLedger, *, title: str, paths: Mapping[str, str], spot_ref: str,
          guard_commits: Sequence[str] = (), redaction: bool = False) -> Page:
    """The Page ``how.html``. ``hashes`` holds every file of the Site but ``how.html`` and the manifest.

    ``redaction`` adds the link to ``redaction.html`` to the privacy section; it is off until that page is built."""
    command, placeholders = _command(infos, ledger, title=title, repo_url=repo_url, paths=paths, spot_ref=spot_ref)
    seed = ledger.count(SEED, "seed of the rounds")
    rules = [(stamp(word), h(text)) for word, text in METHOD_RULES]
    rules.append(('<span class="rr-stamp">' + h("Seed") + " " + seed + "</span>",
                  h(SEED_NOTE) + " " + h("The seed is") + " " + ledger.count(SEED, "seed of the rounds, method") + "."))
    out = [
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Reproduce") + "</p>",
        "<h1>" + h("How it's made") + "</h1>",
        '<p class="rr-sub">' + h(INTRO) + "</p>",
        _jump(),
        "</header>",
        '<section class="rr-section" id="rebuild" aria-labelledby="rebuild-h">',
        '<h2 id="rebuild-h">' + h("Rebuild it") + "</h2>",
        "<p>" + h(howpage.TEMPLATE_NOTE if placeholders else howpage.EXACT_NOTE) + "</p>",
        _cmd(command, COMMAND_LABEL),
        "<p>" + h(howpage.CHECK_NOTE) + "</p>",
        _cmd(command + " --check", CHECK_LABEL),
    ]
    if placeholders:
        out.append("<h3>" + h(howpage.PLACEHOLDERS_HEADING) + '</h3><dl class="rr-defs">')
        out.extend("<div><dt><code>" + h(mark) + "</code></dt><dd>" + h(note) + "</dd></div>" for mark, note in placeholders)
        out.append("</dl>")
    out.append("<p>" + h(GUARD_NOTE) + "</p>")
    out.append("</section>")
    out.append(_codespaces())
    out.append('<section class="rr-section" aria-labelledby="method-h"><h2 class="rr-sr" id="method-h">' + h("Method") + "</h2>"
               + method_box(h("How every verdict on this site is graded"), rules, fragment="method") + "</section>")
    out.append(_trail(trail, ledger))
    out.append(_proofs(trail, repo_url))
    out.append(_pins(exhibit, trail, guard_commits))
    out.append(_records(exhibit, infos))
    out.extend([
        '<section class="rr-section" id="privacy" aria-labelledby="privacy-h">',
        '<h2 id="privacy-h">' + h("Privacy") + "</h2>",
        "<p>" + h(howpage.PRIVACY) + "</p>",
        '<p class="rr-note">' + h(NO_LEDGER_NOTE) + "</p>",
        *([link_paragraph()] if redaction else []),
        "</section>",
        '<section class="rr-section" id="checksums" aria-labelledby="files-h">',
        '<h2 id="files-h">' + h("The files of this site") + "</h2>",
        "<p>" + h(howpage.HASH_NOTE) + "</p>",
        _files(hashes),
        "</section>",
    ])
    return Page(name=HOW_NAME, title=h("How it's made"), body="\n".join(out))
