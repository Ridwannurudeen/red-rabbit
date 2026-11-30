"""Property tests of the report pages. Group 2 holds Property 5 (task 2.6) and group 3 holds
Property 6 (task 3.3); the other cross-page properties are added by task group 5."""

from __future__ import annotations

import hashlib
import json
import re
from html.parser import HTMLParser

import pytest
from hypothesis import given, settings, strategies as st

from _report_site import drill_source
from _report_strategies import drill_record_dicts, harden_record_dicts, single_line_text
from redrabbit import maphtml
from redrabbit.mapview import NOT_IN_SPEC
from redrabbit.report import build, scan
from redrabbit.report.hardenread import HardenError, load_harden
from redrabbit.report.plan import HardenSource, SitePlan
from redrabbit.report.redact import redact
from redrabbit.report.text import criterion

VERDICT_WORD = {
    "CAUGHT": "CAUGHT",
    "ESCAPED": "ESCAPED",
    "DID_NOT_RUN": "DID_NOT_RUN",
    "BLOCKED_ELSEWHERE": "BLOCKED ELSEWHERE",  # the user-facing spelling of the fourth verdict
}
FOUR_VERDICTS = tuple(VERDICT_WORD)
GATE_ORDER = ("examples", "full", "reviewer")


# ---------------------------------------------------------------------------
# The oracle: counts straight from record.answers and record.rabbits
# ---------------------------------------------------------------------------


def columns_of(record) -> list[str]:
    gates = {gate for (_rabbit, gate, _seed) in record.answers}
    return [g for g in GATE_ORDER if g in gates] + sorted(g for g in gates if g not in GATE_ORDER)


def label_of(caught: int, escaped: int, blocked: int, dnr: int) -> str:
    total = caught + escaped + blocked + dnr
    if total == 0:
        return "no rabbit"
    if total == 1:
        return ("caught" if caught else "escaped" if escaped else "BLOCKED ELSEWHERE" if blocked else "did not run")
    parts = []
    if caught:
        parts.append(f"caught {caught}")
    if escaped:
        parts.append(f"escaped {escaped}")
    if blocked:
        parts.append(f"BLOCKED ELSEWHERE {blocked}")
    if dnr:
        parts.append(f"did not run {dnr}")
    return ", ".join(parts)


def rows_of(record) -> list[tuple[str, list]]:
    """(row key, rabbits of the row) in page order: the spec rows, then the not-in-spec row."""
    spec_ids = [c.id for c in record.criteria]
    rows = [(cid, [r for r in record.rabbits if r.promise_id == cid]) for cid in spec_ids]
    outside = [r for r in record.rabbits if r.promise_id not in spec_ids]
    if outside:
        rows.append((NOT_IN_SPEC, outside))
    return rows


def expected_cell(record, rabbits, gate: str):
    """Counts of the verdicts of ``rabbits`` on ``gate``; a rabbit with no answer counts once as DID_NOT_RUN."""
    verdicts: list[str] = []
    for rabbit in rabbits:
        mine = [a.verdict for (rid, g, _s), a in record.answers.items() if rid == rabbit.rabbit_id and g == gate]
        verdicts.extend(mine or ["DID_NOT_RUN"])
    return verdicts


def gate_tally(record, gate: str) -> dict[str, int]:
    out = dict.fromkeys(FOUR_VERDICTS, 0)
    for (_rid, g, _seed), a in record.answers.items():
        if g == gate:
            out[a.verdict] += 1
    return out


def rating_of(tally: dict[str, int]) -> str:
    missed = tally["ESCAPED"] + tally["BLOCKED_ELSEWHERE"]
    if tally["CAUGHT"] == 0 and missed == 0:
        return "NOT RATED"
    if tally["CAUGHT"] == 0:
        return "ASLEEP"
    if missed == 0:
        return "AWAKE"
    return "BLIND IN PLACES"


# ---------------------------------------------------------------------------
# Reading the page back (html.parser)
# ---------------------------------------------------------------------------


