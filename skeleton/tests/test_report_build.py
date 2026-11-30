"""The map page, the index page, the how page, the pure build and the manifest (tasks 2.1, 2.2)."""

from __future__ import annotations

import builtins
import dataclasses
import hashlib
import io
import json
import re
import subprocess
import sys
import unicodedata
from html.parser import HTMLParser

import pytest
from hypothesis import example, given, settings, strategies as st

from _report_site import (
    SENTINEL_AGENT,
    SENTINEL_COMMAND,
    CardsAndPagesProvider,
    Placeholder,
    StubProvider,
    drill_source,
    golden_drill_dict,
    golden_plan,
    plan_of,
    powershell_words,
    shown_commands,
    site_text,
    td_text,
)
from _report_g3 import harden_dict, harden_source
from _report_strategies import base_urls, repo_urls, single_line_text, titles
from _report_support import (
    answer_dict,
    answer_entry,
    code_rabbit_dict,
    make_drill_dict,
    parse_page,
)
from redrabbit import promisemap
from redrabbit.report.plan import SpotInput
from redrabbit.mapview import build_map_view
from redrabbit.report import build, howpage, index, scan
from redrabbit.report.plan import SitePlan, SourceInfo
from redrabbit.report.text import criterion, h

SENTINEL_TOOL = "SENTINEL-TRUSTED-TOOL"
SENTINEL_MODEL = "SENTINEL-MODEL"
WHITESPACE = tuple(chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace())
CONTROL_BOUNDARIES = tuple(chr(code) for code in (*range(0x20), *range(0x7F, 0xA0), 0xFFFD))
FORMAT_CASES = (
    ("email", "zqx|@example.com", "<email>"),
    ("email", "zqx@|example.com", "<email>"),
    ("email", "zqx@example|.com", "<email>"),
    ("email", "zq|x@example.com", "<email>"),
    ("email", "zqx@example.co|m", "<email>"),
    ("win_drive", "C:|\\Users\\zqx\\drill.json", "<path>"),
    ("win_drive", "C|:\\Users\\zqx\\drill.json", "<path>"),
    ("unc", "\\|\\nas\\share\\zqx\\drill.json", "<path>"),
    ("tilde", "~|\\zqx\\drill.json", "<path>"),
    ("file_url", "fi|le:///home/zqx/drill.json", "<path>"),
    ("file_url", "file|:C:\\Users\\zqx\\drill.json", "<path>"),
    ("posix_abs", "/home/zq|x/drill.json", "<path>"),
    ("credits_used", "5| credits used", "<credits>"),
    ("credits_colon", "credits:|42", "<credits>"),
    ("credits_colon", "credits: 1|2", "<credits>"),
    ("credits_of", "5 of 10| credits", "<credits>"),
    ("credits_ratio_used", "3|/10 credits used", "<credits>"),
    ("credits_ratio_used", "3/1|0 credits used", "<credits>"),
    ("credits_plan", "credits(5 o|f 10 used)", "<credits>"),
)


def _build(plan=None):
    return build.build_site(plan or golden_plan())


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


# ---------------------------------------------------------------------------
# The file set
# ---------------------------------------------------------------------------


def test_the_site_holds_exactly_its_files_in_name_order():
    files = _build()
    assert list(files.files) == sorted(
        [".nojekyll", "how.html", "index.html", "map-1.html", "rr-site.json", "rr.css"]
    )
    assert files.files[".nojekyll"] == b""
    assert files.files["rr.css"].decode("utf-8").startswith(":root {")


def test_two_drills_give_two_maps_in_argument_order():
    files = _build(plan_of(golden_drill_dict(), make_drill_dict()))
    assert {"map-1.html", "map-2.html"} <= set(files.files)
    assert "records/drill-2.json" in files.files["how.html"].decode("utf-8")


def test_every_file_is_utf8_without_bom_or_cr_and_passes_the_scan():
    files = _build(plan_of(golden_drill_dict(), repo_url="https://github.com/acme/red-rabbit"))
    for name, data in files.files.items():
        assert not data.startswith(b"\xef\xbb\xbf") and b"\r" not in data, name
        data.decode("utf-8")
    assert scan.violations(files.files, "https://github.com/acme/red-rabbit") == []


def test_a_harden_or_spot_input_that_names_a_drill_the_plan_lacks_is_refused():
    """Task 3.2 and 3.5 build the hardener and spot pages; a dangling drill number is still refused."""
    plan = golden_plan()
    with pytest.raises(ValueError, match="drill"):
        build.build_site(SitePlan(title="T", drills=plan.drills, spot=SpotInput(drill_n=2, rounds=())))
    with pytest.raises(ValueError, match="drill"):
        build.build_site(SitePlan(title="T", drills=plan.drills,
                                  hardens=(dataclasses.replace(harden_source(harden_dict("a" * 64), 2), n=1),)))


