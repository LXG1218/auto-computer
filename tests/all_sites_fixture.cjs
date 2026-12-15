const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');
const source = fs.readFileSync(path.join(__dirname, '../skill/auto-computer/scripts/quiet-browser/permission.js'), 'utf8');

async function checkPopupDismissal() {
  let onAdded, onMessage, approved=false;
  const noop={addListener(){}};
  const chrome={
    storage:{local:{get:async()=>({})}},
    tabs:{onActivated:noop,onRemoved:noop,onDetached:noop},
    permissions:{onAdded:{addListener(cb){onAdded=cb;}},contains:async()=>approved},
    runtime:{id:"fixture",getURL:name=>"chrome-extension://fixture/"+name,
      onStartup:noop,onInstalled:noop,onMessage:{addListener(cb){onMessage=cb;}}}
  };
  const attempts=[];
  const context={chrome,importScripts(){},attempts};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../skill/auto-computer/scripts/quiet-browser/worker.js"),"utf8"),context);
  await new Promise(r=>setImmediate(r));
  vm.runInContext("connect = async request => {attempts.push(request);return true;}",context);
  const all={origins:["http://*/*","https://*/*"]};
  const sender={id:"fixture",url:chrome.runtime.getURL("permission.html")};
  const arm=from=>onMessage({type:"allSitesIntent"},from,()=>{});
  approved=true;
  await onAdded(all);
  arm({...sender,url:"https://example.test/"});
  await onAdded(all);
  assert.equal(attempts.length,0,"missing or untrusted intent");
  arm(sender);
  approved=false;
  await onAdded(all);
  assert.equal(attempts.length,0,"browser has not granted access");
  approved=true;
  await onAdded(all);
  await onAdded(all);
  assert.deepEqual(attempts,[true],"a dismissed popup can complete pairing once");
}

async function run({url='https://example.test/page', grant=true, ready=true, initial=[]}={}) {
  const ids = ['status','site','allowAll','revokeAll','siteAccess','allow','revoke'];
  const els = Object.fromEntries(ids.map(id => [id, {id, textContent:'', disabled:false, hidden:false, onclick:null}]));
  const calls = [], granted = new Set(initial);
  const key = p => JSON.stringify(p.origins);
  const permissions = {
    async contains(p) { return granted.has(key(p)); },
    request(p) { calls.push(['request', p]); if (grant) granted.add(key(p)); return Promise.resolve(grant); },
    async remove(p) { calls.push(['remove', p]); granted.delete(key(p)); return true; }
  };
  const runtime = {async sendMessage(m) { calls.push(['message',m]); return m.type === 'status' ? {ready:granted.size>0 && ready} : {ready}; }};
  const context = {document:{getElementById:id=>els[id]}, chrome:{permissions,tabs:{query:async()=>[{url,incognito:false}]},runtime}, URL, Promise, console};
  vm.runInNewContext(source, context, {filename:'permission.js'});
  await new Promise(r=>setImmediate(r));
  return {els,calls,granted,key};
}

(async()=>{
  await checkPopupDismissal();
  let x = await run();
  assert.equal(x.calls.filter(c=>c[0]==='request').length, 0, 'opening popup must not request access');
  const before = x.calls.length;
  x.els.allowAll.onclick(); await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  assert.deepEqual(x.calls.find(c=>c[0]==='request')[1], {origins:['http://*/*','https://*/*']});
  assert(x.calls.slice(before).findIndex(c=>c[0]==='request') < x.calls.slice(before).findIndex(c=>c[0]==='message' && c[1].type==='pair'));
  assert(x.els.status.textContent.includes('所有网站已授权，后台连接就绪。'));
  assert(x.els.revokeAll.onclick);
  x.els.revokeAll.onclick(); await new Promise(r=>setImmediate(r));
  assert(x.calls.some(c=>c[0]==='remove' && c[1].origins.length===2));
  assert.equal(x.els.allowAll.textContent,'允许所有网站');
  x.els.allowAll.onclick(); await new Promise(r=>setImmediate(r));
  assert.equal(x.calls.filter(c=>c[0]==='request').length,2);
  x = await run({initial:[JSON.stringify(['http://*/*','https://*/*'])]});
  assert.equal(x.els.allowAll.textContent,'重新连接');
  x.els.allowAll.onclick(); await new Promise(r=>setImmediate(r));
  assert(!x.calls.some(c=>c[0]==='request'));
  assert(x.calls.some(c=>c[0]==='message'&&c[1].type==='pair'));

  x = await run({grant:false}); x.els.allowAll.onclick(); await new Promise(r=>setImmediate(r));
  assert(!x.calls.some(c=>c[0]==='message'&&c[1].type==='pair'), 'denial must not pair');

  x = await run({url:'chrome://settings'}); assert.equal(x.els.allowAll.disabled,false);
  assert.equal(x.els.allow.disabled,true, 'protected pages still allow the global action');

  x = await run(); x.els.allow.onclick(); await new Promise(r=>setImmediate(r)); await new Promise(r=>setImmediate(r));
  assert.deepEqual(x.calls.find(c=>c[0]==='request')[1], {origins:['https://example.test/*']});
  assert(x.calls.some(c=>c[0]==='message'&&c[1].type==='pair'), 'single-site flow remains available');
})().catch(e=>{console.error(e);process.exitCode=1;});
