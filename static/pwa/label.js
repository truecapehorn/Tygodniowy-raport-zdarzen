/* Wykrywanie etykiety na zdjęciu: "tekstowe" kafelki = jasne tło + dużo ostrych przejść. */
function findRegions(rgba,w,h){
  const C=8,cw=Math.floor(w/C),ch=Math.floor(h/C),on=new Uint8Array(cw*ch);
  const lum=i=>(rgba[i*4]*3+rgba[i*4+1]*6+rgba[i*4+2])/10;
  for(let y=0;y<ch;y++)for(let x=0;x<cw;x++){let bright=0,edges=0;
    for(let j=0;j<C;j++)for(let k=0;k<C;k++){const p=(y*C+j)*w+x*C+k,l=lum(p);
      if(l>125)bright++; if(k&&Math.abs(l-lum(p-1))>45)edges++}
    on[y*cw+x]=bright>C*C*.4&&edges>=4?1:0}
  const seen=new Uint8Array(cw*ch),found=[];
  for(let s=0;s<cw*ch;s++){if(!on[s]||seen[s])continue;
    const stack=[s];seen[s]=1;let n=0,x0=cw,y0=ch,x1=0,y1=0;
    while(stack.length){const p=stack.pop(),x=p%cw,y=(p-x)/cw;n++;
      x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);
      for(let dy=-2;dy<=2;dy++)for(let dx=-3;dx<=3;dx++){const a=x+dx,b=y+dy,q=b*cw+a;
        if(a>=0&&a<cw&&b>=0&&b<ch&&on[q]&&!seen[q]){seen[q]=1;stack.push(q)}}}
    if(n>=8)found.push({n,x:x0*C,y:y0*C,w:(x1-x0+1)*C,h:(y1-y0+1)*C})}
  return found.sort((a,b)=>b.n-a.n).slice(0,3)}
/* Kąt pochylenia tekstu: rzutowanie ciemnych pikseli na jasnym tle, najostrzejszy profil wygrywa. */
function skewAngle(rgba,w,h){
  const L=new Float32Array(w*h);for(let i=0;i<w*h;i++)L[i]=(rgba[i*4]*3+rgba[i*4+1]*6+rgba[i*4+2])/10;
  const pts=[];
  for(let y=6;y<h-6;y+=2)for(let x=6;x<w-6;x+=2){const p=y*w+x,around=Math.max(L[p-6],L[p+6],L[p-6*w],L[p+6*w]);
    if(around>130&&around-L[p]>60)pts.push(x,y)}
  let best=0,top=0,zero=0;
  for(let deg=-40;deg<=40;deg+=1){const s=Math.sin(deg*Math.PI/180),c=Math.cos(deg*Math.PI/180),
    bins=new Float64Array(2*(w+h));
    for(let i=0;i<pts.length;i+=2)bins[Math.round((pts[i+1]*c-pts[i]*s+w+h)/2)]++;
    let score=0;for(const b of bins)score+=b*b; if(!deg)zero=score; if(score>top){top=score;best=deg}}
  return top>zero*1.08?best:0}
/* Szarość z wyrównaniem oświetlenia (folia, cienie): piksel / lokalne tło. */
function flatten(rgba,w,h){
  const L=new Uint8Array(w*h),sum=new Float64Array((w+1)*(h+1)),r=Math.round(Math.max(w,h)/40);
  for(let y=0;y<h;y++){let row=0;for(let x=0;x<w;x++){const i=(y*w+x)*4,l=(rgba[i]*3+rgba[i+1]*6+rgba[i+2])/10;
    L[y*w+x]=l;row+=l;sum[(y+1)*(w+1)+x+1]=sum[y*(w+1)+x+1]+row}}
  for(let y=0;y<h;y++)for(let x=0;x<w;x++){const a=Math.max(0,x-r),b=Math.min(w,x+r+1),c=Math.max(0,y-r),d=Math.min(h,y+r+1),
    mean=(sum[d*(w+1)+b]-sum[c*(w+1)+b]-sum[d*(w+1)+a]+sum[c*(w+1)+a])/((b-a)*(d-c)),
    v=Math.max(0,Math.min(255,(L[y*w+x]/Math.max(mean,90)-.55)*560)),i=(y*w+x)*4;
    rgba[i]=rgba[i+1]=rgba[i+2]=v}}


/* ---------- Odczyt: wykryj etykietę, wyprostuj, przeczytaj dwa warianty ---------- */
function canvas(make,w,h){const c=make(Math.max(1,Math.round(w)),Math.max(1,Math.round(h)));return [c,c.getContext('2d')]}

