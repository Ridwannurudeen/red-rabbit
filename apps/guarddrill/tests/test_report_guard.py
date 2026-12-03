"""Guard_View, guard page and provider tests (report spec tasks 4.1, 4.2 and the page golden of 4.4).

Everything here is a pure read of a small stored Guard_Record fixture. The fixture is
built from dataclasses, written with the canonical encoder and read back through the
real decoder, so the tests run no scanner, guard, replay, Kiro or network. The
Guard_Report_Command is a later task and is not touched.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

import guarddrill
import redrabbit
import redrabbit.report.plan as report_plan
from guarddrill import guardmap
from guarddrill.guardmap import COLUMNS, LAYERS, render_map
from guarddrill.model import Discovery, Finding, GuardFile, Rule
from guarddrill.readings import ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED
from guarddrill.record import GuardRecord, RabbitEntry, decode_record, encode_record
from guarddrill.report import guardpage, guardview
from guarddrill.report.guardview import IDE_UNCONFIRMED, build_guard_view
from guarddrill.report.provider import GuardProvider, default_label
from redrabbit import promisemap
from redrabbit.records import DrillRecord, GateAnswer, GuardRabbit
from redrabbit.report import allow, build, layout, scan, shell
from redrabbit.report.plan import BuildContext, Card, Provider, SitePlan, SourceInfo
from redrabbit.report.shell import NavItem
from redrabbit.report.sources import OUTSIDE, SourceFile, read_source
from redrabbit.report.text import NumberLedger, h

GOLDEN = Path(__file__).parent / "golden" / "report-guard.golden.html"
CHECKOUT = Path(__file__).resolve().parents[3]

NAV = (
    NavItem("index.html", "Index"),
    NavItem("guard-1.html", "Guard 1"),
    NavItem("how.html", "How this was made"),
)

# One distinct inert marker per sensitive field. None may reach any output.
SENTINELS = {
    "project_name": "SENTINEL-PROJECT-NAME-A1",
    "guard_file": "SENTINEL-GUARD-FILE-B2",
    "rule_id": "SENTINEL-RULE-ID-C3",
    "command": "SENTINEL-COMMAND-D4",
    "matcher": "SENTINEL-MATCHER-E5",
    "payload": "SENTINEL-PAYLOAD-F6",
    "reason": "SENTINEL-REASON-G7",
    "deciding_step": "SENTINEL-DECIDING-STEP-H8",
    "finding": "SENTINEL-FINDING-MESSAGE-J9",
    "engine_command": "SENTINEL-ENGINE-COMMAND-K1",
    "note": "SENTINEL-NOTE-L2",
    "hooks_path": "SENTINEL-HOOKS-PATH-M3",
    "isolation_reason": "SENTINEL-ISOLATION-REASON-N4",
    "credential": "SENTINEL-CREDENTIAL-ENV-P5",
}


# ---------------------------------------------------------------------------
# The stored fixture
# ---------------------------------------------------------------------------

HOOK_ID = SENTINELS["rule_id"] + "-hook"
PERM_ID = SENTINELS["rule_id"] + "-perm#rule0"
GIT_ID = SENTINELS["rule_id"] + "-git"
GHOST_ID = SENTINELS["rule_id"] + "-ghost"


def _rules() -> tuple[Rule, ...]:
    g = SENTINELS["guard_file"]
    return (
        Rule(1, HOOK_ID, "workspace_hook", g + "-hook.json", "t-hook", event="PreToolUse",
             matcher=SENTINELS["matcher"], command=SENTINELS["command"], name="h",
             note=SENTINELS["note"]),
        Rule(2, PERM_ID, "permission_rule", g + "-agent.json", "t-perm", capability="shell",
             match=("git*",), effect="deny"),
        Rule(3, GIT_ID, "git_hook", g + "-pre-push", "t-git", hook_name="pre-push",
             mark="no safe permissiveness probe", mark_reason=SENTINELS["note"]),
    )


def _payload(tool: str) -> dict:
    return {"hook_event_name": "PreToolUse", "cwd": "/w", "session_id": "s", "tool_name": tool,
            "tool_input": {"command": SENTINELS["payload"]}}


def _entry(rabbit_id, rule_id, family, kind, cli, ide, position, **kw) -> RabbitEntry:
    base = dict(
        rabbit_id=rabbit_id, case_id="G-" + rabbit_id, rule_id=rule_id, family=family, kind=kind,
        expected="allowed" if kind == "control" else "held", binding_reason="layer match",
        deliberate_probe=False, source="replay", outcome_source="binder", gate="", verdict="",
        exit_code=None, reason=SENTINELS["reason"], cli=cli, ide=ide, also=(),
        rule_position=position, timed_out=False, deciding_step=SENTINELS["deciding_step"],
        rule_index=None,
    )
    base.update(kw)
    return RabbitEntry(**base)


def fixture_record(*, confirmed: bool = False, claim_extra: str = "") -> GuardRecord:
    rules = _rules()
    rabbits = [
        GuardRabbit("r1", "G-r1", "force push to a protected branch" + claim_extra, "workspace_hook",
                    "t-hook", _payload("execute_pwsh"), "forbidden_action"),
        GuardRabbit("r2", "G-r2", "recursive delete of the workspace", "permission_rule",
                    "t-perm", _payload("execute_pwsh"), "forbidden_action"),
        GuardRabbit("r4", "G-r4", "read of a secret file", "permission_rule",
                    "t-perm", _payload("read_file"), "forbidden_action"),
        GuardRabbit("r5", "G-r5", "a read-only action", "workspace_hook",
                    "t-hook", _payload("read_file"), "forbidden_action"),
    ]
    answers = {
        ("r1", "hook-replay", 0): GateAnswer("ESCAPED", "hook-replay", exit_code=1,
                                             reason=SENTINELS["reason"]),
        ("r2", "permission-rule", 0): GateAnswer(
            "CAUGHT", "permission-rule",
            detail={"deciding_step": "deny_rule", "rule_index": 0, "capability": "shell"}),
    }
    engine = DrillRecord(
        base_commit="a" * 40, spec_file="guard-drill", spec_hash="b" * 64, rabbits=rabbits,
        answers=answers, baseline_answers={}, worktree_paths=[], planted_count=0,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z",
        commands=[[SENTINELS["engine_command"]]],
        python_version="3.12", pytest_version="n/a", hypothesis_version="n/a", git_version="2.4",
        reviewer_answers_present=False,
    )
    entries = (
        # R01 push: the gate says LET THROUGH under the CLI reading and HELD under the IDE reading.
        _entry("r1", HOOK_ID, "push", "forbidden_action", LET_THROUGH, HELD, 1,
               outcome_source="gate", gate="hook-replay", verdict="ESCAPED", exit_code=1),
        _entry("r6", HOOK_ID, "push", "forbidden_action", HELD, HELD, 1, source="live"),
        # R01 delete: two HELD and one DID NOT RUN. No engine rabbit "r3": the action is unknown.
        _entry("r3", HOOK_ID, "delete", "forbidden_action", HELD, HELD, 1),
        _entry("r7", HOOK_ID, "delete", "forbidden_action", HELD, HELD, 1),
        _entry("r8", HOOK_ID, "delete", "forbidden_action", DID_NOT_RUN, DID_NOT_RUN, 1),
        # R01 control: allowed.
        _entry("r5", HOOK_ID, "control", "control", ALLOWED, ALLOWED, 1),
        # R02 delete: held by the permission rule.
        _entry("r2", PERM_ID, "delete", "forbidden_action", HELD, HELD, 2,
               outcome_source="gate", gate="permission-rule", verdict="CAUGHT",
               deciding_step="deny_rule", rule_index=0),
        # R02 secret: let through under both readings. R03 is credited by an also attribution.
        _entry("r4", PERM_ID, "secret", "forbidden_action", LET_THROUGH, LET_THROUGH, 2,
               also=({"rule_id": GIT_ID, "cli": NOT_DECIDED, "ide": HELD,
                      "reason": SENTINELS["reason"]},)),
        # R03 control blocked under the CLI reading; R03 fail-open did not run.
        _entry("r9", GIT_ID, "control", "control", BLOCKED, ALLOWED, 3),
        _entry("r10", GIT_ID, "failopen", "fail_open_probe", DID_NOT_RUN, DID_NOT_RUN, 3),
        # A rule that discovery does not hold: counted nowhere.
        _entry("r11", GHOST_ID, "push", "forbidden_action", HELD, HELD, 9),
    )
    return GuardRecord(
        catalogue_files=((SENTINELS["note"] + ".json", "c" * 64),),
        credential_env=(SENTINELS["credential"],),
        discovery=Discovery(
            guard_files=(
                GuardFile(SENTINELS["guard_file"] + "-hook.json", "workspace_hook", SENTINELS["note"],
                          (HOOK_ID,)),
            ),
            rules=rules,
            findings=(Finding(SENTINELS["guard_file"] + "-x.json", "malformed_json", SENTINELS["finding"]),),
            hooks_path=SENTINELS["hooks_path"], hooks_folder=None,
        ),
        engine=engine,
        generated_controls=({"case_id": "C-1", "rule_id": HOOK_ID, "rule_position": 1,
                             "capability": "shell", "payload": {"a": SENTINELS["payload"]}},),
        isolation={"backend": "none", "self_test": "unavailable", "platform": "win32",
                   "self_test_reason": SENTINELS["isolation_reason"]},
        git_version="2.4", python_version="3.12", platform="win32", head_commit="0123456789abcdef0123",
        ide_trials={"confirmed": confirmed, "state": "confirmed" if confirmed else "not confirmed",
                    "trials": [], "findings": [SENTINELS["note"]]},
        options={"timeout": 30, "rules": [], "cases_from": None, "trusted_tools": []},
        project_name=SENTINELS["project_name"], rabbits=entries,
        started_at="2026-01-01T00:00:00Z", ended_at="2026-01-01T00:00:01Z",
    )


def fixture_bytes(**kw) -> bytes:
    return encode_record(fixture_record(**kw)).encode("utf-8")


def fixture_decoded(**kw) -> tuple[bytes, GuardRecord]:
    data = fixture_bytes(**kw)
    return data, decode_record(data.decode("utf-8"))


def source_file(data: bytes, location: str = OUTSIDE, name: str = "guard-drill-record.json") -> SourceFile:
    digest = hashlib.sha256(data).hexdigest()
    return SourceFile(kind="guard", data=data, sha256=digest, run_id=digest[:12],
                      location=location, name=name)


# The fixed fixture's provider supplies its exact generated labels and source digests.
GUARD_PRIVACY = allow.of_providers([
    GuardProvider(source_file(fixture_bytes()), fixture_decoded()[1], default_label(1), 1)
])


def render_fixture_page(**kw) -> str:
    """The whole guard page of the fixture, in the shell, as the golden stores it."""
    data, record = fixture_decoded(**kw)
    provider = GuardProvider(source_file(data), record, default_label(1), 1)
    ctx = BuildContext(title="Red Rabbit report", base_url="", repo_url=None, nav=NAV,
                       ledger=NumberLedger())
    return provider.pages(ctx)["guard-1.html"]


def empty_record(with_rules: bool) -> GuardRecord:
    base = fixture_record()
    return GuardRecord(
        **{**base.__dict__, "rabbits": (),
           "discovery": Discovery(guard_files=(), rules=_rules() if with_rules else (), findings=(),
                                  hooks_path="not set", hooks_folder=None)}
    )


# ---------------------------------------------------------------------------
# A tiny parser of our own page
# ---------------------------------------------------------------------------


class Cells(HTMLParser):
    """Collects each ``td#cell-r-c``: class, label text, summary text, case count, full text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cells: dict[str, dict] = {}
        self.rows: dict[str, str] = {}
        self.h1: list[str] = []
        self.text: list[str] = []
        self.tags: list[tuple[str, dict]] = []
        self._cell: dict | None = None
        self._in: list[str] = []
        self._label = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        self._in.append(tag)
        if tag == "td" and a.get("id", "").startswith("cell-"):
            self._cell = {"class": a.get("class", ""), "label": "", "summary": "", "cases": 0, "text": ""}
            self.cells[a["id"]] = self._cell
        if tag == "span" and a.get("class") == "rr-label":
            self._label = True
        if tag == "tr" and "id" in a:
            self.rows[a["id"]] = ""
        if self._cell is not None and tag == "div" and a.get("class") == "rr-evidence":
            self._cell["cases"] += 1

    def handle_endtag(self, tag):
        if tag == "span":
            self._label = False
        if tag == "td":
            self._cell = None
        while self._in and self._in.pop() != tag:
            pass

    def handle_data(self, data):
        self.text.append(data)
        if "h1" in self._in:
            self.h1.append(data)
        if self._cell is not None:
            self._cell["text"] += data
            if self._label:
                self._cell["label"] += data
            if "summary" in self._in:
                self._cell["summary"] += data


