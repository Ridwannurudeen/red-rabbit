"""The page ``cachetools-drill.html`` and its one script (milestone 3).

The page is built from the committed page data. Where ``node`` is on PATH, the script runs once on a
small stand-in DOM made from the page's ids: pick a line, pick a rule, see the diff, Run, read the
rating. Without ``node`` that test skips."""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit.report import allow, ctdrillpage, shell
from redrabbit.report.ctdrillscript import CT_SCRIPT
from redrabbit.report.text import NumberLedger

from ctsupport import APP, REPO

from livedrill import ctconfig

DATA = json.loads((APP / "cachetools-context" / "page-data.json").read_text(encoding="utf-8"))
SCRIPT_STRINGS = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)"')


@pytest.fixture(scope="module")
def page() -> shell.Page:
    with allow.using(ctdrillpage.privacy_of(DATA)):
        return ctdrillpage.build(DATA, NumberLedger())


def test_the_page_is_named_and_carries_the_one_script_with_connect_self(page) -> None:
    assert page.name == "cachetools-drill.html" and page.script == CT_SCRIPT and page.connect_self
    policy = shell.csp(page.script, connect_self=True)
    assert "script-src 'sha256-" in policy and policy.endswith("; connect-src 'self'")
    assert "<script" not in page.body


def test_the_data_area_round_trips_to_the_page_data_under_the_page_privacy(page) -> None:
    match = re.search(r'<textarea hidden readonly tabindex="-1" id="rr-ct-data"[^>]*>(.*?)</textarea>', page.body, re.S)
    assert match is not None
    text = html.unescape(match.group(1))
    assert "/" not in text
    assert json.loads(text.replace("{BKSL}", "\\")) == DATA
    assert "&lt;redacted&gt;" not in page.body and "&lt;path&gt;" not in page.body


def test_every_promise_has_an_option_a_function_block_and_its_line_buttons(page) -> None:
    for k, p in enumerate(DATA["promises"]):
        key = p["id"].replace(".", "-")
        assert f'<option value="{p["id"]}"' in page.body
        assert f'id="rr-ct-fn-{key}"' + ("" if k == 0 else " hidden") + ">" in page.body
        for row in p["lines"]:
            assert f'id="rr-ct-l-{key}-{row["n"]}" disabled' in page.body
        assert {r["line"] for r in p["proposals"]} <= {row["n"] for row in p["lines"]}


def test_the_page_without_script_says_so_and_hides_the_tools(page) -> None:
    assert 'id="nojs"' in page.body and '<div class="rr-ct-tools" hidden>' in page.body
    assert 'href="cachetools.html"' in page.body


def test_the_page_names_the_licence_and_holds_no_absolute_url_or_data_attribute(page) -> None:
    assert "MIT" in page.body and "Thomas Kemmer" in page.body and "not affiliated" in page.body
    assert "://" not in page.body and " data-" not in page.body


def test_the_script_holds_no_url_eval_innerhtml_storage_or_document_write() -> None:
    for banned in ("eval(", "innerHTML", "outerHTML", "insertAdjacentHTML", "localStorage", "sessionStorage",
                   "indexedDB", "document.cookie", "document.write", "new Function", "://", "XMLHttpRequest",
                   "importScripts", "WebSocket", "sendBeacon", "window.open", "location", "source:"):
        assert banned not in CT_SCRIPT, banned
    with_slash = {s for s in SCRIPT_STRINGS.findall(CT_SCRIPT) if "/" in s}
    assert with_slash == {"api/drill/cachetools", "application/json"}
    assert CT_SCRIPT.count("fetch(") == 1 and "fetch(ENDPOINT," in CT_SCRIPT
    assert ctconfig.ENDPOINT == "/" + "api/drill/cachetools" and ctconfig.LABEL in CT_SCRIPT


def test_the_script_knows_every_rule_of_the_page_data() -> None:
    for rule in DATA["rules"]:
        assert rule + ":" in CT_SCRIPT


def test_the_page_builder_never_imports_from_apps() -> None:
    for name in ("ctdrillpage.py", "ctdrillscript.py"):
        text = (REPO / "skeleton" / "redrabbit" / "report" / name).read_text(encoding="utf-8")
        imports = [ln for ln in text.splitlines() if ln.startswith(("import ", "from "))]
        assert imports and all(ln.startswith(("from __future__", "from redrabbit", "import json")) for ln in imports), imports


def test_bad_page_data_is_refused() -> None:
    with pytest.raises(ctdrillpage.PageDataError):
        ctdrillpage.build({"format": "x"}, NumberLedger())
    with pytest.raises(ctdrillpage.PageDataError):
        ctdrillpage.encode_text("a {BKSL} b")