class MapPageReader(HTMLParser):
    """Reads the cells of a map Page: class, Cell_Word and the answers of each cell."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: dict[str, dict] = {}
        self.row_ids: list[str] = []
        self.gate_lines: list[str] = []
        self._cell: dict | None = None
        self._stack: list[str] = []
        self._capture: str | None = None
        self._buf: list[str] = []
        self._answer_open = False
        self._answer_first_p = False
        self._after_heading: str | None = None
        self._in_gates = False
        self._in_li = False
        self._h2: list[str] = []
        self._in_h2 = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self._stack.append(tag)
        if tag == "tr" and a.get("id"):
            self.row_ids.append(a["id"])
        if tag == "td" and str(a.get("id", "")).startswith("cell-"):
            self._cell = {"class": a.get("class"), "word": None, "answers": [], "label": None}
            self.cells[a["id"]] = self._cell
        if self._cell is not None:
            if tag == "span" and a.get("class") == "rr-label":
                self._capture = "label"
                self._buf = []
            elif tag == "summary":
                self._capture = "word"
                self._buf = []
            elif tag == "div" and a.get("class") == "rr-answer":
                self._answer_open = True
                self._answer_first_p = True
            elif tag == "p" and self._answer_open and self._answer_first_p:
                self._capture = "answer"
                self._buf = []
                self._answer_first_p = False
            elif tag == "p" and self._capture is None and self._cell["word"] is None and not self._answer_open \
                    and "details" not in self._stack:
                self._capture = "word"
                self._buf = []
        if tag == "h2":
            self._in_h2 = True
            self._h2 = []
        if tag == "ul" and self._after_heading == "Verdict by gate":
            self._in_gates = True
        if tag == "li" and self._in_gates:
            self._in_li = True
            self._buf = []
            self._capture = "gate-line"

    def handle_endtag(self, tag):
        if self._stack and self._stack[-1] == tag:
            self._stack.pop()
        text = "".join(self._buf)
        if self._cell is not None and tag in ("span", "summary", "p") and self._capture:
            if self._capture == "label" and tag == "span":
                self._cell["label"] = text
                self._capture = None
            elif self._capture == "word" and tag in ("summary", "p"):
                self._cell["word"] = text
                self._capture = None
            elif self._capture == "answer" and tag == "p":
                self._cell["answers"].append(text)
                self._capture = None
        if tag == "h2":
            self._in_h2 = False
            self._after_heading = "".join(self._h2)
        if tag == "li" and self._in_li:
            self.gate_lines.append(text)
            self._in_li = False
            self._capture = None
        if tag == "ul" and self._in_gates:
            self._in_gates = False
        if tag == "td":
            self._cell = None
            self._answer_open = False

    def handle_data(self, data):
        if self._in_h2:
            self._h2.append(data)
        if self._capture:
            self._buf.append(data)



class _GateTexts(HTMLParser):
    """The text of each gate card (``<li class="rr-gate ...">``) of a page, in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if self._depth:
            self._depth += tag == "li"
        elif tag == "li" and "rr-gate" in (dict(attrs).get("class") or "").split():
            self._depth = 1
            self.texts.append("")

    def handle_endtag(self, tag):
        if self._depth and tag == "li":
            self._depth -= 1

    def handle_data(self, data):
        if self._depth:
            self.texts[-1] += data


def gate_texts(html: str) -> list[str]:
    reader = _GateTexts()
    reader.feed(html)
    reader.close()
    return reader.texts


def read_map(html: str) -> MapPageReader:
    reader = MapPageReader()
    reader.feed(html)
    reader.close()
    return reader


def with_four_verdicts(draw, d: dict) -> dict:
    """Give every answer of ``d`` one of the four verdicts, and some criteria a NOT TESTED reason."""
    for entry in d["answers"]:
        entry["answer"]["verdict"] = draw(st.sampled_from(FOUR_VERDICTS))
    used = {r["promise_id"] for r in d["rabbits"]}
    free = [c["id"] for c in d["criteria"] if c["id"] not in used]
    chosen = draw(st.lists(st.sampled_from(free), unique=True)) if free else []
    d["not_tested"] = {cid: draw(single_line_text(min_size=1, max_size=40)) for cid in chosen}
    return d


