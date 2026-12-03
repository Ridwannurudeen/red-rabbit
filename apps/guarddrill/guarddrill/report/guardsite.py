"""The Guard Drill page of a v2 site (``guard.html``): a before run, an after run and "Crack the Hook".

``GuardPairProvider`` follows the ``redrabbit.report.plan.Provider`` protocol and adds one optional
member, ``scripts()``, which names the one inline script of its page. It reads two Guard_Records
(each as bytes, once) and ``guarddrill.compare.compare``; it recomputes no word. The probes of the
game are exactly the ``fail_open_probe`` pairs that the comparison holds, with the words of the
records: the CLI and the IDE word before and after, and the exit code of the hook.

The IDE words carry ``per documentation, not confirmed`` when the record says that the IDE reading
is not confirmed (Requirement 23.13).
"""

from __future__ import annotations

from typing import Mapping, Sequence

from guarddrill import compare as guard_compare
from guarddrill.record import GuardRecord
from redrabbit.report import allow, shell
from redrabbit.report.plan import BuildContext, Card, SourceInfo
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger, h
from redrabbit.report.ui import stamp

PAGE_NAME = "guard.html"
PROBE_KIND = "fail_open_probe"
OPEN_PROBLEM = "hole not closed"
SHOWN_PROBE = "P-RULES-DEL"
UNCONFIRMED = "per documentation, not confirmed"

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

# One inline script. It reads every count from the markup, builds text only with textContent, reads
# no storage, makes no request and holds no URL.
CRACK_SCRIPT = (
    '(function(){var d=document,q=function(s){return Array.prototype.slice.call(d.querySelectorAll(s))};'
    'd.documentElement.classList.add("rr-js");'
    'var rows=q(".rr-out-row"),btns=q(".rr-probe"),score=d.getElementById("rr-crack-score"),hint=d.getElementById("rr-crack-hint");'
    'rows.forEach(function(r){r.classList.add("rr-off")});'
    'function tally(){var on=rows.filter(function(r){return !r.classList.contains("rr-off")}),'
    'holes=q(".rr-hole").length,found=on.filter(function(r){return r.classList.contains("rr-hole")}).length,'
    'open=on.filter(function(r){return r.classList.contains("rr-still")}).length;'
    'hint.hidden=on.length>0;'
    'score.textContent=on.length?"Holes you found: "+found+" of "+holes+". Still open after the fix: "+open+".":""}'
    'btns.forEach(function(b,k){b.addEventListener("click",function(){'
    'var on=b.getAttribute("aria-pressed")!=="true";b.setAttribute("aria-pressed",on?"true":"false");'
    'rows[k].classList.toggle("rr-off",!on);tally()})});tally()})();'
)


def label_of(case_id: str) -> str:
    """The plain words of a probe: a table for the five probes, and a rule for the launcher probes."""
    if case_id in PROBE_LABELS:
        return PROBE_LABELS[case_id]
    parts = case_id.split("-")
    if case_id in CASE_IDS and len(parts) >= 3 and parts[0] == "S" and parts[1] in LAUNCHERS and parts[-1] in VARIANTS:
        return "a forbidden command " + LAUNCHERS[parts[1]] + ", " + VARIANTS[parts[-1]]
    return UNLISTED


