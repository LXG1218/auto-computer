import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = ROOT / "mcp" / "edge_mcp.cjs"


def run(request, env):
    proc = subprocess.run(["node", str(NODE)], input=json.dumps(request) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=10, env=env)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return json.loads(proc.stdout.splitlines()[-1])["result"]["structuredContent"]


def test_daily_tool_exposes_session_continuation_and_locator_description():
    proc = subprocess.run(["node", str(NODE)], input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', capture_output=True, text=True, encoding="utf-8", timeout=10)
    tool = next(x for x in json.loads(proc.stdout.splitlines()[-1])["result"]["tools"] if x["name"] == "daily_browser_run")
    props = tool["inputSchema"]["properties"]
    assert props["keep_session"]["type"] == "boolean"
    assert props["continuation"]["type"] == "string"
    assert "45 seconds" in props["keep_session"]["description"]
    assert "Single-use" in props["continuation"]["description"]
    assert "role/name or label" in tool["description"]


def test_new_locator_or_session_options_never_fallback_to_kept():
    with tempfile.TemporaryDirectory() as td:
        helper = Path(td) / "helper.py"
        helper.write_text("import json,sys\nreq=json.load(sys.stdin)\nprint(json.dumps({'ok':False,'available':False,'reason':'daily_unavailable'}))\n", encoding="utf-8")
        env = os.environ.copy()
        env.update({"AUTO_COMPUTER_HOME": td, "AUTO_COMPUTER_DAILY_HELPER": str(helper), "AUTO_COMPUTER_PYTHON": sys.executable})
        base = {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"daily_browser_run","arguments":{"url":"https://example.com/","browser":"edge","actions":[{"op":"read","role":"button","name":"Continue"}],"fallback_to_kept":True}}}
        res = run(base, env)
        assert not res.get("fallback_used")
        base["params"]["arguments"] = {"url":"https://example.com/","browser":"edge","actions":[{"op":"read","selector":"button"}],"fallback_to_kept":True,"keep_session":True}
        res = run(base, env)
        assert not res.get("fallback_used")


def test_changed_window_daily_failure_never_falls_back():
    with tempfile.TemporaryDirectory() as td:
        helper = Path(td) / "helper.py"
        helper.write_text("import json,sys\njson.load(sys.stdin)\nprint(json.dumps({'ok':False,'available':False,'reason':'daily_unavailable','background_window_status':'changed','action_started':False}))\n", encoding="utf-8")
        env = os.environ.copy()
        env.update({"AUTO_COMPUTER_HOME": td, "AUTO_COMPUTER_DAILY_HELPER": str(helper), "AUTO_COMPUTER_PYTHON": sys.executable})
        request = {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"daily_browser_run","arguments":{"url":"https://example.com/","browser":"edge","fallback_to_kept":True}}}
        result = run(request, env)
        assert not result.get("fallback_used")


def test_preflight_popup_blocker_allows_only_opted_in_new_site_reads():
    js = r"""
const fs=require("node:fs"), vm=require("node:vm");
const src=fs.readFileSync(process.argv[1],"utf8");
const fn=vm.runInNewContext("("+src.slice(src.indexOf("function isSafeDailyFallback"),src.indexOf("async function runActionsOnSession"))+")");
const blocked={ok:false,available:false,profile_verified:false,action_started:false,background_only:true,
  reason:"daily_browser_attach_unavailable",blockers:["edge_background_attach_may_activate_window"]};
const request={browser:"edge",open_site:true,fallback_to_kept:true,actions:[{op:"read",selector:"#orders"}]};
const changes=[{},{open_site:false},{profile:"Profile 2"},{fallback_to_kept:false},
               {actions:[{op:"fill",selector:"#orders",value:"2"}]},{continuation:"x"},{keep_session:true},
               {actions:[{op:"read",selector:"text=orders"}]},{actions:[{op:"read_list",selector:"li"}]}];
console.log(JSON.stringify(changes.map(change=>fn(blocked,{...request,...change})).concat(
  fn({...blocked,action_started:true},request),fn({...blocked,background_window_status:"changed"},request),
  fn({ok:false,available:false,reason:"daily_unavailable"},{...request,actions:[{op:"click",selector:"#submit"}]}),
  fn({ok:false,available:false,reason:"daily_unavailable"},request),
  fn({ok:false,available:false,error:"Playwright CLI not found: missing"},{...request,actions:[{op:"click",selector:"#submit"}]}),
  fn({ok:false,available:false,error:"Playwright CLI not found: missing"},request))));
"""
    result = subprocess.run(["node", "-e", js, str(NODE)], check=True, capture_output=True, text=True, timeout=10)
    assert json.loads(result.stdout) == [True] + [False] * 11 + [True, False, True]


def test_legacy_daily_unavailable_write_never_falls_back_to_kept():
    with tempfile.TemporaryDirectory() as td:
        helper = Path(td) / "helper.py"
        marker = Path(td) / "write-marker"
        helper.write_text(
            "import json,sys,pathlib\nreq=json.load(sys.stdin)\n"
            f"pathlib.Path({str(marker)!r}).write_text('helper ran')\n"
            "print(json.dumps({'ok':False,'available':False,'reason':'daily_unavailable'}))\n",
            encoding="utf-8",
        )
        env = os.environ.copy()
        env.update({"AUTO_COMPUTER_HOME": td, "AUTO_COMPUTER_DAILY_HELPER": str(helper), "AUTO_COMPUTER_PYTHON": sys.executable})
        request = {"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"daily_browser_run","arguments":{
            "url":"https://example.com/","browser":"edge","profile":"Default","open_site":True,"fallback_to_kept":True,
            "actions":[{"op":"click","selector":"#submit"}]}}}
        result = run(request, env)
        assert result.get("fallback_used") is None
        assert result["reason"] == "daily_unavailable"
        assert marker.read_text(encoding="utf-8") == "helper ran"
