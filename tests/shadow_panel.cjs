const fs = require('node:fs');
const assert = require('node:assert/strict');
const html = fs.readFileSync('gui/index.html','utf8');
const js = html.split('<script>').pop().split('</script>')[0];
const elements = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([,id]) =>
  [id,{setAttribute(){},querySelectorAll(){return []},disabled:true}]));
const $ = id => elements[id];
const lastState = {mode:'quote',live_readiness:{authenticated:false}};
const adminTime = String, nstr = String, cls = String, empty = ()=>'empty';
const esc = s => String(s).replaceAll('<','&lt;');
const data = {revision:0,active:true,seconds:10,config:{
  mode:'shadow',amount:5000000,fee:10000,reserve:20000000,drawdown:5000000,
  daily:5000000,loss:10000000,position_loss:2000000,slip_bps:30,cu:250000,delay_ms:1500,ata:1,max_cost_bps:500,tip:0,failed:0,close_fee:5000},
  wallets:[{arm:'test',position:null,n:0,wins:0,net:0,curve:[100000000],
    cash:100000000,equity:100000000,skipped:0,note:'',predicted:0,checks:{}}],history:[]};
eval(js.slice(js.indexOf('const forwardFields'),js.indexOf('async function forwardLoad'))+`
for (const k in forwardFields) elements['fw_'+k]={};
forwardRender(data);
assert.equal($('fw_amount').value,0.005);
assert.equal($('fw_delay_ms').value,1500);
assert.equal($('fw_close_fee').value,0.000005);
assert.equal($('fw_max_cost_bps').value,500);
assert.equal($('forward_shadow').disabled,true);
assert.match($('forward_cards').innerHTML,/The chart will appear/);
data.wallets[0].position={name:'<test>',mark:4500000,cost:5000000,failed:1};
data.wallets[0].curve.push(99500000);
data.history.push({name:'<test>',cost:5000000,proceeds:4000000,balance:99000000});
forwardDirty=true;
$('fw_amount').value=0.01;
forwardRender(data);
assert.equal($('fw_amount').value,0.01);
assert.match($('forward_cards').innerHTML,/polyline/);
assert.match($('forward_cards').innerHTML,/nieaktualna/);
assert.doesNotMatch($('forward_history').innerHTML,/<test>/);
console.log('Shadow panel OK');
`);
