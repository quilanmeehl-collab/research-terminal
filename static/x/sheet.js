// Files that are not plain text, for the journal: Excel workbooks, saved web pages with tables in them (MetaTrader reports, older "xls" exports)
// and zips with a CSV inside. Everything is opened right here in the browser and handed on as CSV text; the file itself is never sent.
(()=>{
const MOST=48e6,no=t=>{throw new Error(t);},NS='*';
const OLD='That is an older Excel file, or one with a password. Open it in Excel or Google Sheets and save it as .xlsx or CSV.';
const cell=v=>{v=String(v==null?'':v).replace(/\u0000/g,'');return /[",;\t\r\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v;};
const csv=R=>R.map(r=>r.map(cell).join(',')).join('\n');

/* ---------- zip */
function list(buf){const d=new DataView(buf),n=buf.byteLength;let e=n-22;for(const stop=Math.max(0,n-65600);e>=stop;e--)if(d.getUint32(e,true)===0x06054b50)break;if(e<0||n<22||d.getUint32(e,true)!==0x06054b50)no('That file is cut short. Download it again.');
  let k=d.getUint16(e+10,true),p=d.getUint32(e+16,true);const F={};while(k-->0&&p+46<=n&&d.getUint32(p,true)===0x02014b50){const L=d.getUint16(p+28,true);
    F[new TextDecoder().decode(new Uint8Array(buf,p+46,L))]={how:d.getUint16(p+10,true),size:d.getUint32(p+20,true),at:d.getUint32(p+42,true),lock:d.getUint16(p+8,true)&1};p+=46+L+d.getUint16(p+30,true)+d.getUint16(p+32,true);}
  return F;}
async function part(buf,f,left){if(f.lock)no(OLD);const d=new DataView(buf),s=f.at+30+d.getUint16(f.at+26,true)+d.getUint16(f.at+28,true),raw=new Uint8Array(buf,s,f.size);if(f.how===0)return raw;if(f.how!==8)no('That file is packed in a way this page cannot open. Save it as CSV instead.');
  if(!window.DecompressionStream)no('This browser is too old to open Excel files. Save it as CSV instead.');const rd=new Blob([raw]).stream().pipeThrough(new DecompressionStream('deflate-raw')).getReader(),P=[];let n=0;
  for(;;){const {done,value}=await rd.read();if(done)break;n+=value.length;if(n>left){rd.cancel().catch(()=>{});no('That file is too big. Export a shorter period, or save it as CSV.');}P.push(value);}
  const o=new Uint8Array(n);let k=0;P.forEach(x=>{o.set(x,k);k+=x.length;});return o;}

/* ---------- Excel */
const xml=u=>new DOMParser().parseFromString(new TextDecoder().decode(u),'application/xml'),all=(n,t)=>[...n.getElementsByTagNameNS(NS,t)];
const col=r=>{let n=0;for(const c of r){const k=c.charCodeAt(0);if(k<65||k>90)break;n=n*26+k-64;}return n-1;};
const words=n=>all(n,'t').filter(t=>!t.parentNode||t.parentNode.localName!=='rPh').map(t=>t.textContent).join('');
// Excel keeps a date as a number and says in the cell's format that it is one
const isDay=(id,code)=>id>=14&&id<=22||id>=27&&id<=36||id>=45&&id<=47||id>=50&&id<=58||!!code&&/[ymdhs]/i.test(code.replace(/"[^"]*"|\\.|_.|\*.|\[(?!h|m|s)[^\]]*\]/gi,'').replace(/general/gi,''));
function when(v,late){const t=x=>new Date(x*1000).toISOString();if(v<1)return t(Math.round(v*86400)).slice(11,19);const s=Math.round((v+(late?1462:0))*86400),z=t(s-25569*86400);return s%86400?z.slice(0,19).replace('T',' '):z.slice(0,10);}
async function excel(buf,F){let left=MOST;const get=async n=>{const f=F[n];if(!f)return null;const u=await part(buf,f,left);left-=u.length;return xml(u);};
  const wb=await get('xl/workbook.xml');if(!wb)no('That does not look like an Excel file with tables in it. Save it as CSV instead.');const rel={},R=await get('xl/_rels/workbook.xml.rels');if(R)all(R,'Relationship').forEach(r=>rel[r.getAttribute('Id')]=r.getAttribute('Target'));
  const late=all(wb,'workbookPr').some(x=>/^(1|true)$/.test(x.getAttribute('date1904')||'')),SS=await get('xl/sharedStrings.xml'),S=SS?all(SS,'si').map(words):[],ST=await get('xl/styles.xml'),code={},fmt=[];
  if(ST){all(ST,'numFmt').forEach(x=>code[x.getAttribute('numFmtId')]=x.getAttribute('formatCode')||'');const xs=all(ST,'cellXfs')[0];if(xs)all(xs,'xf').forEach(x=>{const id=+x.getAttribute('numFmtId')||0;fmt.push(isDay(id,code[id]));});}
  const out=[];for(const sh of all(wb,'sheet').slice(0,30)){const id=[...sh.attributes].find(a=>a.localName==='id'&&a.name!=='id'&&a.name!=='sheetId'),to=id&&rel[id.value];if(!to)continue;const doc=await get(to.startsWith('/')?to.slice(1):'xl/'+to);if(!doc)continue;const T=[];
    for(const r of all(doc,'row')){const row=[];let i=0;for(const c of all(r,'c')){const ref=c.getAttribute('r'),k=ref?col(ref):i;i=k+1;if(k>199)continue;const t=c.getAttribute('t'),ve=all(c,'v')[0],v=ve?ve.textContent:'';
        const x=t==='s'?S[+v]||'':t==='inlineStr'?words(c):t==='b'?(v==='1'?'TRUE':'FALSE'):t==='e'?'':t==='str'||t==='d'?v:v===''?'':fmt[+c.getAttribute('s')||0]&&+v>=0&&+v<2958466?when(+v,late):String(+Number(v).toPrecision(14));while(row.length<k)row.push('');row[k]=x.trim();}
      if(row.some(x=>x))T.push(row);if(T.length>60000)no('That file is too big. Export a shorter period, or save it as CSV.');}
    if(T.length>1)out.push({name:sh.getAttribute('name')||'Sheet',rows:T.length,csv:csv(T)});}
  return out;}

/* ---------- a saved web page */
function decode(u){const b=u[0],c=u[1];if(b===255&&c===254)return new TextDecoder('utf-16le').decode(u);if(b===254&&c===255)return new TextDecoder('utf-16be').decode(u);if(!c&&u[3]===0)return new TextDecoder('utf-16le').decode(u);try{return new TextDecoder('utf-8',{fatal:true}).decode(u);}catch(e){return new TextDecoder('windows-1252').decode(u);}}
function page(t){const T=[];new DOMParser().parseFromString(t,'text/html').querySelectorAll('tr').forEach(r=>{const row=[...r.cells].filter(c=>!c.classList.contains('hidden')&&!c.querySelector('table')).map(c=>c.textContent.replace(/[\s\u00a0]+/g,' ').trim());if(row.some(x=>x))T.push(row);});return T;}

// {text} for one table, {sheets:[{name,rows,csv}]} for a workbook, null when the file is plain text already
RTX.sheet=async file=>{const buf=await file.arrayBuffer(),u=new Uint8Array(buf),is=(...b)=>b.every((x,i)=>u[i]===x);
  if(is(0x25,0x50,0x44,0x46))no('A PDF cannot be read. Look for CSV or Excel where you got it, or copy the rows and paste them here.');
  if(is(0xd0,0xcf,0x11,0xe0))no(OLD);
  if(is(0x50,0x4b)){const F=list(buf),N=Object.keys(F);if(F['xl/workbook.xml']){const s=await excel(buf,F);if(!s.length)no('That workbook has no table in it.');return {sheets:s};}
    if(N.some(n=>/^Index\/|\.iwa$/.test(n)))no('That is a Numbers file. In Numbers choose File, Export To, CSV, and bring that in.');
    const in_=N.filter(n=>/\.(csv|txt|tsv)$/i.test(n)&&!/^__MACOSX/.test(n)).slice(0,20);if(!in_.length)no('That zip has no CSV in it. Unpack it and bring in the file with your trades.');let left=MOST;const s=[];for(const n of in_){const x=await part(buf,F[n],left);left-=x.length;const t=decode(x);s.push({name:n.split('/').pop(),rows:t.split('\n').length,csv:t});}return {sheets:s};}
  const t=decode(u);if(/^\s*(<!|<html|<table|<\?xml|<head|<meta)/i.test(t.replace(/^\ufeff/,''))){if(/<Workbook[\s>]/.test(t.slice(0,3000)))no(OLD);const T=page(t);if(T.length<2)no('There is no table in that page.');return {text:csv(T)};}
  return null;};
})();
