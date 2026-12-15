from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "skill" / "auto-computer" / "scripts" / "quiet_bridge.py"
PYTHON = Path(sys.executable).resolve()
ORIGIN = "chrome-extension://pdjbdjehcepiafkdohhclcfdhpcohmlp/"


def _encode_frame(value: dict) -> bytes:
    payload = json.dumps(value, separators=(",", ":")).encode("utf-8")
    return struct.pack("<I", len(payload)) + payload


def _read_exact(stream, size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        chunk = stream.read(size - len(result))
        if not chunk:
            raise EOFError(f"pipe closed after {len(result)} of {size} bytes")
        result.extend(chunk)
    return bytes(result)


def _read_frame(stream) -> dict:
    length = struct.unpack("<I", _read_exact(stream, 4))[0]
    if not 0 < length <= 960 * 1024:
        raise ValueError(f"invalid native host frame length {length}")
    return json.loads(_read_exact(stream, length))


class QuietNativeHostIntegrationTests(unittest.TestCase):
    def test_prepare_pair_pipe_task_response_and_no_replay(self):
        if os.name != "nt":
            self.skipTest("Windows native messaging and DPAPI are required")

        with tempfile.TemporaryDirectory(prefix="quiet-host-test-") as temp:
            home = Path(temp) / "home"
            home.mkdir()
            (home / "runtime.json").write_text(json.dumps({
                "skill": str(REPO / "skill" / "auto-computer"),
                "python": str(PYTHON),
            }), encoding="utf-8")
            env = {**os.environ, "AUTO_COMPUTER_HOME": str(home)}
            prepare = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                 str(REPO / "enable-quiet-browser.ps1"), "-PrepareOnly", "-Browser", "edge"],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.assertEqual(prepare.returncode, 0, msg=f"prepare failed\n{prepare.stdout}\n{prepare.stderr}")

            root = home / "runtime" / "quiet-browser" / "edge"
            native_cmd = root / "native.cmd"
            self.assertTrue(native_cmd.is_file())
            self.assertTrue((root / "launch.ps1").is_file())
            self.assertEqual(str(REPO / "skill" / "auto-computer"), json.loads((home / "runtime.json").read_text())['skill'])
            # Test-only consent signal. prepare itself remains unregistered and unpaired.
            self.assertFalse((root / "pending.json").exists())
            (root / "pending.json").write_text(json.dumps({
                "profile": "Default", "until": time.time() + 600,
            }), encoding="utf-8")

            proc = subprocess.Popen(
                ["cmd.exe", "/d", "/c", str(native_cmd), ORIGIN],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            previous_home = os.environ.get("AUTO_COMPUTER_HOME")
            os.environ["AUTO_COMPUTER_HOME"] = str(home)
            reader: queue.Queue[tuple[bool, object]] = queue.Queue()

            def read_messages():
                try:
                    while True:
                        reader.put((True, _read_frame(proc.stdout)))
                except BaseException as exc:
                    reader.put((False, exc))

            threading.Thread(target=read_messages, daemon=True).start()
            task_thread: threading.Thread | None = None
            task_result: queue.Queue[object] = queue.Queue(maxsize=1)
            try:
                self.assertIsNotNone(proc.stdin)
                proc.stdin.write(_encode_frame({
                    "protocol": 1, "browser": "edge", "pair": True,
                    "install": "a1" * 16,
                }))
                proc.stdin.flush()
                ok, ready = reader.get(timeout=15)
                self.assertTrue(ok, msg=f"native host closed before ready: {ready}")
                self.assertEqual(ready, {"ready": True, "protocol": 1})

                binding = home / "secrets" / "quiet-edge.dpapi"
                self.assertTrue(binding.is_file(), "pairing must create the DPAPI-protected binding")
                self.assertFalse((root / "pending.json").exists(), "pairing must consume the one-time test consent")

                sys.path.insert(0, str(SCRIPT.parent))
                import quiet_bridge
                self.assertEqual(Path(quiet_bridge.__file__).resolve(), SCRIPT.resolve())
                protected_record = quiet_bridge._load("edge")
                self.assertEqual(protected_record["profile"], "Default")
                self.assertEqual(protected_record["install"], "a1" * 16)
                self.assertEqual(quiet_bridge._binding("edge").resolve(), binding.resolve())
                args = {
                    "browser": "edge", "profile": "Default", "url": "https://example.test/authorized",
                    "action": "click", "_private_test_value": "must-not-cross-the-bridge",
                }
                task_thread = threading.Thread(
                    target=lambda: task_result.put(quiet_bridge.try_task(args, time.monotonic() + 12)),
                    daemon=True,
                )
                task_thread.start()
                try:
                    ok, message = reader.get(timeout=8)
                except queue.Empty:
                    dispatch_error = task_result.get_nowait() if not task_result.empty() else "task still waiting"
                    self.fail(f"native task was not dispatched. try_task state: {dispatch_error}; host poll={proc.poll()}")
                self.assertTrue(ok, msg=f"native host closed before task dispatch: {message}")
                self.assertEqual(message["profile"], "Default")
                self.assertEqual(message["task"]["url"], args["url"])
                self.assertNotIn("_private_test_value", message["task"])
                self.assertEqual(set(message["task"]), {"browser", "profile", "url", "action"})
                proc.stdin.write(_encode_frame({
                    "id": message["id"],
                    "result": {"ok": True, "verified_url": args["url"], "target_tab_verified": True},
                }))
                proc.stdin.flush()
                result = task_result.get(timeout=15)
                task_thread.join(timeout=2)
                self.assertFalse(task_thread.is_alive())
                self.assertEqual(result["transport"], "native")
                self.assertTrue(result["profile_verified"])
                self.assertEqual(result["verified_url"], args["url"])

                import browser_task
                windows = {"browser_windows":[{"hwnd":12,"is_minimized":True}]}
                with mock.patch.object(browser_task.sessions, "_window_snapshot", return_value=windows), \
                     mock.patch.object(browser_task, "_run_task_locked", side_effect=AssertionError("unexpected fallback")):
                    for outcome in (True, False):
                        request = {"browser":"edge", "url":args["url"], "open_site":True, "total_timeout_ms":6000,
                                   "actions":[{"op":"read","selector":"#item"}]}
                        task_thread = threading.Thread(target=lambda: task_result.put(browser_task.run_task(request)),daemon=True)
                        task_thread.start()
                        ok, message = reader.get(timeout=4)
                        self.assertTrue(ok)
                        self.assertEqual(message["task"]["actions"][0]["op"],"read")
                        reply = ({"ok":True, "verified_url":args["url"],"target_tab_verified":True} if outcome
                                 else {"ok":False,"action_started":False,"reason":"site_not_granted"})
                        proc.stdin.write(_encode_frame({"id":message["id"],"result":reply}))
                        proc.stdin.flush()
                        response = task_result.get(timeout=5)
                        task_thread.join(timeout=1)
                        self.assertEqual(response["ok"],outcome)
                        self.assertEqual(response["transport"],"native")
                        self.assertEqual(response["background_window_status"],"preserved")

                with quiet_bridge._connect(*quiet_bridge._pipe(protected_record)) as conn:
                    conn.send_bytes(quiet_bridge._encode({"id":"cancel-test", "profile":"Default",
                        "until":time.time()+10, "task":args}))
                    ok, dispatched = reader.get(timeout=4)
                    self.assertTrue(ok)
                    self.assertEqual(dispatched["id"], "cancel-test")
                ok, cancel = reader.get(timeout=4)
                self.assertTrue(ok)
                self.assertEqual(cancel, {"cancel":"cancel-test"})

                proc.stdin.close()
                proc.stdin = None
                proc.wait(timeout=10)
                retry = quiet_bridge.try_task(args, time.monotonic() + 2)
                self.assertFalse(retry["action_started"])
                self.assertEqual(retry["reason"], "quiet_bridge_unavailable")
            finally:
                if task_thread is not None and task_thread.is_alive():
                    task_thread.join(timeout=1)
                if proc.poll() is None:
                    if proc.stdin is not None:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                if previous_home is None:
                    os.environ.pop("AUTO_COMPUTER_HOME", None)
                else:
                    os.environ["AUTO_COMPUTER_HOME"] = previous_home


if __name__ == "__main__":
    unittest.main()
