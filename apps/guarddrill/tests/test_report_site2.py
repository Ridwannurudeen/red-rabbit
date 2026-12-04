"""The v2 site, built from the committed exhibit records (Requirement 23, task 8.12).

One build per module, into a folder under the system temp folder. Every expected figure here is
read from the record JSON directly, not from the builder's own ``facts.py``, so a test fails when a
page shows a number that the record does not hold. No network, no kiro-cli.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

from guarddrill import compare as guard_compare
from guarddrill.record import decode_record
from guarddrill.report import cli as guard_cli

ROOT = Path(__file__).resolve().parents[3]
SELF = "apps/line/exhibit-self"
CT = "apps/line/exhibit-cachetools"
GUARD = "apps/guarddrill/exhibit-guard/results"
DRILLS = (
    f"{SELF}/results-before/drill-record.json",
    f"{SELF}/results-after/drill-record.json",
    f"{SELF}/results-reviewer/drill-record.json",
    f"{SELF}/results-controls/drill-record.json",
    f"{CT}/results/drill-record.json",
    f"{CT}/results-reviewer/drill-record.json",
    f"{CT}/results-reviewer-2/drill-record.json",
)
REPO_URL = "https://github.com/Ridwannurudeen/red-rabbit"
PIN = json.loads((ROOT / SELF / "pin.json").read_text(encoding="utf-8"))["pin"]
PAGES = ("index.html", "line.html", "drill.html", "guard.html", "cachetools.html", "how.html")
NAV = ["Play", "Line", "Drill it", "Guard Drill", "cachetools", "How it's made", "Repo"]
ARROW = "\u2192"


def argv(out: Path) -> list[str]:
    args = ["--out", str(out)]
    for drill in DRILLS:
        args += ["--drill", str(ROOT / drill)]
    args += ["--guard", str(ROOT / GUARD / "before-record.json"), "--guard", str(ROOT / GUARD / "after-record.json")]
    args += ["--site-v2", "--spot", str(ROOT / DRILLS[0]), "--rabbits", str(ROOT / SELF), "--repo", str(ROOT),
             "--controls", str(ROOT / SELF / "controls"), "--repo-url", REPO_URL, "--spot-ref", PIN]
    return args


@pytest.fixture(scope="module")
def site():
    if not (ROOT / ".git").exists():
        pytest.skip("Building the site needs a Git checkout containing the pinned exhibit commit")
    tmp = Path(tempfile.mkdtemp(prefix="rr-site2-"))
    try:
        out = tmp / "site"
        assert guard_cli.main(argv(out)) == 0

        yield {path.name: path.read_bytes() for path in out.iterdir()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def text(site, name: str) -> str:
    return site[name].decode("utf-8")


def visible(html: str) -> str:
    html = re.sub(r"<script>.*?</script>", " ", html, flags=re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", html).replace("&#x27;", "'").replace("&quot;", '"').split())


def record(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def verdicts(d: dict, gate: str) -> dict[str, dict]:
    return {a["rabbit_id"]: a["answer"] for a in d["answers"] if a["gate"] == gate and a["seed"] == 0}


def full_tests(d: dict) -> int:
    return next(b["answer"]["detail"]["tests_executed"] for b in d["baseline_answers"] if b["arm"] == "full" and b["seed"] == 0)


def guarded(d: dict, gate: str) -> int:
    words = verdicts(d, gate)
    return len({r["promise_id"] for r in d["rabbits"] if words[r["rabbit_id"]]["verdict"] == "CAUGHT"})


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.srcs: list[str] = []
        self.nav: list[tuple[str, str]] = []
        self._in_nav = False
        self._anchor: str | None = None
        self._text = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "href" in values:
            self.hrefs.append(values["href"] or "")
        if "src" in values:
            self.srcs.append(values["src"] or "")
        if tag == "nav":
            self._in_nav = True
        if tag == "a" and self._in_nav:
            self._anchor, self._text = values.get("href") or "", ""

    def handle_endtag(self, tag):
        if tag == "nav":
            self._in_nav = False
        if tag == "a" and self._anchor is not None:
            self.nav.append((self._text.strip(), self._anchor))
            self._anchor = None

    def handle_data(self, data):
        if self._anchor is not None:
            self._text += data


def links(html: str) -> Links:
    parser = Links()
    parser.feed(html)
    return parser


# -- pages, nav and links ---------------------------------------------------------------------


def test_the_site_holds_exactly_the_six_pages_and_no_old_page(site):
    assert set(site) == {*PAGES, "rr.css", "favicon.svg", "rr-site.json", ".nojekyll"}
    assert not any(name.startswith(("map-", "harden-", "guard-")) or name == "spot.html" for name in site)
    assert "CNAME" not in site


def test_every_page_has_the_nav_in_order_with_one_repo_link(site):
    for name in PAGES:
        nav = links(text(site, name)).nav
        assert [label.replace("\u2197", "").replace("\u2192", "").strip() for label, _ in nav] == NAV, name
        assert [href for _, href in nav] == [*PAGES, REPO_URL], name
        assert text(site, name).count('aria-current="page"') == 1


def test_every_link_is_relative_except_the_repo_and_the_readme(site):
    allowed = {REPO_URL, REPO_URL + "/blob/main/README.md"}
    for name in PAGES:
        html = text(site, name)
        assert "http://" not in html
        found = links(html)
        assert not found.srcs, name
        for href in found.hrefs:
            if href in allowed:
                continue
            assert re.fullmatch(r"[a-z0-9-]+\.(html|css|svg)(#[A-Za-z0-9_-]+)?", href), (name, href)
            assert href.split("#")[0] in site, (name, href)
        for old in ("map-1.html", "map-2.html", "map-3.html", "spot.html"):
            assert old not in html


def test_no_page_holds_sample_b_or_the_unpublished_settings_line(site):
    for name in PAGES:
        lowered = text(site, name).lower()
        assert "sample-b" not in lowered and "sample b" not in lowered
        assert "not published" not in lowered


# -- the Play page ------------------------------------------------------------------------------


def test_the_hero_figures_equal_the_records(site):
    before, after, reviewer = (record(DRILLS[k]) for k in range(3))
    promises = {r["promise_id"] for r in before["rabbits"]}
    page = visible(text(site, "index.html"))
    assert len(promises) - guarded(before, "full") == 4
    assert "All green. Four promises broken." in page
    assert f"{guarded(before, 'full')}/{len(promises)}" in page
    assert f"{guarded(after, 'full')}/{len(promises)}" in page
    assert f"{guarded(reviewer, 'reviewer')}/{len(promises)}" in page
    assert f"{full_tests(before)} tests pass and cover 99.3%" in page
    assert "140/141" in page


def test_the_rounds_are_three_recorded_rabbits_and_one_clean_control(site):
    before = record(DRILLS[0])
    html = text(site, "index.html")
    assert html.count('class="rr-round rr-bug"') == 3
    assert html.count('class="rr-round rr-clean"') == 1
    examples, full = verdicts(before, "examples"), verdicts(before, "full")
    rows = re.findall(r'<tr><th scope="row"><span class="rr-label">Round </span>(\d+)</th>(.*?)</tr>', html, flags=re.S)
    assert len(rows) == 4
    shown = [re.findall(r"(ESCAPED|CAUGHT)", cells) for _k, cells in rows]
    bugs = [words for words in shown if len(words) == 2]
    assert sorted(words[0] for words in bugs) == ["CAUGHT", "ESCAPED", "ESCAPED"]
    assert {(examples[i]["verdict"], full[i]["verdict"]) for i in examples} >= {("ESCAPED", "ESCAPED"), ("CAUGHT", "CAUGHT")}
    for k in range(1, 5):
        assert f'id="ship-{k}"' in html and f'id="block-{k}"' in html
    assert html.count('<details class="rr-reveal">') == 4  # the no-script answer of each round


def test_no_code_card_of_a_round_shows_a_redaction_mark(site):
    html = text(site, "index.html")
    cards = re.findall(r'<div class="rr-code" role="group" aria-label="The candidate change">(.*?)</div>', html, flags=re.S)
    assert len(cards) == 4
    for card in cards:
        assert "&lt;redacted&gt;" not in card and "&lt;path&gt;" not in card


def test_the_result_card_numbers_equal_the_records(site):
    before, reviewer, controls = record(DRILLS[0]), record(DRILLS[2]), record(DRILLS[3])
    promises = len({r["promise_id"] for r in before["rabbits"]})
    words = verdicts(controls, "reviewer")
    flagged = sum(1 for a in words.values() if a["verdict"] == "CAUGHT")
    escaped = sum(1 for a in words.values() if a["verdict"] == "ESCAPED")
    not_run = [a for a in words.values() if a["verdict"] == "DID_NOT_RUN"]
    assert (flagged, escaped, len(not_run), len(words)) == (0, 7, 1, 8)
    html = text(site, "index.html")
    card = visible(html[html.index('id="rr-result"'):html.index('id="rr-again"')])
    assert f"{guarded(before, 'full')}/{promises} promises guarded in all." in card
    assert f"{guarded(reviewer, 'reviewer')}/{promises} promises guarded in all." in card
    assert f"{flagged} of {escaped + flagged} answered clean changes flagged (CAUGHT). {escaped} answered ESCAPED" in card
    assert f"{len(not_run)} answered DID_NOT_RUN" in card
    assert not_run[0]["reason"] in card
    assert re.search(r"Tests 1/3 caught on these rounds", card)
    assert re.search(r"Kiro reviewer 3/3 caught on these rounds", card)


def test_the_play_script_reads_counts_from_markup_and_writes_the_gate_line(site):
    html = text(site, "index.html")
    script = re.search(r"<script>(.*?)</script>", html, flags=re.S).group(1)
    assert '"Gate: you, "' in script and '" caught, "' in script and '" false alarm"' in script
    for forbidden in ("innerHTML", "eval(", "localStorage", "fetch(", "XMLHttpRequest", "http", "location"):
        assert forbidden not in script
    assert "prefers-reduced-motion: reduce" in script
    assert html.count("<script>") == 1


# -- the other pages ----------------------------------------------------------------------------


def test_the_line_page_holds_the_map_the_reviewer_the_controls_and_the_diffs(site):
    before, after, controls = record(DRILLS[0]), record(DRILLS[1]), record(DRILLS[3])
    page = visible(text(site, "line.html"))
    assert (full_tests(before), full_tests(after)) == (28, 42)
    assert f"{full_tests(before)} {ARROW} {full_tests(after)}" in page
    assert f"2/6 {ARROW} 6/6" in page
    assert "140/141" in page
    assert "0 of 7 answered clean changes flagged." in page
    html = text(site, "line.html")
    assert html.count('<details class="rr-drawer" id="') == len(before["rabbits"]) + len(controls["rabbits"])


def test_the_guard_page_shows_exactly_the_recorded_outcome(site):
    before = decode_record((ROOT / GUARD / "before-record.json").read_text(encoding="utf-8"))
    after = decode_record((ROOT / GUARD / "after-record.json").read_text(encoding="utf-8"))
    cmp = guard_compare.compare(before, after)
    html = text(site, "guard.html")
    page = visible(html)
    row = next(r for r in cmp.rows if r.case_id == "P-RULES-DEL")
    assert (row.before_cli, row.after_cli) == ("LET THROUGH", "HELD")
    still = [r for r in cmp.rows if r.problem == "hole not closed"]
    assert len(still) == 4 and cmp.exit_code == 1
    assert f"{len(still)} of {cmp.holes}" in page
    probes = [r for r in cmp.rows if r.kind == "fail_open_probe"]
    assert html.count('class="rr-probe"') == len(probes)
    for r in probes:
        assert r.case_id in page


def test_the_cachetools_page_shows_both_reviewer_runs_and_the_refusal(site):
    one, two = record(DRILLS[5]), record(DRILLS[6])
    page = visible(text(site, "cachetools.html"))
    refused = [a for a in verdicts(one, "reviewer").values() if a["verdict"] == "DID_NOT_RUN"]
    assert len(refused) == 1
    assert refused[0]["reason"] in page
    assert refused[0]["detail"]["agent_status"] in page
    caught_two = sum(1 for a in verdicts(two, "reviewer").values() if a["verdict"] == "CAUGHT")
    assert f"{caught_two}/{len(two['rabbits'])}" in page


def test_the_how_page_holds_the_trail_and_the_check_command(site):
    page = visible(text(site, "how.html"))
    assert "--site-v2" in page and "--check" in page and "--spot-ref" in page
    assert "kiro-cli 3.8.1" in page
    assert ".kiro/specs/report" in page
    assert "--base-url" not in page


def test_the_stylesheet_is_dark_only(site):
    css = text(site, "rr.css")
    assert "color-scheme: dark;" in css
    assert "prefers-color-scheme" not in css
    assert "prefers-reduced-motion: reduce" in css
    assert "--rr-tilt: -1.5deg" in css and "--rr-settle: 160ms" in css
    assert "--rr-max: 1200px" in css and "--rr-r-ctrl: 2px" in css  # Requirement 25.4: square geometry


# -- the committed docs folder ------------------------------------------------------------------


def test_the_committed_docs_folder_is_this_build(site):
    docs = ROOT / "docs"
    for name in site:
        if name == "how.html":
            continue  # it names the paths of this build, which differ from the docs build
        if name == "rr-site.json":
            continue
        assert (docs / name).read_bytes() == site[name], name
    for name in ("map-1.html", "map-2.html", "map-3.html", "spot.html"):
        assert not (docs / name).exists()


def test_the_committed_docs_folder_names_no_private_path():
    login = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    needles = ["AppData", "OneDrive", "Users/", "C:\\", "/mnt/", "http://"]
    if len(login) >= 3:
        needles.append(login)
    for path in (ROOT / "docs").iterdir():
        if path.is_file():
            data = path.read_text(encoding="utf-8", errors="replace").lower()
            if path.name == "favicon.svg":
                data = data.replace('xmlns="http://www.w3.org/2000/svg"', "", 1)  # the SVG namespace name, not a request
            for needle in needles:
                assert needle.lower() not in data, (path.name, "a private value")
