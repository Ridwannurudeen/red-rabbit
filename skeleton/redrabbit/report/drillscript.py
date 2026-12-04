"""The one inline script of the live drill page (``drill.html``).

It holds no URL except the relative ``api/drill``, and no ``eval``, ``innerHTML``, storage or
``document.write``. The diff that ran is built here from the pinned function and the exact text that was
sent, so the service never returns any part of a submission. Every string that came from the service is written with ``textContent``, and a
class name is chosen from a fixed table, never from the answer. The two limits below are the
service's (``apps/livedrill/livedrill/config.py``); a test compares them. Without the script the page
is complete: it says that the live drill needs JavaScript and shows the recorded results.

Keys: Ctrl+Enter or Cmd+Enter in the editor runs; Escape in the editor returns to the picker; Tab is
never trapped. The edit of each promise is kept in memory while the page is open, never in storage.
"""

from __future__ import annotations

DRILL_SCRIPT = r'''(function(){
"use strict";
var d=document,ENDPOINT="api/drill",MAX_LINES=200,MAX_BYTES=8192,WAIT_MS=75000;
function $(i){return d.getElementById(i)}
function all(s){return Array.prototype.slice.call(d.querySelectorAll(s))}
function make(tag,cls,txt){var e=d.createElement(tag);if(cls){e.className=cls}if(txt!==undefined){e.textContent=txt}return e}
d.documentElement.classList.add("rr-js");
var pick=$("rr-pick"),ed=$("rr-edit"),gut=$("rr-gutter"),prev=$("rr-diffprev"),runb=$("rr-run"),loadb=$("rr-load"),
resetb=$("rr-reset"),state=$("rr-state"),res=$("rr-result"),body=$("rr-result-body"),editing=$("rr-editing"),size=$("rr-size"),
still=window.matchMedia("(prefers-reduced-motion: reduce)").matches,
drafts={},current=pick.value,busy=false,started=false;
var CLS={CAUGHT:"rr-stamp rr-stamp-good",ESCAPED:"rr-stamp rr-stamp-bad",DID_NOT_RUN:"rr-stamp rr-stamp-wait"};
var GLYPH={CAUGHT:"\u2713 ",ESCAPED:"! ",DID_NOT_RUN:"? "};
function text(id){var t=$(id);return t?t.value.split("{BKSL}").join("\\"):""}
function lines(s){return s.replace(/\r\n?/g,"\n").split("\n")}
function trimmed(s){return s.replace(/\r\n?/g,"\n").replace(/\n+$/,"")}
function same(a,b){return trimmed(a)===trimmed(b)}
function stamp(word){var s=String(word);if(!CLS.hasOwnProperty(s)){s="DID_NOT_RUN"}return make("span",CLS[s],GLYPH[s]+s.replace(/_/g," "))}
function secs(n){return typeof n==="number"&&isFinite(n)?n.toFixed(1)+" s":""}
function bytes(s){return typeof TextEncoder==="function"?new TextEncoder().encode(s).length:s.length}

function numbers(){
var n=lines(ed.value).length,out=[],i,b=bytes(ed.value);
for(i=1;i<=n;i++){out.push(i)}
gut.textContent=out.join("\n");
size.textContent=n+" of "+MAX_LINES+" lines, "+b+" of "+MAX_BYTES+" bytes";
size.classList.toggle("rr-over",n>MAX_LINES||b>MAX_BYTES);
}
function diff(a,b){
var n=a.length,m=b.length,t=[],i,col,out=[];
for(i=0;i<=n;i++){t.push(new Array(m+1).fill(0))}
for(i=n-1;i>=0;i--){for(col=m-1;col>=0;col--){t[i][col]=a[i]===b[col]?t[i+1][col+1]+1:Math.max(t[i+1][col],t[i][col+1])}}
i=0;col=0;
while(i<n&&col<m){
if(a[i]===b[col]){out.push([" ",a[i]]);i++;col++}
else if(t[i+1][col]>=t[i][col+1]){out.push(["-",a[i]]);i++}
else{out.push(["+",b[col]]);col++}}
while(i<n){out.push(["-",a[i]]);i++}
while(col<m){out.push(["+",b[col]]);col++}
return out}
function row(tag,txt){var r=make("span","rr-dg "+(tag==="+"?"rr-dg-add":tag==="-"?"rr-dg-del":"rr-dg-ctx"));
r.appendChild(make("span","rr-dg-tag",tag));r.appendChild(make("span","rr-dg-txt",txt));return r}
function preview(){
var a=lines(text("rr-src-"+current)).filter(function(x,k,arr){return k<arr.length-1||x!==""}),
b=lines(ed.value).filter(function(x,k,arr){return k<arr.length-1||x!==""});
prev.textContent="";
if(a.length>400||b.length>400){prev.appendChild(make("span","rr-dg-note","The preview is limited to 400 lines."));return}
var ops=diff(a,b),changed=ops.some(function(o){return o[0]!==" "});
if(!changed){prev.appendChild(make("span","rr-dg-note","No change yet. This is the pinned function."));return}
var keep=ops.map(function(o,k){var near=false,x;for(x=Math.max(0,k-2);x<=Math.min(ops.length-1,k+2);x++){if(ops[x][0]!==" "){near=true}}return near}),
skipped=0;
ops.forEach(function(o,k){
if(keep[k]){if(skipped){prev.appendChild(make("span","rr-dg-note","\u2026 "+skipped+" unchanged lines"));skipped=0}prev.appendChild(row(o[0],o[1]))}
else{skipped++}});
if(skipped){prev.appendChild(make("span","rr-dg-note","\u2026 "+skipped+" unchanged lines"))}
}
function refresh(){numbers();preview()}

function choose(p){
if(started){drafts[current]=ed.value}
current=p;
all(".rr-pt").forEach(function(e){e.hidden=e.id!=="rr-pt-"+p});
all(".rr-rec-row").forEach(function(r){r.classList.toggle("rr-sel",r.id==="rr-rec-"+p)});
var f=$("rr-fnname-"+p);editing.textContent=f?f.textContent:"";
ed.value=drafts.hasOwnProperty(p)?drafts[p]:text("rr-src-"+p);
res.hidden=true;state.textContent="";
started=true;
refresh()}

function note(msg){body.textContent="";res.hidden=false;body.appendChild(make("p","rr-gate-reason",msg));state.textContent=""}
function unreachable(){note("The live service is not reachable from here. Your edit is still in the editor. The recorded results below and the Codespaces steps work without it.")}

function recorded(p){var r=$("rr-rec-"+p);return r?r.querySelectorAll(".rr-stamp"):[]}

function gateCard(g,k,builtin,p){
var card=make("div","rr-gate-card"),top=make("p","rr-gate-top"),stamps=recorded(p);
card.appendChild(make("h4","rr-gate-name",String(g.name||"")));
top.appendChild(stamp(g.verdict));
var t=secs(g.seconds);if(t){top.appendChild(make("span","rr-muted"," "+t))}
card.appendChild(top);
if(g.reason){card.appendChild(make("p","rr-gate-reason",String(g.reason)))}
if(typeof g.selected==="number"&&typeof g.executed==="number"){card.appendChild(make("p","rr-muted",g.executed+" of "+g.selected+" tests ran."))}
if(Array.isArray(g.failing)&&g.failing.length){
card.appendChild(make("p","rr-gate-sub","Failing tests"));
var ul=make("ul","rr-gate-fails");
g.failing.slice(0,40).forEach(function(x){ul.appendChild(make("li","",String(x)))});
card.appendChild(ul)}
if(g.first_error){card.appendChild(make("p","rr-gate-sub","Diagnostic"));card.appendChild(make("pre","rr-pre",String(g.first_error)))}
if(builtin&&stamps[k]){var recLine=make("p","rr-gate-rec");recLine.appendChild(make("span","rr-muted","Recorded for this rabbit: "));recLine.appendChild(stamps[k].cloneNode(true));card.appendChild(recLine)}
return card}

function reviewerCard(builtin,p){
var card=make("div","rr-gate-card"),stamps=recorded(p);
card.appendChild(make("h4","rr-gate-name","Kiro reviewer"));
if(builtin&&stamps[2]){
var top=make("p","rr-gate-top");top.appendChild(stamps[2].cloneNode(true));top.appendChild(make("span","rr-muted"," Recorded, not a live run"));card.appendChild(top);
card.appendChild(make("p","rr-gate-reason","This is the committed record of the reviewer on the recorded rabbit of this promise."))}
else{
var noRun=make("p","rr-gate-top");noRun.appendChild(make("span","rr-stamp","Not run live"));card.appendChild(noRun);
card.appendChild(make("p","rr-gate-reason","Each reviewer run spends one-time Kiro credits, so it is not run on a change you wrote. Its recorded result exists only for the recorded rabbit."))}
return card}

function diffBlock(p,sent){
var pre=make("pre","rr-diffprev rr-diff-ran"),last=function(x,k,arr){return k<arr.length-1||x!==""},a=lines(text("rr-src-"+p)).filter(last),b=lines(sent).filter(last);
if(a.length>400||b.length>400){pre.appendChild(make("span","rr-dg-note","The diff is limited to 400 lines."));return pre}
var ops=diff(a,b),n=ops.length,ai=[],bi=[],ch=[],x=0,y=0,k,C=3,s,e;
for(k=0;k<n;k++){ai.push(x);bi.push(y);if(ops[k][0]!=="+"){x++}if(ops[k][0]!=="-"){y++}if(ops[k][0]!==" "){ch.push(k)}}
if(!ch.length){pre.appendChild(make("span","rr-dg-note","No change: the text that ran is the pinned function."));return pre}
pre.appendChild(make("span","rr-dg rr-dg-flat rr-dg-meta","--- the pinned function"));
pre.appendChild(make("span","rr-dg rr-dg-flat rr-dg-meta","+++ the text that ran"));
function hunk(s,e){var j,oc=0,nc=0;
for(j=s;j<=e;j++){if(ops[j][0]!=="+"){oc++}if(ops[j][0]!=="-"){nc++}}
pre.appendChild(make("span","rr-dg rr-dg-flat rr-dg-hunk","@@ -"+(ai[s]+(oc?1:0))+","+oc+" +"+(bi[s]+(nc?1:0))+","+nc+" @@"));
for(j=s;j<=e;j++){var r=row(ops[j][0],ops[j][1]);r.classList.add("rr-dg-flat");pre.appendChild(r)}}
s=Math.max(0,ch[0]-C);e=Math.min(n-1,ch[0]+C);
for(k=1;k<ch.length;k++){if(ch[k]-C<=e+1){e=Math.min(n-1,ch[k]+C)}else{hunk(s,e);s=ch[k]-C;e=Math.min(n-1,ch[k]+C)}}
hunk(s,e);
return pre}

function show(o,p,sent){
var ans=o&&o.json;
if(!ans||typeof ans!=="object"){unreachable();return}
if(ans.ok!==true){note(typeof ans.error==="string"?ans.error:"The live drill could not run this change.");return}
body.textContent="";
var builtin=same(sent,text("rr-rab-"+p)),gates=Array.isArray(ans.gates)?ans.gates:[],cards=make("div","rr-gate-grid");
body.appendChild(make("p","rr-live-label",typeof ans.label==="string"?ans.label:"Live run, not a committed record"));
var head=make("p","rr-muted","Promise "+String(ans.promise||p)+", function "+String(ans.function||"")+(typeof ans.seconds==="number"?", "+secs(ans.seconds)+" in all":"")+".");
body.appendChild(head);
if(same(sent,text("rr-src-"+p))){body.appendChild(make("p","rr-gate-reason","You sent the pinned function unchanged, so nothing is planted. Both gates should pass."))}
if(builtin){body.appendChild(make("p","rr-gate-reason","This is the recorded rabbit. Each live answer is shown next to the committed record."))}
gates.forEach(function(g,k){cards.appendChild(gateCard(g||{},k,builtin,p))});
cards.appendChild(reviewerCard(builtin,p));
body.appendChild(cards);
body.appendChild(make("h4","rr-gate-sub","The diff that ran"));
body.appendChild(diffBlock(p,sent));
res.hidden=false;state.textContent="Done.";
res.focus();
res.scrollIntoView({block:"nearest",behavior:still?"auto":"smooth"})}

function finish(){busy=false;runb.disabled=false;runb.removeAttribute("aria-busy")}
function run(){
if(busy){return}
var p=pick.value,sent=ed.value,stopper=typeof AbortController==="function"?new AbortController():null,
timer=stopper?setTimeout(function(){stopper.abort()},WAIT_MS):null;
busy=true;runb.disabled=true;runb.setAttribute("aria-busy","true");
state.textContent="Running both gates. This takes a few seconds.";
res.hidden=true;
var opts={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({promise:p,source:sent}),
cache:"no-store",credentials:"same-origin",redirect:"error"};
if(stopper){opts.signal=stopper.signal}
fetch(ENDPOINT,opts).then(function(r){return r.text().then(function(t){var ans=null;try{ans=JSON.parse(t)}catch(e){ans=null}return{json:ans}})})
.then(function(o){if(timer){clearTimeout(timer)}finish();show(o,p,sent)},
function(){if(timer){clearTimeout(timer)}finish();unreachable()})}

pick.addEventListener("change",function(){choose(pick.value)});
ed.addEventListener("input",refresh);
ed.addEventListener("scroll",function(){gut.scrollTop=ed.scrollTop});
ed.addEventListener("keydown",function(e){
if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){e.preventDefault();run()}
else if(e.key==="Escape"){e.preventDefault();pick.focus()}});
runb.addEventListener("click",run);
loadb.addEventListener("click",function(){ed.value=text("rr-rab-"+current);refresh();ed.focus()});
resetb.addEventListener("click",function(){ed.value=text("rr-src-"+current);refresh();ed.focus()});
choose(current);
})();
'''
