"""Map cells and the Evidence_Block (task 2.1). Pure: no process, no file."""

from __future__ import annotations

from redrabbit.report.redact import redact

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import example, given, settings, strategies as st

from _report_site import (
    CALC_PATCH,
    drill_source,
    golden_drill_dict,
    plan_of,
    parsed,
    td_class,
    td_text,
)
from _report_strategies import hostile_text
from _report_support import answer_dict, answer_entry, code_rabbit_dict, make_drill_dict, parse_page
from redrabbit.mapview import (
    AnswerView,
    CellView,
    RabbitView,
    RowView,
    build_map_view,
    verdict_text,
)
from redrabbit.records import drill_record_from_dict
from redrabbit.report import build, cells, scan
from redrabbit.report.plan import SitePlan
from redrabbit.report import scan
from redrabbit.report import allow
from redrabbit.report.allow import EMPTY, Privacy
from redrabbit.report.text import NumberLedger, h


def _answer(verdict="CAUGHT", seed=0, reason="why", out="o", err="e", form=None, line=None):
    return AnswerView("r1", seed, verdict, reason, out, err, form, line)


def _rabbit(patch=CALC_PATCH, answers=None, rabbit_id="r1", description="add subtracts"):
    return RabbitView(rabbit_id, description, patch, tuple(answers if answers is not None else [_answer()]))


def _cell(*, caught=0, escaped=0, dnr=0, blocked=0, label="x", rabbits=(), note=""):
    return CellView(label, caught, escaped, dnr, tuple(rabbits), note=note, blocked_elsewhere=blocked)


def _row(cell, text="Add returns the sum.", cid="AC-1", not_tested=""):
    return RowView(cid, text, (cell,), not_tested=not_tested)


# ---------------------------------------------------------------------------
# The Evidence_Block
# ---------------------------------------------------------------------------


def test_evidence_parts_come_in_the_specified_order():
    html = cells.evidence(
        _rabbit(answers=[_answer("ESCAPED", 1, reason="all passed", form="marker", line="BLOCK x")]),
        "Add returns the sum.",
        "reviewer",
        "a = 2, b = 3"
    )
    order = [
        "<h3>r1</h3>",
        "Clause the rabbit targets",
        "<blockquote>Add returns the sum.</blockquote>",
        "Planted change",
        "add subtracts",
        "a = 2, b = 3",
        "Diff",
        '<pre class="rr-pre" role="region" aria-label="Diff, reviewer, r1">',
        "Gate answers",
        'class="rr-answer"',
        "gate: <span>reviewer</span>",
        "seed: 1",
        "verdict: ESCAPED",
        "reason: all passed",
        "reply form: marker",
        "reply line: BLOCK x",
        "stdout",
        "stderr",
    ]
    positions = [html.index(part) for part in order]
    assert positions == sorted(positions)
    assert 'class="rr-evidence"' in html and 'class="rr-k"' in html


def test_evidence_leaves_out_an_empty_situation_and_a_missing_reply():
    html = cells.evidence(_rabbit(), "clause", "examples", "")
    assert "reply form" not in html and "reply line" not in html
    assert html.index("Planted change") < html.index("add subtracts") < html.index("Diff")
    assert "situation" not in html.lower()


def test_evidence_diff_with_markup_characters_is_passive_text():
    patch = '--- a/x\n+++ b/x\n@@ -1 +1 @@\n-<script>alert("x")</script>\n+<img src=x onerror=y> & \'q\'\n'
    html = cells.evidence(
        _rabbit(patch=patch, answers=[_answer(out="<b>out</b>", err="</pre><script>e")]),
        "<i>clause</i>",
        "examples",
        "<u>sit</u>"
    )
    for raw in ("<script", "<img", "<b>", "<i>", "<u>", "</pre><script"):
        assert raw not in html
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert "&lt;img src=x onerror=y&gt; &amp; &#x27;q&#x27;" in html
    page = parse_page(html)
    assert [e.tag for e in page.elements if e.tag in ("script", "img", "b", "i", "u")] == []


def test_evidence_text_goes_through_redaction():
    html = cells.evidence(
        _rabbit(patch="+ C:\\Users\\alice\\x and a@b.co and https://a.b/c\n", answers=[_answer(out="/home/x/y")]),
        "clause",
        "examples",
        ""
    )
    assert "alice" not in html and "a@b.co" not in html and "/home/x" not in html
    assert "https://" not in html
    assert "&lt;path&gt;" in html and "&lt;email&gt;" in html