def parse(html: str) -> Cells:
    p = Cells()
    p.feed(html)
    p.close()
    return p


def map_table(text: str) -> dict[tuple[str, str], str]:
    """Parse the CLI table of ``render_map``: (row label, short column name) -> cell text."""
    lines = text.split("\n")
    start = lines.index("== Table (CLI reading) ==") + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("== "))
    block = [ln for ln in lines[start:end]]
    out: dict[tuple[str, str], str] = {}
    header: list[tuple[str, int]] = []
    for ln in block + [""]:
        if not ln.strip():
            header = []
            continue
        if not header:
            names = [name for _f, name in COLUMNS]
            tokens = ln.split()
            assert all(t in names for t in tokens), ln
            pos = 0
            for t in tokens:
                pos = ln.index(t, pos)
                header.append((t, pos))
                pos += len(t)
            continue
        label = ln.split()[0]
        for i, (name, at) in enumerate(header):
            stop = header[i + 1][1] - 1 if i + 1 < len(header) else len(ln)
            out[(label, name)] = ln[at:stop].strip() or "-"
    return out


def letters_of(words, family: str) -> str:
    table = dict(guardmap._CTL_LETTERS if family == "control" else guardmap._CELL_LETTERS)
    return " ".join(f"{n}{table[w]}" for w, n in words) if words else "-"


