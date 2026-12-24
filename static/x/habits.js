// Day habits (rt_habits.py): how days usually go, with today's place in it. The sentences come ready from the server, this draws them.
(()=>{
const CSS=`
.hab{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums;--hab-on:#64b5ff}
body.paper .hab{--hab-on:#1668c4}
.hab-top{font-size:18px;line-height:1.5;margin:0 0 6px;color:var(--text);max-width:66ch;text-wrap:pretty}
.hab-at{font-size:12.5px;color:var(--dim);margin:0 0 20px}
.hab-grid{display:grid;grid-template-columns:minmax(0,1fr);gap:0 36px}
.hab-c{border-top:1px solid var(--line);padding:18px 0 22px;min-width:0}
.hab h3{font-size:15px;font-weight:650;margin:0 0 6px;color:var(--text)}
.hab-say{font-size:14px;line-height:1.55;margin:0 0 14px;color:var(--body,var(--text));max-width:62ch;text-wrap:pretty}
.hab h4{font-size:12.5px;font-weight:500;margin:0 0 4px;color:var(--dim)}
.hab-row{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr) 44px;gap:12px;align-items:center;min-height:32px;padding:3px 0;font-size:13.5px;color:var(--dim)}
.hab-row small{display:block;font-size:12px;line-height:1.35;color:var(--dim)}
.hab-row b{font-size:14.5px;font-weight:650;color:var(--text);text-align:right}
.hab-bar{position:relative;height:8px;border-radius:9px;background:color-mix(in srgb,var(--text) 10%,transparent)}
.hab-bar i{position:absolute;inset:0 auto 0 0;border-radius:9px;background:color-mix(in srgb,var(--text) 46%,transparent)}
.hab-bar u{position:absolute;top:-4px;bottom:-4px;left:50%;width:2px;border-radius:2px;background:color-mix(in srgb,var(--text) 45%,transparent)}
.hab-row.on{color:var(--text);font-weight:600}.hab-row.on small{font-weight:500}.hab-row.on .hab-bar i{background:var(--hab-on)}
.hab-foot{font-size:12.5px;line-height:1.5;color:var(--dim);margin:12px 0 0;max-width:66ch}
.hab-cols{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px;align-items:end;height:118px;margin:4px 0 6px}
.hab-cols div{display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;font-size:12px;color:var(--dim);gap:4px}
.hab-cols i{width:100%;max-width:46px;border-radius:6px 6px 3px 3px;background:color-mix(in srgb,var(--text) 34%,transparent)}
.hab-cols .on{color:var(--text);font-weight:600}.hab-cols .on i{background:var(--hab-on)}
.hab-t{border-collapse:collapse;width:100%;font-size:13.5px;margin:0 0 16px}
.hab-t td,.hab-t th{background:none;padding:8px 0 8px 10px;text-align:right;border-bottom:1px solid var(--line);font-weight:500;color:var(--text)}
.hab-t th:first-child,.hab-t td:first-child{text-align:left;padding-left:0;white-space:normal}.hab-t th:last-child,.hab-t td:last-child{padding-right:0}.hab-t th{color:var(--dim);font-size:12.5px;font-weight:500}.hab-t td:first-child{color:var(--dim)}
.hab-t tr.on td{font-weight:700;color:var(--hab-on)}
.hab-end{border-top:1px solid var(--line);padding-top:18px;display:grid;grid-template-columns:minmax(0,1fr);gap:18px 36px}
.hab-end p{font-size:13.5px;line-height:1.55;color:var(--body,var(--text));margin:0 0 10px;max-width:66ch}.hab-end p.s{font-size:12.5px;color:var(--dim)}
@container (min-width:620px){.hab-grid,.hab-end{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:820px){.hab-top{font-size:17px}.hab-row{min-height:44px}.hab-say{font-size:14.5px}}
.hab.sm .hab-top{font-size:14.5px;line-height:1.45}.hab.sm .hab-at{margin-bottom:10px}.hab.sm .hab-end,.hab.sm .hab-foot{display:none}.hab.sm .hab-c{padding:12px 0 14px}.hab.sm .hab-row{min-height:29px}`;

const row=(r,times)=>`<div class="hab-row${r[3]?' on':''}"><span>${esc(r[0])}${r[2]?`<small>${esc(r[2])}</small>`:''}</span><span class="hab-bar" aria-hidden="true"><i style="width:${Math.min(100,Math.max(1.5,times?r[1]*50:r[1]))}%"></i>${times?'<u></u>':''}</span><b>${times?nf(r[1],1)+'x':r[1]+'%'}</b></div>`;
function card(c){
  let h=`<section class="hab-c" data-k="${esc(c.k)}"><h3>${esc(c.h)}</h3>${c.say?`<p class="hab-say">${esc(c.say)}</p>`:''}`;
  if(c.left&&c.left.rows.length)h+=`<table class="hab-t"><thead><tr><th>${esc(c.left.title)}</th><th>New high</th><th>New low</th></tr></thead><tbody>${c.left.rows.map(r=>`<tr class="${r[3]?'on':''}"><td>${esc(r[0])}</td><td>${r[1]}%</td><td>${r[2]}%</td></tr>`).join('')}</tbody></table>`;
  if(c.title&&(c.rows.length||c.cols))h+=`<h4>${esc(c.title)}</h4>`;
  if(c.cols){const top=Math.max(...c.cols.map(x=>x[1]));h+=`<div class="hab-cols" role="img" aria-label="${esc(c.cols.map(x=>x[0]+': '+x[1]+'%').join(', '))}">${c.cols.map((x,i)=>`<div class="${c.now===i?'on':''}"><span>${x[1]}%</span><i style="height:${Math.round(x[1]/top*66)}px"></i><span>${esc(x[0])}</span></div>`).join('')}</div>`;}
  return h+c.rows.map(r=>row(r,c.times)).join('')+(c.foot?`<p class="hab-foot">${esc(c.foot)}</p>`:'')+'</section>';
}
function page(b,sm){
  const near=b.edge.every(r=>Math.abs(r[1]-r[2])<=7);
  return `<div class="hab${sm?' sm':''}"><p class="hab-top">${esc(b.top)}</p><p class="hab-at">${b.at?`Price from ${esc(b.at)} New York. `:''}${esc(b.short)}</p>
  <div class="hab-grid">${(sm?b.cards.slice(0,2):b.cards).map(card).join('')}</div>
  <div class="hab-end"><div><h3>Is this an edge?</h3><table class="hab-t"><thead><tr><th>Of 100 days, the last two years</th><th>Real</th><th>Coin</th></tr></thead><tbody>${b.edge.map(r=>`<tr><td>${esc(r[0])}</td><td>${r[1]}</td><td>${r[2]}</td></tr>`).join('')}</tbody></table>
   <p>For the coin column we took the same days and let a coin decide the direction of every hour. ${near?'It comes out about the same. So these habits tell you how far prices get in a day and when, not which way they go.':'Where the two numbers are far apart, this stock had a direction of its own in these two years. That can change.'} Good for a target, a stop or for waiting, not as a signal.</p></div>
  <div><h3>How it is counted</h3><p class="s">${esc(b.count)}</p><p class="s">A normal day is the average from low to high of the last 20 days. Gaps are measured in normal days, so calm and wild times can be compared.</p><p class="s">The way of counting was also tried on ${nf(b.long.days,0)} days of the Nasdaq 100 and the S&amp;P 500 from 2010 to 2020. The numbers of the first half of the years held in the second half.</p></div></div></div>`;
}
window.RTX.habits=(el,b,p)=>{
  RTX.css('habits',CSS);el.style.width='100%';
  const draw=x=>{el.innerHTML=page(x,!!p.desk);};
  draw(b);
  return {update:draw};
};
})();
