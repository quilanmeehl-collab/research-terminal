// The AI reader: filing and earnings summaries (READ), "The other side" under an idea, and the owner's desk (AIDESK). See RTX in index.html.
// Everything from the server goes through esc(): it holds text from filings, headlines, members and an AI.
(()=>{
RTX.css('ai',`
.ai{max-width:1060px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.ai-label{color:var(--dim);font-size:13px;line-height:1.5;margin:0 0 16px}
.ai h3{font-size:15px;font-weight:600;margin:28px 0 8px}
.ai .tabs{margin:0 0 14px;flex-wrap:wrap}
.ai-meta{color:var(--dim);font-size:13px;margin:0 0 14px}.ai-meta a,.ai-src a,.ai-src button{color:var(--body)}
.ai-short{font-size:17px;line-height:1.6;margin:0 0 6px;max-width:760px}
.ai-two{display:grid;grid-template-columns:1fr 1fr;gap:0 34px;align-items:start}
.ai-two>div{min-width:0}
.ai-sign{display:inline-block;width:1.1em;font-weight:700}.ai-sign.up{color:var(--up)}.ai-sign.dn{color:var(--dn)}
.ai details{border-top:1px solid var(--line)}
.ai summary{cursor:pointer;list-style:none;display:flex;gap:10px;align-items:baseline;justify-content:space-between;padding:11px 0;line-height:1.5;min-height:22px}
.ai summary::-webkit-details-marker{display:none}
.ai summary::after{content:'+';color:var(--dim);flex:none;width:1em;text-align:center}.ai details[open]>summary::after{content:'\\2212'}
.ai-q{margin:0 0 8px;padding:10px 14px;background:var(--panel2);border-radius:var(--r,10px);color:var(--dim);line-height:1.6;font-size:13.5px}
.ai-q mark{background:color-mix(in srgb,var(--text) 14%,transparent);color:var(--text);border-radius:3px;padding:0 1px}
.ai-src{color:var(--dim);font-size:12.5px;margin:0 0 12px;display:flex;flex-wrap:wrap;gap:4px 16px;align-items:center}
.ai-src button{all:unset;cursor:pointer;text-decoration:underline;color:var(--body)}.ai-src button:focus-visible{outline:2px solid var(--text)}
.ai-eps{display:flex;flex-wrap:wrap;gap:8px 30px;margin:14px 0 4px}.ai-eps div{min-width:0}.ai-eps small{display:block;color:var(--dim);font-size:12.5px}.ai-eps b{font-size:20px;font-weight:600}
.ai-box{background:var(--panel2);border-radius:var(--r,10px);padding:16px 18px;max-width:620px;line-height:1.55;margin:0 0 14px}
.ai-box p{margin:0 0 12px}.ai-box p:last-child{margin:0}
.ai-row{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:10px 0}
.ai-side{margin:6px 0 4px;padding:12px 14px;background:var(--panel2);border-radius:var(--r,10px);white-space:normal;text-align:left;font-size:14px;line-height:1.5;max-width:640px;overflow-wrap:anywhere}
.ai-side ol{margin:8px 0;padding-left:20px}.ai-side li{margin:0 0 10px}.ai-side small{display:block;color:var(--dim);font-size:12.5px;line-height:1.5;margin-top:3px}
.ai-side .ai-label{margin:0;font-size:12.5px}
.ai input{background:transparent;border:1px solid var(--line);border-radius:8px;color:var(--text);padding:8px 10px;font:inherit;width:120px;text-transform:uppercase}
.ai-meter{height:5px;border-radius:3px;background:var(--line);overflow:hidden;width:220px;max-width:100%;margin-top:6px}.ai-meter i{display:block;height:100%;background:var(--text)}
.ai-li{border-top:1px solid var(--line);padding:9px 0;display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center}
.ai-li span{color:var(--dim);font-size:13px}
@media(max-width:820px){.ai-two{grid-template-columns:1fr}.ai summary{padding:13px 0}.ai .btn,.ai .mini,.ai .tab,.ai-side .btn,.ai input{min-height:44px;box-sizing:border-box;display:inline-flex;align-items:center;justify-content:center}.ai-src button,.ai-src a{display:inline-flex;align-items:center;min-height:44px}.ai-short{font-size:16px}}
`);
const day=s=>{const d=new Date(String(s).slice(0,10)+'T12:00:00');return isNaN(d)?String(s||''):d.toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'});};
const link=(u,t)=>/^https:\/\//i.test(u||'')?`<a href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`:'';
const fail=d=>String(d&&d.error||'That did not work. Try again.').replace(/^\w+Error:\s*/,'');
const gateBox=()=>`<div class="ai-box"><p>This part was written by Claude, an AI. It puts company filings and member ideas into plain words. AI can be wrong, and none of it is advice.</p><p>It is for people 18 or older.</p><button type="button" class="btn" data-ai="adult">I am 18 or older</button></div>`;
// a few plain words from the quote, for the search in the site's own reader of the annual report
function phrase(q){let run=[];for(const w of String(q).split(' ')){if(/^[A-Za-z0-9,.'%$-]+$/.test(w)&&!/^(risk|bus|mda)$/i.test(w)){run.push(w);if(run.length===6)break;}else{if(run.length>=4)break;run=[];}}return run.length>=3?run.join(' '):'';}
const SEC={'Business':'BUS','Risk factors':'RISK','MD&A':'MDA'};
function point(x,part,b,head){const f=part.k==='10-K'&&SEC[x.part]?phrase(x.quote):'';
  return `<details><summary><span>${head||esc(x.text)}</span></summary><blockquote class="ai-q">${esc(x.pre)}<mark>${esc(x.quote)}</mark>${esc(x.post)}</blockquote>
  <div class="ai-src"><span>From: ${esc(x.part)}</span>${f?`<button type="button" data-run="${esc(b.t+' TXT '+SEC[x.part]+' '+f)}">Find it in the report</button>`:''}${link(part.url,'SEC document')}</div></details>`;}
const sect=(title,list,part,b,sign,head)=>list&&list.length?`<h3>${sign?`<span class="ai-sign ${sign>0?'up':'dn'}" aria-hidden="true">${sign>0?'+':'&minus;'}</span>`:''}${title}</h3>${list.map(x=>point(x,part,b,head&&head(x))).join('')}`:'';
const WHAT={'ER':'earnings release','10-Q':'10-Q (the quarterly report)','10-K':'10-K (the yearly report)'};
function ownerLine(part){
  if(part.job==='queued'||part.job==='running')return `<p class="ai-meta" role="status">${part.job==='running'?'Claude is reading it now.':'Waiting in the queue.'}${part.why?' '+esc(part.why.charAt(0).toUpperCase()+part.why.slice(1))+'.':''}</p>`;
  return (part.job==='failed'?`<p class="ai-meta">The last try did not work: ${esc(part.why)}.</p>`:'')+`<div class="ai-row"><button type="button" class="btn" data-ai="now" data-k="${esc(part.k)}">${part.data?'Check for a newer one':'Read it now, '+esc(part.cost)}</button></div>`;}
function partHtml(part,b){const d=part.data;
  if(!d)return `<p class="ai-meta">The latest ${WHAT[part.k]} has not been read yet.</p>`+(b.owner?ownerLine(part):'');
  let h=`<p class="ai-meta">Filed ${esc(day(part.filed))}. ${link(part.url,'Open the SEC document')}${b.owner&&part.hidden?' Hidden from members.':''}</p>`;
  h+=`<p class="ai-short">${(d.in_short||[]).map(x=>esc(x.text)).join(' ')}</p>${(d.in_short||[]).length?`<details><summary><span class="ai-label" style="margin:0">The sentences behind this</span></summary>${d.in_short.map(x=>point(x,part,b)).join('')}</details>`:''}`;
  if(part.k==='ER'){
    h+=part.eps?`<div class="ai-eps"><div><small>Profit per share analysts expected</small><b>${nf(part.eps.estimate,2)}</b></div><div><small>Reported</small><b>${nf(part.eps.actual,2)}</b></div></div><p class="ai-meta">Yahoo Finance, quarter ended ${esc(day(part.eps.quarter))}. Added by the site, not by AI. Yahoo may leave out one-time items.</p>`
      :`<p class="ai-meta">Yahoo does not have the expected and reported profit per share for this quarter.</p>`;
    h+=sect('Results, as the company reports them',d.results,part,b);
    h+=sect('Guidance (what the company says it expects)',d.guidance,part,b,0,x=>esc(x.text)+(x.old?`<br><span class="ai-label">Before: ${esc(x.old)}</span>`:''));}
  h+=`<div class="ai-two"><div>${sect('Good points',d.good,part,b,1)}</div><div>${sect('Bad points',d.bad,part,b,-1)}</div></div>`;
  h+=sect('What changed since the filing before',d.changes,part,b)+sect('Key numbers, as written',d.numbers,part,b);
  return h+(b.owner?ownerLine(part):'');}

function reader(el,b,p){let timer=0,open=b;
  const busy=()=>open.parts.some(x=>x.job==='queued'||x.job==='running');
  const draw=()=>{const P=open.parts;let k=p.params&&p.params.part;if(!P.some(x=>x.k===k))k=(P.find(x=>x.data)||P[0]||{}).k;const cur=P.find(x=>x.k===k);
    const was=new Set([...el.querySelectorAll('details[open]>summary')].map(s=>s.textContent));
    el.innerHTML=`<div class="ai"><p class="ai-label">${esc(open.disclaim)}</p>${open.gate?gateBox():!cur?`<p class="ai-meta">${esc(open.t)}'s filings have not been read yet. They are read for the stocks members open most.</p>`
      :`<div class="tabs" role="tablist">${P.map(x=>`<button type="button" role="tab" class="tab${x.k===k?' on':''}" aria-selected="${x.k===k}" data-ai="tab" data-k="${esc(x.k)}">${esc(x.label)}</button>`).join('')}</div>${partHtml(cur,open)}`}<p class="er ai-label" role="alert"></p></div>`;
    el.querySelectorAll('details>summary').forEach(s=>{if(was.has(s.textContent))s.parentNode.open=true;});
    clearTimeout(timer);if(busy())timer=setTimeout(poll,5000);};
  const take=d=>{const x=d&&!d.error&&d.blocks&&d.blocks[0];if(!x){const e=el.querySelector('.er');if(e)e.textContent=fail(d);return false;}open=x;draw();return true;};
  async function poll(){if(!el.isConnected)return;try{if(!take(await call('read',{t:b.t})))timer=setTimeout(poll,15000);}catch(e){timer=setTimeout(poll,15000);}}
  el.onclick=async e=>{const x=e.target.closest('[data-ai]');if(!x)return;const what=x.dataset.ai;
    if(what==='tab'){p.params=p.params||{};p.params.part=x.dataset.k;draw();return;}
    x.disabled=true;
    if(what==='adult'){await savePref({ai18:'yes'});take(await call('read',{t:b.t}));}
    else if(what==='now')take(await call('read',{t:b.t,do:'now',part:x.dataset.k}));
    x.disabled=false;};
  draw();
  return {update(nb){open=nb;draw();}};}

// ---------- "The other side" under an idea post
function sideHtml(d){
  let h=d.gate?gateBox():d.points?`<ol>${d.points.map(x=>`<li>${esc(x.text)}${x.facts.map(f=>`<small>Fact: ${esc(f)}</small>`).join('')}</li>`).join('')}</ol>${d.owner?`<div class="ai-row">${d.approved?'<span>Approved.</span>':`<button type="button" class="mini" data-ai="approve">Approve</button>`}${d.hidden?'<span>Hidden from members.</span>':`<button type="button" class="mini" data-ai="hide">Hide</button>`}</div>`:''}`
    :d.job==='queued'||d.job==='running'?`<p role="status">${d.job==='running'?'Claude is writing it now.':'Waiting in the queue.'} ${esc(d.why||'')}</p>`
    :d.owner?(d.job==='failed'?`<p>The last try did not work: ${esc(d.why)}.</p>`:'')+`<button type="button" class="btn" data-ai="now">Write it now, ${esc(d.cost)}</button>`:'<p>Not written yet.</p>';
  return `<div class="ai">${h}<p class="ai-label">${esc(d.disclaim)}</p></div>`;}
RTX.aiSide=async btn=>{const wrap=btn.parentNode,id=btn.dataset.aiside;let box=wrap.querySelector('.ai-side');
  if(box){box.remove();btn.setAttribute('aria-expanded','false');return;}
  box=document.createElement('div');box.className='ai-side';box.textContent='Loading';wrap.appendChild(box);btn.setAttribute('aria-expanded','true');
  let shown={};
  const get=async(extra)=>{let d;try{d=await call('aiside',{a:String(id),...extra});}catch(e){d={error:'It did not load. Try again.'};}
    if(!box.isConnected)return;if(d.error){box.textContent=fail(d);return;}shown=d;box.innerHTML=sideHtml(d);
    if(d.job==='queued'||d.job==='running')setTimeout(()=>{if(box.isConnected)get();},5000);};
  box.onclick=async e=>{e.stopPropagation();const x=e.target.closest('[data-ai]');if(!x)return;x.disabled=true;const what=x.dataset.ai;
    if(what==='adult'){await savePref({ai18:'yes'});await get();}
    else if(what==='now')await get({do:'now'});
    else if(what==='approve'||what==='hide'){await call('aidesk',{do:what,id:shown.rid});await get();}};
  await get();};

// ---------- the owner's desk
const money=v=>'$'+(v<0.995&&v>0?v.toFixed(3):v.toFixed(2));
const KIND={'ER':'Earnings','10-Q':'10-Q','10-K':'10-K','OTHER':'Other side'};
const LISTS={in_short:'Short version',results:'Results',guidance:'Guidance',good:'Good',bad:'Bad',changes:'Changes',numbers:'Numbers',points:'Points'};
function result(r){const d=r.data||{};
  const body=Object.keys(LISTS).filter(k=>(d[k]||[]).length).map(k=>`<h3>${LISTS[k]}</h3>${d[k].map(x=>`<p style="margin:0 0 4px">${esc(x.text)}${x.old?` <span class="ai-label">(before: ${esc(x.old)})</span>`:''}</p><blockquote class="ai-q">${x.facts?x.facts.map(esc).join('<br>'):`${esc(x.pre)}<mark>${esc(x.quote)}</mark>${esc(x.post)}`}</blockquote>`).join('')}`).join('');
  const drop=(r.dropped||[]).length?`<h3>Dropped by the checks</h3>${r.dropped.map(x=>`<p style="margin:0 0 4px">${esc(x.text)} <span class="ai-label">(${esc(x.why)})</span></p>${x.quote?`<blockquote class="ai-q">${esc(x.quote)}</blockquote>`:''}`).join('')}`:'';
  const state=r.status!=='ok'?'Failed':r.hidden?'Hidden':r.approved?'Approved':'Not checked';
  return `<details data-rid="${r.id}"><summary><span><b>${esc(r.ticker)}</b> ${KIND[r.kind]||''} <span class="ai-label">${esc(day(r.filed))} · ${state} · ${(r.dropped||[]).length} dropped · ${money(r.cost||0)} · ${esc(String(r.model).replace('claude-',''))}</span></span></summary>
    ${r.why?`<p>${esc(r.why)}</p>`:''}${body}${drop}<div class="ai-row">${r.status==='ok'?`<button type="button" class="btn" data-ai="approve" data-id="${r.id}">Approve</button><button type="button" class="btn" data-ai="hide" data-id="${r.id}">Hide</button>${r.hidden?`<button type="button" class="btn" data-ai="show" data-id="${r.id}">Show again</button>`:''}`:`<button type="button" class="btn" data-ai="again" data-id="${r.id}">Read again</button>`}${link(r.url,'SEC document')}</div></details>`;}
function desk(el,b){let d=b,timer=0;
  const meter=(a,m)=>`<div class="ai-meter"><i style="width:${m?Math.min(100,a/m*100):100}%"></i></div>`;
  const draw=()=>{const was=new Set([...el.querySelectorAll('details[data-rid][open]')].map(x=>x.dataset.rid)),typed=(el.querySelector('input')||{}).value||'',focus=document.activeElement&&el.contains(document.activeElement)&&document.activeElement.tagName==='INPUT';
    el.innerHTML=`<div class="ai">${d.msg?`<div class="note">${esc(d.msg)}</div>`:''}
    <div class="tabs">${[['off','Off'],['owner','Only me']].map(x=>`<button type="button" class="tab${d.mode===x[0]?' on':''}" aria-pressed="${d.mode===x[0]}" data-ai="${x[0]}">${x[1]}</button>`).join('')}<button type="button" class="tab${d.mode==='all'?' on':''}" aria-pressed="${d.mode==='all'}" data-ai="open">${d.mode==='all'?'Open to everyone':d.asked?'Press again to open':'Open to everyone'}</button></div>
    ${d.asked&&d.mode!=='all'?`<p>Members will see it. You have approved ${d.approved} of ${d.read} results. About 20 checked by hand is the plan.</p>`:`<p class="ai-meta">You have approved ${d.approved} of ${d.read} results.</p>`}
    <p class="ai-meta">Key in settings: <b>${d.key?'yes':'no'}</b>. SEC name and email set: <b>${d.identity?'yes':'no'}</b>.${d.key&&d.stop?` Not calling Claude: ${esc(d.stop)}.`:''}</p>
    ${d.key_bad?`<div class="note">The key does not work. Check ANTHROPIC_API_KEY in settings, restart, then press "Try again".</div>`:''}
    <div class="ai-eps"><div><small>Spent today, of ${money(d.limit.day)}</small><b>${money(d.spent.day)}</b>${meter(d.spent.day,d.limit.day)}</div><div><small>This month, of ${money(d.limit.month)}</small><b>${money(d.spent.month)}</b>${meter(d.spent.month,d.limit.month)}</div></div>
    <div class="ai-row"><button type="button" class="btn" data-ai="${d.paused?'resume':'pause'}">${d.paused?'Carry on':'Pause'}</button>${d.stop&&d.key&&!d.paused&&d.mode!=='off'?`<button type="button" class="btn" data-ai="retrykey">Try again</button>`:''}</div>
    <form class="ai-row"><input name="t" aria-label="Ticker" placeholder="NVDA" maxlength="10" autocomplete="off"><button class="btn" type="submit">Read its filings now</button></form>
    <h3>Queue${d.queued?' ('+d.queued+')':''}</h3>${d.queue.length?d.queue.map(q=>`<div class="ai-li"><b>${esc(q.ticker)}</b>${KIND[q.kind]||''}<span>${q.state==='running'?'being read':esc(q.why||'waiting')}${q.owner?', asked by you':''}</span>${q.state==='queued'?`<button type="button" class="mini" data-ai="drop" data-id="${q.id}">Remove</button>`:''}</div>`).join(''):'<p class="ai-meta">Nothing waiting.</p>'}
    ${(d.failed||[]).length?`<h3>Could not be read</h3>${d.failed.map(q=>`<div class="ai-li"><b>${esc(q.ticker)}</b>${KIND[q.kind]||''}<span>${esc(q.why)}</span></div>`).join('')}`:''}
    <h3>Last results</h3>${d.results.length?d.results.map(result).join(''):'<p class="ai-meta">Nothing read yet.</p>'}<p class="er ai-label" role="alert"></p></div>`;
    el.querySelectorAll('details[data-rid]').forEach(x=>{if(was.has(x.dataset.rid))x.open=true;});
    const i=el.querySelector('input');i.value=typed;if(focus)i.focus();
    clearTimeout(timer);if(d.queue.length||d.asked)timer=setTimeout(()=>send({}),6000);};
  async function send(q){if(!el.isConnected)return;let r;try{r=await call('aidesk',q);}catch(e){r={error:'It did not load.'};}
    const x=r&&r.blocks&&r.blocks[0];if(!x){const e=el.querySelector('.er');if(e)e.textContent=fail(r);return;}if(!q.do)x.msg=d.msg;d=x;draw();}
  el.onclick=e=>{const x=e.target.closest('[data-ai]');if(!x)return;x.disabled=true;send({do:x.dataset.ai,id:x.dataset.id,...(x.dataset.ai==='open'&&d.asked?{sure:'yes'}:{})});};
  el.onsubmit=e=>{e.preventDefault();const t=el.querySelector('input').value.trim();if(t){el.querySelector('input').value='';send({do:'now',ticker:t});}};
  draw();
  return {update(nb){d=nb;draw();}};}

RTX.ai=(el,b,p)=>b.view==='desk'?desk(el,b):reader(el,b,p);
})();
