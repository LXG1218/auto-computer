importScripts("dom.js");
const host = "com.autocomputer.quiet";
const token = () => crypto.randomUUID().replaceAll("-","");
const readonly = new Set(["inspect","read","read_list","wait_for"]);
const writes = new Set(["click","check","uncheck","select","fill"]);
const sleep = ms => new Promise(resolve => setTimeout(resolve,ms));
const deny = reason => ({ok:false,action_started:false,reason,steps:[]});
const claims = new Map();
// Remember task-created destinations only while their tab is still around.
// A login redirect must not spawn one new tab for each repeated request.
const pendingSites = new Map();
let port, opening, openingPair = false, ready = false, lease, expiry, running;
let allSitesIntentUntil = 0;
const allSites = {origins:["http://*/*","https://*/*"]};
chrome.tabs.onActivated.addListener(({tabId}) => claims.delete(tabId));
chrome.tabs.onRemoved.addListener(tabId => { claims.delete(tabId); pendingSites.delete(tabId); });
chrome.tabs.onDetached.addListener(tabId => claims.delete(tabId));

async function loadedTab(id, end, signal) {
  const updated = chrome.tabs.onUpdated;
  let wake;
  const listener = (changed, info) => {
    if (changed === id && info.status === "complete") wake?.();
  };
  updated?.addListener(listener);
  try {
    for (;;) {
      let ready = new Promise(resolve=>{wake=resolve;});
      const tab = await chrome.tabs.get(id);
      if (signal.cancelled || Date.now() >= end || (!tab.pendingUrl && tab.status !== "loading")) return tab;
      let timer;
      try {
        await Promise.race([ready,new Promise(resolve=>{
          timer=setTimeout(resolve,Math.min(250,end-Date.now()));
        })]);
      } finally {clearTimeout(timer);}
    }
  } finally {updated?.removeListener(listener);}
}

async function invoke(tab, action, end, owner) {
  // Script injection into a frozen renderer can hang past the native request.
  // Apply the same expiry in the document so a late delivery cannot write.
  const until = Math.min(end,Date.now()+3000);
  if (until <= Date.now()) throw Error("expired");
  let timer;
  try {
    const [reply] = await Promise.race([
      chrome.scripting.executeScript({
        target:{tabId:tab.id}, world:"ISOLATED", func:quietAction, args:[tab.url,action,until,owner || ""]
      }),
      new Promise((_,reject)=>{ timer=setTimeout(()=>reject(Error("renderer_timeout")),until-Date.now()); })
    ]);
    if (!reply?.result) throw Error("document_gone");
    return reply.result;
  } finally { clearTimeout(timer); }
}

async function release(state) {
  const {tab,owner,dirty} = state;
  if (!owner || claims.get(tab.id) !== owner) return false;
  try {
    if (!state.created || dirty || !(await invoke(tab,{op:"_release"},Date.now()+1000,owner)).ok) return false;
    const live = await chrome.tabs.get(tab.id);
    if (live.active || live.audible || live.pinned || live.pendingUrl || live.url !== tab.url ||
        live.windowId !== tab.windowId || claims.get(tab.id) !== owner) return false;
    await chrome.tabs.remove(tab.id);
    pendingSites.delete(tab.id);
    return true;
  } catch { return false; }
  finally { claims.delete(tab.id); }
}

async function expire() {
  if (!lease || lease.until > Date.now()) return;
  const old = lease;
  lease = null;
  await release(old.state);
}