def test_a_synthetic_answer_shows_seed_none_and_the_recorded_reason():
    synthetic = AnswerView("r1", None, "DID_NOT_RUN", "no answer recorded", "", "", None, None)
    html = cells.evidence(_rabbit(answers=[synthetic]), "clause", "full", "")
    assert "gate: full; seed: none; verdict: DID_NOT_RUN" in parse_page(html).visible_text()
    assert "reason: no answer recorded" in html


def test_a_blocked_answer_reads_blocked_elsewhere_and_is_not_renamed():
    answer = _answer("BLOCKED_ELSEWHERE", reason="points away")
    html = cells.evidence(_rabbit(answers=[answer]), "clause", "reviewer", "")
    assert "verdict: BLOCKED ELSEWHERE" in html
    assert "BLOCKED_ELSEWHERE" not in html
    assert "verdict: CAUGHT" not in html and "verdict: DID_NOT_RUN" not in html


def test_an_unknown_verdict_word_is_shown_unchanged():
    html = cells.evidence(_rabbit(answers=[_answer("MAYBE")]), "clause", "examples", "")
    assert "verdict: MAYBE" in html
    assert verdict_text("MAYBE") == "MAYBE"


@pytest.mark.parametrize("gate", ["/", "a /"])
def test_an_answer_gate_cannot_fuse_with_its_template_semicolon(gate):
    html = cells.evidence(_rabbit(answers=[_answer(out="", err="")]), "clause", gate, "")
    # Under the allowlist a bare "/" is a path chunk and shows as <path> (Requirement 15.2).
    assert f"gate: {redact(gate)}; seed: 0; verdict: CAUGHT" in parse_page(html).visible_text()
    assert scan.violations({"map-1.html": html.encode("utf-8")}) == []


@pytest.mark.parametrize("rabbit_id", ["/", "a /"])
def test_a_pane_name_cannot_fuse_with_its_unique_suffix(rabbit_id):
    suffix = "cell 1-1, rabbit 1"
    html = cells.evidence(_rabbit(rabbit_id=rabbit_id, answers=[]), "clause", "examples", "", suffix=suffix)
    (pane,) = parse_page(html).tags("pre")
    # Under the allowlist a bare "/" is a path chunk and shows as <path> (Requirement 15.2).
    assert pane.attrs["aria-label"].startswith(f"Diff, examples, {redact(rabbit_id)}")
    assert pane.attrs["aria-label"].endswith(suffix)
    assert f"<h3>{h(rabbit_id)}</h3>" in html
    assert scan.violations({"map-1.html": html.encode("utf-8")}) == []


# ---------------------------------------------------------------------------
# The map cell
# ---------------------------------------------------------------------------


def _map_cell(cell, row=None, situations=None, gate="examples", r=1, c=1):
    row = row or _row(cell)
    return cells.map_cell(r, c, gate, row, cell, situations or {}, NumberLedger())


@pytest.mark.parametrize("criterion_id", ["/", "a /"])
def test_a_cell_criterion_cannot_fuse_with_its_template_comma(criterion_id):
    cell = _cell(label="NOT TESTED", note="no witness")
    html = _map_cell(cell, row=_row(cell, cid=criterion_id))
    # Under the allowlist a bare "/" is a path chunk and shows as <path> (Requirement 15.2).
    assert f"{redact(criterion_id)}, examples" in parse_page(html).visible_text()
    assert scan.violations({"map-1.html": html.encode("utf-8")}) == []


def test_cell_ids_class_and_leading_label():
    cell = _cell(caught=1, label="caught", rabbits=[_rabbit()])
    html = _map_cell(cell, r=2, c=3, gate="full")
    assert html.startswith('<td id="cell-2-3" class="rr-cell rr-cell--neutral"><span class="rr-label">full</span>')
    assert "data-label" not in html and "attr(" not in html
    assert '<details class="rr-verdict rr-verdict--caught"><summary id="cell-2-3-evidence"><span class="rr-pill">caught</span></summary>' in html


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        (dict(escaped=1, label="escaped"), "rr-cell--escaped"),
        (dict(caught=1, escaped=1, label="caught 1, escaped 1"), "rr-cell--escaped"),
        (dict(escaped=1, blocked=1, label="escaped 1, BLOCKED ELSEWHERE 1"), "rr-cell--escaped"),
        (dict(blocked=1, label="BLOCKED ELSEWHERE"), "rr-cell--neutral"),
        (dict(caught=1, blocked=1, label="caught 1, BLOCKED ELSEWHERE 1"), "rr-cell--neutral"),
        (dict(blocked=1, dnr=1, label="BLOCKED ELSEWHERE 1, did not run 1"), "rr-cell--neutral"),
        (dict(dnr=1, label="did not run"), "rr-cell--neutral"),
        (dict(caught=2, label="caught 2"), "rr-cell--neutral"),
        (dict(label="no rabbit"), "rr-cell--neutral"),
    ],
)
def test_the_accent_class_follows_the_escaped_count_only(kwargs, expected):
    assert cells.cell_class(_cell(**kwargs)) == expected
    html = _map_cell(_cell(**kwargs))
    assert f'class="rr-cell {expected}"' in html


