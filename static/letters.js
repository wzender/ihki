/* אותיות הגרון (app/letters.py): a game for the sounds a Hebrew speaker says as others. Three steps a letter:
   רואים (a side view of the head, moving from the sound the student knows to the letter's), שומעים (minimal pairs:
   which word was it?) and אומרים (say it; the head shows the sound that was heard beside the right one, and moves from
   one to the other). Everything the student reads is in Hebrew letters. index.html gives the helpers ($, mark, api,
   store, playUrl, setTr, heOnly, pickType, startVad, listenCue, micFail, unlockPlayback). */
"use strict";

/* ---------- the head: a side view, the face on the left ----------
   A pose is a few numbers: ty the tongue tip's height, blade / pal / dor the tongue's top from the front to the soft
   palate (smaller is higher), root the tongue root's place before the back wall of the throat (the wall is at 207),
   glot 1 for a throat shut (א), voice 1 for vibrating vocal folds, trill 1 for a rolled tip, and where the sound is
   made (place) with its name (what), shown on the head. */
const HEAD_REST={ty:132,blade:122,pal:116,dor:114,root:156,glot:0,voice:0,trill:0};
const HEAD_POSES={
  a:{},
  h:{root:150,place:"glottis",what:"פתוח"},
  "ħ":{root:194,place:"pharynx",what:"צר!"},
  "ʕ":{root:194,voice:1,place:"pharynx",what:"צר + קול"},
  "ʔ":{root:158,glot:1,place:"glottis",what:"נסגר"},
  x:{dor:101,pal:113,place:"velum",what:"חיכוך בחך"},
  k:{dor:95,pal:112,place:"velum",what:"נוגע וסוגר"},
  "ɣ":{dor:101,pal:113,voice:1,place:"velum",what:"חך + קול"},
  "ʁ":{dor:104,root:172,voice:1,place:"uvula",what:"ענבל"},
  r:{ty:117,blade:118,voice:1,trill:1,place:"tip",what:"קצה רוטט"},
  s:{ty:119,blade:112,pal:111,dor:116,root:152,place:"tip",what:"ס"},
  "sˤ":{ty:119,blade:116,pal:127,dor:126,root:184,place:"heavy",what:"כבד"},
  t:{ty:116,blade:112,pal:111,dor:116,root:152,place:"tip",what:"נוגע"},
  "tˤ":{ty:116,blade:116,pal:127,dor:126,root:184,place:"heavy",what:"כבד"},
  d:{ty:116,blade:112,pal:111,dor:116,root:152,voice:1,place:"tip",what:"נוגע + קול"},
  "dˤ":{ty:116,blade:116,pal:127,dor:126,root:184,voice:1,place:"heavy",what:"כבד + קול"},
};
const headPose=sound=>({...HEAD_REST,...(HEAD_POSES[sound]||{}),sound});
const HEAD_NUM=["ty","blade","pal","dor","root","glot","voice","trill"];

