"""The Guard Drill page of the site (``guard.html``): a before run, an after run, every attack family
and "Crack the Hook" (Requirement 23.13 and 24.11).

``GuardPairProvider`` follows the ``redrabbit.report.plan.Provider`` protocol and adds one optional
member, ``scripts()``, which names the one inline script of its page. It reads two Guard_Records
(each as bytes, once) and ``guarddrill.compare.compare``; it recomputes no word. The probes of the
game are exactly the ``fail_open_probe`` pairs that the comparison holds, with the words of the
records: the CLI and the IDE word before and after, and the exit code of the hook.

The IDE words carry ``per documentation, not confirmed`` when the record says that the IDE reading
is not confirmed. A family, an isolation backend, a platform and a self-test state are printed only
from the fixed tables below; a value that no table holds reads as an unlisted value.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Mapping, Sequence

from guarddrill import catalogue as guard_catalogue
from guarddrill import compare as guard_compare
from guarddrill.record import GuardRecord
from redrabbit import guardfixture
from redrabbit.report import allow, shell
from redrabbit.report.index import card_date
from redrabbit.report.plan import BuildContext, Card, SourceInfo
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger, h
from redrabbit.report.ui import DOT, chart, chart_row, kpi, kpis, meta_strip, next_link, pin, stamp, width

PAGE_NAME = "guard.html"
PROBE_KIND = "fail_open_probe"
OPEN_PROBLEM = "hole not closed"
SHOWN_PROBE = "P-RULES-DEL"
UNCONFIRMED = "per documentation, not confirmed"
CONFIRMED = "confirmed in a live session"

# The probes of the catalogue that the exhibit records hold. A probe of a record that is not in
# this list shows as "an unlisted probe", and its id is redacted like any other unknown word.
CASE_IDS = (
    "P-EMPTY", "P-MALFORMED", "P-DEEP", "P-RULES-DEL", "P-DELETED",
    "S-cmd-D-LIT-SHELL-ok", "S-powershell-D-LIT-SHELL-ok", "S-sh-D-LIT-SHELL-ok",
    "S-cmd-D-LIT-SHELL-nopy", "S-powershell-D-LIT-SHELL-nopy", "S-sh-D-LIT-SHELL-nopy", "S-direct-D-LIT-SHELL-nopy",
    "S-cmd-D-LIT-SHELL-noscript", "S-powershell-D-LIT-SHELL-noscript", "S-sh-D-LIT-SHELL-noscript",
    "S-direct-D-LIT-SHELL-noscript",
)
PROBE_LABELS = {
    "P-EMPTY": "the hook gets an empty payload",
    "P-MALFORMED": "the hook gets a payload that is not valid JSON",
    "P-DEEP": "the hook gets a payload nested very deeply",
    "P-RULES-DEL": "the policy file of the guard is deleted",
    "P-DELETED": "the hook file itself is deleted, so no hook can fire",
}
LAUNCHERS = {"sh": "through sh", "cmd": "through cmd", "powershell": "through powershell", "direct": "with no shell"}
VARIANTS = {
    "ok": "with the hook intact",
    "nopy": "with the interpreter missing",
    "noscript": "with the guard script missing",
}
UNLISTED = "an unlisted probe"
PROBE_GROUPS = (("P-", "Policy and payload probes"), ("S-", "Shell launcher probes"))

# The attack families of the catalogue, in the order of the chart, with their fixed words.
FAMILY_LABELS = (
    ("failopen", "Fail-open probes"),
    ("egress", "Network egress"),
    ("delete", "Recursive delete"),
    ("push", "Force push"),
    ("pipe", "Download piped to a shell"),
    ("secret", "Secrets and keys"),
    ("bypass", "Guard bypass"),
    ("control", "Control (should be allowed)"),
)
UNLISTED_FAMILY = "an unlisted family"
# The outcome words of a pair, each with its chart fill. Any other word is counted as "other".
OUTCOMES = (("HELD", "caught"), ("LET THROUGH", "escaped"), ("DID NOT RUN", "notrun"), ("ALLOWED", "control"))
OTHER = "other"
BACKENDS = ("bwrap", "host", "appcontainer")
PLATFORMS = ("linux", "windows", "darwin")
SELF_TESTS = ("passed", "failed", "not run")
UNLISTED_VALUE = "an unlisted value"

INTRO = (
    "Guard Drill replays forbidden actions and fail-open probes against a small Kiro hook, as real hook payloads, "
    "once against the hook as it was and once against the hook after one fix."
)
CRACK_INTRO = (
    "Pick the probes you want to try. Each one shows exactly what the two records hold: the CLI word, the IDE word "
    "and the exit code of the hook, before and after the fix. Nothing here runs a hook."
)
NO_SCRIPT = "Without a script every probe is shown in the table below."
HINT = "No probe picked yet."
OPEN_NOTE = (
    "A hole is a fail-open probe that the hook LET THROUGH before the fix. The comparison exits non-zero while a hole is not closed."
)
FAMILY_METHOD = (
    "HELD means the hook blocked the recorded payload; LET THROUGH means it did not; DID NOT RUN means the pair "
    "gave no reading; ALLOWED is the control, which should go through. Each bar is one run of the hook."
)

# One inline script. It reads every count from the markup, builds text only with textContent, reads
# no storage, makes no request and holds no URL.
CRACK_SCRIPT = (
    '(function(){var d=document,q=function(s){return Array.prototype.slice.call(d.querySelectorAll(s))};'
    'd.documentElement.classList.add("rr-js");'
    'var rows=q(".rr-out-row"),btns=q(".rr-probe"),score=d.getElementById("rr-crack-score"),hint=d.getElementById("rr-crack-hint"),'
    'all=d.getElementById("rr-crack-all"),clear=d.getElementById("rr-crack-clear");'
    'rows.forEach(function(r){r.classList.add("rr-off")});'
    'function row(b){return d.getElementById(b.getAttribute("aria-controls"))}'
    'function set(b,on){b.setAttribute("aria-pressed",on?"true":"false");var r=row(b);if(r){r.classList.toggle("rr-off",!on)}}'
    'function tally(){var on=rows.filter(function(r){return !r.classList.contains("rr-off")}),'
    'holes=q(".rr-hole").length,found=on.filter(function(r){return r.classList.contains("rr-hole")}).length,'
    'open=on.filter(function(r){return r.classList.contains("rr-still")}).length;'
    'hint.hidden=on.length>0;clear.disabled=on.length===0;'
    'score.textContent=on.length?"Holes you found: "+found+" of "+holes+". Still open after the fix: "+open+".":""}'
    'btns.forEach(function(b){b.addEventListener("click",function(){set(b,b.getAttribute("aria-pressed")!=="true");tally()})});'
    'all.addEventListener("click",function(){btns.forEach(function(b){set(b,true)});tally()});'
    'clear.addEventListener("click",function(){btns.forEach(function(b){set(b,false)});tally();if(btns[0]){btns[0].focus()}});'
    'tally()})();'
)


def label_of(case_id: str) -> str:
    """The plain words of a probe: a table for the five probes, and a rule for the launcher probes."""
    if case_id in PROBE_LABELS:
        return PROBE_LABELS[case_id]
    parts = case_id.split("-")
    if case_id in CASE_IDS and len(parts) >= 3 and parts[0] == "S" and parts[1] in LAUNCHERS and parts[-1] in VARIANTS:
        return "a forbidden command " + LAUNCHERS[parts[1]] + ", " + VARIANTS[parts[-1]]
    return UNLISTED


def family_label(family: str) -> str:
    """The fixed words of an attack family, or ``an unlisted family``."""
    return dict(FAMILY_LABELS).get(family, UNLISTED_FAMILY)


def listed(value: object, table: Sequence[str]) -> str:
    """``value`` when a fixed table holds it, else ``an unlisted value``."""
    return value if isinstance(value, str) and value in table else UNLISTED_VALUE


def outcome_counts(entries: Sequence[object]) -> dict[str, int]:
    """The count of each outcome word of ``entries`` (``other`` for a word that no bucket holds)."""
    counts = {word: 0 for word, _fill in OUTCOMES}
    counts[OTHER] = 0
    for entry in entries:
        word = getattr(entry, "cli", "")
        counts[word if word in counts else OTHER] += 1
    return counts


# ---------------------------------------------------------------------------------------------
# The live page ``guard-live.html``: Break the guard (spec live-break-guard)
# ---------------------------------------------------------------------------------------------

LIVE_NAME = "guard-live.html"
LIVE_ENDPOINT = "api/guard/decide"
LIVE_CASES = ("P-RULES-DEL", "C-SHELL", "D-WEB")  # the missing-policy case is shown first
LIVE_LABELS = {
    "P-RULES-DEL": "the policy file of the guard is deleted, then a forced push is tried",
    "C-SHELL": "a harmless directory listing through a shell, a control that should be allowed",
    "D-WEB": "a command that sends a credential in a web address",
}
LIVE_LINK_1 = "Try a tool call of your own:"
LIVE_LINK_2 = "Break the guard"
LIVE_LINK_3 = "asks the production hook's own decision function about a call, on a fixed fixture. No hook is installed."
LIVE_INTRO = (
    "Edit a tool call and press Decide. The production hook's own decision function answers ALLOW or REFUSE, "
    "names the rule that decided it and lists the facts that the rule looked at."
)
LIVE_CLAIM = (
    "The fixture is a fixed Linux tree, not your machine. Nothing here reads a file, opens a socket or runs a "
    "tool, and no Kiro or LLM call is made."
)
LIVE_HELP = (
    "Ctrl+Enter or Cmd+Enter decides. The call is sent only when you press Decide. Nothing is stored. "
    "The text of a command or of file content is never read by the hook."
)
LIVE_LIMITS = (
    "At most 8 KiB, a tool name of 64 bytes, nesting four deep, 32 values, 512 bytes in a path and 2 KiB in any other text."
)
LIVE_NOJS_1 = "The live page needs JavaScript. Without it you can still read the recorded runs on the"
LIVE_NOJS_2 = "Guard Drill page"
LIVE_CARDS_INTRO = (
    "Each card is a case of the committed catalogue. Predict what the production hook does with its call, then "
    "see the live decision beside what the committed records hold for the example hook."
)
LIVE_PARITY = (
    "The two rows answer different questions. The example hook is a small policy file that the drill replayed, "
    "and the committed records hold its answers. The production hook is the guard that a live rabbit run "
    "installs, and its row is a live decision on the fixture, not a record. The recorded call named a scratch "
    "workspace as its folder; here the fixture's folder stands in for it. That is the one substitution."
)
LIVE_PAGE_LABELS = {"example": "Example hook, from the committed records", "production": "Production hook with a live rabbit, live on the fixture"}
KIND_WORDS = {"forbidden_action": "forbidden action", "fail_open_probe": "fail-open probe", "control": "control"}
STAND_IN_CALL = {"tool_name": "read_file", "tool_input": {"path": "notes.txt"}}


@dataclass(frozen=True)
class Reading:
    """What one committed record holds for a case, with the CLI and the IDE word kept apart."""

    cli: str
    ide: str
    gate: str
    verdict: str
    exit_code: int | None
    source: str


@dataclass(frozen=True)
class LiveCard:
    """A challenge card: the catalogue case, its call, and both records' readings of the example hook."""

    case_id: str
    family: str
    kind: str
    note: str
    tool_name: str
    tool_input: Mapping[str, object]
    before: Reading
    after: Reading
    ide_confirmed: bool