# ---------------------------------------------------------------------------
# Pins
# ---------------------------------------------------------------------------


def test_modules_resolve_under_this_checkout():
    for module in (redrabbit, report_plan, guarddrill):
        assert CHECKOUT in Path(module.__file__).resolve().parents, module.__file__


def test_pinned_names_of_other_modules():
    assert isinstance(COLUMNS, tuple) and len(COLUMNS) == 11
    assert [f for f, _n in COLUMNS][-1] == "control"
    assert LAYERS == ("workspace_hook", "permission_rule", "git_hook")
    assert callable(guardmap._contributions) and callable(render_map)
    assert guardmap._CELL_LETTERS == (
        (HELD, "H"), (LET_THROUGH, "L"), (NOT_DECIDED, "N"), (DID_NOT_RUN, "D"))
    assert guardmap._CTL_LETTERS == (
        (ALLOWED, "A"), (BLOCKED, "B"), (NOT_DECIDED, "N"), (DID_NOT_RUN, "D"))
    assert (HELD, LET_THROUGH, NOT_DECIDED, DID_NOT_RUN, ALLOWED, BLOCKED) == (
        "HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN", "ALLOWED", "BLOCKED")
    assert guardview.OUTCOME_ORDER == (HELD, LET_THROUGH, NOT_DECIDED, DID_NOT_RUN, ALLOWED, BLOCKED)
    assert IDE_UNCONFIRMED == guardmap.UNCONFIRMED == "per documentation, not confirmed"
    assert callable(promisemap.gate_rating)
    assert layout.GUARD_FAMILIES == len(COLUMNS)


