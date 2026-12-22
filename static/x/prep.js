// prep page (Before the bell), see RTX in index.html. Class names start with pb-.
(()=>{
RTX.css('prep',`
.pb{container-type:inline-size;min-width:0;max-width:1180px;font-variant-numeric:tabular-nums}
.pb h3{margin:0;font-size:16.5px;font-weight:650;letter-spacing:-.01em;line-height:1.3}
.pb button{font:inherit;color:inherit;background:none;border:0;padding:0;margin:0;cursor:pointer;text-align:left}
.pb a{color:inherit;text-decoration:underline;text-underline-offset:3px;text-decoration-color:color-mix(in srgb,var(--text) 35%,transparent)}
.pb-lead{margin:2px 0 0;font-size:25px;line-height:1.32;font-weight:620;letter-spacing:-.018em;max-width:34em;text-wrap:balance}
.pb-sub{margin:8px 0 0;font-size:17px;line-height:1.5;color:var(--body,var(--text));max-width:46em;text-wrap:pretty}
.pb-when{display:flex;flex-wrap:wrap;gap:4px 18px;margin:12px 0 0;color:var(--dim);font-size:13.5px}
.pb-when b{color:var(--text);font-weight:600}
.pb-mk{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px 14px;margin:30px 0 0;padding:20px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.pb .pb-q{display:block;min-width:0;line-height:1.35}
.pb-q small{display:block;color:var(--dim);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pb-q b{display:block;font-size:17px;font-weight:620;letter-spacing:-.01em;white-space:nowrap}
.pb-q i{display:block;font-style:normal;font-size:13px;white-space:nowrap}
@container (min-width:560px){.pb-mk{grid-template-columns:repeat(5,minmax(0,1fr))}}
@container (min-width:960px){.pb-mk{grid-template-columns:repeat(9,minmax(0,auto));justify-content:space-between}}
.pb-foot{margin:8px 0 0;color:var(--dim);font-size:12px;line-height:1.5}
.pb-cols{display:grid;grid-template-columns:minmax(0,1fr);gap:38px;margin:30px 0 0}
.pb-col{display:flex;flex-direction:column;gap:38px;min-width:0}
@container (min-width:720px){.pb-cols{grid-template-columns:minmax(0,1.45fr) minmax(0,1fr);gap:40px}.pb-col.quiet>.pb-mine{order:2}}
@container (min-width:1000px){.pb-cols{gap:64px}}
.pb-sec:empty{display:none}
.pb-hd{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:0 0 4px}
.pb-hd span{color:var(--dim);font-size:12.5px;white-space:nowrap}
.pb-say{margin:0 0 6px;color:var(--dim);font-size:13px;line-height:1.5}
.pb-empty{margin:8px 0 0;color:var(--body,var(--text));font-size:14px;line-height:1.55}
.pb h4{margin:16px 0 2px;font-size:13px;font-weight:600;color:var(--dim)}
.pb-row{border-radius:12px;margin:0 -10px;padding:0 10px}
.pb-line{display:grid;grid-template-columns:62px minmax(0,1fr) auto;gap:12px;align-items:center;min-height:54px}
.pb .pb-tk{font-weight:700;font-size:14px;letter-spacing:.005em;align-self:stretch;display:flex;align-items:center;gap:6px;min-width:0}
.pb-me::after{content:'';flex:none;width:6px;height:6px;border-radius:50%;background:#8ea2ff}
.pb .pb-why{display:block;min-width:0;padding:7px 0;align-self:stretch;line-height:1.4}
.pb-why span{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pb-nm{font-size:13.5px;font-weight:550}
.pb-rs{font-size:13px;color:var(--dim)}
.pb-gap{font-size:12px;color:var(--body,var(--text))}
.pb-mv{text-align:right;line-height:1.35;font-size:14.5px;font-weight:620;white-space:nowrap}
.pb-mv small{display:block;font-size:11.5px;font-weight:450;color:var(--dim)}
.pb-row.open{background:color-mix(in srgb,var(--text) 5%,transparent)}
.pb-row.open .pb-why span{white-space:normal}.pb-row.open .pb-rs{color:var(--body,var(--text))}
.pb-more{display:none;padding:0 0 10px 74px;font-size:12.5px;color:var(--dim);line-height:1.5}
.pb-row.open .pb-more{display:block}
.pb-acts{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.pb .pb-acts a,.pb .pb-acts button{display:inline-flex;align-items:center;min-height:32px;padding:0 14px;border:1px solid var(--line);border-radius:999px;font-size:13px;color:var(--text);text-decoration:none}
.pb .pb-all{margin-top:4px;min-height:34px;color:var(--dim);font-size:13px}
.pb-seg{display:none;margin:6px 0}
@media(hover:hover){.pb-row:hover{background:color-mix(in srgb,var(--text) 5%,transparent)}.pb .pb-tk:hover,.pb .pb-all:hover{text-decoration:underline;text-underline-offset:3px}}
.pb-ev{margin-top:4px}
.pb-next{margin:10px 0 0;padding:10px 0 0;border-top:1px solid var(--line)}
.pb-next div{display:flex;justify-content:space-between;gap:12px;font-size:13.5px;padding:3px 0}
.pb-next span:last-child{color:var(--dim);white-space:nowrap}
.pb-chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:4px}
.pb .pb-chip{display:inline-flex;align-items:center;justify-content:center;min-width:56px;min-height:32px;padding:0 11px;border-radius:9px;font-size:13px;font-weight:620;background:color-mix(in srgb,var(--text) 8%,transparent)}
.pb .pb-chip.me{box-shadow:inset 0 0 0 1px #8ea2ff}
.pb-chips em{align-self:center;font-style:normal;color:var(--dim);font-size:13px}
@media(hover:hover){.pb .pb-chip:hover{background:color-mix(in srgb,var(--text) 15%,transparent)}}
.pb-halt{display:grid;grid-template-columns:62px minmax(0,1fr) auto;gap:12px;align-items:start;padding:7px 0;font-size:13.5px;line-height:1.4}
.pb-halt .pb-tk{align-self:start;min-height:32px}
.pb-halt small{display:block;color:var(--dim);font-size:12.5px}
.pb-halt .pb-st{text-align:right;font-weight:600;white-space:nowrap}
.pb-halt .pb-st small{font-weight:450}
@media(max-width:820px){
 .pb-lead{font-size:21px}.pb-sub{font-size:15.5px}
 .pb-mk{display:flex;overflow-x:auto;gap:22px;margin-top:22px;padding:14px 0;scrollbar-width:none;scroll-snap-type:x proximity;overscroll-behavior-x:contain}
 .pb-mk::-webkit-scrollbar{display:none}.pb .pb-q{flex:0 0 max(118px,calc((100% - 66px) / 3.35));scroll-snap-align:start}
 .pb-cols{margin-top:24px;gap:32px}.pb-col{gap:32px}
 .pb-seg{display:flex}.pb-seg .tab{min-height:44px;min-width:92px;display:inline-flex;align-items:center;justify-content:center}
 .pb-side h4{display:none}.pb-side.off{display:none}
 .pb-line{grid-template-columns:52px minmax(0,1fr) auto;gap:8px;min-height:58px}.pb-more{padding-left:60px}
 .pb-gap{font-size:11.5px}
 .pb .pb-acts a,.pb .pb-acts button,.pb .pb-all,.pb .pb-chip,.pb-halt .pb-tk{min-height:44px}
 .pb .pb-chip{min-width:64px}
 .pb .calw .cev{min-height:44px}
}
@media(prefers-reduced-motion:reduce){.pb *{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
`);

const arrow=c=>c>0?'▲':c<0?'▼':'';
const tone=c=>c>0?'up':c<0?'dn':'dim';
const pct=(c,d=1)=>`${arrow(c)} ${nf(Math.abs(c),d)}%`;
const safe=u=>/^https:\/\//.test(u||'')?u:'';
const run=t=>`data-run="${esc(t)} PLAN"`;

function market(m){
  const yld=m.t==='^TNX',v=yld?nf(m.v,2)+'%':nf(m.v,m.v>=10000?0:2);
  const c=m.c==null?'<i class="dim">no move yet</i>':`<i class="${tone(m.c)}">${yld?`${arrow(m.c)} ${nf(Math.abs(m.c),2)} pts`:pct(m.c,2)}</i>`;
  return `<button class="pb-q" data-k="${esc(m.t)}" data-run="${esc(m.t)} GP"><small>${esc(m.n)}</small><b>${v}</b>${c}</button>`;
}

function row(r,key,open,mode){
  const w=r.why,none=!w||w.k==='none'||w.k==='wait';
  const reason=w?w.text:(key[0]==='m'?'':'Looking up why');
  const since=r.since==null?'':`<span class="pb-gap">${esc(r.word[0].toUpperCase()+r.word.slice(1))}, ${r.since?pct(r.since):'flat'} since open</span>`;
  const src=none?'':[w.src,w.when].filter(Boolean).map(esc).join(', ');
  const link=!none&&safe(w.url)?`<a href="${esc(w.url)}" target="_blank" rel="noopener noreferrer">${w.k==='sec'?'Read the filing':'Read the story'}</a>`:'';
  return `<div class="pb-row${open?' open':''}" data-k="${esc(key)}"><div class="pb-line"><button class="pb-tk${r.me&&key[0]!=='m'?' pb-me':''}" ${run(r.t)} title="${r.me?'On your watchlist. ':''}Open the game plan">${esc(r.t)}</button>`+
    `<button class="pb-why" data-open="${esc(key)}" aria-expanded="${!!open}"><span class="pb-nm">${esc(r.n||r.t)}</span><span class="pb-rs">${esc(reason)}</span>${since}</button>`+
    `<span class="pb-mv ${tone(r.c)}">${pct(r.c)}<small>$${nf(r.p,2)}</small></span></div>`+
    `<div class="pb-more">${src?`Source: ${src}`:`Price $${nf(r.p,2)}`}<div class="pb-acts">${link}<button ${run(r.t)}>Open game plan</button></div></div></div>`;
}

const TITLE={pre:'Pre-market movers',gap:'This morning’s gaps',post:'After-hours movers'};
const SAY={pre:'Trades before the 9:30 open. Companies worth over $2 billion that moved 2% or more.',
  gap:'A gap is the jump from yesterday’s close to today’s first trade. Under it: what happened after the open.',
  post:'Trades after the close. Companies worth over $2 billion that moved 2% or more.'};

function movers(b,st){
  const head=t=>`<div class="pb-hd"><h3>${t}</h3>${b.mode&&b.state!=='down'?`<span>as of ${esc(b.at)}</span>`:''}</div>`;
  if(!b.mode)return head('Early movers')+`<p class="pb-empty">${b.phase==='off'?`No trading today. Pre-market moves show here from 4 AM ET on ${esc(b.day_long)}.`:'Pre-market trading starts at 4 AM ET. Moves show here from then.'}</p>`;
  const t=TITLE[b.mode];
  if(b.state==='down')return head(t)+'<p class="pb-empty">Yahoo is not answering for the movers right now. This fills in by itself when it does.</p>';
  const old=b.state==='old'?'<p class="pb-say">Yahoo is not answering right now, so these are the last numbers we got.</p>':'';
  const U=b.movers.up,D=b.movers.down;
  if(!U.length&&!D.length)return head(t)+old+'<p class="pb-empty">No big company has moved 2% or more so far.</p>';
  const side=(k,label,L)=>`<div class="pb-side${st.side===k?'':' off'}" data-side="${k}"><h4>${label}</h4>${L.length?L.map(r=>row(r,k[0]+':'+r.t,st.open.has(k[0]+':'+r.t),b.mode)).join(''):`<p class="pb-empty">Nothing ${k==='up'?'up':'down'} 2% or more.</p>`}</div>`;
  return head(t)+`<p class="pb-say">${SAY[b.mode]}</p>`+old+
    `<div class="tabs pb-seg">${[['up','Up',U],['down','Down',D]].map(([k,l,L])=>`<span class="tab${st.side===k?' on':''}" data-pbs="${k}" role="button" tabindex="0">${l} ${L.length}</span>`).join('')}</div>`+
    side('up','Up',U)+side('down','Down',D)+
    (b.mode==='gap'?'':'<p class="pb-foot">Yahoo gives no trading volume for these hours, so some moves come from only a few trades.</p>');
}

function mine(b,st){
  const L=b.mine||[];if(!L.length)return '';
  const show=st.all?L:L.slice(0,5);
  return `<div class="pb-hd"><h3>Your stocks</h3><span>${{pre:'before the open',gap:'opening gap',post:'after hours'}[b.mode]||''}</span></div>`+
    show.map(r=>row(r,'m:'+r.t,st.open.has('m:'+r.t),b.mode)).join('')+
    (L.length>5?`<button class="pb-all" data-all="1">${st.all?'Show fewer':`Show ${L.length-5} more`}</button>`:'');
}

function today(b){
  const L=b.ev.slice().sort((a,z)=>(a.ts||0)-(z.ts||0)),au=L.filter(e=>e.k==='Auction'),rest=L.filter(e=>e.k!=='Auction');
  const rows=rest.map(e=>calRow(e,e.i===3||e.k==='Early'||e.k==='Closed'));
  if(au.length)rows.push(calRow(au.length>1?{...au[0],w:`${au.length} Treasury auctions`,i:Math.max(...au.map(e=>e.i))}:au[0],false));
  return `<div class="pb-hd"><h3>${esc(b.day_word)}</h3><span>${esc(b.day_long)}</span></div>`+
    (rows.length?`<div class="calw pb-ev">${rows.join('')}</div>`:'<p class="pb-empty">No data release or Fed event on the calendar.</p>')+
    (b.later.length?`<div class="pb-next"><h4 style="margin-top:0">Coming up</h4>${b.later.map(e=>`<div><span>${esc(e.w)}</span><span>${esc(e.when)}</span></div>`).join('')}</div>`:'')+
    (b.missing&&b.missing.length?`<p class="pb-foot">Could not load right now: ${esc(b.missing.join(', '))}.</p>`:'');
}

function earnings(b){
  return `<div class="pb-hd"><h3>Who reports</h3></div>`+(b.earn.length?b.earn.map(g=>`<h4>${esc(g.label)}</h4><div class="pb-chips">${g.rows.map(r=>`<button class="pb-chip${r.me?' me':''}" ${run(r.t)} title="${esc((r.n||r.t)+(r.me?', on your watchlist':''))}">${esc(r.t)}</button>`).join('')}${g.more?`<em>and ${g.more} more</em>`:''}</div>`).join('')
    :'<p class="pb-empty">No well-known company is down to report.</p>')+
    '<p class="pb-foot">The biggest and most watched companies, plus yours. Dates can move.</p>';
}

function halts(b){
  const h=b.halts,src=`<a href="${esc(h.url)}" target="_blank" rel="noopener noreferrer">Nasdaq Trader</a>`;
  if(h.down)return `<div class="pb-hd"><h3>Trading halts</h3></div><p class="pb-empty">The halt list is not available right now. See ${src}.</p>`;
  if(!h.rows.length)return '';
  const day=d=>{const m=String(d).split('/');return m.length>1?['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][m[0]-1]+' '+ +m[1]:String(d);},t=x=>{const m=/^(\d\d):(\d\d)/.exec(x||'');return m?`${(+m[1]+11)%12+1}:${m[2]} ${+m[1]<12?'AM':'PM'}`:'';};
  return `<div class="pb-hd"><h3>Trading halts</h3><span>as of ${esc(h.asof)}</span></div><p class="pb-say">A halt is a stop in trading ordered by an exchange. Times are Eastern.</p>`+
    h.rows.map(r=>{const back=r.rt||r.rq;return `<div class="pb-halt"><button class="pb-tk${r.me?' pb-me':''}" ${run(r.t)}>${esc(r.t)}</button><span>${esc(r.why||'Halt code '+r.code)}<small>${r.why&&r.code?`Code ${esc(r.code)}. `:''}${esc(r.n)}${r.m?', '+esc(r.m):''}</small></span>`+
      `<span class="pb-st ${r.on?'dn':'dim'}">${r.on?'Halted':'Resumed'}<small>${r.on?`since ${r.today?esc(t(r.tm)):esc(day(r.d))}`:`${esc(t(r.tm))} to ${esc(t(r.rt))}`}</small>${r.on&&back?`<small>${r.rt?'trades':'quotes'} ${esc(t(back))}</small>`:''}</span></div>`;}).join('')+
    `<p class="pb-foot">${h.more?`${h.more} more in the list. `:''}Source: ${src}.</p>`;
}

function countdown(b){
  const s=b.until-(Date.now()/1000+b.skew),open=b.phase==='open';
  if(s<=0)return open?'Closing now':'Opening now';
  const m=Math.ceil(s/60),d=Math.floor(m/1440),h=Math.floor(m%1440/60),mm=m%60;
  const t=d?`${d} day${d>1?'s':''}${h?` ${h} h`:''}`:h?`${h} h${mm?` ${mm} min`:''}`:`${mm} min`;
  return `${open?'Closes':'Opens'} in <b>${t}</b>`;
}

RTX.prep=(el,b,p)=>{
  const st={side:b.movers.up.length||!b.movers.down.length?'up':'down',open:new Set(),all:false};
  el.innerHTML=`<div class="pb"><div class="pb-top"><h2 class="pb-lead"></h2><p class="pb-sub"></p><p class="pb-when"><span class="pb-ctx"></span><span class="pb-cd"></span></p></div>`+
    `<div class="pb-mk"></div><p class="pb-foot pb-late"></p>`+
    `<div class="pb-cols"><div class="pb-col pb-left"><section class="pb-sec pb-mine"></section><section class="pb-sec pb-movers"></section></div>`+
    `<div class="pb-col pb-right"><section class="pb-sec pb-today"></section><section class="pb-sec pb-earn"></section><section class="pb-sec pb-halts"></section></div></div></div>`;
  const q=s=>el.querySelector(s);
  // only what changed is touched, so nothing jumps and the scroll position stays
  const put=(s,h)=>{const n=q(s);if(n._h!==h){n.innerHTML=h;n._h=h;}};
  const draw=()=>{
    put('.pb-lead',esc(b.line[0]).replace('S&amp;P 500','S&amp;P\u00a0500'));put('.pb-sub',esc(b.line[1]||''));put('.pb-ctx',esc(b.context));put('.pb-cd',countdown(b));
    const mk=q('.pb-mk'),have=[...mk.children].map(x=>x.dataset.k).join();
    if(have!==b.mk.map(m=>m.t).join())mk.innerHTML=b.mk.map(market).join('');
    else b.mk.forEach((m,i)=>{const d=document.createElement('div');d.innerHTML=market(m);const n=d.firstChild,o=mk.children[i];if(o.innerHTML!==n.innerHTML)o.innerHTML=n.innerHTML;});
    mk.hidden=!b.mk.length;
    put('.pb-late',b.mk.length?'Futures prices are 10 to 15 minutes late.'+(b.phase==='off'?' Stock and futures moves are from their last trading day.':''):'Market prices did not load. They come back by themselves.');
    put('.pb-mine',mine(b,st));put('.pb-movers',movers(b,st));
    q('.pb-left').classList.toggle('quiet',!(b.mine||[]).some(r=>Math.abs(r.c)>1));
    put('.pb-today',today(b));put('.pb-earn',earnings(b));put('.pb-halts',halts(b));
  };
  draw();
  el.addEventListener('click',e=>{
    const s=e.target.closest('[data-pbs]');
    if(s){st.side=s.dataset.pbs;draw();return;}
    if(e.target.closest('[data-all]')){st.all=!st.all;draw();return;}
    const o=e.target.closest('[data-open]');
    if(o){const k=o.dataset.open,on=!st.open.has(k);st.open[on?'add':'delete'](k);o.setAttribute('aria-expanded',on);o.closest('.pb-row').classList.toggle('open',on);
      const sec=o.closest('.pb-sec');sec._h=null;}
  });
  el.addEventListener('keydown',e=>{const s=e.target.closest('[data-pbs]');if(s&&(e.key==='Enter'||e.key===' ')){e.preventDefault();st.side=s.dataset.pbs;draw();}});
  // The site reloads pages by itself only while the stock market is open; this page matters most before it opens.
  let last=Date.now();
  const iv=setInterval(()=>{
    if(!el.isConnected){clearInterval(iv);return;}
    put('.pb-cd',countdown(b));
    const every=b.mode==='pre'?60:b.mode==='post'?300:1800,due=Date.now()-last>=every*1000-500||b.until<=Date.now()/1000+b.skew;
    if(due&&!document.hidden&&!p.busy&&!(typeof MKT_OPEN!=='undefined'&&MKT_OPEN)&&PREFS.autorefresh!=='off'){last=Date.now();load(p,'quiet');}
  },15000);
  return {update(nb){b=nb;last=Date.now();draw();}};
};
})();
