// Up or down (rt_updown.py): pick before the bell whether three stocks close higher or lower, and keep a streak going.
(()=>{
const CSS=`
.udn{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums;color:var(--text)}
.udn *{box-sizing:border-box}.udn h2{font-size:21px;line-height:1.25;font-weight:650;margin:0 0 4px}.udn h3{font-size:15px;font-weight:600;margin:0 0 8px}.udn p{margin:0}
.udn-q{color:var(--dim);font-size:14px;line-height:1.5;max-width:62ch;text-wrap:pretty}
.udn-g{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:28px 32px;align-items:start}
.udn-l{display:grid;gap:12px;margin:18px 0 14px}
.udn-c{border:1px solid var(--line);background:color-mix(in srgb,var(--text) 4%,transparent);border-radius:18px;padding:16px}
.udn-t{display:flex;align-items:center;justify-content:space-between;gap:12px 16px;flex-wrap:wrap}.udn-t b{font-size:18px;font-weight:650}.udn-t small{display:block;font-size:13px;color:var(--dim);margin-top:2px}
.udn-w{display:flex;gap:10px}
.udn-b{font:inherit;font-weight:600;font-size:14.5px;min-height:44px;min-width:118px;padding:0 16px;border-radius:14px;border:1px solid;background:transparent;cursor:pointer;transition:background .15s,transform .1s}
.udn-b.u{color:var(--up);border-color:color-mix(in srgb,var(--up) 45%,transparent)}.udn-b.d{color:var(--dn);border-color:color-mix(in srgb,var(--dn) 45%,transparent)}
.udn-b[aria-pressed=true].u{background:color-mix(in srgb,var(--up) 20%,transparent);border-color:var(--up)}.udn-b[aria-pressed=true].d{background:color-mix(in srgb,var(--dn) 20%,transparent);border-color:var(--dn)}
@media (hover:hover){.udn-b:not(:disabled):hover{background:color-mix(in srgb,currentColor 13%,transparent)}}.udn-b:active:not(:disabled){transform:scale(.98)}
.udn-b:disabled{cursor:default;opacity:.38}.udn-b:disabled[aria-pressed=true]{opacity:1}.udn button:focus-visible,.udn input:focus-visible{outline:2px solid var(--text);outline-offset:2px}
.udn-s{margin-top:14px;font-size:13px;color:var(--dim)}.udn-s i{display:flex;height:8px;gap:2px;border-radius:6px;overflow:hidden;margin-bottom:6px}.udn-s i u{background:var(--up)}.udn-s i u+u{background:var(--dn);flex:1}.udn-s span{display:flex;justify-content:space-between}
.udn-r{display:flex;justify-content:space-between;align-items:baseline;gap:12px;padding:9px 0;border-top:1px solid var(--line);font-size:14px}.udn-r:first-of-type{border-top:0}.udn-r b{font-weight:600}.udn-r em{font-style:normal;color:var(--dim);font-size:13px}
.udn-r.me{background:color-mix(in srgb,var(--text) 8%,transparent);border-radius:10px;border-color:transparent;padding:9px 10px;margin:0 -10px}
.udn-a{display:grid;gap:26px}.udn-n{font-size:34px;font-weight:650;line-height:1.1}.udn-up{color:var(--up)}.udn-dn{color:var(--dn)}
.udn-k{font:inherit;font-size:14px;font-weight:600;color:var(--text);min-height:44px;padding:0 16px;border-radius:14px;border:1px solid var(--line);background:color-mix(in srgb,var(--text) 6%,transparent);cursor:pointer;margin-top:12px}
.udn-f{display:flex;gap:8px;margin-top:12px}.udn-f input{flex:1;min-width:0;font:inherit;font-size:16px;color:var(--text);background:color-mix(in srgb,var(--text) 6%,transparent);border:1px solid var(--line);border-radius:14px;padding:0 14px;min-height:44px}.udn-f .udn-k{margin:0}
.udn-m{font-size:14px;color:var(--dn);min-height:0}.udn-m:not(:empty){margin-top:10px}
@container (max-width:760px){.udn-g{grid-template-columns:minmax(0,1fr)}}
@container (max-width:460px){.udn-w{width:100%}.udn-b{flex:1;min-width:0}}
@media (prefers-reduced-motion:reduce){.udn-b{transition:none}.udn-b:active:not(:disabled){transform:none}}`;
const W={u:'up',d:'down'},pc=v=>(v<0?'\u2212':'+')+nf(Math.abs(v),2)+'%';
const left=s=>{const m=Math.max(1,Math.ceil(s/60)),h=Math.floor(m/60);return h>=48?'':h?`${h} h ${m%60} min left`:`${m} min left`;};
function split(b,r){if(!r.my&&b.open)return '';const n=r.n;if(r.up==null)return n?`<div class="udn-s">${n} pick${n===1?'':'s'} so far. How they split shows once there are ${b.enough}.</div>`:'';
  return `<div class="udn-s"><i aria-hidden="true"><u style="width:${r.up}%"></u><u></u></i><span><span>${r.up}% say up</span><span>${100-r.up}% say down</span></span></div>`;}
function page(b,V){const got=b.rows.filter(r=>r.my).length,sec=b.lock-Date.now()/1000,m=b.me,l=b.last,mine=l&&l.rows.some(r=>r.my);
  return `<div class="udn"><div class="udn-g"><div><h2>${b.open?`Will they close up or down ${esc(b.word)}?`:'Picks are locked for today'}</h2>
   <p class="udn-q">${b.open?`Up means higher than the close before. Pick until 9:30 am New York time${left(sec)?`, <span class="udn-cd">${left(sec)}</span>`:''}. Nobody else sees what you picked.`:`Results come a little after the close at ${b.ends} pm New York time. Then you can pick for the next day.`}</p>
   <div class="udn-l">${b.rows.map(r=>`<div class="udn-c"><div class="udn-t"><div><b>${esc(r.t)}</b><small>${esc(r.name)}${r.px?`, last close ${nf(r.px,2)}`:''}</small></div><div class="udn-w" role="group" aria-label="${esc(r.t)}">${['u','d'].map(s=>`<button type="button" class="udn-b ${s}" data-t="${esc(r.t)}" data-s="${s}" aria-pressed="${r.my===s}"${b.open?'':' disabled'}>Closes ${W[s]}</button>`).join('')}</div></div>${split(b,r)}</div>`).join('')}</div>
   <p class="udn-q" role="status">${!b.open?(got?'':'You did not pick today.'):got===b.rows.length?'All in. You can still change them until 9:30.':got?`${b.rows.length-got} left to pick. You do not have to pick all of them.`:''}</p><p class="udn-m" role="alert">${esc(V.err||'')}</p></div>
  <div class="udn-a"><div><h3>Your streak</h3><div class="udn-n">${m.st} right in a row</div><p class="udn-q" style="margin-top:6px">${m.n?`Best so far ${m.best}. ${m.ok} of ${m.n} picks were right.`:'Every right pick adds one. One wrong pick starts it over.'}</p></div>
   ${l?`<div><h3>${l.done?esc(l.day):`${esc(l.day)}, not counted yet`}</h3>${l.done?l.rows.map(r=>`<div class="udn-r"><span><b>${esc(r.t)}</b> <em>${r.my?`you said ${W[r.my]}`:mine?'no pick':''}</em></span><span>${r.chg==null?'<em>no price</em>':`<span class="${r.side==='u'?'udn-up':r.side==='d'?'udn-dn':''}">${pc(r.chg)}</span>${r.my?`, ${!r.side?'does not count':r.my===r.side?'right':'wrong'}`:''}`}</span></div>`).join(''):'<p class="udn-q">The closing prices come in a little after the close.</p>'}</div>`:''}
   <div><h3>Longest streaks</h3>${b.board.length?b.board.map((x,i)=>`<div class="udn-r${x.me?' me':''}"><span>${i+1}&ensp;<b>${esc(x.name)}</b></span><span>${x.st} in a row</span></div>`).join(''):'<p class="udn-q">Nobody is on this list yet.</p>'}
    ${V.ask?`<form class="udn-f"><input maxlength="20" autocomplete="off" aria-label="Public name" placeholder="Pick a public name"><button class="udn-k">Save</button></form>`:`<button type="button" class="udn-k" data-show="${b.show?0:1}">${b.show?'Take me off this list':'Put my streak here'}</button>`}
    <p class="udn-q" style="font-size:13px;margin-top:8px">${b.show?`You are on it as ${esc(b.name)}${m.st?'':', as soon as you have a pick right'}. Others see your name and your streak here and in the Discord post, never your picks.`:'Off unless you switch it on. Others would see your name and your streak here and in the Discord post, never your picks.'}</p></div></div></div></div>`;}
window.RTX.updown=(el,b,p)=>{
  RTX.css('updown',CSS);el.style.width='100%';const V={err:'',ask:false};let busy=0,late=0;
  const draw=()=>{const f=document.activeElement,k=el.contains(f)&&f.dataset&&f.dataset.t?`[data-t="${f.dataset.t}"][data-s="${f.dataset.s}"]`:'',typed=el.querySelector('.udn-f input');const v=typed?typed.value:'';el.innerHTML=page(b,V);const i=el.querySelector('.udn-f input');if(i&&v)i.value=v;if(k){const x=el.querySelector(k);if(x)x.focus({preventScroll:true});}};
  // one after the other, so two quick taps cannot overtake each other on the way
  let line=Promise.resolve();const send=a=>{busy++;const q=line.then(()=>call('updown',{a,raw:a})).catch(()=>({error:'Could not reach the server. Try again.'}));line=q;return q.then(d=>{busy--;const n=d&&d.blocks&&d.blocks[0];if(n&&!busy)b=n;return d;});};
  const why=d=>String(d.error).replace(/^\w*Error: /,'');
  el.addEventListener('click',async e=>{const s=e.target.closest('[data-s]'),w=e.target.closest('[data-show]');
    if(s&&!s.disabled){const r=b.rows.find(x=>x.t===s.dataset.t),was=r.my;if(was===s.dataset.s)return;V.err='';r.my=s.dataset.s;draw();const d=await send(`PICK ${b.day} ${r.t} ${r.my==='u'?'UP':'DOWN'}`);if(d.error){r.my=was;V.err=why(d);}draw();}
    if(w){if(w.dataset.show==='1'&&!b.name){V.ask=true;draw();el.querySelector('.udn-f input').focus();return;}V.err='';w.disabled=true;const d=await send(w.dataset.show==='1'?'SHOW':'HIDE');if(d.error)V.err=why(d);draw();}});
  el.addEventListener('submit',async e=>{e.preventDefault();const n=e.target.querySelector('input').value.trim();if(!n)return;const d=await send('SHOW '+n);if(d.error){V.err=why(d);if(window.toast)toast(V.err);}else{V.err='';V.ask=false;}draw();});
  const tm=setInterval(()=>{if(!el.isConnected)return clearInterval(tm);if(!b.open)return;const s=b.lock-Date.now()/1000,c=el.querySelector('.udn-cd');if(s<=0){if(!late){late=1;send('').then(()=>{late=0;draw();});}}else if(c&&left(s))c.textContent=left(s);},20000);
  draw();return {update(nb){if(!busy){b=nb;draw();}}};
};
})();
