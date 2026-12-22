// journal page, see RTX in index.html. A very plain view of what the engine answers, only to try it: the designed page replaces this file.
(()=>{
const money=v=>v==null?'':(v<0?'-$':'$')+Math.abs(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
const ask=async(a,args)=>{const d=await call('journal',{a,raw:args?JSON.stringify(args):''});if(d.error)throw new Error(d.error.replace(/^\w+Error: /,''));return d.blocks[0];};
const table=(head,rows)=>`<div style="overflow-x:auto"><table class="tbl" style="width:100%;text-align:left"><tr>${head.map(h=>`<th>${esc(h)}</th>`).join('')}</tr>${rows.map(r=>`<tr>${r.map(c=>`<td>${esc(c==null?'':String(c))}</td>`).join('')}</tr>`).join('')}</table></div>`;
const trades=list=>table(['Opened','Account','Symbol','Side','Size','Net','Setup','Rules'],list.map(t=>[t.entry_time,t.account,t.symbol,t.side,t.qty,t.open?'open':money(t.net),t.setup,t.broken.map(x=>x.name).join(', ')]));
function show(b){
  if(b.view==='home'){const s=b.stats;return `<p>${b.empty?'No trades yet. Bring in a file.':`${esc(b.from||'')} to ${esc(b.to||'')}: ${money(s.net)} over ${s.trades} trades, ${s.win_rate??0}% won, fees ${money(s.fees)}.`}</p>${b.standouts.map(x=>`<p>${esc(x)}</p>`).join('')}${trades(b.recent)}`;}
  if(b.view==='trades')return `<p>${b.total} trades</p>${trades(b.trades)}`;
  if(b.view==='accounts')return table(['Account','Fills','Trades'],b.accounts.map(a=>[a.name,a.fills,a.trades]))+
    '<p>Bring in a file (CSV from your broker): <input type="file" data-file accept=".csv,.txt"></p><div data-check></div>';
  return `<pre style="white-space:pre-wrap">${esc(JSON.stringify(b,null,1).slice(0,20000))}</pre>`;
}
RTX.journal=(el,first)=>{
  const draw=b=>{el.innerHTML='<p>'+[['home','Overview'],['trades','All trades'],['days','Days'],['stats','Statistics'],['rules','My rules'],['accounts','Bring in trades']]
    .map(([v,n])=>`<button type="button" data-v="${v}">${n}</button>`).join(' ')+'</p>'+show(b);};
  const fail=e=>{const n=document.createElement('div');n.className='note warn';n.textContent=e.message;el.appendChild(n);};
  el.onclick=e=>{const v=e.target.dataset&&e.target.dataset.v;if(v)ask(v).then(draw,fail);};
  el.onchange=async e=>{if(!e.target.matches('[data-file]')||!e.target.files[0])return;
    const f=e.target.files[0],box=el.querySelector('[data-check]');
    try{if(f.size>3145728)throw new Error('That file is over 3 MB. Export a shorter date range.');
      const args={account:'new',name:f.name,text:await f.text()},c=await ask('import_check',args);
      box.innerHTML=`<p>${esc(c.label||'Not recognised')}: ${c.new} new fills.</p>${c.problems.concat(c.notes).map(x=>`<p>${esc(x)}</p>`).join('')}`+
        table(['Time','Symbol','Side','Size','Price'],c.sample.map(s=>[s.time,s.symbol,s.side,s.qty,s.price]))+(c.ready?'<button type="button" data-go>Add these fills</button>':'<p>This plain page cannot answer the questions about this file.</p>');
      const go=box.querySelector('[data-go]'),key=Math.random().toString(36).slice(2);
      if(go)go.onclick=()=>ask('import_confirm',{...args,key}).then(r=>{box.innerHTML=`<p>${esc(r.msg)}</p>`;},fail);
    }catch(x){fail(x);}};
  draw(first);
  return {update:draw};
};
})();
