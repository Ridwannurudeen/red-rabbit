"""The one inline script of the cachetools drill page (``cachetools-drill.html``).

Pick a promise, click a line of its pinned function, pick a rule (and its place and argument), see
the diff, press Run, then read the gate rating. The visitor never types code: the script sends only
``{promise, line, rule, index, arg}`` or ``{promise, recorded: true}`` to the relative
``api/drill/cachetools``. The page data (the pinned lines, every legal proposal with the diff of its
default, the recorded rabbits) is read from one hidden textarea, so the diff of a default shows
without the service; a non-default argument asks the service for a preview (``preview: true``),
which runs nothing.

No ``eval``, ``innerHTML``, storage or ``document.write``; every string from the data or the service
is written with ``textContent``; a class name comes from a fixed table, never from an answer.
"""

from __future__ import annotations

CT_SCRIPT = r'''(function(){
"use strict";
var d=document,ENDPOINT="api/drill/cachetools",WAIT_MS=120000;
function $(i){return d.getElementById(i)}
function make(tag,cls,txt){var e=d.createElement(tag);if(cls){e.className=cls}if(txt!==undefined){e.textContent=txt}return e}
function clear(e){while(e.firstChild){e.removeChild(e.firstChild)}}
var raw=$("rr-ct-data");if(!raw){return}
var data;try{data=JSON.parse(raw.value.split("{BKSL}").join("\\"))}catch(e){return}
d.documentElement.classList.add("rr-js");
var pick=$("rr-ct-pick"),ruleSel=$("rr-ct-rule"),placeSel=$("rr-ct-place"),opSel=$("rr-ct-op"),num=$("rr-ct-num"),
diffBox=$("rr-ct-diff"),runb=$("rr-ct-run"),recb=$("rr-ct-rec"),state=$("rr-ct-state"),res=$("rr-ct-result"),
body=$("rr-ct-result-body"),chosen=$("rr-ct-chosen"),opRow=$("rr-ct-oprow"),numRow=$("rr-ct-numrow"),placeRow=$("rr-ct-placerow");
var RULES={change_comparison_operator:"Change a comparison operator",change_binary_operator:"Change an arithmetic or bit operator",
change_boolean_operator:"Swap and with or",change_numeric_literal:"Change a number",flip_boolean_literal:"Flip True and False",
drop_negation:"Drop a not",offset_operand:"Add or subtract a number from a value",negate_condition:"Negate a condition",
delete_raise:"Replace a raise with pass"};
var CLS={CAUGHT:"rr-stamp rr-stamp-good",ESCAPED:"rr-stamp rr-stamp-bad",DID_NOT_RUN:"rr-stamp rr-stamp-wait"};
var GLYPH={CAUGHT:"\u2713 ",ESCAPED:"! ",DID_NOT_RUN:"? "};
var RCLS={AWAKE:"rr-stamp rr-stamp-good",ASLEEP:"rr-stamp rr-stamp-bad","NOT RATED":"rr-stamp rr-stamp-wait"};
var byId={},cur=null,line=0,mode="none",busy=false,seq=0;
data.promises.forEach(function(p){byId[p.id]=p});
function key(p){return p.replace(/\./g,"-")}
function stamp(w){var s=String(w);if(!CLS.hasOwnProperty(s)){s="DID_NOT_RUN"}return make("span",CLS[s],GLYPH[s]+s.replace(/_/g," "))}
function rstamp(w){var s=String(w);if(!RCLS.hasOwnProperty(s)){s="NOT RATED"}return make("span",RCLS[s],s)}
function secs(n){return typeof n==="number"&&isFinite(n)?n.toFixed(1)+" s":""}
function here(){return cur?cur.proposals.filter(function(r){return r.line===line}):[]}
function selected(){
var rule=ruleSel.value,idx=parseInt(placeSel.value||"0",10);
return here().filter(function(r){return r.rule===rule&&r.index===idx})[0]||null}
function showDiff(text,note){
clear(diffBox);
if(note){diffBox.appendChild(make("span","rr-dg-note",note));return}
String(text).split("\n").forEach(function(t,k,arr){
if(k===arr.length-1&&t===""){return}
var tag=t.charAt(0),cls=tag==="+"&&t.indexOf("+++")!==0?"rr-dg rr-dg-add":tag==="-"&&t.indexOf("---")!==0?"rr-dg rr-dg-del":"rr-dg rr-dg-ctx";
diffBox.appendChild(make("span",cls,t))})}
function argValue(row){
if(!row){return null}
if(row.arg.kind==="operator"){return opSel.value===row.arg["default"]?null:opSel.value}
if(row.arg.kind==="int"){var v=num.value===""?NaN:Number(num.value);if(!isFinite(v)||Math.floor(v)!==v){return undefined}
return v===row.arg["default"]?null:v}
return null}
function request(row,preview){
var o={promise:cur.id,line:line,rule:row.rule};
if(row.index){o.index=row.index}
var a=argValue(row);if(a!==null&&a!==undefined){o.arg=a}
if(preview){o.preview=true}
return o}
function post(o,done,fail){
var stopper=typeof AbortController==="function"?new AbortController():null,
timer=stopper?setTimeout(function(){stopper.abort()},WAIT_MS):null,
opts={method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(o),cache:"no-store",credentials:"same-origin",redirect:"error"};
if(stopper){opts.signal=stopper.signal}
fetch(ENDPOINT,opts).then(function(r){return r.text()}).then(function(t){if(timer){clearTimeout(timer)}var a=null;try{a=JSON.parse(t)}catch(e){a=null}done(a)},
function(){if(timer){clearTimeout(timer)}fail()})}
function refreshDiff(){
var row=selected();
if(mode==="recorded"){showDiff(cur.recorded.diff);return}
if(!row){showDiff("","Click a line of the function, then pick a rule.");runb.disabled=true;return}
var a=argValue(row);
if(a===undefined){showDiff("","The number must be a whole number.");runb.disabled=true;return}
runb.disabled=busy;
if(a===null){showDiff(row.diff);return}
var mine=++seq;showDiff("","Building the diff\u2026");
post(request(row,true),function(ans){if(mine!==seq){return}
if(ans&&ans.ok===true&&typeof ans.diff==="string"){showDiff(ans.diff)}
else{showDiff("",ans&&typeof ans.error==="string"?ans.error:"The live service could not build this diff.");runb.disabled=true}},
function(){if(mine===seq){showDiff("","The preview of a non-default argument needs the live service, which is not reachable from here.")}})}
function fillArg(){
var row=selected();opRow.hidden=true;numRow.hidden=true;
if(row&&row.arg.kind==="operator"){clear(opSel);
[row.arg["default"]].concat(row.arg.options.filter(function(w){return w!==row.arg["default"]})).forEach(function(w){var o=make("option","",w);o.value=w;opSel.appendChild(o)});
opRow.hidden=false}
else if(row&&row.arg.kind==="int"){num.min=String(row.arg.min);num.max=String(row.arg.max);num.value=String(row.arg["default"]);numRow.hidden=false}
refreshDiff()}
function fillPlaces(){
var rule=ruleSel.value,rows=here().filter(function(r){return r.rule===rule});clear(placeSel);
rows.forEach(function(r,k){var o=make("option","",String(k+1)+" of "+rows.length);o.value=String(r.index);placeSel.appendChild(o)});
placeRow.hidden=rows.length<2;fillArg()}
function fillRules(){
clear(ruleSel);var seen={};
here().forEach(function(r){if(!seen[r.rule]){seen[r.rule]=true;var o=make("option","",RULES[r.rule]||r.rule);o.value=r.rule;ruleSel.appendChild(o)}});
ruleSel.disabled=!ruleSel.options.length;fillPlaces()}
function chooseLine(n){
mode="edit";line=n;
Array.prototype.forEach.call(d.querySelectorAll(".rr-ct-line"),function(b){b.setAttribute("aria-pressed",b.id==="rr-ct-l-"+key(cur.id)+"-"+n?"true":"false")});
chosen.textContent="Line "+n+" of "+cur.file;fillRules()}
function choosePromise(id){
cur=byId[id];mode="none";line=0;res.hidden=true;state.textContent="";
Array.prototype.forEach.call(d.querySelectorAll(".rr-ct-fn"),function(e){e.hidden=e.id!=="rr-ct-fn-"+key(id)});
chosen.textContent="No line chosen yet.";clear(ruleSel);clear(placeSel);ruleSel.disabled=true;opRow.hidden=true;numRow.hidden=true;placeRow.hidden=true;
refreshDiff()}
function gateCard(clean,mutant,rating,rec){
var card=make("div","rr-gate-card"),top=make("p","rr-gate-top");
card.appendChild(make("h4","rr-gate-name",String(mutant.name||"")));
top.appendChild(rstamp(rating&&rating.rating));card.appendChild(top);
if(rating&&typeof rating.why==="string"){card.appendChild(make("p","rr-gate-reason",rating.why))}
var c=make("p","rr-muted","Clean pin: ");c.appendChild(stamp(clean.verdict));c.appendChild(d.createTextNode(" "+clean.executed+" of "+clean.selected+" tests ran. "+secs(clean.seconds)));card.appendChild(c);
var m=make("p","rr-muted","Your change: ");m.appendChild(stamp(mutant.verdict));m.appendChild(d.createTextNode(" "+mutant.executed+" of "+mutant.selected+" tests ran. "+secs(mutant.seconds)));card.appendChild(m);
if(mutant.reason){card.appendChild(make("p","rr-gate-reason",String(mutant.reason)))}
if(Array.isArray(mutant.failing)&&mutant.failing.length){card.appendChild(make("p","rr-gate-sub","Failing tests ("+mutant.failing.length+")"));
var ul=make("ul","rr-gate-fails");mutant.failing.forEach(function(x){ul.appendChild(make("li","",String(x)))});card.appendChild(ul)}
if(rec){var rr=rec.matches===true?"match":rec.result==="known variation"?"known variation":"differs";
card.appendChild(make("p",rr==="match"?"rr-gate-rec":"rr-gate-reason",rr==="match"?"The failing tests match the committed record of this rabbit.":rr==="known variation"?"Known variation: the failing tests match the committed record except for one test that depends on random eviction and is known to vary between runs. This is not an exact match.":"The failing tests differ from the committed record of this rabbit."))}
return card}
function show(ans){
clear(body);res.hidden=false;
if(!ans||typeof ans!=="object"){body.appendChild(make("p","rr-gate-reason","The live service is not reachable from here. The diff above is what would run."));return}
if(ans.ok!==true){body.appendChild(make("p","rr-gate-reason",typeof ans.error==="string"?ans.error:"The live drill could not run this change."));return}
body.appendChild(make("p","rr-live-label",typeof ans.label==="string"?ans.label:"Live run, not a committed record"));
body.appendChild(make("p","rr-muted","Promise "+String(ans.promise)+", "+String(ans.function||"")+(typeof ans.seconds==="number"?", "+secs(ans.seconds)+" for four runs in fresh containers":"")+"."));
var ph=ans.phases||{},cl=Array.isArray(ph.clean)?ph.clean:[],mu=Array.isArray(ph.mutant)?ph.mutant:[],rt=Array.isArray(ans.rating)?ans.rating:[],
arms=ans.record&&Array.isArray(ans.record.arms)?ans.record.arms:[],grid=make("div","rr-gate-grid");
mu.forEach(function(g,k){grid.appendChild(gateCard(cl[k]||{},g||{},rt[k],arms[k]))});
body.appendChild(grid);
if(typeof ans.diff==="string"){body.appendChild(make("h4","rr-gate-sub","The diff that ran"));var pre=make("pre","rr-diffprev rr-diff-ran"),keep=diffBox;diffBox=pre;showDiff(ans.diff);diffBox=keep;body.appendChild(pre)}
res.focus()}
function run(){
if(busy||!cur){return}
var o;
if(mode==="recorded"){o={promise:cur.id,recorded:true}}
else{var row=selected();if(!row||argValue(row)===undefined){return}o=request(row,false)}
busy=true;runb.disabled=true;runb.setAttribute("aria-busy","true");res.hidden=true;
state.textContent="Running the clean pin and your change in both arms, each in a fresh container.";
function finish(){busy=false;runb.disabled=false;runb.removeAttribute("aria-busy");state.textContent="Done."}
post(o,function(a){finish();show(a)},function(){finish();show(null)})}
Array.prototype.forEach.call(d.querySelectorAll(".rr-ct-line"),function(b){
var m=/^rr-ct-l-(.+)-(\d+)$/.exec(b.id);if(!m){return}var n=parseInt(m[2],10),p=null;
data.promises.forEach(function(q){if(key(q.id)===m[1]){p=q}});
if(p&&p.proposals.some(function(r){return r.line===n})){b.disabled=false;b.addEventListener("click",function(){chooseLine(n)})}});
pick.addEventListener("change",function(){choosePromise(pick.value)});
ruleSel.addEventListener("change",fillPlaces);placeSel.addEventListener("change",fillArg);
opSel.addEventListener("change",refreshDiff);num.addEventListener("input",refreshDiff);
recb.addEventListener("click",function(){mode="recorded";line=0;chosen.textContent="The recorded rabbit of promise "+cur.id+".";
Array.prototype.forEach.call(d.querySelectorAll(".rr-ct-line"),function(b){b.setAttribute("aria-pressed","false")});
opRow.hidden=true;numRow.hidden=true;placeRow.hidden=true;clear(ruleSel);ruleSel.disabled=true;runb.disabled=busy;refreshDiff()});
runb.addEventListener("click",run);
d.querySelectorAll(".rr-ct-tools").forEach(function(e){e.hidden=false});
choosePromise(pick.value);
})();
'''