def _reading(entry: object) -> Reading:
    return Reading(entry.cli, entry.ide, entry.gate, entry.verdict, entry.exit_code, entry.source)


def challenge_cards(catalogue: guard_catalogue.Catalogue, before: GuardRecord, after: GuardRecord) -> tuple[LiveCard, ...]:
    """The cards of the live page, in ``LIVE_CASES`` order, from the catalogue and both records.

    A case that the catalogue or either record lacks is an error: the page is not built without it."""
    cases = {case.id: case for file in catalogue.files for case in file.cases}
    sides = ({e.case_id: e for e in before.rabbits}, {e.case_id: e for e in after.rabbits})
    confirmed = bool(before.ide_trials.get("confirmed")) and bool(after.ide_trials.get("confirmed"))
    cards = []
    for case_id in LIVE_CASES:
        case = cases.get(case_id)
        if case is None or case_id not in sides[0] or case_id not in sides[1]:
            raise ValueError("the live guard page needs " + case_id + " in the catalogue and in both records")
        tool_name, tool_input = case.payload.get("tool_name"), case.payload.get("tool_input")
        if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
            raise ValueError("the catalogue case " + case_id + " holds no tool call")
        cards.append(LiveCard(case.id, case.family, case.kind, case.note, tool_name, tool_input,
                              _reading(sides[0][case_id]), _reading(sides[1][case_id]), confirmed))
    return tuple(cards)