async function execute(message, signal = {}) {
  const {task:t} = message;
  const end = Math.min(message.until*1000,Date.now()+120000);
  const expired = () => signal.cancelled || Date.now() >= end;
  if (!Number.isFinite(end) || expired()) return deny("timeout");
  const url = new URL(t.url);
  if (!/^https?:$/.test(url.protocol) || url.username || url.password) return deny("invalid_target_url");
  const pattern = url.protocol+"//"+url.hostname+"/*";
  if (!await chrome.permissions.contains({origins:[pattern]})) return deny("site_not_granted");
  if (t.actions.some(a => (!readonly.has(a.op) && !writes.has(a.op)) ||
        a.format === "aria" || /^(?:text|role|label|xpath)=/.test(a.selector || ""))) return deny("unsupported_quiet_action");
  await expire();
  let state;
  if (lease || t.continuation) {
    if (!lease || !t.continuation || lease.ticket !== t.continuation || lease.state.tab.url !== url.href || t.open_site)
      return deny(lease && !t.continuation ? "profile_session_busy" : "continuation_target_mismatch");
    state = lease.state;
    lease = null;
    clearTimeout(expiry);
  } else {
    const tabs = await chrome.tabs.query({windowType:"normal"});
    const matches = tabs.filter(tab=>!tab.incognito && (tab.url === url.href || tab.pendingUrl === url.href));
    if (matches.length > 1) return deny("ambiguous_target_url");
    if (matches.length) {
      if (matches[0].pendingUrl && matches[0].pendingUrl !== url.href) return deny("target_tab_navigating");
      state = {tab:{...matches[0],url:url.href},dirty:false,owner:token(),created:false};
      claims.set(state.tab.id,state.owner);
    }
    else {
      if (!t.open_site) return deny("target_tab_unavailable");
      if (tabs.some(tab=>pendingSites.get(tab.id) === url.href)) return deny("task_page_redirected");
      const candidate = tabs.find(tab=>!tab.incognito && tab.active);
      if (!candidate) return deny("no_existing_browser_window");
      if (expired()) return deny("timeout");
      const created = await chrome.tabs.create({windowId:candidate.windowId,active:false,url:url.href});
      state = {tab:{id:created.id,windowId:created.windowId,url:url.href},owner:token(),dirty:false,created:true};
      if (created.active || created.windowId !== candidate.windowId) return deny("unexpected_activation");
      claims.set(created.id,state.owner);
      pendingSites.set(created.id,url.href);
    }
  }
  const {tab,owner} = state;
  const steps = [];
  let attempted = false, hold = false;
  const out = {ok:false,steps};
  try {
    const live = await loadedTab(tab.id,Math.min(end,Date.now()+10000),signal);
    if (live.url !== tab.url || live.windowId !== tab.windowId || live.pendingUrl ||
        live.status === "loading" || live.discarded || live.frozen) return Object.assign(out,deny("target_not_ready"));
    if (expired()) throw Error("timeout");
    if (owner && !t.continuation) {
      if (claims.get(tab.id)!==owner || (state.created && live.active) ||
          !(await invoke(tab,{op:state.created?"_claim":"_observe"},end,owner)).ok)
        return Object.assign(out,deny("page_taken_over"));
    }
    for (const action of t.actions) {
      if (expired()) throw Error("timeout");
      if (owner && claims.get(tab.id)!==owner) throw Error("page_taken_over");
      const writing = writes.has(action.op);
      const wasDirty = state.dirty;
      if (writing) state.dirty = true;
      let step = await invoke(tab,action,end,owner);
      if (writing && !step.ok && !step.attempted) state.dirty = wasDirty;
      if (writing && (step.ok || step.attempted)) attempted = true;
      const waitUntil = Math.min(end,Date.now()+(action.timeout_ms || 3000));
      let delay = 35;
      while (action.op === "wait_for" && step.reason === "not_ready" && Date.now() < waitUntil) {
        await sleep(Math.min(delay,Math.max(0,waitUntil-Date.now())));
        if (expired() || claims.get(tab.id)!==owner) throw Error("interrupted");
        delay = Math.min(delay*2,240);
        step = await invoke(tab,action,waitUntil,owner);
      }
      if (!step.ok) {
        out.reason = step.reason || "action_failed";
        out.needs_readback = attempted;
        return out;
      }
      if (!writing) delete step.ok;
      steps.push(step);
    }
    if (expired()) throw Error("interrupted");
    if (t.read_summary) {
      const info = await invoke(tab,{op:"_summary"},end,owner);
      if (!info.ok) throw Error("page_changed");
      out.title=info.title;
      out.summary=info.summary;
    }
    const after = await chrome.tabs.get(tab.id);
    if (expired() || after.url !== tab.url || after.pendingUrl || after.windowId !== tab.windowId ||
        owner && claims.get(tab.id)!==owner) throw Error("page_changed");
    Object.assign(out,{ok:true,verified_url:t.url,target_tab_verified:true,active_tab_verified:after.active,
                       page_changed:false,session_reused:true});
    // Only the current in-memory lease can supply a matching baseline.
    const last = steps.at(-1);
    const prior = state.view;
    delete state.view;
    if (last?.op === "inspect" && !last.truncated && Array.isArray(last.items)) {
      const scope = JSON.stringify(t.actions.at(-1));
      const rows = last.items.map(row => JSON.stringify(row));
      if (t.keep_session) {
        last.view_id = token().slice(0,16);
        state.view = {scope, rows, id:last.view_id};
      }
      if (prior && prior.id === t.delta_base && prior.scope === scope) {
        const changes = [];
        rows.forEach((row,index) => {
          if (row !== prior.rows[index]) changes.push({index,item:last.items[index]});
        });
        if (JSON.stringify(changes).length + 42 < JSON.stringify(last.items).length) {
          delete last.items;
          Object.assign(last,{changes,delta_base:prior.id,count:rows.length});
        }
      }
    }
    if (t.keep_session) {
      const ticket = token();
      lease = {state,ticket,until:Date.now()+45000};
      expiry = setTimeout(expire,45005);
      Object.assign(out,{continuation:ticket,idle_seconds:45});
      hold = true;
    } else if (t.finish_page) state.dirty = false;
    return out;
  } catch {
    const unknown = attempted || state.dirty;
    return Object.assign(out,{ok:false,reason:"quiet_page_interrupted",needs_readback:unknown,result_unknown:unknown});
  } finally {
    if (!hold && owner) out.page_closed = await release(state);
  }
}

