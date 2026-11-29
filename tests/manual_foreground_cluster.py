#!/usr/bin/env python3
"""Run the checkout's foreground MCP against a disposable local test window."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "mcp" / "desktop_mcp.py"
GUARD = ROOT / "mcp" / "foreground_guard.py"
POINTS = [(85 + column * 132, 83 + row * 125) for row in range(2) for column in range(4)]


def preview_environment(hide_native_cursor: bool) -> dict[str, str]:
    return {**os.environ, "AUTO_COMPUTER_PREVIEW_HIDES_CURSOR": "1" if hide_native_cursor else "0"}


class Bridge:
    def __init__(self, hide_native_cursor: bool = False) -> None:
        self.hide_native_cursor = hide_native_cursor

    def __enter__(self) -> Bridge:
        self.process = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(BRIDGE)],
            cwd=ROOT,
            env=preview_environment(self.hide_native_cursor),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.request_id = 0
        return self

    def __exit__(self, *exc: Any) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        if self.process.stdout:
            self.process.stdout.close()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.request_id += 1
        body = {"jsonrpc": "2.0", "id": self.request_id, "method": method}
        if params is not None:
            body["params"] = params
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"MCP 进程提前退出（退出码 {self.process.poll()}）")
        response = json.loads(line)
        if response.get("id") != self.request_id:
            raise RuntimeError("MCP 返回了意外的请求编号")
        if "error" in response:
            raise RuntimeError(str(response["error"]))
        return response["result"]

    def foreground(self, target: dict[str, Any], action: str, **kwargs: Any) -> dict[str, Any]:
        result = self.request(
            "tools/call",
            {"name": "foreground_desktop", "arguments": {**target, "action": action, **kwargs}},
        )
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            raise RuntimeError("MCP 没有返回前台操作结果")
        return payload


def get_target(window: tk.Tk, canvas: tk.Canvas) -> tuple[dict[str, Any], list[list[int]]]:
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    user32.GetAncestor.restype = wintypes.HWND
    hwnd = user32.GetAncestor(window.winfo_id(), 2)
    bounds = wintypes.RECT()
    origin = wintypes.POINT()
    if not hwnd or not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(bounds)):
        raise RuntimeError("读取测试窗口的位置失败")
    user32.GetForegroundWindow.restype = wintypes.HWND
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("验收窗已失去前台。点一下验收窗，再选择「看批量点完 8 个」。")
    if not user32.ClientToScreen(wintypes.HWND(canvas.winfo_id()), ctypes.byref(origin)):
        raise RuntimeError("读取测试画布的位置失败")
    return (
        {
            "hwnd": str(hwnd),
            "foreground": True,
            "expected_pid": os.getpid(),
            "expected_foreground": str(hwnd),
            "expected_bounds": [bounds.left, bounds.top, bounds.right, bounds.bottom],
        },
        [[origin.x + x, origin.y + y] for x, y in POINTS],
    )


class ManualPreview:
    def __init__(self, hide_native_cursor: bool) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="ac-pointer-preview-")
        self.path = Path(self.directory.name) / "pointer.json"
        self.state = {
            "active": None, "click": None, "click_id": 0,
            "click_events": [], "finished": False,
        }
        self.dirty = True
        self.flush()
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(GUARD), "--pointer-state", str(self.path),
                 "--parent-pid", str(os.getpid())],
                cwd=ROOT,
                env=preview_environment(hide_native_cursor),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            self.directory.cleanup()
            raise

    def update(self, point: tuple[int, int] | None, clicked: bool = False) -> None:
        self.state["active"] = point
        if clicked and point is not None:
            self.state["click"] = point
            self.state["click_id"] += 1
            click = [self.state["click_id"], *point, time.monotonic()]
            self.state["click_events"] = [*self.state["click_events"][-49:], click]
        self.dirty = True

    def flush(self) -> None:
        if not self.dirty:
            return
        staged = self.path.with_suffix(".tmp")
        staged.write_text(json.dumps(self.state), encoding="utf-8")
        try:
            staged.replace(self.path)
        except PermissionError:
            return
        self.dirty = False

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=2)
        self.directory.cleanup()


class Demo:
    def __init__(self, root: tk.Tk, *, hide_native_cursor: bool = True, verify: bool = False) -> None:
        self.root = root
        self.hide_native_cursor = hide_native_cursor
        self.verify = verify
        self.exit_code = 0
        self.results: queue.Queue[tuple[dict[str, Any] | None, str]] = queue.Queue()
        self.counts = [0] * len(POINTS)
        self.running = False
        self.preview: ManualPreview | None = None

        root.title("Auto Computer - 前台指针验收")
        root.geometry("630x480")
        root.resizable(False, False)
        root.configure(background="#101a2a")

        tk.Label(
            root,
            text="Auto Computer 前台指针验收",
            background="#101a2a",
            foreground="#ecf4ff",
            font=("Microsoft YaHei UI", 18, "bold"),
        ).pack(pady=(13, 0))

        self.status = tk.StringVar(value="连续点击可看完整流程。接管测试时，看到指针开始后移动鼠标。")
        tk.Label(
            root,
            textvariable=self.status,
            width=67,
            anchor="center",
            justify="center",
            wraplength=585,
            height=3,
            background="#101a2a",
            foreground="#aaccf0",
            font=("Microsoft YaHei UI", 9),
        ).pack()

        self.canvas = tk.Canvas(root, width=575, height=275, background="#0f172a", highlightthickness=0)
        self.canvas.pack()
        self.labels = []
        for index, (x, y) in enumerate(POINTS):
            self.canvas.create_oval(x - 22, y - 22, x + 22, y + 22, fill="#153651", outline="#71c9f3", width=2)
            self.canvas.create_text(x, y, text=str(index + 1), fill="#f2f8ff", font=("Segoe UI", 13, "bold"))
            self.labels.append(
                self.canvas.create_text(x, y + 50, text="0 次", fill="#aaccf0", font=("Microsoft YaHei UI", 10))
            )
        self.canvas.bind("<Button-1>", self.count_click)
        self.canvas.bind("<Motion>", self.manual_motion)
        self.canvas.bind("<Leave>", lambda _event: self.clear_manual())
        root.protocol("WM_DELETE_WINDOW", self.close)

        buttons = tk.Frame(root, background="#101a2a")
        buttons.pack(pady=10)
        self.fast = tk.Button(buttons, text="看批量点完 8 个", width=16, command=lambda: self.arm(140))
        self.fast.pack(side=tk.LEFT, padx=10)
        self.takeover = tk.Button(buttons, text="测试中途接管", width=16, command=lambda: self.arm(450, takeover=True))
        self.takeover.pack(side=tk.LEFT, padx=10)
        self.manual = tk.Button(buttons, text="手动看特效", width=16, command=self.toggle_manual)
        self.manual.pack(side=tk.LEFT, padx=10)
        root.after(50, self.read_result)
        root.after(16, self.update_manual_preview)

    def toggle_manual(self) -> None:
        if self.preview:
            self.stop_manual()
            return
        if self.running:
            return
        try:
            self.preview = ManualPreview(self.hide_native_cursor)
        except OSError as error:
            self.status.set(str(error))
            return
        if self.hide_native_cursor:
            self.canvas.configure(cursor="none")
        self.fast.configure(state=tk.DISABLED)
        self.takeover.configure(state=tk.DISABLED)
        self.manual.configure(text="结束手动预览")
        self.status.set("在下方画布上移动和点击鼠标。Esc 可退出预览。")

    def manual_motion(self, event: tk.Event) -> None:
        if self.preview:
            self.preview.update((event.x_root, event.y_root))

    def clear_manual(self) -> None:
        if self.preview:
            self.preview.update(None)

    def update_manual_preview(self) -> None:
        if self.preview:
            if self.preview.process.poll() is None:
                self.preview.flush()
            else:
                self.stop_manual()
        self.root.after(16, self.update_manual_preview)

    def stop_manual(self) -> None:
        if self.preview:
            self.preview.close()
            self.preview = None
        self.canvas.configure(cursor="")
        self.fast.configure(state=tk.NORMAL)
        self.takeover.configure(state=tk.NORMAL)
        self.manual.configure(text="手动看特效")
        self.status.set("手动预览已结束。")

    def close(self) -> None:
        if self.preview:
            self.preview.close()
        self.root.destroy()

    def count_click(self, event: tk.Event) -> None:
        if self.preview:
            self.preview.update((event.x_root, event.y_root), clicked=True)
        for index, (x, y) in enumerate(POINTS):
            if (event.x - x) ** 2 + (event.y - y) ** 2 <= 22**2:
                self.counts[index] += 1
                self.canvas.itemconfigure(self.labels[index], text=f"{self.counts[index]} 次")
                break

    def arm(self, interval_ms: int, *, takeover: bool = False) -> None:
        if self.running or self.preview:
            return
        self.running = True
        self.fast.configure(state=tk.DISABLED)
        self.takeover.configure(state=tk.DISABLED)
        self.manual.configure(state=tk.DISABLED)
        self.counts[:] = [0] * len(POINTS)
        for label in self.labels:
            self.canvas.itemconfigure(label, text="0 次")
        self.status.set("1 秒后开始，请把鼠标停在原处。")
        self.root.after(1000, lambda: self.start(interval_ms, takeover))

    def start(self, interval_ms: int, takeover: bool) -> None:
        if self.hide_native_cursor:
            self.canvas.configure(cursor="none")
        self.status.set("等第一个目标显示计数，再移动鼠标。" if takeover else "批量点击进行中。")
        self.root.update_idletasks()
        try:
            target, points = get_target(self.root, self.canvas)
        except Exception as error:
            self.results.put((None, str(error)))
            return
        threading.Thread(target=self.run, args=(target, points, interval_ms), daemon=True).start()

    def run(self, target: dict[str, Any], points: list[list[int]], interval_ms: int) -> None:
        try:
            with Bridge(self.hide_native_cursor) as bridge:
                capture = bridge.foreground(target, "screenshot")
                screenshot_id = capture.get("screenshotId")
                if not capture.get("ok") or not screenshot_id:
                    raise RuntimeError(str(capture.get("error", "截图没有返回观察 ID")))
                kwargs = {"points": points, "screenshot_id": screenshot_id}
                if interval_ms:
                    kwargs["interval_ms"] = interval_ms
                result = bridge.foreground(target, "click_batch", **kwargs)
                # The real tool has returned; keep this temporary bridge alive for the visual tail.
                time.sleep(0.53)
        except Exception as error:
            self.results.put((None, str(error)))
        else:
            self.results.put((result, ""))

    def read_result(self) -> None:
        try:
            result, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            completed = sum(self.counts)
            if error:
                message = error
            elif result is not None and result.get("ok"):
                if all(count == 1 for count in self.counts):
                    message = f"{len(POINTS)} 个目标各收到 1 次点击"
                else:
                    message = f"窗口收到 {completed}/{len(POINTS)} 次点击，请看各目标计数"
            else:
                detail = (result or {}).get("reason") or (result or {}).get("error")
                reason = detail or "前台操作停止"
                message = f"已停止。窗口收到 {completed}/{len(POINTS)} 次点击。{reason}"
            self.status.set(message)
            self.canvas.configure(cursor="")
            self.running = False
            if self.verify:
                passed = bool(result and result.get("ok")) and all(count == 1 for count in self.counts)
                print(json.dumps({"passed": passed, "counts": self.counts, "message": message}, ensure_ascii=False))
                self.exit_code = 0 if passed else 1
                self.root.after(200, self.close)
            self.fast.configure(state=tk.NORMAL)
            self.takeover.configure(state=tk.NORMAL)
            self.manual.configure(state=tk.NORMAL)
        self.root.after(50, self.read_result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="validate MCP tool registration without a desktop")
    parser.add_argument("--batch", "--cluster", dest="batch", action="store_true", help="show one complete eight-target batch")
    parser.add_argument("--native-cursor", action="store_true", help="use the normal-app cursor rendering behavior")
    parser.add_argument("--verify", action="store_true", help="run one visible test and report its real click counts")
    args = parser.parse_args()
    if args.check:
        with Bridge() as bridge:
            tools = bridge.request("tools/list")["tools"]
        foreground = next(tool for tool in tools if tool["name"] == "foreground_desktop")
        properties = foreground["inputSchema"]["properties"]
        assert "click_batch" in properties["action"]["enum"]
        assert {"points", "screenshot_id", "interval_ms"} <= properties.keys()
        print("Foreground demo: MCP registration OK")
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        pass
    root = tk.Tk()
    demo = Demo(root, hide_native_cursor=not args.native_cursor, verify=args.verify)
    if args.batch or args.verify:
        root.after_idle(lambda: demo.arm(140 if args.batch else 0))
    root.mainloop()
    if demo.exit_code:
        raise SystemExit(demo.exit_code)


if __name__ == "__main__":
    main()