def test_the_label_text_is_the_map_view_label_word_for_word():
    for label in ("caught 1, escaped 1", "BLOCKED ELSEWHERE", "BLOCKED ELSEWHERE 2, did not run 1", "weird label"):
        cell = _cell(label=label, rabbits=[_rabbit()])
        assert f'<summary id="cell-1-1-evidence"><span class="rr-pill">{h(label)}</span></summary>' in _map_cell(cell)


def test_a_cell_without_a_rabbit_holds_its_word_as_text_and_no_details():
    html = _map_cell(_cell(label="no rabbit"))
    assert "<details" not in html
    assert "no rabbit" in html


def test_an_empty_excerpt_is_one_line_and_never_an_empty_block():
    html = cells.evidence(_rabbit(answers=[_answer(out="", err="")]), "clause", "examples", "")
    assert '<p class="rr-k">stdout: empty</p>' in html and '<p class="rr-k">stderr: empty</p>' in html
    assert '<pre class="rr-pre"></pre>' not in html
    assert html.count('<pre class="rr-pre" role="region" aria-label="Diff, examples, r1">') == 1
    html = cells.evidence(_rabbit(answers=[_answer(out="3 passed", err="")]), "clause", "examples", "")
    assert '<p class="rr-k">stdout</p>\n<pre class="rr-pre" role="region" aria-label="stdout, examples, r1 , answer 1">3 passed</pre>' in html
    assert '<p class="rr-k">stderr: empty</p>' in html


def test_short_evidence_panes_have_contextual_names_and_no_scroll_tab_stops():
    html = cells.evidence(_rabbit(answers=[_answer(out="long output", err="long error")]), "clause", "examples", "")
    page = parse_page(html)
    assert [e.attrs for e in page.tags("pre")] == [
        {"class": "rr-pre", "role": "region", "aria-label": label}
        for label in ("Diff, examples, r1", "stdout, examples, r1 , answer 1", "stderr, examples, r1 , answer 1")
    ]
    for label in ("Diff", "stdout", "stderr"):
        assert '<p class="rr-k">' + label + '</p>' in html
    assert "long output" in html and "long error" in html


def test_every_pane_name_identifies_its_cell_rabbit_and_answer_uniquely():
    page = parse_page(_map_page_html(golden_drill_dict()))
    labels = [e.attrs["aria-label"] for e in page.tags("pre")]
    assert len(labels) == len(set(labels))
    assert any("AC-1" in label and "examples" in label and "r1" in label for label in labels)


def test_redaction_cannot_consume_the_renderer_generated_unique_pane_suffix():
    cid = "credits(1 of 2"
    d = make_drill_dict(
        criteria=((cid, "A promise"),),
        rabbits=[code_rabbit_dict(promise_id=cid)],
        answers=[answer_entry("r1", gate, 0, answer_dict("CAUGHT", gate, 0)) for gate in ("a)", "b)")],
    )
    labels = [pane.attrs["aria-label"] for pane in parse_page(_map_page_html(d)).tags("pre")]
    assert len(labels) == 2 and len(set(labels)) == 2
    assert labels == [f"Diff, <redacted> , cell 1-{column}, rabbit 1" for column in (1, 2)]


def test_credit_context_keeps_distinct_stream_names_and_generated_suffixes():
    gates = ("Credits (1 of 2)", "remainingCredits")
    d = make_drill_dict(
        rabbits=[code_rabbit_dict()],
        answers=[answer_entry("r1", gate, 0, answer_dict(
            "CAUGHT", gate, 0, stdout_excerpt="output", stderr_excerpt="error"
        )) for gate in gates],
    )
    plan = plan_of(d)
    files = build.build_site(plan).files
    assert scan.violations(files, privacy=build.site_privacy(plan)) == []
    labels = [pane.attrs["aria-label"] for pane in parse_page(files["map-1.html"].decode("utf-8")).tags("pre")]
    assert len(labels) == len(set(labels)) == 6
    assert labels == [
        f"{stream}, <redacted> , cell 1-{column}, rabbit 1" + (", answer 1" if stream != "Diff" else "")
        for column in (1, 2) for stream in ("Diff", "stdout", "stderr")
    ]


