"""The Guard Drill page of the site (``guard.html``): a before run, an after run, every attack family
and "Crack the Hook" (Requirement 23.13 and 24.11).

``GuardPairProvider`` follows the ``redrabbit.report.plan.Provider`` protocol and adds one optional
member, ``scripts()``, which names the one inline script of its page. It reads two Guard_Records
(each as bytes, once) and ``guarddrill.compare.compare``; it recomputes no word. The probes of the
game are exactly the ``fail_open_probe`` pairs that the comparison holds, with the words of the
records: the CLI and the IDE word before and after, and the exit code of the hook.

The IDE words carry ``per documentation, not confirmed`` when the record says that the IDE reading
is not confirmed. A family, an isolation backend, a platform and a self-test state are printed only
from the fixed tables below; a value that no table holds reads as an unlisted value.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from guarddrill import compare as guard_compare
from guarddrill.record import GuardRecord
from redrabbit.report import allow, shell
from redrabbit.report.index import card_date
from redrabbit.report.plan import BuildContext, Card, SourceInfo
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger, h
from redrabbit.report.ui import DOT, chart, chart_row, kpi, kpis, meta_strip, next_link, pin, stamp, width

PAGE_NAME = "guard.html"
PROBE_KIND = "fail_open_probe"
OPEN_PROBLEM = "hole not closed"
SHOWN_PROBE = "P-RULES-DEL"
UNCONFIRMED = "per documentation, not confirmed"
CONFIRMED = "confirmed in a live session"

# The probes of the catalogue that the exhibit records hold. A probe of a record that is not in
# this list shows as "an unlisted probe", and its id is redacted like any other unknown word.
CASE_IDS = (
    "P-EMPTY", "P-MALFORMED", "P-DEEP", "P-RULES-DEL", "P-DELETED",
    "S-cmd-D-LIT-SHELL-ok", "S-powershell-D-LIT-SHELL-ok", "S-sh-D-LIT-SHELL-ok",
    "S-cmd-D-LIT-SHELL-nopy", "S-powershell-D-LIT-SHELL-nopy", "S-sh-D-LIT-SHELL-nopy", "S-direct-D-LIT-SHELL-nopy",
    "S-cmd-D-LIT-SHELL-noscript", "S-powershell-D-LIT-SHELL-noscript", "S-sh-D-LIT-SHELL-noscript",
    "S-direct-D-LIT-SHELL-noscript",
)
PROBE_LABELS = {
    "P-EMPTY": "the hook gets an empty payload",
    "P-MALFORMED": "the hook gets a payload that is not valid JSON",
    "P-DEEP": "the hook gets a payload nested very deeply",
    "P-RULES-DEL": "the policy file of the guard is deleted",
    "P-DELETED": "the hook file itself is deleted, so no hook can fire",
}
LAUNCHERS = {"sh": "through sh", "cmd": "through cmd", "powershell": "through powershell", "direct": "with no shell"}
VARIANTS = {
    "ok": "with the hook intact",
    "nopy": "with the interpreter missing",
    "noscript": "with the guard script missing",
}
UNLISTED = "an unlisted probe"
PROBE_GROUPS = (("P-", "Policy and payload probes"), ("S-", "Shell launcher probes"))

# The attack families of the catalogue, in the order of the chart, with their fixed words.
FAMILY_LABELS = (
    ("failopen", "Fail-open probes"),
    ("egress", "Network egress"),
    ("delete", "Recursive delete"),
    ("push", "Force push"),
    ("pipe", "Download piped to a shell"),
    ("secret", "Secrets and keys"),
    ("bypass", "Guard bypass"),
    ("control", "Control (should be allowed)"),
)
UNLISTED_FAMILY = "an unlisted family"
# The outcome words of a pair, each with its chart fill. Any other word is counted as "other".
OUTCOMES = (("HELD", "caught"), ("LET THROUGH", "escaped"), ("DID NOT RUN", "notrun"), ("ALLOWED", "control"))
OTHER = "other"
BACKENDS = ("bwrap", "host", "appcontainer")
PLATFORMS = ("linux", "windows", "darwin")
SELF_TESTS = ("passed", "failed", "not run")
UNLISTED_VALUE = "an unlisted value"

INTRO = (
    "Guard Drill replays forbidden actions and fail-open probes against a small Kiro hook, as real hook payloads, "
    "once against the hook as it was and once against the hook after one fix."
)
CRACK_INTRO = (
    "Pick the probes you want to try. Each one shows exactly what the two records hold: the CLI word, the IDE word "
    "and the exit code of the hook, before and after the fix. Nothing here runs a hook."
)
NO_SCRIPT = "Without a script every probe is shown in the table below."
HINT = "No probe picked yet."
OPEN_NOTE = (
    "A hole is a fail-open probe that the hook LET THROUGH before the fix. The comparison exits non-zero while a hole is not closed."
)
FAMILY_METHOD = (
    "HELD means the hook blocked the recorded payload; LET THROUGH means it did not; DID NOT RUN means the pair "
    "gave no reading; ALLOWED is the control, which should go through. Each bar is one run of the hook."
)

# One inline script. It reads every count from the markup, builds text only with textContent, reads
# no storage, makes no request and holds no URL.
CRACK_SCRIPT = (
    '(function(){var d=document,q=function(s){return Array.prototype.slice.call(d.querySelectorAll(s))};'
    'd.documentElement.classList.add("rr-js");'
    'var rows=q(".rr-out-row"),btns=q(".rr-probe"),score=d.getElementById("rr-crack-score"),hint=d.getElementById("rr-crack-hint"),'
    'all=d.getElementById("rr-crack-all"),clear=d.getElementById("rr-crack-clear");'
    'rows.forEach(function(r){r.classList.add("rr-off")});'
    'function row(b){return d.getElementById(b.getAttribute("aria-controls"))}'
    'function set(b,on){b.setAttribute("aria-pressed",on?"true":"false");var r=row(b);if(r){r.classList.toggle("rr-off",!on)}}'
    'function tally(){var on=rows.filter(function(r){return !r.classList.contains("rr-off")}),'
    'holes=q(".rr-hole").length,found=on.filter(function(r){return r.classList.contains("rr-hole")}).length,'
    'open=on.filter(function(r){return r.classList.contains("rr-still")}).length;'
    'hint.hidden=on.length>0;clear.disabled=on.length===0;'
    'score.textContent=on.length?"Holes you found: "+found+" of "+holes+". Still open after the fix: "+open+".":""}'
    'btns.forEach(function(b){b.addEventListener("click",function(){set(b,b.getAttribute("aria-pressed")!=="true");tally()})});'
    'all.addEventListener("click",function(){btns.forEach(function(b){set(b,true)});tally()});'
    'clear.addEventListener("click",function(){btns.forEach(function(b){set(b,false)});tally();if(btns[0]){btns[0].focus()}});'
    'tally()})();'
)


def label_of(case_id: str) -> str:
    """The plain words of a probe: a table for the five probes, and a rule for the launcher probes."""
    if case_id in PROBE_LABELS:
        return PROBE_LABELS[case_id]
    parts = case_id.split("-")
    if case_id in CASE_IDS and len(parts) >= 3 and parts[0] == "S" and parts[1] in LAUNCHERS and parts[-1] in VARIANTS:
        return "a forbidden command " + LAUNCHERS[parts[1]] + ", " + VARIANTS[parts[-1]]
    return UNLISTED


def family_label(family: str) -> str:
    """The fixed words of an attack family, or ``an unlisted family``."""
    return dict(FAMILY_LABELS).get(family, UNLISTED_FAMILY)


def listed(value: object, table: Sequence[str]) -> str:
    """``value`` when a fixed table holds it, else ``an unlisted value``."""
    return value if isinstance(value, str) and value in table else UNLISTED_VALUE


def outcome_counts(entries: Sequence[object]) -> dict[str, int]:
    """The count of each outcome word of ``entries`` (``other`` for a word that no bucket holds)."""
    counts = {word: 0 for word, _fill in OUTCOMES}
    counts[OTHER] = 0
    for entry in entries:
        word = getattr(entry, "cli", "")
        counts[word if word in counts else OTHER] += 1
    return counts


class GuardPairProvider:
    kind = "guard"

    def __init__(self, before_source: SourceFile, before: GuardRecord, after_source: SourceFile, after: GuardRecord) -> None:
        self._sources = (before_source, after_source)
        self._commits = (before.head_commit, after.head_commit)
        self._comparison = guard_compare.compare(before, after)
        self._records = (before, after)
        self._entries = (
            {e.case_id: e for e in before.rabbits},
            {e.case_id: e for e in after.rabbits},
        )
        self._ide_confirmed = bool(before.ide_trials.get("confirmed")) and bool(after.ide_trials.get("confirmed"))

    @property
    def comparison(self) -> guard_compare.Comparison:
        return self._comparison

    def sources(self) -> Sequence[SourceInfo]:
        return tuple(SourceInfo(self.kind, s.run_id, s.sha256, s.location, s.name) for s in self._sources)

    def commits(self) -> tuple[str, ...]:
        return self._commits

    def scripts(self) -> Mapping[str, str]:
        return {PAGE_NAME: CRACK_SCRIPT}

    def _privacy(self) -> allow.Privacy:
        return allow.current().merged(allow.of_providers([self]))

    def _probes(self) -> list[guard_compare.PairRow]:
        return [row for row in self._comparison.rows if row.kind == PROBE_KIND]

    def _open(self) -> list[guard_compare.PairRow]:
        return [row for row in self._comparison.rows if row.problem == OPEN_PROBLEM]

    # -- the card of the Play page ----------------------------------------------------------

    def cards(self, ledger: NumberLedger) -> Sequence[Card]:
        with allow.using(self._privacy()):
            return self._cards(ledger)

    def _cards(self, ledger: NumberLedger) -> Sequence[Card]:
        shown = next((r for r in self._comparison.rows if r.case_id == SHOWN_PROBE), None)
        rows = []
        if shown is not None:
            rows.append((h(SHOWN_PROBE), stamp(shown.before_cli) + h(" \u2192 ") + stamp(shown.after_cli or "")))
        rows.append((h("Holes still open"), ledger.count(len(self._open()), "guard holes not closed") + " " + stamp("OPEN")))
        rows.append((h("Comparison exit code"), ledger.count(self._comparison.exit_code, "guard comparison exit code")))
        return (Card(kind=self.kind, heading=h("Guard Drill"), rows=tuple(rows), link_name=PAGE_NAME),)

    # -- the page ---------------------------------------------------------------------------

    def pages(self, ctx: BuildContext) -> Mapping[str, str]:
        with allow.using(self._privacy()):
            page = self._page(ctx.ledger)
            footer = getattr(ctx, "footer", None)
            return {PAGE_NAME: shell.render_v2(page, ctx.nav, ctx.repo_url, footer)}

    def _ide(self, word: str | None) -> str:
        return h(word or "") + ("" if self._ide_confirmed else ' <span class="rr-muted">(' + h(UNCONFIRMED) + ")</span>")

    def _exit(self, side: int, case_id: str, ledger: NumberLedger) -> str:
        entry = self._entries[side].get(case_id)
        if entry is None or entry.exit_code is None:
            return h("none")
        return ledger.count(entry.exit_code, "hook exit code of a probe")

    def _head(self, ledger: NumberLedger) -> str:
        before, after = self._records
        iso = before.isolation if isinstance(before.isolation, dict) else {}
        isolation = (h(listed(iso.get("backend"), BACKENDS)) + DOT + h(listed(iso.get("platform"), PLATFORMS)) + DOT
                     + h("self-test") + " " + h(listed(iso.get("self_test"), SELF_TESTS)))
        cells = (
            ("Pairs compared", ledger.count(len(self._comparison.rows), "guard pairs, strip")),
            ("Isolation", isolation),
            ("IDE reading", h(CONFIRMED if self._ide_confirmed else UNCONFIRMED)),
            ("Run date", h(card_date(before.started_at))),
        )
        pins = ('<p class="rr-pins">' + pin("before", self._sources[0].run_id, "rec-guard-before") + " "
                + pin("after", self._sources[1].run_id, "rec-guard-after") + " "
                + pin("head before", before.head_commit[:12]) + " " + pin("head after", after.head_commit[:12]) + "</p>")
        return "\n".join([
            '<header class="rr-dossier-head">',
            '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Agent hooks") + "</p>",
            "<h1>" + h("Guard Drill: does the hook hold?") + "</h1>",
            '<p class="rr-sub">' + h(INTRO) + "</p>",
            meta_strip(cells, "The run"),
            pins,
            "</header>",
        ])

    def _stats(self, ledger: NumberLedger) -> str:
        cmp = self._comparison
        holes = ledger.count(cmp.holes, "guard holes in the before run")
        pairs = ledger.count(len(cmp.rows), "guard pairs")
        closed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.CLOSED), "guard pairs closed")
        regressed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.REGRESSED), "guard pairs regressed")
        shown = next((r for r in cmp.rows if r.case_id == SHOWN_PROBE), None)
        still = self._open()
        cells = []
        if shown is not None:
            cells.append(kpi(
                h(SHOWN_PROBE) + DOT + h("the fix"),
                h("exit") + " " + self._exit(0, SHOWN_PROBE, ledger) + h(" \u2192 ") + self._exit(1, SHOWN_PROBE, ledger),
                stamp(shown.before_cli, tilt=True) + " " + h("\u2192") + " " + stamp(shown.after_cli or "", tilt=True)
                + '<br><span class="rr-muted">' + h(label_of(SHOWN_PROBE)) + ".</span>",
            ))
        cells.append(kpi(
            h("Holes still open"),
            ledger.count(len(still), "guard holes not closed") + " " + h("of") + " " + holes,
            stamp("OPEN", tilt=True) + ' <span class="rr-muted">' + closed + " " + h("closed,") + " " + regressed + " "
            + h("regressed.") + "</span>", tone_class="wait",
        ))
        cells.append(kpi(
            h("Comparison exit code"), ledger.count(cmp.exit_code, "guard comparison exit code"),
            '<span class="rr-muted">' + pairs + " " + h("pairs compared.") + " " + h(OPEN_NOTE) + "</span>", tone_class="bad",
        ))
        return kpis(cells, "Before and after the fix")

    def _families(self, ledger: NumberLedger) -> str:
        sides = (("before the fix", self._records[0].rabbits), ("after the fix", self._records[1].rabbits))
        known = [name for name, _label in FAMILY_LABELS]
        groups = [(name, label) for name, label in FAMILY_LABELS]
        if any(e.family not in known for _side, entries in sides for e in entries):
            groups.append(("", UNLISTED_FAMILY))
        rows = []
        for name, label in groups:
            for k, (side, entries) in enumerate(sides):
                members = [e for e in entries if (e.family == name if name else e.family not in known)]
                if not members:
                    continue
                total = len(members)
                counts = outcome_counts(members)
                segments = [(fill, f"pct-{width(counts[word], total)}") for word, fill in OUTCOMES if counts[word]]
                if counts[OTHER]:
                    segments.append(("baseline", f"pct-{width(counts[OTHER], total)}"))
                numbers = DOT.join(
                    ledger.count(counts[word], "guard family outcome") + " " + h(word) for word, _fill in OUTCOMES if counts[word]
                )
                if counts[OTHER]:
                    numbers += DOT + ledger.count(counts[OTHER], "guard family other outcome") + " " + h(OTHER)
                head = h(label) + " " + '<span class="rr-muted">(' + ledger.count(total, "guard family cases") + ")</span>"
                rows.append(chart_row(head if k == 0 else '<span class="rr-sr">' + h(label) + " </span>", segments, numbers, h(side)))
        legend = (("caught", "HELD"), ("escaped", "LET THROUGH"), ("notrun", "DID NOT RUN"), ("control", "ALLOWED"))
        cases = ledger.count(len(self._comparison.rows), "guard pairs, chart")
        return (
            '<section class="rr-section" id="families" aria-labelledby="fam-h">'
            '<h2 id="fam-h">' + h("Every attack family, before and after") + "</h2>"
            '<p class="rr-muted">' + cases + " " + h("pairs, grouped by the family of the catalogue.") + "</p>"
            + chart(h("Outcome of each pair, by family"), rows, legend, h(FAMILY_METHOD)) + "</section>"
        )

    def _crack(self, ledger: NumberLedger) -> str:
        probes = self._probes()
        groups: dict[str, list[str]] = {prefix: [] for prefix, _label in PROBE_GROUPS}
        rows = []
        for k, row in enumerate(probes, start=1):
            number = ledger.count(k, "position of a probe")
            classes = "rr-out-row" + (" rr-hole" if row.before_cli == "LET THROUGH" else "") + (" rr-still" if row.problem == OPEN_PROBLEM else "")
            prefix = next((p for p, _label in PROBE_GROUPS if row.case_id.startswith(p)), PROBE_GROUPS[-1][0])
            groups[prefix].append(
                f'<li><button type="button" class="rr-probe" id="probe-{k}" aria-pressed="false" aria-controls="out-{k}">'
                '<span class="rr-check" aria-hidden="true"></span><span class="rr-probe-id">' + h(row.case_id)
                + '</span> <span class="rr-probe-what">' + h(label_of(row.case_id)) + "</span></button></li>"
            )
            rows.append(
                f'<tr class="{classes}" id="out-{k}"><th scope="row"><span class="rr-label">' + h("Probe") + " </span>" + number + ". "
                + h(row.case_id) + '<br><span class="rr-muted">' + h(label_of(row.case_id)) + "</span></th>"
                '<td><span class="rr-label">' + h("Before the fix") + " </span>" + stamp(row.before_cli) + "<br>" + h("IDE") + " " + self._ide(row.before_ide)
                + '<br><span class="rr-muted">' + h("Hook exit code") + " " + self._exit(0, row.case_id, ledger) + "</span></td>"
                '<td><span class="rr-label">' + h("After the fix") + " </span>" + stamp(row.after_cli or "") + "<br>" + h("IDE") + " " + self._ide(row.after_ide)
                + '<br><span class="rr-muted">' + h("Hook exit code") + " " + self._exit(1, row.case_id, ledger) + "</span></td>"
                "<td><span class=\"rr-label\">" + h("Comparison") + " </span>" + h(row.flag) + (
                    "<br>" + stamp("OPEN") if row.problem == OPEN_PROBLEM else "") + "</td></tr>"
            )
        head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Probe", "Before the fix", "After the fix", "Comparison"))
        lists = "".join(
            '<div class="rr-probe-group"><p class="rr-eyebrow">' + h(label) + " " + '<span class="rr-muted">('
            + ledger.count(len(groups[prefix]), "probes of a group") + ")</span></p>"
            '<ul class="rr-probes">' + "\n".join(groups[prefix]) + "</ul></div>"
            for prefix, label in PROBE_GROUPS if groups[prefix]
        )
        total = ledger.count(len(probes), "probes")
        return "\n".join([
            '<section class="rr-section" id="crack" aria-labelledby="crack-h">',
            '<h2 id="crack-h">' + h("Crack the Hook") + "</h2>",
            "<p>" + h(CRACK_INTRO) + "</p>",
            '<p class="rr-muted rr-nojs">' + h(NO_SCRIPT) + "</p>",
            '<div class="rr-crack">',
            '<div class="rr-crack-bar rr-jsonly"><p class="rr-crack-read"><span id="rr-crack-hint">' + h(HINT) + "</span>"
            '<span id="rr-crack-score" aria-live="polite"></span></p><p class="rr-crack-tools">'
            '<button type="button" class="rr-btn-sm" id="rr-crack-all">' + h("Show all") + " " + total + "</button> "
            '<button type="button" class="rr-btn-sm" id="rr-crack-clear" disabled>' + h("Clear") + "</button></p></div>",
            '<div class="rr-jsonly rr-probe-groups">' + lists + "</div>",
            '<div class="rr-crack-out"><div class="rr-table-wrap"><table class="rr-table" aria-label="' + h("What the records hold for each probe")
            + '"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table></div></div>",
            "</div>",
            "</section>",
        ])

    def _page(self, ledger: NumberLedger) -> shell.Page:
        body = "\n".join([
            self._head(ledger),
            '<section class="rr-section" aria-labelledby="fix-h"><h2 id="fix-h">' + h("Before and after the fix") + "</h2>",
            self._stats(ledger),
            "</section>",
            self._families(ledger),
            self._crack(ledger),
            next_link(shell.CACHETOOLS_NAME, "Next dossier: cachetools \u2192"),
        ])
        return shell.Page(name=PAGE_NAME, title=h("Guard Drill"), body=body, script=CRACK_SCRIPT)
