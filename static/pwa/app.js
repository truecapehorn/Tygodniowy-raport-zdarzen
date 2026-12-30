const $=s=>document.querySelector(s), f=$('#f'), say=t=>$('#msg').textContent=t;
let machines=[], photo=null, sending=false;
if('serviceWorker' in navigator) navigator.serviceWorker.register('/mobile/sw.js');

const db=new Promise((ok,no)=>{const r=indexedDB.open('parts',1);
  r.onupgradeneeded=()=>r.result.createObjectStore('q',{keyPath:'client_id'});
  r.onsuccess=()=>ok(r.result); r.onerror=()=>no(r.error)});
async function store(mode,fn){const t=(await db).transaction('q',mode), r=fn(t.objectStore('q'));
  return new Promise((ok,no)=>{t.oncomplete=()=>ok(r.result); t.onabort=()=>no(t.error)})}
const all=()=>store('readonly',s=>s.getAll());

function normalizeSearch(value){return value.normalize('NFD').replace(/[\u0300-\u036f]/g,'')
  .toLowerCase().replace(/[|,;]+/g,' ').trim()}
function options(){const query=normalizeSearch($('#q').value).split(/\s+/).filter(Boolean),
  sel=f.machine_id, old=sel.value;
  const found=machines.map(m=>({machine:m,option:new Option(
    [m.name,m.machine_type,m.serial_number].join(' | '),m.id)}))
    .filter(({machine,option})=>query.every(term=>normalizeSearch(
      [machine.name,machine.machine_type,machine.serial_number].join(' ')
    ).includes(term))||option.value===old);
  sel.replaceChildren(new Option('– wybierz –',''),...found.map(({option})=>option));
  sel.value=old}
async function loadMachines(){
  try{const r=await fetch('/mobile/api/machines'); if(r.redirected||!r.ok)throw 0;
    localStorage.machines=await r.text()}catch{say('Tryb offline: używam zapisanej listy maszyn.')}
  machines=JSON.parse(localStorage.machines||'[]'); options()}
$('#q').oninput=options;

async function shrink(file){const b=await createImageBitmap(file), k=Math.min(1,1280/Math.max(b.width,b.height));
  const c=document.createElement('canvas'); c.width=b.width*k; c.height=b.height*k;
  c.getContext('2d').drawImage(b,0,0,c.width,c.height);
  return new Promise(ok=>c.toBlob(ok,'image/jpeg',.8))}
function setPhoto(blob){photo=blob; $('#preview').hidden=$('#nophoto').hidden=!blob;
  if(blob)$('#preview').src=URL.createObjectURL(blob)}
async function selectPhoto(e){if(e.target.files[0])setPhoto(await shrink(e.target.files[0]))}
$('#photo').onchange=selectPhoto;
$('#photo-camera').onchange=selectPhoto;
$('#nophoto').onclick=()=>{setPhoto(null); $('#photo').value=$('#photo-camera').value=''};

const load=src=>new Promise((ok,no)=>{const s=document.createElement('script');
  s.src=src; s.onload=ok; s.onerror=no; document.head.append(s)});
async function barcode(file){
  if('BarcodeDetector' in window){const r=await new BarcodeDetector().detect(await createImageBitmap(file));
    return r[0]?.rawValue}
  await load('https://cdn.jsdelivr.net/npm/html5-qrcode@2.3.8/html5-qrcode.min.js');
  const d=document.body.appendChild(document.createElement('div')); d.id='reader'; d.hidden=true;
  try{return await new Html5Qrcode('reader').scanFile(file,false)}catch{}finally{d.remove()}}
function assign(field,text){const i=f[field];
  if(!i.value||i.value===text||confirm(`Zastąpić „${i.value}” tekstem „${text}”?`))i.value=text}
function chip(text,fields=[['Nazwa','name'],['+','append'],['SKU','sku']]){
  const row=document.createElement('div'), s=document.createElement('span');
  row.className='row'; s.textContent=text; row.append(s);
  for(const [label,field] of fields){const b=document.createElement('button');
    b.type='button'; b.textContent=label;
    if(field==='append')b.title='Doklej do nazwy';
    b.onclick=()=>field==='append'?f.name.value=`${f.name.value} ${text}`.trim():assign(field,text); row.append(b)}
  $('#lines').append(row)}
function group(title,texts,fields){if(!texts.length)return;
  const h=document.createElement('strong'); h.className='upload-heading'; h.textContent=title;
  $('#lines').append(h); texts.forEach(text=>chip(text,fields))}