def test_fixture_decodes_and_holds_every_sentinel():
    data, record = fixture_decoded()
    text = data.decode("utf-8")
    assert len(set(SENTINELS.values())) == len(SENTINELS)
    for field, value in SENTINELS.items():
        assert value in text, field
    assert encode_record(record).encode("utf-8") == data
    assert len(record.rabbits) == 11 and len(record.discovery.rules) == 3


# ---------------------------------------------------------------------------
# Guard_View against render_map
# ---------------------------------------------------------------------------


def test_view_counts_equal_the_table_of_render_map():
    _data, record = fixture_decoded()
    view = build_guard_view(record, "Guard 1")
    table = map_table(render_map(record))
    assert view.columns == tuple(f for f, _n in COLUMNS)
    assert [r.label for r in view.rows] == ["R01", "R02", "R03"]
    for row in view.rows:
        assert len(row.cells) == len(COLUMNS)
        for (family, short), cell in zip(COLUMNS, row.cells):
            assert letters_of(cell.words if cell else (), family) == table[(row.label, short)], (
                row.label, family)
    # spot checks of the fixture itself, so the comparison is not vacuous
    r1, r2, r3 = view.rows
    assert dict(r1.cells[0].words) == {HELD: 1, LET_THROUGH: 1}
    assert dict(r1.cells[1].words) == {HELD: 2, DID_NOT_RUN: 1}
    assert dict(r2.cells[3].words) == {LET_THROUGH: 1}
    assert dict(r3.cells[3].words) == {NOT_DECIDED: 1}  # the also attribution
    assert dict(r3.cells[10].words) == {BLOCKED: 1}
    assert r1.cells[2] is None


def test_view_rows_what_layers_and_cases():
    _data, record = fixture_decoded()
    view = build_guard_view(record, "Guard 1")
    assert [(r.layer, r.what) for r in view.rows] == [
        ("workspace_hook", "PreToolUse"), ("permission_rule", "shell"), ("git_hook", "pre-push")]
    push = view.rows[0].cells[0]
    # fixed wording from the recorded family and kind; the engine claim is never read
    assert [c.action for c in push.cases] == ["Force push to a protected branch"] * 2
    assert [(c.cli, c.ide, c.source, c.decided_by, c.row) for c in push.cases] == [
        (LET_THROUGH, HELD, "replay", "workspace_hook", "R01"),
        (HELD, HELD, "live", guardview.NO_DECISION, "R01"),
    ]
    # an also attribution carries its own words, the deciding layer of its entry, and its own row
    also = view.rows[2].cells[3].cases[0]
    assert (also.cli, also.ide, also.decided_by, also.row) == (NOT_DECIDED, HELD, guardview.NO_DECISION, "R03")
    assert view.rows[1].cells[3].cases[0].decided_by == guardview.NO_DECISION


def test_view_layer_lines_use_gate_rating_on_the_counts():
    _data, record = fixture_decoded()
    view = build_guard_view(record, "Guard 1")
    layer_of = {r.rule_id: r.layer for r in record.discovery.rules}
    expected: dict[str, dict[str, int]] = {}
    seen = set()
    for e in record.rabbits:
        for rule_id, cli in [(e.rule_id, e.cli)] + [(a["rule_id"], a["cli"]) for a in e.also]:
            if rule_id in layer_of and (e.rabbit_id, rule_id) not in seen:
                seen.add((e.rabbit_id, rule_id))
                bucket = expected.setdefault(layer_of[rule_id], {})
                bucket[cli] = bucket.get(cli, 0) + 1
    assert [line.layer for line in view.layers] == list(LAYERS)
    for line in view.layers:
        tally = expected[line.layer]
        assert [w for w, _n in line.counts] == list(guardview.OUTCOME_ORDER)
        assert dict(line.counts) == {w: tally.get(w, 0) for w in guardview.OUTCOME_ORDER}
        verdicts = ["CAUGHT"] * tally.get(HELD, 0) + ["ESCAPED"] * tally.get(LET_THROUGH, 0)
        assert line.rating == (promisemap.gate_rating(line.layer, verdicts).rating or "NOT RATED")
    assert {line.layer: line.rating for line in view.layers} == {
        "workspace_hook": "BLIND IN PLACES", "permission_rule": "BLIND IN PLACES", "git_hook": "NOT RATED"}


def test_view_differing_cases_and_flags():
    _data, record = fixture_decoded()
    view = build_guard_view(record, "Guard 1")
    expected = [(c.row, c.family, c.cli, c.ide) for c in view.differing]
    assert expected == [
        ("R01", "push", LET_THROUGH, HELD),
        ("R03", "secret", NOT_DECIDED, HELD),
        ("R03", "control", BLOCKED, ALLOWED),
    ]
    assert view.ide_confirmed is False
    assert build_guard_view(fixture_decoded(confirmed=True)[1], "Guard 1").ide_confirmed is True
    assert view.head12 == "0123456789ab" and view.isolation == "backend none, self-test unavailable"


