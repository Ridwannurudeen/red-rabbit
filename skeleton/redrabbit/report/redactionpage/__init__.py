"""The live redaction page ``redaction.html`` and its link on the how page.

This package sits below ``report`` and not in it on purpose: the site's allowed vocabulary
(``generator``) reads every string constant of the modules that sit directly in ``report``, and the words
of this page and its script must not widen it. The words of its link on the how page are all words that the site already allows, because that page is scanned with the site. ``howpage2`` imports the names below.
"""

from __future__ import annotations

from redrabbit.maphtml import esc
from redrabbit.report.shell import HOW_NAME, Page, link
from redrabbit.report.ui import DOT, next_link

REDACTION_NAME = "redaction.html"
# The three parts of the link on the how page use only words that the site already allows, because that page is
# scanned with the rest of the site.
REDACTION_LINK_1 = "Try the privacy check on text of your own:"
REDACTION_LINK_2 = "Live privacy check"
REDACTION_LINK_3 = "shows what this site would keep of it, and what each rule changes."
REDACTION_INTRO = (
    "Type text, choose a privacy profile and press Check text. The page shows the text that would be published, "
    "each change with the kind of rule that made it, and the result of an independent check."
)
REDACTION_CLAIM = "The check uses a public profile with made-up names and values. It says nothing about any private text."
REDACTION_HELP = (
    "Ctrl+Enter or Cmd+Enter checks. The text is sent only when you press Check text. Nothing is stored. "
    "Clear removes the text, the result and the highlights from this page."
)
REDACTION_LIMITS = "At most 16384 bytes, 256 lines and 2048 bytes on a line."
REDACTION_NOJS_1 = "The live check needs JavaScript. Without it you can still read the"
REDACTION_NOJS_2 = "privacy rules of this site"
REDACTION_PROFILES = (
    ("site-report", "Site report"),
    ("shift-text", "Shift text"),
    ("shift-claim", "Shift claim"),
)