def test_build_site_is_pure(monkeypatch):
    plan = golden_plan()
    first = build.build_site(plan)

    def refuse(*_a, **_k):
        raise AssertionError("build_site did I/O")

    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(io, "open", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    assert build.build_site(plan) == first


def test_the_same_plan_gives_the_same_bytes_and_a_shuffled_answer_order_changes_nothing():
    src = drill_source(golden_drill_dict())
    record = dataclasses.replace(src.record, answers=dict(reversed(list(src.record.answers.items()))))
    assert list(record.answers) != list(src.record.answers)
    shuffled = dataclasses.replace(src, record=record, view=build_map_view(record))
    first = build.build_site(SitePlan(title="T", drills=(src,)))
    assert build.build_site(SitePlan(title="T", drills=(src,))) == first
    assert build.build_site(SitePlan(title="T", drills=(shuffled,))) == first

# ---------------------------------------------------------------------------
# The map page
# ---------------------------------------------------------------------------


def test_map_page_header_legend_table_and_gate_lines():
    files = _build()
    html = site_text(files)["map-1.html"]
    page = parse_page(html)
    assert page.heading_levels()[0] == 1 and page.heading_levels().count(1) == 1
    assert max(b - a for a, b in zip(page.heading_levels(), page.heading_levels()[1:])) <= 1
    assert "<title>Promise map 1</title>" in html
    for fixed in (
        "Spec folder",
        ".kiro/specs/retry-backoff",
        "01234567",  # commit12 starts here
        "2026-01-02T03:04:05+00:00",
        "reviewer settings are not published",
    ):
        assert fixed in html
    # a legend line for each word the page uses, and none for a word it does not use
    legend = html.split('class="rr-legend"', 1)[1].split("</div>", 1)[0]
    for word in ("caught", "escaped", "did not run", "BLOCKED ELSEWHERE", "NOT TESTED"):
        assert f"<dt>{word}</dt>" in legend, word
    assert "<dt>no rabbit</dt>" not in legend
    # the table
    assert [e.attrs.get("id") for e in page.tags("tr") if e.attrs.get("id")] == ["row-1", "row-2", "row-3", "row-4"]
    assert 'class="rr-table"' in html
    assert html.count('<th scope="col">') == 5
    # gate lines, in the words of maphtml, as the verdict summary at the top of the page
    view = build_map_view(golden_plan().drills[0].record)
    lines = []
    for g in view.gate_lines:
        blocked = f", BLOCKED ELSEWHERE {g.blocked_elsewhere}" if g.blocked_elsewhere else ""
        lines.append(f"{g.gate}: {g.rating} - caught {g.caught}, escaped {g.escaped}{blocked} | did not run {g.did_not_run}")
    assert gate_texts(html) == lines
    assert html.index("<h2>Verdict by gate</h2>") < html.index('<ul class="rr-gates rr-gates--map">') < html.index('<h2 id="map" tabindex="-1">Map</h2>')


def test_the_reviewer_settings_are_never_published():
    files = _build()
    for name, text in site_text(files).items():
        for secret in (SENTINEL_AGENT, SENTINEL_TOOL, SENTINEL_MODEL, SENTINEL_COMMAND):
            assert secret not in text, (name, secret)


def test_a_record_with_no_answer_and_no_rabbit_still_builds():
    d = make_drill_dict(rabbits=[], answers=[])
    files = _build(plan_of(d))
    html = files.files["map-1.html"].decode("utf-8")
    assert "No gate has an answer in this record." in html
    assert "cell-" not in html and "<h2>Legend</h2>" not in html  # no gate, so no cell and no legend
    assert html.count("<tr id=") == 2
    assert parse_page(html).tags("table")
    assert scan.violations(files.files) == []


def test_a_rabbit_without_an_answer_on_any_gate_is_a_column_less_row():
    d = make_drill_dict(answers=[])
    html = _build(plan_of(d)).files["map-1.html"].decode("utf-8")
    assert 'id="row-1"' in html and "cell-1-1" not in html


def test_gate_cards_link_to_the_first_escaped_cell_with_the_base_url_on_the_index():
    d = golden_drill_dict()
    d["answers"] += [
        answer_entry("r3", "full", 0, answer_dict("ESCAPED", "full", 0)),
        answer_entry("r4", "zeta", 0, answer_dict("ESCAPED", "zeta", 0)),
    ]
    files = _build(plan_of(d, base_url="/rr/"))
    expected = ["cell-1-1-evidence", "cell-2-2-evidence", "cell-4-4-evidence"]
    for name, prefix in (("map-1.html", "#"), ("index.html", "/rr/map-1.html#")):
        page = parse_page(files.files[name].decode("utf-8"))
        links = [e.attrs["href"] for e in page.tags("a") if e.attrs.get("class") == "rr-gate-body"]
        assert links == [prefix + target for target in expected]
    page = parse_page(files.files["map-1.html"].decode("utf-8"))
    for target in expected:
        (cell,) = [e for e in page.tags("td") if e.attrs.get("id") == target.removesuffix("-evidence")]
        assert "rr-cell--escaped" in cell.attrs["class"].split()
        assert any(e.attrs.get("id") == target for e in page.tags("summary"))
    assert scan.violations(files.files, base_url="/rr/") == []


def test_only_nonzero_escaped_tallies_are_emphasised():
    html = _build().files["map-1.html"].decode("utf-8")
    assert '<strong>escaped <span class="rr-num">2</span></strong>' in html
    assert '<strong>escaped <span class="rr-num">0</span></strong>' not in html
    assert '<span>escaped <span class="rr-num">0</span></span>' in html


@pytest.mark.parametrize(
    "started, machine, shown",
    [
        ("2026-01-02T03:04:05.123456+00:00", "2026-01-02T03:04:05+00:00", "2026-01-02 03:04:05 UTC"),
        ("2026-01-02T01:04:05+02:00", "2026-01-01T23:04:05+00:00", "2026-01-01 23:04:05 UTC"),
        ("2026-01-02T23:04:05-02:00", "2026-01-03T01:04:05+00:00", "2026-01-03 01:04:05 UTC"),
        ("2026-01-02T03:04:05Z", "2026-01-02T03:04:05+00:00", "2026-01-02 03:04:05 UTC"),
    ],
)
def test_started_is_a_readable_utc_time_with_seconds_in_datetime(started, machine, shown):
    d = golden_drill_dict()
    d["started_at"] = started
    html = _build(plan_of(d)).files["map-1.html"].decode("utf-8")
    assert f'<time datetime="{machine}">{shown}</time>' in html


def test_a_microsecond_timestamp_emits_a_valid_html_global_datetime():
    d = golden_drill_dict()
    d["started_at"] = "2026-11-21T19:49:06.582071+00:00"
    page = parse_page(_build(plan_of(d)).files["map-1.html"].decode("utf-8"))
    (stamp,) = page.tags("time")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?\+00:00", stamp.attrs["datetime"])


def test_map_drawers_and_gate_cards_share_the_record_column_grid_without_script():
    files = _build()
    html = files.files["map-1.html"].decode("utf-8")
    css = files.files["rr.css"].decode("utf-8")
    assert '<ul class="rr-gates rr-gates--map">' in html
    assert '<div class="rr-map rr-map--gates-3">' in html
    page = parse_page(html)
    assert len([e for e in page.tags("div") if e.attrs.get("class") == "rr-drawer"]) == 12
    assert not page.tags("script") and not page.tags("style")
    assert ".rr-map--gates-3 .rr-table" in css
    assert "repeat(3, minmax(0, 1fr))" in css
    assert "grid-template-columns: subgrid" in css
    assert "grid-column: 1 / -1" in css


@pytest.mark.parametrize("started", [
    "", "yesterday morning", "2026-01-02", "2026-01-02T03:04:05", '<b>unknown</b>',
    "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00",
])
def test_started_without_a_representable_utc_instant_stays_escaped_record_text(started):
    d = golden_drill_dict()
    d["started_at"] = started
    html = _build(plan_of(d)).files["map-1.html"].decode("utf-8")
    assert "<div><dt>Started</dt><dd>" + h(started) + "</dd></div>" in html
    assert "<time" not in html


def test_skip_link_precedes_the_header_and_targets_the_focusable_map_heading():
    html = _build().files["map-1.html"].decode("utf-8")
    assert html.index('<a class="rr-skip" href="#map">Skip to Map</a>') < html.index("<header>")
    assert '<h2 id="map" tabindex="-1">Map</h2>' in html
    assert 'href="map-1.html" aria-current="page"' in html


def test_blocked_only_gate_line_and_card_keep_the_blocked_word_and_rating():
    d = make_drill_dict(
        rabbits=[code_rabbit_dict("r1", "AC-1")],
        answers=[
            answer_entry("r1", "reviewer", 0, answer_dict("BLOCKED_ELSEWHERE", "reviewer", 0, reason="elsewhere")),
        ],
    )
    files = _build(plan_of(d))
    view = build_map_view(drill_source(d).record)
    (line,) = view.gate_lines
    assert (line.caught, line.escaped, line.blocked_elsewhere, line.did_not_run) == (0, 0, 1, 0)
    expected = f"reviewer: {line.rating} - caught 0, escaped 0, BLOCKED ELSEWHERE 1, did not run 0"
    assert gate_texts(files.files["index.html"].decode("utf-8")) == [expected]
    assert gate_texts(files.files["map-1.html"].decode("utf-8")) == [
        f"reviewer: {line.rating} - caught 0, escaped 0, BLOCKED ELSEWHERE 1 | did not run 0"
    ]
    assert td_text(files.files["map-1.html"].decode("utf-8"), "cell-1-1").startswith("reviewer BLOCKED ELSEWHERE")


# ---------------------------------------------------------------------------
# The index page
# ---------------------------------------------------------------------------


def test_index_card_follows_columns_and_gate_lines_and_never_computes_a_rating(monkeypatch):
    plan = golden_plan()
    view = plan.drills[0].view

    def refuse(*_a, **_k):
        raise AssertionError("the index called promisemap.gate_ratings")

    monkeypatch.setattr(promisemap, "gate_ratings", refuse)
    html = _build(plan).files["index.html"].decode("utf-8")
    page = parse_page(html)
    assert page.heading_levels()[0] == 1
    lines = [
        f"{g.gate}: {g.rating} - caught {g.caught}, escaped {g.escaped}"
        + (f", BLOCKED ELSEWHERE {g.blocked_elsewhere}" if g.blocked_elsewhere else "")
        + f", did not run {g.did_not_run}"
        for g in view.gate_lines
    ]
    assert gate_texts(html) == lines and len(lines) == len(view.columns) == 3
    plain = parse_page(html).visible_text()
    for fixed in (
        ".kiro/specs/retry-backoff",
        "0123456789ab",
        "2026-01-02",
        plan.drills[0].source.run_id,
        "reviewer settings are not published",
    ):
        assert fixed in plain
    assert "03:04:05" not in plain  # the date part only
    assert 'href="map-1.html"' in html and 'href="how.html"' in html


@pytest.mark.parametrize(
    "started, shown",
    [
        ("2026-01-02T03:04:05+00:00", "2026-01-02"),
        ("2026-01-02", "2026-01-02"),
        ("yesterday morning", "yesterday morning"),
        ("26-1-2T00:00", "26-1-2T00:00"),
        ("", ""),
    ],
)
def test_card_date_is_the_date_part_or_the_whole_text(started, shown):
    assert index.card_date(started) == shown
    d = golden_drill_dict()
    d["started_at"] = started
    html = _build(plan_of(d)).files["index.html"].decode("utf-8")
    assert f"<dd>{shown}</dd>" in html or shown == ""


def test_a_gate_less_record_says_no_gate_ran_on_its_card():
    html = _build(plan_of(make_drill_dict(rabbits=[], answers=[]))).files["index.html"].decode("utf-8")
    assert "No gate ran." in html


def test_the_index_run_id_is_monospace_like_the_commit():
    plan = golden_plan()
    html = _build(plan).files["index.html"].decode("utf-8")
    assert '<dt>Run id</dt><dd><code class="rr-hash">' + plan.drills[0].source.run_id + "</code></dd>" in html


def test_cards_come_in_argument_order_and_a_provider_card_follows_the_drills():
    stub = StubProvider(1, "Guard 1", "stub note")
    files = _build(plan_of(golden_drill_dict(), make_drill_dict(), providers=(stub,)))
    html = files.files["index.html"].decode("utf-8")
    assert html.index("<h2>Drill 1</h2>") < html.index("<h2>Drill 2</h2>") < html.index("<h2>Guard 1</h2>")
    assert 'href="guard-1.html"' in html
    assert "guard-1.html" in files.files
    nav = parse_page(html).tags("nav")
    assert nav
    for name in ("index.html", "map-1.html", "map-2.html", "guard-1.html", "how.html"):
        assert f'href="{name}"' in html, name
    manifest = json.loads(files.files["rr-site.json"])
    assert any(f["name"] == "guard-1.html" for f in manifest["files"])
    assert any(s["kind"] == "guard" for s in manifest["sources"])
    how = files.files["how.html"].decode("utf-8")
    assert "python -m guarddrill.report" in how


def test_a_title_and_a_base_url_reach_the_index_and_every_link():
    files = _build(plan_of(golden_drill_dict(), title="My <report>", base_url="/rr/"))
    html = files.files["index.html"].decode("utf-8")
    assert "<h1>My &lt;report&gt;</h1>" in html
    for href in parse_page(html).hrefs():
        assert href.startswith("/rr/"), href
    assert scan.violations(files.files) == []


# ---------------------------------------------------------------------------
# The how page
# ---------------------------------------------------------------------------


def test_how_page_command_sources_versions_and_privacy():
    plan = golden_plan()
    src = plan.drills[0].source
    html = _build(plan).files["how.html"].decode("utf-8")
    page = parse_page(html)
    assert page.heading_levels()[0] == 1
    command, check = shown_commands(html)
    assert command == "python -m redrabbit.report --out docs --drill 'records/drill-record.json'"
    assert check == command + " --check"
    assert src.sha256 in html and src.run_id in html
    assert "/Users" not in html and "C:\\" not in html
    for version in ("3.12.0", "8.0.0", "6.150.0", "2.54.0"):
        assert version in html
    assert SENTINEL_COMMAND not in html
    for token in ("&lt;path&gt;", "&lt;email&gt;", "&lt;credits&gt;"):
        assert token in html
    assert "Every number on this site comes from a record" in html


def test_how_page_names_a_record_held_outside_the_repository():
    src = drill_source(golden_drill_dict(), 1, "held outside the repository", "my drill.json")
    html = _build(SitePlan(title="T", drills=(src,))).files["how.html"].decode("utf-8")
    assert "my drill.json: held outside the repository" in html  # the table of records
    command, _check = shown_commands(html)
    assert "my drill.json" not in command  # the command does not imply a copy at the repository root


def test_how_page_readme_link_exists_only_with_a_repo_url():
    plain = _build(golden_plan()).files["how.html"].decode("utf-8")
    assert "README.md" in plain and "http://" not in plain and "https://" not in plain
    url = "https://github.com/acme/red-rabbit"
    linked = _build(plan_of(golden_drill_dict(), repo_url=url)).files["how.html"].decode("utf-8")
    anchors = [e for e in parse_page(linked).tags("a") if str(e.attrs.get("href", "")).startswith("https://")]
    assert [e.attrs for e in anchors] == [{"href": url + "/blob/main/README.md"}]
    assert linked.count("https://") == 1


def test_how_page_lists_each_file_hash_but_its_own_and_the_manifests():
    files = _build()
    html = files.files["how.html"].decode("utf-8")
    manifest = json.loads(files.files["rr-site.json"])
    listed = {f["name"]: f for f in manifest["files"]}
    for name, entry in listed.items():
        if name == "how.html":
            assert entry["sha256"] not in html
        else:
            assert entry["sha256"] in html, name
    assert hashlib.sha256(files.files["how.html"]).hexdigest() == listed["how.html"]["sha256"]
    assert hashlib.sha256(files.files["index.html"]).hexdigest() in html


def test_how_page_shows_no_record_command_and_no_kiro_prefix():
    d = golden_drill_dict()
    d["commands"] = [["kiro-cli", "chat", "SENTINEL-KIRO-PREFIX"]]
    html = _build(plan_of(d)).files["how.html"].decode("utf-8")
    assert "SENTINEL-KIRO-PREFIX" not in html and "kiro-cli" not in html


# ---------------------------------------------------------------------------
# The manifest
# ---------------------------------------------------------------------------


def test_manifest_shape_order_and_hashes():
    files = _build()
    raw = files.files["rr-site.json"].decode("utf-8")
    assert raw.endswith("}\n") and not raw.endswith("\n\n")
    data = json.loads(raw)
    assert list(data) == ["files", "format", "sources"]
    assert data["format"] == "rr-site/1"
    names = [f["name"] for f in data["files"]]
    assert names == sorted(names, key=lambda n: n.encode("utf-8"))
    assert "rr-site.json" not in names and ".nojekyll" in names and "how.html" in names
    for entry in data["files"]:
        assert list(entry) == ["bytes", "name", "sha256"]
        blob = files.files[entry["name"]]
        assert entry["bytes"] == len(blob)
        assert entry["sha256"] == hashlib.sha256(blob).hexdigest()
    (source,) = data["sources"]
    drill = golden_plan().drills[0].source
    assert source == {"kind": "drill", "location": "records/drill-record.json",
                      "run_id": drill.run_id, "sha256": drill.sha256}
    assert raw == json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def test_manifest_never_holds_an_absolute_path():
    raw = _build().files["rr-site.json"].decode("utf-8")
    assert not re.search(r"[A-Za-z]:[\\/]", raw) and "/Users/" not in raw


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): private source metadata stays out of the manifest
# ---------------------------------------------------------------------------

