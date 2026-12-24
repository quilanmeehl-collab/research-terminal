// How far it goes (rt_reach.py): where the move that is running now stands, the chance of the next prices, and stop against target.
(()=>{
const CSS=`
.rch{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums;--rch-line:#64b5ff}
body.paper .rch{--rch-line:#1668c4}
.rch-top{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;margin-bottom:16px}
.rch-top .tabs{margin:0}.rch-top .tab{justify-content:center;text-align:center}
.rch-top .rch-sz{margin-left:auto;align-items:center}.rch-sz>small{font-size:12.5px;color:var(--dim);margin-right:4px}
.rch-say{font-size:18px;line-height:1.5;margin:0 0 6px;color:var(--text);max-width:64ch;text-wrap:pretty}
.rch-sub{font-size:13.5px;line-height:1.5;margin:0 0 22px;color:var(--dim);max-width:72ch;text-wrap:pretty}.rch-sub b{color:var(--text);font-weight:600}
.rch h3{font-size:15px;font-weight:650;margin:0 0 4px;color:var(--text)}
.rch-hd{display:flex;justify-content:space-between;gap:12px;font-size:12px;color:var(--dim);margin:0 0 6px}
.rch-main{display:grid;grid-template-columns:minmax(0,1fr);gap:26px}
.rch-row{display:grid;grid-template-columns:minmax(74px,auto) minmax(0,1fr) 44px minmax(58px,auto);gap:12px;align-items:center;min-height:38px;font-size:13px;color:var(--dim)}
.rch-row b{font-size:14.5px;font-weight:600;color:var(--text)}.rch-row strong{font-size:14px;font-weight:650;color:var(--text);text-align:right}
.rch-row span:last-child{text-align:right;font-size:12px}
.rch-bar{height:8px;border-radius:9px;background:color-mix(in srgb,var(--text) 10%,transparent);overflow:hidden}
.rch-bar i{display:block;height:100%;border-radius:9px;background:color-mix(in srgb,var(--text) 72%,transparent)}
.rch-low .rch-bar i{background:color-mix(in srgb,var(--text) 38%,transparent)}.rch-low .rch-row{min-height:32px}.rch-low b{font-weight:500}
.rch-turn{margin:12px 0 16px;padding:11px 14px;border-left:3px solid var(--rch-line);background:color-mix(in srgb,var(--rch-line) 9%,transparent);border-radius:0 10px 10px 0;font-size:13px;line-height:1.5;color:var(--body,var(--text))}
.rch-turn b{color:var(--text);font-weight:650}
.rch-cv{height:300px;position:relative}
.rch-key{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:8px;font-size:12px;color:var(--dim);line-height:1.45}
.rch-key u{display:inline-block;width:16px;height:0;border-top:2px solid var(--rch-line);vertical-align:middle;margin-right:6px}
.rch-sec{border-top:1px solid var(--line);margin-top:26px;padding-top:20px}
.rch-two{display:grid;grid-template-columns:minmax(0,1fr);gap:22px}
.rch-tb{border-collapse:collapse;width:100%;max-width:460px;font-size:13.5px;margin:8px 0 10px}
.rch-tb td,.rch-tb th{background:none;padding:8px 0 8px 10px;text-align:right;border-bottom:1px solid var(--line);font-weight:500;color:var(--text)}
.rch-tb th{font-weight:500;color:var(--dim);font-size:12.5px;text-align:left;padding-left:0}.rch-tb thead th{text-align:right;padding-left:10px}.rch-tb thead th:first-child{text-align:left;padding-left:0}
.rch-tb tr.on td{font-weight:700}.rch-tb tr.on td:first-child::after{content:" \\2190 yours";font-weight:500;font-size:11.5px;color:var(--dim)}
.rch-t{font-size:13.5px;line-height:1.55;color:var(--body,var(--text));margin:0 0 10px;max-width:70ch;text-wrap:pretty}.rch-t b{color:var(--text);font-weight:600}
.rch-q{font-size:12.5px;line-height:1.5;color:var(--dim);margin:0 0 6px;max-width:74ch}
.rch-was{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 14px;padding:9px 0;border-bottom:1px solid var(--line);font-size:13.5px;color:var(--text)}.rch-was:last-child{border:0}
.rch-was small{font-size:12px;color:var(--dim)}.rch-was small:last-child,.rch-was span:nth-child(2){text-align:right}
.rch-in{display:grid;grid-template-columns:repeat(2,minmax(0,200px));gap:12px;margin-bottom:12px}
.rch-in label{display:flex;flex-direction:column;justify-content:flex-end;gap:5px;font-size:12.5px;color:var(--dim)}
.rch-in input{width:100%;min-width:0;box-sizing:border-box;height:44px;border-radius:11px;border:1px solid var(--line);background:color-mix(in srgb,var(--bg,#000) 45%,transparent);color:var(--text);font-family:inherit;font-weight:600;font-size:16px;padding:0 12px;outline:none}
.rch-in input:focus{border-color:color-mix(in srgb,var(--text) 55%,transparent)}
.rch-chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:12.5px;color:var(--dim);margin-bottom:20px}
.rch-chip{display:inline-flex;align-items:center;min-height:32px;padding:0 13px;border-radius:999px;border:1px solid var(--line);font:inherit;font-size:12.5px;background:none;color:var(--text);cursor:pointer}
.rch-chip.on{border-color:var(--text)}
.rch-vs{display:grid;gap:14px;max-width:560px;margin:0 0 16px}
.rch-vs>div{display:grid;grid-template-columns:92px minmax(0,1fr) 62px;gap:12px;align-items:center;font-size:13.5px;color:var(--body,var(--text))}
.rch-vs strong{font-size:20px;font-weight:700;text-align:right;color:var(--text)}
.rch-gauge{position:relative;height:12px;border-radius:9px;background:color-mix(in srgb,var(--text) 10%,transparent)}
.rch-gauge i{position:absolute;left:0;top:0;bottom:0;border-radius:9px;background:color-mix(in srgb,var(--text) 72%,transparent)}
.rch-gauge u{position:absolute;top:-5px;bottom:-5px;width:2px;background:var(--rch-line);border-radius:2px}
.rch-need{display:grid;grid-template-columns:92px minmax(0,1fr) 62px;gap:12px;max-width:560px;font-size:12px;color:var(--dim);margin:-6px 0 16px}
.rch-need span{position:relative;height:16px}.rch-need em{position:absolute;font-style:normal;white-space:nowrap;transform:translateX(-50%)}
.rch-busy{opacity:.45;transition:opacity .15s}
@container (min-width:700px){
 .rch-main{grid-template-columns:minmax(330px,400px) minmax(0,1fr);gap:34px}.rch-cv{height:430px}
 .rch-two{grid-template-columns:repeat(2,minmax(0,1fr));gap:40px}
}
@media (max-width:820px){
 .rch-say{font-size:17px}.rch-top .tab{min-height:44px;min-width:64px}.rch-row{min-height:44px}.rch-low .rch-row{min-height:36px}.rch-chip{min-height:44px;padding:0 16px}
 .rch-top .tabs{width:100%;margin-left:0}.rch-top .tab{flex:1 1 0}.rch-sz>small{display:none}.rch-sz .tab{text-transform:capitalize}
}
.rch.sm .rch-say{font-size:14.5px;line-height:1.45}.rch.sm .rch-sub{font-size:12.5px;margin-bottom:14px}.rch.sm .rch-top{margin-bottom:10px}.rch.sm .rch-row{min-height:29px}.rch.sm .rch-cv{height:230px}.rch.sm .rch-sec{display:none}
@container (max-width:330px){.rch.sm .rch-row{grid-template-columns:auto minmax(0,1fr) 40px}.rch.sm .rch-row span:last-child{display:none}}
@media (prefers-reduced-motion:reduce){.rch-busy{transition:none}}`;

const store={get(k){try{return localStorage.getItem(k)||'';}catch(e){return '';}},set(k,v){try{localStorage.setItem(k,v);}catch(e){}}};
const px=(v,b)=>nf(v,b.dp);
// a distance: points for futures and indexes, dollars for what is priced in dollars
const far=(v,b,dp)=>{const n=nf(v,dp==null?(b.kind==='future'||b.kind==='index'?(v<10?2:v<200&&v%1?1:0):v<1&&b.dp>2?4:2):dp);return b.kind==='future'||b.kind==='index'?n+' points':'$'+n;};
const pts=(v,b)=>b.kind==='future'||b.kind==='index'?nf(v,v<10?2:v<200&&v%1?1:0):'$'+nf(v,v<1&&b.dp>2?4:2);
const of=v=>nf(v,0)+' of 100';
const nm=b=>b.t.replace(/=F$|^\^|-USD$/g,'');

function head(S){
  const b=S.b;
  S.top.innerHTML=`<div class="tabs" role="tablist">${['Moves','Stop and target'].map(v=>`<span class="tab${v===b.view?' on':''}" role="button" tabindex="0" data-view="${v}">${v}</span>`).join('')}</div>`
   +(b.view==='Moves'?`<div class="tabs rch-sz" aria-label="Size of the move"><small>Moves that are</small>${b.sizes.map(s=>`<span class="tab${s===b.size?' on':''}" role="button" tabindex="0" data-size="${s}">${s.toLowerCase()}</span>`).join('')}</div>`:'');
}

function moves(S){
  const b=S.b,up=b.d>0,L=b.levels.filter(x=>!x.got),away=(v)=>{const d=v-b.last;return (d>0?'+':d<0?'\u2212':'')+pts(Math.abs(d),b);};
  const row=(x,ch)=>`<div class="rch-row"><b>${px(x.v,b)}</b><span class="rch-bar" aria-hidden="true"><i style="width:${ch==null?0:Math.max(1.5,ch)}%"></i></span><strong>${ch==null?'':ch<1?'<1%':nf(ch,0)+'%'}</strong><span>${away(x.v)}</span></div>`;
  S.say.textContent=`${nm(b)} has been going ${up?'up':'down'} since ${b.since}, from ${px(b.from,b)}. It has come ${far(b.gone,b)} so far, further than ${of(b.beat)} past moves of this size.`;
  S.sub.innerHTML=`A move of this size turns by at least <b>${far(b.z,b)}</b> (${nf(b.zpct,1)}%), ${esc(b.words)}, and usually lasts about <b>${esc(b.lasts)}</b>.`;
  let h='';
  if(!L.length||!b.many)h+=`<h3>Next prices</h3><p class="rch-t">It has gone further than ${of(b.beat)} past moves. Too few went this far to give an honest chance for more.</p>`;
  else h+=`<h3>Next prices ${up?'up':'down'}</h3><div class="rch-hd"><span>Price</span><span>Chance from here, before it turns</span></div>${L.map(x=>row(x,x.now)).join('')}`;
  h+=`<div class="rch-turn">${b.under?`The price is ${up?'below':'above'} the turn line now. `:''}The move is over when a ${esc(b.iv)} candle closes ${up?'below':'above'} <b>${px(b.turn,b)}</b>${b.under?'':`, ${pts(Math.abs(b.last-b.turn),b)} away`}. ${b.under?'':`The chance that it goes past its best price (${px(b.best,b)}) before that: <b>${nf(b.again,0)}%</b>.`}</div>`;
  h+=`<div class="rch-low"><h3>If it turns there</h3><div class="rch-hd"><span>Price</span><span>Chance after a turn</span></div>${b.after.map(x=>row(x,x.p)).join('')}</div>`;
  S.list.innerHTML=h;S.at.textContent='Price from '+b.at+' New York';
  const said=b.said.map(v=>`<td>${v}</td>`).join('');
  S.proof.innerHTML=`<div><h3>Does it hold up?</h3>${b.tested>=30?`<table class="rch-tb"><tbody><tr><th>This page said</th>${said}</tr><tr><th>It happened</th>${b.came.map(v=>`<td>${nf(v,0)}</td>`).join('')}</tr></tbody></table>
   <p class="rch-t">Of 100 moves, how many got to each price. ${nf(b.tested,0)} past moves of ${esc(nm(b))} since ${esc(day(b.span[0]))}, each one checked with only what was known before it.</p>`:`<p class="rch-t">${esc(nm(b))} has too few past moves of this size to check it on its own (${b.n}).</p>`}
   <p class="rch-q">The way of counting was also tried on ${nf(b.long.n,0)} moves of the Nasdaq 100, the S&amp;P 500, gold and oil from 2012 to 2020. It said ${b.long.said.join(', ')} of 100, and ${b.long.came.map(v=>nf(v,0)).join(', ')} came.</p></div>
  <div><h3>How to read it</h3><p class="rch-t"><b>How far, not which way.</b> We also let a coin decide the direction of every past candle. Those made-up moves get to the 20% level ${of(b.coin.far)} times${Math.abs(b.coin.far-20)<=4?', about as often as the real ones. So these prices are good for a target or a stop, not for guessing the direction.':b.coin.far<20?', less often than the real ones. Moves here ran a little further than chance alone.':', more often than the real ones. Moves here ran a little shorter than chance alone.'}</p>
   ${b.more.n>=20?`<p class="rch-t"><b>Far does not mean finished.</b> At the start, ${of(b.more.start)} moves go on for ${far(b.z,b)} or more. Of the ones already past the 20% level, ${nf(b.more.far,0)} of 100 went on for that much again.</p>`:'<p class="rch-t"><b>Far does not mean finished.</b> In the long test a move that was already past the 20% level went on just as often as a fresh one.</p>'}
   ${b.own?'<p class="rch-q">Moves this long go further up than down, so each direction is counted for itself.</p>':''}</div>`;
  S.was.innerHTML=`<h3>The last ones</h3>${b.recent.map(r=>`<div class="rch-was"><span>${r.d>0?'Up':'Down'} ${r.by<b.z*.03?'and turned right back':far(r.by,b)}</span><span>${r.by<b.z*.03?'':nf(r.pct,1)+'%'}</span><small>Took ${esc(r.took)}, over by ${esc(r.at)}</small><small>further than ${of(r.beat)}</small></div>`).join('')}`;
  chart(S);
}
const day=d=>new Date(d+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'});

function lines(S){
  const b=S.b;S.pl.forEach(l=>S.ser.removePriceLine(l));S.pl=[];
  const light=document.body.classList.contains('paper'),add=(v,title,dim)=>S.pl.push(S.ser.createPriceLine({price:v,color:dim?css('--dim'):css('--text'),lineWidth:1,lineStyle:dim?1:2,axisLabelVisible:!dim,axisLabelColor:light?'#dfe3ea':'#323949',axisLabelTextColor:light?'#111':'#fff',title}));
  if(b.many)b.levels.filter(x=>!x.got&&x.now!=null).slice(0,S.sm?2:4).forEach(x=>add(x.v,(x.now<1?'<1':x.now)+'%',false));
  b.after.slice(1,3).forEach(x=>add(x.v,'',true));
}
async function chart(S){
  if(S.ch){if(S.drawn!==S.b.size){S.touched=false;S.ch.applyOptions({timeScale:{timeVisible:S.b.size!=='Long'}});}S.drawn=S.b.size;
    S.ser.setData(S.b.bars.map(bar));S.turn.setData(steps(S.b));marks(S);lines(S);if(!S.touched)S.ch.timeScale().fitContent();return;}
  if(S.making)return;S.making=true;
  try{await lib('lw');}catch(e){S.cv.style.height='auto';S.cv.innerHTML='<p class="rch-q">The chart did not load. Check your connection and tap Refresh.</p>';S.making=false;return;}
  S.making=false;if(!S.cv.isConnected)return;
  const LW=window.LightweightCharts,c=getComputedStyle(S.root).getPropertyValue('--rch-line').trim();
  const ch=LW.createChart(S.cv,{autoSize:true,layout:{background:{type:'solid',color:'transparent'},textColor:css('--dim'),fontFamily:css('--font')||'Segoe UI,Arial,sans-serif',fontSize:11,attributionLogo:false},
    grid:{vertLines:{visible:false},horzLines:{color:css('--grid')}},rightPriceScale:{borderVisible:false,scaleMargins:{top:.06,bottom:.06}},
    timeScale:{borderColor:css('--line'),timeVisible:S.b.size!=='Long',secondsVisible:false,rightOffset:3},crosshair:{mode:0},
    handleScroll:{mouseWheel:false,pressedMouseMove:true,horzTouchDrag:true,vertTouchDrag:false},handleScale:{mouseWheel:false,pinch:true}});
  // the next two prices are kept in view, a far one would squash the candles
  const ser=ch.addSeries(LW.CandlestickSeries,{upColor:css('--up'),downColor:css('--dn'),borderVisible:false,wickUpColor:css('--up'),wickDownColor:css('--dn'),priceLineVisible:false,priceFormat:{type:'price',precision:S.b.dp,minMove:S.b.dp>2?.0001:.01},
    autoscaleInfoProvider:orig=>{const r=orig();if(!r)return r;let {minValue:lo,maxValue:hi}=r.priceRange;const room=(hi-lo)*.35;
      [...S.b.levels.filter(x=>!x.got),...S.b.after.slice(1,2)].forEach(x=>{if(x.v>lo-room&&x.v<hi+room){lo=Math.min(lo,x.v);hi=Math.max(hi,x.v);}});return {priceRange:{minValue:lo,maxValue:hi}};}});
  const turn=ch.addSeries(LW.LineSeries,{color:c,lineWidth:2,lineType:1,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
  Object.assign(S,{ch,ser,turn,pl:[],drawn:S.b.size});
  ser.setData(S.b.bars.map(bar));turn.setData(steps(S.b));S.mk=LW.createSeriesMarkers?LW.createSeriesMarkers(ser,[]):null;marks(S);lines(S);ch.timeScale().fitContent();
  requestAnimationFrame(()=>requestAnimationFrame(()=>ch.timeScale().fitContent()));
  ['pointerdown','touchstart'].forEach(e=>S.cv.addEventListener(e,()=>{S.touched=true;},{passive:true}));
  S.cv.addEventListener('dblclick',()=>{S.touched=false;ch.timeScale().fitContent();});
  let w=S.cv.clientWidth;new ResizeObserver(()=>{const n=S.cv.clientWidth;if(Math.abs(n-w)<3||!n)return;w=n;if(!S.touched)requestAnimationFrame(()=>ch.timeScale().fitContent());}).observe(S.cv);
}
const bar=r=>({time:r[0],open:r[1],high:r[2],low:r[3],close:r[4]});
// the line jumps to the other side at a turn: a gap there reads better than a long upright stroke
function steps(b){const out=[];b.line.forEach((r,i)=>{const w=b.line[i-1];out.push(w&&w[2]!==r[2]?{time:r[0],value:r[1],color:'transparent'}:{time:r[0],value:r[1]});});return out;}
function marks(S){if(!S.mk)return;const have=new Set(S.b.bars.map(r=>r[0]));S.mk.setMarkers(S.b.turns.filter(t=>have.has(t[0])).slice(S.sm?-6:-40).map(([time,d])=>({time,position:d>0?'belowBar':'aboveBar',shape:d>0?'arrowUp':'arrowDown',color:css(d>0?'--up':'--dn'),size:.8})));}

function stops(S){
  const b=S.b,unit=b.kind==='future'||b.kind==='index'?'points':'dollars';
  if(document.activeElement!==S.fs)S.fs.value=String(b.stop);if(document.activeElement!==S.ft)S.ft.value=String(b.target);
  const r=b.target/b.stop;
  S.chips.innerHTML='Target as times the stop:'+[1,1.5,2,3].map(k=>`<button type="button" class="rch-chip${Math.abs(r-k)<.01?' on':''}" data-k="${k}">${k}</button>`).join('');
  const g=(name,v)=>`<div><span>${name}</span><span class="rch-gauge" role="img" aria-label="${name}: target first ${v==null?'unknown':nf(v,0)+' of 100'}, needed ${nf(b.need,0)}"><i style="width:${v||0}%"></i><u style="left:${b.need}%"></u></span><strong>${v==null?'n/a':nf(v,0)+'%'}</strong></div>`;
  const edge=Math.min(82,Math.max(18,b.need));
  let h=`<p class="rch-say">${esc(nm(b))} hit the target before the stop ${of(b.up)} times for a trade up, and ${of(b.down)} times for a trade down.</p>
   <p class="rch-sub">Getting in at any moment of the last ${b.days} trading days, with the target ${far(b.target,b)} away and the stop ${far(b.stop,b)}. To break even you need <b>${nf(b.need,0)} of 100</b>, before costs. One of the two was usually touched within about <b>${esc(b.lasts)}</b>. A normal day is ${far(b.day,b)} from low to high.</p>
   <div class="rch-vs">${g('Trade up',b.up)}${g('Trade down',b.down)}</div><div class="rch-need"><span></span><span><em style="left:${edge}%">needed: ${nf(b.need,0)}%</em></span><span></span></div>`;
  if(b.left>8)h+=`<p class="rch-q">${b.left} of 100 starts had not touched either one by today. Smaller distances give a better count.</p>`;
  h+=`<div class="rch-sec rch-two"><div><h3>The same stop, other targets</h3><table class="rch-tb"><thead><tr><th>Target</th><th>Needed</th><th>Up</th><th>Down</th></tr></thead><tbody>${b.rows.map(x=>`<tr class="${x.mine?'on':''}"><td style="text-align:left;padding-left:0">${far(x.target,b)}</td><td>${nf(x.need,0)}%</td><td>${x.up==null?'n/a':nf(x.up,0)+'%'}</td><td>${x.down==null?'n/a':nf(x.down,0)+'%'}</td></tr>`).join('')}</tbody></table></div>
   <div><h3>How to read it</h3><p class="rch-t">A target further away is hit less often, a closer one more often, and it comes out about even. So where you put the stop and the target does not make money by itself. Your reason for getting in has to lift the number above the line.</p>
   ${b.point?`<p class="rch-t">At this stop one ${esc(b.point.root)} contract risks <b>$${nf(b.stop*b.point.mult,0)}</b>${b.point.micro?`, one ${esc(b.point.micro)} <b>$${nf(b.stop*b.point.micro_mult,0)}</b>`:''}, before fees.</p>`:''}
   <p class="rch-q">Counted from every 15 minutes, ${nf(b.n,0)} starts. They overlap, and these ${b.days} days had a direction of their own, so read a few points of difference between up and down as luck. When both were touched within the same five minutes it counts as the stop.${b.kind==='stock'?' Regular hours only: overnight the price can jump past a stop.':''}</p></div></div>`;
  S.res.innerHTML=h;
}

window.RTX.reach=(el,b,p)=>{
  RTX.css('reach',CSS);el.style.width='100%';
  const kept=store.get('rt_reach_size');
  if(b.view==='Moves'){if(b.asked)store.set('rt_reach_size',b.size);
    else if(kept&&kept!==b.size&&b.sizes.includes(kept)){p.params.size=kept;setTimeout(()=>load(p),0);el.innerHTML='<div class="sk big"></div>';return {update(){}};}}
  const M=b.view==='Moves';
  el.innerHTML=`<div class="rch${p.desk?' sm':''}"><div class="rch-top"></div>${M?`<p class="rch-say"></p><p class="rch-sub"></p>
   <div class="rch-main"><section class="rch-list" aria-label="Next prices"></section><section aria-label="Price chart"><div class="rch-cv"></div><div class="rch-key"><span><u></u>Turn line: a close past it ends the move</span><span>Dashed: the next prices</span><span>Dotted: after a turn</span><span class="rch-at"></span></div></section></div>
   <div class="rch-sec rch-two rch-proof"></div><div class="rch-sec rch-last"></div>`
  :`<div class="rch-in"><label>Stop, distance from your entry<input data-f="stop" inputmode="decimal" autocomplete="off"></label><label>Target, distance from your entry<input data-f="target" inputmode="decimal" autocomplete="off"></label></div><div class="rch-chips"></div><div class="rch-res" aria-live="polite"></div>`}</div>`;
  const q=s=>el.querySelector(s),S={b,sm:!!p.desk,root:q('.rch'),top:q('.rch-top'),say:q('.rch-say'),sub:q('.rch-sub'),list:q('.rch-list'),cv:q('.rch-cv'),at:q('.rch-at'),proof:q('.rch-proof'),was:q('.rch-last'),
    fs:q('[data-f=stop]'),ft:q('[data-f=target]'),chips:q('.rch-chips'),res:q('.rch-res'),pl:[]};
  const draw=()=>{head(S);M?moves(S):stops(S);};
  draw();
  const num=x=>{const v=parseFloat(String(x).replace(/[$,\s]/g,''));return v>0?v:null;};
  let wait=0,ask=0;
  const count=async()=>{const st=num(S.fs.value),tg=num(S.ft.value);if(!st||!tg)return;const me=++ask;S.res.classList.add('rch-busy');
    let d;try{d=await call('reach',{t:b.t,view:'Stop and target',stop:st,target:tg});}catch(e){d=null;}
    if(me!==ask||!el.isConnected)return;S.res.classList.remove('rch-busy');
    const x=d&&d.blocks&&d.blocks[0];
    if(!x){S.res.innerHTML=`<p class="rch-t">${esc(d&&d.error?String(d.error).replace(/^ValueError: /,''):'That did not work just now. Try again in a moment.')}</p>`;return;}
    p.params.stop=st;p.params.target=tg;S.b=x;stops(S);};
  const soon=()=>{clearTimeout(wait);wait=setTimeout(count,450);};
  const go=t=>{if(t.dataset.view&&t.dataset.view!==S.b.view){p.params.view=t.dataset.view;load(p);}else if(t.dataset.size&&t.dataset.size!==S.b.size){p.params.size=t.dataset.size;store.set('rt_reach_size',t.dataset.size);load(p);}};
  S.root.addEventListener('click',e=>{const t=e.target.closest('[data-view],[data-size]');if(t)return go(t);
    const k=e.target.closest('[data-k]');if(k){const st=num(S.fs.value);if(st){S.ft.value=String(+(st*+k.dataset.k).toPrecision(8));count();}}});
  S.root.addEventListener('input',e=>{if(e.target===S.fs||e.target===S.ft)soon();});
  S.root.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.target===S.fs||e.target===S.ft)){clearTimeout(wait);count();}});
  // the other view has another shape, so it starts over
  return {update(nb){if(nb.view===S.b.view){S.b=nb;draw();}else{if(S.ch)S.ch.remove();el._x=window.RTX.reach(el,nb,p);}}};
};
})();