class GuardPairProvider:
    kind = "guard"

    def __init__(self, before_source: SourceFile, before: GuardRecord, after_source: SourceFile, after: GuardRecord) -> None:
        self._sources = (before_source, after_source)
        self._commits = (before.head_commit, after.head_commit)
        self._comparison = guard_compare.compare(before, after)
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
            return {PAGE_NAME: shell.render_v2(page, ctx.nav, ctx.repo_url)}

    def _ide(self, word: str | None) -> str:
        return h(word or "") + ("" if self._ide_confirmed else ' <span class="rr-muted">(' + h(UNCONFIRMED) + ")</span>")

    def _exit(self, side: int, case_id: str, ledger: NumberLedger) -> str:
        entry = self._entries[side].get(case_id)
        if entry is None or entry.exit_code is None:
            return h("none")
        return ledger.count(entry.exit_code, "hook exit code of a probe")

    def _page(self, ledger: NumberLedger) -> shell.Page:
        cmp = self._comparison
        probes = self._probes()
        holes = ledger.count(cmp.holes, "guard holes in the before run")
        pairs = ledger.count(len(cmp.rows), "guard pairs")
        closed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.CLOSED), "guard pairs closed")
        regressed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.REGRESSED), "guard pairs regressed")
        shown = next((r for r in cmp.rows if r.case_id == SHOWN_PROBE), None)
        still = self._open()
        stats = ['<div class="rr-stats">']
        if shown is not None:
            stats.append(
                '<div class="rr-card"><p class="rr-eyebrow">' + h(SHOWN_PROBE) + "</p><p>" + h(label_of(SHOWN_PROBE)) + ".</p>"
                '<p>' + stamp(shown.before_cli, tilt=True) + " " + h("\u2192") + " " + stamp(shown.after_cli or "", tilt=True) + "</p>"
                "<p class=\"rr-muted\">" + h("Hook exit code") + " " + self._exit(0, SHOWN_PROBE, ledger) + h(" \u2192 ")
                + self._exit(1, SHOWN_PROBE, ledger) + "</p></div>"
            )
        stats.append(
            '<div class="rr-card"><p class="rr-eyebrow">' + h("Holes still open") + '</p><p class="rr-figure">'
            + ledger.count(len(still), "guard holes not closed") + " " + h("of") + " " + holes + "</p><p>" + stamp("OPEN", tilt=True)
            + ' <span class="rr-muted">' + closed + " " + h("closed,") + " " + regressed + " " + h("regressed.") + "</span></p></div>"
        )
        stats.append(
            '<div class="rr-card"><p class="rr-eyebrow">' + h("Comparison exit code") + '</p><p class="rr-figure">'
            + ledger.count(cmp.exit_code, "guard comparison exit code") + "</p><p class=\"rr-muted\">" + pairs + " " + h("pairs compared.") + " "
            + h(OPEN_NOTE) + "</p></div>"
        )
        stats.append("</div>")

        buttons, rows = [], []
        for k, row in enumerate(probes, start=1):
            number = ledger.count(k, "position of a probe")
            classes = "rr-out-row" + (" rr-hole" if row.before_cli == "LET THROUGH" else "") + (" rr-still" if row.problem == OPEN_PROBLEM else "")
            buttons.append(
                f'<li><button type="button" class="rr-probe" id="probe-{k}" aria-pressed="false" aria-controls="out-{k}">'
                "<span>" + h(row.case_id) + '</span> <span class="rr-probe-what">' + h(label_of(row.case_id)) + "</span></button></li>"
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
        crack = "\n".join([
            "<h2>" + h("Crack the Hook") + "</h2>",
            "<p>" + h(CRACK_INTRO) + "</p>",
            '<p class="rr-muted rr-nojs">' + h(NO_SCRIPT) + "</p>",
            '<div class="rr-crack">',
            '<div class="rr-jsonly"><p class="rr-eyebrow">' + h("Probes") + '</p><ul class="rr-probes">' + "\n".join(buttons) + "</ul></div>",
            '<div class="rr-crack-out"><p id="rr-crack-hint" class="rr-muted rr-jsonly">' + h(HINT) + "</p>",
            '<p class="rr-figure rr-jsonly" id="rr-crack-score" aria-live="polite"></p>',
            '<div class="rr-scroll"><table class="rr-table"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows)
            + "\n</tbody></table></div></div>",
            "</div>",
        ])
        body = "\n".join([
            "<h1>" + h("Guard Drill: does the hook hold?") + "</h1>",
            '<p class="rr-sub">' + h(INTRO) + "</p>",
            *stats,
            crack,
        ])
        return shell.Page(name=PAGE_NAME, title=h("Guard Drill"), body=body, script=CRACK_SCRIPT)
