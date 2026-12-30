// node --test tests/label.test.js
const test=require('node:test'), assert=require('node:assert');
const {parseLabel}=require('../static/pwa/label.js');
const parse=(...texts)=>parseLabel(texts.map((text,i)=>({text,confidence:90,x0:0,x1:200,y0:i*25,y1:i*25+20})));

test('TRUMPF: MAT i nazwa w dwóch językach', ()=>{
  const r=parse('MAT:1924367','Passfeder - Spannwerkzeug','Feather key - clamping tool','1 ST/PCE','Country of origin: IT');
  assert.strictEqual(r.skus[0],'1924367');
  assert.deepStrictEqual(r.names.sort(),['Feather key - clamping tool','Passfeder - Spannwerkzeug']);
});
test('rozstrzelone cyfry to jeden numer', ()=>{
  assert.strictEqual(parse('Mat.-Nr. 0 3 7 7 0 0 4','Adsorberelement, Polycarb AKI').skus[0],'0377004');
  assert.strictEqual(parse('Return Clamp 250A','Part number : 0700 006 001').skus[0],'0700 006 001');
});
test('symbol producenta zamiast numeru zlecenia', ()=>{
  const r=parse('[MPN] Symbol prod.: PCID20ZPM18552M','[PO] Nr zlec.: 34672555/1');
  assert.strictEqual(r.skus[0],'PCID20ZPM18552M');
});