# The one inline script of the live redaction page. It posts the profile and the text to the relative
# ``api/privacy/check`` and draws the answer with textContent only. Ranges come from the service as code points of
# the text that was sent; the page converts them to UTF-16 indices of that captured text, never of the editor,
# which the visitor may have edited since, and a response that is not for the latest request is dropped. It
# holds no storage, no innerHTML, no eval and no URL but the one above. The limits repeat those of
# ``livedrill.redactioncheck``. This package is outside the modules whose strings form the site's vocabulary
# (``generator``), so none of these words is allowed by the redactor; the example text is still joined from fragments.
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
var ed=$("rr-check-edit"),pick=$("rr-check-profile"),runb=$("rr-check-run"),clearb=$("rr-check-clear"),state=$("rr-check-state"),size=$("rr-check-size"),
res=$("rr-check-result"),verdict=$("rr-check-verdict"),out=$("rr-check-out"),list=$("rr-check-list"),finds=$("rr-check-finds"),note=$("rr-check-note"),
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
var all=breaks(text),i;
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
if(!data.changes.length){list.appendChild(make("li","rr-muted",data.output===sent?"The text passed unchanged. No rule changed it.":"The text was changed, but no rule is listed for it."))}
for(i=0;i<data.changes.length;i++){
chg=data.changes[i];kind=KIND[chg.kind];range=chg.source_range;
li=make("li","");
btn=make("button","rr-btn-sm",kind[0]+" \u00b7 "+kind[1]+" \u00b7 characters "+(range[0]+1)+" to "+range[1]);
btn.type="button";btn.setAttribute("aria-pressed","false");
(function(button,change){button.addEventListener("click",function(){choose(button,change)})})(btn,chg);
buttons.push(btn);li.appendChild(btn);list.appendChild(li)}
for(i=0;i<data.findings.length;i++){finds.appendChild(make("li","",String(data.findings[i])))}
if(!data.findings.length){finds.appendChild(make("li","rr-muted","The verifier found nothing to report."))}
$("rr-check-version").textContent=String(data.profile_version);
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
    options = "".join('<option value="' + value + '">' + esc(label) + "</option>\n" for value, label in REDACTION_PROFILES)
    return "\n".join([
        '<header class="rr-dossier-head">',
        '<p class="rr-eyebrow">' + esc("Live") + DOT + esc("Privacy check") + "</p>",
        "<h1>" + esc("Privacy check") + "</h1>",
        '<p class="rr-sub">' + esc(REDACTION_INTRO) + "</p>",
        '<p class="rr-note-plain"><strong>' + esc(REDACTION_CLAIM) + "</strong></p>",
        "</header>",
        '<section class="rr-section" aria-labelledby="check-edit-h">',
        '<h2 id="check-edit-h">' + esc("Your text") + "</h2>",
        '<p><label for="rr-check-profile">' + esc("Privacy profile") + '</label> <select id="rr-check-profile" class="rr-select">'
        + options + "</select></p>",
        '<p class="rr-code-head"><span>' + esc("text.txt") + '</span><span id="rr-check-size" class="rr-size" aria-live="off"></span></p>',
        '<textarea id="rr-check-edit" class="rr-edit" spellcheck="false" wrap="off" autocomplete="off" autocapitalize="off" '
        'aria-label="' + esc("The text to check, editable") + '" aria-describedby="rr-check-help" rows="10"></textarea>',
        '<p id="rr-check-help" class="rr-muted">' + esc(REDACTION_HELP) + " " + esc(REDACTION_LIMITS) + "</p>",
        '<p class="rr-ed-actions"><button type="button" id="rr-check-run" class="rr-btn rr-btn-ship">' + esc("Check text") + "</button> "
        '<button type="button" id="rr-check-clear" class="rr-btn-sm">' + esc("Clear") + "</button> "
        '<span id="rr-check-state" class="rr-state" role="status"></span></p>',
        '<p class="rr-note-plain">' + esc(REDACTION_NOJS_1) + ' <a href="' + link("", HOW_NAME, "privacy") + '">' + esc(REDACTION_NOJS_2) + "</a>.</p>",
        "</section>",
        '<section id="rr-check-result" class="rr-section" aria-labelledby="check-result-h" tabindex="-1" hidden>',
        '<h2 id="check-result-h">' + esc("The result") + "</h2>",
        '<p><span id="rr-check-verdict" class="rr-stamp"></span> ' + esc("Profile") + ' <code id="rr-check-version"></code></p>',
        '<p id="rr-check-note" class="rr-note" hidden>' + esc("The text or the profile changed after the check. The result shows the text that was sent.") + "</p>",
        "<h3>" + esc("Published text") + "</h3>",
        '<pre id="rr-check-out" class="rr-diffprev" aria-label="' + esc("The text that would be published") + '"></pre>',
        "<h3>" + esc("Changes") + "</h3>",
        '<ul id="rr-check-list" class="rr-lines"></ul>',
        "<h3>" + esc("Check results") + "</h3>",
        '<ul id="rr-check-finds" class="rr-lines"></ul>',
        "</section>",
        next_link(*next_page) if next_page else "",
    ])


def build_redaction(next_page: tuple[str, str] | None = None) -> Page:
    """The live page ``redaction.html``. It needs no record: the engines answer every request.

    The integration pass registers the page name for the inline script, adds its hash to the page's policy
    and wires the route ``POST /api/privacy/check`` to ``livedrill.redactioncheck.handle``."""
    return Page(name=REDACTION_NAME, title=esc("Privacy check"), body=_redaction_body(next_page),
                script=REDACTION_SCRIPT, connect_self=True)


def link_paragraph() -> str:
    """The paragraph that the how page adds to its privacy section when the page is built."""
    return ('<p class="rr-muted">' + esc(REDACTION_LINK_1) + ' <a href="' + link("", REDACTION_NAME) + '">' + esc(REDACTION_LINK_2)
            + "</a> " + esc(REDACTION_LINK_3) + "</p>")
