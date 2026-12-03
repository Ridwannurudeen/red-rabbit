"""The one inline script of the Play page (Requirement 23.8 and 24.6).

It reads every count from the markup (the rounds, their kind, the seconds in the clock) and builds
text only with ``textContent``. It reads no storage, makes no request, uses no ``eval``,
``innerHTML``, ``document.write`` or ``location``, and holds no URL. Under
``prefers-reduced-motion`` it starts no timer and advances no round by time. Without it the page is
complete: each round holds its own answer in a ``<details>``.

Keys: S ships, B blocks, Enter goes on once a round is answered (Tab reaches every button). The
progress rail is coloured from the answers; the chosen button stays visible; a blocked clean round
shows its red false-alarm stamp, which the page holds already.
"""

from __future__ import annotations

PLAY_SCRIPT = (
    '(function(){var d=document,q=function(s){return Array.prototype.slice.call(d.querySelectorAll(s))};'
    'd.documentElement.classList.add("rr-js");'
    'var rounds=q(".rr-round"),steps=q(".rr-step"),clock=d.getElementById("rr-clock"),start=d.getElementById("rr-start"),'
    'pos=d.getElementById("rr-pos"),res=d.getElementById("rr-result"),you=d.getElementById("rr-you"),'
    'calm=d.getElementById("rr-calm"),again=d.getElementById("rr-again"),'
    'secs=Number(clock.textContent),still=window.matchMedia("(prefers-reduced-motion: reduce)").matches,'
    'i=0,left=secs,tick=null,armed=false,said=[];'
    'if(still){start.hidden=true;calm.hidden=false;clock.parentNode.parentNode.hidden=true}'
    'function stop(){if(tick){clearInterval(tick);tick=null}clock.classList.remove("rr-urgent")}'
    'function show(n){i=n;rounds.forEach(function(r,k){r.classList.toggle("rr-off",k!==n)});'
    'steps.forEach(function(s,k){s.classList.toggle("rr-step-now",k===n)});'
    'pos.textContent=n+1;left=secs;clock.textContent=left;'
    'if(armed&&!still&&!said[n]){run(n)}}'
    'function run(n){stop();left=secs;clock.textContent=left;start.disabled=true;'
    'tick=setInterval(function(){left--;clock.textContent=left;clock.classList.toggle("rr-urgent",left<4);'
    'if(left<1){stop();answer("none")}},1000)}'
    'function mark(r,text){r.querySelector(".rr-verdict").textContent=text}'
    'function answer(choice){var r=rounds[i];if(said[i]){return}said[i]=choice;stop();armed=true;'
    'r.classList.add("rr-done");r.querySelectorAll(".rr-btn-ship,.rr-btn-block").forEach(function(b){b.disabled=true});'
    'var bug=r.classList.contains("rr-bug"),right=bug?choice==="block":choice!=="block";'
    'r.classList.add(right?"rr-right":"rr-wrong");if(steps[i]){steps[i].classList.add(right?"rr-step-ok":"rr-step-miss")}'
    'var picked=r.querySelector(choice==="block"?".rr-btn-block":choice==="ship"?".rr-btn-ship":null);'
    'if(picked){picked.classList.add("rr-picked")}'
    'r.querySelector(choice==="block"?".rr-y-b":".rr-y-s").hidden=false;'
    'mark(r,choice==="none"?"No call in time, so it shipped.":bug?(choice==="block"?"Good call: you blocked a planted bug.":'
    '"Missed: you shipped a planted bug."):(choice==="ship"?"Good call: this change is clean.":'
    '"False alarm: this change is clean."));'
    'var go=r.querySelector(".rr-next");if(go){go.focus()}'
    'if(choice==="none"&&!still){var k=i;setTimeout(function(){if(i===k&&said[k]){next()}},1000)}}'
    'function next(){stop();if(i+1<rounds.length){show(i+1);var s=rounds[i].querySelector(".rr-btn-ship");'
    'if(s){s.focus()}}else{finish()}}'
    'function finish(){stop();var bugs=q(".rr-bug").length,clean=q(".rr-clean").length,hit=0,fa=0;'
    'rounds.forEach(function(r,k){var b=r.classList.contains("rr-bug");'
    'if(b&&said[k]==="block"){hit++}if(!b&&said[k]==="block"){fa++}});'
    'steps.forEach(function(s){s.classList.remove("rr-step-now")});'
    'you.textContent="Gate: you, "+hit+"/"+bugs+" caught, "+fa+"/"+clean+" false alarm";'
    'res.hidden=false;res.focus();res.scrollIntoView({block:"nearest",behavior:still?"auto":"smooth"})}'
    'function reset(){stop();said=[];armed=false;start.disabled=false;res.hidden=true;'
    'steps.forEach(function(s){s.classList.remove("rr-step-ok","rr-step-miss","rr-step-now")});'
    'rounds.forEach(function(r){r.classList.remove("rr-done","rr-right","rr-wrong");'
    'r.querySelectorAll(".rr-y-s,.rr-y-b").forEach(function(y){y.hidden=true});'
    'r.querySelectorAll(".rr-btn-ship,.rr-btn-block").forEach(function(b){b.disabled=false;b.classList.remove("rr-picked")})});show(0)}'
    'rounds.forEach(function(r,k){'
    'var s=r.querySelector(".rr-btn-ship"),b=r.querySelector(".rr-btn-block"),n=r.querySelector(".rr-next");'
    's.addEventListener("click",function(){answer("ship")});b.addEventListener("click",function(){answer("block")});'
    'n.addEventListener("click",next)});'
    'start.addEventListener("click",function(){armed=true;if(!said[i]){run(i)}});'
    'again.addEventListener("click",function(){reset();rounds[0].querySelector(".rr-btn-ship").focus()});'
    'd.addEventListener("keydown",function(e){if(e.ctrlKey||e.altKey||e.metaKey||!res.hidden){return}'
    'var t=d.activeElement&&d.activeElement.tagName,key=e.key;'
    'if(t==="SELECT"||t==="INPUT"||t==="TEXTAREA"){return}'
    'if(key==="s"||key==="S"){e.preventDefault();answer("ship")}'
    'else if(key==="b"||key==="B"){e.preventDefault();answer("block")}'
    'else if(key==="Enter"&&said[i]&&t!=="BUTTON"&&t!=="A"&&t!=="SUMMARY"){e.preventDefault();next()}});'
    'show(0)})();'
)