@st.composite
def drill_dicts_with_four_verdicts(draw):
    return with_four_verdicts(draw, draw(drill_record_dicts()))


# Feature: report, Property 5: Every cell and number of a map page equals the record
@settings(max_examples=100, deadline=None)
@given(drill_dicts_with_four_verdicts())
def test_every_cell_and_number_of_a_map_page_equals_the_record(d):
    """**Validates: Requirements 5.4, 6.1, 6.2, 6.3, 6.7, 17.1, 17.2, 17.7**"""
    src = drill_source(json.loads(json.dumps(d)))
    record = src.record
    files = build.build_site(SitePlan(title="T", drills=(src,)))
    page = read_map(files.files["map-1.html"].decode("utf-8"))
    columns = columns_of(record)
    rows = rows_of(record)

    # one row per promise in order, one cell per gate in order, no other cell
    assert page.row_ids == [f"row-{r}" for r in range(1, len(rows) + 1)]
    assert list(page.cells) == [f"cell-{r}-{c}" for r in range(1, len(rows) + 1) for c in range(1, len(columns) + 1)]

    seen_verdicts: set[str] = set()
    synthetic_used = False
    for r, (key, rabbits) in enumerate(rows, start=1):
        for c, gate in enumerate(columns, start=1):
            cell = page.cells[f"cell-{r}-{c}"]
            assert cell["label"] == gate
            verdicts = expected_cell(record, rabbits, gate) if rabbits else []
            synthetic_used |= any(
                not [1 for (rid, g, _s) in record.answers if rid == rb.rabbit_id and g == gate] for rb in rabbits
            )
            counts = {v: verdicts.count(v) for v in FOUR_VERDICTS}
            if rabbits:
                word = label_of(counts["CAUGHT"], counts["ESCAPED"], counts["BLOCKED_ELSEWHERE"],
                                counts["DID_NOT_RUN"])
            elif key in record.not_tested:
                word = "NOT TESTED"
            else:
                word = "no rabbit"
            assert cell["word"] == word, (r, c, key, gate)
            # the accent class exactly when the escaped count is greater than zero
            expected_class = "rr-cell rr-cell--escaped" if counts["ESCAPED"] > 0 else "rr-cell rr-cell--neutral"
            assert cell["class"] == expected_class
            # one answer entry per verdict counted, with the record's verdict words
            shown = [line.rsplit("verdict: ", 1)[1] for line in cell["answers"]]
            assert sorted(shown) == sorted(VERDICT_WORD[v] for v in verdicts)
            assert all(line.startswith(f"gate: {gate}; seed: ") for line in cell["answers"])
            seen_verdicts.update(shown)

    # no verdict word that the record does not hold
    held = {VERDICT_WORD[a.verdict] for a in record.answers.values()}
    if synthetic_used:
        held.add("DID_NOT_RUN")  # a rabbit with no answer on a gate shows the synthetic answer
    assert seen_verdicts <= held

    # the index card holds, gate by gate in column order, the rating and counts of the record
    index = files.files["index.html"].decode("utf-8")
    expected = []
    for gate in columns:
        t = gate_tally(record, gate)
        blocked = f", BLOCKED ELSEWHERE {t['BLOCKED_ELSEWHERE']}" if t["BLOCKED_ELSEWHERE"] else ""
        expected.append(f"{gate}: {rating_of(t)} - caught {t['CAUGHT']}, escaped {t['ESCAPED']}{blocked}, "
                        f"did not run {t['DID_NOT_RUN']}")
    assert gate_texts(index) == expected
    # and the gate lines of the map page say the same
    assert len(page.gate_lines) == len(columns)
    for gate, line in zip(columns, page.gate_lines):
        t = gate_tally(record, gate)
        blocked = f", BLOCKED ELSEWHERE {t['BLOCKED_ELSEWHERE']}" if t["BLOCKED_ELSEWHERE"] else ""
        assert line == (f"{gate}: {rating_of(t)} - caught {t['CAUGHT']}, escaped {t['ESCAPED']}{blocked} "
                        f"| did not run {t['DID_NOT_RUN']}")