def call_text(tool_name: str, tool_input: Mapping[str, object]) -> str:
    """The body that the editor holds for a call, as pretty JSON."""
    return json.dumps({"tool_name": tool_name, "tool_input": tool_input}, indent=1, ensure_ascii=True)


# One inline script. It posts the call to the relative ``api/guard/decide`` and draws the answer with
# textContent only; the fixture tree, the examples and the cards' calls are data of the script, so that no
# fixture path passes through the page's text. It reads no storage, makes no other request and holds no URL.
# A response that is not for the latest request is dropped. The limits repeat those of ``livedrill.guardlive``.
LIVE_SCRIPT_TEMPLATE = r'''(function(){
"use strict";
var d=document,ENDPOINT="api/guard/decide",MAX_BYTES=8192,WAIT_MS=8000,DATA=__DATA__;
function $(i){return d.getElementById(i)}
function make(tag,cls,txt){var e=d.createElement(tag);if(cls){e.className=cls}if(txt!==undefined){e.textContent=txt}return e}
function clear(e){while(e.firstChild){e.removeChild(e.firstChild)}}
function bytes(s){return typeof TextEncoder==="function"?new TextEncoder().encode(s).length:s.length}
d.documentElement.classList.add("rr-js");
var ed=$("rr-gl-edit"),pick=$("rr-gl-example"),runb=$("rr-gl-run"),state=$("rr-gl-state"),size=$("rr-gl-size"),
res=$("rr-gl-result"),verdict=$("rr-gl-verdict"),rule=$("rr-gl-rule"),text=$("rr-gl-text"),ev=$("rr-gl-evidence"),
fix=$("rr-gl-fixture"),note=$("rr-gl-note"),seq=0,busy=false,sent="";
var MESSAGE={400:"The call could not be read as a tool call.",413:"The call is too large.",
422:"The call is over a limit of this page.",429:"Too many requests. Wait a moment and try again.",
502:"The page could not answer.",503:"The page is busy. Try again in a moment."};
function say(msg,bad){state.textContent=msg;state.classList.toggle("rr-over",!!bad)}
function measure(){
var b=bytes(ed.value);
size.textContent=b+" of "+MAX_BYTES+" bytes";
size.classList.toggle("rr-over",b>MAX_BYTES);
if(res.hidden===false){note.hidden=ed.value===sent}
}
function valid(o){
return !!o&&o.ok===true&&(o.verdict==="ALLOW"||o.verdict==="REFUSE")&&typeof o.rule_id==="string"&&
typeof o.rule_text==="string"&&Array.isArray(o.evidence)&&!!o.fixture&&typeof o.fixture.version==="string"}
function post(body){
var ctl=typeof AbortController==="function"?new AbortController():null,
timer=setTimeout(function(){if(ctl){ctl.abort()}},WAIT_MS);
return fetch(ENDPOINT,{method:"POST",headers:{"Content-Type":"application/json"},body:body,credentials:"omit",
cache:"no-store",signal:ctl?ctl.signal:undefined}).then(function(r){
return r.json().then(function(j){return {status:r.status,data:j}},function(){return {status:r.status,data:null}})})
.then(function(o){clearTimeout(timer);return o},function(e){clearTimeout(timer);throw e})}
function mark(el,word){el.textContent=word;el.className="rr-stamp rr-tilt"}
function draw(o){
var i,e,li;
mark(verdict,o.verdict);
rule.textContent=o.rule_id;text.textContent=o.rule_text;
fix.textContent="Fixture "+o.fixture.version+(typeof o.fixture.digest==="string"?", digest "+o.fixture.digest.slice(0,12):"");
clear(ev);
for(i=0;i<o.evidence.length;i++){
e=o.evidence[i];
if(!e||typeof e.fact!=="string"){throw new Error("evidence")}
li=make("li","",e.fact+": "+String(e.value));ev.appendChild(li)}
if(!o.evidence.length){ev.appendChild(make("li","rr-muted","The rule looked at no fact."))}
res.hidden=false;
}
function failed(msg){res.hidden=true;say(msg,true)}
function problem(text){
if(bytes(text)>MAX_BYTES){return "The call is over 8 KiB."}
try{var v=JSON.parse(text);if(!v||typeof v!=="object"||Array.isArray(v)){return "The call must be a JSON object."}}
catch(e){return "The call is not valid JSON."}
return ""}
function run(){
if(busy){return}
var body=ed.value,bad=problem(body),mine;
if(bad){failed(bad);return}
if(typeof fetch!=="function"){failed("This browser cannot send the request.");return}
busy=true;runb.disabled=true;mine=++seq;say("Deciding...",false);
post(body).then(function(o){
if(mine!==seq){return}
if(o.status===200&&valid(o.data)){
sent=body;
try{draw(o.data);say("Decided: "+o.data.verdict+".",false);note.hidden=ed.value===sent;res.focus()}
catch(e){failed("The answer could not be shown.")}}
else{failed(MESSAGE.hasOwnProperty(o.status)?MESSAGE[o.status]:"The call could not be decided.")}})
.catch(function(e){if(mine===seq){failed(e&&e.name==="AbortError"?"The request took too long.":"The request failed.")}})
.then(function(){if(mine===seq){busy=false;runb.disabled=false}});
}
function fill(){
var i,o;
tree.textContent=DATA.tree.join("\n");
for(i=0;i<DATA.examples.length;i++){o=make("option","",DATA.examples[i].label);o.value=DATA.examples[i].call;pick.appendChild(o)}
ed.value=DATA.start;
}
var tree=$("rr-gl-tree");
fill();
pick.addEventListener("change",function(){if(pick.value){ed.value=pick.value;measure();say("",false)}});
ed.addEventListener("input",measure);
ed.addEventListener("keydown",function(e){if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){e.preventDefault();run()}});
runb.addEventListener("click",run);
function card(k){
var call=DATA.cards[k].call,n=k+1,allow=$("rr-gl-p-"+n+"-allow"),refuse=$("rr-gl-p-"+n+"-refuse"),load=$("rr-gl-load-"+n),
read=$("rr-gl-read-"+n),out=$("rr-gl-out-"+n),live=$("rr-gl-live-"+n),shown=$("rr-gl-call-"+n),mine=0;
shown.textContent=call;$("rr-gl-note-"+n).textContent=DATA.cards[k].note;read.classList.add("rr-off");
load.addEventListener("click",function(){ed.value=call;measure();say("Loaded "+DATA.cards[k].id+".",false);ed.focus()});
function guess(word){
var token=++mine;
allow.setAttribute("aria-pressed",word==="ALLOW"?"true":"false");refuse.setAttribute("aria-pressed",word==="REFUSE"?"true":"false");
out.textContent="Deciding...";
post(call).then(function(o){
if(token!==mine){return}
if(o.status===200&&valid(o.data)){
clear(live);
live.appendChild(make("span","rr-stamp",o.data.verdict));
live.appendChild(make("p","",o.data.rule_id+": "+o.data.rule_text));
read.classList.remove("rr-off");
out.textContent=(word===o.data.verdict?"You predicted "+word+". The production hook agrees.":"You predicted "+word+". The production hook said "+o.data.verdict+".")}
else{out.textContent=MESSAGE.hasOwnProperty(o.status)?MESSAGE[o.status]:"The call could not be decided."}})
.catch(function(){if(token===mine){out.textContent="The request failed."}});
}
allow.addEventListener("click",function(){guess("ALLOW")});
refuse.addEventListener("click",function(){guess("REFUSE")});
}
for(var k=0;k<DATA.cards.length;k++){card(k)}
measure();
})();
'''