@pytest.mark.parametrize("lines, focusable", [(1, False), (10, False), (11, True), (25, True)])
@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_only_panes_guaranteed_to_overflow_have_a_tab_stop(lines, focusable, newline):
    excerpt = newline.join("x" for _ in range(lines))
    html = cells.evidence(_rabbit(patch=excerpt, answers=[_answer(out=excerpt, err=excerpt)]), "clause", "examples", "")
    panes = parse_page(html).tags("pre")
    assert len(panes) == 3
    if newline == "\r":
        # A lone CR is no line break under the allowlist (Requirement 15.1): it is a character of
        # the chunk it touches, which becomes <redacted>, so the excerpt is one line.
        focusable = False
    for pane in panes:
        assert (pane.attrs.get("tabindex") == "0") is focusable
        assert ("rr-pre--scroll" in pane.attrs["class"].split()) is focusable
    assert "(scroll)" not in html


def test_a_single_long_line_uses_native_overflow_focus_instead_of_a_fixed_tab_stop():
    html = cells.evidence(_rabbit(patch="x" * 4000, answers=[_answer(out="y" * 4000, err="")]), "clause", "examples", "")
    assert all("tabindex" not in pane.attrs for pane in parse_page(html).tags("pre"))


def test_preserved_trailing_blank_lines_count_toward_the_scroll_bound():
    html = cells.evidence(_rabbit(patch="x" + "\n" * 100, answers=[]), "clause", "examples", "")
    (pane,) = parse_page(html).tags("pre")
    assert pane.attrs.get("tabindex") == "0"
    assert "rr-pre--scroll" in pane.attrs["class"].split()


@pytest.mark.parametrize(
    "kwargs, form",
    [
        (dict(escaped=1, label="escaped"), "rr-verdict"),
        (dict(caught=1, escaped=1, label="caught 1, escaped 1"), "rr-verdict"),
        (dict(caught=2, label="caught 2"), "rr-verdict rr-verdict--caught"),
        (dict(caught=1, blocked=1, label="caught 1, BLOCKED ELSEWHERE 1"), "rr-verdict"),
        (dict(caught=1, dnr=1, label="caught 1, did not run 1"), "rr-verdict"),
        (dict(blocked=1, label="BLOCKED ELSEWHERE"), "rr-verdict rr-verdict--blocked"),
        (dict(blocked=1, dnr=1, label="BLOCKED ELSEWHERE 1, did not run 1"), "rr-verdict rr-verdict--blocked"),
        (dict(dnr=1, label="did not run"), "rr-verdict rr-verdict--idle"),
        (dict(label="no rabbit"), "rr-verdict rr-verdict--quiet"),
        (dict(label="NOT TESTED", note="no witness"), "rr-verdict rr-verdict--quiet"),
    ],
)
def test_the_form_of_a_verdict_follows_the_counts_and_keeps_the_word(kwargs, form):
    cell = _cell(**kwargs)
    assert cells.verdict_class(cell) == form
    html = _map_cell(cell)
    if kwargs.get("note"):
        assert f'<details class="{form}"><summary id="cell-1-1-evidence"><span class="rr-pill">{h(cell.label)}</span></summary>' in html
    else:
        assert f'<p class="{form}">{h(cell.label)}</p>' in html


def test_only_an_escape_takes_no_neutral_form_of_its_own():
    """The accent of an escape comes from its cell class; no neutral form is ever added to it."""
    for kwargs in (dict(escaped=1), dict(escaped=2, caught=1, blocked=1, dnr=1)):
        assert cells.verdict_class(_cell(**kwargs)) == "rr-verdict"
        assert cells.cell_class(_cell(**kwargs)) == cells.ACCENT


def test_a_blocked_only_cell_does_not_read_as_caught_or_did_not_run():
    cell = _cell(blocked=1, label="BLOCKED ELSEWHERE", rabbits=[_rabbit(answers=[_answer("BLOCKED_ELSEWHERE")])])
    html = _map_cell(cell)
    assert '<summary id="cell-1-1-evidence"><span class="rr-pill">BLOCKED ELSEWHERE</span></summary>' in html
    assert "caught" not in html.lower().replace("clause it breaks", "")
    assert "did not run" not in html.lower()
    assert "rr-cell--neutral" in html


