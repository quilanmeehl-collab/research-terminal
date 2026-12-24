// Practice account: what you start with. On the paper page and on the phone's Trade tab, on top until the first trade, at the end after that.
(()=>{
const CSS=`
.pst{border-top:1px solid var(--line);padding:18px 0 8px;margin-top:20px;max-width:640px}
.pst.one{border-top:0;padding-top:4px;margin-top:6px}
.pst h3{font-size:15px;font-weight:650;margin:0 0 5px;color:var(--text)}
.pst p{font-size:13.5px;line-height:1.5;margin:0 0 12px;color:var(--body,var(--dim))}
.pst-r{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.pst-c{all:unset;box-sizing:border-box;cursor:pointer;min-height:38px;padding:0 15px;display:inline-flex;align-items:center;border-radius:999px;border:1px solid var(--line);font-size:13.5px;font-weight:600;color:var(--text);font-variant-numeric:tabular-nums}
.pst-c.on{border-color:var(--text);background:color-mix(in srgb,var(--text) 12%,transparent)}.pst-c:focus-visible{outline:2px solid var(--text);outline-offset:2px}
.pst-r input{width:138px;box-sizing:border-box;height:38px;border-radius:999px;border:1px solid var(--line);background:color-mix(in srgb,var(--bg,#000) 45%,transparent);color:var(--text);font-family:inherit;font-weight:600;font-size:13.5px;padding:0 15px;outline:none}
.pst-r input:focus{border-color:color-mix(in srgb,var(--text) 55%,transparent)}.pst-r input::placeholder{font-weight:500;color:var(--dim)}
.pst .go{all:unset;box-sizing:border-box;cursor:pointer;min-height:42px;padding:0 20px;border-radius:12px;background:var(--text);color:var(--bg,#0b0d16);font-size:14px;font-weight:650;display:inline-flex;align-items:center;justify-content:center}
.pst .go[hidden]{display:none}.pst .go.sure{background:#ff7a70;color:#2a0806}.pst .go:focus-visible{outline:2px solid var(--text);outline-offset:3px}.pst .go[disabled]{opacity:.55}
.pst .er{margin:10px 0 0;color:#ff7a70;font-size:13px}.pst .er:empty{display:none}
@media (max-width:820px){.pst-c,.pst-r input{min-height:44px;height:44px}.pst .go{width:100%;min-height:48px}.pst-r input{flex:1 1 130px;font-size:16px}}`;
window.RTX.pstart=(el,b,p)=>{
  RTX.css('pstart',CSS);const money=v=>'$'+nf(v,0),fresh=!b.n;let v=b.start,sure=false;
  el.innerHTML=`<div class="pst${fresh?' one':''}"><h3>${fresh?'How much would you really start with?':'Start over'}</h3>
   <p>${fresh?`You have ${money(b.start)} of pretend money. Practice teaches more with an amount you would really have, and you can buy a part of a share.`:'Pick an amount. This clears your practice trades, and your return starts again from zero.'}</p>
   <div class="pst-r">${b.sizes.map(x=>`<button type="button" class="pst-c" data-v="${x}">${money(x)}</button>`).join('')}<input inputmode="numeric" autocomplete="off" placeholder="Other amount" aria-label="Another amount in dollars"></div>
   <button type="button" class="go"></button><p class="er" role="alert"></p></div>`;
  const q=s=>el.querySelector(s),go=q('.go'),i=q('input'),er=q('.er');
  const draw=()=>{el.querySelectorAll('.pst-c').forEach(c=>{const on=+c.dataset.v===v&&!i.value;c.classList.toggle('on',on);c.setAttribute('aria-pressed',on);});
    go.hidden=fresh&&v===b.start;go.classList.toggle('sure',sure);go.textContent=!(v>0)?'Type an amount':sure?`Yes, clear my trades and start with ${money(v)}`:`${fresh?'Start':'Start over'} with ${money(v)}`;};
  const pick=x=>{v=x;sure=false;er.textContent='';draw();};
  q('.pst-r').addEventListener('click',e=>{const c=e.target.closest('.pst-c');if(c){i.value='';pick(+c.dataset.v);}});
  i.addEventListener('input',()=>pick(i.value.trim()?Math.round(parseFloat(i.value.replace(/[$,\s]/g,'')))||0:b.start));
  i.addEventListener('keydown',e=>{if(e.key==='Enter')go.click();});
  go.addEventListener('click',async()=>{
    if(!(v>=b.least&&v<=b.most)){er.textContent=`Pick an amount from ${money(b.least)} to ${money(b.most)}.`;return;}
    if(!fresh&&!sure){sure=true;draw();return;}
    go.setAttribute('disabled','');let d;try{d=await call('paper',{a:'RESET CONFIRM '+v});}catch(e){d={error:'x'};}go.removeAttribute('disabled');
    if(!d||d.error){er.textContent=String(d&&d.error||'').replace(/^\w+Error:\s*/,'').replace(/^x?$/,'That did not work just now. Try again.');return;}
    dispatchEvent(new CustomEvent('rt-share',{detail:{say:`You have ${money(v)} of pretend money.`}}));if(p&&p.fn==='PAPER')load(p,'force');});
  draw();return {};
};
})();
