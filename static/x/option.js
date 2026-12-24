// One option in plain words (rt_option.py). The sentences come ready from the server, this draws them and the table of prices and dates.
(()=>{
const CSS=`
.opn{container-type:inline-size;width:100%;font-variant-numeric:tabular-nums}
.opn-top{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px;margin-bottom:18px}
.opn .opn-top .tabs{margin:0;padding:0}.opn-top .tab{min-width:64px;min-height:38px;justify-content:center;text-align:center}
.opn-f{display:inline-flex;align-items:center;gap:8px;font-size:13px;color:var(--dim)}
.opn-f select{height:38px;border-radius:11px;border:1px solid var(--line);background:color-mix(in srgb,var(--bg,#000) 45%,transparent);color:var(--text);font-family:inherit;font-weight:600;font-size:14px;padding:0 10px;outline:none;color-scheme:dark}body.paper .opn-f select{color-scheme:light}
.opn-f select:focus-visible{border-color:var(--text)}
.opn-b{all:unset;box-sizing:border-box;cursor:pointer;width:38px;height:38px;border-radius:11px;border:1px solid var(--line);display:grid;place-items:center;font-size:18px;color:var(--text)}.opn-b:focus-visible{outline:2px solid var(--text);outline-offset:2px}.opn-b[disabled]{opacity:.35}
.opn-say{font-size:18px;line-height:1.5;margin:0 0 8px;color:var(--text);max-width:66ch;text-wrap:pretty}
.opn-odds{font-size:14px;line-height:1.55;margin:0 0 20px;color:var(--body,var(--text));max-width:70ch;text-wrap:pretty}
.opn-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:0 28px;margin:0 0 24px;border-top:1px solid var(--line)}
.opn-facts div{padding:12px 0;border-bottom:1px solid var(--line)}.opn-facts small{display:block;font-size:12.5px;line-height:1.35;color:var(--dim);margin-bottom:3px}.opn-facts b{font-size:18px;font-weight:650}
.opn h3{font-size:15px;font-weight:650;margin:0 0 4px;color:var(--text)}.opn-q{font-size:12.5px;line-height:1.5;color:var(--dim);margin:0 0 10px;max-width:74ch}
.opn .opn-t{border-collapse:separate!important;border-spacing:3px!important;width:100%;max-width:640px;font-size:13.5px;margin:0 0 24px -3px;table-layout:fixed}
.opn-t th{background:none;font-weight:500;font-size:12.5px;color:var(--dim);padding:4px 6px;text-align:center;border:0}.opn-t th:first-child{text-align:left;padding-left:3px}
.opn .opn-t td,.opn .opn-t th{border:0!important}.opn-t td{padding:9px 6px;text-align:center;border-radius:7px;color:var(--text);font-weight:600}.opn-t td:first-child{text-align:left;padding-left:3px;background:none;font-weight:500;color:var(--dim)}
.opn-t tr.need td:first-child{color:var(--text);font-weight:700}.opn-t tr.need td:first-child::after{content:"needed";display:block;font-size:11px;font-weight:500;color:var(--dim)}
.opn-sz{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;font-size:14px;color:var(--body,var(--text));margin-bottom:24px}.opn-sz input{width:104px;height:42px;box-sizing:border-box;border-radius:11px;border:1px solid var(--line);background:color-mix(in srgb,var(--bg,#000) 45%,transparent);color:var(--text);font-family:inherit;font-weight:600;font-size:16px;padding:0 12px;outline:none}.opn-sz input:focus{border-color:color-mix(in srgb,var(--text) 55%,transparent)}.opn-sz b{font-weight:650}
.opn-w{list-style:none;margin:0 0 8px;padding:0;max-width:74ch}.opn-w li{font-size:13.5px;line-height:1.55;color:var(--body,var(--text));padding:9px 0 9px 16px;border-left:3px solid color-mix(in srgb,var(--text) 28%,transparent);margin-bottom:8px}
@media (max-width:820px){.opn-say{font-size:17px}.opn-top{gap:10px}.opn-top .tabs{width:100%}.opn-top .tab{flex:1 1 0;min-height:44px}.opn-f select{height:44px;font-size:16px;flex:1 1 auto;min-width:0}.opn-b{width:44px;height:44px;flex:none}.opn-f{flex:1 1 100%}.opn-f>span{display:none}.opn-t{font-size:13px}.opn-t td,.opn-t th{padding-left:3px;padding-right:3px}.opn-facts{grid-template-columns:repeat(2,minmax(0,1fr));gap:0 18px}}
.opn.sm .opn-say{font-size:14.5px}.opn.sm .opn-w,.opn.sm .opn-sz,.opn.sm .opn-q{display:none}`;
const store={get(k){try{return localStorage.getItem(k)||'';}catch(e){return '';}},set(k,v){try{localStorage.setItem(k,v);}catch(e){}}};
const usd=v=>(v>0?'+':v<0?'\u2212':'')+'$'+nf(Math.abs(v),0);
const price=v=>nf(v,v<20&&v%1?2:v%1?(v*10%1?2:1):0);
function draw(el,b,p){
  const up=css('--up')||'#3ddc84',dn=css('--dn')||'#ff7a70',i=b.strikes.indexOf(b.k),pay=b.cost;
  const cell=v=>{const f=Math.min(1,Math.abs(v)/Math.max(1,pay)),a=Math.round((v>0?14+f*34:v<0?10+f*30:6));return `<td style="background:color-mix(in srgb,${v>0?up:v<0?dn:'var(--text)'} ${a}%,transparent)">${v===0?'$0':usd(v)}</td>`;};
  el.innerHTML=`<div class="opn${p.desk?' sm':''}"><div class="opn-top"><div class="tabs" role="tablist"><span class="tab${b.call?' on':''}" role="button" tabindex="0" data-side="C">Call</span><span class="tab${b.call?'':' on'}" role="button" tabindex="0" data-side="P">Put</span></div>
    <label class="opn-f"><span>Strike</span><button type="button" class="opn-b" data-step="-1" aria-label="Lower strike"${i<=0?' disabled':''}>\u2212</button><select data-f="strike" aria-label="Strike">${b.strikes.map(k=>`<option value="${k}"${k===b.k?' selected':''}>${price(k)}</option>`).join('')}</select><button type="button" class="opn-b" data-step="1" aria-label="Higher strike"${i>=b.strikes.length-1?' disabled':''}>+</button></label>
    <label class="opn-f"><span>Ends</span><select data-f="exp" aria-label="Expiration">${b.exps.map(e=>`<option value="${e[0]}"${e[0]===b.exp?' selected':''}>${esc(e[1])}</option>`).join('')}</select></label></div>
   ${b.first?`<p class="opn-q" style="margin-bottom:14px">${esc(b.first)}</p>`:''}<p class="opn-say">${esc(b.say)}</p><p class="opn-odds">${esc(b.odds)}</p>
   ${b.facts.length?`<div class="opn-facts">${b.facts.map(f=>`<div><small>${esc(f[0])}</small><b class="${f[1]>0?'up':f[1]<0?'dn':''}">${f[1]===0?'$0':usd(f[1])}</b></div>`).join('')}</div>`:''}
   ${b.rows?`<h3>What you have made or lost</h3><p class="opn-q">One contract, by where ${esc(b.t.replace('^',''))} stands and when. It assumes that the option market stays as nervous as now.</p>
    <table class="opn-t"><thead><tr><th>Price</th>${b.cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${b.rows.map(r=>`<tr class="${r.need?'need':''}"><td>${price(r.p)}</td>${r.v.map(cell).join('')}</tr>`).join('')}</tbody></table>`:''}
   <h3>How many?</h3><div class="opn-sz"><label for="opn_r">The most you are ready to lose: $</label><input id="opn_r" inputmode="decimal" autocomplete="off"><span class="opn-n" aria-live="polite"></span></div>
   ${b.flags.length?`<h3>Good to know</h3><ul class="opn-w">${b.flags.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>`:''}</div>`;
  const q=s=>el.querySelector(s),r=q('#opn_r'),n=q('.opn-n');r.value=store.get('rt_opt_risk')||'100';
  const size=()=>{const v=parseFloat(r.value.replace(/[$,\s]/g,'')),c=v>0?Math.floor(v/pay+1e-9):0;n.innerHTML=!(v>0)?'':c<1?`One contract costs more than that. ${b.call?'A higher strike':'A lower strike'} costs less, but it needs a bigger move.`:`<b>${nf(c,0)} contract${c===1?'':'s'}</b>, $${nf(c*pay,0)} in all.`;};size();
  r.addEventListener('input',()=>{store.set('rt_opt_risk',r.value);size();});
  const go=x=>{p.params={...p.params,side:b.call?'C':'P',strike:b.k,exp:b.exp,...x};p.a='';load(p);};
  q('.opn-top').addEventListener('click',e=>{const s=e.target.closest('[data-side]');if(s&&!s.classList.contains('on'))return go({side:s.dataset.side});const st=e.target.closest('[data-step]');if(st&&!st.disabled){e.preventDefault();const k=b.strikes[i+ +st.dataset.step];if(k!=null)go({strike:k});}});
  el.querySelectorAll('select').forEach(s=>s.addEventListener('change',()=>go({[s.dataset.f]:s.value})));
}
window.RTX.option=(el,b,p)=>{RTX.css('option',CSS);el.style.width='100%';draw(el,b,p);return {update(nb){if(el.contains(document.activeElement)&&/INPUT|SELECT/.test(document.activeElement.tagName)&&nb.what===b.what)return;b=nb;draw(el,b,p);}};};
})();