async function connect(pair=false) {
  if (ready) return true;
  if (opening) {
    // A startup reconnect may be racing an explicit first pairing. It cannot
    // consume the user's pairing request because its handshake lacks pair=true.
    if (!pair || openingPair) return opening;
    const connected = await opening.catch(()=>false);
    return connected || connect(true);
  }
  openingPair = pair;
  opening = (async () => {
    let {install} = await chrome.storage.local.get("install");
    if (!install && !pair) return false;
    if (!install) {
      install = token();
      await chrome.storage.local.set({install});
    }
    return new Promise(resolve => {
      const channel = chrome.runtime.connectNative(host);
      port = channel;
      const timeout = setTimeout(() => { if (!ready) {channel.disconnect();resolve(false);} },4500);
      channel.onDisconnect.addListener(() => {
        void chrome.runtime.lastError;
        if (running?.channel === channel) running.cancelled = true;
        clearTimeout(timeout);
        if (port === channel) {
          const wasReady = ready;
          ready = false;
          if (wasReady) setTimeout(()=>connect(),1000);
        }
        resolve(false);
      });
      channel.onMessage.addListener(async message => {
        if (message.cancel && running?.channel === channel && running.id === message.cancel) {
          running.cancelled = true; return;
        }
        if (message.ready && message.protocol === 1) {
          clearTimeout(timeout); ready=true; resolve(true); return;
        }
        if (!ready || !message.id || !message.task || channel !== port) return;
        if (running) {channel.postMessage({id:message.id,result:deny("profile_session_busy")});return;}
        running={id:message.id, channel, cancelled:false};
        let result;
        try { result=await execute(message,running); }
        catch { result={ok:false,reason:"quiet_bridge_failure",needs_readback:true,result_unknown:true}; }
        finally {running=undefined;}
        if (port === channel && ready) channel.postMessage({id:message.id,result});
      });
      channel.postMessage({protocol:1,install,pair,browser:/Edg\//.test(navigator.userAgent)?"edge":"chrome"});
    });
  })();
  try {return await opening;} finally {opening=undefined;openingPair=false;}
}
// A native permission dialog can dismiss the popup before request() resolves.
// Only a recent explicit button press plus the browser grant can finish pairing.
chrome.permissions.onAdded?.addListener(async permissions=>{
  if (Date.now() >= allSitesIntentUntil || !permissions.origins?.some(o=>allSites.origins.includes(o))) return;
  if (await chrome.permissions.contains(allSites)) {
    allSitesIntentUntil = 0;
    await connect(true).catch(()=>false);
  }
});
chrome.permissions.onRemoved?.addListener(permissions=>{
  if (!permissions.origins?.length) return;
  allSitesIntentUntil = 0;
  if (running) running.cancelled = true;
});
chrome.runtime.onMessage.addListener((m,sender,reply)=>{
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL("permission.html")) return;
  if (m.type==="allSitesIntent") {allSitesIntentUntil=Date.now()+60000;reply({ok:true});return;}
  if (m.type==="status") {reply({ready});return;}
  if (m.type==="pair") {allSitesIntentUntil=0;connect(true).then(ok=>reply({ready:ok})).catch(()=>reply({ready:false}));return true;}
});
chrome.runtime.onStartup.addListener(()=>connect());
chrome.runtime.onInstalled.addListener(()=>connect());
connect().catch(()=>{});