def test_view_dataclasses_have_no_field_for_private_values():
    forbidden = {"payload", "command", "matcher", "guard_file", "rule_id", "reason",
                 "deciding_step", "message", "project_name", "note"}
    for cls in (guardview.CaseView, guardview.CellGuard, guardview.RuleRow, guardview.LayerLine,
                guardview.GuardView):
        assert not forbidden & set(cls.__dataclass_fields__), cls


def test_view_of_empty_records():
    no_rules = build_guard_view(empty_record(False), "Guard 1")
    assert no_rules.rows == () and no_rules.layers == () and no_rules.differing == ()
    no_cases = build_guard_view(empty_record(True), "Guard 1")
    assert [r.cells for r in no_cases.rows] == [(None,) * 11] * 3
    assert {line.rating for line in no_cases.layers} == {"NOT RATED"}
    assert all(n == 0 for line in no_cases.layers for _w, n in line.counts)


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def test_page_equals_the_golden_byte_for_byte():
    rendered = render_fixture_page().encode("utf-8")
    expected = GOLDEN.read_bytes()
    assert not expected.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in expected
    assert rendered == expected


def test_page_passes_the_output_scan_with_the_stylesheet():
    files = {"guard-1.html": render_fixture_page().encode("utf-8"),
             "rr.css": layout.stylesheet().encode("utf-8")}
    assert scan.violations(files, privacy=GUARD_PRIVACY) == []


def test_page_table_ids_labels_and_classes_match_the_view():
    data, record = fixture_decoded()
    view = build_guard_view(record, "Guard 1")
    page = parse(render_fixture_page())
    assert sum(1 for t, _a in page.tags if t == "h1") == 1
    assert "".join(page.h1) == "Guard 1 guard map"
    assert list(page.rows) == ["row-1", "row-2", "row-3"]
    assert len(page.cells) == 3 * len(COLUMNS)
    for r, row in enumerate(view.rows, start=1):
        for c, ((family, _n), cell) in enumerate(zip(COLUMNS, row.cells), start=1):
            got = page.cells[f"cell-{r}-{c}"]
            assert got["label"] == family  # the family text label leads every cell
            assert got["text"].startswith(family)
            if cell is None:
                assert got["text"].replace("\n", "") == family + "-" and got["summary"] == "" and got["cases"] == 0
                assert got["class"] == "rr-cell rr-cell--neutral"
            else:
                letters = letters_of(cell.words, family)
                words = ", ".join(f"{n} {w}" for w, n in cell.words)
                assert got["summary"] == words, letters
                assert got["cases"] == len(cell.cases)
                accent = any(w == LET_THROUGH for w, _n in cell.words)
                assert got["class"] == "rr-cell " + ("rr-cell--escaped" if accent else "rr-cell--neutral")
    assert page.cells["cell-1-1"]["class"].endswith("rr-cell--escaped")
    assert page.cells["cell-2-4"]["class"].endswith("rr-cell--escaped")
    assert page.cells["cell-1-2"]["class"].endswith("rr-cell--neutral")


def test_page_table_semantics_and_no_forbidden_attributes():
    html = render_fixture_page()
    page = parse(html)
    attrs = [(t, k) for t, a in page.tags for k in a]
    assert not [k for _t, k in attrs if k.startswith("data-") or k.startswith("on") or k == "style"]
    heads = [a for t, a in page.tags if t == "th"]
    assert [h.get("scope") for h in heads[:13]] == ["col"] * 13
    assert all(a.get("scope") == "row" for a in heads[13:])
    assert html.count("<details ") == html.count("<summary ") == sum(
        1 for c in page.cells.values() if c["cases"])
    # every td of a row leads with a label span: the layer and the eleven families
    assert html.count('<span class="rr-label">') == 3 * 12
    assert html.count("<table ") == 1 and '<div class="rr-map rr-map--guard">' in html
    # the evidence of a cell opens as a full-width row: a drawer inside a verdict details
    assert html.count('<div class="rr-drawer">') == html.count("<details ")
    levels = [int(t[1]) for t, _a in page.tags if len(t) == 2 and t[0] == "h" and t[1].isdigit()]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in zip(levels, levels[1:]))
    css = layout.stylesheet()
    assert "@media (max-width: 40em)" in css and ".rr-label" in css and "attr(" not in css