def test_a_stand_in_cell_with_a_note_shows_the_note_and_a_row_with_not_tested_shows_it():
    cell = SimpleNamespace(label="NOT TESTED", caught=0, escaped=0, did_not_run=0, blocked_elsewhere=0,
                           rabbits=(), note="no witness <b>x</b>")
    row = SimpleNamespace(criterion_id="AC-3", text="Multiply.", cells=(cell,), not_tested="no witness <b>x</b>")
    html = cells.map_cell(1, 1, "examples", row, cell, {}, NumberLedger())
    assert "NOT TESTED" in html and "reason: no witness &lt;b&gt;x&lt;/b&gt;" in html
    assert "<b>" not in html
    row_html = cells.criterion_cell(row)
    assert "no witness &lt;b&gt;x&lt;/b&gt;" in row_html and "<b>" not in row_html


def test_a_stand_in_view_without_the_planter_fields_still_builds():
    cell = SimpleNamespace(label="no rabbit", caught=0, escaped=0, did_not_run=0, rabbits=())
    row = SimpleNamespace(criterion_id="AC-1", text="Add.", cells=(cell,))
    html = cells.map_cell(1, 1, "examples", row, cell, {}, NumberLedger())
    assert "no rabbit" in html and "reason:" not in html
    assert cells.criterion_cell(row).count("reason:") == 0


def test_the_cell_registers_its_counts_in_the_ledger():
    ledger = NumberLedger()
    cell = _cell(caught=2, escaped=1, label="caught 2, escaped 1", rabbits=[_rabbit()])
    cells.map_cell(1, 1, "examples", _row(cell), cell, {}, ledger)
    assert {n for n, _ in ledger.entries()} >= {2, 1}


# ---------------------------------------------------------------------------
# Whole rows from records
# ---------------------------------------------------------------------------


def _map_page_html(d: dict) -> str:
    src = drill_source(d)
    files = build.build_site(SitePlan(title="T", drills=(src,)))
    return files.files["map-1.html"].decode("utf-8")


@pytest.mark.parametrize("signoff_text, signed", [
    ("", False),
    ("r1: real bug, 2026-11-29, Maintainer", True),
    ("- r1: real bug, 2026-11-29, MAINTAINER  ", True),
    ("r1: equivalent mutant, 2026-11-29, Maintainer", False),
    ("r1: wrong clause, 2026-11-29, Maintainer", False),
    ("r1: real bug, 2026-11-29, someone else", False),
    ("r1: real bug, Maintainer", False),
    ("other: real bug, 2026-11-29, Maintainer", False),
    ("r1: real bug, 2026-11-29, Maintainer\nr1: equivalent mutant, 2026-11-29, Maintainer", False),
    ("r1: real bug, 2026-11-29, Maintainer" + " " * 4096, False),
    (None, False),
    ({"r1": "real bug"}, False),
])
def test_report_cells_only_claim_a_bug_with_the_rabbits_signoff(signoff_text, signed):
    d = make_drill_dict()
    d["signoff_text"] = signoff_text
    html = _map_page_html(d)
    assert ("Clause it breaks" in html) is signed
    assert ("The planted change got through." in html) is signed
    assert ("Clause the rabbit targets" in html) is not signed
    assert "The gate passed the rabbit." in html
    assert "so the gate kept the promise" not in html


def test_a_signoff_never_certifies_a_different_rabbit_in_a_mixed_cell():
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1"), code_rabbit_dict("r2", "AC-1")],
        answers=[answer_entry(rid, "examples", 0, answer_dict("ESCAPED", "examples", 0))
                 for rid in ("r1", "r2")],
        signoff_text="r1: real bug, 2026-11-29, Maintainer",
    )
    html = _map_page_html(d)
    signed, unsigned = html.split("<h3>r1</h3>")[1].split("<h3>r2</h3>")
    assert "Clause it breaks" in signed
    assert "Clause the rabbit targets" in unsigned
    assert "The planted change got through." not in html


def test_site_wording_only_claims_unsigned_candidates():
    from _report_g3 import g3_plan

    files = build.build_site(g3_plan()).files
    for name in ("index.html", "how.html", "spot.html", "harden-1.html"):
        html = files[name].decode("utf-8")
        assert "known bug" not in html and "known bugs" not in html
        assert "Clause it breaks" not in html
    assert "<dt>Promises</dt>" in files["index.html"].decode("utf-8")
    spot = files["spot.html"].decode("utf-8")
    assert "Clause the rabbit targets" in spot and "Planted change" in spot
    assert "What the planted change targets" in spot and "Claimed bug shape" not in spot
    harden = files["harden-1.html"].decode("utf-8")
    assert "Clause the rabbit targets" in harden and "Claimed bug shape" in harden