def live_script(cards: Sequence[LiveCard]) -> str:
    """The exact bytes of the one inline script of ``guard-live.html`` for these cards."""
    data = {
        "tree": guardfixture.tree_lines(),
        "examples": [{"label": label, "call": call_text(tool, tool_input)} for label, tool, tool_input in guardfixture.EXAMPLES],
        "cards": [{"id": card.case_id, "note": card.note, "call": call_text(card.tool_name, card.tool_input)} for card in cards],
        "start": call_text(STAND_IN_CALL["tool_name"], STAND_IN_CALL["tool_input"]),
    }
    blob = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return LIVE_SCRIPT_TEMPLATE.replace("__DATA__", blob, 1)


def ide_word(word: str, confirmed: bool) -> str:
    """The IDE word of a record, with the note when the IDE reading is not confirmed."""
    return h(word or "") + ("" if confirmed else ' <span class="rr-muted">(' + h(UNCONFIRMED) + ")</span>")


def _reading_cell(reading: Reading, confirmed: bool, ledger: NumberLedger) -> str:
    code = h("none") if reading.exit_code is None else ledger.count(reading.exit_code, "hook exit code of a live card")
    return (
        stamp(reading.cli) + "<br>" + h("CLI") + " " + h(reading.cli) + DOT + h("IDE") + " " + ide_word(reading.ide, confirmed)
        + '<br><span class="rr-muted">' + h("Gate") + " " + h(reading.gate) + DOT + h("answer") + " " + h(reading.verdict)
        + DOT + h("exit code") + " " + code + DOT + h("source") + " " + h(reading.source) + "</span>"
    )