/* Słowa -> linie. Niepewne słowa odpadają, a duża przerwa rozdziela kolumny etykiety. */
function toLines(data){
  const out=[];
  for(const line of data.lines){
    let part=[],prev=null;
    const push=()=>{if(part.length)out.push({text:part.map(x=>x.text).join(' '),
      confidence:part.reduce((s,x)=>s+x.confidence,0)/part.length,
      x0:part[0].bbox.x0,x1:part[part.length-1].bbox.x1,
      y0:Math.min(...part.map(x=>x.bbox.y0)),y1:Math.max(...part.map(x=>x.bbox.y1))});part=[]};
    for(const word of line.words){
      if(word.confidence<40||!/[\p{L}\p{N}:%]/u.test(word.text))continue;
      const height=word.bbox.y1-word.bbox.y0;
      if(prev&&word.bbox.x0-prev.bbox.x1>height*2.5)push();
      part.push(word);prev=word}
    push()}
  return out.filter(l=>l.text.replace(/\s/g,'').length>2&&l.confidence>=55)}

/* Z dwóch odczytów tego samego wycinka zostaje pewniejsza wersja każdej linii. */
function mergeLines(a,b){
  const overlap=(p,q)=>{const x=Math.min(p.x1,q.x1)-Math.max(p.x0,q.x0),y=Math.min(p.y1,q.y1)-Math.max(p.y0,q.y0);
    return x>0&&y>0&&x>.5*Math.min(p.x1-p.x0,q.x1-q.x0)&&y>.5*Math.min(p.y1-p.y0,q.y1-q.y0)};
  const score=l=>l.confidence*Math.sqrt(l.text.length),out=[];
  for(const line of [...a,...b].sort((p,q)=>score(q)-score(p)))if(!out.some(o=>overlap(o,line)))out.push(line);
  return out.sort((p,q)=>p.y0-q.y0||p.x0-q.x0)}

async function readRegion(image,region,k,worker,make){
  const pad=12,x=Math.max(0,region.x-pad)/k,y=Math.max(0,region.y-pad)/k,
    w=Math.min(image.width-x,(region.w+2*pad)/k),h=Math.min(image.height-y,(region.h+2*pad)/k),
    zoom=Math.min(5,2200/Math.max(w,h));
  const [crop,g]=canvas(make,w*zoom,h*zoom);
  g.drawImage(image,x,y,w,h,0,0,crop.width,crop.height);
  const rad=-skewAngle(g.getImageData(0,0,crop.width,crop.height).data,crop.width,crop.height)*Math.PI/180,
    cos=Math.abs(Math.cos(rad)),sin=Math.abs(Math.sin(rad));
  const [straight,s]=canvas(make,crop.width*cos+crop.height*sin,crop.width*sin+crop.height*cos);
  s.fillStyle='#fff';s.fillRect(0,0,straight.width,straight.height);
  s.translate(straight.width/2,straight.height/2);s.rotate(rad);s.drawImage(crop,-crop.width/2,-crop.height/2);
  const read=async mode=>{
    await worker.setParameters({tessedit_pageseg_mode:mode,preserve_interword_spaces:'1'});
    return toLines((await worker.recognize(straight.toDataURL('image/png'))).data)};
  const plain=await read('3');
  const pixels=s.getImageData(0,0,straight.width,straight.height);
  flatten(pixels.data,straight.width,straight.height);s.putImageData(pixels,0,0);
  let lines=mergeLines(plain,await read('3'));
  /* trzeci odczyt (jeden blok tekstu) tylko gdy nadal brakuje indeksu albo nazwy */
  const found=parseLabel(lines);
  if(!found.labeled||!found.names.length)lines=mergeLines(lines,await read('6'));
  return lines}

async function scanLabel(image,worker,make){
  const k=Math.min(1,800/Math.max(image.width,image.height));
  const [small,g]=canvas(make,image.width*k,image.height*k);
  g.drawImage(image,0,0,small.width,small.height);
  const regions=findRegions(g.getImageData(0,0,small.width,small.height).data,small.width,small.height);
  const whole={x:0,y:0,w:small.width,h:small.height};
  let lines=[];
  for(const [i,region] of [...regions.slice(0,2),whole].entries()){
    /* drugi obszar tylko gdy jest porównywalny z pierwszym; cały kadr tylko awaryjnie */
    if(region===whole?lines.length>1:i&&region.n<regions[0].n*.4)continue;
    lines=lines.concat(await readRegion(image,region,k,worker,make))}
  return lines}

