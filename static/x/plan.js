// Game plan page (rt_plan.py): the price ladder, a chart with the same levels, how far it moves, what is coming up, and position size.
(()=>{
const CSS=`
.gpl{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums;--gpl-price:var(--text);--gpl-average:#64b5ff;--gpl-options:#c49bff}
body.paper .gpl{--gpl-average:#1668c4;--gpl-options:#7b46c4}
.gpl-grid{display:grid;grid-template-columns:minmax(0,1fr);grid-template-areas:"top" "say" "lad" "far" "up" "size" "chart" "foot";row-gap:26px}
.gpl-top{grid-area:top;display:flex;align-items:center;justify-content:space-between;gap:8px 16px;flex-wrap:wrap;margin-bottom:-10px}
.gpl-top .tabs{margin:0}.gpl-top .tab{min-width:72px;justify-content:center;text-align:center}
.gpl-when{font-size:12.5px;color:var(--dim)}.gpl-when b{color:var(--text);font-weight:600;margin-right:8px}.gpl-when span{display:inline-block}
.gpl-say{grid-area:say;font-size:18px;line-height:1.5;margin:0;color:var(--text);max-width:62ch;text-wrap:pretty}
.gpl h3{font-size:15px;font-weight:650;margin:0 0 10px;color:var(--text)}
.gpl-lad{grid-area:lad;min-width:0}
.gpl-stage{position:relative}
.gpl-stage svg{position:absolute;left:0;top:0;overflow:visible;pointer-events:none}
.gpl-band{fill:color-mix(in srgb,var(--gpl-options) 13%,transparent)}
.gpl-rail{stroke:var(--line);stroke-width:2}.gpl-lead{stroke:color-mix(in srgb,var(--text) 24%,transparent);fill:none}
.gpl-brk{stroke:var(--dim);stroke-width:1.5}
.gpl-row{position:absolute;left:38px;right:0;height:30px;display:grid;grid-template-columns:minmax(0,1fr) auto 54px;align-items:center;gap:10px;padding:0 8px;border:0;border-radius:9px;background:none;color:var(--body,var(--text));font:inherit;font-size:13px;text-align:left;cursor:pointer;transition:top .3s ease,background-color .15s}
.gpl-row b{font-weight:600;color:var(--text);font-size:13.5px}.gpl-row i{font-style:normal;color:var(--dim);font-size:12px;text-align:right}
.gpl-nm{line-height:1.15;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical}
.gpl-row.on{background:color-mix(in srgb,var(--text) 11%,transparent)}
.gpl-row.stop .gpl-nm::after{content:"your stop";margin-left:8px;font-size:11px;border:1px solid color-mix(in srgb,var(--text) 45%,transparent);border-radius:999px;padding:0 6px;color:var(--text)}
.gpl-now{position:absolute;left:38px;right:0;height:30px;display:grid;grid-template-columns:minmax(0,1fr) auto 54px;align-items:center;gap:10px;padding:0 8px;border-radius:999px;background:var(--text);color:var(--bg,#000);font-size:13px;font-weight:600;transition:top .3s ease}
.gpl-now b{font-size:16px;font-weight:750}
.gpl-key{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:10px;font-size:12px;color:var(--dim)}
.gpl-key span{display:inline-flex;align-items:center;gap:6px}.gpl-key u{width:8px;height:8px;border-radius:50%;text-decoration:none}
.gpl-key .band{width:14px;height:10px;border-radius:3px;background:color-mix(in srgb,var(--gpl-options) 30%,transparent)}
.gpl-info{margin-top:10px;min-height:66px;border-top:1px solid var(--line);padding-top:10px;font-size:13px;line-height:1.45;color:var(--dim);display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.gpl-info b{display:block;color:var(--text);font-weight:600}
.gpl-info .mini,.gpl-chip{flex:none;cursor:pointer;font-family:inherit;background:none;color:var(--text)}
.gpl .mini:hover{color:var(--text);border-color:color-mix(in srgb,var(--text) 45%,transparent)}
.gpl-chart{grid-area:chart;min-width:0}
.gpl-cv{height:300px;position:relative}
.gpl-hint{font-size:12px;color:var(--dim);margin-top:6px}
.gpl-far{grid-area:far;border-top:1px solid var(--line);padding-top:18px}
.gpl-lede{margin:-4px 0 14px;font-size:13.5px;line-height:1.5;color:var(--body,var(--text));max-width:70ch}
.gpl-stats{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
.gpl-stat small{display:block;font-size:12.5px;color:var(--dim);line-height:1.45}
.gpl-stat strong{display:block;font-size:24px;font-weight:700;color:var(--text);margin:2px 0;letter-spacing:-.01em}
.gpl-stat strong em{font-style:normal;font-size:14px;font-weight:500;color:var(--dim);margin-left:8px;letter-spacing:0}
.gpl-meter{height:6px;border-radius:9px;background:color-mix(in srgb,var(--text) 12%,transparent);margin:8px 0 4px;max-width:220px;overflow:hidden}
.gpl-meter i{display:block;height:100%;background:var(--text);border-radius:9px}
.gpl-up{grid-area:up;border-top:1px solid var(--line);padding-top:18px;min-width:0}
.gpl-ev{display:grid;grid-template-columns:86px minmax(0,1fr);gap:12px;align-items:center;width:100%;min-height:44px;padding:6px 0;border:0;border-bottom:1px solid var(--line);background:none;color:inherit;font:inherit;text-align:left}
.gpl-ev:last-of-type{border-bottom:0}button.gpl-ev{cursor:pointer}
.gpl-ev>span:first-child{font-size:12px;color:var(--dim);line-height:1.35}.gpl-ev>span:first-child b{display:block;color:var(--text);font-weight:600;font-size:12.5px}
.gpl-ev .w{font-size:13.5px;color:var(--text);line-height:1.35}.gpl-ev .w small{display:block;color:var(--dim);font-size:12px}
.gpl-ev.gone{opacity:.5}
.gpl-ern{border:1.5px solid color-mix(in srgb,var(--text) 55%,transparent);border-radius:12px;padding:10px 12px;margin-bottom:8px;cursor:pointer;line-height:1.45;font-size:13px;color:var(--dim)}
.gpl-ern b{display:block;color:var(--text);font-size:14.5px}
.gpl-quiet{font-size:12.5px;color:var(--dim);line-height:1.5;margin:8px 0 0}
.gpl-size{grid-area:size;border-top:1px solid var(--line);padding-top:18px;min-width:0}
.gpl-in{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.gpl-in label{display:flex;flex-direction:column;justify-content:flex-end;gap:5px;font-size:12.5px;color:var(--dim)}
.gpl-in input{width:100%;min-width:0;box-sizing:border-box;height:44px;border-radius:11px;border:1px solid var(--line);background:color-mix(in srgb,var(--bg,#000) 45%,transparent);color:var(--text);font-family:inherit;font-weight:600;font-size:16px;padding:0 12px;outline:none}
.gpl-in input:focus{border-color:color-mix(in srgb,var(--text) 55%,transparent)}
.gpl-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px;align-items:center;font-size:12px;color:var(--dim)}
.gpl-chip{display:inline-flex;align-items:center;gap:6px;min-height:30px;padding:0 11px;border-radius:999px;border:1px solid var(--line);font-size:12px}
.gpl-chip.on{border-color:var(--text)}
.gpl-out{margin-top:14px;font-size:13px;line-height:1.55;color:var(--dim);min-height:64px}
.gpl-out strong{display:block;font-size:24px;font-weight:700;color:var(--text);line-height:1.3}
.gpl-foot{grid-area:foot}
.gpl-foot p{margin:0 0 4px;font-size:12.5px;color:var(--dim)}
@media (min-width:821px){.gpl-grid{grid-template-areas:"top" "say" "lad" "chart" "far" "up" "size" "foot"}}
@container (min-width:620px){
 .gpl-grid{grid-template-columns:repeat(2,minmax(0,1fr));column-gap:28px;grid-template-areas:"top top" "say say" "lad chart" "far far" "up size" "foot foot"}
 .gpl-cv{height:var(--plh,440px)}
 .gpl-stats{grid-template-columns:repeat(auto-fit,minmax(170px,1fr))}
}
@container (min-width:900px){.gpl-grid{grid-template-columns:minmax(380px,440px) minmax(0,1fr)}}
@media (max-width:820px){
 .gpl-say{font-size:17px}.gpl-row,.gpl-now{height:44px;left:32px}.gpl-row{grid-template-columns:minmax(0,1fr) auto 50px;gap:8px}
 .gpl-now{height:40px}.gpl-chip,.gpl-info .mini{min-height:44px;font-size:13px}.gpl-top .tab{min-height:44px;min-width:96px}
}
.gpl.sm .gpl-grid{row-gap:14px}.gpl.sm .gpl-top{margin-bottom:-4px}.gpl.sm .gpl-say{font-size:14px;line-height:1.45}.gpl.sm .gpl-row{height:26px;font-size:12.5px}.gpl.sm .gpl-row b{font-size:13px}.gpl.sm .gpl-now{height:27px}.gpl.sm .gpl-now b{font-size:14.5px}.gpl.sm .gpl-info{min-height:52px}
@container (max-width:300px){.gpl.sm .gpl-row,.gpl.sm .gpl-now{grid-template-columns:minmax(0,1fr) auto}.gpl.sm .gpl-row i,.gpl.sm .gpl-now>span:last-child{display:none}.gpl.sm .gpl-nm{-webkit-line-clamp:1}.gpl.sm .gpl-now>span{white-space:nowrap}}
@media (prefers-reduced-motion:reduce){.gpl-row,.gpl-now{transition:none}}`;

const POS=k=>k==='WEEK'?'week':'day';
const store={get(k){try{return localStorage.getItem(k)||'';}catch(e){return '';}},set(k,v){try{localStorage.setItem(k,v);}catch(e){}}};
const money=(v,d)=>'$'+nf(v,d==null?(Math.abs(v)<100?2:0):d);
const px=(v,dp)=>nf(v,dp==null?2:dp);
const signed=v=>Math.abs(v)<.05?'0%':(v>0?'+':v<0?'\u2212':'')+nf(Math.abs(v),Math.abs(v)<10?1:0)+'%';
const dayShort=d=>new Date(d+'T12:00:00').toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric'});

// Position size. Rounded down, so the loss at the stop never goes over what was typed (before gaps and fees).
function size(risk,entry,stop,kind,point){
  risk=+risk;entry=+entry;stop=+stop;
  if(!(risk>0)||!(entry>0)||!(stop>0))return {err:'empty'};
  const gap=Math.abs(entry-stop);
  if(gap<entry*1e-6)return {err:'same'};
  const at=(mult,name)=>{const step=kind==='crypto'?1e4:1,n=Math.floor(risk/(gap*mult)*step+1e-9)/step;
    return {n,name,mult,one:gap*mult,loss:n*gap*mult,value:n*entry*mult};};
  const out={side:stop<entry?'up':'down',gap,pct:gap/entry*100};
  if(kind==='index')return {...out,err:'index'};
  if(kind==='future'){
    if(!point)return {...out,err:'nopoint'};
    out.main=at(point.mult,point.root);
    if(!out.main.n&&point.micro)out.micro=at(point.micro_mult,point.micro);
  }else out.main=at(1,kind==='crypto'?'coins':'shares');
  return out;
}

// Move labels apart so none overlap, keeping each as close to its true height as possible. ys sorted top to bottom.
function spread(ys,hs,lo,hi){
  const G=[];
  ys.forEach((y,i)=>{G.push({items:[i],h:hs[i],sum:y-hs[i]/2});
    for(;;){const g=G[G.length-1];g.top=Math.max(lo,Math.min(hi-g.h,g.sum/g.items.length));const f=G[G.length-2];
      if(!f||f.top+f.h<=g.top+.01)break;
      g.items.forEach(j=>{f.sum+=ys[j]-hs[j]/2-f.h-(hs.slice(g.items[0],j).reduce((a,b)=>a+b,0));f.items.push(j);});f.h+=g.h;G.pop();}});
  const out=[];G.forEach(g=>{let y=g.top;g.items.forEach(i=>{out[i]=y+hs[i]/2;y+=hs[i];});});return out;
}

// Heights in true proportion, except that one very wide empty stretch is shortened and marked with a break.
function scale(values,H,pad,real,most=.2){
  const v=[...new Set(values)].sort((a,b)=>b-a),total=v[0]-v[v.length-1]||1,cap=total*Math.max(most,most*10/(v.length-1||1)),gaps=[];
  let at=0;const pos=[0];
  for(let i=1;i<v.length;i++){const g=v[i-1]-v[i],cut=v.length>3&&g>cap;at+=cut?cap:g;pos.push(at);if(cut&&real.has(v[i-1])&&real.has(v[i]))gaps.push(i);}
  const y=x=>{if(v.length<2)return H/2;let i=1;while(i<v.length-1&&x<v[i])i++;const f=(v[i-1]-x)/(v[i-1]-v[i]);return pad+(pos[i-1]+f*(pos[i]-pos[i-1]))/(at||1)*(H-2*pad);};
  return {y,breaks:gaps.map(i=>(y(v[i-1])+y(v[i]))/2)};
}

function ladder(S){
  const b=S.b,L=b.levels,phone=IW<=820,sm=S.sm,row=phone?44:sm?26:30,H=Math.max(phone?380:sm?0:440,(L.length+1)*(row+2)+(sm?10:20)),W=S.stage.clientWidth||320,left=phone?32:38;
  const vals=[b.last,...L.map(x=>x.v),...(b.move?[b.move.lo,b.move.hi]:[])],sc=scale(vals,H,row/2+2,new Set([b.last,...L.map(x=>x.v)]),phone?.13:.2);  // a phone has less room for nothing. The break mark only between two real prices, not at the band's edge
  const items=[...L.map(x=>({x,v:x.v})),{now:true,v:b.last}].sort((p,q)=>q.v-p.v||(p.now?1:-1));
  const ys=spread(items.map(i=>sc.y(i.v)),items.map(i=>i.now?(phone?44:sm?31:36):row+1),0,H);
  let svg='';
  if(b.move){const a=sc.y(b.move.hi),z=sc.y(b.move.lo);svg+=`<rect class="gpl-band" x="0" y="${a}" width="${W}" height="${z-a}" rx="10"/>`;}
  // the rail stops where a stretch of prices was shortened
  let from=4;sc.breaks.forEach(y=>{svg+=`<line class="gpl-rail" x1="12" x2="12" y1="${from}" y2="${y-7}"/><path class="gpl-brk" d="M6 ${y-4}l12 -5M6 ${y+9}l12 -5"/>`;from=y+7;});
  svg+=`<line class="gpl-rail" x1="12" x2="12" y1="${from}" y2="${H-4}"/>`;
  let h='';
  items.forEach((it,i)=>{const t=sc.y(it.v),y=ys[i],c=it.now?'var(--text)':`var(--gpl-${it.x.grp})`;
    svg+=`<path class="gpl-lead" d="M12 ${t}C${left-12} ${t} ${left-16} ${y} ${left} ${y}"/><circle cx="12" cy="${t}" r="${it.now?6:4}" fill="${c}"/>`;
    if(it.now)h+=`<div class="gpl-now" style="top:${y-(phone?20:sm?13.5:15)}px"><span>Price now</span><b>${px(b.last,b.dp)}</b><span></span></div>`;
    else{const x=it.x;h+=`<button type="button" class="gpl-row" data-k="${esc(x.k)}" style="top:${y-row/2}px" title="${esc(x.name+': '+x.why)}" aria-label="${esc(x.name)}, ${px(x.v,b.dp)}, ${signed(x.dist)} from the price"><span class="gpl-nm">${esc(x.name)}</span><b>${px(x.v,b.dp)}</b><i>${signed(x.dist)}</i></button>`;}});
  S.stage.style.height=H+'px';S.stage.innerHTML=`<svg width="${W}" height="${H}" aria-hidden="true">${svg}</svg>${h}`;
  S.root.style.setProperty('--plh',Math.max(sm?230:420,H-28)+'px');S.W=W;
  const grp=new Set(L.map(x=>x.grp));
  S.key.innerHTML=[['price','Price'],['average','Average'],['options','Options']].filter(g=>grp.has(g[0])).map(g=>`<span><u style="background:var(--gpl-${g[0]})"></u>${g[1]}</span>`).join('')+(b.move?`<span><u class="band"></u>Range options are pricing</span>`:'');
}

function info(S){
  const x=S.b.levels.find(l=>l.k===(S.hover||S.sel));
  if(!x){S.info.innerHTML=`<span>${IW<=820?'Tap':'Point at'} a level to see what it is${S.b.levels.length?'.':''}</span>`;return;}
  S.info.innerHTML=`<span><b>${esc(x.names.join(' + '))} \u00b7 ${px(x.v,S.b.dp)}</b>${esc(x.why)}</span><button type="button" class="mini" data-stop="${x.v}">Use as stop</button>`;
}

function mark(S){
  const k=S.hover||S.sel;
  S.stage.querySelectorAll('.gpl-row').forEach(r=>{r.classList.toggle('on',r.dataset.k===k);const x=S.b.levels.find(l=>l.k===r.dataset.k);r.classList.toggle('stop',!!x&&+S.stop.value===x.v);});
  info(S);lines(S);
}

const COL=g=>g==='price'?css('--dim'):getComputedStyle(S0.root).getPropertyValue('--gpl-'+g).trim();
let S0=null;
function lines(S){
  if(!S.ser)return;S0=S;const k=S.hover||S.sel;
  S.lines.forEach(l=>S.ser.removePriceLine(l));S.lines=[];
  S.b.levels.forEach(x=>{const on=x.k===k;S.lines.push(S.ser.createPriceLine({price:x.v,color:on?css('--text'):COL(x.grp)+'',lineWidth:on?2:1,lineStyle:on?0:2,axisLabelVisible:on,title:on?x.names[0]:''}));});
  const st=+S.stop.value;
  if(st>0)S.lines.push(S.ser.createPriceLine({price:st,color:css('--text'),lineWidth:1,lineStyle:3,axisLabelVisible:true,title:'Your stop'}));
}

function candles(S){
  const b=S.b,dim=t=>{if(b.kind!=='stock')return false;const m=(t%86400)/60;return m<570||m>=960;};
  return b.bars.map(r=>{const up=r[4]>=r[1],o={time:r[0],open:r[1],high:r[2],low:r[3],close:r[4]};
    if(dim(r[0])&&b.span==='DAY'){const c=(css(up?'--up':'--dn'))+'73';o.color=c;o.wickColor=c;}return o;});
}

function chartNote(b){return b.span==='WEEK'?'Last 10 days, one candle is 30 minutes.':'Last 2 days, one candle is 5 minutes.'+(b.kind==='stock'?' Faded candles are outside regular hours.':'');}

async function chart(S){
  const box=S.chartBox;
  if(!S.b.bars.length){box.hidden=true;return;}
  box.hidden=false;
  if(S.ch){const ts=S.ch.timeScale(),keep=S.touched&&ts.getVisibleRange();S.ser.setData(candles(S));if(keep)ts.setVisibleRange(keep);else ts.fitContent();lines(S);S.hint.textContent=chartNote(S.b);return;}
  if(S.making)return;S.making=true;
  try{await lib('lw');}catch(e){S.cv.style.height='auto';S.cv.innerHTML='<p class="gpl-quiet">The chart did not load. Check your connection and tap Refresh.</p>';S.making=false;return;}
  S.making=false;if(!S.cv.isConnected)return;
  const LW=window.LightweightCharts;
  const ch=LW.createChart(S.cv,{autoSize:true,layout:{background:{type:'solid',color:'transparent'},textColor:css('--dim'),fontFamily:css('--font')||'Segoe UI,Arial,sans-serif',fontSize:11,attributionLogo:false},
    grid:{vertLines:{visible:false},horzLines:{color:css('--grid')}},rightPriceScale:{borderVisible:false,scaleMargins:{top:.06,bottom:.06}},
    timeScale:{borderColor:css('--line'),timeVisible:true,secondsVisible:false,rightOffset:2},crosshair:{mode:0},
    handleScroll:{mouseWheel:false,pressedMouseMove:true,horzTouchDrag:true,vertTouchDrag:false},handleScale:{mouseWheel:false,pinch:true}});
  // Levels near the candles are kept in view; one far away (a 200-day average) would squash the candles, so it only shows when picked.
  const ser=ch.addSeries(LW.CandlestickSeries,{upColor:css('--up'),downColor:css('--dn'),borderVisible:false,wickUpColor:css('--up'),wickDownColor:css('--dn'),priceLineVisible:true,priceLineColor:css('--text'),
    autoscaleInfoProvider:orig=>{const r=orig();if(!r)return r;let {minValue:lo,maxValue:hi}=r.priceRange;const room=(hi-lo)*.6,a=lo,z=hi;
      S.b.levels.forEach(x=>{if(x.k===S.hover||(x.v>a-room&&x.v<z+room)){lo=Math.min(lo,x.v);hi=Math.max(hi,x.v);}});
      return {priceRange:{minValue:lo,maxValue:hi}};}});
  S.ch=ch;S.ser=ser;S.lines=[];
  ser.setData(candles(S));lines(S);ch.timeScale().fitContent();
  requestAnimationFrame(()=>requestAnimationFrame(()=>ch.timeScale().fitContent()));
  const near=par=>{if(!par||!par.point)return '';let best='',d=8;S.b.levels.forEach(x=>{const y=ser.priceToCoordinate(x.v);if(y!=null&&Math.abs(y-par.point.y)<d){d=Math.abs(y-par.point.y);best=x.k;}});return best;};
  ch.subscribeCrosshairMove(par=>{const k=near(par);if(k!==S.over){S.over=k;S.hover=k;mark(S);}});
  ch.subscribeClick(par=>{const k=near(par);if(k){S.sel=k;mark(S);}});
  ['pointerdown','touchstart'].forEach(e=>S.cv.addEventListener(e,()=>{S.touched=true;},{passive:true}));
  S.cv.addEventListener('dblclick',()=>{S.touched=false;ch.timeScale().fitContent();});
  let w=S.cv.clientWidth;new ResizeObserver(()=>{const n=S.cv.clientWidth;if(Math.abs(n-w)<3||!n)return;w=n;if(!S.touched)requestAnimationFrame(()=>ch.timeScale().fitContent());}).observe(S.cv);   // a panel of the desk can change its width
}

function far(S){
  const b=S.b,m=b.move,r=b.atr,h=b.hist,week=b.span==='WEEK';
  const until=week?(m?new Date(m.day+'T12:00:00').toLocaleDateString('en-US',{weekday:'long'}):'Friday')+"'s close":b.for?b.for.split(',')[0]+"'s close":"today's close";
  let out='';
  if(!m&&!r){S.far.hidden=true;return;}S.far.hidden=false;
  if(m)out+=`<p class="gpl-lede">Options price about a two in three chance of it staying between <b>${px(m.lo,b.dp)}</b> and <b>${px(m.hi,b.dp)}</b> by ${esc(until)}.</p>`;
  out+='<div class="gpl-stats">';
  if(m)out+=`<div class="gpl-stat"><small>Options are pricing</small><strong>\u00b1${nf(m.pct,1)}%<em>${money(m.size,2)}</em></strong><small>Up or down from ${esc(m.from)}${week?`, ${m.days} trading day${m.days>1?'s':''} left`:''}. From what the options that expire ${esc(m.exp)} cost${m.approx?' (index options, so approximate)':''}.</small></div>`;
  if(r)out+=`<div class="gpl-stat"><small>A usual day</small><strong>${money(r.v,2)}<em>${nf(r.pct,1)}%</em></strong>${r.used!=null?`<div class="gpl-meter" role="img" aria-label="Today has used ${nf(r.used,0)}% of a usual day"><i style="width:${Math.min(100,r.used)}%"></i></div><small>Today has used ${nf(r.used,0)}% of that (${money(r.today,2)} high to low).</small>`:`<small>Average high to low of the last 14 days, overnight jumps included.</small>`}</div>`;
  if(m&&h)out+=`<div class="gpl-stat"><small>How often it went further</small><strong>${h.bigger}<em>of ${h.n}</em></strong><small>${nf(h.share,0)}% of recent ${m.days===1?'days':`${m.days}-day stretches`} moved more than \u00b1${nf(m.pct,1)}%, close to close.</small></div>`;
  S.farBody.innerHTML=out+'</div>';
}

function coming(S){
  const b=S.b,e=b.earn,week=b.span==='WEEK';
  const next=new Date(b.today+'T12:00:00');next.setDate(next.getDate()+1);const tmr=next.toISOString().slice(0,10);
  const when=d=>d===b.today?'Today':d===tmr?'Tomorrow':dayShort(d);
  let h='';
  const sess=x=>x&&x!=='Time TBA'?x.toLowerCase():'time not set yet';
  if(e&&e.soon)h+=`<div class="gpl-ern" data-run="${esc(b.t)} ERN" role="button" tabindex="0"><b>${esc(b.t)} reports earnings ${e.d===b.today?'today':e.d===tmr?'tomorrow':'on '+esc(e.label)}, ${esc(sess(e.tm))}</b>The biggest risk here. The price can jump far past any level on this page.</div>`;
  const ev=b.events,now=Date.now();
  h+=ev.map(x=>{const gone=x.ts&&x.ts*1000<now,T=x.go?'button':'div';return `<${T}${x.go?` type="button" data-run="${esc(x.go)}"`:''} class="gpl-ev${gone?' gone':''}"><span><b>${esc(when(x.d))}</b>${esc(x.tm||'All day')}</span><span class="w">${esc(x.w)}${x.x?`<small>${esc(x.x)}</small>`:''}</span></${T}>`;}).join('');
  if(!ev.length&&!(e&&e.soon))h+=`<p class="gpl-quiet" style="margin:0">Nothing big on the calendar through ${esc(dayShort(b.cal_end))}.</p>`;
  if(e&&!e.soon)h+=`<p class="gpl-quiet">${esc(b.t)} next reports earnings on ${esc(e.label)}, in ${e.days} day${e.days===1?'':'s'}.</p>`;
  h+=`<p class="gpl-quiet">Times are New York time.</p>`;
  S.upHead.textContent=week?'Coming up this week':'Coming up';
  if((b.today&&new Date(b.cal_end+'T12:00:00')-new Date(b.today+'T12:00:00'))/864e5>6&&week)S.upHead.textContent='Coming up, through next week';
  S.upBody.innerHTML=h;
}

function chips(S){
  const b=S.b,below=b.levels.filter(x=>x.v<b.last).slice(0,2),above=b.levels.filter(x=>x.v>b.last).slice(-2),st=+S.stop.value;
  const L=[...above,...below];
  S.chips.innerHTML=L.length?'Or use a level as the stop:'+L.map(x=>`<button type="button" class="gpl-chip${st===x.v?' on':''}" data-stop="${x.v}">${esc(x.names[0])} <b>${px(x.v,b.dp)}</b></button>`).join(''):'';
}

function result(S){
  const b=S.b,r=size(S.risk.value.replace(/[$,\s]/g,''),b.last,S.stop.value.replace(/[$,\s]/g,''),b.kind,b.point);
  const risk=+S.risk.value.replace(/[$,\s]/g,'');let h;
  const side=r.side&&`The stop is ${money(r.gap,b.dp)} (${nf(r.pct,1)}%) ${r.side==='up'?'below':'above'} the price, so this sizes a position that gains if the price ${r.side==='up'?'rises':'falls'}.`;
  const unit=m=>b.kind==='future'?`${m.name} contract${m.n===1?'':'s'}`:b.kind==='crypto'?b.t.split('-')[0]:m.n===1?'share':'shares';
  const count=m=>nf(m.n,b.kind==='crypto'?4:0);
  if(b.kind==='index')h='An index cannot be bought itself. Size the fund or future that follows it.';
  else if(r.err==='empty')h=`Type both numbers to see how many ${b.kind==='future'?'contracts':b.kind==='crypto'?'coins':'shares'} fit.`;
  else if(r.err==='same')h='The stop is the same as the price. Pick one above or below it.';
  else if(r.err==='nopoint')h='We do not know the contract size for this future, so it cannot be sized here.';
  else{const m=r.micro&&r.micro.n?r.micro:r.main;
    if(m.n){h=`<strong>${count(m)} ${esc(unit(m))}</strong>`;
      if(r.micro)h+=`One ${esc(r.main.name)} would lose ${money(r.main.one,0)} at that stop, too much, so this is the smaller micro contract. `;
      h+=`Position worth ${money(m.value,0)}. A stop hit loses about ${money(m.loss,0)}. ${side}`;}
    else{const s=r.micro||r.main;h=`<strong>0 ${b.kind==='future'?'contracts':'shares'}</strong>Even one ${b.kind==='future'?esc(s.name)+' contract':'share'} would lose ${money(s.one)} at that stop, more than ${money(risk)}. ${side}`;}
    h+=' A price can jump past a stop, so the real loss can be bigger.';}
  S.out.innerHTML=h;
}

function head(S){
  const b=S.b;
  S.when.innerHTML=(b.for?`<b>Plan for ${esc(b.for)}</b>`:'')+(b.asof?`<span>Price from ${esc(b.asof)}</span>`:'');
  S.say.textContent=b.sentence.replace(/(\d)-day/g,'$1\u2011day');S.say.hidden=!b.sentence;
  S.foot.innerHTML=b.missing.map(m=>`<p>${esc(m)}</p>`).join('');
}

window.RTX.plan=(el,b,p)=>{
  RTX.css('plan',CSS);el.style.width='100%';
  if(b.asked)store.set('rt_plan_span',b.span);
  else if(b.span==='DAY'&&store.get('rt_plan_span')==='WEEK'){p.params.span='WEEK';setTimeout(()=>load(p),0);el.innerHTML='<div class="sk big"></div>';return {update(){}};}
  el.innerHTML=`<div class="gpl${p.desk?' sm':''}"><div class="gpl-grid">
  <div class="gpl-top"><div class="tabs">${['DAY','WEEK'].map(s=>`<span class="tab${s===b.span?' on':''}" role="button" tabindex="0" data-span="${s}">${s==='DAY'?'Day':'Week'}</span>`).join('')}</div><div class="gpl-when"></div></div>
  <p class="gpl-say"></p>
  <section class="gpl-lad" aria-label="Price levels"><div class="gpl-stage"></div><div class="gpl-key"></div><div class="gpl-info" aria-live="polite"></div></section>
  <section class="gpl-chart" aria-label="Price chart with the same levels"><div class="gpl-cv"></div><div class="gpl-hint"></div></section>
  <section class="gpl-far"><h3>How far it usually goes</h3><div></div></section>
  <section class="gpl-up"><h3></h3><div></div></section>
  <section class="gpl-size"><h3>Size it</h3><div class="gpl-in"><label>Dollars you are fine losing<input data-f="risk" inputmode="decimal" autocomplete="off" placeholder="100"></label><label>Stop, the price where you get out<input data-f="stop" inputmode="decimal" autocomplete="off"></label></div><div class="gpl-chips"></div><div class="gpl-out" aria-live="polite"></div></section>
  <div class="gpl-foot"></div></div></div>`;
  const q=s=>el.querySelector(s);
  const S={b,sm:!!p.desk,sel:'',hover:'',root:q('.gpl'),stage:q('.gpl-stage'),key:q('.gpl-key'),info:q('.gpl-info'),cv:q('.gpl-cv'),chartBox:q('.gpl-chart'),hint:q('.gpl-hint'),far:q('.gpl-far'),farBody:q('.gpl-far>div'),
    upHead:q('.gpl-up h3'),upBody:q('.gpl-up>div'),when:q('.gpl-when'),say:q('.gpl-say'),foot:q('.gpl-foot'),risk:q('[data-f=risk]'),stop:q('[data-f=stop]'),chips:q('.gpl-chips'),out:q('.gpl-out'),lines:[]};
  S.risk.value=store.get('rt_plan_risk');
  const draw=()=>{head(S);ladder(S);far(S);coming(S);chips(S);result(S);mark(S);S.hint.textContent=chartNote(S.b);chart(S);};
  draw();
  const setStop=v=>{S.stop.value=String(v);chips(S);result(S);mark(S);};
  el.addEventListener('click',e=>{
    const t=e.target.closest('[data-span]');
    if(t){if(t.dataset.span!==S.b.span){p.params.span=t.dataset.span;store.set('rt_plan_span',t.dataset.span);load(p);}return;}
    const s=e.target.closest('[data-stop]');if(s){setStop(s.dataset.stop);return;}
    const r=e.target.closest('.gpl-row');if(r){S.sel=S.sel===r.dataset.k&&IW>820?'':r.dataset.k;mark(S);}});
  el.addEventListener('input',e=>{if(e.target===S.risk)store.set('rt_plan_risk',S.risk.value);if(e.target===S.stop){chips(S);mark(S);}result(S);});
  el.addEventListener('mouseover',e=>{const r=e.target.closest('.gpl-row'),k=r?r.dataset.k:'';if((r||e.target.closest('.gpl-stage'))&&k!==S.hover&&IW>820){S.hover=k;mark(S);}});
  S.stage.addEventListener('mouseleave',()=>{if(S.hover){S.hover='';mark(S);}});
  el.addEventListener('focusin',e=>{const r=e.target.closest('.gpl-row');if(r){S.sel=r.dataset.k;mark(S);}});
  // the ladder is drawn in pixels, so draw it again when its width changes (turning a phone, folding a side column)
  if(window.ResizeObserver)new ResizeObserver(()=>{if(S.stage.clientWidth&&Math.abs(S.stage.clientWidth-S.W)>2){ladder(S);mark(S);}}).observe(S.stage);
  // the site refreshes by itself only while the market is open, so before the open this page asks for itself
  const tick=setInterval(()=>{if(!el.isConnected)return clearInterval(tick);if(S.b.pre&&!document.hidden&&PREFS.autorefresh!=='off'&&!el.contains(document.activeElement))load(p,'quiet');},60000);
  return {update(nb){S.b=nb;draw();}};
};
window.RTX.plan.size=size;window.RTX.plan.spread=spread;
})();
