/** Run with node tests/kb_catalog_ui.cjs. Exercise the same methods as the DC template. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const tpl = fs.readFileSync(__dirname + '/../webapp/src/template.html', 'utf8');
const code = tpl.slice(tpl.indexOf('  kbView() {'), tpl.indexOf('  loadKb() {'));
const panel = tpl.slice(tpl.indexOf('id="kb-catalog"'), tpl.indexOf('<!-- чипы доступа'));
assert.equal(panel.match(/<sc-raw-select /g).length, 4, 'dynamic recipient options must survive DOM parsing');
assert.match(panel, /role="dialog"/);
const calls = [];
const info = {manage:true,families:[{id:'finance',name:'Финансы'},{id:'audit',name:'Аудит'}],
  agents:[{id:'v1',version:1,family:'finance',name:'Сверка'}],
  collections:{collections:[{name:'outline',storage:'Qdrant',service:'sLAVA',editable:true}]}};
const request = async (url,opt) => {
  if (opt.method === 'PUT') {
    const data = JSON.parse(opt.body);
    calls.push(data);
    info.collections.collections[0].grants = data.read ? [data] : [];
    return {ok:true,json:async()=>({ok:true})};
  }
  return {ok:true,json:async()=>info};
};
const component = new Function('fetch', 'document', 'return class Test { ' + code +
  ' state={};setState(patch){Object.assign(this.state,patch)} }')(request,{getElementById:()=>null});
const app=new component();
const view=()=>app.kbView();
const select=(key,value)=>view()[key]({target:{value}});
(async()=>{
  await app.reloadKb();
  view().kbRows[0].open();
  assert.equal(view().kbDrawer,true);
  assert.match(view().kbMeta,/Qdrant · sLAVA/);
  select('kbSetKind','agent');
  assert.equal(view().kbPeriods.some(p=>p.value==='permanent'),false);
  select('kbSetFamily','finance'); select('kbSetAgent','v1');
  select('kbSetFamily','audit'); assert.equal(view().kbAgent,'');
  assert.equal(view().kbInvalid,true);
  select('kbSetFamily','finance'); select('kbSetAgent','v1'); select('kbSetDuration','15');
  await view().kbGrant();
  assert.deepEqual(calls[0],{collection:'outline',family:'finance',agent_id:'v1',target:'agent',read:true,minutes:15});
  await view().kbGrants[0].remove();
  assert.equal(calls[1].read,false);
  select('kbSetKind','family'); select('kbSetDuration','permanent');
  await view().kbGrant();
  assert.equal(calls[2].minutes,null);
  assert.equal(calls[2].agent_id,'');
  view().kbClose();
  assert.equal(view().kbDrawer,false);
  console.log('KB catalog tests passed');
})().catch(err=>{console.error(err);process.exitCode=1});