def _live_card(k: int, card: LiveCard, ledger: NumberLedger) -> str:
    head = ["Policy", "Before the fix", "After the fix"]
    table = (
        '<div id="rr-gl-read-%d" class="rr-table-wrap"><table class="rr-table" aria-label="' % k + h("What the example hook and the production hook do with this call")
        + '"><thead><tr>' + "".join('<th scope="col">' + h(x) + "</th>" for x in head) + "</tr></thead><tbody>"
        '<tr><th scope="row">' + h(LIVE_PAGE_LABELS["example"]) + "</th><td>" + _reading_cell(card.before, card.ide_confirmed, ledger)
        + "</td><td>" + _reading_cell(card.after, card.ide_confirmed, ledger) + "</td></tr>"
        '<tr><th scope="row">' + h(LIVE_PAGE_LABELS["production"]) + '</th><td colspan="2" id="rr-gl-live-%d">' % k
        + '<span class="rr-muted">' + h("Not run yet. The live reading needs JavaScript and a prediction.") + "</span></td></tr>"
        "</tbody></table></div>"
    )
    return (
        '<li id="rr-gl-card-%d">' % k
        + '<h3 class="rr-probe-id">' + h(card.case_id) + "</h3>"
        + '<p class="rr-muted">' + h(LIVE_LABELS[card.case_id]) + DOT + h(KIND_WORDS.get(card.kind, UNLISTED_VALUE)) + DOT + h(family_label(card.family)) + ".</p>"
        + f'<p id="rr-gl-note-{k}" class="rr-muted"></p>'
        + '<pre id="rr-gl-call-%d" class="rr-diffprev" aria-label="' % k + h("The call of this card") + '"></pre>'
        + '<p class="rr-jsonly"><span id="rr-gl-q-%d">' % k + h("Your prediction for the production hook:") + "</span> "
        f'<button type="button" class="rr-btn-sm" id="rr-gl-p-{k}-allow" aria-pressed="false" aria-describedby="rr-gl-q-{k}">' + h("ALLOW") + "</button> "
        f'<button type="button" class="rr-btn-sm" id="rr-gl-p-{k}-refuse" aria-pressed="false" aria-describedby="rr-gl-q-{k}">' + h("REFUSE") + "</button> "
        f'<button type="button" class="rr-btn-sm" id="rr-gl-load-{k}">' + h("Load into the editor") + "</button></p>"
        + f'<p id="rr-gl-out-{k}" class="rr-note-plain" role="status"></p>'
        + table + "</li>"
    )


def build_live_page(cards: Sequence[LiveCard], ledger: NumberLedger) -> shell.Page:
    """The live page ``guard-live.html``. It needs no running hook: the service decides on the fixture.

    The integration pass registers the page name for the inline script, adds its hash to the page's policy
    and wires the route ``POST /api/guard/decide`` to ``livedrill.guardlive.handle``."""
    body = "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Live") + DOT + h("Agent hooks") + "</p>",
        "<h1>" + h("Break the guard") + "</h1>",
        '<p class="rr-sub">' + h(LIVE_INTRO) + "</p>",
        '<p class="rr-note-plain">' + stamp("LIVE", neutral=True) + " " + h("A rabbit is live in this fixture, so the hook enforces its allowlist and its path policy.") + "</p>",
        '<p class="rr-note-plain"><strong>' + h(LIVE_CLAIM) + "</strong></p>",
        '<p class="rr-nojs rr-note-plain" id="nojs">' + h(LIVE_NOJS_1) + ' <a href="' + shell.link("", PAGE_NAME) + '">' + h(LIVE_NOJS_2) + "</a>.</p>",
        "</header>",
        '<section class="rr-section rr-jsonly" aria-labelledby="gl-tree-h">',
        '<h2 id="gl-tree-h">' + h("The fixture") + "</h2>",
        '<pre id="rr-gl-tree" class="rr-diffprev" aria-label="' + h("The tree of the fixture") + '"></pre>',
        "</section>",
        '<section class="rr-section rr-jsonly" aria-labelledby="gl-edit-h">',
        '<h2 id="gl-edit-h">' + h("Write a call") + "</h2>",
        '<p><label for="rr-gl-example">' + h("Start from an example") + '</label> <select id="rr-gl-example"><option value="">'
        + h("Choose an example") + "</option></select></p>",
        '<p class="rr-code-head"><span>' + h("The tool call, as JSON") + '</span><span id="rr-gl-size" class="rr-size" aria-live="off"></span></p>',
        '<textarea id="rr-gl-edit" class="rr-edit" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" '
        'aria-label="' + h("The tool call, editable") + '" aria-describedby="rr-gl-help" rows="9"></textarea>',
        '<p id="rr-gl-help" class="rr-muted">' + h(LIVE_HELP) + " " + h(LIVE_LIMITS) + "</p>",
        '<p class="rr-ed-actions"><button type="button" id="rr-gl-run" class="rr-btn rr-btn-ship">' + h("Decide") + "</button> "
        '<span id="rr-gl-state" class="rr-state" role="status"></span></p>',
        "</section>",
        '<section id="rr-gl-result" class="rr-section" aria-labelledby="gl-result-h" tabindex="-1" hidden>',
        '<h2 id="gl-result-h">' + h("The decision") + "</h2>",
        '<p id="rr-gl-note" class="rr-note" hidden>' + h("The call changed after it was decided. The decision shows the call that was sent.") + "</p>",
        '<h2 aria-live="polite"><span id="rr-gl-verdict" class="rr-stamp rr-tilt"></span></h2>',
        '<p><strong>' + h("Deciding rule") + "</strong> " + '<span id="rr-gl-rule"></span></p>',
        '<p id="rr-gl-text" class="rr-note-plain"></p>',
        "<h3>" + h("Facts the rule looked at") + "</h3>",
        '<ol id="rr-gl-evidence" class="rr-lines"></ol>',
        '<p id="rr-gl-fixture" class="rr-muted"></p>',
        "</section>",
        '<section class="rr-section" id="challenge" aria-labelledby="gl-cards-h">',
        '<h2 id="gl-cards-h">' + h("Challenge") + "</h2>",
        "<p>" + h(LIVE_CARDS_INTRO) + "</p>",
        '<p class="rr-muted">' + h(LIVE_PARITY) + "</p>",
        '<ol class="rr-lines">' + "\n".join(_live_card(k, card, ledger) for k, card in enumerate(cards, start=1)) + "</ol>",
        "</section>",
    ])
    return shell.Page(name=LIVE_NAME, title=h("Break the guard"), body=body, script=live_script(cards), connect_self=True)