PRIVATE_LOCATIONS = [
    "marker@example.invalid/drill.json",
    "C:\\Users\\alice\\drill.json",
    "/home/alice/drill.json",
    "records/(x)/home/alice/drill.json",
    "~bob/drill.json",
    "records/3 credits used/drill.json",
]


@pytest.mark.parametrize("location", PRIVATE_LOCATIONS)
def test_a_private_source_location_is_redacted_in_the_manifest_and_its_hash_is_kept(location):
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    files = build.build_site(SitePlan(title="T", drills=(src,)))
    raw = files.files["rr-site.json"].decode("utf-8")
    for secret in ("marker", "example.invalid", "alice", "bob", "Users", "credits used"):
        if secret in location:
            assert secret not in raw, (secret, raw)
    (entry,) = json.loads(raw)["sources"]
    assert entry["sha256"] == src.source.sha256 == hashlib.sha256(src.source.data).hexdigest()
    assert entry["run_id"] == src.source.run_id == src.source.sha256[:12]
    assert entry["kind"] == "drill"
    assert scan.violations(files.files) == []
    for name, data in files.files.items():
        assert b"marker@example.invalid" not in data, name


def test_typographic_quoted_paths_leave_no_suffix_in_any_generated_file():
    d = golden_drill_dict()
    d["criteria"][0]["text"] = "Reads **\u201c/home/Jane Person/private.txt\u201d** and `\u2018C:\\Users\\Jane Person\\a.txt\u2019`"
    d["criteria"][1]["text"] = "Writes \u00ab\u00a0\\\\host\\share\\Jane Person\\b.txt\u00a0\u00bb and \u201e~/Jane Person/c.txt\u201c"
    d["rabbits"][0]["claim"] = "opens \u2018/Users/O\u2019Brien/Jane Person/d.txt\u2019"
    d["rabbits"][0]["situation"] = "file \u201cfile:///C:/Users/Jane Person/e.txt\u201d"
    files = _build(plan_of(d))
    for name, data in files.files.items():
        for secret in (b"Jane", b"Person", b"private.txt", b"Brien"):
            assert secret not in data, (name, secret)
    page = files.files["map-1.html"].decode("utf-8")
    assert "<p>Reads <strong>\u201c&lt;path&gt;\u201d</strong> and <code>\u2018&lt;path&gt;\u2019</code></p>" in page
    assert "\u00ab\u00a0&lt;path&gt;\u00a0\u00bb and \u201e&lt;path&gt;\u201c" in page
    assert "opens \u2018&lt;path&gt;\u2019" in page and "file \u201c&lt;path&gt;\u201d" in page
    assert scan.violations(files.files) == []