$('#scan').onchange=async e=>{const file=e.target.files[0]; if(!file)return;
  $('#lines').replaceChildren(); say('Sprawdzam kod kreskowy…');
  let code;
  try{code=await barcode(file)}
  catch(error){console.warn('Nie udało się odczytać kodu kreskowego; przechodzę do OCR.',error)}
  let found={skus:[],names:[],lines:[]}, failed=false;
  try{
    say('Ładuję moduł OCR…');
    await load('https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js');
    let pass=0;
    const worker=await Tesseract.createWorker(['eng','pol'],1,{logger:({status,progress})=>{
      const percent=Number.isFinite(progress)?` ${Math.round(progress*100)}%`:'';
      if(status==='recognizing text'){if(progress===0)pass++; say(`Czytam etykietę (odczyt ${pass||1})…${percent}`)}
      else say(`${status==='loading language traineddata'?'Pobieram dane językowe OCR…':'Przygotowuję OCR…'}${percent}`);
    }});
    try{
      const image=await createImageBitmap(file);
      const make=(width,height)=>Object.assign(document.createElement('canvas'),{width,height});
      try{found=parseLabel(await scanLabel(image,worker,make))}finally{image.close()}
    }finally{await worker.terminate()}
  }catch(error){failed=true; console.error('Rozpoznawanie OCR nie powiodło się.',error)}
  /* Numer z opisanego pola etykiety (MAT, Art.Nr…) ma pierwszeństwo przed kodem kreskowym;
     kod wygrywa, gdy zawiera niepełny odczyt OCR albo etykieta nie ma opisanego numeru. */
  let skus=found.skus;
  if(code)skus=!found.labeled||(skus[0]&&code.includes(skus[0]))?[...new Set([code,...skus])]:[...new Set([...skus,code])];
  const filled=[];
  for(const [field,value,label] of [['sku',skus[0],'SKU'],['name',found.names[0],'nazwę']])
    if(value&&!f[field].value){f[field].value=value; filled.push(label)}
  group('SKU / indeks',skus,[['SKU','sku']]);
  group('Nazwa',found.names,[['Nazwa','name'],['+','append']]);
  if(found.lines.length){const d=document.createElement('details'), t=document.createElement('summary');
    t.textContent='Wszystkie odczytane linie'; d.append(t); $('#lines').append(d);
    found.lines.forEach(text=>{chip(text); d.append($('#lines').lastChild)})}
  e.target.value='';
  say(filled.length?`Uzupełniono ${filled.join(' i ')} – sprawdź z etykietą.`:
    skus.length||found.names.length?'Wybierz propozycję poniżej.':
    failed?'OCR nie jest dostępny. Sprawdź połączenie z internetem i spróbuj ponownie.':
    'Nie udało się odczytać tekstu. Zrób wyraźniejsze zdjęcie etykiety z bliska.')};

async function show(){const items=await all();
  $('#queue').replaceChildren(...items.map(it=>{const d=document.createElement('div'), b=document.createElement('button');
    d.className='row'; const s=document.createElement('span');
    s.textContent=`${it.name} × ${it.quantity} ${it.error||''}`;
    b.textContent='Usuń'; b.onclick=async()=>{if(confirm('Usunąć pozycję?')){await store('readwrite',q=>q.delete(it.client_id)); show()}};
    d.append(s,b); return d}))}
f.onsubmit=async e=>{e.preventDefault();
  const item={...Object.fromEntries(new FormData(f)),photo,client_id:Date.now()+'-'+Math.random().toString(36).slice(2)};
  await store('readwrite',s=>s.put(item));
  const keep=f.machine_id.value; f.reset(); f.machine_id.value=keep;
  setPhoto(null); $('#photo').value=$('#photo-camera').value=$('#scan').value=''; $('#lines').replaceChildren();
  say('Zapisano na telefonie.'); show()};
$('#send').onclick=async()=>{if(sending)return; sending=true; let left=0;
  try{for(const it of await all()){const body=new FormData();
    for(const [k,v] of Object.entries(it)) if(k!=='photo'&&k!=='error')body.append(k,v);
    if(it.photo)body.append('photo',it.photo,'foto.jpg');
    const r=await fetch('/mobile/api/parts',{method:'POST',headers:{'X-PWA':'1'},body});
    if(r.redirected)throw new Error('Zaloguj się ponownie.');
    if(r.ok)await store('readwrite',s=>s.delete(it.client_id));
    else{left++; it.error=(await r.json().catch(()=>({}))).error||'Błąd '+r.status; await store('readwrite',s=>s.put(it))}}
    say(left?`Nie wysłano: ${left}.`:'Wysłano.')}
  catch(err){say(err.message||'Brak połączenia.')} sending=false; show()};
$('#xlsx').onclick=async()=>{const items=(await all()).map(({photo,...x})=>x);
  try{const r=await fetch('/mobile/api/export',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(items)});
    if(!r.ok||r.redirected)throw 0;
    const a=document.createElement('a'); a.href=URL.createObjectURL(await r.blob()); a.download='czesci_zamienne.xlsx'; a.click()}
  catch{say('Eksport wymaga połączenia i zalogowania.')}};
loadMachines(); show();