def test_spot_wording_calls_every_rabbit_a_planted_change_even_with_a_signoff():
    from _report_g3 import rounds_of, spot_drill_dict
    from redrabbit.report import spotpage
    from redrabbit.report.plan import SpotInput

    d = spot_drill_dict()
    d["signoff_text"] = "r1: real bug, 2026-11-29, Maintainer"
    page = spotpage.build(SpotInput(1, rounds_of(d)), drill_source(d), NumberLedger())
    first, second = page.body.split('<section id="round-1">')[1].split('<section id="round-2">')
    for section in (first, second):
        assert "Planted change" in section and "What the planted change targets" in section
        assert "Clause the rabbit targets" in section
        assert "Clause it breaks" not in section and "Claimed bug shape" not in section


def test_committed_unsigned_exhibit_still_renders_with_observation_wording():
    path = Path(__file__).resolve().parents[2] / "apps/line/acceptance-sample-b/drill-record.json"
    raw = path.read_bytes()
    record = json.loads(raw)
    html = _map_page_html(record)
    assert "Promise map" in html and "Clause the rabbit targets" in html
    assert "Clause it breaks" not in html and "The planted change got through." not in html
    assert path.read_bytes() == raw


def test_a_rabbit_in_the_not_in_spec_row_quotes_not_in_spec_as_its_clause():
    d = golden_drill_dict()
    html = _map_page_html(d)
    row = html[html.index('id="row-4"'):]
    assert "(not in spec)" in row
    assert "<blockquote>(not in spec)</blockquote>" in row
    # the situation of a rabbit comes from the record, by rabbit id
    assert "a = 2, b = 3" in html


def test_every_gate_cell_of_a_row_carries_its_gate_label_and_word():
    html = _map_page_html(golden_drill_dict())
    for c, gate in enumerate(("examples", "full", "reviewer"), start=1):
        text = td_text(html, f"cell-1-{c}")
        assert text.startswith(gate)
    assert td_text(html, "cell-3-1").startswith("examples NOT TESTED")
    assert "no witness test could be written" in td_text(html, "cell-3-1")


def test_blocked_elsewhere_mixed_and_no_rabbit_cells_keep_their_classes_on_a_page():
    html = _map_page_html(golden_drill_dict())
    # AC-1 examples: r1 ESCAPED + r2 CAUGHT -> mixed with an escape -> accent
    assert td_class(html, "cell-1-1") == "rr-cell rr-cell--escaped"
    # AC-1 full: caught twice -> neutral
    assert td_class(html, "cell-1-2") == "rr-cell rr-cell--neutral"
    # AC-1 reviewer: BLOCKED_ELSEWHERE + DID_NOT_RUN -> neutral, never accent
    assert td_class(html, "cell-1-3") == "rr-cell rr-cell--neutral"
    assert "BLOCKED ELSEWHERE 1, did not run 1" in td_text(html, "cell-1-3")
    # AC-3: not tested -> neutral
    assert td_class(html, "cell-3-2") == "rr-cell rr-cell--neutral"


def test_a_missing_answer_shows_the_synthetic_did_not_run_answer():
    html = _map_page_html(golden_drill_dict())
    # AC-2 on gate full: r3 has no answer there
    text = td_text(html, "cell-2-2")
    assert "did not run" in text
    assert "no answer recorded" in text and "seed: none" in text


def test_an_unknown_gate_is_a_column_after_the_known_ones():
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1")],
        answers=[
            answer_entry("r1", "zeta", 0, answer_dict("CAUGHT", "zeta", 0)),
            answer_entry("r1", "examples", 0, answer_dict("ESCAPED", "examples", 0)),
        ],
    )
    assert build_map_view(drill_record_from_dict(json.loads(json.dumps(d)))).columns == (
        "examples",
        "zeta",
    )
    html = _map_page_html(d)
    assert html.index("<th scope=\"col\">examples</th>") < html.index("<th scope=\"col\">zeta</th>")
    assert td_text(html, "cell-1-2").startswith("zeta caught")


def test_parsed_page_has_one_details_per_cell_with_a_rabbit():
    src = drill_source(golden_drill_dict())
    page = parsed(build.build_site(SitePlan(title="T", drills=(src,))), "map-1.html")
    # four rows of three gates: every cell holds a rabbit or a NOT TESTED note
    assert len(page.tags("details")) == 12
    assert len(page.tags("summary")) == 12
    assert len([e for e in page.tags("td") if str(e.attrs.get("id", "")).startswith("cell-")]) == 12
    assert len([e for e in page.tags("summary") if str(e.attrs.get("id", "")).endswith("-evidence")]) == 12


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): the criterion text shows **strong** and `code`
# ---------------------------------------------------------------------------