HARNESS = r'''
const fs = require("fs");
const spec = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const byId = {}; const all = [];
class El {
  constructor(tag, id, cls) { this.tagName = tag; this.id = id || ""; this.className = cls || ""; this.children = [];
    this.hidden = false; this.disabled = false; this.attrs = {}; this.handlers = {}; this._text = ""; this._value = "";
    const self = this; this.classList = { add(c) { if (!self.className.split(" ").includes(c)) self.className += " " + c; },
      remove() {}, toggle() {} }; this.min = ""; this.max = ""; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(""); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); }
  get options() { return this.children.filter(c => c.tagName === "option"); }
  get value() { if (this.tagName === "select") { const o = this.options; if (!o.length) return "";
      return o.some(x => x.value === this._value) ? this._value : o[0].value; } return this._value; }
  set value(v) { this._value = String(v); }
  setAttribute(k, v) { this.attrs[k] = String(v); } removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.handlers[t] = this.handlers[t] || []).push(f); }
  fire(t) { (this.handlers[t] || []).forEach(f => f({ preventDefault() {} })); }
  focus() {} scrollIntoView() {}
}
for (const [tag, id, cls] of spec.elements) { const e = new El(tag, id, cls); if (id) byId[id] = e; all.push(e);
  if (spec.values[id] !== undefined) e._value = spec.values[id]; if (spec.disabled.includes(id)) e.disabled = true;
  if (spec.hidden.includes(id)) e.hidden = true; }
byId["rr-ct-data"]._value = spec.data;
const pickOpts = spec.promises.map(p => { const o = new El("option"); o.value = p; return o; }); byId["rr-ct-pick"].children = pickOpts;
const sent = [];
global.document = { getElementById: i => byId[i] || null, createElement: t => new El(t), createTextNode: t => { const e = new El("#text"); e._text = t; return e; },
  documentElement: new El("html"), querySelectorAll: s => { const c = s.slice(1); const found = all.filter(e => e.className.split(" ").includes(c));
    found.forEach = Array.prototype.forEach; return found; } };
global.window = {};
global.fetch = (url, opts) => { const body = JSON.parse(opts.body); sent.push([url, body]);
  return Promise.resolve({ text: () => Promise.resolve(JSON.stringify(spec.answer)) }); };
eval(spec.script);
const out = {};
const target = byId[spec.line];
out.enabled = !target.disabled;
target.fire("click");
const rule = byId["rr-ct-rule"]; out.rules = rule.options.map(o => o.value);
rule._value = spec.rule; rule.fire("change");
out.diff = byId["rr-ct-diff"].children.map(c => c.textContent);
out.runDisabled = byId["rr-ct-run"].disabled;
byId["rr-ct-run"].fire("click");
setTimeout(() => { out.sent = sent; out.result = byId["rr-ct-result-body"].textContent; out.resultHidden = byId["rr-ct-result"].hidden;
  out.toolsHidden = all.filter(e => e.className === "rr-ct-tools").map(e => e.hidden);
  process.stdout.write(JSON.stringify(out)); }, 50);
'''


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
@pytest.mark.parametrize("record,shown", [
    ({"matches": True, "result": "match"}, "The failing tests match the committed record"),
    ({"matches": False, "result": "known variation"}, "Known variation:"),
    ({"matches": False, "result": "differs"}, "The failing tests differ from the committed record"),
])
def test_the_script_runs_pick_line_rule_diff_run_rating_on_a_stand_in_dom(page, record, shown) -> None:
    body = page.body
    elements = [(m.group(1), m.group(2), (re.search(r'class="([^"]*)"', m.group(0)) or [None, ""])[1])
                for m in re.finditer(r"<(\w+)[^>]*\bid=\"([^\"]+)\"[^>]*>", body)]
    elements += [("div", "", "rr-ct-tools")]
    disabled = [m.group(1) for m in re.finditer(r'id="([^"]+)"[^>]*\bdisabled', body)]
    hidden = [m.group(1) for m in re.finditer(r'id="([^"]+)"[^>]*\bhidden', body)]
    data_text = html.unescape(re.search(r'id="rr-ct-data"[^>]*>(.*?)</textarea>', body, re.S).group(1))
    p = DATA["promises"][2]  # 3.1, RRCache.popitem
    row = next(r for r in p["proposals"] if r["rule"] == "drop_negation")
    answer = {"ok": True, "promise": "3.1", "function": p["function"], "label": ctconfig.LABEL, "seconds": 9.5, "diff": row["diff"],
              "phases": {"clean": [{"id": a, "name": n, "verdict": "ESCAPED", "selected": 360, "executed": 360, "seconds": 1.0, "failing": []}
                                   for a, n in ctconfig.GATES],
                         "mutant": [{"id": a, "name": n, "verdict": "CAUGHT", "selected": 360, "executed": 360, "seconds": 1.4,
                                     "failing": ["tests/test_rr.py::RRCacheTest::test_x"]} for a, n in ctconfig.GATES]},
              "rating": [{"id": a, "rating": "AWAKE", "why": "A test failed on the change: the gate caught it."} for a, _ in ctconfig.GATES],
              "record": {"rabbit": "ct-rabbit-3", "arms": [{"id": a, **record} for a, _ in ctconfig.GATES]}}
    spec = {"elements": elements, "values": {"rr-ct-pick": "3.1"}, "disabled": disabled, "hidden": hidden, "data": data_text,
            "promises": [q["id"] for q in DATA["promises"]], "line": f"rr-ct-l-3-1-{row['line']}", "rule": "drop_negation",
            "answer": answer, "script": CT_SCRIPT}
    scratch = Path(tempfile.mkdtemp(prefix="rrjs"))
    try:
        (scratch / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        (scratch / "harness.js").write_text(HARNESS, encoding="utf-8")
        done = subprocess.run(["node", str(scratch / "harness.js"), str(scratch / "spec.json")], capture_output=True,
                              encoding="utf-8", errors="replace", timeout=60, check=False)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads(done.stdout)
    assert out["enabled"] and "drop_negation" in out["rules"] and not out["runDisabled"]
    assert any(line.startswith("-        if not keys:") for line in out["diff"])
    assert any(line.startswith("+        if keys:") for line in out["diff"])
    assert out["sent"] == [["api/drill/cachetools", {"promise": "3.1", "line": row["line"], "rule": "drop_negation"}]]
    assert out["resultHidden"] is False and "AWAKE" in out["result"] and ctconfig.LABEL in out["result"]
    assert shown in out["result"]
    assert ("match the committed record of this rabbit" in out["result"]) == record["matches"]  # a variation is never shown as a match
    assert "tests/test_rr.py::RRCacheTest::test_x" in out["result"] and out["toolsHidden"] == [False]
