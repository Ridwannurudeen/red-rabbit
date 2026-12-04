"""The live page builder, its one script and the opt-in how-page link (spec live-redaction-check, R-12, R-13)."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from rcsupport import committed
from livedrill import redactioncheck as rc
from redrabbit import maphtml
from redrabbit.report import generator, howpage2
from redrabbit.report.shell import DRILL_NAME, render_v2, script_source
from redrabbit.report.text import NumberLedger, h


def test_page_shape():
    page = howpage2.build_redaction()
    assert page.name == "redaction.html" == howpage2.REDACTION_NAME
    assert page.connect_self is True and page.script == howpage2.REDACTION_SCRIPT
    assert page.body.count("<script") == 0 and "data-" not in page.body
    for ident in ("rr-check-edit", "rr-check-profile", "rr-check-run", "rr-check-clear", "rr-check-state", "rr-check-size", "rr-check-result",
                  "rr-check-verdict", "rr-check-out", "rr-check-list", "rr-check-finds", "rr-check-note", "rr-check-version"):
        assert page.body.count('id="%s"' % ident) == 1, ident
    assert 'href="how.html#privacy"' in page.body  # the no-script way out
    assert "Check text" in page.body and ">Clear<" in page.body


def test_the_profile_picker_offers_exactly_the_profiles_of_the_service():
    values = re.findall(r'<option value="([^"]+)">', howpage2.build_redaction().body)
    assert values == list(rc.PROFILES) == [value for value, _ in howpage2.REDACTION_PROFILES]


def test_the_page_sends_nothing_on_load_paste_or_keystroke():
    script = howpage2.REDACTION_SCRIPT
    assert script.count("fetch(") == 1
    assert script.index("function run(") < script.index("fetch(") < script.index("function wipe(")  # only run() sends
    listeners = re.findall(r'(\w+)\.addEventListener\("(\w+)"', script)
    assert ("runb", "click") in listeners and ("clearb", "click") in listeners
    assert sorted(listeners) == sorted([("ed", "input"), ("pick", "change"), ("ed", "keydown"), ("runb", "click"),
                                        ("clearb", "click"), ("button", "click")])  # input and change only measure; the
    # button is a change row of the result, which selects text and sends nothing
    assert 'if((evt.ctrlKey||evt.metaKey)&&evt.key==="Enter"){evt.preventDefault();run()}' in script
    measure = re.search(r"function measure\(\)\{.*?\n\}", script, re.S).group(0)
    assert "fetch(" not in measure and "run(" not in measure

def test_static_text_is_escaped_and_not_redacted_because_the_words_are_not_in_the_site_vocabulary():
    # The page is live and holds words that the redactor does not allow (that is the point of the vocabulary test),
    # so it escapes its fixed text and does not pass it through the redactor.
    strings = [getattr(howpage2, name) for name in dir(howpage2)
               if name.startswith("REDACTION_") and not name.startswith("REDACTION_LINK")
               and name not in ("REDACTION_SCRIPT", "REDACTION_NAME", "REDACTION_PROFILES")]
    strings += [label for _, label in howpage2.REDACTION_PROFILES]
    strings += ["Privacy check", "Your text", "Privacy profile", "Check text", "Clear", "The result", "Published text",
                "Changes", "Check results", "The text to check, editable", "The text that would be published"]
    body = howpage2.build_redaction().body
    assert "<redacted>" not in body and "&lt;redacted&gt;" not in body
    for text in strings:
        assert maphtml.esc(text) in body, text


def test_script_rules():
    script = howpage2.REDACTION_SCRIPT
    for banned in ("innerHTML", "outerHTML", "insertAdjacent", "eval(", "Function(", "document.write", "localStorage",
                   "sessionStorage", "indexedDB", "XMLHttpRequest", "WebSocket", "sendBeacon", "location", "</script",
                   "document.cookie", "cache:\"default\"", "history.", "navigator", "import(", "postMessage"):
        assert banned not in script, banned
    assert re.findall(r"https?:|//[A-Za-z]", script) == []
    assert re.findall(r'"(api/[^"]*)"', script) == ["api/privacy/check"]
    assert "textContent" in script and script_source(script).startswith("'sha256-")


def test_script_limits_and_messages_equal_the_service():
    script = howpage2.REDACTION_SCRIPT
    got = dict(re.findall(r"(MAX_BYTES|MAX_LINES|MAX_LINE_BYTES)=(\d+)", script))
    assert got == {"MAX_BYTES": str(rc.MAX_TEXT_BYTES), "MAX_LINES": str(rc.MAX_LINES), "MAX_LINE_BYTES": str(rc.MAX_LINE_BYTES)}
    for status in (400, 413, 422, 429, 502, 503, 504):
        assert re.search(r"\b%d:\"" % status, script), status
    assert set(re.findall(r"(\w+):\[\"(?:Replacement|Withheld|Shortened|Refused)\"", script)) == rc.SITE_KINDS | rc.SHIFT_KINDS


def test_the_example_text_is_joined_from_fragments_so_no_private_looking_word_is_in_the_page_source():
    mine = generator._strings_of([pathlib.Path(sys.modules[howpage2.build_redaction.__module__].__file__)])[0]
    for word in ("ada", "lovelace", "grace", "hopper", "password", "secret", "credential", "token", "home", "users",
                 "fixtureuser", "demouser", "hunter2"):
        assert word not in mine, word
    assert "cred" in mine and "its" in mine  # the fragments are there, the word is not


def test_the_page_script_adds_no_one_letter_word_to_the_site_vocabulary():
    # A drive letter or a mail initial that the scan reads as private must stay unlisted text (test_report_scan).
    from redrabbit.report.allow import _LOWER_BASE

    mine = generator._strings_of([pathlib.Path(howpage2.__file__)])[0]
    others = generator._strings_of([p for p in generator._module_files() if p.name != "howpage2.py"])[0]
    assert sorted(a for a in mine if len(a) == 1 and a not in others and a not in _LOWER_BASE) == []


def test_page_renders_in_the_frame_once_its_name_is_registered():
    # shell.py is owned by the integration pass, which adds redaction.html to the script pages; until then the
    # frame is exercised under a name that it already allows.
    page = dataclasses.replace(howpage2.build_redaction(), name=DRILL_NAME)
    html = render_v2(page, (), None)
    assert "connect-src 'self'" in html and script_source(page.script) in html
    assert html.count("<script>") == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_script_is_valid_javascript(tmp_path):
    path = tmp_path / "s.js"
    path.write_text(howpage2.REDACTION_SCRIPT, encoding="utf-8")
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr


# ---------------------------------------------------------------- the script in a stub DOM (node)

HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const cases = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const els = {};
function El(id){ this.id=id; this.children=[]; this.listeners={}; this.value=""; this.hidden=false; this.className="";
  this.textContent=""; this.attrs={}; this.firstChild=null; this.disabled=false; this.selection=null; this.type="";
  const self=this; this.classList={toggle(n,on){self.cls=self.cls||{}; self.cls[n]=on}, add(){}}; }
El.prototype.addEventListener=function(t,f){this.listeners[t]=f};
El.prototype.appendChild=function(c){this.children.push(c);this.firstChild=this.children[0];return c};
El.prototype.removeChild=function(c){this.children.splice(this.children.indexOf(c),1);this.firstChild=this.children[0]||null};
El.prototype.setAttribute=function(k,v){this.attrs[k]=v};
El.prototype.focus=function(){}; El.prototype.scrollIntoView=function(){};
El.prototype.setSelectionRange=function(a,b){this.selection=[a,b]};
global.document={getElementById:(i)=>els[i]||(els[i]=new El(i)),createElement:(t)=>new El(t),
  createTextNode:(t)=>({textContent:t,nodeType:3}),documentElement:new El("html")};
els["rr-check-edit"]=new El("rr-check-edit"); els["rr-check-profile"]=Object.assign(new El("rr-check-profile"),{value:"site-report"});
let reply=null, sentBody=null, calls=0;
global.fetch=(url,opts)=>{calls++;sentBody=JSON.parse(opts.body);
  return Promise.resolve({status:reply.status,json:()=>Promise.resolve(reply.data)})};
eval(src);
const ed=els["rr-check-edit"];
const out=[];
const tick=()=>new Promise(r=>setTimeout(r,20));
(async()=>{
  out.push({initial:ed.value, calls});
  for(const c of cases){
    ed.value=c.text; reply=c.reply; els["rr-check-profile"].value=c.profile||"site-report";
    els["rr-check-run"].listeners.click(); await tick();
    const list=els["rr-check-list"].children;
    const row={calls, sent:sentBody, buttons:list.length, listText:list.map(n=>n.textContent||(n.children[0]&&n.children[0].textContent)||""), state:els["rr-check-state"].textContent, hidden:els["rr-check-result"].hidden};
    if(c.pick!==undefined && list.length){
      if(c.edit){ed.value=c.edit; ed.listeners.input&&ed.listeners.input()}
      list[c.pick].children[0].listeners.click();
      row.selection=ed.selection;
      row.outParts=els["rr-check-out"].children.map(n=>n.textContent);
      row.note=els["rr-check-note"].hidden;
    }
    if(c.clear){els["rr-check-clear"].listeners.click(); row.afterClear={value:ed.value,hidden:els["rr-check-result"].hidden,out:els["rr-check-out"].children.length}}
    out.push(row);
  }
  console.log(JSON.stringify(out));
})();
"""