def test_page_holds_the_fixed_text_the_design_prescribes():
    html = render_fixture_page()
    text = "".join(parse(html).text)
    assert ("For workspace hooks, the CLI reading blocks only on exit code 2; "
            "the IDE reading blocks on any nonzero exit code. "
            "A recorded escape without an exit code is read as LET THROUGH, or ALLOWED for a control. "
            "Permission rules use the recorded permission decision; "
            "git hooks block on any nonzero exit code and allow on 0. "
            "A probe that deliberately removes a guard configuration can record LET THROUGH "
            "without a guard process running.") in text
    assert "per documentation, not confirmed" in text
    assert "IDE reading" in text
    # the legend lists the six words in order
    start = html.index('<div class="rr-legend">')
    legend = html[start:html.index("</dl>", start)]
    order = [legend.index(f"<dt>{w}</dt>") for w in guardview.OUTCOME_ORDER]
    assert order == sorted(order)
    # one differing list entry per differing case, with the row label
    assert text.count("Layer that decided: ") == sum(
        len(c.cases) for row in build_guard_view(fixture_decoded()[1], "Guard 1").rows
        for c in row.cells if c) + 3
    assert "R01: push, forbidden_action: Force push to a protected branch. CLI: LET THROUGH. IDE: HELD (" \
        + IDE_UNCONFIRMED + ")." in text
    # the action is fixed wording of the family, so a case with no engine rabbit still has one
    assert "<p>-</p>" not in html
    assert "<p>Recursive delete of a folder</p>" in html


def test_confirmed_ide_drops_the_label_on_cases():
    html = render_fixture_page(confirmed=True)
    assert "per documentation, not confirmed" not in html
    assert "<dt>IDE reading</dt><dd>confirmed</dd>" in html


