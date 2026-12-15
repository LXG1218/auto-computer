"""Opt-in Windows acceptance probe for the paired daily browser.

Use the repository's Python environment and pass the desired number of cold
connections. Minimize all windows of the selected browser before running.
Pass --chrome after the count to exercise Chrome. The localhost tabs stay
open if the CLI has detached and no longer proves ownership. For Edge, a
preflight refusal before attachment is a quiet-mode pass, not a page pass.
"""
import sys,ctypes,json,os,pathlib,re,subprocess,threading,time,uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import win32api,win32gui,win32process
repo=pathlib.Path(__file__).resolve().parents[1]
ac=pathlib.Path(os.environ["LOCALAPPDATA"])/"AutoComputer"
cfg=json.loads((ac/"runtime.json").read_text(encoding="utf-8-sig"))
slug=uuid.uuid4().hex
user32=ctypes.windll.user32
out=subprocess.check_output(["tasklist.exe","/fo","csv","/nh"],text=True,encoding="mbcs",errors="replace")
names={}
for item in out.splitlines():
    entry=re.match(r'"(chrome\.exe|msedge\.exe)","(\d+)"',item,re.I)
    if entry:
        names[int(entry[2])]=entry[1].casefold()
def windows():
    data={}
    def visit(hwnd,_):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd)=="Chrome_WidgetWin_1":
            _,pid=win32process.GetWindowThreadProcessId(hwnd)
            if pid not in names:
                try:
                    handle=win32api.OpenProcess(0x1000,False,pid)
                    try: names[pid]=os.path.basename(win32process.GetProcessImageFileName(handle)).casefold()
                    finally: handle.Close()
                except Exception: pass
            name=names.get(pid)
            if name:
                data[hwnd]=(name,bool(win32gui.IsIconic(hwnd)))
    win32gui.EnumWindows(visit,None)
    return data
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path!="/"+slug:
            self.send_error(404)
            return
        body=b'<!doctype html><title>Auto Computer local acceptance</title><input id="probe" value="initial"><output id="writes">0</output><script>let writes=0;document.querySelector("#probe").oninput=()=>document.querySelector("#writes").textContent=++writes;</script>'
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self,*args): pass
import tempfile
from contextlib import ExitStack
with tempfile.TemporaryDirectory(prefix="ac-edge-retest-") as probe_dir, ThreadingHTTPServer(("127.0.0.1",0),Handler) as server, ExitStack() as cleanup:
    t=threading.Thread(target=server.serve_forever,daemon=True)
    t.start()
    cleanup.callback(server.shutdown)

    env={**os.environ,"AUTO_COMPUTER_HOME":str(ac),"AUTO_COMPUTER_TOOLS_DIR":cfg["tools"],"AUTO_COMPUTER_PYTHON":cfg["python"],"AUTO_COMPUTER_DAILY_HELPER":str(repo/"skill/auto-computer/scripts/browser_task.py"),"PYTHONDONTWRITEBYTECODE":"1"}
    helper=pathlib.Path(probe_dir)/"trace_helper.py"
    helper.write_text("import os,sys,time,json,pathlib\nsys.path.insert(0,os.environ[\"AC_TRACE_SCRIPTS\"])\nimport browser_task as t\ndef mark(label):\n    with open(os.environ[\"AC_TRACE_FILE\"],\"a\",encoding=\"utf8\") as f:\n        f.write(json.dumps([time.perf_counter_ns(),label])+\"\\n\")\ndef wrap(mod,name):\n    orig=getattr(mod,name)\n    def traced(*a,**kw):\n        label=name\n        if name==\"_command\":\n            label=\"run.navigate\" if '\"actions\":[]' in str(a[-1]) else \"run.fill_read\"\n        mark(label+\":begin\")\n        try: return orig(*a,**kw)\n        finally: mark(label+\":end\")\n    setattr(mod,name,traced)\nfor x in (\"_status\",\"_reconnect\",\"_window_snapshot\",\"_detach\",\"_cli_list\"): wrap(t.sessions,x)\nwrap(t,\"_command\")\nt.main()\n",encoding="utf-8")
    trace=pathlib.Path(probe_dir)/"phases"
    env.update(AC_TRACE_FILE=str(trace),AC_TRACE_SCRIPTS=str(repo/"skill/auto-computer/scripts"),AUTO_COMPUTER_DAILY_HELPER=str(helper))
    class LastInput(ctypes.Structure): _fields_=[("cbSize",ctypes.c_uint),("dwTime",ctypes.c_uint)]
    def last_input():
        info=LastInput(); info.cbSize=ctypes.sizeof(info)
        user32.GetLastInputInfo(ctypes.byref(info))
        return info.dwTime
    failures = 0
    for browser,exename in ((("chrome","chrome.exe") if "--chrome" in sys.argv else ("edge","msedge.exe")),) * int(sys.argv[1] if len(sys.argv)>1 else 1):
        trace.unlink(missing_ok=True)
        slug=uuid.uuid4().hex
        url=f"http://127.0.0.1:{server.server_port}/{slug}"
        existing={h for h,(n,m) in windows().items() if n==exename and m}
        total={h for h,(n,m) in windows().items() if n==exename}
        if not existing or existing!=total:
            raise SystemExit(f"{browser}: all existing windows must already be minimized")
        done=threading.Event()
        ready=threading.Event()
        hooks_ok=[]
        samples=[]
        transitions=[]
        base_input=last_input()
        def observe():
            from ctypes import wintypes

            callback_type = ctypes.WINFUNCTYPE(
                None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD,
            )
            @callback_type
            def record_event(_hook, event, hwnd, object_id, child_id, _thread, _tick):
                if hwnd and object_id == 0 and child_id == 0:
                    targets = windows()
                    if hwnd in existing or targets.get(hwnd, (None,))[0] == exename:
                        kind = {3: "foreground", 22: "minimize_start", 23: "minimize_end"}[event]
                        transitions.append((time.perf_counter_ns(), f"event:{kind}"))

            user32.SetWinEventHook.restype = wintypes.HANDLE
            user32.SetWinEventHook.argtypes = [
                wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            ]
            user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
            hooks = [user32.SetWinEventHook(low, high, None, record_event, 0, 0, 0)
                     for low, high in ((3, 3), (22, 23))]
            hooks_ok.extend(bool(hook) for hook in hooks)
            ready.set()
            try:
                observe_samples()
            finally:
                win32gui.PumpWaitingMessages()
                for hook in hooks:
                    if hook:
                        user32.UnhookWinEvent(hook)

        def observe_samples():
            previous=(False,True,False)
            while not done.wait(.006):
                win32gui.PumpWaitingMessages()
                current=(win32gui.GetForegroundWindow() in {h for h,(n,m) in windows().items() if n==exename}, all(win32gui.IsIconic(h) for h in existing), last_input()!=base_input)
                if current!=previous:
                    transitions.append((time.perf_counter_ns(),"edge_fg=%s all_min=%s input_changed=%s"%current))
                    previous=current
                samples.append((win32gui.GetForegroundWindow(),all(win32gui.IsIconic(h) for h in existing)))
        initial=win32gui.GetForegroundWindow()
        watcher=threading.Thread(target=observe,daemon=True)
        watcher.start()
        if not ready.wait(2) or not all(hooks_ok):
            done.set()
            watcher.join(1)
            raise RuntimeError("Could not start Windows browser event observation")
        request = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 1,
            "params": {
                "name": "daily_browser_run",
                "arguments": {
                    "browser": browser,
                    "profile": "Default",
                    "url": url,
                    "open_site": True,
                    "total_timeout_ms": 18000,
                    "actions": [
                        {"op": "fill", "selector": "#probe", "value": "fixture-ok"},
                        {"op": "read", "selector": "#probe"},
                        {"op": "read", "selector": "#writes"},
                    ],
                },
            },
        }
        start=time.perf_counter_ns()
        try:
            cli=subprocess.run(["node",str(repo/"mcp/edge_mcp.cjs")],input=json.dumps(request)+"\n",capture_output=True,text=True,encoding="utf-8",env=env,timeout=32,cwd=probe_dir)
        finally:
            finished=time.perf_counter_ns()
            time.sleep(1)
            done.set()
            watcher.join(1)
        marks=[json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
        print([(round((ts-start)/1e6),name) for ts,name in sorted([*transitions,*marks],key=lambda pair:pair[0])],flush=True)
        rows=[json.loads(line) for line in cli.stdout.splitlines() if line.startswith("{")]
        response=next((row for row in rows if row.get("id")==1),{})
        result=response.get("result",{}).get("structuredContent",{})
        steps=result.get("steps",[])
        summary = {
            "browser": browser,
            "ok": result.get("ok"),
            "reason": result.get("reason"),
            "blockers": result.get("blockers", []),
            "verified": result.get("profile_verified"),
            "readback": len(steps) == 3 and steps[1].get("text") == "fixture-ok"
                        and steps[2].get("text") == "1",
            "all_initial_windows_stayed_minimized": all(minimized for _, minimized in samples)
                and all(win32gui.IsIconic(hwnd) for hwnd in existing),
            "same_foreground_at_every_sample": all(hwnd == initial for hwnd, _ in samples)
                and win32gui.GetForegroundWindow() == initial,
            "samples": len(samples),
            "target_was_foreground": any(hwnd in total for hwnd, _ in samples),
            "session_reused": result.get("session_reused"),
            "total_windows_before": len(total),
            "total_windows_after": sum(1 for name, _ in windows().values() if name == exename),
            "elapsed_ms": result.get("elapsed_ms"),
            "wall_ms": round((finished - start) / 1e6),
            "background_window_status": result.get("background_window_status"),
            "detached": result.get("detached"),
        }
        edge_event = any(label in {"event:foreground", "event:minimize_end"} for _, label in transitions)
        summary["browser_activation_event"] = edge_event
        blocked = (browser == "edge" and not result.get("ok") and result.get("action_started") is False
                   and result.get("blockers") == ["edge_background_attach_may_activate_window"]
                   and not any(name.startswith(("_reconnect:", "run.")) for _, name in marks))
        summary["quiet_refusal_before_attach"] = blocked
        print(json.dumps(summary), flush=True)
        if ((not blocked and not all(summary[key] for key in ("ok", "verified", "readback", "detached")))
                or not summary["all_initial_windows_stayed_minimized"]
                or summary["target_was_foreground"] or edge_event):
            failures += 1


raise SystemExit(bool(failures))