/* ---------- Interpretacja: co na etykiecie jest indeksem, a co nazwą ---------- */
const LABELS=[
  /\bMAT\s*(?:[.\-]+\s*N[rf]\.?)?\s*[:.]?/i,
  /\bSymbol\s+prod\w*\.?\s*[:.]?/i,
  /\bPart\s*(?:number|no\.?)\s*[:.]?/i,
  /\bArt(?:ikel)?\.?\s*-?\s*N[ro]\.?\s*[:.]?/i,
  /(?:\bP\/N\b|\bMPN\b\]?|\bIndeks\b|\bNr\s+kat\w*\.?|\bOrder\s*(?:no|code)\.?)\s*[:.]?/i];
const NOISE=/country|origin|\b(?:pce|pcs|piece|st[uüi]+ck|szt)\b|\d\s*ST\b|\bvon\b|tru[mv]p|^\d+\s|quantity|original\s+parts|distribut|klient|zlec|producent|unit[aà]|ub\.?\s*mag|sp\.?\s*z\s*o|gmbh|electronic|\bul\.|poland|www\.|\.eu\b|symbol|\[\w{3}\]/i;
/* "0 3 7 7 0 0 4" i "0700 006 001" to jeden numer */
const digits=text=>text.replace(/(?<=\d) (?=\d\b)/g,'').replace(/(?<=\b\d) (?=\d)/g,'');
function codeAfter(text){
  const t=text.replace(/^[^\p{L}\p{N}]+/u,'');
  const number=digits(t).match(/^\d[\d ]{4,}\d/);
  if(number)return number[0].trim();
  const token=t.split(/\s+/)[0]||'';
  return /\d/.test(token)&&token.length>=4?token:''}

function parseLabel(lines){
  const skus=[],names=[];
  const add=(list,value,score)=>{value=value.trim().replace(/^[\s|:.,;=~_—%"“”-]+|[\s|:;=~_—"“”-]+$/g,'');
    if(!value)return; const old=list.find(e=>e.value.toLowerCase()===value.toLowerCase());
    if(old)old.score=Math.max(old.score,score); else list.push({value,score})};
  const anchors=[];
  lines.forEach((line,i)=>{
    const text=line.text;
    LABELS.forEach((label,rank)=>{const m=text.match(label); if(!m)return;
      /* kod stoi za etykietą albo w następnej linii */
      const code=codeAfter(text.slice(m.index+m[0].length))||codeAfter(lines[i+1]?.text||'');
      if(code){add(skus,code,100-rank);anchors.push(line)}});
    const plain=digits(text);
    const alone=plain.match(/^(?:\D{0,5}[\s:.|])?(\d{6,10})\D{0,3}$/);
    if(alone){add(skus,alone[1],(alone[1].length>7?35:60)+Math.min(30,(line.y1-line.y0)/4));anchors.push(line)}
    if(!NOISE.test(text))for(const token of text.match(/\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\b|\b[A-Z]{2,}\d[A-Z0-9]{3,}\b/g)||[])
      if(/\d/.test(token))add(skus,token,50)});
  const isName=line=>{const t=line.text,letters=(t.match(/\p{L}/gu)||[]).length;
    return !NOISE.test(t)&&!LABELS.some(l=>l.test(t))&&letters>=3&&letters/t.replace(/\s/g,'').length>=.5
      &&/\p{Ll}{3}|\b\p{Lu}{5,}\b/u.test(t)};
  const good=lines.filter(isName);
  const clean=t=>t.replace(/\s+\d+\s*(?:von\b.*|st[uü]ck\b.*|piece\b.*|szt\b.*)$/i,'');
  for(const line of good.filter(l=>l.confidence>=65&&l.text.length>=4)){
    /* najbliżej numeru katalogowego i z pewnym odczytem = najpewniej nazwa */
    const h=line.y1-line.y0,near=anchors.some(a=>line.y0>a.y0&&line.y0-a.y1<h*4);
    add(names,clean(line.text),line.confidence/10+(near?30:0)+Math.min(10,line.text.length/4))}
  /* nazwy łamane na dwie linie */
  good.forEach((a,i)=>{const b=good[i+1]; if(!b)return;
    const h=a.y1-a.y0;
    if(b.y0-a.y1<h&&Math.abs(a.x0-b.x0)<h*2&&/(?:[,\-]|\d)\s*$|^\p{Ll}/u.test(a.text+'')&&/^\p{Ll}/u.test(b.text))
      add(names,`${clean(a.text)} ${clean(b.text)}`,60)});
  const top=list=>list.sort((a,b)=>b.score-a.score).slice(0,5).map(e=>e.value);
  return {labeled:anchors.length>0&&skus.some(s=>s.score>90),skus:top(skus),names:top(names),lines:[...new Set(lines.map(l=>l.text))]}}

if(typeof module!=='undefined')module.exports={scanLabel,parseLabel,toLines,mergeLines};
