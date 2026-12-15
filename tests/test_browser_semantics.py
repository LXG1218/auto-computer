import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "auto-computer" / "scripts"))
import browser_task


class BrowserSemanticsTests(unittest.TestCase):
    def test_unavailable_aria_and_ambiguous_scope_stop_before_any_write(self):
        url = "https://shop.example/"
        click = {"op": "click", "selector": "#save"}
        for actions, reason in (
            ([{"op":"inspect", "format":"aria"}, click], "aria_snapshot_unavailable"),
            ([{**click, "scope":".row"}], "ambiguous_scope"),
        ):
            code = browser_task._task_code(url, actions, False)
            harness = r"""
let clicks=0;
const page={url:()=> 'https://shop.example/', isClosed:()=>false, waitForLoadState:async()=>{},
  locator:()=>({waitFor:async()=>{},count:async()=>2,click:async()=>clicks++}),context:()=>({pages:()=>[page]})};
eval('('+process.argv[1]+')')(page).then(result=>process.stdout.write(JSON.stringify({result,clicks})));
"""
            proc = subprocess.run(["node","-e",harness,code], capture_output=True, text=True, check=True, timeout=10)
            output = json.loads(proc.stdout)
            self.assertFalse(output["result"]["ok"])
            self.assertEqual(reason, output["result"]["reason"])
            self.assertEqual(0, output["clicks"])

    def test_validation_for_inspect_and_semantic_locators(self):
        base = {"url": "https://shop.example/orders"}
        clean = browser_task._validate({**base, "actions": [{"op": "inspect", "scope": "main", "filter": "save", "limit": 3}]})
        self.assertEqual({"op": "inspect", "selector": "main", "filter": "save", "limit": 3, "format": "controls"}, clean["actions"][0])
        self.assertEqual("aria", browser_task._validate({**base, "actions": [{"op": "inspect", "format": "aria"}]})["actions"][0]["format"])
        sem = browser_task._validate({**base, "actions": [{"op": "click", "role": "button", "name": "Save"}]})["actions"][0]
        self.assertTrue(sem["exact"])
        self.assertEqual("Save", sem["name"])
        with self.assertRaises(ValueError):
            browser_task._validate({**base, "actions": [{"op": "inspect", "limit": 51}]})
        with self.assertRaises(ValueError):
            browser_task._validate({**base, "actions": [{"op": "fill", "role": "textbox"}]})
        with self.assertRaises(ValueError):
            browser_task._validate({**base, "actions": [{"op": "click", "role": "button", "name": "Save", "exact": False}]})

    def test_generated_code_uses_native_exact_locator_and_bounded_inspect(self):
        args = browser_task._validate({"url": "https://shop.example/orders", "actions": [
            {"op": "click", "role": "button", "name": "Save", "scope": "main"},
            {"op": "inspect", "filter": "save", "limit": 4},
            {"op": "read", "label": "Order title", "text_limit": 200},
        ]})
        code = browser_task._task_code(args["url"], args["actions"], False)
        self.assertIn("root.getByRole(action.role, {name:action.name, exact:action.exact !== false})", code)
        self.assertIn("root.getByLabel(action.label, {exact:action.exact !== false})", code)
        self.assertIn("truncated:nodes.total>nodes.items.length", code)
        self.assertIn("type === 'password' || type === 'hidden'", code)
        self.assertIn("action.text_limit || 2000", code)
        self.assertLess(len(code), 12000)
        aria = browser_task._task_code(args["url"], [{"op": "inspect", "format": "aria", "limit": 4}], False)
        self.assertIn("root.ariaSnapshotJSON({mode:'default'})", aria)
        self.assertIn("aria_snapshot_unavailable", aria)

    def test_final_action_redirect_requires_readback(self):
        code = browser_task._task_code("https://shop.example/orders", [{"op": "click", "selector": "button#submit"}], False)
        harness = r"""
let current='https://shop.example/orders'; const page={url:()=>current,isClosed:()=>false,waitForLoadState:async()=>{},locator:s=>({waitFor:async()=>{},evaluate:async()=>false,click:async()=>{current='https://shop.example/receipt'}}),context:()=>({pages:()=>[page]})};
eval('('+process.argv[1]+')')(page).then(x=>process.stdout.write(JSON.stringify(x)));
"""
        proc = subprocess.run(["node", "-e", harness, code], capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(0, proc.returncode, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertFalse(result["ok"])
        self.assertEqual("page_url_changed", result["reason"])
        self.assertTrue(result["needs_readback"])

    def test_inspect_fixture_does_not_return_input_values_or_password(self):
        actions = browser_task._validate({"url": "https://shop.example/orders", "actions": [{"op": "inspect", "limit": 5}]})["actions"]
        code = browser_task._task_code("https://shop.example/orders", actions, False)
        harness = r"""
const fn = eval('(' + process.argv[1] + ')');
const els = [
 {tagName:'BUTTON',getClientRects:()=>[1],getAttribute:k=>k==='aria-label'?'Save':null,innerText:'Save',disabled:false},
 {tagName:'INPUT',type:'text',getClientRects:()=>[1],getAttribute:()=>null,labels:[{innerText:'Secret field'}],disabled:false,value:'DO_NOT_LEAK'},
 {tagName:'INPUT',type:'password',getClientRects:()=>[1],getAttribute:()=>null,disabled:false,value:'PASSWORD'}
];
global.Element=Object; global.HTMLInputElement=class {}; global.getComputedStyle=()=>({visibility:'visible'});
global.document={getElementById:()=>null};
const page={url:()=> 'https://shop.example/orders',isClosed:()=>false,waitForLoadState:async()=>{},locator:(s)=>({waitFor:async()=>{},innerText:async()=>'',evaluateAll:async cb=>cb(els,{filter:'',limit:5}),locator:()=>({evaluateAll:async cb=>cb(els,{filter:'',limit:5})})}),context:()=>({pages:()=>[page]})};
fn(page).then(x=>process.stdout.write(JSON.stringify(x)));
"""
        proc = subprocess.run(["node", "-e", harness, code], capture_output=True, text=True, timeout=10)
        self.assertEqual(0, proc.returncode, proc.stderr)
        output = proc.stdout
        self.assertIn('"name":"Save"', output)
        self.assertNotIn("DO_NOT_LEAK", output)
        self.assertNotIn("PASSWORD", output)

    @unittest.skipUnless(os.environ.get("AUTO_COMPUTER_PLAYWRIGHT_MODULE"), "set AUTO_COMPUTER_PLAYWRIGHT_MODULE to an existing Playwright package")
    def test_real_headless_playwright_controls_and_exact_semantic_locator(self):
        actions = browser_task._validate({"url": "https://fixture.invalid/", "actions": [
            {"op": "inspect", "scope": "main", "limit": 20},
            {"op": "inspect", "scope": "main", "format": "aria", "limit": 20},
            {"op": "fill", "role": "textbox", "name": "Primary email", "scope": "main", "value": "new@example.invalid"},
        ]})["actions"]
        code = browser_task._task_code("https://fixture.invalid/", actions, False)
        harness = r"""
const {chromium}=require(process.argv[1]); const fn=eval('('+process.argv[2]+')');
(async()=>{const browser=await chromium.launch({channel:'msedge',headless:true}); try {const context=await browser.newContext(); const page=await context.newPage();
await page.route('https://fixture.invalid/**',r=>r.fulfill({contentType:'text/html',body:`<main><label id="email-label" for="email">Primary email</label><input id="email" value="old@example.invalid" aria-labelledby="email-label"><label for="other">Customer email</label><input id="other" value="keep@example.invalid"><label for="third">Customer email</label><input id="third" value="also-keep@example.invalid"><input type="password" value="hidden-secret"><button aria-label="Save order">Save</button></main>`})); await page.goto('https://fixture.invalid/');
const result=await fn(page); process.stdout.write(JSON.stringify({result,values:await page.locator('input').evaluateAll(es=>es.map(e=>({changed:e.value==='new@example.invalid',untouched:e.type==='password'?e.value==='hidden-secret':e.value!=='new@example.invalid'})))}));
} finally {await browser.close();}})().catch(e=>{console.error(e);process.exit(1)});
"""
        proc = subprocess.run(["node", "-e", harness, os.environ["AUTO_COMPUTER_PLAYWRIGHT_MODULE"], code], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(0, proc.returncode, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertTrue(result["result"]["ok"], result)
        inspected = result["result"]["steps"][0]["items"]
        self.assertGreaterEqual(sum(x.get("name") == "Customer email" for x in inspected), 2)
        self.assertTrue(any(x.get("role") == "button" and x.get("name") == "Save order" for x in inspected))
        aria = result["result"]["steps"][1]
        self.assertEqual("aria", aria["format"])
        self.assertTrue(any(x.get("role") == "textbox" and x.get("name") == "Primary email" for x in aria["items"]))
        self.assertFalse(any("text" in x or "value" in x for x in aria["items"]))
        self.assertNotIn("hidden-secret", proc.stdout)
        self.assertEqual([{"changed": True, "untouched": False}, {"changed": False, "untouched": True}, {"changed": False, "untouched": True}, {"changed": False, "untouched": True}], result["values"])


if __name__ == "__main__":
    unittest.main()
