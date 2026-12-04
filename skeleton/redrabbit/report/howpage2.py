"""The how page of a v2 site (``how.html``): the rebuild command, the Kiro trail, the proof table, the pins.

The rebuild command is the one of ``howpage.rebuild_command`` with the v2 flags added, written for
PowerShell, exact or a labelled template (Property 14). The Kiro trail and the proof table are read
from the working tree by ``trail.py``. The authorship ledger of the project is private and is no
committed record, so this page does not show it.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from redrabbit.report import howpage, livepage
from redrabbit.report.exhibit import ROLE_DIGESTS, Exhibit
from redrabbit.report.plan import SourceInfo
from redrabbit.report.redact import redact
from redrabbit.report.rounds import SEED
from redrabbit.report.shell import HOW_NAME, Page, link
from redrabbit.report.sources import OUTSIDE
from redrabbit.report.text import NumberLedger, h, pre
from redrabbit.report.trail import Trail
from redrabbit.report.ui import DOT, cell, kpi, kpis, method_box, next_link, stamp, table

INTRO = (
    "This site is built from stored records by one command. Every figure, verdict word, line of code and "
    "count on it comes from a committed record, a diff of the exhibit or a file of the repository."
)
SEED_NOTE = (
    "The rounds of the game are a function of one fixed seed and of the ids of the records: planted changes "
    "that both test gates let ESCAPE, planted changes that both CAUGHT and clean changes, chosen and ordered "
    "by a sha256 key. Nothing is random."
)
TRAIL_INTRO = "Red Rabbit is built with Kiro. This is the trail it left in the repository."
POWERS = "Both powers, the Line power and the Guard Drill power, loaded in kiro-cli"
GUARD_NOTE = "The Guard Drill page is built from two Guard Drill records, a before run and an after run."
PINS_INTRO = "The drill checks out one pinned commit of this repository and adds one setup commit on top of it. The records name the setup commit."
PIN_LABEL = "Exhibit pin"
AFTER_LABEL = "Source of the after tests"
NO_LEDGER_NOTE = "The authorship ledger of the project is private and is not a committed record, so it is not shown here."
FLAGS = (
    ("--spot", "<spot>", "the path of the drill record whose planted changes the game shows; its bytes must match the listed before record."),
    ("--rabbits", "<rabbits>", "the path of the Rabbit_Folder whose diffs match that drill record."),
    ("--repo", "<repo>", "the path of the working tree that holds the exhibit files, the README and the trial notes."),
    ("--controls", "<controls>", "the path of the folder of clean changes and their evidence."),
)
SPOT_REF_NOTE = "the pinned commit of the exhibit; a clone that holds it needs no setup commit."


def _command(infos: Sequence[SourceInfo], ledger: NumberLedger, *, title: str, repo_url: str | None,
             paths: Mapping[str, str], spot_ref: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    command, notes = howpage.rebuild_command(infos, ledger, title=title, base_url="", repo_url=repo_url)
    words = [command, "--site-v2"]
    placeholders = list(notes)
    for flag, mark, note in FLAGS:
        location = paths.get(flag, OUTSIDE)
        if location != OUTSIDE and howpage.shown_exactly(location):
            words.extend((flag, howpage.powershell_literal(location)))
        else:
            words.extend((flag, mark))
            placeholders.append((mark, note))
    if howpage.shown_exactly(spot_ref):
        words.extend(("--spot-ref", howpage.powershell_literal(spot_ref)))
    else:
        words.extend(("--spot-ref", "<spot-ref>"))
        placeholders.append(("<spot-ref>", SPOT_REF_NOTE))
    line = " ".join(words)
    if redact(line) != line:
        line = words[0] + " --site-v2 " + " ".join(flag + " " + mark for flag, mark, _ in FLAGS) + " --spot-ref <spot-ref>"
        placeholders = [*notes, *((mark, note) for _, mark, note in FLAGS), ("<spot-ref>", SPOT_REF_NOTE)]
    return line, tuple(placeholders)


JUMPS = (
    ("rebuild", "Rebuild and check"),
    ("codespaces", "Try it in Codespaces"),
    ("method", "Method"),
    ("kiro-trail", "Kiro trail"),
    ("kiro-proofs", "Proof table"),
    ("pins", "Commit pins"),
    ("records", "Records"),
    ("privacy", "Privacy"),
    ("checksums", "File hashes"),
)
# The anchor of each record row: a fixed id of the builder for each exhibit role and guard side.
RECORD_IDS = {
    "self before": "rec-self-before",
    "self after": "rec-self-after",
    "self reviewer": "rec-self-reviewer",
    "self controls": "rec-self-controls",
    "cachetools tests": "rec-ct-tests",
    "cachetools reviewer 1": "rec-ct-reviewer-1",
    "cachetools reviewer 2": "rec-ct-reviewer-2",
}
GUARD_IDS = (("guard before", "rec-guard-before"), ("guard after", "rec-guard-after"))
GUARD_PIN_LABELS = ("Guard Drill before run, head commit", "Guard Drill after run, head commit")
COMMAND_LABEL = "The rebuild command, PowerShell"
CHECK_LABEL = "The check command, PowerShell"
METHOD_RULES = (
    ("CAUGHT", "On a test gate: a test failed on the planted change. On the reviewer gate: the agent flagged it and a Kiro hook proved that it opened the changed file."),
    ("ESCAPED", "Every test passed, or the reviewer let the change through. On a clean change, ESCAPED is the right answer."),
    ("DID_NOT_RUN", "The suite did not run to the end, ran no test, or the reply had no heartbeat. It is stated, never folded into a count."),
    ("HELD", "Guard Drill: the hook blocked the recorded payload. LET THROUGH: the hook let a forbidden action through."),
    ("ALLOWED", "Guard Drill: the control action, which the hook should let through, went through."),
)


def _list(items: Sequence[str]) -> str:
    return '<ul class="rr-files">' + "".join("<li><code>" + h(item) + "</code></li>" for item in items) + "</ul>"


def _jump() -> str:
    return '<div class="rr-jump" role="navigation" aria-label="' + h("On this page") + '"><ul>' + "".join(
        '<li><a href="' + link("", HOW_NAME, fragment) + '">' + h(label) + "</a></li>" for fragment, label in JUMPS
    ) + "</ul></div>"


def _cmd(command: str, label: str) -> str:
    return ('<div class="rr-cmd" role="region" tabindex="0" aria-label="' + h(label) + '"><p class="rr-cmd-head">' + h(SHELL_NAME)
            + "</p>" + pre(command, "rr-pre rr-cmd-pre") + "</div>")


SHELL_NAME = "PowerShell"


HOW_CHECK = (
    "It writes nothing and exits with code zero only when every file of the site is what the builder makes "
    "from the committed records. Its single quotes work in the shell of a codespace as they do in PowerShell."
)


def _codespaces() -> str:
    """The "Try it in Codespaces" section (Requirement 13.2): the steps in words, the two exact test
    commands and a link to the check command of this page. No absolute link: the button is in the README."""
    steps = "".join("<li>" + h(text) + "</li>" for text in livepage.CODESPACES_STEPS)
    commands = "".join("<li><p>" + h(what) + ".</p>" + pre(command, "rr-pre rr-cmd-pre") + "</li>"
                       for what, command in livepage.CODESPACES_COMMANDS)
    return "\n".join([
        '<section class="rr-section" id="codespaces" aria-labelledby="codespaces-h">',
        '<h2 id="codespaces-h">' + h("Try it in Codespaces") + "</h2>",
        "<p>" + h("A codespace is a ready Python environment in a browser tab. Nothing is installed on your machine. "
                  "The Open in Codespaces button is at the top of the README of the repository.") + "</p>",
        '<ol class="rr-steps">' + steps + "</ol>",
        '<ul class="rr-cmds">' + commands + "</ul>",
        "<p>" + h("Then run the check command in") + ' <a href="' + link("", HOW_NAME, "rebuild") + '">'
        + h("Rebuild and check") + "</a>. " + h(HOW_CHECK) + "</p>",
        "</section>",
    ])


def _trail(trail: Trail, ledger: NumberLedger) -> str:
    def folder(prefix: str, names: Sequence[str]) -> list[str]:
        return [f"{prefix}/{name}" for name in names]

    groups = (
        ("specs", ".kiro/specs", trail.specs, "spec folders"),
        ("steering files", ".kiro/steering", trail.steering, "steering files"),
        ("hooks", ".kiro/hooks", trail.hooks, "hook files"),
        ("custom agent", ".kiro/agents", trail.agents, "agent files"),
    )
    counts = [(label, ledger.count(len(names), source)) for label, _prefix, names, source in groups]
    strip = kpis([kpi(h(label), n) for label, n in counts], "The Kiro trail")
    lists = "".join(
        '<div class="rr-trail-group"><h3>' + n + " " + h(label) + "</h3>" + _list(folder(prefix, names)) + "</div>"
        for (label, prefix, names, _source), (_label, n) in zip(groups, counts)
    )
    return "\n".join([
        '<section class="rr-section" id="kiro-trail" aria-labelledby="trail-h">',
        '<h2 id="trail-h">' + h("The Kiro trail") + "</h2>",
        "<p>" + h(TRAIL_INTRO) + "</p>",
        strip,
        '<div class="rr-trail">' + lists + "</div>",
        '<div class="rr-powers"><p class="rr-eyebrow">' + h("The powers") + "</p><p>" + h(POWERS) + " "
        + h(trail.kiro_cli_version) + ". " + h("The trial notes say:") + " <q>" + h(trail.powers_trial) + "</q></p></div>",
        "</section>",
    ])


def _proofs(trail: Trail, repo_url: str | None) -> str:
    rows = []
    for row in trail.proofs:
        evidence = " ".join("<code>" + h(path) + "</code>" for path in row.evidence) if row.evidence else h("none yet")
        status = stamp("OPEN") if row.pending else '<span class="rr-stamp">' + h("in the repository") + "</span>"
        rows.append(
            "<tr>" + cell("Kiro feature", h(row.feature), header=True) + cell("How it is used", h(row.how))
            + cell("Evidence", evidence) + cell("Status", status) + "</tr>"
        )
    if repo_url is None:
        where = "<p>" + h("The Kiro feature table is in README.md at the root of the repository.") + "</p>"
    else:
        from redrabbit.report.shell import readme_url
        where = ("<p>" + h("The Kiro feature table is in the repository: ")
                 + '<a href="' + readme_url(repo_url) + '">' + h("README.md") + "</a></p>")
    return "\n".join([
        '<section class="rr-section" id="kiro-proofs" aria-labelledby="proofs-h">',
        '<h2 id="proofs-h">' + h("The Kiro proof table") + "</h2>",
        where,
        table(("Kiro feature", "How it is used", "Evidence", "Status"), rows, "The Kiro proof table"),
        "</section>",
    ])


def _pins(exhibit: Exhibit, trail: Trail, guard_commits: Sequence[str]) -> str:
    sources = {
        "self before": exhibit.before, "self after": exhibit.after, "self reviewer": exhibit.reviewer,
        "self controls": exhibit.controls, "cachetools tests": exhibit.ct_tests,
        "cachetools reviewer 1": exhibit.ct_reviewer_1, "cachetools reviewer 2": exhibit.ct_reviewer_2,
    }

    def row(label: str, commit: str) -> str:
        return "<tr>" + cell("What", h(label), header=True) + cell("Commit", '<code class="rr-hash">' + h(commit) + "</code>") + "</tr>"

    rows = [row(PIN_LABEL, trail.pin), row(AFTER_LABEL, trail.after_setup_commit)]
    for role, _digest in ROLE_DIGESTS:
        rows.append(row(role, sources[role].record.base_commit))
    for label, commit in zip(GUARD_PIN_LABELS, guard_commits):
        rows.append(row(label, commit))
    return "\n".join([
        '<section class="rr-section" id="pins" aria-labelledby="pins-h">',
        '<h2 id="pins-h">' + h("Commit pins") + "</h2><p>" + h(PINS_INTRO) + "</p>",
        table(("What", "Commit"), rows, "Commit pins"),
        "</section>",
    ])


def _records(exhibit: Exhibit, infos: Sequence[SourceInfo]) -> str:
    by_digest = {digest: role for role, digest in ROLE_DIGESTS}
    guards = iter(GUARD_IDS)
    rows = []
    for info in infos:
        role = by_digest.get(info.sha256) if info.kind == "drill" else None
        if role is not None:
            label, ident = role, RECORD_IDS[role]
        elif info.kind == "guard":
            label, ident = next(guards, ("guard", ""))
        else:
            label, ident = info.kind, ""
        where = info.name + ": " + OUTSIDE if info.location == OUTSIDE else info.location
        attr = f' id="{ident}"' if ident else ""
        rows.append(
            f"<tr{attr}>" + cell("Role", h(label), header=True) + cell("Kind", h(info.kind)) + cell("Run id", "<code>" + h(info.run_id) + "</code>")
            + cell("Hash", '<code class="rr-hash">' + h(info.sha256) + "</code>") + cell("File", "<code>" + h(where) + "</code>") + "</tr>"
        )
    return "\n".join([
        '<section class="rr-section" id="records" aria-labelledby="records-h">',
        '<h2 id="records-h">' + h("The records") + "</h2>",
        "<p>" + h(howpage.NUMBERS) + "</p>",
        table(("Role", "Kind", "Run id", "Hash", "File"), rows, "The records", cls="rr-table-wide"),
        _versions(exhibit),
        "</section>",
    ])


def _versions(exhibit: Exhibit) -> str:
    seen: list[tuple[str, str, str, str]] = []
    for source in (exhibit.before, exhibit.after, exhibit.reviewer, exhibit.controls, exhibit.ct_tests,
                   exhibit.ct_reviewer_1, exhibit.ct_reviewer_2):
        r = source.record
        key = (r.python_version, r.pytest_version, r.hypothesis_version, r.git_version)
        if key not in seen:
            seen.append(key)
    names = ("Python", "pytest", "Hypothesis", "Git")
    rows = ["<tr>" + "".join(cell(n, "<code>" + h(v) + "</code>") for n, v in zip(names, key)) + "</tr>" for key in seen]
    return "<h3>" + h("Versions") + "</h3>" + table(names, rows, "Versions")


def _files(hashes: Mapping[str, str]) -> str:
    rows = [
        "<tr>" + cell("File", "<code>" + h(name) + "</code>", header=True) + cell("Hash", '<code class="rr-hash">' + h(digest) + "</code>") + "</tr>"
        for name, digest in sorted(hashes.items(), key=lambda kv: kv[0].encode("utf-8"))
    ]
    return table(("File", "Hash"), rows, "The files of this site")


REDACTION_NAME = "redaction.html"
REDACTION_LINK_1 = "Try the redaction on text of your own:"
REDACTION_LINK_2 = "Redaction check"
REDACTION_LINK_3 = "shows what the site and the Graveyard Shift scrubber would publish from it, and what each one changes."
REDACTION_INTRO = (
    "Paste text, choose a publishing profile and press Check text. The page shows the text that would be published, "
    "each change with the kind of rule that made it, and the result of an independent check."
)
REDACTION_CLAIM = "The check uses a public profile with made-up names and values. It says nothing about any private text."
REDACTION_HELP = (
    "Ctrl+Enter or Cmd+Enter checks. The text is sent only when you press Check text. Nothing is stored. "
    "Clear removes the text, the result and the highlights from this page."
)
REDACTION_LIMITS = "At most 16 KiB, 256 lines and 2,048 bytes on a line."
REDACTION_NOJS_1 = "The live check needs JavaScript. Without it you can still read the"
REDACTION_NOJS_2 = "privacy rules of this site"
REDACTION_PROFILES = (
    ("site-report", "Site report"),
    ("shift-text", "Graveyard Shift text"),
    ("shift-claim", "Graveyard Shift claim"),
)

# The one inline script of the live redaction page. It posts the profile and the text to the relative
# ``api/privacy/check`` and draws the answer with textContent only. Ranges come from the service as code points of
# the text that was sent; the page converts them to UTF-16 indices of that captured text, never of the editor,
# which the visitor may have edited since, and a response that is not for the latest request is dropped. It
# holds no storage, no innerHTML, no eval and no URL but the one above. The limits repeat those of
# ``livedrill.redactioncheck``. The words of every string constant of this module join the vocabulary that the
# site allows (``generator``), so the example text is joined from fragments, and its drive letter is a character code: no private-looking word or letter is added.
REDACTION_SCRIPT = r'''(function(){
"use strict";
var doc=document,ENDPOINT="api/privacy/check",MAX_BYTES=16384,MAX_LINES=256,MAX_LINE_BYTES=2048,WAIT_MS=8000;
var EXAMPLE=["Ask Gra","ce Hop","per (gra","ce@exam","ple.com) about notes in ",String.fromCharCode(67),":/fixt","ure/private/work/notes.txt.\n",
"The run used 12 cred","its.\n","pass","word: not-a-real-sec","ret\n","See README.md for the rest.\n"].join("");
function $(id){return doc.getElementById(id)}
function make(tag,cls,txt){var node=doc.createElement(tag);if(cls){node.className=cls}if(txt!==undefined){node.textContent=txt}return node}
function clear(node){while(node.firstChild){node.removeChild(node.firstChild)}}
function breaks(str){return str.split(/\r\n|\r|\n/)}
function bytes(str){return typeof TextEncoder==="function"?new TextEncoder().encode(str).length:str.length}
function points(str){return Array.from(str).length}
function unit(str,cp){var i=0,count=0,code;while(count<cp&&i<str.length){code=str.charCodeAt(i);i+=(code>=55296&&code<=56319&&i+1<str.length)?2:1;count++}return i}
doc.documentElement.classList.add("rr-js");
var ed=$("rr-rc-edit"),pick=$("rr-rc-profile"),runb=$("rr-rc-run"),clearb=$("rr-rc-clear"),state=$("rr-rc-state"),size=$("rr-rc-size"),
res=$("rr-rc-result"),verdict=$("rr-rc-verdict"),out=$("rr-rc-out"),list=$("rr-rc-list"),finds=$("rr-rc-finds"),note=$("rr-rc-note"),
sent="",sentProfile="",answer=null,buttons=[],seq=0,busy=false,ctl=null;
var MESSAGE={400:"The text could not be sent as valid text.",413:"The text is too large.",
422:"The text or its result is over a limit of this page.",429:"Too many requests. Wait a moment and try again.",
502:"The checker gave an invalid reply.",503:"The checker is busy. Try again in a moment.",504:"The check did not finish in time."};
var KIND={path:["Replacement","A path was replaced"],email:["Replacement","An address was replaced"],
credits:["Replacement","A figure was replaced"],redacted:["Replacement","A word was replaced"],
word:["Replacement","A word was replaced"],name:["Replacement","A name was replaced"],
line:["Withheld","A whole line was withheld"],block:["Withheld","A block of lines was withheld"],
tail:["Withheld","The rest of the text was withheld"],truncation:["Shortened","The claim was cut to its limit"],
refusal:["Refused","The verifier refused the whole output"]};
function say(msg,bad){state.textContent=msg;state.classList.toggle("rr-over",!!bad)}
function measure(){
var lines=breaks(ed.value).length,total=bytes(ed.value);
size.textContent=lines+" of "+MAX_LINES+" lines, "+total+" of "+MAX_BYTES+" bytes";
size.classList.toggle("rr-over",lines>MAX_LINES||total>MAX_BYTES);
note.hidden=!answer||(ed.value===sent&&pick.value===sentProfile);
}
function tooBig(text){
var all=text.split("\n"),i;
if(bytes(text)>MAX_BYTES){return "The text is over 16 KiB."}
if(breaks(text).length>MAX_LINES){return "The text is over 256 lines."}
for(i=0;i<all.length;i++){if(bytes(all[i])>MAX_LINE_BYTES){return "Line "+(i+1)+" is over 2,048 bytes."}}
return ""}
function showOutput(from,to){
clear(out);
var shown=answer.output;
if(shown===null){out.appendChild(doc.createTextNode("No text is published. The output is withheld."));return}
if(from===null){out.appendChild(doc.createTextNode(shown));return}
var lo=unit(shown,from),hi=unit(shown,to);
out.appendChild(doc.createTextNode(shown.slice(0,lo)));
out.appendChild(make("mark","",shown.slice(lo,hi)));
out.appendChild(doc.createTextNode(shown.slice(hi)))}
function choose(button,change){
var i,lo,hi;
for(i=0;i<buttons.length;i++){buttons[i].setAttribute("aria-pressed",buttons[i]===button?"true":"false")}
if(ed.value===sent){
lo=unit(sent,change.source_range[0]);hi=unit(sent,change.source_range[1]);
ed.focus();ed.setSelectionRange(lo,hi)}
if(change.output_range){showOutput(change.output_range[0],change.output_range[1])}else{showOutput(null,null)}
}
function pair(range,max){
return Array.isArray(range)&&range.length===2&&typeof range[0]==="number"&&typeof range[1]==="number"&&range[0]>=0&&range[0]<=range[1]&&range[1]<=max&&range[0]%1===0&&range[1]%1===0}
function fits(data,text){
var i,chg,inLen=points(text),outLen=data.output===null?0:points(data.output);
if(typeof data.publishable!=="boolean"||(data.output===null)===data.publishable){return false}
if(!Array.isArray(data.changes)||!Array.isArray(data.findings)){return false}
for(i=0;i<data.changes.length;i++){
chg=data.changes[i];
if(!chg||!KIND.hasOwnProperty(chg.kind)||!pair(chg.source_range,inLen)){return false}
if(chg.output_range!==null&&!pair(chg.output_range,outLen)){return false}}
return true}
function draw(data){
clear(list);clear(finds);buttons=[];answer=data;
var i,li,btn,chg,kind,range;
verdict.textContent=data.publishable?"Publishable. This text passed the check.":"Withheld. The verifier refused the output.";
verdict.className=data.publishable?"rr-stamp rr-stamp-good":"rr-stamp rr-stamp-bad";
showOutput(null,null);
if(!data.changes.length){list.appendChild(make("li","rr-muted","The text passed unchanged. No rule changed it."))}
for(i=0;i<data.changes.length;i++){
chg=data.changes[i];kind=KIND[chg.kind];range=chg.source_range;
li=make("li","");
btn=make("button","rr-btn-sm",kind[0]+" \u00b7 "+kind[1]+" \u00b7 characters "+(range[0]+1)+" to "+range[1]);
btn.type="button";btn.setAttribute("aria-pressed","false");
(function(button,change){button.addEventListener("click",function(){choose(button,change)})})(btn,chg);
buttons.push(btn);li.appendChild(btn);list.appendChild(li)}
for(i=0;i<data.findings.length;i++){finds.appendChild(make("li","",String(data.findings[i])))}
if(!data.findings.length){finds.appendChild(make("li","rr-muted","The verifier found nothing to report."))}
$("rr-rc-version").textContent=String(data.profile_version);
res.hidden=false;measure();
}
function failed(msg){res.hidden=true;answer=null;say(msg,true);measure()}
function run(){
if(busy){return}
var text=ed.value,profile=pick.value,big=tooBig(text),mine,timer,over=false;
if(big){failed(big);return}
if(typeof fetch!=="function"){failed("This browser cannot send the request.");return}
busy=true;runb.disabled=true;mine=++seq;say("Checking...",false);
ctl=typeof AbortController==="function"?new AbortController():null;
timer=setTimeout(function(){over=true;if(ctl){ctl.abort()}},WAIT_MS);
fetch(ENDPOINT,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({profile:profile,text:text}),
credentials:"omit",cache:"no-store",signal:ctl?ctl.signal:undefined}).then(function(resp){
return resp.json().then(function(parsed){return {status:resp.status,data:parsed}},function(){return {status:resp.status,data:null}})})
.then(function(reply){
if(mine!==seq){return}
if(reply.status===200&&reply.data&&reply.data.ok===true&&fits(reply.data,text)){
sent=text;sentProfile=profile;
draw(reply.data);say(reply.data.publishable?"Checked. The text can be published.":"Checked. The output is withheld.",false)}
else{failed(MESSAGE.hasOwnProperty(reply.status)?MESSAGE[reply.status]:"The check could not be made.")}})
.catch(function(){if(mine===seq){failed(over?"The request took too long.":"The request failed.")}})
.then(function(){clearTimeout(timer);if(mine===seq){busy=false;runb.disabled=false}});
}
function wipe(){
seq++;busy=false;runb.disabled=false;if(ctl){ctl.abort()}
ed.value="";sent="";sentProfile="";answer=null;buttons=[];
clear(out);clear(list);clear(finds);res.hidden=true;say("",false);measure();ed.focus()}
ed.addEventListener("input",measure);
pick.addEventListener("change",measure);
ed.addEventListener("keydown",function(evt){if((evt.ctrlKey||evt.metaKey)&&evt.key==="Enter"){evt.preventDefault();run()}});
runb.addEventListener("click",run);
clearb.addEventListener("click",wipe);
if(ed.value===""){ed.value=EXAMPLE}
measure();
})();
'''


def _redaction_body(next_page: tuple[str, str] | None) -> str:
    options = "".join('<option value="' + value + '">' + h(label) + "</option>" for value, label in REDACTION_PROFILES)
    return "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Live") + DOT + h("Redaction check") + "</p>",
        "<h1>" + h("Redaction check") + "</h1>",
        '<p class="rr-sub">' + h(REDACTION_INTRO) + "</p>",
        '<p class="rr-note-plain"><strong>' + h(REDACTION_CLAIM) + "</strong></p>",
        "</header>",
        '<section class="rr-section" aria-labelledby="rc-edit-h">',
        '<h2 id="rc-edit-h">' + h("Your text") + "</h2>",
        '<p><label for="rr-rc-profile">' + h("Publishing profile") + '</label> <select id="rr-rc-profile" class="rr-select">'
        + options + "</select></p>",
        '<p class="rr-code-head"><span>' + h("text.txt") + '</span><span id="rr-rc-size" class="rr-size" aria-live="off"></span></p>',
        '<textarea id="rr-rc-edit" class="rr-edit" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" '
        'aria-label="' + h("The text to check, editable") + '" aria-describedby="rr-rc-help" rows="10"></textarea>',
        '<p id="rr-rc-help" class="rr-muted">' + h(REDACTION_HELP) + " " + h(REDACTION_LIMITS) + "</p>",
        '<p class="rr-ed-actions"><button type="button" id="rr-rc-run" class="rr-btn rr-btn-ship">' + h("Check text") + "</button> "
        '<button type="button" id="rr-rc-clear" class="rr-btn-sm">' + h("Clear") + "</button> "
        '<span id="rr-rc-state" class="rr-state" role="status"></span></p>',
        '<p class="rr-note-plain">' + h(REDACTION_NOJS_1) + ' <a href="' + link("", HOW_NAME, "privacy") + '">' + h(REDACTION_NOJS_2) + "</a>.</p>",
        "</section>",
        '<section id="rr-rc-result" class="rr-section" aria-labelledby="rc-result-h" tabindex="-1" hidden>',
        '<h2 id="rc-result-h">' + h("The result") + "</h2>",
        '<p><span id="rr-rc-verdict" class="rr-stamp"></span> ' + h("Profile") + ' <code id="rr-rc-version"></code></p>',
        '<p id="rr-rc-note" class="rr-note" hidden>' + h("The text or the profile changed after the check. The result shows the text that was sent.") + "</p>",
        "<h3>" + h("Published text") + "</h3>",
        '<pre id="rr-rc-out" class="rr-diffprev" aria-label="' + h("The text that would be published") + '"></pre>',
        "<h3>" + h("Changes") + "</h3>",
        '<ul id="rr-rc-list" class="rr-lines"></ul>',
        "<h3>" + h("Verifier findings") + "</h3>",
        '<ul id="rr-rc-finds" class="rr-lines"></ul>',
        "</section>",
        next_link(*next_page) if next_page else "",
    ])


def build_redaction(next_page: tuple[str, str] | None = None) -> Page:
    """The live page ``redaction.html``. It needs no record: the engines answer every request.

    The integration pass registers the page name for the inline script, adds its hash to the page's policy
    and wires the route ``POST /api/privacy/check`` to ``livedrill.redactioncheck.handle``."""
    return Page(name=REDACTION_NAME, title=h("Redaction check"), body=_redaction_body(next_page),
                script=REDACTION_SCRIPT, connect_self=True)


def build(exhibit: Exhibit, trail: Trail, infos: Sequence[SourceInfo], hashes: Mapping[str, str],
          repo_url: str | None, ledger: NumberLedger, *, title: str, paths: Mapping[str, str], spot_ref: str,
          guard_commits: Sequence[str] = (), redaction: bool = False) -> Page:
    """The Page ``how.html``. ``hashes`` holds every file of the Site but ``how.html`` and the manifest.

    ``redaction`` adds the link to ``redaction.html`` to the privacy section; it is off until that page is built."""
    command, placeholders = _command(infos, ledger, title=title, repo_url=repo_url, paths=paths, spot_ref=spot_ref)
    seed = ledger.count(SEED, "seed of the rounds")
    rules = [(stamp(word), h(text)) for word, text in METHOD_RULES]
    rules.append(('<span class="rr-stamp">' + h("Seed") + " " + seed + "</span>",
                  h(SEED_NOTE) + " " + h("The seed is") + " " + ledger.count(SEED, "seed of the rounds, method") + "."))
    out = [
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + h("Dossier") + DOT + h("Reproduce") + "</p>",
        "<h1>" + h("How it's made") + "</h1>",
        '<p class="rr-sub">' + h(INTRO) + "</p>",
        _jump(),
        "</header>",
        '<section class="rr-section" id="rebuild" aria-labelledby="rebuild-h">',
        '<h2 id="rebuild-h">' + h("Rebuild it") + "</h2>",
        "<p>" + h(howpage.TEMPLATE_NOTE if placeholders else howpage.EXACT_NOTE) + "</p>",
        _cmd(command, COMMAND_LABEL),
        "<p>" + h(howpage.CHECK_NOTE) + "</p>",
        _cmd(command + " --check", CHECK_LABEL),
    ]
    if placeholders:
        out.append("<h3>" + h(howpage.PLACEHOLDERS_HEADING) + '</h3><dl class="rr-defs">')
        out.extend("<div><dt><code>" + h(mark) + "</code></dt><dd>" + h(note) + "</dd></div>" for mark, note in placeholders)
        out.append("</dl>")
    out.append("<p>" + h(GUARD_NOTE) + "</p>")
    out.append("</section>")
    out.append(_codespaces())
    out.append('<section class="rr-section" aria-labelledby="method-h"><h2 class="rr-sr" id="method-h">' + h("Method") + "</h2>"
               + method_box(h("How every verdict on this site is graded"), rules, fragment="method") + "</section>")
    out.append(_trail(trail, ledger))
    out.append(_proofs(trail, repo_url))
    out.append(_pins(exhibit, trail, guard_commits))
    out.append(_records(exhibit, infos))
    out.extend([
        '<section class="rr-section" id="privacy" aria-labelledby="privacy-h">',
        '<h2 id="privacy-h">' + h("Privacy") + "</h2>",
        "<p>" + h(howpage.PRIVACY) + "</p>",
        '<p class="rr-note">' + h(NO_LEDGER_NOTE) + "</p>",
        *(['<p class="rr-muted">' + h(REDACTION_LINK_1) + ' <a href="' + link("", REDACTION_NAME) + '">' + h(REDACTION_LINK_2)
           + "</a> " + h(REDACTION_LINK_3) + "</p>"] if redaction else []),
        "</section>",
        '<section class="rr-section" id="checksums" aria-labelledby="files-h">',
        '<h2 id="files-h">' + h("The files of this site") + "</h2>",
        "<p>" + h(howpage.HASH_NOTE) + "</p>",
        _files(hashes),
        "</section>",
    ])
    return Page(name=HOW_NAME, title=h("How it's made"), body="\n".join(out))
