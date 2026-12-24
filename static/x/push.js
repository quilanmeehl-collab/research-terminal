// Alerts on this phone or computer (rt_push.py): one button, or the steps an iPhone needs first.
(()=>{
const CSS=`
.psh{max-width:640px;border:1px solid var(--line);border-radius:16px;padding:18px 20px;margin-bottom:22px;background:color-mix(in srgb,var(--panel2) 60%,transparent)}
.psh h3{margin:0 0 6px;font-size:16px;font-weight:650;color:var(--text)}
.psh p{margin:0 0 14px;font-size:13.5px;line-height:1.55;color:var(--body,var(--text));max-width:62ch;text-wrap:pretty}
.psh ol{margin:0 0 14px;padding-left:22px;font-size:14px;line-height:1.75;color:var(--text)}
.psh-go{display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:0 20px;border-radius:999px;border:0;background:var(--text);color:var(--bg,#000);font-family:inherit;font-weight:600;font-size:14px;cursor:pointer}
.psh-go[disabled]{opacity:.5;cursor:default}
.psh-b{display:inline-flex;align-items:center;min-height:36px;padding:0 14px;border-radius:999px;border:1px solid var(--line);background:none;color:var(--text);font-family:inherit;font-weight:500;font-size:13px;cursor:pointer}
.psh-r{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.psh-d{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-top:1px solid var(--line);font-size:13.5px;color:var(--text)}
.psh-d small{display:block;font-size:12px;color:var(--dim)}.psh-l{margin-top:16px}
.psh-n{border-top:1px solid var(--line);padding-top:12px;margin:14px 0 0!important;font-size:13px!important;color:var(--dim)!important}.psh-n b{color:var(--text);font-weight:600;overflow-wrap:anywhere}.psh-n .psh-b{min-height:0;padding:0;border:0;text-decoration:underline;text-underline-offset:3px;font-size:13px;margin-left:4px}
.psh-say:empty{display:none}.psh-say{font-size:13px;color:var(--dim);margin:12px 0 0!important;min-height:18px}
@media (max-width:820px){.psh{padding:16px}.psh-b{min-height:44px}.psh-go{width:100%}}`;
const un=s=>{const b=atob((s+'==='.slice((s.length+3)%4)).replace(/-/g,'+').replace(/_/g,'/')),a=new Uint8Array(b.length);for(let i=0;i<b.length;i++)a[i]=b.charCodeAt(i);return a;};
const UA=navigator.userAgent,iOS=/iPhone|iPad|iPod/.test(UA)||(/Macintosh/.test(UA)&&navigator.maxTouchPoints>1);
const alone=()=>navigator.standalone===true||matchMedia('(display-mode: standalone)').matches;
const can=()=>'serviceWorker' in navigator&&'PushManager' in window&&'Notification' in window;
const name=()=>{const d=/iPhone/.test(UA)?'iPhone':/iPad/.test(UA)||iOS?'iPad':/Android/.test(UA)?'Android phone':/Windows/.test(UA)?'Windows computer':/Mac/.test(UA)?'Mac':/Linux/.test(UA)?'Linux computer':'Device';
  const b=/Edg\//.test(UA)?'Edge':/SamsungBrowser/.test(UA)?'Samsung Internet':/Firefox|FxiOS/.test(UA)?'Firefox':/Chrome|CriOS/.test(UA)?'Chrome':/Safari/.test(UA)?'Safari':'';return d+(b&&!iOS?', '+b:'');};
const tag=async ep=>[...new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(ep)))].map(x=>x.toString(16).padStart(2,'0')).join('').slice(0,24);
const mine=async()=>{if(!can())return null;const r=await navigator.serviceWorker.getRegistration('/');return r?r.pushManager.getSubscription():null;};
const say=(S,t)=>{S.said=t;draw(S);};

async function on(S){
  const ask=await Notification.requestPermission();
  if(ask!=='granted')return say(S,ask==='denied'?'':'Nothing was changed. Tap the button again and choose Allow.');
  await navigator.serviceWorker.register('/sw.js',{scope:'/'});const r=await navigator.serviceWorker.ready;
  let sub=await r.pushManager.getSubscription();
  const same=sub&&sub.options&&sub.options.applicationServerKey&&btoa(String.fromCharCode(...new Uint8Array(sub.options.applicationServerKey)))===btoa(String.fromCharCode(...un(S.b.key)));
  if(sub&&!same){await sub.unsubscribe();sub=null;}
  if(!sub)sub=await r.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:un(S.b.key)});
  const d=await call('push',{a:'ADD',sub:sub.toJSON(),name:name()});
  if(d.error)return say(S,d.error.replace(/^\w+Error: /,''));
  S.b={...S.b,...d};S.id=await tag(sub.endpoint);say(S,'Alerts are on for this device. Send yourself a test to be sure.');
}
async function off(S,id){
  if(id===S.id){const s=await mine();if(s)await s.unsubscribe().catch(()=>{});}
  const d=await call('push',{a:'DEL '+id});if(!d.error)S.b={...S.b,...d};if(id===S.id)S.id='';say(S,d.error?'That did not work just now. Try again.':'Alerts are off for that device.');
}
function draw(S){
  const L=S.b.devices||[],here=S.id&&L.some(x=>x.id===S.id),perm=can()?Notification.permission:'';
  const others=L.filter(x=>x.id!==S.id);let h='';
  if(here)h=`<h3>Alerts are on for this device</h3><p>They come in even when the site is closed.</p><div class="psh-r"><button type="button" class="psh-b" data-do="test">Send a test</button><button type="button" class="psh-b" data-do="off" data-id="${esc(S.id)}">Turn off here</button></div>`;
  else if(iOS&&!alone())h=`<h3>Get alerts on this iPhone</h3><p>Apple allows alerts only for a site on your Home Screen. It takes a minute, once:</p><ol><li>Tap Share, then <b>Add to Home Screen</b>.</li><li>Open Terminal from your Home Screen and sign in.</li><li>Come back to this page there and turn alerts on.</li></ol>`;
  else if(!can())h=`<h3>Get alerts</h3><p>This browser cannot show alerts. Chrome, Edge, Firefox and Safari can.</p>`;
  else if(perm==='denied')h=`<h3>Alerts are blocked for this site</h3><p>You said no to alerts earlier, so the browser does not ask again. Open the site settings of your browser (the icon left of the address), allow notifications, and reload this page.</p>`;
  else h=`<h3>Get alerts on this ${/iPhone|iPad|Android/.test(UA)||iOS?'phone':'computer'}</h3><p>One tap, no other app needed. Your price levels, filings and the morning digest come in even when the site is closed.</p><button type="button" class="psh-go" data-do="on">Turn on alerts</button>`;
  if(others.length)h+=`<div class="psh-l">${others.map(x=>`<div class="psh-d"><span>${esc(x.name)}<small>since ${new Date(x.at*1000).toLocaleDateString('en-US',{month:'short',day:'numeric'})}</small></span><button type="button" class="psh-b" data-do="off" data-id="${esc(x.id)}" aria-label="Turn off alerts on ${esc(x.name)}">Turn off</button></div>`).join('')}</div>`;
  const N=S.b.ntfy||{};   // the second way, for browsers that cannot do this and for whoever used it before
  h+=N.on?`<p class="psh-n">${L.length?'If no device of yours takes an alert, it goes':'Until then alerts go'} to the free ntfy app: install it, tap +, and subscribe to <b>${esc(N.topic)}</b>. Keep that name to yourself, whoever knows it can read your alerts.<br><button type="button" class="psh-b" style="margin-left:0" data-do="ntest">Test the app</button> <button type="button" class="psh-b" data-run="ALRT NTFY OFF">Stop using it</button></p>`
    :!can()||perm==='denied'||(iOS&&!alone())?`<p class="psh-n">Another way is the free ntfy app.<button type="button" class="psh-b" data-run="ALRT NTFY ON">Set it up</button></p>`:'';
  S.el.innerHTML=h+`<p class="psh-say" role="status">${esc(S.said||'')}</p>`;
}
window.RTX.push=(el,b)=>{
  RTX.css('push',CSS);el.style.width='100%';el.innerHTML='<div class="psh"></div>';
  const S={b,el:el.firstChild,id:'',said:''};draw(S);
  mine().then(async s=>{if(!s)return;const id=await tag(s.endpoint);S.id=id;
    if(!(S.b.devices||[]).some(x=>x.id===id)&&Notification.permission==='granted'&&S.b.lost!==0)S.id='';draw(S);}).catch(()=>{});
  S.el.addEventListener('click',async e=>{const t=e.target.closest('[data-do]');if(!t||S.busy)return;S.busy=true;t.disabled=true;
    try{if(t.dataset.do==='on')await on(S);else if(t.dataset.do==='off')await off(S,t.dataset.id);
      else if(t.dataset.do==='ntest'){const d=await call('alrt',{a:'TEST'});say(S,d.error?d.error.replace(/^\w+Error: /,''):'Sent to the ntfy app. Nothing there? Check that you subscribed to exactly the name above.');}
      else{const d=await call('push',{a:'TEST'});say(S,d.error?d.error.replace(/^\w+Error: /,''):d.said);}}
    catch(x){say(S,'That did not work in this browser. Try Chrome, Edge, Firefox or Safari.');}
    S.busy=false;t.disabled=false;});
  return {update(nb){S.b={...S.b,...nb};draw(S);}};
};
})();