/* a smooth line through points (Catmull-Rom as cubic Béziers) */
function headCurve(pts){
  let d="";
  for(let i=0;i<pts.length-1;i++){
    const p0=pts[Math.max(0,i-1)],p1=pts[i],p2=pts[i+1],p3=pts[Math.min(pts.length-1,i+2)];
    const c1=[p1[0]+(p2[0]-p0[0])/6,p1[1]+(p2[1]-p0[1])/6],c2=[p2[0]-(p3[0]-p1[0])/6,p2[1]-(p3[1]-p1[1])/6];
    d+=` C ${c1[0].toFixed(1)} ${c1[1].toFixed(1)}, ${c2[0].toFixed(1)} ${c2[1].toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}
let headIds=0;
function headSvg(p,{mini=false,label=true}={}){
  const id=`h${++headIds}`, r=p.root, top=[[86,p.ty],[108,p.blade],[136,p.pal],[164,p.dor],[r-2,128],[r+2,156],[r-4,184],[r-12,198]];
  const tongue=`M 78 150 C 72 142, 76 ${p.ty+4}, 86 ${p.ty}`+headCurve(top)+` L 168 206 C 136 200, 104 186, 80 166 Z`;
  const gx=(r+207)/2, air=p.glot?null:[[196,262],[gx+1,214],[gx,158],[Math.min(186,r+10),122],[166,Math.min(p.dor,112)-9],[136,Math.min(p.pal,116)-11],[100,Math.min(p.blade,120)-12],[64,128]];
  const blocked=p.sound==="k"||p.sound==="t"||p.sound==="d"||p.sound==="tˤ"||p.sound==="dˤ";
  const mark=({pharynx:[gx,166,13,26],velum:[170,104,15,12],uvula:[188,126,12,12],glottis:[193,240,17,10],tip:[86,120,12,11],heavy:[(r+207)/2,170,14,26]})[p.place];
  const badge=label&&mark&&p.what?(()=>{ const w=p.what.length*8+18, x=Math.min(214-w,Math.max(40,mark[0]-w/2)), y=p.place==="velum"||p.place==="tip"||p.place==="uvula"?76:p.place==="glottis"?214:196;
    return `<rect x="${x}" y="${y}" width="${w}" height="21" rx="10.5" class="hd-badge"/><text x="${x+w/2}" y="${y+15}" class="hd-badge-t">${p.what}</text>`; })():"";
  return `<svg viewBox="36 70 186 200" class="head${mini?" mini":""}${p.voice?" voiced":""}${p.trill?" trill":""}" role="img" aria-label="הפה והגרון במבט מהצד">
  <defs><linearGradient id="${id}s" x1="0" x2="1"><stop offset="0" stop-color="#f3d9c4"/><stop offset="1" stop-color="#e8c3a4"/></linearGradient>
  <marker id="${id}a" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 Z" fill="#3d8fd1"/></marker></defs>
  <path d="M120 8 C 80 8, 58 30, 54 58 L 40 92 L 56 98 L 52 114 L 58 122 L 54 132 L 58 142 L 56 152 C 54 170, 70 182, 100 184 L 130 196 L 138 268 L 240 268 L 236 160 C 252 120, 250 50, 210 22 C 190 10, 150 6, 120 8 Z" fill="url(#${id}s)" stroke="#a27a5c" stroke-width="2"/>
  <path d="M60 96 C 90 86, 140 84, 200 86 L 200 98 C 150 96, 100 98, 66 106 Z" fill="#e9b6a3" opacity=".7"/>
  <path d="M60 122 C 90 112, 140 104, 168 106 C 198 110, 206 122, 207 140 L 208 268 L 160 268 L 160 212 C 120 200, 90 180, 62 152 Z" class="hd-air"/>
  <path d="M60 118 C 90 106, 130 100, 160 101" class="hd-palate"/>
  <path d="M160 101 C 176 102, 186 110, 190 124 C 192 134, 184 138, 181 130" class="hd-velum"/>
  <path d="M207 96 C 211 140, 209 200, 210 268" class="hd-wall"/>
  <path d="M60 116 l -2 8 l 6 0 Z M60 140 l -2 -8 l 6 0 Z" fill="#fff" stroke="#999" stroke-width="1"/>
  <path d="M54 118 C 46 122, 46 128, 54 130 M54 134 C 46 138, 46 144, 56 146" class="hd-lips"/>
  <path d="M58 152 C 64 172, 96 186, 150 196" class="hd-jaw"/>
  <path d="${tongue}" class="hd-tongue"/>
  <path d="M${(r-10).toFixed(1)} 202 C ${(r-4).toFixed(1)} 192, ${(r+4).toFixed(1)} 192, ${(r+2).toFixed(1)} 208" class="hd-epi"/>
  <g class="hd-folds"><path d="M180 ${238-p.glot*2} L ${206-p.glot*10} ${236-p.glot}" /><path d="M180 ${246+p.glot*2} L ${206-p.glot*10} ${244+p.glot}" /></g>
  ${air?`<path d="M ${air[0][0]} ${air[0][1]}${headCurve(air)}" class="hd-flow${blocked?" stop":""}" marker-end="url(#${id}a)"/>`:""}
  ${mark?`<ellipse cx="${mark[0]}" cy="${mark[1]}" rx="${mark[2]}" ry="${mark[3]}" class="hd-mark"/>`:""}
  ${badge}</svg>`;
}
/* the head moving from one pose to another; resolves when it is there */
function headMorph(box,from,to,ms=1400,opts={}){
  return new Promise(done=>{
    const a=headPose(from),b=headPose(to), t0=performance.now(), ease=t=>t<.5?2*t*t:1-(-2*t+2)**2/2;
    const step=now=>{
      const t=Math.min(1,(now-t0)/ms), e=ease(t), p={...(t<1?a:b)};
      for(const k of HEAD_NUM) p[k]=a[k]+(b[k]-a[k])*e;
      if(t<1){ p.place=null; p.what=""; }
      box.innerHTML=headSvg(p,opts);
      if(t<1&&box.isConnected) setTimeout(()=>step(performance.now()),30); else done();
    };
    step(t0);
  });
}
const headStill=(box,sound,opts)=>{ box.innerHTML=headSvg(headPose(sound),opts); };

/* ---------- the game ---------- */
let LT=null, ltLetter=null, ltStep="see", ltProgress={}, ltSound=new Map(), ltQuiz=null, ltSay=null, ltRec=null, ltVad=null, ltStopTimer=null;
const ltSaved=()=>{ try{ store.set("ihki.letters",ltProgress); }catch{} };
const ltDone=key=>((ltProgress[key]||{}).said||0)>=(LT?LT.says_to_pass:3);
const ltItem=id=>LT.items[id];
const ltTr=(text,tag="span",cls="")=>{ const el=mark(cls,"",tag); setTr(el,text); return el; };

async function openLettersGame(){
  const dlg=$("lettersDlg"); if(!dlg.open) dlg.showModal();
  ltProgress=store.get("ihki.letters",{})||{};
  $("ltBody").replaceChildren(mark("sub","טוען…","p"));
  if(!LT){
    const r=await api("/api/letters").catch(()=>null);
    if(!r||!r.ok){ $("ltBody").replaceChildren(mark("sub","המשחק לא זמין כרגע. נסו שוב מאוחר יותר.","p")); return; }
    LT=await r.json();
  }
  ltLetter=ltLetter||LT.letters.find(l=>!ltDone(l.key))||LT.letters[0]; ltStep="see"; ltDraw();
}
function ltClose(){ ltStopRec(true); $("lettersDlg").close(); }

function ltDraw(){
  const beads=$("ltBeads"); beads.replaceChildren();
  for(const l of LT.letters){
    const b=mark(`lt-bead${ltDone(l.key)?" gold":""}${l===ltLetter?" on":""}`,"","button"); setTr(b,l.name); b.title=l.title;
    b.setAttribute("aria-label",`${l.title}${ltDone(l.key)?" · הושלמה":""}`); if(l===ltLetter) b.setAttribute("aria-current","true");
    b.onclick=()=>{ ltStopRec(true); ltLetter=l; ltStep="see"; ltDraw(); }; beads.append(b);
  }
  const steps=$("ltSteps"); steps.replaceChildren();
  const p=ltProgress[ltLetter.key]||{};
  [["see","רואים",p.seen],["hear","שומעים",(p.heard||0)>0],["say","אומרים",ltDone(ltLetter.key)]].forEach(([id,name,ok],i)=>{
    const s=mark(`lt-step${ltStep===id?" on":ok?" done":""}`,`${ok&&ltStep!==id?"✓":i+1} · ${name}`,"button"); s.onclick=()=>{ ltStopRec(true); ltStep=id; ltDraw(); }; steps.append(s);
  });
  ({see:ltSee,hear:ltHear,say:ltSayStep})[ltStep]();
}

/* the word's sound, kept for the visit; false when there is no voice */
async function ltPlay(id){
  let url=ltSound.get(id);
  if(url===undefined){
    try{ const r=await api(`/api/letters/audio/${encodeURIComponent(id)}`); url=r.ok?URL.createObjectURL(await r.blob()):null; }catch{ url=null; }
    ltSound.set(id,url);
  }
  if(!url){ $("ltStatus").textContent="אין כרגע קול להשמעה. נסו שוב מאוחר יותר."; return false; }
  await playUrl(url,true); return true;
}

function ltSee(){
  const l=ltLetter, body=$("ltBody"); body.replaceChildren(); $("ltStatus").textContent="";
  const card=mark("lt-card","","div"), h=mark("","","h3"); h.append(ltTr(l.name,"span","lt-name")," ",l.title.replace(/^\S+\s*/,""));
  const like=mark("sub","כמו ב: ","p"); l.like.forEach((id,i)=>{ if(i) like.append(", "); like.append(ltTr(ltItem(id).tr,"b")); });
  let other=l.instead[0];
  const pick=mark("lt-chips","","div");
  if(l.instead.length>1){ pick.append(mark("","לעומת:","span")); for(const s of l.instead){ const c=mark(`lt-chip${s===other?" on":""}`,"","button"); setTr(c,ltSoundName(s)); c.onclick=()=>{ other=s; pick.querySelectorAll(".lt-chip").forEach(x=>x.classList.toggle("on",x===c)); still(); }; pick.append(c); } }
  const pair=mark("lt-pair","","div"), was=mark("lt-fig","","figure"), want=mark("lt-fig want","","figure"), wasBox=mark("","","div"), wantBox=mark("","","div");
  const wasCap=mark("","","figcaption"), wantCap=mark("","","figcaption");
  was.append(wasBox,wasCap); want.append(wantBox,wantCap); pair.append(want,was);
  const still=()=>{ headStill(wasBox,other); headStill(wantBox,l.key); wasCap.replaceChildren(ltTr(ltSoundName(other),"b"),"מה שאתם רגילים"); wantCap.replaceChildren(ltTr(l.name,"b"),"מה שצריך"); };
  still();
  const how=mark("lt-how","","ol"); l.how.forEach(line=>how.append(mark("",line,"li")));
  card.append(h,like,pick,pair,how); body.append(card);
  const row=mark("lt-row","","div"), show=mark("btn","▶ הראו את התנועה","button"), say=mark("btn","🔊 השמעה","button"), next=mark("btn primary","הבא: שומעים ←","button");
  show.onclick=async()=>{ show.disabled=true; wantBox.parentElement.classList.add("moving"); await headMorph(wantBox,other,l.key,1600); wantBox.parentElement.classList.remove("moving"); show.disabled=false; };
  say.onclick=()=>ltPlay(l.say[0]);
  next.onclick=()=>{ ltProgress[l.key]={...(ltProgress[l.key]||{}),seen:true}; ltSaved(); ltStep="hear"; ltDraw(); };
  row.append(say,show,next); body.append(row);
  setTimeout(()=>{ if(wantBox.isConnected) show.click(); },500);   // it moves once by itself
}
const ltSoundName=s=>({h:"ה",x:"ח'",k:"כ",r:"ר",s:"ס",t:"ת",d:"ד","ʔ":"א","ħ":"ח","ʕ":"ע","ɣ":"ע'","ʁ":"ר גרונית","sˤ":"צ","tˤ":"ט","dˤ":"דֿ"})[s]||s;

const LT_ROUND=6;
function ltHear(){
  const l=ltLetter; ltQuiz={n:0,right:0,streak:0,q:null};
  ltNextQuestion();
}
function ltNextQuestion(){
  const l=ltLetter, body=$("ltBody"); body.replaceChildren(); $("ltStatus").textContent="";
  if(ltQuiz.n>=LT_ROUND){
    const p=ltProgress[l.key]={...(ltProgress[l.key]||{}),heard:Math.max((ltProgress[l.key]||{}).heard||0,ltQuiz.right)}; ltSaved();
    const card=mark("lt-card lt-center","","div"); card.append(mark("lt-big",ltQuiz.right>=LT_ROUND-1?"🎉":"👂","div"),mark("",`זיהיתם ${ltQuiz.right} מתוך ${LT_ROUND}`,"h3"),
      mark("sub",ltQuiz.right>=LT_ROUND-1?"האוזן כבר מבחינה. עכשיו תורכם לומר.":"עוד סבב יעזור לאוזן להבחין, או עברו לומר.","p"));
    const row=mark("lt-row","","div"), again=mark("btn","סבב נוסף","button"), next=mark("btn primary","הבא: אומרים ←","button");
    again.onclick=ltHear; next.onclick=()=>{ ltStep="say"; ltDraw(); }; row.append(again,next); body.append(card,row); return;
  }
  const set=l.hear[Math.floor(Math.random()*l.hear.length)], answer=set[Math.floor(Math.random()*set.length)];
  ltQuiz.q={set,answer,tried:false};
  const top=mark("lt-score","","div"); top.append(mark("",`מילה ${ltQuiz.n+1} מתוך ${LT_ROUND}`,"span"),mark("",ltQuiz.streak>1?`🔥 ${ltQuiz.streak} ברצף`:"","span"));
  const big=mark("lt-card lt-center","","div"), play=mark("lt-play","","button"); play.innerHTML='<svg viewBox="0 0 24 24" width="40" height="40" aria-hidden="true"><path d="M8 5v14l11-7z" fill="currentColor"/></svg>';
  play.setAttribute("aria-label","השמעת המילה"); play.onclick=()=>ltPlay(answer); big.append(play,mark("sub","הקשיבו: איזו מילה שמעתם?","p"));
  const list=mark("lt-quiz","","div");
  for(const id of [...set].sort(()=>Math.random()-.5)){
    const it=ltItem(id), b=mark("lt-choice","","button"), fig=mark("lt-mini","","span"), words=mark("","","span");
    headStill(fig,it.focus,{mini:true,label:false}); words.append(ltTr(it.tr,"b","lt-word"),mark("",it.he.startsWith(ltSoundName(it.focus))?it.he:`${it.he} · ${ltSoundName(it.focus)}`,"small"));   // a syllable's "Hebrew" already names its sound
    b.dataset.id=id; b.append(fig,words); b.onclick=()=>ltAnswer(id,b); list.append(b);
  }
  body.append(top,big,list);
  setTimeout(()=>{ if(play.isConnected) ltPlay(answer); },300);
}
function ltAnswer(id,btn){
  const q=ltQuiz.q; if(!q||q.done) return;
  const ok=id===q.answer, list=btn.parentElement;
  btn.classList.add(ok?"good":"bad");
  if(ok||q.tried){
    q.done=true; ltQuiz.n++; if(ok&&!q.tried){ ltQuiz.right++; ltQuiz.streak++; } else ltQuiz.streak=0;
    if(!ok) list.querySelectorAll(".lt-choice").forEach(b=>{ if(b.dataset.id===q.answer) b.classList.add("good"); });
    const it=ltItem(q.answer), fb=mark(`lt-fb${ok?"":" bad"}`,"","div");
    fb.append(mark("",ok?"✓ נכון! ":"זו הייתה: ","b"),ltTr(it.tr,"b"),it.he.startsWith(ltSoundName(it.focus))?"":mark("",` (${it.he})`,"span"));
    const row=mark("lt-row","","div"), again=mark("btn","🔊 שוב","button"), next=mark("btn primary","הבא ←","button");
    again.onclick=()=>ltPlay(q.answer); next.onclick=ltNextQuestion; row.append(again,next);
    $("ltBody").append(fb,row); next.focus();
  }else{ q.tried=true; $("ltStatus").textContent="לא בדיוק. הקשיבו שוב ונסו עוד פעם."; ltPlay(q.answer); }
}

function ltSayStep(){
  const l=ltLetter, p=ltProgress[l.key]||{};
  ltSay={i:Math.min(p.sayAt||0,l.say.length-1)}; ltSayDraw();
}
function ltSayDraw(result=null,recUrl=null){
  const l=ltLetter, body=$("ltBody"), id=l.say[ltSay.i], it=ltItem(id), said=(ltProgress[l.key]||{}).said||0;
  body.replaceChildren(); $("ltStatus").textContent=result?"":"לחצו על המיקרופון ואמרו את המילה";
  const top=mark("lt-score","","div"); top.append(mark("",`מילה ${ltSay.i+1} מתוך ${l.say.length}`,"span"),mark("",`${Math.min(said,LT.says_to_pass)}/${LT.says_to_pass} נאמרו נכון`,"span"));
  const card=mark("lt-card lt-center","","div"); card.append(ltTr(it.tr,"div","lt-say"),mark("sub",it.he,"p"));
  const row=mark("lt-row","","div"), hear=mark("btn","🔊 איך אומרים","button"), mic=mark("lt-mic","","button");
  mic.innerHTML='<svg viewBox="0 0 24 24" width="34" height="34" aria-hidden="true"><path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V22h2v-3.1A7 7 0 0 0 19 12z" fill="currentColor"/></svg>';
  mic.setAttribute("aria-label","הקלטה"); mic.onclick=()=>ltRecord(mic); hear.onclick=()=>ltPlay(id);
  card.append(mic); row.append(hear); body.append(top,card);
  if(result) body.append(ltResult(result,recUrl,id));
  body.append(row);
  if(result){
    const next=mark("btn primary",result.focus&&result.focus.ok?"הבא ←":"דלגו ←","button");
    next.onclick=()=>{ ltSay.i=(ltSay.i+1)%l.say.length; ltProgress[l.key]={...(ltProgress[l.key]||{}),sayAt:ltSay.i}; ltSaved(); ltSayDraw(); };
    row.append(next);
  }
}
function ltResult(r,recUrl,id){
  const l=ltLetter, box=mark("lt-result","","div"), f=r.focus||{};
  if(r.error){ box.append(mark("lt-fb bad",r.message||"לא הצלחנו לבדוק. נסו שוב.","div")); return box; }
  const ok=!!f.ok, fb=mark(`lt-fb${ok?"":" bad"}`,"","div");
  fb.append(mark("",ok?`✓ ה־${ltSoundName(l.key)} יצאה נכון!`:`ה־${ltSoundName(l.key)} עוד לא שם`,"b"),mark("lt-num",f.score==null?"":String(f.score),"span"));
  if(r.unrelated) fb.append(mark("",'נשמע כמו מילה אחרת: הקשיבו ל„איך אומרים” ונסו שוב.',"span"));
  else if(!ok&&f.change) fb.append(mark("",heOnly(f.change),"span"));
  box.append(fb);
  const heard=!ok&&f.heard&&f.heard!=="_"&&HEAD_POSES[f.heard]?f.heard:null;
  if(!ok){
    // what came out beside what is needed, then the head moves from the one to the other
    const pair=mark("lt-pair","","div"), was=mark("lt-fig","","figure"), want=mark("lt-fig want","","figure"), wasBox=mark("","","div"), wantBox=mark("","","div");
    was.append(wasBox,mark("",heard?`מה שיצא: ${ltSoundName(heard)}`:"מה שיצא","figcaption")); want.append(wantBox,mark("",`מה שצריך: ${ltSoundName(l.key)}`,"figcaption"));
    if(heard){ headStill(wasBox,heard); pair.append(want,was); } else pair.append(want);
    headStill(wantBox,l.key);   // the right one at once; "הראו שוב" moves it there from what came out
    box.append(pair);
    const row=mark("lt-row","","div"), mine=mark("btn","▶ ההקלטה שלי","button"), show=mark("btn","↻ הראו שוב","button");
    const run=async()=>{
      show.disabled=true; headStill(wantBox,heard||"a");
      if(recUrl) await Promise.race([playUrl(recUrl).catch(()=>{}),new Promise(r=>setTimeout(r,4000))]);   // what they said
      await headMorph(wantBox,heard||"a",l.key,1500); await ltPlay(id); show.disabled=false;   // then the way there, and the right sound
    };
    mine.onclick=()=>recUrl&&new Audio(recUrl).play(); show.onclick=run; row.append(mine,show); box.append(row);
    setTimeout(()=>{ if(wantBox.isConnected) run(); },400);
  }else if(recUrl){ const row=mark("lt-row","","div"), mine=mark("btn","▶ ההקלטה שלי","button"); mine.onclick=()=>new Audio(recUrl).play(); row.append(mine); box.append(row); }
  return box;
}
function ltStopRec(cancel=false){
  clearTimeout(ltStopTimer); if(ltVad){ ltVad.stop(); ltVad=null; }
  if(ltRec&&ltRec.state==="recording"){ ltRec.cancelled=cancel; ltRec.stop(); }
}
async function ltRecord(btn){
  if(ltRec&&ltRec.state==="recording"){ ltRec.stop(); return; }
  unlockPlayback();
  if(!navigator.mediaDevices||!window.MediaRecorder){ $("ltStatus").textContent="הדפדפן הזה אינו תומך בהקלטה."; return; }
  const l=ltLetter, id=l.say[ltSay.i];
  try{
    const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true}}), type=pickType(), chunks=[];
    const rec=ltRec=new MediaRecorder(stream,type?{mimeType:type}:{}); let spoke=true;
    rec.ondataavailable=e=>{ if(e.data.size) chunks.push(e.data); };
    rec.onstop=async()=>{
      clearTimeout(ltStopTimer); if(ltVad){ ltVad.stop(); ltVad=null; } stream.getTracks().forEach(t=>t.stop()); btn.classList.remove("live");
      if(rec.cancelled||!$("lettersDlg").open) return;
      if(!spoke){ $("ltStatus").textContent="לא נשמע דיבור. לחצו על המיקרופון ונסו שוב."; return; }
      btn.disabled=true; $("ltStatus").textContent="בודק…";
      const blob=new Blob(chunks,{type:rec.mimeType||"audio/webm"}), url=URL.createObjectURL(blob), fd=new FormData();
      fd.append("item",id); fd.append("letter",l.key); fd.append("audio",blob,"say.webm");
      const res=await api("/api/letters/score",{method:"POST",body:fd}).catch(()=>null);
      if(!$("lettersDlg").open||ltLetter!==l) return;
      const r=res&&res.ok?await res.json():{error:"failed",message:"הבדיקה לא זמינה כרגע. נסו שוב."};
      if(r.focus&&r.focus.ok){ const p=ltProgress[l.key]={...(ltProgress[l.key]||{})}; p.said=(p.said||0)+1; ltSaved(); }
      ltSayDraw(r,url); ltDrawBeadsOnly();
    };
    await listenCue(); rec.start(); btn.classList.add("live");
    ltStopTimer=setTimeout(()=>rec.state==="recording"&&rec.stop(),VAD.noSpeech+VAD.maxSpeech);
    ltVad=startVad(stream,heard=>{ spoke=heard; if(rec.state==="recording") rec.stop(); },VAD.noSpeech);
    $("ltStatus").textContent=ltVad?"מקליט… אמרו את המילה":"מקליט… לחצו לסיום";
  }catch(e){ $("ltStatus").textContent=micFail(e,false); }
}
function ltDrawBeadsOnly(){ $("ltBeads").querySelectorAll(".lt-bead").forEach((b,i)=>b.classList.toggle("gold",ltDone(LT.letters[i].key))); }
document.addEventListener("DOMContentLoaded",()=>{
  $("ltClose").onclick=ltClose;
  $("lettersDlg").addEventListener("close",()=>ltStopRec(true));
});