def _criterion_html(text: str) -> str:
    """The rendered criterion of a row: the markup between the ``<p>`` and ``</p>`` of its text cell."""
    html = cells.criterion_cell(_row(_cell(label="no rabbit"), text=text))
    start = html.index("<p>") + len("<p>")
    return html[start:html.index("</p>\n</td>", start)]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("**Success path**: returns", "<strong>Success path</strong>: returns"),
        ("calls `retry_call` once", "calls <code>retry_call</code> once"),
        ("**use `fn` here**", "<strong>use <code>fn</code> here</strong>"),
        ("delay `base * 2**(k-1)` capped", "delay <code>base * 2**(k-1)</code> capped"),
        ("``a `b` c``", "<code>a `b` c</code>"),
        ("`` `x` ``", "<code>`x`</code>"),
        ("``  x  ``", "<code> x </code>"),
        ("``   ``", "<code>   </code>"),
        ("``a\r\nb``", "<code>a b</code>"),
        (
            "1. **[AC-1] Success path** \u2014 When `fn` returns a value, `retry_call` returns it.",
            "1. <strong>[AC-1] Success path</strong> \u2014 When <code>fn</code> returns a value, "
            "<code>retry_call</code> returns it.",
        ),
        ("**a** and **b**", "<strong>a</strong> and <strong>b</strong>"),
        ("`<b>` & **x < y**", "<code>&lt;b&gt;</code> &amp; <strong>x &lt; y</strong>"),
    ],
)
def test_a_criterion_shows_strong_and_inline_code(text, expected):
    assert _criterion_html(text) == expected


@pytest.mark.parametrize(
    "text",
    ["**unclosed", "`unclosed", "a ** b ** c", "****", "**", "** x**", "**x **", "``a`", "a*b*c", "_a_ and __b__"],
)
def test_a_malformed_or_unsupported_delimiter_is_shown_as_text(text):
    assert _criterion_html(text) == h(text)


def test_raw_html_a_link_an_image_and_a_script_in_a_criterion_stay_text():
    text = '<b>x</b> [a](https://x.example/y) ![i](x.png) <https://x.example> <script>alert(1)</script> **y**'
    html = _criterion_html(text)
    page = parse_page(html)
    assert [e.tag for e in page.elements] == ["strong"]
    assert all(e.attrs == {} for e in page.elements)
    assert "https://" not in html and "<b>" not in html and "<script" not in html
    assert html.endswith("<strong>y</strong>")


def _strict_html(text: str) -> str:
    """``_criterion_html`` under a strict Privacy_Record: only the wordlist and the Python words pass."""
    with allow.using(Privacy()):
        return _criterion_html(text)


def test_the_whole_criterion_is_redacted_before_its_spans_are_read():
    assert _strict_html("open `C:\\Users\\alice\\x` now") == "open <code>&lt;path&gt;</code> now"
    assert _strict_html("open `/home/alice/x` now") == "open <code>&lt;path&gt;</code> now"
    assert _strict_html("mail **alice@example.com**") == "mail <strong>&lt;email&gt;</strong>"


@pytest.mark.parametrize(
    "text, hidden",
    [
        ("**C:**\\Users\\alice\\x", "alice"),
        ("`C:`\\Users\\alice", "alice"),
        ("a**@**example.com", "example.com"),
        ("~`/`alice", "alice"),
        ("https:**//**x.example", "https://"),  # a URL is defused (Requirement 15.10), not removed
    ],
)
def test_a_delimiter_cannot_split_private_text_out_of_redaction(text, hidden):
    html = _strict_html(text)
    visible = parse_page(html).visible_text()
    assert hidden not in visible and hidden not in html
    assert "<strong>" not in html and "<code>" not in html
    assert "https://" not in visible


def test_a_chunk_that_a_strong_span_holds_whole_is_redacted_inside_the_markup():
    assert _strict_html("**/opt/alice**") == "<strong>&lt;path&gt;</strong>"


