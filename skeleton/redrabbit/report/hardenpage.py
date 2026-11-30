"""The hardener Page of one Harden_Record.

Every state word, failing proof, reason, proof result and run verdict is shown as the record
holds it. The page reads only what ``hardenread`` keeps: the private keys of the record
(``repo``, ``planter_out``, ``record_file``, prompts, usage and credit figures, launch
arguments) are not in the view, so none can be shown. The path of the proposed test diff is not
shown either.

The computed test diff is shown only when the text that the command read beside the record
has the sha256 that the record names (checked again here, so a caller cannot show a diff that
does not match). A record string reaches the markup through ``text.h``, ``text.pre`` and
``text.criterion`` only. Links to the map of the matching drill are built from positions with
``shell.link``; no record text is part of an href or an id.
"""

from __future__ import annotations

import hashlib

from redrabbit.report.drillpage import started_time
from redrabbit.report.hardenread import HardenView, HoleView
from redrabbit.report.plan import DrillSource, HardenSource
from redrabbit.report.shell import Page, link
from redrabbit.report.text import NumberLedger, criterion, h, pre

LEDE = (
    "Each section is one promise of the spec that a gate let a rabbit through. The hardener "
    "proposed a test for it and ran four proofs. The state and the proofs are the record's own words."
)
SIGN_OFF = (
    "CLOSED means that the four proofs passed on a machine. A person has not signed off on any "
    "proposed test: read the diff before you apply it."
)
DIFF_MISMATCH = "the diff file does not match the record"
NO_DIFF = "the record holds no proposed test diff for this promise"
NO_DRILL = "the drill record of this run was not given"
NO_ROW = "the drill record has no row for this promise"
NO_ESCAPE_CELL = "no cell of the examples or full gate holds an escaped rabbit for this promise"
LINK_HEADING = "Where the rabbit escaped"
LINK_GATES = ("examples", "full")  # the gate columns that a CLOSED promise back-links to

# The page of a drill is linked at its own cell ids, which ``drillpage`` writes.


def computed_diff(source: HardenSource, hole: HoleView) -> str | None:
    """The diff text of ``hole`` when it matches the record's ``diff.sha256``, else None."""
    if hole.diff_path is None or hole.diff_sha256 is None:
        return None
    text = source.diff_text_by_promise.get(hole.promise_id)
    if not isinstance(text, str):
        return None
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != hole.diff_sha256:
        return None
    return text


def _back_links(hole: HoleView, drill: DrillSource, base_url: str) -> str:
    """Links to the escaped cells of the promise's row (``examples`` or ``full``), and to the row."""
    name = f"map-{drill.n}.html"
    view = drill.view
    for r, row in enumerate(view.rows, start=1):
        if row.criterion_id != hole.promise_id:
            continue
        items: list[str] = []
        for c, gate in enumerate(view.columns, start=1):
            if gate in LINK_GATES and row.cells[c - 1].escaped > 0:
                items.append(
                    '<li><a href="' + link(base_url, name, f"cell-{r}-{c}") + '">'
                    + "<span>" + h(row.criterion_id) + "</span>, " + h(gate) + "</a></li>"
                )
        out = ['<h3>' + h(LINK_HEADING) + "</h3>"]
        if items:
            out += ["<ul>", *items, "</ul>"]
        else:
            out.append("<p>" + h(NO_ESCAPE_CELL) + "</p>")
        out.append('<p><a href="' + link(base_url, name, f"row-{r}") + '">' + h("The row of " + row.criterion_id)
                   + "</a></p>")
        return "\n".join(out)
    return "<p>" + h(NO_ROW) + "</p>"