def run_page(tmp_path, cases):
    (tmp_path / "s.js").write_text(howpage2.REDACTION_SCRIPT, encoding="utf-8")
    (tmp_path / "h.js").write_text(HARNESS, encoding="utf-8")
    (tmp_path / "c.json").write_text(json.dumps(cases), encoding="utf-8")
    done = subprocess.run(["node", str(tmp_path / "h.js"), str(tmp_path / "s.js"), str(tmp_path / "c.json")],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def ok_reply(text, output, changes):
    return {"status": 200, "data": {"ok": True, "profile_version": "v", "publishable": True, "output": output,
                                    "findings": [], "changes": changes}}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_selecting_a_change_selects_the_original_text_by_utf16_index_of_the_captured_text(tmp_path):
    text = "\U0001F600 \U0001F600 a@b.example"
    change = {"kind": "email", "source_range": [4, 15], "output_range": [4, 11]}
    reply = ok_reply(text, "\U0001F600 \U0001F600 <email>", [change])
    first, row = run_page(tmp_path, [{"text": text, "reply": reply, "pick": 0}])
    assert first["calls"] == 0 and first["initial"] != ""  # the example is loaded, nothing was sent
    assert row["calls"] == 1 and row["sent"] == {"profile": "site-report", "text": text}
    assert row["selection"] == [6, 17]  # two astral characters count two units each in UTF-16
    assert row["outParts"] == ["\U0001F600 \U0001F600 ", "<email>", ""]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_edit_after_the_check_does_not_move_the_selection_and_shows_the_note(tmp_path):
    text = "a@b.example here"
    reply = ok_reply(text, "<email> here", [{"kind": "email", "source_range": [0, 11], "output_range": [0, 7]}])
    _, row = run_page(tmp_path, [{"text": text, "reply": reply, "pick": 0, "edit": "changed " + text}])
    assert row["selection"] is None and row["note"] is False  # the note is shown (hidden is false)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_reply_that_does_not_fit_the_text_is_refused_and_the_editor_keeps_working(tmp_path):
    text = "short"
    bad = ok_reply(text, "short", [{"kind": "email", "source_range": [0, 99], "output_range": None}])
    refusal_without_ranges = ok_reply(text, None, [])
    refusal_without_ranges["data"]["publishable"] = False
    _, row_bad, row_refusal = run_page(tmp_path, [{"text": text, "reply": bad}, {"text": text, "reply": refusal_without_ranges}])
    assert row_bad["hidden"] is True and row_bad["state"] == "The check could not be made."
    assert row_refusal["hidden"] is False

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_error_status_shows_a_fixed_message_and_clear_removes_everything(tmp_path):
    text = "x"
    rows = run_page(tmp_path, [
        {"text": text, "reply": {"status": 503, "data": {"ok": False}}},
        {"text": text, "reply": ok_reply(text, "x", []), "clear": True},
    ])
    assert rows[1]["state"] == "The checker is busy. Try again in a moment." and rows[1]["hidden"] is True
    assert rows[2]["afterClear"] == {"value": "", "hidden": True, "out": 0}


# ---------------------------------------------------------------- the opt-in link on the how page


def _how(module, redaction=None, monkeypatch=None):
    stubs = ("_command", "_cmd", "_trail", "_proofs", "_pins", "_records", "_files", "_codespaces", "_jump")
    saved = {name: getattr(module, name) for name in stubs}
    try:
        module._command = lambda *a, **k: ("rebuild", [])
        for name in stubs[1:]:
            setattr(module, name, lambda *a, **k: "<p>stub</p>")
        kwargs = {} if redaction is None else {"redaction": redaction}
        return module.build(SimpleNamespace(), SimpleNamespace(), (), {}, None, NumberLedger(), title="t", paths={},
                            spot_ref="x", **kwargs)
    finally:
        for name, value in saved.items():
            setattr(module, name, value)


def _trunk_how():
    name = "redrabbit.report._howpage2_at_trunk"
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    module.__package__ = "redrabbit.report"
    sys.modules[name] = module
    try:
        exec(compile(committed("skeleton/redrabbit/report/howpage2.py"), "howpage2_at_trunk.py", "exec"), module.__dict__)
        return _how(module)
    finally:
        sys.modules.pop(name, None)


def test_the_how_link_is_opt_in_and_the_default_page_is_byte_identical_to_the_committed_one():
    trunk = _trunk_how()
    plain, linked = _how(howpage2), _how(howpage2, redaction=True)
    assert plain.body == trunk.body and plain.script == trunk.script and plain.title == trunk.title
    assert "redaction.html" not in plain.body
    assert linked.body.count('href="redaction.html"') == 1
    start = linked.body.index('<p class="rr-muted">Try the privacy check')
    end = linked.body.index("</p>", start) + len("</p>")
    assert linked.body[:start] + linked.body[end + 1:] == plain.body  # one paragraph added, nothing else
    assert linked.body.index("redaction.html") < linked.body.index('id="checksums"')  # inside the privacy section
    assert linked.script == plain.script

@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_says_unchanged_only_when_the_output_equals_the_submitted_text(tmp_path):
    same = ok_reply("gate claim", "gate claim", [])
    joined = ok_reply("gate\nclaim", "gate claim", [])
    _, row_same, row_joined = run_page(tmp_path, [{"text": "gate claim", "reply": same, "profile": "shift-claim"},
                                                  {"text": "gate\nclaim", "reply": joined, "profile": "shift-claim"}])
    assert row_same["listText"] == ["The text passed unchanged. No rule changed it."]
    assert len(row_joined["listText"]) == 1 and "unchanged" not in row_joined["listText"][0]
    assert "no rule" in row_joined["listText"][0].lower() and "changed" in row_joined["listText"][0].lower()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("sep", ["\r\n", "\n", "\r"])
def test_the_page_measures_lines_like_the_service(tmp_path, sep):
    fits = "a" * rc.MAX_LINE_BYTES + sep + "b"
    over = "a" * (rc.MAX_LINE_BYTES + 1) + sep + "b"
    reply = ok_reply(fits, fits, [])
    _, row_fits, row_over = run_page(tmp_path, [{"text": fits, "reply": reply}, {"text": over, "reply": reply}])
    assert row_fits["calls"] == 1 and row_fits["state"].startswith("Checked")
    assert row_over["calls"] == 1 and row_over["state"] == "Line 1 is over 2,048 bytes."

def test_the_words_of_the_how_page_link_are_all_allowed_so_the_scan_of_the_site_accepts_the_page():
    from redrabbit.report.allow import Privacy

    privacy = Privacy()
    for text in (howpage2.REDACTION_LINK_1, howpage2.REDACTION_LINK_2, howpage2.REDACTION_LINK_3):
        assert [a for a in generator._split_atoms(text) if not privacy.scan_allowed(a)] == [], text

def test_the_complete_page_with_its_exact_script_passes_the_production_publication_scan():
    # The command scans every page of the site with the script that the build holds for it (cli.py, step 6). The
    # frame does not register redaction.html yet, so the page is rendered and scanned under a registered name.
    from redrabbit.report import scan

    page = dataclasses.replace(howpage2.build_redaction(), name=DRILL_NAME)
    html = render_v2(page, (), None)
    assert html.count("<script>" + page.script + "</script>") == 1
    assert scan.violations({DRILL_NAME: html.encode("utf-8")}, scripts={DRILL_NAME: page.script}) == []


def test_adjacent_option_labels_are_separated_in_the_markup():
    body = howpage2.build_redaction().body
    assert "</option><option" not in body