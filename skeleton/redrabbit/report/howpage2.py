"""The how page of a v2 site (``how.html``): the rebuild command, the Kiro trail, the proof table, the pins.

The rebuild command is the one of ``howpage.rebuild_command`` with the v2 flags added, written for
PowerShell, exact or a labelled template (Property 14). The Kiro trail and the proof table are read
from the working tree by ``trail.py``. The authorship ledger of the project is private and is no
committed record, so this page does not show it.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from redrabbit.report import howpage
from redrabbit.report.exhibit import ROLE_DIGESTS, Exhibit
from redrabbit.report.plan import SourceInfo
from redrabbit.report.redact import redact
from redrabbit.report.rounds import SEED
from redrabbit.report.shell import HOW_NAME, Page
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger, h, pre
from redrabbit.report.trail import Trail
from redrabbit.report.ui import stamp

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


def _list(items: Sequence[str]) -> str:
    return '<ul class="rr-facts rr-cols">' + "".join("<li><code>" + h(item) + "</code></li>" for item in items) + "</ul>"


def _trail(trail: Trail, ledger: NumberLedger) -> str:
    def folder(prefix: str, names: Sequence[str]) -> list[str]:
        return [f"{prefix}/{name}" for name in names]

    specs = ledger.count(len(trail.specs), "spec folders")
    steering = ledger.count(len(trail.steering), "steering files")
    hooks = ledger.count(len(trail.hooks), "hook files")
    agents = ledger.count(len(trail.agents), "agent files")
    return "\n".join([
        "<h2>" + h("The Kiro trail") + "</h2>",
        "<p>" + h(TRAIL_INTRO) + "</p>",
        "<h3>" + specs + " " + h("specs") + "</h3>", _list(folder(".kiro/specs", trail.specs)),
        "<h3>" + steering + " " + h("steering files") + "</h3>", _list(folder(".kiro/steering", trail.steering)),
        "<h3>" + hooks + " " + h("hooks") + "</h3>", _list(folder(".kiro/hooks", trail.hooks)),
        "<h3>" + agents + " " + h("custom agent") + "</h3>", _list(folder(".kiro/agents", trail.agents)),
        "<h3>" + h("The powers") + "</h3>",
        "<p>" + h(POWERS) + " " + h(trail.kiro_cli_version) + ". " + h("The trial notes say:") + " <q>" + h(trail.powers_trial) + "</q></p>",
    ])


def _proofs(trail: Trail) -> str:
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Kiro feature", "How it is used", "Evidence", "Status"))
    rows = []
    for row in trail.proofs:
        evidence = " ".join("<code>" + h(path) + "</code>" for path in row.evidence) if row.evidence else h("none yet")
        status = stamp("OPEN") if row.pending else '<span class="rr-stamp">' + h("in the repository") + "</span>"
        rows.append(
            '<tr><th scope="row"><span class="rr-label">' + h("Kiro feature") + " </span>" + h(row.feature) + "</th>"
            '<td><span class="rr-label">' + h("How it is used") + " </span>" + h(row.how) + "</td>"
            '<td><span class="rr-label">' + h("Evidence") + " </span>" + evidence + "</td>"
            '<td><span class="rr-label">' + h("Status") + " </span>" + status + "</td></tr>"
        )
    return (
        "<h2>" + h("The Kiro proof table") + "</h2>"
        '<table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table>"
    )


def _pins(exhibit: Exhibit, trail: Trail, ledger: NumberLedger) -> str:
    roles = dict(ROLE_DIGESTS)
    sources = {
        "self before": exhibit.before, "self after": exhibit.after, "self reviewer": exhibit.reviewer,
        "self controls": exhibit.controls, "cachetools tests": exhibit.ct_tests,
        "cachetools reviewer 1": exhibit.ct_reviewer_1, "cachetools reviewer 2": exhibit.ct_reviewer_2,
    }
    rows = [
        '<tr><th scope="row">' + h(PIN_LABEL) + '</th><td><code class="rr-hash">' + h(trail.pin) + "</code></td></tr>",
        '<tr><th scope="row">' + h(AFTER_LABEL) + '</th><td><code class="rr-hash">' + h(trail.after_setup_commit) + "</code></td></tr>",
    ]
    for role in roles:
        rows.append(
            '<tr><th scope="row">' + h(role) + '</th><td><code class="rr-hash">' + h(sources[role].record.base_commit) + "</code></td></tr>"
        )
    return (
        "<h2>" + h("Commit pins") + "</h2><p>" + h(PINS_INTRO) + "</p>"
        '<table class="rr-table"><thead><tr><th scope="col">' + h("What") + '</th><th scope="col">' + h("Commit") + "</th></tr></thead>"
        "<tbody>\n" + "\n".join(rows) + "\n</tbody></table>"
    )


def _versions(exhibit: Exhibit) -> str:
    seen: list[tuple[str, str, str, str]] = []
    for source in (exhibit.before, exhibit.after, exhibit.reviewer, exhibit.controls, exhibit.ct_tests,
                   exhibit.ct_reviewer_1, exhibit.ct_reviewer_2):
        r = source.record
        key = (r.python_version, r.pytest_version, r.hypothesis_version, r.git_version)
        if key not in seen:
            seen.append(key)
    head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Python", "pytest", "Hypothesis", "Git"))
    rows = ["<tr>" + "".join("<td>" + h(v) + "</td>" for v in key) + "</tr>" for key in seen]
    return ("<h2>" + h("Versions") + '</h2><table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n"
            + "\n".join(rows) + "\n</tbody></table>")


def build(exhibit: Exhibit, trail: Trail, infos: Sequence[SourceInfo], hashes: Mapping[str, str],
          repo_url: str | None, ledger: NumberLedger, *, title: str, paths: Mapping[str, str], spot_ref: str) -> Page:
    """The Page ``how.html``. ``hashes`` holds every file of the Site but ``how.html`` and the manifest."""
    command, placeholders = _command(infos, ledger, title=title, repo_url=repo_url, paths=paths, spot_ref=spot_ref)
    out = [
        "<h1>" + h("How it's made") + "</h1>",
        '<p class="rr-sub">' + h(INTRO) + "</p>",
        "<h2>" + h("Rebuild it") + "</h2>",
        "<p>" + h(howpage.TEMPLATE_NOTE if placeholders else howpage.EXACT_NOTE) + "</p>",
        pre(command),
        "<p>" + h(howpage.CHECK_NOTE) + "</p>",
        pre(command + " --check"),
    ]
    if placeholders:
        out.append("<h3>" + h(howpage.PLACEHOLDERS_HEADING) + "</h3><ul>")
        out.extend("<li>" + h(mark) + ": " + h(note) + "</li>" for mark, note in placeholders)
        out.append("</ul>")
    out.append("<p>" + h(SEED_NOTE) + " " + h("The seed is") + " " + ledger.count(SEED, "seed of the rounds") + ".</p>")
    out.append("<p>" + h(GUARD_NOTE) + "</p>")
    out.append(_trail(trail, ledger))
    out.append(_proofs(trail))
    out.append(_pins(exhibit, trail, ledger))
    out.append("<h2>" + h("The records") + "</h2>")
    out.append(howpage._sources_table(infos))
    out.append(_versions(exhibit))
    out.append("<h2>" + h("Kiro features") + "</h2>")
    if repo_url is None:
        out.append("<p>" + h("The Kiro feature table is in README.md at the root of the repository.") + "</p>")
    else:
        from redrabbit.report.shell import readme_url
        out.append("<p>" + h("The Kiro feature table is in the repository: ")
                   + '<a href="' + readme_url(repo_url) + '">' + h("README.md") + "</a></p>")
    out.extend([
        "<h2>" + h("Privacy") + "</h2>",
        "<p>" + h(howpage.PRIVACY) + "</p>",
        '<p class="rr-note">' + h(NO_LEDGER_NOTE) + "</p>",
        "<h2>" + h("The files of this site") + "</h2>",
        "<p>" + h(howpage.HASH_NOTE) + "</p>",
        howpage._files_table(hashes),
    ])
    return Page(name=HOW_NAME, title=h("How it's made"), body="\n".join(out))
