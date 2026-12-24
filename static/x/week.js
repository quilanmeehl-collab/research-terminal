// Weekly moves (rt_week.py): how far options price the most traded stocks to go, next to how far they usually go.
(()=>{
const CSS=`
.wkm{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums}
.wkm-say{font-size:18px;line-height:1.5;margin:0 0 6px;color:var(--text);max-width:66ch;text-wrap:pretty}
.wkm-q{font-size:13px;line-height:1.55;color:var(--dim);margin:0 0 16px;max-width:76ch}
.wkm .tabs{margin:0 0 8px;padding:0}
.wkm-r{all:unset;box-sizing:border-box;cursor:pointer;display:grid;grid-template-columns:minmax(120px,1.1fr) minmax(0,2.2fr) 82px 104px 150px;gap:0 20px;align-items:center;width:100%;min-height:50px;padding:7px 10px;margin:0 -10px;border-bottom:1px solid var(--line);color:var(--text)}
@media (hover:hover){.wkm-r:hover{background:color-mix(in srgb,var(--text) 6%,transparent)}}.wkm-r:focus-visible{outline:2px solid var(--text);outline-offset:-2px}
.wkm-r b{font-size:14.5px;font-weight:650}.wkm-r small{display:block;font-size:12px;line-height:1.35;color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wkm-b{position:relative;height:8px;border-radius:9px;background:color-mix(in srgb,var(--text) 9%,transparent)}
.wkm-b i{position:absolute;inset:0 auto 0 0;border-radius:9px;background:color-mix(in srgb,var(--text) 52%,transparent)}
.wkm-b u{position:absolute;top:-5px;bottom:-5px;width:3px;margin-left:-1px;border-radius:3px;background:#64b5ff}body.paper .wkm-b u{background:#1668c4}
.wkm-r .v1{text-align:right;font-size:14.5px;font-weight:650}.wkm-r .v2{text-align:right;font-size:13.5px;color:var(--body,var(--text))}.wkm-r em{display:none;font-style:normal}
.wkm-h{cursor:default;min-height:30px;padding-top:0;padding-bottom:4px}.wkm-h span{font-size:12.5px;color:var(--dim);font-weight:500}.wkm-h .v1,.wkm-h .v2{font-size:12.5px;font-weight:500;color:var(--dim)}
@media (hover:hover){.wkm-h:hover{background:none}}
.wkm-k{display:flex;flex-wrap:wrap;gap:6px 20px;font-size:12.5px;color:var(--dim);margin:0 0 14px}.wkm-k span{display:inline-flex;align-items:center;gap:8px}.wkm-k i{width:22px;height:8px;border-radius:9px;background:color-mix(in srgb,var(--text) 52%,transparent)}.wkm-k u{width:3px;height:16px;border-radius:3px;background:#64b5ff}body.paper .wkm-k u{background:#1668c4}
.wkm-f{font-size:13px;line-height:1.55;color:var(--dim);margin:16px 0 0;max-width:76ch}
@container (max-width:640px){.wkm-r{grid-template-columns:minmax(0,1fr) auto;gap:7px 12px;padding:12px 4px;margin:0 -4px}.wkm-r .wkm-b{grid-column:1/-1;grid-row:2}.wkm-r .v1{grid-column:2;grid-row:1;font-size:16px}.wkm-r .v2{text-align:left;font-size:13px;color:var(--dim)}.wkm-r .v3{text-align:right}.wkm-r em{display:inline}.wkm-h{display:none}.wkm-say{font-size:17px}}
.wkm.sm .wkm-say{font-size:14.5px}.wkm.sm .wkm-q,.wkm.sm .wkm-f,.wkm.sm .wkm-k{display:none}`;
const store={get(k){try{return localStorage.getItem(k)||'';}catch(e){return '';}},set(k,v){try{localStorage.setItem(k,v);}catch(e){}}};
const SORT=[['pct','Biggest move',(a,b)=>b.pct-a.pct],['more','More than usual',(a,b)=>b.x-a.x],['less','Less than usual',(a,b)=>a.x-b.x],['az','A to Z',(a,b)=>a.t<b.t?-1:1]];
const times=x=>nf(x,x<10?1:0)+'x usual';
const MANY=15;let all=false;
function draw(el,b,p){
  let k=store.get('rt_week_sort');if(!SORT.some(s=>s[0]===k))k='pct';
  const most=Math.max(...b.rows.map(r=>Math.max(r.pct,r.usual))),w=v=>Math.max(1.5,Math.min(100,v/most*100)).toFixed(1),R=b.rows.slice().sort(SORT.find(s=>s[0]===k)[2]);
  const top=b.rows.find(r=>r.t==='SPY')||R[0];
  el.innerHTML=`<div class="wkm${p.desk?' sm':''}"><p class="wkm-say">${b.old?`These are the numbers until ${esc(b.week)}. New ones have not come in yet.`:`Until ${esc(b.week)}, options price in a move of about ${nf(top.pct,1)}%, up or down, for ${esc(top.t==='SPY'?'the S&P 500':top.name||top.t)}. In the last year it usually stayed within ${nf(top.usual,1)}% over the same time.`}</p>
   <p class="wkm-q">Both numbers mean the same thing: two times in three the stock stays inside. Tap one to see what a single option costs and needs.</p>
   <div class="tabs" role="group" aria-label="Order">${SORT.map(s=>`<span class="tab${s[0]===k?' on':''}" role="button" tabindex="0" aria-pressed="${s[0]===k}" data-sort="${s[0]}">${s[1]}</span>`).join('')}</div>
   <div class="wkm-k"><span><i></i>What options price in</span><span><u></u>What it usually does</span></div>
   <div class="wkm-r wkm-h" aria-hidden="true"><span>Stock</span><span></span><span class="v1">Priced in</span><span class="v2">Against usual</span><span class="v2">Went further before</span></div>
   ${(all||innerWidth>820?R:R.slice(0,MANY)).map(r=>`<button type="button" class="wkm-r" data-run="${esc(r.t)} OPTION ${esc(b.exp)}" aria-label="${esc(r.t)}: options price ${nf(r.pct,1)} percent, usual ${nf(r.usual,1)} percent"><span style="min-width:0"><b>${esc(r.t)}</b><small>${r.earn?`Reports ${esc(r.earn)}`:esc(r.name||'')}</small></span><span class="wkm-b" aria-hidden="true"><i style="width:${w(r.pct)}%"></i><u style="left:${w(r.usual)}%"></u></span><span class="v1">\u00b1${nf(r.pct,1)}%</span><span class="v2">${times(r.x)}</span><span class="v2 v3"><em>went further </em>${r.over} of 100 times</span></button>`).join('')}${all||innerWidth>820||R.length<=MANY?'':`<div class="tabs" style="margin-top:14px"><span class="tab" role="button" tabindex="0" data-all="1">Show all ${R.length}</span></div>`}
   <p class="wkm-f">Options usually price in a little more than what then happens, that is what the people who sell them live from. When a company reports in that time, a lot more than usual is normal. Less than usual does not make an option a good buy: calm weeks often follow each other.</p></div>`;
  el.firstElementChild.addEventListener('click',e=>{if(e.target.closest('[data-all]')){all=true;return draw(el,b,p);}const s=e.target.closest('[data-sort]');if(!s||s.classList.contains('on'))return;store.set('rt_week_sort',s.dataset.sort);draw(el,b,p);});
}
window.RTX.week=(el,b,p)=>{RTX.css('week',CSS);el.style.width='100%';draw(el,b,p);return {update(nb){b=nb;draw(el,b,p);}};};
})();