def test_an_ordinary_location_is_kept_word_for_word():
    (entry,) = json.loads(_build().files["rr-site.json"])["sources"]
    assert entry["location"] == "records/drill-record.json"


@pytest.mark.parametrize("noise", ["\u200b", "\u00ad", "\u2060", "\ufeff"], ids=ascii)
@pytest.mark.parametrize("family,template,expected", FORMAT_CASES)
def test_invisible_formats_cannot_hide_private_text_in_a_build(noise, family, template, expected):
    value = template.replace("|", noise)
    record = golden_drill_dict()
    record["criteria"][0]["text"] = value
    record["rabbits"][0]["claim"] = value
    record["rabbits"][0]["situation"] = value
    record["answers"][0]["answer"]["reason"] = value
    record["answers"][0]["answer"]["stdout_excerpt"] = value
    source = drill_source(record, location=value, name=value)
    files = build.build_site(SitePlan(title=value, drills=(source,)))
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == expected
    for name, data in files.files.items():
        assert b"zqx" not in data and noise.encode("utf-8") not in data, (family, name)
    assert scan.violations(files.files) == []


@pytest.mark.parametrize("noise", ["\u200b", "\u00ad", "\u2060", "\ufeff"], ids=ascii)
@pytest.mark.parametrize("family,template,expected", FORMAT_CASES)
def test_invisible_formats_are_scanned_in_every_private_text_surface(noise, family, template, expected):
    value = template.replace("|", noise)
    for name, content in (
        ("x.html", "<p>" + value + "</p>"),
        ("x.html", "<p>" + value.replace(noise, "&#" + str(ord(noise)) + ";") + "</p>"),
        ("x.html", "<p>" + value.replace(noise, "<code>" + noise + "</code>") + "</p>"),
        ("x.html", '<span title="' + value + '">text</span>'),
        ("x.json", json.dumps({"value": value})),
        ("x.json", json.dumps({value: "value"})),
        ("x.css", value),
    ):
        assert scan.Violation(name, family) in scan.violations({name: content.encode("utf-8")}), (family, content)