# ---------------------------------------------------------------------------
# Property 6 (task 3.3): no page shows a hardener state the record does not hold
# ---------------------------------------------------------------------------

from _report_site import source_file  # noqa: E402
from _report_support import answer_dict, answer_entry, code_rabbit_dict, harden_record_bytes, make_drill_dict  # noqa: E402

OTHER_DIFF = "ZZZ-OTHER-DIFF-TEXT"


def _esc(text: str) -> str:
    return maphtml.esc(redact(text))


def _hole_sections(page: str) -> list[str]:
    return re.findall(r'<section id="hole-\d+">(.*?)</section>', page, re.S)


@st.composite
def harden_cases(draw):
    """A generated Harden_Record, a drill record that may be its own, and what lies beside the record."""
    d = draw(harden_record_dicts().filter(lambda x: len(x["promises"]) > 0))
    for promise in d["promises"]:
        if promise["state"] == "NOT CLOSED" and draw(st.booleans()):
            promise["failing_proof"] = None
    ids = [p["promise_id"] for p in d["promises"]]
    rabbits = [code_rabbit_dict(f"r{i}", pid, claim=f"claim {i}") for i, pid in enumerate(ids, start=1)]
    answers = []
    for i in range(1, len(ids) + 1):
        for gate in ("examples", "full"):
            verdict = draw(st.sampled_from(["CAUGHT", "ESCAPED"]))
            answers.append(answer_entry(f"r{i}", gate, 0, answer_dict(verdict, gate, 0)))
    drill = make_drill_dict(criteria=tuple((pid, f"promise {pid}") for pid in ids), rabbits=rabbits, answers=answers)
    linked = draw(st.booleans())
    mode = {p["promise_id"]: draw(st.sampled_from(["match", "other", "absent"])) for p in d["promises"]}
    return d, drill, linked, mode


