import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EDGE_MCP = ROOT / "mcp" / "edge_mcp.cjs"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/popup"):
            body = b"<html><title>popup</title><body>popup</body></html>"
        elif self.path.startswith("/slow"):
            body = b"<html><title>slow</title><body>loaded</body></html>"
        else:
            body = ("<html><title>root</title><body><a id='open' target='_blank' href='"
                    f"http://127.0.0.1:{self.server.server_port}/popup"
                    "'>open</a>ready</body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


class TaskPageLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _run(self, requests):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["AUTO_COMPUTER_HOME"] = tmp
            env["AUTO_COMPUTER_PROFILE_ROOT"] = str(Path(tmp) / "profiles")
            proc = subprocess.run(
                ["node", str(EDGE_MCP)],
                input="\n".join(json.dumps({"jsonrpc": "2.0", "id": i + 1,
                                                "method": "tools/call", "params": req})
                               for i, req in enumerate(requests)) + "\n",
                capture_output=True, text=True, encoding="utf-8", timeout=45, env=env,
            )
            self.assertEqual(0, proc.returncode, msg=proc.stderr or proc.stdout)
            return [json.loads(line)["result"]["structuredContent"]
                    for line in proc.stdout.splitlines() if line.strip()]

    def test_timeout_closes_temporary_target_and_preserves_existing_tab(self):
        preexisting = {"name": "open_tab", "arguments": {"url": self.base + "/slow", "profile": "auto"}}
        task = {"name": "open_and_run", "arguments": {
            "url": self.base + "/slow", "profile": "auto", "wait_selector": "#never",
            "wait_timeout_ms": 500, "total_timeout_ms": 1200,
        }}
        listing = {"name": "list_tabs", "arguments": {"profile": "auto"}}
        stop = {"name": "stop_auto_browser", "arguments": {"profile": "auto"}}
        opened, result, tabs, _ = self._run([preexisting, task, listing, stop])
        self.assertFalse(result["ok"], msg=result)
        self.assertEqual([opened["target_id"]], [t["target_id"] for t in tabs["tabs"] if t["url"] != "about:blank"], msg=tabs)

    def test_explicit_keep_retains_task_page(self):
        task = {"name": "open_and_run", "arguments": {
            "url": self.base + "/", "profile": "auto", "close_after": False,
            "actions": [{"op": "wait", "ms": 250}],
        }}
        listing = {"name": "list_tabs", "arguments": {"profile": "auto"}}
        stop = {"name": "stop_auto_browser", "arguments": {"profile": "auto"}}
        result, tabs, _ = self._run([task, listing, stop])
        self.assertTrue(result["ok"], msg=result)
        urls = [t["url"] for t in tabs["tabs"]]
        self.assertTrue(any(url.endswith("/") for url in urls), msg=tabs)

    def test_explicit_keep_retains_each_page_in_multipage_run(self):
        task = {"name": "open_and_run", "arguments": {
            "urls": [self.base + "/", self.base + "/slow"], "profile": "auto", "close_after": False,
        }}
        listing = {"name": "list_tabs", "arguments": {"profile": "auto"}}
        stop = {"name": "stop_auto_browser", "arguments": {"profile": "auto"}}
        result, tabs, _ = self._run([task, listing, stop])
        self.assertTrue(result["ok"], msg=result)
        self.assertEqual(2, sum(t["url"].startswith(self.base) for t in tabs["tabs"]), msg=tabs)

    def test_ten_page_batch_leaves_no_task_pages(self):
        task = {"name": "open_and_run", "arguments": {
            "urls": [f"{self.base}/slow?i={i}" for i in range(10)], "profile": "auto",
        }}
        listing = {"name": "list_tabs", "arguments": {"profile": "auto"}}
        stop = {"name": "stop_auto_browser", "arguments": {"profile": "auto"}}
        anchor = {"name":"open_tab","arguments":{"profile":"auto","url":self.base + "/anchor"}}
        kept, result, tabs, _ = self._run([anchor, task, listing, stop])
        self.assertTrue(result["ok"], msg=result)
        self.assertEqual(10, result["count"])
        self.assertEqual([kept["target_id"]], [t["target_id"] for t in tabs["tabs"] if t["url"].startswith(self.base)], msg=tabs)

    def test_task_cleanup_uses_opener_chain_and_closes_children_before_root(self):
        harness = r'''const { createTaskPageTracker } = require(process.argv[1]);
const listeners = new Map();
const pages = new Map([['existing', {targetId:'existing', type:'page'}]]);
const closed = [];
const cdp = {
  onEvent(name, fn) { listeners.set(name, fn); },
  offEvent(name, fn) { if (listeners.get(name) === fn) listeners.delete(name); },
  async command(name, args) {
    if (name === 'Target.getTargets') return {targetInfos:[...pages.values()]};
    if (name === 'Target.closeTarget') {
      closed.push(args.targetId); pages.delete(args.targetId);
      if (args.targetId === 'root' && !pages.has('late')) {
        const info = {targetId:'late', openerId:'root', type:'page'};
        pages.set('late', info); listeners.get('Target.targetCreated')?.({targetInfo:info});
      }
      return {};
    }
    return {};
  }
};
const tracker = createTaskPageTracker(cdp, 'root');
for (const info of [
 {targetId:'root', type:'page'},
 {targetId:'child', openerId:'root', type:'page'},
 {targetId:'grandchild', openerId:'child', type:'page'},
 {targetId:'foreign', openerId:'existing', type:'page'}
]) { pages.set(info.targetId, info); listeners.get('Target.targetCreated')?.({targetInfo:info}); }
tracker.close().then(() => {
 if (!closed.includes('child') || !closed.includes('grandchild') || !closed.includes('late')) throw Error('descendant leaked '+closed);
 if (closed.length !== new Set(closed).size) throw Error('repeated close '+closed);
 if (closed.includes('foreign') || !pages.has('existing') || !pages.has('foreign')) throw Error('unrelated page was touched');
 if (listeners.has('Target.targetCreated')) throw Error('listener leaked');
 if (closed.indexOf('root') < Math.max(closed.indexOf('child'), closed.indexOf('grandchild'))) throw Error('root closed before descendants');
}).catch(e => { console.error(e); process.exitCode=1; });'''
        proc = subprocess.run(["node", "-e", harness, str(ROOT / "mcp" / "task_page_lifecycle.cjs")], capture_output=True, text=True, timeout=10)
        self.assertEqual(0, proc.returncode, msg=proc.stderr or proc.stdout)

    def test_closing_last_manual_page_releases_the_browser(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, AUTO_COMPUTER_HOME=temp, AUTO_COMPUTER_PROFILE_ROOT=str(Path(temp) / "profiles"))
            proc = subprocess.Popen(["node",str(EDGE_MCP)],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                    text=True,encoding="utf8")
            def call(n, name, args):
                data = {"jsonrpc":"2.0","id":n,"method":"tools/call","params":{"name":name,"arguments":args}}
                proc.stdin.write(json.dumps(data)+"\n")
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())["result"]
            try:
                opened = call(1, "open_tab", {"url":self.base+"/slow","profile":"auto"})["structuredContent"]
                args = {"target_id":opened["target_id"],"profile":"auto"}
                result = call(2, "close_tab", args)["structuredContent"]
                self.assertTrue(result.get("browser_closed"), result)
                again = call(3, "close_tab", args)
                self.assertTrue(again.get("isError"),again)
                self.assertFalse(list((Path(temp)/"profiles").glob("*-auto-*")))
            finally:
                proc.stdin.close()
                proc.wait(timeout=15)
                proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
