// Optional real MV3 smoke test. Only a temporary, headless Chrome for Testing
// profile is used. Loopback host access is pre-granted in the temporary copy.
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { setTimeout: wait } = require("node:timers/promises");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const http = require("node:http");
const assert = require("node:assert/strict");
const exe = process.env.AUTO_COMPUTER_TEST_CHROMIUM;
if (!exe) throw Error("Set AUTO_COMPUTER_TEST_CHROMIUM to the Chrome for Testing executable");

async function run() {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(),"ac18-mv3-"));
  const ext = path.join(scratch,"extension");
  const server = http.createServer((_req,res) => {
    res.writeHead(200,{"Content-Type":"text/html"});
    res.end('<!doctype html><title>Fixture</title><input id="q" value="sample"><button>Run</button><a target="_blank" href="/extra">Extra</a>');
  });
  let proc, command;
  try {
    fs.cpSync(path.resolve(__dirname,"../skill/auto-computer/scripts/quiet-browser"),ext,{recursive:true});
    const file = path.join(ext,"manifest.json");
    const manifest = JSON.parse(fs.readFileSync(file,"utf8"));
    manifest.host_permissions = ["http://127.0.0.1/*"];
    fs.writeFileSync(file,JSON.stringify(manifest));
    await new Promise(r=>server.listen(0,"127.0.0.1",r));
    const url = "http://127.0.0.1:"+server.address().port;
    // Only attach to the extension worker. Playwright would force focus
    // emulation in each new tab and invalidate background-visibility tests.
    proc = spawn(exe,["--user-data-dir="+path.join(scratch,"profile"),"--headless=new","--remote-debugging-pipe",
      "--disable-extensions-except="+ext,"--load-extension="+ext,"--no-first-run","--no-default-browser-check",
      "--disable-background-networking",url+"/original"],{windowsHide:true,stdio:["ignore","ignore","ignore","pipe","pipe"]});
    let seq=0, text="";
    const pending=new Map();
    proc.stdio[4].setEncoding("utf8").on("data",chunk=>{
      const parts=(text+chunk).split("\0");text=parts.pop();
      for (const line of parts) {
        const r=JSON.parse(line), cb=pending.get(r.id);
        if (process.env.AC_TRACE && r.method==="Runtime.consoleAPICalled")
          console.log("worker",r.params.args.map(a=>a.value));
        if(cb){pending.delete(r.id);cb(r);}
      }
    });
    command=(method,params={},sessionId)=>new Promise((resolve,reject)=>{
      const id=++seq;
      const timeout=setTimeout(()=>reject(Error("Timeout "+method)),16000);
      pending.set(id,r=>{clearTimeout(timeout);r.error?reject(Error(r.error.message)):resolve(r.result);});
      proc.stdio[3].write(JSON.stringify({id,method,params,sessionId})+"\0");
    });
    let worker;
    for(let n=0;n<80;n++){
      const {targetInfos:infos}=await command("Target.getTargets");
      worker=infos.find(t=>t.url==="chrome-extension://pdjbdjehcepiafkdohhclcfdhpcohmlp/worker.js");
      if(worker && infos.some(t=>t.url===url+"/original")) break;
      await wait(100);
    }
    assert.ok(worker,"extension not loaded");
    const {sessionId}=await command("Target.attachToTarget",{targetId:worker.targetId,flatten:true});
    await command("Runtime.enable",{},sessionId);
    const sw={evaluate:async(fn,arg)=>{
      const {result,exceptionDetails}=await command("Runtime.evaluate",{
        expression:"("+fn+")("+JSON.stringify(arg)+")",awaitPromise:true,returnByValue:true
      },sessionId);
      if(exceptionDetails)throw Error(exceptionDetails.exception?.description || exceptionDetails.text);
      return result.value;
    }};
    const data = await sw.evaluate(async base=>{
      const task = (pathname,actions,opts={})=>execute({task:{url:base+pathname,actions,...opts},until:Date.now()/1000+8});
      const [first] = await chrome.tabs.query({active:true,windowType:"normal"});
      const opened = await loadedTab(first.id,Date.now()+5000,{});
      if (opened.url !== base+"/original" || opened.status !== "complete") throw Error("fixture not loaded");
      const snapshot = async () => {
        const window = await chrome.windows.get(first.windowId);
        const tabs = await chrome.tabs.query({windowId:first.windowId});
        return {state:window.state,active:tabs.find(t=>t.active)?.id,count:tabs.length};
      };
      const initial = await snapshot();
      console.log("initial",JSON.stringify(initial));
      try { await chrome.windows.update(first.windowId,{state:"minimized"}); } catch {}
      await sleep(250);
      const before = await snapshot();
      console.log("minimized",JSON.stringify(before));
      const existing = await task("/original",[{op:"read",selector:"#q",text_limit:60}]);
      const afterExisting = await snapshot();
      console.log("existing",JSON.stringify(afterExisting),existing.ok);
      const read = await task("/data",[{op:"read",selector:"#q",text_limit:60}],{open_site:true});
      const afterRead = await snapshot();
      console.log("read",JSON.stringify(afterRead),read.ok);
      const write = await task("/form",[{op:"fill",selector:"#q",value:"done"},{op:"read",selector:"#q",text_limit:60}],
        {open_site:true,finish_page:true});
      const blocked = await task("/linked",[{op:"click",selector:"a"}],{open_site:true});
      const after = await snapshot();
      return {initial,before,existing,afterExisting,read,afterRead,write,blocked,after};
    },url);
    console.log(JSON.stringify(data));
    assert.equal(data.before.active,data.initial.active);
    assert.equal(data.before.state,"minimized");
    assert.deepEqual(data.afterExisting,data.before);
    assert.deepEqual(data.afterRead,data.before);
    assert.deepEqual(data.after,data.before);
    assert.ok(data.existing.ok,data.existing.reason);
    assert.equal(data.existing.steps[0].text,"sample");
    assert.equal(data.existing.page_closed,false);
    assert.equal(data.read.steps[0].text,"sample");
    assert.equal(data.read.page_closed,true);
    assert.equal(data.write.steps[1].text,"done");
    assert.equal(data.write.page_closed,true);
    assert.equal(data.blocked.reason,"would_open_window");
    assert.equal(data.blocked.page_closed,true);
    assert.ok((await command("Target.getTargets")).targetInfos.some(t=>t.url===url+"/original"));
  } finally {
    if (proc && proc.exitCode===null) {
      const exit=once(proc,"exit");
      if (command) await command("Browser.close").catch(()=>{});
      const timeout=setTimeout(()=>proc.kill(),4000);
      await exit;
      clearTimeout(timeout);
    }
    server.close();
    if (path.dirname(scratch)===path.resolve(os.tmpdir()) && path.basename(scratch).startsWith("ac18-mv3-"))
      fs.rmSync(scratch,{recursive:true,maxRetries:6,retryDelay:200});
  }
}
run().catch(err=>{console.error(err);process.exitCode=1;});