@pytest.mark.parametrize("text", [
    "/home/`zqx`/notes.txt",
    "C:\\Users\\`zqx`\\notes.txt",
    "~/`zqx`",
    "/srv/`zqx`",
    "/home/`Alice Person`/private.txt",
    "C:\\Users\\`Alice Person`\\private.txt",
    "/home/`Alice Person`/`Other Person`/private.txt",
    '"`/home/Alice` zqx/private.json"',
    "\u201c`C:\\Users\\Alice` zqx\\private.json\u201d",
])
def test_code_inside_a_path_cannot_hide_a_part_of_it(text):
    """The spans are read from the raw text, and the whole visible text is redacted as well: when the two
    disagree the result is the plain redacted text, and a part of a path is never shown."""
    html = _strict_html(text)
    visible = parse_page(html).visible_text()
    for word in ("zqx", "Alice", "Person", "Other", "private", "notes", "srv", "Users", "home"):
        assert word not in visible and word not in html, (text, html)
    assert not any(ch in visible for ch in "/\\~")


@pytest.mark.parametrize("connector", ["and", "or", "to", "THEN"])
def test_a_path_with_spaces_is_cut_at_each_space_and_the_connector_stays(connector):
    html = _strict_html("`` /home/Alice Person/x " + connector + " /home/Other Person/y ``")
    assert html == "<code>&lt;path&gt; &lt;path&gt; " + connector + " &lt;path&gt; &lt;path&gt;</code>"


@pytest.mark.parametrize("mark", ["\u0600", "\u200b", "\u2800", "\U00013430", "\u0890", "\ufeff"])
def test_a_chunk_with_an_invisible_or_format_character_is_redacted_whole(mark):
    """No table of invisible characters is kept: a character that is not on the list redacts its chunk."""
    html = _strict_html("see zqx" + mark + "secret now")
    assert html == "see &lt;redacted&gt; now"


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_a_web_address_in_a_criterion_is_a_path_and_never_a_link(scheme):
    html = _strict_html("**open** " + scheme + "://x.example/y now")
    assert html == "<strong>open</strong> &lt;path&gt; now"


def test_the_evidence_clause_renders_the_criterion_spans():
    html = cells.evidence(_rabbit(), "**Add** returns `a + b`.", "examples", "")
    assert "<blockquote><strong>Add</strong> returns <code>a + b</code>.</blockquote>" in html


def test_a_criterion_on_the_map_page_keeps_its_ids_counts_and_evidence():
    d = golden_drill_dict()
    d["criteria"][0]["text"] = "Add returns **the sum** of `a` and `b`."
    html = _map_page_html(d)
    row = html[html.index('id="row-1"'):html.index('id="row-2"')]
    assert "<p>Add returns <strong>the sum</strong> of <code>a</code> and <code>b</code>.</p>" in row
    assert "<blockquote>Add returns <strong>the sum</strong> of <code>a</code> and <code>b</code>.</blockquote>" in row
    assert '<th scope="row">AC-1</th>' in row
    assert '<summary id="cell-1-1-evidence"><span class="rr-pill">caught 1, escaped 1</span></summary>' in row and "verdict: ESCAPED" in row
    plain = _map_page_html(golden_drill_dict())
    assert plain.count('<td id="cell-') == html.count('<td id="cell-')
    assert plain.count('class="rr-answer"') == html.count('class="rr-answer"')


# Feature: report, Property 1: Every record string appears only as esc(redact(s))
@settings(max_examples=100, deadline=None)
@given(text=st.one_of(hostile_text(max_size=120), st.lists(st.sampled_from(
    ["**", "`", "``", " ", "a", "C:", "\\Users\\x", "/opt/x", "@", "b.co", "<b>", "~", "/", "https:", "//"]),
    max_size=12).map("".join)))
@example(text="/\x0c")  # the input that failed this property on the trunk
def test_property_a_criterion_holds_only_strong_and_code_and_no_private_text(text):
    """**Validates: Requirements 6.10, 13.1, 13.3, 13.4, 15.5**"""
    # The property is about the allowlist itself, so it runs under the strict record, not the
    # open record of conftest (which lets every relative path and atom through).
    with allow.using(Privacy()):
        html = _criterion_html(text)
        expected = h(text)
    page = parse_page(html)
    assert {e.tag for e in page.elements} <= {"strong", "code"}
    assert all(e.attrs == {} for e in page.elements)
    visible = page.visible_text()
    for node in [visible, *page.text_nodes]:
        assert not any(ch in node for ch in "/\\~"), (text, html)  # a chunk with a path character is <path>
        assert not scan._unlisted(node, EMPTY), (text, html)  # nothing outside the allowlist is shown
        assert "https://" not in node.lower() and "http://" not in node.lower()
        assert "javascript:" not in node.lower()
    if "*" not in text and "`" not in text:
        assert html == expected