@given(harden_cases())
@settings(max_examples=100, deadline=None)
def test_property_6_no_page_shows_a_hardener_state_the_record_does_not_hold(case):
    # Feature: report, Property 6: No page shows a hardener state the record does not hold
    d, drill_dict, linked, mode = case
    drill = drill_source(drill_dict)
    if linked:
        d["record_sha256"] = drill.source.sha256
    # Give each proposed diff a known text. "match": the text has the sha256 that the record names;
    # "other": a different text lies beside the record; "absent": no file.
    diffs: dict[str, str | None] = {}
    shown_diff: dict[str, str | None] = {}
    for p in d["promises"]:
        if p["diff_path"] is None:
            continue
        pid = p["promise_id"]
        text = f"+added line of {pid}\n"
        if mode[pid] == "match":
            p["diff"]["sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            diffs[pid], shown_diff[pid] = text, text
        elif mode[pid] == "other":
            diffs[pid], shown_diff[pid] = OTHER_DIFF, None
        else:
            diffs[pid], shown_diff[pid] = None, None
    view = load_harden(harden_record_bytes(d))
    source = HardenSource(
        source=source_file(harden_record_bytes(d), "harden", "records/harden-record.json", "harden-record.json"),
        view=view, n=1, drill_n=1 if linked else None, diff_text_by_promise=diffs,
    )
    files = build.build_site(SitePlan(title="T", drills=(drill,), hardens=(source,)))
    assert scan.violations(files.files) == []
    page = files.files["harden-1.html"].decode("utf-8")
    card = files.files["index.html"].decode("utf-8")
    assert '<p class="rr-go"><a href="harden-1.html">' in card
    assert '<code class="rr-hash">' + source.source.run_id + "</code>" in card
    assert '<code class="rr-hash">' + view.base_commit[:12] + "</code>" in card
    assert _esc(view.spec_folder) in card
    counts = ", ".join(state + " " + str(sum(p["state"] == state for p in d["promises"]))
                       for state in ("CLOSED", "NOT CLOSED", "NOT RUN"))
    assert "<dt>Promises</dt><dd>" + counts + "</dd>" in card
    sections = _hole_sections(page)
    assert len(sections) == len(d["promises"])
    for r, (p, section) in enumerate(zip(d["promises"], sections), start=1):
        state = p["state"]
        # the state text of the record, exactly, and nowhere another state word as this hole's state
        assert f"<h2>{_esc(p['promise_id'])} - {_esc(state)}</h2>" in section
        assert f"<div><dt>State</dt><dd>{_esc(state)}</dd></div>" in section
        assert section.count("<dt>State</dt>") == 1
        for other in ("CLOSED", "NOT CLOSED", "NOT RUN"):
            if other != state:
                assert f"<dd>{other}</dd>" not in section
        results = re.findall(r"<dd>result: <span>(.*?)</span>; reason:", section)
        assert len(results) == 4
        for name, proof in p["proofs"].items():
            assert ("<dt>" + _esc(name) + "</dt><dd>result: <span>" + _esc(proof["result"])
                    + "</span>; reason: " + _esc(proof["reason"]) + "</dd>") in section
        for fresh in p["fresh_rabbits"]:
            assert "<h4>" + _esc(fresh["rabbit_id"]) + "</h4>" in section
            assert "<p>" + _esc(fresh["bug_shape"]) + "</p>" in section
            assert "<blockquote>" + criterion(fresh["quote"]) + "</blockquote>" in section
            assert _esc(fresh["diff"]) in section
        if state == "CLOSED":
            assert results == ["passed"] * 4
        if state == "NOT CLOSED":
            failing = p["failing_proof"] if p["failing_proof"] is not None else "none"
            assert f"<p>failing proof: {_esc(failing)}</p>" in section
            assert f"<p>reason: {_esc(p['reason'])}</p>" in section
        # the diff text only when it matches the record's sha256
        pid = p["promise_id"]
        if p["diff_path"] is None:
            assert "the record holds no proposed test diff for this promise" in section
        elif shown_diff[pid] is not None:
            assert _esc(shown_diff[pid]) in section and "the diff file does not match the record" not in section
        else:
            assert OTHER_DIFF not in section and "+added line" not in section
            assert "<p>the diff file does not match the record</p>" in section
        # back-links to a map cell only when a given drill record is the record's own
        hrefs = re.findall(r'href="(map-1\.html#[^"]*)"', section)
        if linked and state == "CLOSED":
            expected = [f"map-1.html#cell-{r}-{c}" for c, gate in enumerate(("examples", "full"), start=1)
                        if any(e["rabbit_id"] == f"r{r}" and e["gate"] == gate and e["answer"]["verdict"] == "ESCAPED"
                               for e in drill_dict["answers"])] + [f"map-1.html#row-{r}"]
            assert hrefs == expected
        else:
            assert hrefs == []
    assert ("the drill record of this run was not given" in page) == (not linked)
    assert page.count('href="map-1.html#') == sum(len(re.findall(r'href="(map-1\.html#[^"]*)"', s)) for s in sections)
    # nothing private, and the path of the proposed diff is never shown
    for secret in ("PRIVATE-REPO-PATH", "PRIVATE-PLANTER-OUT", "PRIVATE-RECORD-FILE", "PRIVATE-PROMPT-TEXT",
                   "PRIVATE-KIRO-CLI", "proposed-tests.diff"):
        assert secret not in page, secret
    # a CLOSED promise whose proof did not pass is refused, whatever else the record holds
    closed = [p for p in d["promises"] if p["state"] == "CLOSED"]
    if closed:
        closed[0]["proofs"]["fresh"]["result"] = "failed"
        with pytest.raises(HardenError) as caught:
            load_harden(harden_record_bytes(d))
        assert closed[0]["promise_id"] in str(caught.value)
