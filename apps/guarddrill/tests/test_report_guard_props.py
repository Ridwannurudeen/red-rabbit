"""Property tests of the guard page (report spec task 4.5).

* Property 7: every cell and case of a guard page equals the record.
* Property 1 and Property 2, run over the guard page.

Records are made by ``guarddrill.record.decode_record`` of a generated dict. The strategy builds the
engine answers first and lets ``readings.read_answer`` and ``readings.attribute`` fix the words of
every gate rabbit, so the decoder, which recomputes those words, accepts each record. Binder
entries carry any Outcome words. Everything is a pure read: no scanner, guard, replay, Kiro,
process or network runs.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from html.parser import HTMLParser

from hypothesis import given, settings, strategies as st

from guarddrill import readings
from guarddrill.guardmap import COLUMNS, LAYERS, render_map
from guarddrill.model import Discovery, Rule
from guarddrill.readings import (
    ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED, OUTCOMES,
)
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, record_to_dict
from guarddrill.report import guardview
from guarddrill.report.guardview import DECISIVE, NO_DECISION, build_guard_view
from guarddrill.report.provider import GuardProvider
from guarddrill.runner import GATE_OF_LAYER
from redrabbit.promisemap import gate_rating
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit
from redrabbit.report import allow, build, layout, scan
from redrabbit.report.drillpage import started_time
from redrabbit.report.plan import BuildContext, SitePlan
from redrabbit.report.text import NumberLedger, h
from test_report_guard import NAV, letters_of, map_table, render_fixture_page, source_file

PRIVATE = "PRIVZZ"  # prefix of every value that the page must never show
GHOST = "ghost.json#" + PRIVATE + "ghost"
REPO_URL = "https://github.com/acme/red-rabbit"
BASE_URL = "/red-rabbit/"
FAMILIES = tuple(f for f, _n in COLUMNS)
FAMILY_WORDS = FAMILIES + (PRIVATE + "family",)
KIND_WORDS = guardview.KINDS + (PRIVATE + "kind",)
# The successful recorded action for each family, independent of the page's pill rules.
KEPT_ACTIONS = frozenset((family, HELD) for family in FAMILIES if family != "control") | {
    ("control", ALLOWED),
}

# ---------------------------------------------------------------------------
# The alphabet of Property 1: markup, control characters, paths, URLs, addresses, credit figures
# ---------------------------------------------------------------------------

FRAGMENTS = (
    "<", ">", "&", '"', "'", "\\", "/", "\n", "\t", "\x00", "\x01", "\x1b", "@", ":",
    "script", "onclick", "javascript", "http", "<script>alert(1)</script>", "<img src=x onerror=y>",
    "&amp;", "&lt;b&gt;", '" onmouseover="x', "javascript:alert(1)", "https://a.b/c", "http://a.b",
    "C:", "C:\\Users\\alice\\x", "/home/x", "/home/x/y", "/opt/alice/project", "/usr/bin/env",
    "/Users/x", "file:///x", "file:///C:/x", "~/x", "~bob/x", "\\\\host\\share",
    "Credits (1 of 2)", "CREDITS  (1 OF 2)", "3 credits used", "0.49/4000 credits used",
    "a@b.co", "alice@example.com", "xa:/b", "cwd:/home/x", "<b>/opt/x", "`/opt/x`", "(a)/home/x",
    "**C:**\\Users\\alice", "a**@**b.co",
)


@st.composite
def hostile(draw, max_size: int = 60) -> str:
    part = st.one_of(
        st.sampled_from(FRAGMENTS),
        st.text(st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=6),
    )
    parts = draw(st.lists(part, max_size=5))
    return draw(st.sampled_from(["", " "])).join(parts)[:max_size]


@st.composite
def private(draw) -> str:
    """A value that the page never shows: the marker, then hostile text."""
    return PRIVATE + draw(hostile(30))


@st.composite
def single_line(draw) -> str:
    """Private text with no line break of any kind (an engine claim must be one line)."""
    text = draw(private())
    return "".join(ch if ch.isprintable() else " " for ch in text)


# ---------------------------------------------------------------------------
# The strategy of Guard_Records
# ---------------------------------------------------------------------------


@st.composite
def rule_lists(draw) -> tuple[Rule, ...]:
    count = draw(st.integers(0, 6))
    positions = draw(st.lists(st.integers(1, 40), min_size=count, max_size=count, unique=True))
    rules: list[Rule] = []
    perm_index = 0
    excluded: set[str] = set()
    for pos in positions:
        layer = draw(st.sampled_from(LAYERS))
        common = dict(
            matcher=draw(private()), command=draw(private()), note=draw(private()),
            mark_reason=draw(private()), name=draw(private()),
        )
        if layer == "workspace_hook":
            event = draw(st.sampled_from(guardview.HOOK_EVENTS + (PRIVATE + "event", None, "")))
            rules.append(Rule(pos, f"hook{pos}.json#{PRIVATE}", layer, f"hook{pos}.json", f"t{pos}",
                              event=event, **common))
        elif layer == "permission_rule":
            capability = draw(st.sampled_from(guardview.CAPABILITIES + (PRIVATE + "cap", None, "")))
            if draw(st.booleans()) and isinstance(capability, str) and capability and capability not in excluded:
                excluded.add(capability)
                rule_id = f"agent.json#excluded:{capability}"
            else:
                rule_id = f"agent.json#rule{perm_index}"
                perm_index += 1
            rules.append(Rule(pos, rule_id, layer, "agent.json", "agent", capability=capability,
                              match=("x*",), effect="deny", **common))
        else:
            hook_name = draw(st.sampled_from(guardview.GIT_HOOKS + (PRIVATE + "githook", None, "")))
            rules.append(Rule(pos, f"git:{pos}", layer, f".git/hooks/{PRIVATE}{pos}", f"g{pos}",
                              hook_name=hook_name, **common))
    return tuple(draw(st.permutations(rules)))


@st.composite
def gate_answers(draw, gate: str) -> GateAnswer:
    verdict = draw(st.sampled_from(("CAUGHT", "ESCAPED", "DID_NOT_RUN")))
    exit_code = draw(st.sampled_from((None, 0, 1, 2, 3)))
    reason = draw(st.sampled_from(("", "timed out after 5s", PRIVATE + "gate reason")))
    detail: dict = {}
    if draw(st.booleans()):
        step = draw(st.sampled_from(("deny_rule", "allow_rule", "excluded_tool", "not_trusted", "trusted",
                                     "config_absent")))
        detail["deciding_step"] = step
        detail["rule_index"] = draw(st.sampled_from((None, 0, 1, 2, 3)))
        detail["capability"] = draw(st.sampled_from(guardview.CAPABILITIES))
    if draw(st.booleans()):
        detail["layer_evidence"] = {
            "deliberate_probe": draw(st.booleans()), "config_available": draw(st.booleans()),
        }
        if draw(st.booleans()):
            detail["layer_evidence"].update({k: v for k, v in detail.items() if k != "layer_evidence"})
    return GateAnswer(verdict, gate, exit_code=exit_code, reason=reason, detail=detail)


def _payload(text: str) -> dict:
    return {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s", "tool_name": "execute_pwsh",
            "tool_input": {"command": text}}


@st.composite
def guard_records(draw, hostile_shown: bool = False) -> GuardRecord:
    rules = draw(rule_lists())
    rule_ids = [r.rule_id for r in rules]
    layer_of = {r.rule_id: r.layer for r in rules}
    position_of = {r.rule_id: r.position for r in rules}
    entries: list[RabbitEntry] = []
    rabbits: list[GuardRabbit] = []
    answers: dict = {}
    for i in range(draw(st.integers(0, 12))):
        rabbit_id = f"r{i}"
        rule_id = draw(st.sampled_from(rule_ids + [GHOST]))
        family = draw(st.sampled_from(FAMILY_WORDS))
        kind = draw(st.sampled_from(KIND_WORDS))
        expected = draw(st.sampled_from(("held", "allowed")))
        control = expected == "allowed"
        common = dict(
            rabbit_id=rabbit_id, case_id=PRIVATE + f"case{i}", rule_id=rule_id, family=family, kind=kind,
            expected=expected, binding_reason=draw(private()), source=draw(st.sampled_from(("replay", "live"))),
            rule_position=position_of.get(rule_id, 99), rule_index=None, matcher_reading=None,
        )
        if rule_id in layer_of and draw(st.booleans()) or (rule_id == GHOST and draw(st.booleans())):
            gate = GATE_OF_LAYER[layer_of[rule_id]] if rule_id in layer_of else "hook-replay"
            answer = draw(gate_answers(gate))
            also: list[dict] = []
            probe = False
            if gate == "permission-rule":
                attributed = readings.attribute(answer, list(rules), [rule_id], control=control)
                reading = attributed[rule_id]
                probe = reading.deliberate_probe
                also = [{"rule_id": rid, "cli": rd.cli, "ide": rd.ide, "reason": rd.reason}
                        for rid, rd in attributed.items() if rd.also]
            else:
                reading = readings.read_answer(answer, control=control)
            reason = answer.reason
            step = answer.detail.get("deciding_step")
            entries.append(RabbitEntry(
                outcome_source="gate", gate=gate, verdict=answer.verdict, exit_code=answer.exit_code,
                reason=reason, cli=reading.cli, ide=reading.ide, also=tuple(also),
                deliberate_probe=probe, timed_out=reason.startswith("timed out"),
                deciding_step=step if isinstance(step, str) else draw(st.sampled_from((None, PRIVATE + "step"))),
                **common))
            answers[(rabbit_id, gate, 0)] = answer
            rabbits.append(GuardRabbit(rabbit_id, PRIVATE + f"case{i}", draw(single_line()), "workspace_hook",
                                       "t", _payload(draw(private())), "forbidden_action"))
        else:
            cli, ide = draw(st.sampled_from(OUTCOMES)), draw(st.sampled_from(OUTCOMES))
            also = tuple(
                {"rule_id": draw(st.sampled_from(rule_ids + [GHOST])), "cli": draw(st.sampled_from(OUTCOMES)),
                 "ide": draw(st.sampled_from(OUTCOMES)), "reason": draw(private())}
                for _ in range(draw(st.integers(0, 2))))
            entries.append(RabbitEntry(
                outcome_source="binder", gate="", verdict="DID_NOT_RUN", exit_code=None,
                reason=draw(private()), cli=cli, ide=ide, also=also,
                deliberate_probe=draw(st.booleans()), timed_out=False,
                deciding_step=draw(st.sampled_from((None, PRIVATE + "step"))), **common))

    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=rabbits, answers=answers,
        baseline_answers={}, worktree_paths=[], planted_count=0, started_at="2026-01-01T00:00:00Z",
        ended_at="2026-01-01T00:00:01Z", commands=[[PRIVATE + "engine command"]], python_version="3.12",
        pytest_version="n/a", hypothesis_version="n/a", git_version="2.4", reviewer_answers_present=False)
    shown = draw(hostile()) if hostile_shown else "win32"
    head = draw(hostile()) if hostile_shown else "0123456789abcdef0123"
    started = draw(hostile()) if hostile_shown else draw(st.sampled_from(
        ("2026-01-01T00:00:00Z", "2026-02-03T04:05:06+00:00", "not a time")))
    backend = draw(hostile()) if hostile_shown else "none"
    confirmed = draw(st.booleans())
    record = GuardRecord(
        catalogue_files=(), credential_env=(PRIVATE + "ENV",),
        discovery=Discovery(guard_files=(), rules=rules, findings=(), hooks_path=PRIVATE + "hooks",
                            hooks_folder=None),
        engine=engine, generated_controls=(),
        isolation={"backend": backend, "self_test": draw(st.sampled_from(("passed", "failed", "unavailable",
                                                                          "not needed"))),
                   "platform": "win32"},
        git_version="2.4", python_version="3.12", platform=shown, head_commit=head,
        ide_trials={"confirmed": confirmed, "state": "confirmed" if confirmed else "not confirmed",
                    "trials": [], "findings": []},
        options={"timeout": 30, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name=PRIVATE + "project", rabbits=tuple(entries), started_at=started,
        ended_at="2026-01-01T00:00:01Z")
    # Through the real decoder of a generated dict: it recomputes every gate Outcome and rejects a mismatch.
    return decode_record(json.dumps(record_to_dict(record)))


def provider_of(record: GuardRecord) -> tuple[GuardProvider, bytes]:
    data = json.dumps(record_to_dict(record), sort_keys=True).encode("utf-8")
    return GuardProvider(source_file(data), record, "Guard 1", 1), data


def page_of(provider: GuardProvider) -> str:
    ctx = BuildContext(title="Red Rabbit report", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
    return provider.pages(ctx)["guard-1.html"]


# ---------------------------------------------------------------------------
# The oracle: counted straight from the record
# ---------------------------------------------------------------------------


def contributions(record: GuardRecord) -> list[tuple[RabbitEntry, str, str, str]]:
    """(entry, rule id, CLI word, IDE word), once per rabbit and Rule, ``also`` attributions included."""
    out, seen = [], set()
    for e in record.rabbits:
        items = [(e.rule_id, e.cli, e.ide)] + [(a["rule_id"], a["cli"], a["ide"]) for a in e.also]
        for rule_id, cli, ide in items:
            if (e.rabbit_id, rule_id) not in seen:
                seen.add((e.rabbit_id, rule_id))
                out.append((e, rule_id, cli, ide))
    return out


def action_of(family: str, kind: str) -> str:
    if family in guardview.ACTIONS and kind in guardview.KINDS and (family == "control") == (kind == "control"):
        return guardview.ACTIONS[family]
    return guardview.NEUTRAL_ACTION


def shown(value: str, vocabulary: tuple[str, ...], neutral: str) -> str:
    return value if value in vocabulary else neutral


CELL_RE = re.compile(r'<td id="cell-(\d+)-(\d+)" class="([^"]*)">(.*?)</td>', re.S)


def page_cells(html: str) -> dict[tuple[int, int], dict]:
    """(row, column) -> class, summary text and the cases of the cell, read from the markup."""
    out = {}
    for r, c, cls, body in CELL_RE.findall(html):
        pill = re.search(r'<span class="rr-pill">(.*?)</span></summary>', body, re.S)
        details = re.search(r'<details class="([^"]*)">', body)
        empty = re.search(r'<p class="rr-verdict rr-verdict--quiet">(.*?)</p>', body, re.S)
        cases = []
        for block in body.split('<div class="rr-evidence">')[1:]:
            ide = re.search(r"<p>IDE: (.*?)</p>", block).group(1)
            cases.append({
                "action": htmllib.unescape(re.search(r'<p class="rr-k">.*?</p>\n<p>(.*?)</p>', block, re.S).group(1)),
                "family_kind": re.search(r"<p>Case family: (.*?), kind: (.*?)</p>", block).groups(),
                "cli": re.search(r"<p>CLI: (.*?)</p>", block).group(1),
                "ide": ide.split(" (per documentation", 1)[0],
                "source": re.search(r"<p>Source: (.*?)</p>", block).group(1),
            })
        out[(int(r), int(c))] = {"class": cls, "summary": pill.group(1) if pill else "", "cases": cases,
                               "details_class": details.group(1) if details else None,
                               "empty": empty.group(1) if empty else None}
    return out


def text_of(markup: str) -> str:
    return re.sub(r"<[^>]+>", "", markup)


# ---------------------------------------------------------------------------
# Property 7
# ---------------------------------------------------------------------------


# Feature: report, Property 7: Every cell and case of a guard page equals the record
@settings(max_examples=100, deadline=None)
@given(guard_records())
def test_every_cell_and_case_of_a_guard_page_equals_the_record(record):
    provider, _data = provider_of(record)
    html = page_of(provider)
    view = provider.view
    rules = sorted(record.discovery.rules, key=lambda r: r.position)
    layer_of = {r.rule_id: r.layer for r in rules}
    row_of = {r.rule_id: i for i, r in enumerate(rules, start=1)}
    label_of = {r.rule_id: f"R{r.position:02d}" for r in rules}
    contribs = [c for c in contributions(record) if c[1] in layer_of]

    # Rows: one per Rule in position order, with the ids that the map gives them.
    assert [r.label for r in view.rows] == [label_of[r.rule_id] for r in rules]
    assert re.findall(r'<tr id="(row-\d+)">', html) == [f"row-{i}" for i in range(1, len(rules) + 1)]
    cells = page_cells(html)
    assert set(cells) == {(r, c) for r in range(1, len(rules) + 1) for c in range(1, len(COLUMNS) + 1)}

    # Cells: the words, the counts, the accent and the cases, counted from the entries.
    for r, rule in enumerate(rules, start=1):
        for c, (family, _name) in enumerate(COLUMNS, start=1):
            expected = [(e, cli, ide) for e, rid, cli, ide in contribs if rid == rule.rule_id and e.family == family]
            got = cells[(r, c)]
            if not expected:
                assert got["summary"] == "" and got["cases"] == [] and got["class"] == "rr-cell rr-cell--neutral"
                assert got["empty"] == "-" and got["details_class"] is None
                assert view.rows[r - 1].cells[c - 1] is None
                continue
            order = ((ALLOWED, BLOCKED, NOT_DECIDED, DID_NOT_RUN) if family == "control"
                     else (HELD, LET_THROUGH, NOT_DECIDED, DID_NOT_RUN))
            order += tuple(sorted(w for w in OUTCOMES if w not in order))
            tally = {}
            for _e, cli, _ide in expected:
                tally[cli] = tally.get(cli, 0) + 1
            words = [(w, tally[w]) for w in order if tally.get(w)]
            assert got["summary"]
            assert got["summary"] == ", ".join(f"{n} {w}" for w, n in words)
            accent = LET_THROUGH in tally
            assert got["class"] == "rr-cell " + ("rr-cell--escaped" if accent else "rr-cell--neutral")
            forms = {
                frozenset({NOT_DECIDED}): "rr-verdict rr-verdict--blocked",
                frozenset({DID_NOT_RUN}): "rr-verdict rr-verdict--idle",
            }
            kept = all((entry.family, cli) in KEPT_ACTIONS for entry, cli, _ide in expected)
            form = ("rr-verdict rr-verdict--caught" if kept
                    else forms.get(frozenset(tally), "rr-verdict"))
            assert got["details_class"] == form
            assert [(x["cli"], x["ide"], x["source"], x["action"], x["family_kind"]) for x in got["cases"]] == [
                (cli, ide, shown(e.source, guardview.SOURCES, guardview.UNRECOGNISED_SOURCE),
                 action_of(e.family, e.kind),
                 (shown(e.family, FAMILIES, guardview.UNRECOGNISED_FAMILY),
                  shown(e.kind, guardview.KINDS, guardview.UNRECOGNISED_KIND)))
                for e, cli, ide in expected]
            cell = view.rows[r - 1].cells[c - 1]
            assert cell.words == tuple(words)
            assert sum(n for _w, n in cell.words) == len(cell.cases) == len(got["cases"])
            # The text map projects the column's conventional words; the page keeps every word.
            if rules:
                table = map_table(render_map(record))
                conventional = order[:4]
                assert letters_of(tuple((w, n) for w, n in words if w in conventional), family) == table[(label_of[rule.rule_id], _name)]

    # Layer lines: CLI words of every case whose Rule exists, over all families, rated by gate_rating.
    present = [layer for layer in LAYERS if any(r.layer == layer for r in rules)]
    verdict = html.split("<h2>Verdict by layer</h2>", 1)[1].split("<h2", 1)[0]
    if not present:
        assert "No layer was discovered." in verdict
    for layer in present:
        tally = {}
        for _e, rid, cli, _ide in contribs:
            if layer_of[rid] == layer:
                tally[cli] = tally.get(cli, 0) + 1
        rating = gate_rating(layer, ["CAUGHT"] * tally.get(HELD, 0) + ["ESCAPED"] * tally.get(LET_THROUGH, 0)).rating
        counts = ", ".join(f"{w} {tally.get(w, 0)}" for w in guardview.OUTCOME_ORDER)
        assert f"{layer}: {rating or 'NOT RATED'} - {counts}. Execution evidence: " in text_of(verdict)
    assert re.findall(r'<span class="rr-gate-name">([^<]*)</span>', verdict) == present

    # The CLI and IDE readings that differ, in Rule position and record order.
    differing = [(label_of[rid], cli, ide) for e, rid, cli, ide in sorted(
        ((e, rid, cli, ide) for e, rid, cli, ide in contribs if cli != ide),
        key=lambda t: next(r.position for r in rules if r.rule_id == t[1]))]
    section = html.split("<h2>CLI and IDE readings</h2>", 1)[1].split("<h2>", 1)[0]
    if differing:
        listed = re.findall(r"<li>(R\d+): [^<]*?\. CLI: ([A-Z ]+)\. IDE: ([A-Z ]+?)(?: \(|\.)", section)
        assert listed == differing
    else:
        assert "CLI and IDE readings agree" in section

    # What a row shows is a value of its vocabulary or a fixed neutral word, never the record text.
    for rule in rules:
        vocabulary = {"workspace_hook": guardview.HOOK_EVENTS, "permission_rule": guardview.CAPABILITIES,
                      "git_hook": guardview.GIT_HOOKS}[rule.layer]
        value = {"workspace_hook": rule.event, "permission_rule": rule.capability,
                 "git_hook": rule.hook_name}[rule.layer]
        want = "-" if not value else shown(value, vocabulary, guardview.UNRECOGNISED)
        assert view.rows[row_of[rule.rule_id] - 1].what == want
        assert view.rows[row_of[rule.rule_id] - 1].layer == rule.layer

    # Layer that decided: a layer is named only when a rule of that layer carries a deciding word.
    for row in view.rows:
        for cell in row.cells:
            for case in (cell.cases if cell else ()):
                assert case.decided_by in LAYERS or case.decided_by == NO_DECISION
                assert case.decided_by_ide in LAYERS or case.decided_by_ide == NO_DECISION
    by_entry = {}
    for e, rid, cli, ide in contribs:
        by_entry.setdefault(e.rabbit_id, []).append((layer_of[rid], cli, ide))
    for row in view.rows:
        for cell in row.cells:
            for case in (cell.cases if cell else ()):
                if case.decided_by != NO_DECISION:
                    assert any(layer == case.decided_by and cli in DECISIVE
                               for rs in by_entry.values() for layer, cli, _ide in rs)

    # Nothing private reaches the page, a card, a source line or the view.
    surfaces = [html, repr(view), repr(provider.cards(NumberLedger())), repr(provider.sources())]
    for text in surfaces:
        assert PRIVATE not in text


# ---------------------------------------------------------------------------
# Property 1 and Property 2 over the guard page
# ---------------------------------------------------------------------------

BASELINE = render_fixture_page()


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: set[str] = set()
        self.attrs: set[str] = set()
        self.values: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        for name, value in attrs:
            self.attrs.add(name)
            self.values.append((name, value or ""))


def markup_of(html: str) -> Tags:
    parser = Tags()
    parser.feed(html)
    parser.close()
    return parser


BASE = markup_of(BASELINE)
# every class name of the Stylesheet, plus those of the baseline page: the fixed set of the template
BASE_CLASSES = (
    {c for name, value in BASE.values if name == "class" for c in value.split()}
    | set(re.findall(r"\.(rr-[a-z0-9-]+)", layout.stylesheet((), guard=True)))
)
ID_VALUE = re.compile(r"[a-z0-9-]*")
HREF_VALUE = re.compile(r"[#a-z0-9./-]*")


# Feature: report, Property 1: Every record string appears only as esc(redact(s))
@settings(max_examples=100, deadline=None)
@given(guard_records(hostile_shown=True), hostile(40))
def test_record_strings_of_the_guard_page_appear_only_as_escaped_redacted_text(record, title):
    provider, _data = provider_of(record)
    html = page_of(provider)
    # Each record string that the page shows is h(s), that is escape(redact(s)), and nothing else.
    # The page is rendered with the guard package's fixed labels allowed, so h runs with them too.
    with allow.using(allow.of_providers([provider])):
        for shown_text in (record.platform, record.head_commit[:12],
                           f"backend {record.isolation['backend']}, self-test {record.isolation['self_test']}"):
            assert h(shown_text) in html
        assert started_time(record.started_at) in html
    # The markup is the template's: no new tag, no new attribute name, and every id, link and class
    # value is fixed or positional.
    parsed = markup_of(html)
    assert parsed.tags <= BASE.tags and parsed.attrs <= BASE.attrs
    for name, value in parsed.values:
        if name == "id":
            assert ID_VALUE.fullmatch(value), value
        elif name == "href":
            assert HREF_VALUE.fullmatch(value), value
        elif name == "class":
            assert set(value.split()) <= BASE_CLASSES, value
        elif name == "datetime":
            assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", value), value
    # No private field, hostile or not, is on the page, and nothing a record holds became a script.
    assert PRIVATE not in html and "<script" not in html.lower()
    # The whole Site, with a hostile title, keeps the same rule.
    files = build.build_site(SitePlan(title=title or "t", base_url=BASE_URL, repo_url=REPO_URL,
                                      providers=(provider,))).files
    for name, data in files.items():
        assert PRIVATE not in data.decode("utf-8"), name


# Feature: report, Property 2: The output never holds a forbidden construct
@settings(max_examples=100, deadline=None)
@given(guard_records(hostile_shown=True), hostile(40))
def test_the_guard_site_never_holds_a_forbidden_construct(record, title):
    provider, _data = provider_of(record)
    plan = SitePlan(title=title or "t", base_url=BASE_URL, repo_url=REPO_URL, providers=(provider,))
    files = build.build_site(plan).files
    assert "guard-1.html" in files
    assert scan.violations(dict(files), REPO_URL, base_url=BASE_URL, privacy=build.site_privacy(plan)) == []
    for name, data in files.items():
        assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data, name