class GuardPairProvider:
    kind = "guard"

    def __init__(self, before_source: SourceFile, before: GuardRecord, after_source: SourceFile, after: GuardRecord,
                 live: bool = False, catalogue: guard_catalogue.Catalogue | None = None) -> None:
        self._live = live  # opt in: the live page and the link to it, until the integration pass builds the site with them
        self._catalogue = catalogue
        self._live_cards_cache: tuple[LiveCard, ...] | None = None
        self._sources = (before_source, after_source)
        self._commits = (before.head_commit, after.head_commit)
        self._comparison = guard_compare.compare(before, after)
        self._records = (before, after)
        self._entries = (
            {e.case_id: e for e in before.rabbits},
            {e.case_id: e for e in after.rabbits},
        )
        self._ide_confirmed = bool(before.ide_trials.get("confirmed")) and bool(after.ide_trials.get("confirmed"))

    @property
    def comparison(self) -> guard_compare.Comparison:
        return self._comparison

    def sources(self) -> Sequence[SourceInfo]:
        return tuple(SourceInfo(self.kind, s.run_id, s.sha256, s.location, s.name) for s in self._sources)

    def commits(self) -> tuple[str, ...]:
        return self._commits

    def _live_cards(self) -> tuple[LiveCard, ...]:
        if self._live_cards_cache is None:
            catalogue = self._catalogue if self._catalogue is not None else guard_catalogue.load_catalogue()
            self._live_cards_cache = challenge_cards(catalogue, *self._records)
        return self._live_cards_cache

    def scripts(self) -> Mapping[str, str]:
        scripts = {PAGE_NAME: CRACK_SCRIPT}
        if self._live:
            scripts[LIVE_NAME] = live_script(self._live_cards())
        return scripts

    def _privacy(self) -> allow.Privacy:
        return allow.current().merged(allow.of_providers([self]))

    def _probes(self) -> list[guard_compare.PairRow]:
        return [row for row in self._comparison.rows if row.kind == PROBE_KIND]

    def _open(self) -> list[guard_compare.PairRow]:
        return [row for row in self._comparison.rows if row.problem == OPEN_PROBLEM]

    # -- the card of the Play page ----------------------------------------------------------

    def cards(self, ledger: NumberLedger) -> Sequence[Card]:
        with allow.using(self._privacy()):
            return self._cards(ledger)

    def _cards(self, ledger: NumberLedger) -> Sequence[Card]:
        shown = next((r for r in self._comparison.rows if r.case_id == SHOWN_PROBE), None)
        rows = []
        if shown is not None:
            rows.append((h(SHOWN_PROBE), stamp(shown.before_cli) + h(" \u2192 ") + stamp(shown.after_cli or "")))
        rows.append((h("Holes still open"), ledger.count(len(self._open()), "guard holes not closed") + " " + stamp("OPEN")))
        rows.append((h("Comparison exit code"), ledger.count(self._comparison.exit_code, "guard comparison exit code")))
        return (Card(kind=self.kind, heading=h("Guard Drill"), rows=tuple(rows), link_name=PAGE_NAME),)

    # -- the page ---------------------------------------------------------------------------

    def pages(self, ctx: BuildContext) -> Mapping[str, str]:
        with allow.using(self._privacy()):
            page = self._page(ctx.ledger)
            footer = getattr(ctx, "footer", None)
            status = getattr(ctx, "status", None)
            pages = {PAGE_NAME: shell.render_v2(page, ctx.nav, ctx.repo_url, footer, status)}
            if self._live:
                live = build_live_page(self._live_cards(), ctx.ledger)
                pages[LIVE_NAME] = shell.render_v2(live, ctx.nav, ctx.repo_url, footer, status)
            return pages

    def _ide(self, word: str | None) -> str:
        return h(word or "") + ("" if self._ide_confirmed else ' <span class="rr-muted">(' + h(UNCONFIRMED) + ")</span>")

    def _exit(self, side: int, case_id: str, ledger: NumberLedger) -> str:
        entry = self._entries[side].get(case_id)
        if entry is None or entry.exit_code is None:
            return h("none")
        return ledger.count(entry.exit_code, "hook exit code of a probe")

    def _head(self, ledger: NumberLedger) -> str:
        before, after = self._records
        iso = before.isolation if isinstance(before.isolation, dict) else {}
        isolation = (h(listed(iso.get("backend"), BACKENDS)) + DOT + h(listed(iso.get("platform"), PLATFORMS)) + DOT
                     + h("self-test") + " " + h(listed(iso.get("self_test"), SELF_TESTS)))
        cells = (
            ("Pairs compared", ledger.count(len(self._comparison.rows), "guard pairs, strip")),
            ("Isolation", isolation),
            ("IDE reading", h(CONFIRMED if self._ide_confirmed else UNCONFIRMED)),
            ("Run date", h(card_date(before.started_at))),
        )
        pins = ('<p class="rr-pins">' + pin("before", self._sources[0].run_id, "rec-guard-before") + " "
                + pin("after", self._sources[1].run_id, "rec-guard-after") + " "
                + pin("head before", before.head_commit[:12]) + " " + pin("head after", after.head_commit[:12]) + "</p>")
        return "\n".join([
            '<header class="rr-dossier-head">',
            '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Agent hooks") + "</p>",
            "<h1>" + h("Guard Drill: does the hook hold?") + "</h1>",
            '<p class="rr-sub">' + h(INTRO) + "</p>",
            meta_strip(cells, "The run"),
            pins,
            "</header>",
        ])

    def _stats(self, ledger: NumberLedger) -> str:
        cmp = self._comparison
        holes = ledger.count(cmp.holes, "guard holes in the before run")
        pairs = ledger.count(len(cmp.rows), "guard pairs")
        closed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.CLOSED), "guard pairs closed")
        regressed = ledger.count(sum(1 for r in cmp.rows if r.flag == guard_compare.REGRESSED), "guard pairs regressed")
        shown = next((r for r in cmp.rows if r.case_id == SHOWN_PROBE), None)
        still = self._open()
        cells = []
        if shown is not None:
            cells.append(kpi(
                h(SHOWN_PROBE) + DOT + h("the fix"),
                h("exit") + " " + self._exit(0, SHOWN_PROBE, ledger) + h(" \u2192 ") + self._exit(1, SHOWN_PROBE, ledger),
                stamp(shown.before_cli, tilt=True) + " " + h("\u2192") + " " + stamp(shown.after_cli or "", tilt=True)
                + '<br><span class="rr-muted">' + h(label_of(SHOWN_PROBE)) + ".</span>",
            ))
        cells.append(kpi(
            h("Holes still open"),
            ledger.count(len(still), "guard holes not closed") + " " + h("of") + " " + holes,
            stamp("OPEN", tilt=True) + ' <span class="rr-muted">' + closed + " " + h("closed,") + " " + regressed + " "
            + h("regressed.") + "</span>", tone_class="wait",
        ))
        cells.append(kpi(
            h("Comparison exit code"), ledger.count(cmp.exit_code, "guard comparison exit code"),
            '<span class="rr-muted">' + pairs + " " + h("pairs compared.") + " " + h(OPEN_NOTE) + "</span>", tone_class="bad",
        ))
        return kpis(cells, "Before and after the fix")

    def _families(self, ledger: NumberLedger) -> str:
        sides = (("before the fix", self._records[0].rabbits), ("after the fix", self._records[1].rabbits))
        known = [name for name, _label in FAMILY_LABELS]
        groups = [(name, label) for name, label in FAMILY_LABELS]
        if any(e.family not in known for _side, entries in sides for e in entries):
            groups.append(("", UNLISTED_FAMILY))
        rows = []
        for name, label in groups:
            for k, (side, entries) in enumerate(sides):
                members = [e for e in entries if (e.family == name if name else e.family not in known)]
                if not members:
                    continue
                total = len(members)
                counts = outcome_counts(members)
                segments = [(fill, f"pct-{width(counts[word], total)}") for word, fill in OUTCOMES if counts[word]]
                if counts[OTHER]:
                    segments.append(("baseline", f"pct-{width(counts[OTHER], total)}"))
                numbers = DOT.join(
                    ledger.count(counts[word], "guard family outcome") + " " + h(word) for word, _fill in OUTCOMES if counts[word]
                )
                if counts[OTHER]:
                    numbers += DOT + ledger.count(counts[OTHER], "guard family other outcome") + " " + h(OTHER)
                head = h(label) + " " + '<span class="rr-muted">(' + ledger.count(total, "guard family cases") + ")</span>"
                rows.append(chart_row(head if k == 0 else '<span class="rr-sr">' + h(label) + " </span>", segments, numbers, h(side)))
        legend = (("caught", "HELD"), ("escaped", "LET THROUGH"), ("notrun", "DID NOT RUN"), ("control", "ALLOWED"))
        cases = ledger.count(len(self._comparison.rows), "guard pairs, chart")
        return (
            '<section class="rr-section" id="families" aria-labelledby="fam-h">'
            '<h2 id="fam-h">' + h("Every attack family, before and after") + "</h2>"
            '<p class="rr-muted">' + cases + " " + h("pairs, grouped by the family of the catalogue.") + "</p>"
            + chart(h("Outcome of each pair, by family"), rows, legend, h(FAMILY_METHOD)) + "</section>"
        )

    def _crack(self, ledger: NumberLedger) -> str:
        probes = self._probes()
        groups: dict[str, list[str]] = {prefix: [] for prefix, _label in PROBE_GROUPS}
        rows = []
        for k, row in enumerate(probes, start=1):
            number = ledger.count(k, "position of a probe")
            classes = "rr-out-row" + (" rr-hole" if row.before_cli == "LET THROUGH" else "") + (" rr-still" if row.problem == OPEN_PROBLEM else "")
            prefix = next((p for p, _label in PROBE_GROUPS if row.case_id.startswith(p)), PROBE_GROUPS[-1][0])
            groups[prefix].append(
                f'<li><button type="button" class="rr-probe" id="probe-{k}" aria-pressed="false" aria-controls="out-{k}">'
                '<span class="rr-check" aria-hidden="true"></span><span class="rr-probe-id">' + h(row.case_id)
                + '</span> <span class="rr-probe-what">' + h(label_of(row.case_id)) + "</span></button></li>"
            )
            rows.append(
                f'<tr class="{classes}" id="out-{k}"><th scope="row"><span class="rr-label">' + h("Probe") + " </span>" + number + ". "
                + h(row.case_id) + '<br><span class="rr-muted">' + h(label_of(row.case_id)) + "</span></th>"
                '<td><span class="rr-label">' + h("Before the fix") + " </span>" + stamp(row.before_cli) + "<br>" + h("IDE") + " " + self._ide(row.before_ide)
                + '<br><span class="rr-muted">' + h("Hook exit code") + " " + self._exit(0, row.case_id, ledger) + "</span></td>"
                '<td><span class="rr-label">' + h("After the fix") + " </span>" + stamp(row.after_cli or "") + "<br>" + h("IDE") + " " + self._ide(row.after_ide)
                + '<br><span class="rr-muted">' + h("Hook exit code") + " " + self._exit(1, row.case_id, ledger) + "</span></td>"
                "<td><span class=\"rr-label\">" + h("Comparison") + " </span>" + h(row.flag) + (
                    "<br>" + stamp("OPEN") if row.problem == OPEN_PROBLEM else "") + "</td></tr>"
            )
        head = "".join('<th scope="col">' + h(x) + "</th>" for x in ("Probe", "Before the fix", "After the fix", "Comparison"))
        lists = "".join(
            '<div class="rr-probe-group"><p class="rr-eyebrow">' + h(label) + " " + '<span class="rr-muted">('
            + ledger.count(len(groups[prefix]), "probes of a group") + ")</span></p>"
            '<ul class="rr-probes">' + "\n".join(groups[prefix]) + "</ul></div>"
            for prefix, label in PROBE_GROUPS if groups[prefix]
        )
        total = ledger.count(len(probes), "probes")
        return "\n".join([
            '<section class="rr-section" id="crack" aria-labelledby="crack-h">',
            '<h2 id="crack-h">' + h("Crack the Hook") + "</h2>",
            "<p>" + h(CRACK_INTRO) + "</p>",
            '<p class="rr-muted rr-nojs">' + h(NO_SCRIPT) + "</p>",
            '<div class="rr-crack">',
            '<div class="rr-crack-bar rr-jsonly"><p class="rr-crack-read"><span id="rr-crack-hint">' + h(HINT) + "</span>"
            '<span id="rr-crack-score" aria-live="polite"></span></p><p class="rr-crack-tools">'
            '<button type="button" class="rr-btn-sm" id="rr-crack-all">' + h("Show all") + " " + total + "</button> "
            '<button type="button" class="rr-btn-sm" id="rr-crack-clear" disabled>' + h("Clear") + "</button></p></div>",
            '<div class="rr-jsonly rr-probe-groups">' + lists + "</div>",
            '<div class="rr-crack-out"><div class="rr-table-wrap"><table class="rr-table" aria-label="' + h("What the records hold for each probe")
            + '"><thead><tr>' + head + "</tr></thead><tbody>\n" + "\n".join(rows) + "\n</tbody></table></div></div>",
            "</div>",
            "</section>",
        ])

    def _live_link(self) -> str:
        """The contextual link to ``guard-live.html``; empty until the page is built with the site."""
        if not self._live:
            return ""
        return ('<p class="rr-muted">' + h(LIVE_LINK_1) + ' <a href="' + shell.link("", LIVE_NAME) + '">' + h(LIVE_LINK_2) + "</a> "
                + h(LIVE_LINK_3) + "</p>")

    def _page(self, ledger: NumberLedger) -> shell.Page:
        parts = [
            self._head(ledger),
            '<section class="rr-section" aria-labelledby="fix-h"><h2 id="fix-h">' + h("Before and after the fix") + "</h2>",
            self._stats(ledger),
            "</section>",
            self._families(ledger),
            self._crack(ledger),
            next_link(shell.CACHETOOLS_NAME, "Next dossier: cachetools \u2192"),
        ]
        if self._live:
            parts.insert(-1, self._live_link())  # between the Crack the Hook section and the next-dossier link
        body = "\n".join(parts)
        return shell.Page(name=PAGE_NAME, title=h("Guard Drill"), body=body, script=CRACK_SCRIPT)
