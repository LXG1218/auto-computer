"""Page ownership lives on Playwright's Page, never inferred from an URL alone."""
from __future__ import annotations

import json

# The extension creates a background blank during a fresh attach. Never adopt an
# existing page from a reused session, or one that has been visible or edited.
_RELEASE = """
async (p, key, finish=false) => {
  const state=p[Symbol.for('ac.owned')];
  if (!state || state.key!==key || p.isClosed() || p.url()!==state.url ||
      (state.dirty && !finish)) return false;
  try {
    const safe=await p.evaluate(k=>{
      const guard=globalThis[Symbol.for('ac.guard.'+k)];
      return guard && !guard.touched && document.hidden && !document.hasFocus() &&
        !document.querySelector('[contenteditable=true]:focus') &&
        !Array.from(document.querySelectorAll('input,textarea')).some(el=>
          el.type==='file' ? el.files.length : el.type!=='hidden' && el.value!==el.defaultValue);
    },key);
    if (!safe || p.url()!==state.url || p.isClosed()) return false;
    await p.close({runBeforeUnload:false});
    return true;
  } catch { return false; }
}
"""


def release_code(chain: str) -> str:
    return ("async page => {const release=" + _RELEASE + ";const key=" + json.dumps(chain)
            + ";for(const p of page.context().pages()) if(await release(p,key)) return {closed:1};return {closed:0}}")


def wrap(code: str, *, chain: str, start_ms: int | None, keep: bool, finish: bool,
         write: bool, navigation: bool = False) -> str:
    opts = json.dumps({"key": chain, "start":start_ms, "keep":keep, "finish":finish,
                       "write":write, "navigation":navigation}, separators=(",",":"))
    return """async page => {
 const cfg=""" + opts + """, release=""" + _RELEASE + """, work=""" + code + """;
 const mark=Symbol.for('ac.owned');
 const ctx=page.context();
 let owned=ctx.pages().find(p=>p[mark]?.key===cfg.key);
 let fresh=false;
 if (cfg.start && ctx.pages().length===1 && page.url()==='about:blank') {
    fresh=await page.evaluate(start=>performance.timeOrigin>=start && document.hidden &&
      !document.hasFocus() && !window.opener && history.length===1 &&
      !document.body?.childElementCount && !document.body?.textContent,cfg.start).catch(()=>false);
    if (!fresh) return {ok:false,available:false,action_started:false,reason:'unverified_blank_page',steps:[]};
 }
 if (owned && cfg.write) owned[mark].dirty=true;
 const r=await work(page);
 if (fresh && !page.isClosed() && (page.url()==='about:blank' ||
     (r.target_tab_verified && page.url()===r.verified_url))) {
    owned=page;
    owned[mark]={key:cfg.key,url:page.url(),dirty:cfg.write};
    await page.evaluate(k=>{
       const state={touched:!document.hidden};
       globalThis[Symbol.for('ac.guard.'+k)]=state;
       for (const type of ['visibilitychange','pointerdown','keydown','input','drop'])
         addEventListener(type,e=>{if(e.isTrusted)state.touched=true;},true);
    },cfg.key).catch(()=>{});
 }
 if (owned) {
   if ((cfg.keep || cfg.navigation) && r.ok && !r.page_changed) r.owned_page=true;
   else r.page_closed=await release(owned,cfg.key,cfg.finish && r.ok && !r.page_changed);
 }
 return r;
}"""
