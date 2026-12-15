const fs = require('node:fs');
const vm = require('node:vm');
const { chromium } = require(process.env.AUTO_COMPUTER_PLAYWRIGHT_MODULE || 'playwright');

async function main() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  const html = `<!doctype html><title>fixture</title>
    <label for="q">Query</label><input id="q" value="draft">
    <label><input id="ok" type="checkbox">Agree</label>
    <input id="secret" type="password" value="never-return">
    <button id="duplicate" aria-label="Same">One</button><button aria-label="Same">Two</button>`;
  const pages = new Map();
  const page = await browser.newPage();
  await page.route('https://example.test/**', route => route.fulfill({contentType:'text/html',body:html}));
  await page.goto('https://example.test/page');
  await page.addInitScript(() => Object.defineProperty(document, 'hidden', {configurable:true,value:true}));
  const domSource = fs.readFileSync('skill/auto-computer/scripts/quiet-browser/dom.js', 'utf8');
  const workerSource = fs.readFileSync('skill/auto-computer/scripts/quiet-browser/worker.js', 'utf8') + '\nglobalThis.__execute=execute;';
  const tabs = new Map(); let nextId = 2, closed = [], granted = [], created = [];
  const existing = {id:1,windowId:9,url:'https://example.test/page',active:true,status:'complete',incognito:false};
  tabs.set(1, existing);
  pages.set(1,page);
  let hidden = true;
  const events = () => ({addListener(){}});
  const chrome = {
    runtime:{id:'ext-id',getURL:x=>'chrome-extension://id/'+x,onMessage:events(),onStartup:events(),onInstalled:events()},
    permissions:{contains:async p=>(granted.push(p.origins),true)},
    tabs:{
      onActivated:events(),onRemoved:events(),onDetached:events(),
      query:async()=>[...tabs.values()],
      create:async o=>{const t={id:nextId++,windowId:o.windowId,url:o.url,active:o.active,status:'complete',incognito:false};tabs.set(t.id,t);const p=await browser.newPage();await p.addInitScript(()=>Object.defineProperty(document,'hidden',{configurable:true,value:true}));await p.route('https://example.test/**',route=>route.fulfill({contentType:'text/html',body:html}));await p.goto(t.url);pages.set(t.id,p);created.push(t);return t;},
      get:async id=>tabs.get(id),remove:async id=>{closed.push(id);tabs.delete(id);},
    },
    scripting:{executeScript:async ({target,func,args})=>{
      const tab=tabs.get(target.tabId), p=pages.get(target.tabId); if(!tab||!p) throw Error('missing tab');
      if(p.url()!==tab.url) await p.goto(tab.url);
      const result=await p.evaluate(({source,args})=>eval('('+source+')')(...args),{source:func.toString(),args});
      return [{result}];
    }},
    storage:{local:{get:async()=>({}),set:async()=>{}}},
  };
  const context={chrome,crypto:require('node:crypto').webcrypto,URL,Date,Map,Set,Math,Promise,Error,Symbol,
    setTimeout,clearTimeout,console,navigator:{userAgent:'Edg/fixture'},importScripts(){}};
  vm.createContext(context);
  vm.runInContext(domSource,context);
  vm.runInContext(workerSource,context);
  const quietAction=context.quietAction;
  const exec=context.__execute;
  const task=(url, actions, more={})=>({task:{url,actions,...(more.continuation?{}:{open_site:true}),...more},until:Math.floor(Date.now()/1000)+20});
  const results={};

  // DOM ambiguity/password protections and value reads.
  results.dom=await page.evaluate(source=>{
    const fn=eval('('+source+')');
    const until=Date.now()+5000;
    return {
      duplicate:fn(location.href,{op:'click',label:'Same'},until,''),
      password:fn(location.href,{op:'read',selector:'#secret'},until,''),
      draft:fn(location.href,{op:'read',selector:'#q'},until,''),
      action:fn(location.href,{op:'fill',selector:'#q',value:'new'},until,'')
    };
  },quietAction.toString());
  results.open=await exec(task('https://example.test/new',[{op:'fill',selector:'#q',value:'draft retained'}]));
  results.activeFalse=created.at(-1)?.active===false;
  results.sameOrigin=granted.length>0 && granted.every(patterns=>patterns.length===1 && patterns[0]==='https://example.test/*');
  results.existingKept=tabs.has(1) && !closed.includes(1);
  results.filled=await pages.get(created[0].id).locator('#q').inputValue();
  results.dirtyRetained=results.open.page_closed===false && tabs.size===2;
  await page.route('https://other.test/**',route=>route.fulfill({contentType:'text/html',body:html}));
  await page.evaluate(async()=>{
    for(const [id,src] of [['same','https://example.test/child'],['other','https://other.test/child']]) {
      const child=document.createElement('iframe');
      child.src=src; child.id=id;
      await new Promise(resolve=>{child.onload=resolve;document.body.appendChild(child);});
    }
  });
  const frame=await exec(task(existing.url,[{op:'fill',frame:'#same',selector:'#q',value:'in-frame'},
    {op:'read',frame:'#same',selector:'#q',text_limit:100}]));
  results.sameFrame=frame.ok && frame.steps.at(-1).text==='in-frame';
  const cross=await exec(task(existing.url,[{op:'read',frame:'#other',selector:'#q'}]));
  results.crossDenied=!cross.ok && cross.reason==='frame_origin_unverified';
  const inspect=[{op:'inspect',limit:20}];
  const first=await exec(task(existing.url,inspect,{keep_session:true}));
  const delta=await exec(task(existing.url,inspect,{continuation:first.continuation,delta_base:first.steps[0].view_id}));
  results.delta=delta.ok && delta.steps[0].changes?.length===0 && !delta.steps[0].items;
  existing.pendingUrl='https://example.test/loading';
  existing.status='loading';
  const createdBefore=created.length;
  const redirect=await exec(task(existing.url,[{op:'read',selector:'#q'}]));
  setTimeout(()=>{existing.url=existing.pendingUrl; delete existing.pendingUrl;existing.status='complete';},35);
  const pending=await exec(task(existing.pendingUrl,[{op:'read',selector:'#q'}]));
  results.pendingNoDuplicate=redirect.reason==='target_tab_navigating' && pending.ok && createdBefore===created.length;
  // A clean inspection of an owned page is released after its task.
  results.clean=await exec(task('https://example.test/clean',[{op:'read',selector:'#q'}]));
  results.cleanClosed=results.clean.page_closed===true;
  // Continuation ticket reuse, explicit finish releases, and stale IDs are checked separately.
  const kept=await exec(task('https://example.test/lease',[{op:'inspect',limit:2}],{keep_session:true}));
  results.ticket=typeof kept.continuation==='string';
  const wrong=await exec(task('https://example.test/other',[{op:'inspect',limit:2}],{continuation:kept.continuation}));
  results.wrongIdDenied=wrong.ok===false && wrong.reason==='continuation_target_mismatch';
  const finish=await exec(task('https://example.test/lease',[{op:'read',selector:'#q'}],{continuation:kept.continuation,finish_page:true}));
  results.finishedReleased=finish.page_closed===true;
  // A trusted user event on a hidden owned page prevents release.
  const takeover=await exec(task('https://example.test/takeover',[{op:'inspect',limit:1}],{keep_session:true}));
  await pages.get(created.at(-1).id).locator('#q').click(); // Playwright input produces a trusted browser event.
  const takeoverResult=await exec(task('https://example.test/takeover',[{op:'read',selector:'#q'}],{continuation:takeover.continuation,finish_page:true}));
  results.userTakeoverBlocked=takeoverResult.ok===false && takeoverResult.reason==='page_taken_over' && takeoverResult.page_closed===false;
  if(!results.userTakeoverBlocked) results.takeoverFailure={takeover,takeoverResult};
  const old=await exec(task(existing.url,[{op:'inspect',limit:1}],{keep_session:true}));
  const originalValue=await page.locator('#q').inputValue();
  await page.locator('#q').click();
  const stopped=await exec(task(existing.url,[{op:'fill',selector:'#q',value:'wrong'}],{continuation:old.continuation}));
  results.existingTakeover=!stopped.ok && stopped.reason==='page_taken_over' && (await page.locator('#q').inputValue())===originalValue && tabs.has(1);
  if(!results.existingTakeover) results.existingFailure={old,stopped};
  const signal={cancelled:false}, inject=chrome.scripting.executeScript;
  chrome.scripting.executeScript=async o=>{
    const res=await inject(o);
    if(o.args[1].op==='fill') signal.cancelled=true;
    return res;
  };
  const cancelled=await exec(task(existing.url,[{op:'fill',selector:'#q',value:'first'},{op:'fill',selector:'#q',value:'second'}]), signal);
  results.cancelled=!cancelled.ok && cancelled.needs_readback && cancelled.result_unknown && (await page.locator('#q').inputValue())==='first';
  chrome.permissions.contains=async()=>false;
  const denied=await exec(task(existing.url,[{op:'fill',selector:'#q',value:'third'}]));
  results.denied=denied.reason==='site_not_granted' && !denied.action_started && (await page.locator('#q').inputValue())==='first';
  results.closed=[...closed];
  await browser.close();
  return results;
}
main().then(r=>{process.stdout.write(JSON.stringify(r)+'\n');process.exit(0);}).catch(e=>{console.error(e.stack||e);process.exit(1);});
