const fs = require('node:fs');
const assert = require('node:assert/strict');
const html = fs.readFileSync('gui/index.html', 'utf8');
const js = html.split('<script>').pop().split('</script>')[0];
new Function(js);
const fields = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id]) =>
  [id,{value:'',focus(){},querySelector(){return {}}}]));
const $ = id => fields[id];
const document = {querySelectorAll: selector => selector.includes('password') ? [$('s_b58'),$('s_confirm')] : []};
const lastState = {mode:'quote',config:{max_risk_mult:2},paper:{},trade_sol:0.05,live_readiness:{authenticated:false}};
const esc = String;
const code = js.slice(js.indexOf('let setupStep'), js.indexOf('async function saveSetup')) +
  js.slice(js.indexOf('async function saveSetup'),js.indexOf('\n}',js.indexOf('async function saveSetup'))+2) +
  js.slice(js.indexOf("$('s_mode').onchange"),js.indexOf("$('s_rpc_mode').onchange"));
eval(code + `
openLivePreview();
assert.equal($('s_mode').value,'preview');
assert.equal($('s_b58').disabled,true);
$('s_sol').value = '0.005';
for (let i=1;i<5;i++){assert.equal($('s_next').disabled,false);nextStep();}
assert.equal($('s_save').hidden,true);
assert.match($('s_summary').innerHTML,/0\\.01 SOL/);
saveSetup();
setStep(1);
$('s_mode').value='quote';
$('s_mode').onchange();
assert.equal($('s_sol').value,0.05);
assert.equal($('s_preview').hidden,true);
console.log('Preview OK');
`);
