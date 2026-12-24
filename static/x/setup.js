// setup page ("What happened next"), see RTX in index.html. All classes start with wx.
(()=>{
RTX.css('setup',`
.wx{max-width:980px;font-variant-numeric:tabular-nums;line-height:1.5}
:where(.wx) button{font:inherit;cursor:pointer}
.wx h3{font-size:16px;font-weight:600;margin:38px 0 10px}
.wx .wxdim{color:var(--dim);font-size:13px}
.wxg{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px 20px;margin-bottom:22px}
.wxg>div>span{display:block;color:var(--dim);font-size:13px;margin-bottom:8px}
.wxg>div>div{display:flex;flex-wrap:wrap;gap:6px}
.wxc{border:1px solid var(--line);background:none;color:var(--body);border-radius:999px;padding:5px 12px;font-size:13px;white-space:nowrap}
.wxc:hover{color:var(--text);border-color:color-mix(in srgb,var(--text) 35%,transparent)}
.wxc.on{color:var(--text);border-color:var(--text);background:color-mix(in srgb,var(--text) 12%,transparent);font-weight:600}
.wxrule{color:var(--dim);font-size:14px;margin:0 0 18px;max-width:70ch}
.wxbig{font-size:27px;line-height:1.35;font-weight:500;letter-spacing:-.01em;margin:0 0 10px;max-width:33em;color:var(--body);text-wrap:pretty}
.wxbig b{color:var(--text);font-weight:750}
.wxv{font-size:18px;font-weight:650;color:var(--text);margin:0 0 4px}
.wxv i{font-style:normal;display:inline-block;width:1.4em}
.wxwhy{color:var(--dim);font-size:13.5px;margin:0;max-width:75ch}
.wxbar{display:flex;justify-content:space-between;align-items:center;gap:10px 20px;flex-wrap:wrap;margin:24px 0 8px}
.wxbar .tabs{margin:0}
.wxleg{display:flex;gap:6px 18px;flex-wrap:wrap;font-size:13px;color:var(--dim)}
.wxleg i{display:inline-block;width:18px;height:0;border-top:3px solid #8ea2ff;vertical-align:middle;margin-right:7px}
.wxleg i.o{border-top:2px dashed var(--dim)}
.wxread{font-size:13.5px;min-height:21px;color:var(--dim);margin-bottom:2px}
.wxread b{color:var(--text);font-weight:600}
.wxsvg{display:block;width:100%;touch-action:pan-y;cursor:crosshair;user-select:none;-webkit-user-select:none}
.wxsvg text{fill:var(--dim);font-size:12px;font-family:inherit}
.wxcap{color:var(--dim);font-size:12.5px;margin:8px 0 0;max-width:80ch}
.wxt{width:100%;border-collapse:collapse;font-size:13.5px}
.wxt th{font-weight:500;color:var(--dim);font-size:12.5px;text-align:right;padding:6px 8px;border-bottom:1px solid var(--line);white-space:normal;background:none;position:static}
.wxt td{text-align:right;padding:8px;border-bottom:1px solid var(--grid);white-space:nowrap;background:none}
.wxt th:first-child,.wxt td:first-child{text-align:left;padding-left:0}
.wxt th:last-child,.wxt td:last-child{padding-right:0}
.wxt tr:last-child td{border-bottom:0}
.wxfacts{margin-top:22px;max-width:640px}
.wxfacts td:first-child{white-space:normal;color:var(--body)}
.wxnow{display:flex;flex-wrap:wrap;gap:8px}
.wxs{border:1px solid var(--line);background:none;color:var(--text);border-radius:12px;padding:8px 14px;text-align:left;min-width:128px}
.wxs:hover{border-color:color-mix(in srgb,var(--text) 40%,transparent)}
.wxs b{display:block;font-size:15px}.wxs span{color:var(--dim);font-size:12.5px}
.wxl{background:none;border:0;padding:0;color:var(--text);font-weight:650;min-width:52px;min-height:28px;text-align:left}
.wxf{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0}
.wxf input{background:color-mix(in srgb,var(--text) 6%,transparent);border:1px solid var(--line);border-radius:999px;color:var(--text);font:inherit;padding:8px 14px;width:190px;text-transform:uppercase;outline:none}
.wxf input:focus{border-color:var(--text)}
.wxf input::placeholder{text-transform:none;color:var(--dim)}
.wxb{background:var(--text);color:var(--bg);border:0;border-radius:999px;padding:9px 18px;font-weight:650}
.wx button:focus-visible,.wx input:focus-visible{outline:2px solid var(--text);outline-offset:2px}
.wxone{border:1px solid var(--line);border-radius:var(--r);padding:16px 18px;margin:0 0 22px}
.wxone .wxbig{font-size:22px}
.wxtop{display:flex;justify-content:space-between;gap:12px 24px;flex-wrap:wrap;align-items:center;margin-bottom:16px}
.wxtop .wxrule{margin:0;flex:1 1 320px}
@media(max-width:820px){
 .wxg{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;margin:0 -2px 12px;padding:2px;align-items:flex-end;scroll-behavior:auto}
 .wxg::-webkit-scrollbar{display:none}
 .wxg>div{flex:none}.wxg>div+div{border-left:1px solid var(--line);padding-left:10px;margin-left:4px}
 .wxg>div>span{margin-bottom:4px;font-size:12px}.wxg>div>div{flex-wrap:nowrap}
 .wxc{min-height:44px;font-size:14px;padding:0 14px}
 .wxbig{font-size:21px}.wxv{font-size:16.5px}.wxone .wxbig{font-size:18px}
 .wxbar .tabs{width:100%;display:grid;grid-template-columns:repeat(4,1fr)}
 .wxbar .tab{justify-content:center;min-height:44px;padding:0}
 .wxf{width:100%;flex-wrap:nowrap}.wxf input{flex:1 1 0;width:auto;min-width:0;min-height:44px}.wxf .wxb{flex:none;min-height:44px}
 .wxt{font-size:13px}.wxt td{padding:8px 5px}.wxt th{padding:6px 5px}
 .wxl{min-height:44px}.wx .mini{min-height:44px}.wxs{flex:1 1 calc(50% - 8px);min-width:0;min-height:56px}
}
.wx button.tab{background:none;color:var(--dim)}
.wx button.tab.on{color:var(--text);background:color-mix(in srgb,var(--text) 12%,transparent);border-color:var(--text)}
`);

const HS=[1,5,20,60];
const days=h=>h+(h>1?' days':' day');
const pct=v=>v==null?'–':Math.round(v)+'%';
const move=v=>v==null?'–':(v>0?'+':v<0?'−':'')+nf(Math.abs(v),1)+'%';
const col=v=>v==null?'–':`<span class="${v>0?'up':v<0?'dn':''}">${move(v)}</span>`;
const when=d=>{const [y,m,x]=d.split('-');return ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][m-1]+' '+(+x)+', '+y;};
const num=n=>Number(n).toLocaleString('en-US');

RTX.setup=(el,b,p)=>{
  let all=false,hover=null,ro=null,width=0;
  p.params=p.params||{};
  const hz=()=>HS.includes(+p.params.h)?+p.params.h:5;
  const go=a=>{p.a=a;p.t='';load(p);};

  const chips=()=>`<div class="wxg">${b.groups.map(g=>`<div><span>${esc(g.name)}</span><div>${g.items.map(([k,n])=>`<button class="wxc${k===b.code?' on':''}" aria-pressed="${k===b.code}" data-code="${k}">${esc(n)}</button>`).join('')}</div></div>`).join('')}</div>`;
  const field=()=>`<form class="wxf" autocomplete="off"><input name="t" aria-label="Look at one stock" placeholder="One stock, e.g. NVDA" maxlength="12"><button class="wxb" type="submit">Look</button></form>`;

  function answer(){const h=hz(),x=b.h[h],s=x.set,o=x.ord;
    if(!s.n)return `<p class="wxbig">There are no finished cases of ${esc(b.after)} to count over ${days(h)} yet.</p><p class="wxv">Too few cases to say.</p>`;
    const odd=s.same!=null&&Math.abs(s.same-o.up)>=3;
    const why=[`${num(s.n)} cases on ${num(s.days)} different days since ${when(b.since)}.`];
    if(odd)why.push(`Those days were unusual: on the very same days, all stocks were higher ${pct(s.same)} of the time.`);
    if(s.diff!=null)why.push(Math.abs(s.diff)<.05?'Next to other stocks on the same days, the average change was no different.':`Next to other stocks on the same days, the average change was ${s.diff>0?'+':'−'}${nf(Math.abs(s.diff),1)} points.`);
    return `<p class="wxbig">After ${esc(b.after)}, stocks were higher ${days(h)} later <b>${pct(s.up)}</b> of the time. On an ordinary day it is <b>${pct(o.up)}</b>.</p>
      <p class="wxv">${{better:'<i class="up">▲</i>',worse:'<i class="dn">▼</i>'}[s.v]||''}${esc(x.verdict)}</p><p class="wxwhy">${why.map(esc).join(' ')}</p>`;}

  function one(){if(!b.stock)return '';
    const back=`<button class="mini" data-all="1">Back to all stocks</button>`,t=esc(b.stock),m=b.one;
    if(!m)return `<div class="wxone"><p class="wxbig">${t} is not among the stocks we count.</p><p class="wxwhy">We keep daily prices for about 1,500 big US companies. Funds are left out. Everything below is for all stocks.</p><p>${back}</p></div>`;
    const h=hz(),r=m.h[h],own=m.o[h],usual=own&&own[0]?Math.round(own[1]/own[0]*100)+'%':null;
    if(!m.n)return `<div class="wxone"><p class="wxbig">${t} has not had ${esc(b.after)} since ${when(b.since)}.</p><p class="wxwhy">Everything below is for all stocks.</p><p>${back}</p></div>`;
    const say=r&&r[0]?`After ${esc(b.after)}, ${t} was higher ${days(h)} later <b>${r[1]} of ${r[0]}</b> time${r[0]>1?'s':''}.${usual?` On any day, ${t} was higher <b>${usual}</b> of the time.`:''}`:`${t} had ${esc(b.after)} ${m.n} time${m.n>1?'s':''}, but ${days(h)} have not passed yet.`;
    const few=r&&r[0]<30?'Too few cases to say anything about this one stock.':'One stock gives few cases, so luck plays a big part.';
    const list=m.c?`<table class="wxt"><thead><tr><th>Signal day</th><th>After 5 days</th><th>After 20 days</th><th>Until now</th></tr></thead><tbody>${m.c.map(c=>`<tr><td>${when(c[0])}</td><td>${col(c[1])}</td><td>${col(c[2])}</td><td>${col(c[3])}</td></tr>`).join('')}</tbody></table>`:'';
    return `<div class="wxone"><p class="wxbig">${say}</p><p class="wxwhy">${few} ${r&&r[2]!=null?`The middle change was ${move(r[2])}.`:''}</p>${list}<p style="margin:12px 0 0"><button class="mini" data-run="${t} PLAN">Open ${t}</button> ${back}</p></div>`;}

  function facts(){const h=hz(),s=b.h[h].set,o=b.h[h].ord;if(!s.n)return '';
    const rng=(x,a,c)=>x.n?`${move(x[a])} to ${move(x[c])}`:'–';
    return `<table class="wxt wxfacts"><thead><tr><th>${days(h)} later</th><th>After the signal</th><th>Ordinary day</th></tr></thead><tbody>
      <tr><td>Higher than the start</td><td>${pct(s.up)}</td><td>${pct(o.up)}</td></tr>
      <tr><td>Middle change</td><td>${col(s.med)}</td><td>${col(o.med)}</td></tr>
      <tr><td>Half of cases ended between</td><td>${rng(s,'p25','p75')}</td><td>${rng(o,'p25','p75')}</td></tr>
      <tr><td>8 in 10 cases ended between</td><td>${rng(s,'p10','p90')}</td><td>${rng(o,'p10','p90')}</td></tr>
      <tr><td>Average change</td><td>${col(s.avg)}</td><td>${col(o.avg)}</td></tr>
      <tr><td>Did better than the S&amp;P 500</td><td>${pct(s.beat)}</td><td>${pct(o.beat)}</td></tr></tbody></table>`;}

  // the picture: day 0 is the next morning's open, then the middle case and the middle half of all cases for 60 days
  function draw(){const box=el.querySelector('.wxpic');if(!box)return;
    const W=Math.max(280,Math.floor(box.clientWidth||600)),small=W<560,H=small?240:320,L=44,R=8,T=10,B=26,h=hz();width=box.clientWidth;
    const S=[[0,0,0]].concat(b.path.map(x=>x||null)),O=[[0,0,0]].concat(b.opath.map(x=>x||null)),N=S.length-1;
    const vals=[0];[S,O].forEach(P=>P.forEach(q=>{if(q)vals.push(q[0],q[2]);}));
    let lo=Math.min(...vals),hi=Math.max(...vals);if(hi-lo<2){hi+=1;lo-=1;}const pad=(hi-lo)*.06;lo-=pad;hi+=pad;
    const X=d=>L+(W-L-R)*d/N,Y=v=>T+(H-T-B)*(hi-v)/(hi-lo);
    const stepv=[.5,1,2,5,10,20,50].find(s=>(hi-lo)/s<=6)||100;
    let g='';for(let v=Math.ceil(lo/stepv)*stepv;v<=hi;v+=stepv){const z=Math.abs(v)<1e-9;g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(${z?'--line':'--grid'})"/><text x="${L-7}" y="${Y(v)+4}" text-anchor="end">${z?'0%':(v>0?'+':'−')+Math.abs(+v.toFixed(1))+'%'}</text>`;}
    [0,10,20,30,40,50,60].forEach(d=>{if(small&&d%20)return;g+=`<text x="${X(d)}" y="${H-7}" text-anchor="${d===0?'start':d===N?'end':'middle'}">${d===0?'Start':d===N?'60 days':d}</text>`;});
    const line=(P,k)=>P.map((q,d)=>q?`${d&&P[d-1]?'L':'M'}${X(d).toFixed(1)},${Y(q[k]).toFixed(1)}`:'').join('');
    const band=P=>{const k=P.map((q,d)=>[q,d]).filter(x=>x[0]);return 'M'+k.map(([q,d])=>`${X(d).toFixed(1)},${Y(q[2]).toFixed(1)}`).join('L')+'L'+k.reverse().map(([q,d])=>`${X(d).toFixed(1)},${Y(q[0]).toFixed(1)}`).join('L')+'Z';};
    g+=`<path d="${band(S)}" fill="#8ea2ff" opacity=".2"/><path d="${line(O,0)}" fill="none" stroke="var(--dim)" stroke-width="1" opacity=".45"/><path d="${line(O,2)}" fill="none" stroke="var(--dim)" stroke-width="1" opacity=".45"/>`;
    g+=`<path d="${line(O,1)}" fill="none" stroke="var(--dim)" stroke-width="2" stroke-dasharray="5 4"/><path d="${line(S,1)}" fill="none" stroke="#8ea2ff" stroke-width="2.8" stroke-linejoin="round"/>`;
    const at=hover==null?h:hover;
    g+=`<line x1="${X(at)}" x2="${X(at)}" y1="${T}" y2="${H-B}" stroke="var(--text)" opacity=".35"/>`;
    if(S[at])g+=`<circle cx="${X(at)}" cy="${Y(S[at][1])}" r="4.5" fill="#8ea2ff" stroke="var(--bg)" stroke-width="1.5"/>`;
    if(O[at])g+=`<circle cx="${X(at)}" cy="${Y(O[at][1])}" r="3.5" fill="var(--dim)" stroke="var(--bg)" stroke-width="1.5"/>`;
    box.innerHTML=`<svg class="wxsvg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Middle price change for 60 days after ${esc(b.after)}, next to an ordinary day">${g}</svg>`;
    el.querySelector('.wxread').innerHTML=at===0?'Start: the next morning\u2019s opening price.':`Day ${at}: after the signal <b>${S[at]?move(S[at][1]):'–'}</b>, ordinary day <b>${O[at]?move(O[at][1]):'–'}</b> <span class="wxdim">(middle case)</span>`;
    const svg=box.firstChild,point=e=>{const r=svg.getBoundingClientRect(),d=Math.max(0,Math.min(N,Math.round((e.clientX-r.left-L*r.width/W)/((W-L-R)*r.width/W)*N)));if(d!==hover){hover=d;draw();}};
    svg.onpointerdown=point;svg.onpointermove=point;svg.onpointerleave=e=>{if(e.pointerType==='mouse'){hover=null;draw();}};}

  function years(){if(!b.years.some(y=>y[1]))return '';
    const cell=(n,a,o)=>n?`<td>${pct(a)}</td><td class="wxdim">${pct(o)}</td>`:'<td>–</td><td class="wxdim">'+pct(o)+'</td>';
    return `<h3>By year</h3><table class="wxt"><thead><tr><th>Year</th><th>Cases</th><th>Higher after 5 days</th><th>Ordinary</th><th>Higher after 20 days</th><th>Ordinary</th></tr></thead><tbody>${
      b.years.map(y=>`<tr><td>${y[0]}</td><td>${num(y[1])}</td>${cell(y[2],y[3],y[4])}${cell(y[5],y[6],y[7])}</tr>`).join('')}</tbody></table>`;}

  function now(){const head=`<h3>Showing it now</h3><p class="wxdim" style="margin:-6px 0 12px">At the close on ${when(b.day)}, biggest companies first.`;
    if(!b.now.length)return head+` No stock in our list shows it.</p>`;
    return head+` Under each name: its own record after 5 days.${b.nowN>b.now.length?` Showing ${b.now.length} of ${b.nowN}.`:''}</p><div class="wxnow">${
      b.now.map(([t,n,u])=>`<button class="wxs" data-run="${esc(t)} PLAN"><b>${esc(t)}</b><span>${n?`higher ${u} of ${n} time${n>1?'s':''}`:'first time here'}</span></button>`).join('')}</div>`;}

  function newest(){if(!b.new.length)return '';
    const L=all?b.new:b.new.slice(0,8);
    return `<h3>Newest cases</h3><table class="wxt"><thead><tr><th>Stock</th><th>Signal day</th><th>After 5 days</th><th>After 20 days</th><th>Until now</th></tr></thead><tbody>${
      L.map(([t,d,a,c,s])=>`<tr><td><button class="wxl" data-run="${esc(t)} PLAN">${esc(t)}</button></td><td>${IW<=820?when(d).replace(/, \d+$/,''):when(d)}</td><td>${col(a)}</td><td>${col(c)}</td><td>${col(s)}</td></tr>`).join('')}</tbody></table>
      ${b.new.length>8?`<p style="margin:12px 0 0"><button class="mini" data-wxm="1">${all?'Show fewer':'Show all '+b.new.length}</button></p>`:''}`;}

  const tabs=()=>`<div class="tabs" role="group" aria-label="Days later">${HS.map(h=>`<button class="tab${h===hz()?' on':''}" aria-pressed="${h===hz()}" data-h="${h}">${days(h)}</button>`).join('')}</div>`;

  function paint(){
    const note=b.note?`<div class="note">${esc(b.note)}</div>`:'';
    if(b.state!=='ok'){el.innerHTML=`<div class="wx">${note}<p class="wxbig">These numbers are being prepared. They will be here tomorrow.</p>
      <p class="wxwhy">Every night the site goes through years of daily prices and counts what happened after each of 15 setups, such as a big gap up or a new 52-week high.</p>
      ${b.owner?`<p style="margin-top:18px">${b.running?'<span class="wxdim">Working on it now. Refresh in a few minutes.</span>':'<button class="wxb" data-build="1">Start it now</button> <span class="wxdim">Only you, the owner, see this.</span>'}</p>`:''}</div>`;return;}
    const keep=el.querySelector('.wxg'),x=keep?keep.scrollLeft:null;
    el.innerHTML=`<div class="wx">${note}${chips()}<div class="wxtop"><p class="wxrule"><b>${esc(b.name)}:</b> ${esc(b.rule)}</p>${field()}</div>${one()}
      <div class="wxans" aria-live="polite">${b.stock&&b.one&&b.one.n?'<h3 style="margin-top:0">All stocks</h3>':''}${answer()}</div>
      <div class="wxbar"><div class="wxleg"><span><i></i>After ${esc(b.after)}</span><span><i class="o"></i>Ordinary day</span></div>${tabs()}</div>
      <div class="wxread"></div><div class="wxpic"></div>
      <p class="wxcap">The lines are the middle case. The shaded area holds the middle half of cases after the signal, the two thin grey lines the same for an ordinary day. Counting starts at the next morning's opening price.</p>
      <p class="wxcap">These are today's biggest companies, so ones that went under are missing and all numbers look a little too good. This favors drops and jumpy stocks more than ordinary days, most of all after 20 and 60 days. Trading costs and dividends are not counted. The past does not repeat on schedule.</p>
      <div class="wxf2">${facts()}</div>${years()}${now()}<div class="wxnew">${newest()}</div>
      <h3>How the verdict is decided</h3><p class="wxwhy">Signals often come on the same days, when the whole market moves. So each signal is compared with all stocks on the same day. A difference only counts if it is at least 0.3 points (1 point after 20 days, 2 after 60) and too large to be explained easily by luck. It needs 100 cases on 30 different days. With 15 setups and 4 time spans, a few can still look special by chance.</p></div>`;
    const g=el.querySelector('.wxg'),on=g&&g.querySelector('.on');
    if(g&&g.scrollWidth>g.clientWidth){if(x!=null)g.scrollLeft=x;const r=on.getBoundingClientRect(),q=g.getBoundingClientRect();if(r.left<q.left||r.right>q.right)g.scrollLeft+=r.left-q.left-(q.width-r.width)/2;}
    draw();}

  el.onclick=e=>{const t=e.target.closest('button');if(!t)return;
    if(t.dataset.code){if(t.dataset.code!==b.code)go(t.dataset.code+(b.stock?' '+b.stock:''));return;}
    if(t.dataset.h){p.params.h=+t.dataset.h;hover=null;
      el.querySelectorAll('[data-h]').forEach(n=>{const on=+n.dataset.h===hz();n.classList.toggle('on',on);n.setAttribute('aria-pressed',on);});
      el.querySelector('.wxans').innerHTML=(b.stock&&b.one&&b.one.n?'<h3 style="margin-top:0">All stocks</h3>':'')+answer();
      el.querySelector('.wxf2').innerHTML=facts();const o=el.querySelector('.wxone');if(o)o.outerHTML=one();draw();return;}
    if(t.dataset.wxm){all=!all;el.querySelector('.wxnew').innerHTML=newest();return;}
    if(t.dataset.all){go(b.code);return;}
    if(t.dataset.build){t.disabled=true;call('setup',{a:'BUILD'}).then(d=>{const x=d&&d.blocks&&d.blocks[0];
      t.parentNode.textContent=x&&x.note?x.note:(d&&d.error||'That did not work. Try again in a minute.').replace(/^\w+Error: /,'');}).catch(()=>{t.disabled=false;});}};
  el.onsubmit=e=>{e.preventDefault();const v=e.target.t.value.trim().toUpperCase().split(/\s+/)[0];if(v)go(b.code+' '+v);};

  paint();
  if(window.ResizeObserver){ro=new ResizeObserver(()=>{const n=el.querySelector('.wxpic');if(!el.isConnected)return ro.disconnect();if(n&&n.clientWidth&&Math.abs(n.clientWidth-width)>2)draw();});ro.observe(el);}
  return {update(nb){const same=JSON.stringify(nb)===JSON.stringify(b);b=nb;if(!same){hover=null;paint();}}};
};
})();