@pytest.mark.parametrize("noise", ["\u200b", "\u00ad", "\u2060", "\ufeff"], ids=ascii)
@pytest.mark.parametrize("control", ["\t", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x1f", "\x85"], ids=ascii)
@pytest.mark.parametrize("code", [False, True])
def test_format_deletion_keeps_path_boundaries_through_control_normalization(noise, control, code):
    value = "x" + noise + "/" + control + "home/zqx/private.txt"
    record = golden_drill_dict()
    record["criteria"][0]["text"] = "x" + noise + "/`" + control + "home/zqx/private.txt`" if code else value
    record["rabbits"][0]["claim"] = value
    source = drill_source(record, location=value)
    files = build.build_site(SitePlan(title="T", drills=(source,)))
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == "x<path>"
    assert all(b"zqx" not in data and b"private.txt" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    assert scan.Violation("x.json", "posix_abs") in scan.violations({"x.json": json.dumps(value).encode()})


@pytest.mark.parametrize("control", ["\t", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x1f", "\x85"], ids=ascii)
@pytest.mark.parametrize("family,head,tail", [
    ("win_drive", "C:\\", "Users\\zqx\\private.txt"),
    ("unc", "\\\\nas\\", "share\\zqx\\private.txt"),
    ("tilde", "~/", "zqx/private.txt"),
    ("file_url", "file:///", "home/zqx/private.txt"),
    ("posix_abs", "/", "home/zqx/private.txt"),
])
def test_control_normalization_cannot_leave_a_private_path_suffix(control, family, head, tail):
    value = head + control + tail
    record = golden_drill_dict()
    record["criteria"][0]["text"] = "`" + value + "`"
    record["rabbits"][0]["claim"] = value
    files = build.build_site(SitePlan(title="T", drills=(drill_source(record, location=value),)))
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == "<path>"
    assert all(b"zqx" not in data and b"private.txt" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    assert scan.Violation("x.json", family) in scan.violations({"x.json": json.dumps(value).encode()})


@pytest.mark.parametrize("punctuation", list(",;|&!*+#$%^?@-"))
def test_punctuation_before_an_absolute_path_is_redacted_and_scanned(punctuation):
    value = "x" + punctuation + "/home/zqx/private.json"
    record = golden_drill_dict()
    record["criteria"][0]["text"] = value
    record["rabbits"][0]["claim"] = value
    record["answers"][0]["answer"]["reason"] = value
    files = build.build_site(SitePlan(title="T", drills=(drill_source(record, location=value),)))
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == "x" + punctuation + "<path>"
    assert all(b"zqx" not in data and b"private.json" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    assert scan.Violation("x.html", "posix_abs") in scan.violations({"x.html": ("<p>" + value + "</p>").encode()})


def test_markdown_punctuation_in_a_plain_field_cannot_hide_an_absolute_path():
    value = "https://**/home/zqx/private.json**"
    record = golden_drill_dict()
    record["answers"][0]["answer"]["reason"] = value
    files = build.build_site(plan_of(record))
    assert all(b"zqx" not in data and b"private.json" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    assert scan.Violation("x.html", "posix_abs") in scan.violations({"x.html": ("<p>" + value + "</p>").encode()})


@pytest.mark.parametrize(
    "field, value",
    [
        ("kind", "alice@example.com"),
        ("kind", "other"),
        ("run_id", "/home/alice/x"),
        ("run_id", "ABCDEF012345"),
        ("sha256", "C:\\Users\\alice\\x"),
        ("sha256", "a" * 63),
        ("run_id", "b" * 12),  # not the first twelve characters of the sha256
    ],
)
def test_source_metadata_that_could_hide_private_text_is_refused(field, value):
    info = dict(kind="guard", run_id="a" * 12, sha256="a" * 64, location="held outside the repository",
                name="guard-1.json")
    info[field] = value
    provider = CardsAndPagesProvider(1, info=SourceInfo(**info))
    with pytest.raises(ValueError):
        build.build_site(plan_of(golden_drill_dict(), providers=(provider,)))


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): each provider announces and emits the same pages, one to one
# ---------------------------------------------------------------------------


def test_providers_with_matching_cards_and_pages_build():
    files = build.build_site(plan_of(golden_drill_dict(), providers=(
        CardsAndPagesProvider(1), CardsAndPagesProvider(2))))
    assert {"guard-1.html", "guard-2.html"} <= set(files.files)


@pytest.mark.parametrize(
    "providers, why",
    [
        ((CardsAndPagesProvider(1, cards=["guard-1.html"], pages=[]),), "announced page not emitted"),
        ((CardsAndPagesProvider(1, cards=[], pages=["guard-1.html"]),), "emitted page not announced"),
        ((CardsAndPagesProvider(1, cards=["guard-1.html"], pages=["guard-1.html", "guard-2.html"]),), "extra page"),
        ((CardsAndPagesProvider(1, cards=["guard-1.html"], pages=[]),
          CardsAndPagesProvider(2, cards=["guard-2.html"], pages=["guard-2.html", "guard-1.html"])), "cross-provider"),
        ((CardsAndPagesProvider(1), CardsAndPagesProvider(1)), "the same page twice"),
        ((CardsAndPagesProvider(1, cards=["guard-1.html", "guard-1.html"]),), "one card twice"),
        ((CardsAndPagesProvider(1, cards=["how.html"], pages=["how.html"]),), "reserved how.html"),
        ((CardsAndPagesProvider(1, cards=["rr.css"], pages=["rr.css"]),), "reserved rr.css"),
        ((CardsAndPagesProvider(1, cards=["rr-site.json"], pages=["rr-site.json"]),), "reserved manifest"),
        ((CardsAndPagesProvider(1, cards=["index.html"], pages=["index.html"]),), "reserved index.html"),
        ((CardsAndPagesProvider(1, cards=["map-1.html"], pages=["map-1.html"]),), "a drill page"),
        ((CardsAndPagesProvider(1, cards=["spot.html"], pages=["spot.html"]),), "the spot page"),
        ((CardsAndPagesProvider(1, cards=["evil.html"], pages=["evil.html"]),), "not a Site name"),
        ((CardsAndPagesProvider(1, cards=["guard-01.html"], pages=["guard-01.html"]),), "a leading zero"),
        ((CardsAndPagesProvider(1, kind="drill"),), "a provider of another kind"),
    ],
)
def test_a_provider_that_breaks_the_one_to_one_page_contract_is_refused(providers, why):
    with pytest.raises(ValueError):
        build.build_site(plan_of(golden_drill_dict(), providers=providers))


# ---------------------------------------------------------------------------
# Review fix (groups 1-2): the rebuild command is a real PowerShell command line
# ---------------------------------------------------------------------------


def _how(plan) -> str:
    return build.build_site(plan).files["how.html"].decode("utf-8")


def test_the_rebuild_command_names_powershell_and_quotes_every_value():
    how = _how(golden_plan())
    command, _check = shown_commands(how)
    assert "PowerShell" in parse_page(how).visible_text()
    assert powershell_words(command) == ["python", "-m", "redrabbit.report", "--out", "docs",
                                         "--drill", "records/drill-record.json"]
    assert "--drill 'records/drill-record.json'" in command
    assert "template" not in parse_page(how).visible_text().lower()


@pytest.mark.parametrize(
    "title, base_url, expected",
    [
        ("Library & archive's report", "", ["--title", "Library & archive's report"]),
        ("Red Rabbit report", "", []),  # the default title needs no flag
        ("Red Rabbit report", "/", ["--base-url", "/"]),
    ],
)
def test_the_rebuild_command_carries_the_effective_options(title, base_url, expected):
    plan = plan_of(golden_drill_dict(), title=title, base_url=base_url)
    command, _check = shown_commands(_how(plan))
    words = powershell_words(command)
    assert words[:7] == ["python", "-m", "redrabbit.report", "--out", "docs", "--drill", "records/drill-1.json"]
    assert words[7:] == expected


@pytest.mark.parametrize(
    "location",
    [
        "records/a;b$(x)`y.json",
        "records/it's & co.json",
        "records/x' ; Remove-Item q ; '.json",
        "records/a b/c.json",
        "records/$env:USERPROFILE.json",
        "records/a|b&c.json",
        "records/@(1)+{x}.json",
        "records/x#y.json",
        "records/--%.json",
        "records/a'b''c.json",
    ],
)
def test_shell_characters_in_a_location_stay_literal_text(location):
    src = drill_source(golden_drill_dict(), 1, location, "x.json")
    how = _how(SitePlan(title="Red Rabbit report", drills=(src,)))
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", location]


@pytest.mark.parametrize("quote", ["\u2018", "\u2019", "\u201a", "\u201b", "\u201c"])
def test_a_typographic_quote_that_powershell_reads_as_a_quote_is_never_shown_bare(quote):
    location = f"records/a{quote}; Remove-Item q; {quote}b.json"
    src = drill_source(golden_drill_dict(), 1, location, "x.json")
    command, _check = shown_commands(_how(SitePlan(title="Red Rabbit report", drills=(src,))))
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert quote not in command


@pytest.mark.parametrize(
    "location, title, base_url, repo_url, placeholders",
    [
        ("held outside the repository", "Red Rabbit report", "", None, ["<drill-1>"]),
        ("marker@example.invalid/drill.json", "Red Rabbit report", "", None, ["<drill-1>"]),
        ("records/caf\u00e9.json", "Red Rabbit report", "", None, ["<drill-1>"]),
        ("records/drill-1.json", "Report of /home/alice", "", None, ["<title>"]),
        ("records/drill-1.json", "R\u00e9sum\u00e9", "", None, ["<title>"]),
        ("records/drill-1.json", "-x", "", None, ["<title>"]),
        ("records/drill-1.json", 'a "quoted" title', "", None, ["<title>"]),
        ("records/drill-1.json", "Red Rabbit report", "/red-rabbit/", None, ["<base-url>"]),
        ("records/drill-1.json", "Red Rabbit report", "", "https://github.com/acme/red-rabbit", ["<repo-url>"]),
    ],
)
def test_a_value_the_page_cannot_show_exactly_becomes_a_labelled_placeholder(
    location, title, base_url, repo_url, placeholders
):
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    how = _how(SitePlan(title=title, base_url=base_url, repo_url=repo_url, drills=(src,)))
    command, _check = shown_commands(how)
    words = powershell_words(command)
    assert [w for w in words if isinstance(w, Placeholder)] == placeholders
    visible = parse_page(how).visible_text()
    explained = parse_page(re.sub(r'<pre class="rr-pre">.*?</pre>', "", how, flags=re.S)).visible_text()
    assert "template" in explained.lower()
    for mark in placeholders:
        assert mark in explained, mark  # each placeholder is explained outside the command
    for secret in ("marker", "alice", "caf\u00e9", "R\u00e9sum\u00e9", "quoted"):
        if secret in location + title:
            assert secret not in command
    assert "https://" not in visible and "red-rabbit/" not in command
    assert scan.violations(build.build_site(SitePlan(title=title, base_url=base_url, repo_url=repo_url,
                                                     drills=(src,))).files, repo_url) == []


def test_powershell_literal_doubles_every_quote_that_powershell_reads():
    for quote in ("'", "\u2018", "\u2019", "\u201a", "\u201b"):
        assert howpage.powershell_literal(f"a{quote}b") == f"'a{quote}{quote}b'"
    assert howpage.powershell_literal("$x `n; & | ( ) @") == "'$x `n; & | ( ) @'"


def test_a_record_held_outside_the_repository_is_not_named_as_a_local_file():
    src = drill_source(golden_drill_dict(), 1, "held outside the repository", "my drill.json")
    command, _check = shown_commands(_how(SitePlan(title="Red Rabbit report", drills=(src,))))
    assert "my drill.json" not in command and "<drill-1>" in command


@pytest.mark.parametrize("location, shown", [
    ("/", "<path>"), ("/ ", "<path> "), ("records / ", "records <path> "),
    ("//", "<path>"), ("///", "<path>"), ("records // ", "records <path> "),
    ("x=/\x0c", "x=<path>"), ("(/\x0b", "(<path>"), ("records/x=/\x0c", "records/x=<path>"),
])
def test_a_root_path_in_a_location_becomes_a_labelled_placeholder(location, shown):
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert "template" in parse_page(how).visible_text()
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == shown
    assert '</span>\n' + h(shown) + '</td>' in how
    assert "lies in the repository" not in how


@pytest.mark.parametrize("location", ["/private/file.json", "//private/file.json", "///private/file.json", "records //private/file.json"])
def test_an_absolute_path_in_a_location_is_hidden_and_scanned(location):
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert all(b"private/file.json" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    raw = ("<p>" + location + "</p>").encode("utf-8")
    assert scan.Violation("map-1.html", "posix_abs") in scan.violations({"map-1.html": raw})


@pytest.mark.parametrize("text", ["&lt;b&gt;", "&#47;private/file.json", "&amp;", "'quoted'", '"quoted"', "&amp", "&#38", "&lt"])
def test_rendering_does_not_decode_literal_entities_or_quotes(text):
    markup = "<p>" + h(text) + "</p>"
    assert parse_page(markup).visible_text() == text
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


@pytest.mark.parametrize("location, shown", [
    ("https:///home/alice/private.json", "https:<path>"),
    ("http:////home/alice/private.json", "http:<path>"),
    ("HTTPS:////home/alice/private.json", "HTTPS:<path>"),
    ('"https:///home/Alice Person/private report.json"', '"<path>"'),
    ('"https:///C:/Users/Alice Person/private report.json"', '"<path>"'),
    ('"http:////\\\\host\\share\\Alice Person\\private report.json"', '"<path>"'),
    ('\u201cHTTPS:///file:///home/Alice Person/private report.json\u201d', '\u201c<path>\u201d'),
    ('"http:////5 credits used/Alice Person/private report.json"', '"<path>"'),
    ('"https://\x00/home/Alice Person/private report.json"', '"<path>"'),
])
def test_malformed_http_locations_and_record_text_are_hidden_and_scanned(location, shown):
    record = golden_drill_dict()
    record["criteria"][0]["text"] = location
    record["rabbits"][0]["claim"] = location
    src = drill_source(record, 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == shown
    assert '</span>\n' + h(shown) + '</td>' in how
    for data in files.files.values():
        assert all(secret not in data for secret in (b"alice", b"Alice", b"Person", b"private"))
    assert scan.violations(files.files) == []
    raw_page = ("<p>" + location + "</p>").encode("utf-8")
    assert scan.Violation("map-1.html", "posix_abs") in scan.violations({"map-1.html": raw_page})
    raw_manifest = json.dumps({"location": location}).encode("utf-8")
    assert scan.Violation("rr-site.json", "posix_abs") in scan.violations({"rr-site.json": raw_manifest})


@pytest.mark.parametrize("address", [
    "https://example.com/a", '"https://example.com/a b"', '\u201cHTTP://example.com/a b\u201d',
])
def test_ordinary_http_addresses_keep_their_text_and_are_defused(address):
    markup = "<p>" + h(address) + "</p>"
    assert parse_page(markup).visible_text() == address.replace("://", ":/\u200b/")
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


@pytest.mark.parametrize("boundary", CONTROL_BOUNDARIES, ids=ascii)
@settings(max_examples=12, deadline=None)
@given(prefix=st.sampled_from(("", "x", "records/x")), slashes=st.integers(min_value=1, max_value=4))
def test_property_controls_before_a_slash_cannot_hide_a_path(boundary, prefix, slashes):
    location = prefix + boundary + "/" * slashes + "home/alice/private.json"
    shown = prefix + ("\n" if boundary in "\r\n" else "\ufffd") + "<path>"
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == shown
    assert '</span>\n' + h(shown) + '</td>' in how
    assert parse_page("<p>" + h(location) + "</p>").visible_text() == shown
    assert all(b"alice" not in data and b"private.json" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    raw_page = ("<p>" + location + "</p>").encode("utf-8")
    assert scan.Violation("map-1.html", "posix_abs") in scan.violations({"map-1.html": raw_page})
    raw_manifest = json.dumps({"location": location}).encode("utf-8")
    assert scan.Violation("rr-site.json", "posix_abs") in scan.violations({"rr-site.json": raw_manifest})


@pytest.mark.parametrize("boundary", ["\x00", "\x0c", "\ufffd"], ids=ascii)
@pytest.mark.parametrize("path", [
    "/home/Alice Person/private report.json",
    "C:/Users/Alice Person/private report.json",
    "\\\\host\\share\\Alice Person\\private report.json",
    "file:///home/Alice Person/private report.json",
])
def test_a_control_at_the_start_of_a_quoted_path_does_not_leave_a_suffix(boundary, path):
    markup = "<p>" + h('"' + boundary + path + '"') + "</p>"
    assert parse_page(markup).visible_text() == '"<path>"'
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


@pytest.mark.parametrize("boundary", CONTROL_BOUNDARIES, ids=ascii)
@settings(max_examples=12, deadline=None)
@given(shape=st.sampled_from(("code-body", "code-slash", "strong-slash")), slashes=st.integers(min_value=1, max_value=4))
def test_property_a_control_cannot_hide_a_path_across_criterion_spans(boundary, shape, slashes):
    root = "/" * slashes
    if shape == "code-body":
        text = "a " + root + "`" + boundary + "home/alice/private.json`"
        normalized_boundary = " " if boundary in "\r\n" else "\ufffd"
    else:
        mark = "`" if shape == "code-slash" else "**"
        text = "a " + mark + root + mark + boundary + "home/alice/private.json"
        normalized_boundary = "\n" if boundary in "\r\n" else "\ufffd"
    visible = "a " + root + normalized_boundary + "home/alice/private.json"
    markup = criterion(text)
    assert parse_page(markup).visible_text() == parse_page(h(visible)).visible_text()
    if boundary not in "\r\n":
        assert "alice" not in markup and "private.json" not in markup
        assert "<code>" not in markup and "<strong>" not in markup
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


def test_normalizing_criterion_spans_keeps_raw_credit_redaction():
    markup = criterion("3`\x0c` credits used")
    assert parse_page(markup).visible_text() == "<credits>"
    assert "<code>" not in markup
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


@pytest.mark.parametrize("location", [
    "ftp://host/alice/private.json", "ssh://git@host/alice/private.json", "s3://bucket/alice/private.json",
    "//host/share/alice/private.json", "\\\\host\\share\\alice\\private.json",
    '"ftp://host/Alice Person/private report.json"',
    '"ssh://C:/Users/Alice Person/private report.json"',
])
def test_privacy_explains_conservative_address_masking(location):
    record = golden_drill_dict()
    record["criteria"][0]["text"] = location
    src = drill_source(record, 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    shown = json.loads(files.files["rr-site.json"])["sources"][0]["location"]
    assert "<path>" in shown
    for data in files.files.values():
        assert all(secret not in data for secret in (b"alice", b"Alice", b"Person", b"private"))
    visible = parse_page(files.files["how.html"].decode("utf-8")).visible_text()
    assert "Other address schemes may also be shown as <path>" in visible
    assert "An HTTP or HTTPS address inside a record was made inert" in visible
    assert scan.violations(files.files) == []


def test_privacy_mentions_partial_url_masking():
    # Finding 5: a URL can be partly masked (its path shown as <path>), and PRIVACY says so.
    from redrabbit.report.howpage import PRIVACY

    assert "part of a web address can be shown as <path>" in PRIVACY


@pytest.mark.parametrize("location", ["records/na\u00efve.json", "records/caf\u00e9.json"])
def test_a_non_ascii_location_is_only_hidden_from_the_command(location):
    src = drill_source(golden_drill_dict(), 1, location, "drill.json")
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=(src,)))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    assert powershell_words(command)[-2:] == ["--drill", "<drill-1>"]
    assert json.loads(files.files["rr-site.json"])["sources"][0]["location"] == location
    assert '</span>\n' + h(location) + '</td>' in how
    assert "is held at a path that this command does not show exactly" in parse_page(how).visible_text()
    assert "a path that this site does not show" not in how
    assert scan.violations(files.files) == []


@pytest.mark.parametrize("entity", ["&lt;", "&amp", "&#38", "&lt"])
@pytest.mark.parametrize("boundary", ["\x00", "\x0c"], ids=ascii)
def test_a_literal_entity_next_to_a_control_does_not_hide_a_path(entity, boundary):
    markup = "<p>" + h(entity + boundary + "/home/alice/private.json") + "</p>"
    assert parse_page(markup).visible_text() == entity + "\ufffd<path>"
    assert "alice" not in markup and "private.json" not in markup
    assert scan.violations({"map-1.html": markup.encode("utf-8")}) == []


@pytest.mark.parametrize("whitespace", WHITESPACE, ids=ascii)
@settings(max_examples=20, deadline=None)
@given(stem=st.text("abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=12), slashes=st.integers(min_value=1, max_value=4))
def test_property_whitespace_cannot_create_or_hide_a_path_in_the_report(whitespace, stem, slashes):
    assert ("before" + whitespace + "after").split() == ["before", "after"]
    root = "/" * slashes
    private = f"records/{stem}{whitespace}{root}private/file.json"
    locations = (root + whitespace, private)
    drills = tuple(drill_source(golden_drill_dict(), n, loc, f"d{n}.json") for n, loc in enumerate(locations, 1))
    files = build.build_site(SitePlan(title="Red Rabbit report", drills=drills))
    command, _check = shown_commands(files.files["how.html"].decode("utf-8"))
    assert powershell_words(command)[5:] == ["--drill", "<drill-1>", "--drill", "<drill-2>"]
    assert all(b"private/file.json" not in data for data in files.files.values())
    assert scan.violations(files.files) == []
    for text, is_path in (
        (root + whitespace, whitespace not in "\r\n" and unicodedata.category(whitespace) == "Cc"),
        (private, True),
        (f"{stem}{whitespace}{root}private/file.json", True),
        (f"records/{stem}{whitespace}part.json", False),
        (f"{stem}{whitespace}records/file.json", False),
        (f"records/{stem}{root}part.json", False),
    ):
        found = scan.violations({"map-1.html": ("<p>" + text + "</p>").encode("utf-8")})
        assert (scan.Violation("map-1.html", "posix_abs") in found) == is_path, (text, found)
        rendered = ("<p>" + h(text) + "</p>").encode("utf-8")
        assert scan.violations({"map-1.html": rendered}) == [], text


# Feature: report, Property 14: The rebuild command is exact or a labelled template
@settings(max_examples=100, deadline=None)
@example(locations=["/\x0c"], title="Red Rabbit report", base_url="", repo_url=None)
@given(
    locations=st.lists(st.one_of(single_line_text(min_size=1, max_size=40),
                                 st.just("held outside the repository"),
                                 st.text("abc/._ -$'`;&|()", min_size=1, max_size=20)), min_size=1, max_size=3),
    title=st.one_of(st.just("Red Rabbit report"), titles),
    base_url=st.one_of(st.just(""), base_urls),
    repo_url=st.one_of(st.none(), repo_urls),
)
def test_property_the_rebuild_command_is_exact_or_a_labelled_template(locations, title, base_url, repo_url):
    """**Validates: Requirements 12.3, 12.6, 13.4, 15.5, 15.8**"""
    drills = tuple(drill_source(golden_drill_dict(), n, loc, f"d{n}.json") for n, loc in enumerate(locations, 1))
    files = build.build_site(SitePlan(title=title, base_url=base_url, repo_url=repo_url, drills=drills))
    how = files.files["how.html"].decode("utf-8")
    command, _check = shown_commands(how)
    words = powershell_words(command)  # no character outside quotes that PowerShell would run
    assert words[:5] == ["python", "-m", "redrabbit.report", "--out", "docs"]
    values = [words[i + 1] for i, w in enumerate(words) if w == "--drill"]
    assert len(values) == len(locations)
    for n, (value, location) in enumerate(zip(values, locations), start=1):
        assert value == location or value == f"<drill-{n}>", (value, location)
    options = dict(zip(words[5::2], words[6::2]))
    assert ("--title" in options) == (title != "Red Rabbit report")
    assert options.get("--title", title) in (title, "<title>")
    assert ("--base-url" in options) == bool(base_url) and options.get("--base-url", base_url) in (base_url, "<base-url>")
    assert ("--repo-url" in options) == (repo_url is not None) and options.get("--repo-url") in (None, "<repo-url>")
    visible = parse_page(how).visible_text()
    assert ("template" in visible) == any(isinstance(w, Placeholder) for w in words)
    # A location is data in the manifest; one that holds <script is refused by the Output_Scan
    # (Requirement 14.5 holds for every generated file), and nothing else is ever reported.
    expected = {scan.Violation("rr-site.json", "<script")} if any("<script" in x.lower() for x in locations) else set()
    assert set(scan.violations(files.files, repo_url)) == expected
