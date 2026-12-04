"""Site v3, built from the committed exhibit records (Requirement 24, task 9.9).

One build per module, into a folder under the system temp folder. Every expected figure is read from
the record JSON directly, not from the builder, so a test fails when a page shows a number that the
records do not hold. No network, no kiro-cli.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

import pytest

from guarddrill.report import cli as guard_cli
from guarddrill.report import guardsite
from redrabbit.report import exhibit, linepage, shell
from redrabbit.report.logo import MARK_URL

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
GUARDS = (f"{GUARD}/before-record.json", f"{GUARD}/after-record.json")
REPO_URL = "https://github.com/Ridwannurudeen/red-rabbit"
PIN = json.loads((ROOT / SELF / "pin.json").read_text(encoding="utf-8"))["pin"]
PAGES = ("index.html", "line.html", "guard.html", "cachetools.html", "how.html")
DOT = "\u00b7"
TAGS = {
    "html", "head", "meta", "title", "link", "body", "a", "span", "header", "div", "nav", "main", "footer", "p", "h1",
    "h2", "h3", "section", "article", "button", "kbd", "output", "ol", "ul", "li", "details", "summary", "blockquote",
    "strong", "b", "code", "pre", "table", "thead", "tbody", "tr", "th", "td", "br", "dl", "dt", "dd", "aside", "figure",
    "figcaption", "label", "select", "option", "q", "script",
}


def argv(out: Path) -> list[str]:
    args = ["--out", str(out)]
    for drill in DRILLS:
        args += ["--drill", str(ROOT / drill)]
    for guard in GUARDS:
        args += ["--guard", str(ROOT / guard)]
    args += ["--site-v2", "--spot", str(ROOT / DRILLS[0]), "--rabbits", str(ROOT / SELF), "--repo", str(ROOT),
             "--controls", str(ROOT / SELF / "controls"), "--repo-url", REPO_URL, "--spot-ref", PIN]
    return args


@pytest.fixture(scope="module")
def site():
    if not (ROOT / ".git").exists():
        pytest.skip("Building the site needs a Git checkout containing the pinned exhibit commit")
    tmp = Path(tempfile.mkdtemp(prefix="rr-site3-"))
    try:
        out = tmp / "site"
        assert guard_cli.main(argv(out)) == 0
        yield {path.name: path.read_bytes().decode("utf-8") for path in out.iterdir()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def record(rel: str) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def answers(d: dict, gate: str) -> dict[str, dict]:
    return {a["rabbit_id"]: a["answer"] for a in d["answers"] if a["gate"] == gate and a["seed"] == 0}


def visible(html: str) -> str:
    html = re.sub(r"<script>.*?</script>", " ", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", html)
    return " ".join(text.replace("&#x27;", "'").replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">")
                    .replace("&amp;", "&").split())


def tenths(value: float) -> str:
    t = int(round(value * 10))
    return f"{t // 10}.{t % 10}"


def span(values) -> str:
    low, high = tenths(min(values)), tenths(max(values))
    return low if low == high else low + "\u2013" + high


class Outline(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str, str]] = []
        self.ids: set[str] = set()
        self.stack: list[str] = []
        self.select_in_form = False

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "select" and "form" in self.stack:
            self.select_in_form = True
        if tag not in ("br", "meta", "link"):
            self.stack.append(tag)
        for key, value in attrs:
            self.attrs.append((tag, key, value or ""))
            if key == "id":
                self.ids.add(value or "")

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass


def outline(html: str) -> Outline:
    parser = Outline()
    parser.feed(html)
    parser.close()
    return parser


# -- frame, links and external requests --------------------------------------------------------------


def test_every_page_has_the_v3_frame_and_the_footer_counts_the_records(site):
    count = len(DRILLS) + len(GUARDS)
    for name in PAGES:
        html = site[name]
        assert f'<a class="rr-skip" href="{name}#main">' in html, name
        assert '<main id="main" class="rr-wrap">' in html
        assert html.count("<h1") == 1
        assert f"Built from {count} committed records {DOT} Seed 7" in visible(html), name
        assert '<a href="how.html#rebuild">' in html


def test_no_page_or_stylesheet_makes_an_external_request(site):
    for name in PAGES:
        found = outline(site[name])
        assert set(found.tags) <= TAGS, (name, set(found.tags) - TAGS)
        for tag, key, value in found.attrs:
            assert key != "src" and key != "style" and not key.startswith(("on", "data-")), (name, tag, key)
            if tag == "link":
                assert (key, value) in (("rel", "stylesheet"), ("href", "rr.css"), ("rel", "icon"),
                                        ("type", "image/svg+xml"), ("href", "favicon.svg"))
            if key == "href" and value.startswith("https://"):
                assert value in (REPO_URL, REPO_URL + "/blob/main/README.md"), (name, value)
        assert "default-src 'none'" in site[name]
        assert "http://" not in site[name]
    css = site["rr.css"].replace(MARK_URL, "", 1)  # the logo: a self-contained data: URI
    for forbidden in ("url(", "@import", "@font-face", "http"):
        assert forbidden not in css


def test_every_fragment_link_points_at_an_id_of_its_page(site):
    ids = {name: outline(site[name]).ids for name in PAGES}
    for name in PAGES:
        for tag, key, value in outline(site[name]).attrs:
            if key == "href" and "#" in value and not value.startswith("https://"):
                page, fragment = value.split("#", 1)
                assert fragment in ids[page], (name, value)


def test_no_record_text_is_put_into_an_attribute(site):
    texts = set()
    for rel in DRILLS:
        d = record(rel)
        for r in d["rabbits"]:
            texts.add(r.get("claim", ""))
        for a in d["answers"]:
            texts.add(a["answer"].get("reason", ""))
        for c in d.get("criteria", []):
            texts.add(c.get("text", ""))
    texts = {t for t in texts if len(t) >= 12}
    assert texts
    for name in PAGES:
        values = [value for _tag, key, value in outline(site[name]).attrs if key != "content"]
        for value in values:
            assert value not in texts, (name, value[:40])
            assert not any(t in value for t in texts), (name, value[:40])
        for _tag, key, value in outline(site[name]).attrs:
            if key in ("id", "class"):
                assert re.fullmatch(r"[a-z0-9 -]*", value), (name, key, value)


def test_record_text_is_escaped_on_every_page(site):
    for name in PAGES:
        body = re.sub(r"<script>.*?</script>", "", site[name], flags=re.S)
        assert set(outline(body).tags) <= TAGS
    # A record string that holds markup characters shows them as text: the redaction mark of cachetools.
    assert "&lt;redacted&gt;" in site["cachetools.html"]


# -- the Play page -------------------------------------------------------------------------------


def test_the_hero_figures_and_the_rail_equal_the_records(site):
    html = site["index.html"]
    page = visible(html)
    before = record(DRILLS[0])
    full = answers(before, "full")
    promises = {r["promise_id"] for r in before["rabbits"]}
    guarded = len({r["promise_id"] for r in before["rabbits"] if full[r["rabbit_id"]]["verdict"] == "CAUGHT"})
    assert f"All green. Four promises broken." in page and len(promises) - guarded == 4
    assert f"{len(DRILLS) + len(GUARDS)} committed records" in page.lower()
    assert html.count('<li class="rr-step"></li>') == 4
    assert "Seed 7" in page
    assert '<a class="rr-link-main" href="index.html#results">' in html and 'href="how.html#method"' in html


def test_a_blocked_clean_round_is_a_red_false_alarm_and_a_shipped_one_is_blue(site):
    html = site["index.html"]
    clean = html[html.index('class="rr-round rr-clean"'):]
    clean = clean[:clean.index("</article>")]
    assert '<span class="rr-y-b" hidden><span class="rr-stamp rr-stamp-bad rr-tilt">' in clean
    assert '<span class="rr-y-s" hidden><span class="rr-stamp rr-stamp-clean rr-tilt">' in clean


def test_the_method_strip_and_proof_cards(site):
    html = site["index.html"]
    assert html.count('<article class="rr-protocol-cell">') == 3
    for label in ("Inspect the Line dossier", "Inspect the Guard Drill dossier", "Inspect the cachetools dossier"):
        assert label in html
    assert [m for m in re.findall(r'<span class="rr-card-n">(\d+)</span>', html)] == ["01", "02", "03"]


# -- the Line page and the compare view ------------------------------------------------------------


def test_the_line_metadata_strip_equals_the_record(site):
    before, after = record(DRILLS[0]), record(DRILLS[1])
    page = visible(site["line.html"])
    assert before["spec_file"] in page
    assert f"{len(before['rabbits'])} of {len(before['criteria'])}" in page
    assert before["started_at"][:10] in page and after["started_at"][:10] in page


def test_the_gate_chart_counts_and_times_equal_the_records(site):
    page = visible(site["line.html"])
    for label, rel, gate, time_gates in (("Tests before", DRILLS[0], "full", ("examples", "full")),
                                         ("Tests after", DRILLS[1], "full", ("examples", "full")),
                                         ("Kiro reviewer", DRILLS[2], "reviewer", ("reviewer",))):
        d = record(rel)
        words = Counter(a["verdict"] for a in answers(d, gate).values())
        times = [a["answer"]["duration_seconds"] for a in d["answers"] if a["gate"] in time_gates and a["seed"] == 0]
        expected = f"{label} {span(times)} s {words['CAUGHT']} CAUGHT {DOT} {words['ESCAPED']} ESCAPED"
        assert expected in page, expected


def test_the_compare_table_cells_carry_the_record_verdicts(site):
    html = site["line.html"]
    table = html[html.index('class="rr-table rr-cmp"'):]
    table = table[:table.index("</table>")]
    rows = re.findall(r"<tr>(.*?)</tr>", table.split("<tbody>")[1], flags=re.S)
    before, after, reviewer = record(DRILLS[0]), record(DRILLS[1]), record(DRILLS[2])
    assert len(rows) == len(before["rabbits"])
    for row, rabbit in zip(rows, before["rabbits"]):
        rid = rabbit["rabbit_id"]
        for col, d, gate in (("col-before", before, "full"), ("col-after", after, "full"), ("col-reviewer", reviewer, "reviewer")):
            verdict = answers(d, gate)[rid]["verdict"]
            cls = {"CAUGHT": "rr-verdict-caught", "ESCAPED": "rr-verdict-escaped"}.get(verdict, "rr-verdict-dnr")
            assert f'<td class="{col} {cls}">' in row, (rid, col)
        assert 'href="line.html#planted-' in row and 'href="how.html#rec-self-before"' in row
    options = re.findall(r'<option value="([^"]+)"', html)
    assert sorted(set(options)) == sorted(col for col, _ in linepage.GATES) and len(options) == 6
    assert not outline(html).select_in_form
    assert "<script>" + linepage.LINE_SCRIPT + "</script>" in html
    assert shell.script_source(linepage.LINE_SCRIPT) in html


def test_every_drawer_has_an_id_and_the_whole_patch(site):
    html = site["line.html"]
    before, controls = record(DRILLS[0]), record(DRILLS[3])
    for k in range(1, len(before["rabbits"]) + 1):
        assert f'<details class="rr-drawer" id="planted-{k}">' in html
    for k in range(1, len(controls["rabbits"]) + 1):
        assert f'<details class="rr-drawer" id="control-{k}">' in html
    after_full = answers(record(DRILLS[1]), "full")
    page = visible(html)
    for rabbit in before["rabbits"]:
        failing = len(after_full[rabbit["rabbit_id"]]["detail"]["failing_test_ids"])
        assert f"Tests after, full gate {failing} tests failed on this change." in page
    assert "No hardener record is among the exhibit records" in page


def test_chart_segments_use_defined_widths_that_sum_to_the_whole(site):
    css = site["rr.css"]
    for name in ("line.html", "guard.html"):
        for track in re.findall(r'<span class="rr-track" aria-hidden="true">(.*?)</span></span>', site[name]):
            widths = [int(w) for w in re.findall(r"rr-pct-(\d+)", track)]
            for w in widths:
                assert f".rr-pct-{w} {{" in css
            if widths:
                assert 99 <= sum(widths) <= 101 or len(widths) == 1, (name, widths)


# -- the Guard page --------------------------------------------------------------------------------


def test_the_family_chart_equals_the_records_and_uses_fixed_words(site):
    page = visible(site["guard.html"])
    labels = dict(guardsite.FAMILY_LABELS)
    for rel, side in zip(GUARDS, ("before the fix", "after the fix")):
        d = record(rel)
        families = Counter(e["family"] for e in d["rabbits"])
        for family, total in families.items():
            counts = Counter(e["cli"] for e in d["rabbits"] if e["family"] == family)
            numbers = f" {DOT} ".join(f"{counts[w]} {w}" for w, _f in guardsite.OUTCOMES if counts[w])
            assert f"{side} {numbers}" in page, (family, side, numbers)
            assert f"{labels[family]} ({total})" in page
    assert "failopen" not in page  # the raw record word never reaches the page


def test_the_guard_strip_pins_and_toggles(site):
    before = record(GUARDS[0])
    html = site["guard.html"]
    page = visible(html)
    assert f"bwrap {DOT} linux {DOT} self-test passed" in page
    assert "per documentation, not confirmed" in page
    assert before["head_commit"][:12] in page
    assert html.count('<span class="rr-check" aria-hidden="true"></span>') == html.count('class="rr-probe"')
    assert 'id="rr-crack-all"' in html and 'id="rr-crack-clear" disabled' in html
    for button in re.findall(r'<button type="button" class="rr-probe" id="probe-(\d+)" aria-pressed="false" aria-controls="out-(\d+)">', html):
        assert button[0] == button[1] and f'id="out-{button[1]}"' in html
    for unlisted in (guardsite.UNLISTED, guardsite.UNLISTED_FAMILY, guardsite.UNLISTED_VALUE):
        assert unlisted not in page


def test_the_family_words_come_only_from_the_fixed_tables():
    assert guardsite.family_label("failopen") == "Fail-open probes"
    assert guardsite.family_label("<script>") == guardsite.UNLISTED_FAMILY
    assert guardsite.listed("bwrap", guardsite.BACKENDS) == "bwrap"
    assert guardsite.listed("sandbox-x", guardsite.BACKENDS) == guardsite.UNLISTED_VALUE
    assert guardsite.outcome_counts([]) == {"HELD": 0, "LET THROUGH": 0, "DID NOT RUN": 0, "ALLOWED": 0, "other": 0}


# -- cachetools and how ------------------------------------------------------------------------------


def test_the_cachetools_strip_and_times_equal_the_records(site):
    tests, one, two = record(DRILLS[4]), record(DRILLS[5]), record(DRILLS[6])
    page = visible(site["cachetools.html"])
    base = next(b["answer"] for b in tests["baseline_answers"] if b["arm"] == "full" and b["seed"] == 0)
    assert f"{base['detail']['tests_executed']} tests {DOT} {tenths(base['duration_seconds'])} s" in page
    for d in (one, two):
        times = [a["answer"]["duration_seconds"] for a in d["answers"] if a["gate"] == "reviewer" and a["seed"] == 0]
        assert f"{span(times)} s" in page
    assert '<tr class="rr-row-wait">' in site["cachetools.html"]
    assert "The exhibit holds no clean-control record for cachetools" in page


def test_the_how_page_has_a_row_anchor_per_record_and_the_guard_heads(site):
    html = site["how.html"]
    ids = outline(html).ids
    for ident in ("rec-self-before", "rec-self-after", "rec-self-reviewer", "rec-self-controls", "rec-ct-tests",
                  "rec-ct-reviewer-1", "rec-ct-reviewer-2", "rec-guard-before", "rec-guard-after",
                  "rebuild", "method", "kiro-trail", "kiro-proofs", "pins", "records", "privacy", "checksums"):
        assert ident in ids, ident
    for rel in GUARDS:
        assert record(rel)["head_commit"] in html
    assert html.count('class="rr-cmd"') == 2


@pytest.mark.parametrize("value", [1e308, 1e20])
def test_a_drill_time_too_large_to_show_is_refused_with_exit_2(value, capsys, monkeypatch):
    if not (ROOT / ".git").exists():
        pytest.skip("Building the site needs a Git checkout containing the pinned exhibit commit")
    tmp = Path(tempfile.mkdtemp(prefix="rr-site3-big-"))
    try:
        d = record(DRILLS[1])
        for a in d["answers"]:
            a["answer"]["duration_seconds"] = value
        planted = tmp / "drill-record.json"
        planted.write_text(json.dumps(d), encoding="utf-8")
        # Let the planted record take the place of the after record, so only its times differ.
        digest = hashlib.sha256(planted.read_bytes()).hexdigest()
        monkeypatch.setattr(exhibit, "ROLE_DIGESTS", tuple(
            (role, digest if role == "self after" else old) for role, old in exhibit.ROLE_DIGESTS))
        args = argv(tmp / "site")
        args[args.index(str(ROOT / DRILLS[1]))] = str(planted)
        assert guard_cli.main(args) == 2
        err = capsys.readouterr().err
        assert "duration_seconds" in err and "too large to show" in err
        assert "Traceback" not in err and not (tmp / "site").exists()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