def _fresh(hole: HoleView, ledger: NumberLedger) -> list[str]:
    out: list[str] = []
    for fresh in hole.fresh:
        out += [
            '<div class="rr-evidence">',
            "<h4>" + h(fresh.rabbit_id) + "</h4>",
            '<p class="rr-k">Claimed bug shape</p>',
            "<p>" + h(fresh.bug_shape) + "</p>",
            '<p class="rr-k">Clause the rabbit targets</p>',
            "<blockquote>" + criterion(fresh.quote) + "</blockquote>",
            '<p class="rr-k">Diff</p>',
            pre(fresh.diff),
            "<p>accepted: " + ("yes" if fresh.accepted else "no") + "; applied: "
            + ("yes" if fresh.applied else "no") + "</p>",
            '<p class="rr-k">Runs</p>',
        ]
        if fresh.runs:
            out.append("<ul>")
            for run in fresh.runs:
                out.append(
                    "<li>gate: <span>" + h(run.arm) + "</span>; seed: " + ledger.count(run.seed, "seed of a fresh run")
                    + "; verdict: <span>" + h(run.verdict) + "</span>; reason: " + h(run.reason) + "</li>"
                )
            out.append("</ul>")
        else:
            out.append("<p>no run is recorded</p>")
        out.append("</div>")
    return out


def _hole(source: HardenSource, hole: HoleView, index: int, drill: DrillSource | None, base_url: str,
          ledger: NumberLedger) -> str:
    out = [
        f'<section id="hole-{index}">',
        "<h2>" + h(hole.promise_id) + " - " + h(hole.state) + "</h2>",
        '<dl class="rr-meta">',
        "<div><dt>Promise</dt><dd>" + h(hole.promise_id) + "</dd></div>",
        "<div><dt>Position</dt><dd>" + ledger.count(hole.position, "position of a promise in the record") + "</dd></div>",
        "<div><dt>State</dt><dd>" + h(hole.state) + "</dd></div>",
        "</dl>",
    ]
    if hole.state == "NOT CLOSED":
        out.append("<p>failing proof: " + h(hole.failing_proof if hole.failing_proof is not None else "none") + "</p>")
    if hole.state == "NOT CLOSED" or hole.reason:
        out.append("<p>reason: " + h(hole.reason) + "</p>")
    out.append("<h3>Proofs</h3>")
    out.append("<dl>")
    for proof in hole.proofs:
        out.append("<dt>" + h(proof.name) + "</dt><dd>result: <span>" + h(proof.result)
                   + "</span>; reason: " + h(proof.reason) + "</dd>")
    out.append("</dl>")
    out.append("<h3>Proposed test</h3>")
    if hole.diff_path is None:
        out.append("<p>" + h(NO_DIFF) + "</p>")
    else:
        text = computed_diff(source, hole)
        out.append(pre(text) if text is not None else "<p>" + h(DIFF_MISMATCH) + "</p>")
    if hole.fresh:
        out.append("<h3>Fresh rabbits</h3>")
        out.extend(_fresh(hole, ledger))
    if hole.state == "CLOSED" and drill is not None:
        out.append(_back_links(hole, drill, base_url))
    out.append("</section>")
    return "\n".join(out)


def build(source: HardenSource, drill: DrillSource | None, base_url: str, ledger: NumberLedger) -> Page:
    """The Page ``harden-<n>.html``. ``drill`` is the DrillSource whose sha256 equals ``record_sha256``."""
    view: HardenView = source.view
    if drill is not None and drill.source.sha256 != view.record_sha256:
        raise ValueError("the hardener record_sha256 does not match the drill source")
    out = [
        "<h1>Hardener</h1>",
        '<p class="rr-lede">' + h(LEDE) + "</p>",
        '<dl class="rr-meta">',
        "<div><dt>Spec folder</dt><dd>" + h(view.spec_folder) + "</dd></div>",
        '<div><dt>Commit</dt><dd><code class="rr-hash">' + h(view.base_commit[:12]) + "</code></dd></div>",
        "<div><dt>Started</dt><dd>" + started_time(view.started_at) + "</dd></div>",
        "</dl>",
        "<p>" + h(SIGN_OFF) + "</p>",
    ]
    if drill is None:
        out.append("<p>" + h(NO_DRILL) + "</p>")
    for index, hole in enumerate(view.holes, start=1):
        out.append(_hole(source, hole, index, drill, base_url, ledger))
    return Page(
        name=f"harden-{source.n}.html",
        title=h("Hardener ") + ledger.count(source.n, "position of the --harden argument"),
        body="\n".join(out),
    )
