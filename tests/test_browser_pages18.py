from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skill" / "auto-computer" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import browser_pages
import browser_task


NODE = r"""
const vm=require('node:vm');
const payload=JSON.parse(process.argv[1]);
const run=async cases=>{
 const state={closed:false, safe:true, touched:false, dirty:false};
 const p={url:()=>state.url||'about:blank',isClosed:()=>state.closed,
  context:()=>({pages:()=>state.pages}),
  evaluate:async (fn,arg)=>{const s=String(fn);if(s.includes('performance.timeOrigin'))return true;
   if(s.includes('const guard='))return state.safe&&!state.touched;
   if(s.includes('globalThis[Symbol.for'))return true;return true;},
  close:async()=>{state.closed=true;}};
 state.url='about:blank';state.pages=[p];
 const outcomes={};
 for(const c of cases){
   state.url='about:blank';state.closed=false;state.safe=true;state.touched=false;state.dirty=false;p[Symbol.for('ac.owned')]=undefined;
   const wrapped=eval('('+c.code+')');
   outcomes[c.name]=await wrapped(p);
   outcomes[c.name].closed=state.closed;
 }
 return outcomes;
};
(async()=>{
 const wrap=await run(payload.wrapCases);
 const releaseFn=eval('('+payload.release+')');
 const state={closed:false,safe:true,touched:false};
 const p={url:()=> 'https://shop.test/a',isClosed:()=>state.closed,
   context:()=>({pages:()=>[p]}),evaluate:async()=>state.safe&&!state.touched,close:async()=>{state.closed=true;}};
 p[Symbol.for('ac.owned')]={key:'chain',url:'https://shop.test/a',dirty:false};
 const release=await releaseFn(p);
 const takeover={closed:false,safe:false};
 const p2={url:()=> 'https://shop.test/a',isClosed:()=>takeover.closed,
   context:()=>({pages:()=>[p2]}),evaluate:async()=>takeover.safe,close:async()=>{takeover.closed=true;}};
 p2[Symbol.for('ac.owned')]={key:'chain',url:'https://shop.test/a',dirty:false};
 const takeoverRelease=await releaseFn(p2);
 const frames=[];
 for(const cross of [false,true]){
   let closed=false;
   const targetFrame={url:()=>cross?'https://other.test/frame':'https://shop.test/frame',
     locator:()=>({evaluate:async()=> 'frame value'})};
   const iframe={count:async()=>1,elementHandle:async()=>({contentFrame:async()=>targetFrame})};
   const targetPage={url:()=> 'https://shop.test/a',isClosed:()=>closed,
     context:()=>({pages:()=>[targetPage]}),waitForLoadState:async()=>{},
     locator:s=>s==='body'?{waitFor:async()=>{}}:iframe};
   const taskFn=eval('('+payload.taskCode+')');
   frames.push(await taskFn(targetPage));
 }
 process.stdout.write(JSON.stringify({wrap,release:release.closed,releaseClosed:state.closed,takeoverRelease:takeoverRelease.closed,takeoverClosed:takeover.closed,frames}));
})().catch(e=>{console.error(e.stack||e);process.exit(1)});
"""


class BrowserPages18Tests(unittest.TestCase):
    def test_new_window_link_is_stopped_before_playwright_click(self):
        code = browser_task._task_code("https://shop.test/a", [{"op":"click","selector":"a"}], False)
        harness = r"""
let clicked = false;
const p = {url:()=>"https://shop.test/a",context:()=>({pages:()=>[p]}),isClosed:()=>false,
 waitForLoadState:async()=>{},locator:()=>({waitFor:async()=>{},click:async()=>{clicked=true;},
 evaluate: async fn=>fn({closest:()=>({target:"_blank"})})})};
eval("("+process.argv[1]+")")(p).then(r=>console.log(JSON.stringify({clicked,r})));
"""
        proc = subprocess.run(["node","-e",harness,code], capture_output=True, text=True, timeout=10, check=True)
        result = json.loads(proc.stdout)
        self.assertFalse(result["clicked"])
        self.assertEqual(result["r"]["reason"], "would_open_window")

    def _node(self, payload):
        with tempfile.TemporaryDirectory(prefix="browser-pages18-") as home:
            env = dict(os.environ, AUTO_COMPUTER_HOME=home)
            proc = subprocess.run(["node", "-e", NODE, json.dumps(payload)], cwd=ROOT,
                                  env=env, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(0, proc.returncode, proc.stderr)
        return json.loads(proc.stdout)

    def test_wrap_release_ownership_paths(self):
        configs = {
            "fresh_clean": dict(start_ms=1, keep=False, finish=False, write=False),
            "fresh_write": dict(start_ms=1, keep=False, finish=False, write=True),
            "keep": dict(start_ms=1, keep=True, finish=False, write=False),
            "finish": dict(start_ms=1, keep=False, finish=True, write=True),
            "existing": dict(start_ms=None, keep=False, finish=False, write=False),
        }
        codes = {}
        for name, cfg in configs.items():
            work = "async page=>({ok:true,target_tab_verified:true,verified_url:'https://shop.test/a',steps:[]})"
            codes[name] = browser_pages.wrap(work, chain="chain", **cfg)
        result = self._node({
            "wrapCases": [{"name": n, "code": codes[n]} for n in configs],
            "release": browser_pages.release_code("chain"),
            "taskCode": browser_task._task_code("https://shop.test/a", [{"op":"read","selector":"#x","frame":"iframe"}], False),
        })
        self.assertTrue(result["wrap"]["fresh_clean"]["closed"])
        self.assertFalse(result["wrap"]["fresh_write"]["closed"])
        self.assertFalse(result["wrap"]["keep"]["closed"])
        self.assertTrue(result["wrap"]["keep"]["owned_page"])
        self.assertTrue(result["wrap"]["finish"]["closed"])
        self.assertFalse(result["wrap"]["existing"]["closed"])
        self.assertTrue(result["release"])
        self.assertTrue(result["releaseClosed"])
        self.assertFalse(result["takeoverRelease"])
        self.assertFalse(result["takeoverClosed"])
        self.assertTrue(result["frames"][0]["ok"], result["frames"][0])
        self.assertEqual("frame value", result["frames"][0]["steps"][0]["text"])
        self.assertFalse(result["frames"][1]["ok"])
        self.assertEqual("frame_origin_unverified", result["frames"][1]["reason"])