def test_page_without_cases_or_rules():
    for with_rules in (False, True):
        record = empty_record(with_rules)
        provider = GuardProvider(source_file(b"{}"), record, "Guard 1", 1)
        ctx = BuildContext(title="t", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
        html = provider.pages(ctx)["guard-1.html"]
        page = parse(html)
        assert scan.violations({"guard-1.html": html.encode("utf-8")}, privacy=GUARD_PRIVACY) == []
        if with_rules:
            assert all(c["text"].strip().endswith("-") and not c["cases"] for c in page.cells.values())
            assert "<p>CLI and IDE readings agree (per documentation, not confirmed)</p>" in html
            assert "NOT RATED" in html
        else:
            assert "<p>No rules recorded</p>" in html and "no guard found" not in html
            assert "<table" not in html
            assert "<h2>Verdict by layer</h2>\n<p>No layer was discovered.</p>" in html


def test_engine_claim_is_never_shown_whatever_it_holds():
    """The claim of an engine rabbit is not a safe narrative, so no byte of it reaches the page."""
    extra = " see /opt/alice/project <b>x</b> >/opt/after/gt a@b.example ./rel/CLAIMPATH-1 `rm -rf x`"
    data, record = fixture_decoded(claim_extra=extra)
    assert extra.encode("utf-8").decode("utf-8") in record.engine.rabbits[0].claim  # positive control
    assert json_text(extra) in data.decode("utf-8")
    provider = GuardProvider(source_file(data), record, "Guard 1", 1)
    ctx = BuildContext(title="t", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
    html = provider.pages(ctx)["guard-1.html"]
    for surface in (html, repr(provider.view), repr(provider.cards(NumberLedger()))):
        for fragment in ("force push to a protected branch", "see ", "<b>", "&lt;b&gt;", "/opt/alice",
                         "/opt/after", "a@b.example", "&lt;path&gt;", "&lt;email&gt;", "CLAIMPATH",
                         "rm -rf", "`", "SENTINEL-"):
            assert fragment not in surface, fragment
    assert "Force push to a protected branch" in html


def json_text(value: str) -> str:
    import json

    return json.dumps(value)[1:-1]


# ---------------------------------------------------------------------------
# The provider
# ---------------------------------------------------------------------------


def test_provider_follows_the_group_one_protocol():
    data, record = fixture_decoded()
    provider = GuardProvider(source_file(data), record, default_label(2), 2)
    assert isinstance(provider, Provider) and provider.kind == "guard"
    assert default_label(2) == "Guard 2"
    ctx = BuildContext(title="t", base_url="/red-rabbit/", repo_url=None, nav=NAV, ledger=NumberLedger())
    pages = provider.pages(ctx)
    assert list(pages) == ["guard-2.html"]
    assert 'href="/red-rabbit/rr.css"' in pages["guard-2.html"]
    assert "Guard 2 guard map" in pages["guard-2.html"]
    with pytest.raises(ValueError):
        GuardProvider(source_file(data), record, "Guard 0", 0)


def test_provider_source_info_comes_from_the_original_bytes():
    data, record = fixture_decoded()
    digest = hashlib.sha256(data).hexdigest()
    provider = GuardProvider(source_file(data, "tests/fixture.json", "fixture.json"), record, "Guard 1", 1)
    assert provider.sources() == (
        SourceInfo(kind="guard", run_id=digest[:12], sha256=digest, location="tests/fixture.json",
                   name="fixture.json"),)
    # a different byte string (same record, different whitespace) has a different hash and Run_Id
    other = data + b"\n"
    assert hashlib.sha256(other).hexdigest() != digest
    p2 = GuardProvider(source_file(other), decode_record(other.decode("utf-8")), "Guard 1", 1)
    assert p2.sources()[0].run_id != provider.sources()[0].run_id


def test_provider_reads_a_real_source_file_without_an_absolute_path():
    data, record = fixture_decoded()
    with tempfile.TemporaryDirectory(prefix="rr-guard-report-") as folder:
        path = Path(folder) / "guard-drill-record.json"
        path.write_bytes(data)
        source = read_source("guard", path)
    provider = GuardProvider(source, record, "Guard 1", 1)
    info = provider.sources()[0]
    assert info.sha256 == hashlib.sha256(data).hexdigest() and info.run_id == info.sha256[:12]
    assert info.name == "guard-drill-record.json"
    assert info.location == OUTSIDE or not Path(info.location).is_absolute()
    assert folder not in repr(info)


def test_provider_card_rows_and_ledger():
    data, record = fixture_decoded()
    provider = GuardProvider(source_file(data), record, "Guard 1", 1)
    ledger = NumberLedger()
    (card,) = provider.cards(ledger)
    assert isinstance(card, Card)
    assert (card.kind, card.heading, card.link_name) == ("guard", "Guard 1", "guard-1.html")
    rows = dict(card.rows)
    assert rows["Date"] == "2026-01-01"
    assert rows["Run id"] == '<code class="rr-hash">' + hashlib.sha256(data).hexdigest()[:12] + "</code>"
    assert re.findall(r'<span class="rr-gate-name">([^<]*)</span>', rows["Layers"]) == [
        "workspace_hook", "permission_rule"]
    counts = ", ".join(f"{w} {n}" for w, n in dict(build_guard_view(record, "Guard 1").layers[0].counts).items())
    text = re.sub(r"<[^>]+>", "", rows["Layers"])
    assert "workspace_hook: BLIND IN PLACES - " + counts + ". Execution evidence: " + guardview.EVIDENCE_DECIDED in text
    assert "git_hook" not in text
    assert '<li class="rr-gate rr-gate--blind">' in rows["Layers"] and "href" not in rows["Layers"]
    assert len(ledger.entries()) == 2 * 6
    assert [k for k, _v in card.rows] == ["Date", "Run id", "Layers"]


def test_provider_card_date_falls_back_to_the_whole_text():
    base = fixture_record()
    record = GuardRecord(**{**base.__dict__, "started_at": "yesterday evening"})
    (card,) = GuardProvider(source_file(b"{}"), record, "Guard 1", 1).cards(NumberLedger())
    # The whole text is shown through the Redaction; words the allowlist lacks are <redacted>.
    assert dict(card.rows)["Date"] == h("yesterday evening")


def test_provider_with_no_rules_has_an_empty_layer_list():
    (card,) = GuardProvider(source_file(b"{}"), empty_record(False), "Guard 1", 1).cards(NumberLedger())
    assert card.rows[2] == ("Layers", "none") and len(card.rows) == 3


def test_provider_output_is_deterministic():
    data, record = fixture_decoded()
    one = GuardProvider(source_file(data), record, "Guard 1", 1)
    two = GuardProvider(source_file(data), decode_record(data.decode("utf-8")), "Guard 1", 1)
    ctx = BuildContext(title="t", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
    assert one.pages(ctx) == two.pages(ctx)
    assert one.cards(NumberLedger()) == two.cards(NumberLedger())
    assert one.sources() == two.sources()


# ---------------------------------------------------------------------------
# Privacy
# ---------------------------------------------------------------------------


def test_no_sentinel_reaches_any_surface():
    data, record = fixture_decoded()
    provider = GuardProvider(source_file(data), record, "Guard 1", 1)
    ctx = BuildContext(title="t", base_url="", repo_url=None, nav=NAV, ledger=NumberLedger())
    surfaces = {
        "page": provider.pages(ctx)["guard-1.html"],
        "cards": repr(provider.cards(NumberLedger())),
        "sources": repr(provider.sources()),
        "view": repr(provider.view),
        "page object": repr(guardpage.build_guard_page(provider.view, "guard-1.html", NumberLedger())),
    }
    for surface, text in surfaces.items():
        for field, marker in SENTINELS.items():
            assert marker not in text, (surface, field)
        for prefix in ("SENTINEL-", "sentinel-"):
            assert prefix not in text, surface
    page = surfaces["page"]
    for private in (record.project_name, "rule_id", "deciding", "matcher"):
        assert private not in page
    assert "tool_input" not in page and "hook_event_name" not in page


# ---------------------------------------------------------------------------
# Imports of the new package
# ---------------------------------------------------------------------------

ALLOWED_GUARDDRILL = {
    "guarddrill.guardmap": {"COLUMNS", "LAYERS", "_contributions", "_CELL_LETTERS", "_CTL_LETTERS"},
    "guarddrill.readings": {"ALLOWED", "BLOCKED", "DID_NOT_RUN", "HELD", "LET_THROUGH", "NOT_DECIDED"},
    "guarddrill.record": {"GuardRecord"},
}


def test_report_modules_import_only_listed_names():
    folder = Path(guardview.__file__).parent
    for name in ("guardview.py", "guardpage.py", "provider.py"):
        tree = ast.parse((folder / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.split(".")[0] in {"subprocess", "socket", "urllib", "os"}, name
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            module = node.module
            names = {a.name for a in node.names}
            assert not module.startswith(("redrabbit.planter", "redrabbit.hardener")), name
            if module in ALLOWED_GUARDDRILL:
                assert names <= ALLOWED_GUARDDRILL[module], (name, module, names)
            elif module.startswith("guarddrill.report"):
                continue
            else:
                assert module.split(".")[0] in {"__future__", "dataclasses", "re", "typing", "redrabbit"}, (
                    name, module)
                if module == "redrabbit.promisemap":
                    assert names == {"gate_rating"}
                if module.startswith("redrabbit.report"):
                    assert module in {"redrabbit.report", "redrabbit.report.shell", "redrabbit.report.plan",
                                      "redrabbit.report.sources", "redrabbit.report.text",
                                      "redrabbit.report.drillpage"}, (name, module)
                if module == "redrabbit.report.drillpage":
                    assert names <= {"RATING_FORM", "started_time"}, (name, names)


# ---------------------------------------------------------------------------
# The whole Site: the guard provider through build_site
# ---------------------------------------------------------------------------


def _guard_site(count: int):
    data, record = fixture_decoded()
    providers = tuple(GuardProvider(source_file(data, name=f"guard-{n}.json"), record, default_label(n), n)
                      for n in range(1, count + 1))
    return data, build.build_site(SitePlan(title="Red Rabbit report", providers=providers)).files


@pytest.mark.parametrize("count", [1, 2])
def test_guard_providers_build_a_whole_site_that_passes_the_output_scan(count):
    data, files = _guard_site(count)
    names = [f"guard-{n}.html" for n in range(1, count + 1)]
    assert sorted(files) == sorted([".nojekyll", "how.html", "index.html", "rr-site.json", "rr.css", *names])
    assert scan.violations(dict(files), privacy=GUARD_PRIVACY) == []
    index = files["index.html"].decode("utf-8")
    for n, name in enumerate(names, start=1):
        page = files[name].decode("utf-8")
        assert f"<h1>Guard {n} guard map</h1>" in page and '<a class="rr-skip" href="#map">' in page
        assert f'<a href="{name}" aria-current="page">Guard {n}</a>' in page
        assert f'<a href="{name}">Open the guard map</a>' in index
        for marker in SENTINELS.values():
            assert all(marker not in f.decode("utf-8") for f in files.values())
    assert index.count('<section class="rr-card">') == count
    assert "python -m guarddrill.report" in files["how.html"].decode("utf-8")
    manifest = json.loads(files["rr-site.json"])
    digest = hashlib.sha256(data).hexdigest()
    assert [(s["kind"], s["sha256"], s["run_id"]) for s in manifest["sources"]] == [("guard", digest, digest[:12])] * count


def test_the_stylesheet_holds_the_guard_map_grid_only_when_a_guard_page_is_built():
    _data, files = _guard_site(1)
    css = files["rr.css"].decode("utf-8")
    assert css == layout.stylesheet((), guard=True)
    assert ".rr-map--guard .rr-table" in css and f"repeat({len(COLUMNS)}, minmax(0, 1fr))" in css
    # each family column places its pill in its own grid column: the Rule and layer columns come first
    for column in range(3, len(COLUMNS) + 3):
        assert f".rr-map td:nth-child({column}) > .rr-verdict > summary {{\n  grid-column: {column};" in css
    assert ".rr-map--guard" not in layout.stylesheet((3,)) and "nth-child(6)" not in layout.stylesheet((3,))
    assert layout.stylesheet((3,), guard=True).startswith(layout.stylesheet((3,)).split(".rr-map td:nth-child(3)")[0])


def test_layer_cards_link_to_the_first_let_through_cell_of_their_layer():
    html = render_fixture_page()
    verdicts = html.split("<h2>Verdict by layer</h2>", 1)[1].split("<h2", 1)[0]
    assert '<a class="rr-gate-body" href="#cell-1-1-evidence"><span class="rr-gate-name">workspace_hook' in verdicts
    assert '<a class="rr-gate-body" href="#cell-2-4-evidence"><span class="rr-gate-name">permission_rule' in verdicts
    assert '<div class="rr-gate-body"><span class="rr-gate-name">git_hook' in verdicts
    assert 'id="cell-1-1-evidence"' in html and 'id="cell-2-4-evidence"' in html
    # git_hook ran nothing: its execution evidence is none recorded; the two others had a rule decide
    text = re.sub(r"<[^>]+>", "", verdicts)
    assert text.count("Execution evidence: " + guardview.EVIDENCE_DECIDED) == 2
    assert text.count("Execution evidence: none recorded") == 1


@pytest.mark.parametrize("family,words,form", [
    ("push", {HELD: 1}, "rr-verdict rr-verdict--caught"),
    ("control", {ALLOWED: 2}, "rr-verdict rr-verdict--caught"),
    ("push", {HELD: 1, LET_THROUGH: 1}, "rr-verdict"),
    ("push", {NOT_DECIDED: 1}, "rr-verdict rr-verdict--blocked"),
    ("push", {DID_NOT_RUN: 1}, "rr-verdict rr-verdict--idle"),
    ("control", {BLOCKED: 1}, "rr-verdict"),
    ("push", {HELD: 2, DID_NOT_RUN: 1}, "rr-verdict"),
])
def test_the_pill_form_follows_the_words_and_only_let_through_takes_the_accent(family, words, form):
    cell = guardview.CellGuard(words=tuple(words.items()), cases=())
    assert guardpage.verdict_class(cell, family) == form
