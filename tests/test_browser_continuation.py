"""Isolated continuation lease regression tests. No real browser or CLI is started."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "auto-computer" / "scripts"))
import browser_continuation
import browser_task
import browser_session


class BrowserContinuationTests(unittest.TestCase):
    url = "https://shop.example/orders"
    profile = "Default"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ac-cont-")
        root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {
            "AUTO_COMPUTER_HOME": str(root / "home"),
            "AUTO_COMPUTER_ADAPTERS_DIR": str(root / "adapters"),
            "LOCALAPPDATA": str(root / "local"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)
        @contextmanager
        def unlocked(*_args, **_kwargs):
            yield True
        self.patches = [
            mock.patch.object(browser_task, "_cli_version", return_value=(0, 1, 25)),
            mock.patch.object(browser_session, "_session_scope_lock", side_effect=unlocked),
            mock.patch.object(browser_session, "_status", return_value={"session_reusable": True, "supports_native_background_flag": True}),
            mock.patch.object(browser_session, "_reconnect", return_value={"ok": True, "session_verified": True}),
            mock.patch.object(browser_session, "_cli_list", return_value={"sessions": []}),
            mock.patch.object(browser_session, "_find_session", side_effect=lambda _data, name, _browser, _profile=None: {"name": name, "attached": True, "compatible": True}),
            mock.patch.object(browser_session, "_window_snapshot", return_value=self._minimized()),
            mock.patch.object(browser_session, "_browser_exe", return_value="chrome.exe"),
            mock.patch.object(browser_session, "_detach", return_value={"ok": True, "detached": []}),
            mock.patch.object(browser_continuation.subprocess, "Popen"),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.command_patcher = mock.patch.object(browser_task, "_command", side_effect=self._success)
        self.command_mock = self.command_patcher.start()
        self.addCleanup(self.command_patcher.stop)

    @staticmethod
    def _minimized():
        return {"browser_windows": [{"hwnd": 812, "is_minimized": True}], "foreground_hwnd": 0}

    @staticmethod
    def _success(_session, *_args, **_kwargs):
        return json.dumps({"ok": True, "available": True, "verified_url": "https://shop.example/orders",
                           "target_tab_verified": True, "active_tab_verified": True,
                           "page_changed": False, "steps": [{"op": "read", "text": "ready"}]})

    def _run(self, **overrides):
        args = {"browser": "chrome", "profile": self.profile, "url": self.url,
                "actions": [{"op": "read", "selector": "#status"}], "read_summary": False}
        args.update(overrides)
        return browser_task.run_task(args)

    def _owner(self, profile=None, browser="chrome"):
        return browser_session._owner_record(browser, profile or self.profile)

    def test_same_page_resumes_and_rotates_single_use_ticket(self):
        first = self._run(keep_session=True)
        self.assertTrue(first["continuation"], first)
        owner = self._owner()
        chain = owner["lease"]["chain"]
        self.assertEqual(first["continuation"], owner["lease"]["ticket"])
        second = self._run(keep_session=True, continuation=first["continuation"])
        self.assertTrue(second["ok"], second)
        self.assertNotEqual(first["continuation"], second["continuation"])
        self.assertEqual(chain, self._owner()["lease"]["chain"])
        code = self.command_mock.call_args.args[3]
        self.assertIn('"resumePage":true', code)
        self.assertIn(chain, code)
        old = self._run(continuation=first["continuation"])
        self.assertEqual("continuation_expired", old["reason"])
        self.assertEqual(2, self.command_mock.call_count)

    def test_rejects_missing_old_wrong_url_and_other_profile_tickets(self):
        first = self._run(keep_session=True)
        ticket = first["continuation"]
        self.assertEqual("profile_session_busy", self._run()["reason"])
        self.assertEqual("continuation_target_mismatch", self._run(continuation=ticket, url="https://shop.example/other")["reason"])
        self.assertEqual("continuation_expired", self._run(continuation=ticket, profile="Profile 2")["reason"])
        self.assertEqual(1, self.command_mock.call_count)

    def test_corrupt_lease_cannot_trigger_a_detach_or_a_write(self):
        browser_session._write_owner("chrome", self.profile, "prior-owner", "test",
                                     detachable=True, lease={"until": "bad"})
        result = self._run(actions=[{"op": "click", "selector": "#submit"}])
        self.assertEqual("continuation_invalid", result["reason"])
        self.command_mock.assert_not_called()
        browser_session._detach.assert_not_called()

    def test_idle_watch_rechecks_ownership_before_retry(self):
        self._run(keep_session=True)
        record = self._owner()
        record["lease"]["until"] = 0
        with (
            mock.patch.object(browser_continuation.time, "sleep"),
            mock.patch.object(browser_session, "_owner_record", side_effect=[record, None]),
        ):
            browser_session._detach.side_effect = subprocess.TimeoutExpired("node", 1)
            browser_continuation._watch("chrome", self.profile, record["lease"]["chain"])
        browser_session._detach.assert_called_once()

    def test_failed_watch_spawn_releases_without_a_ticket(self):
        browser_continuation.subprocess.Popen.side_effect = OSError("no process")
        result = self._run(keep_session=True)
        self.assertTrue(result["detached"])
        self.assertTrue(result["continuation_unavailable"])
        self.assertIsNone(self._owner())

    def test_expiry_cleans_only_matching_owner_and_reports_pending_cleanup(self):
        first = self._run(keep_session=True)
        record = self._owner()
        record["lease"]["until"] = browser_continuation.time.time() - 1
        browser_session._write_owner("chrome", self.profile, record["request_id"], record["session"], detachable=True, lease=record["lease"])
        expired = self._run(continuation=first["continuation"])
        self.assertEqual("continuation_expired", expired["reason"])
        self.assertIsNone(self._owner())

        second = self._run(keep_session=True)
        record = self._owner()
        record["lease"]["until"] = browser_continuation.time.time() - 1
        browser_session._write_owner("chrome", self.profile, "foreign-owner", record["session"], detachable=True, lease=record["lease"])
        browser_session._detach.return_value = {"ok": True, "skipped": True, "skip_reason": "session_owner_changed"}
        pending = self._run(continuation=second["continuation"])
        self.assertEqual("session_cleanup_pending", pending["reason"])
        self.assertEqual("foreign-owner", self._owner()["request_id"])

    def test_window_restoration_blocks_actions_and_does_not_retain(self):
        first = self._run(browser="edge", keep_session=True)
        before_calls = self.command_mock.call_count
        browser_session._window_snapshot.side_effect = [self._minimized(), {"browser_windows": [{"hwnd": 812, "is_minimized": False}], "foreground_hwnd": 812}]
        result = self._run(browser="edge", keep_session=True, continuation=first["continuation"], actions=[{"op": "click", "selector": "#submit"}])
        self.assertEqual("background_window_state_changed_before_actions", result.get("reason"), result)
        self.assertEqual(before_calls, self.command_mock.call_count)
        self.assertNotIn("continuation", result)

    def test_missing_page_ended_page_and_cancellation_do_not_issue_ticket(self):
        for output, expected in (
            ({"ok": False, "reason": "target_tab_unavailable", "steps": []}, "target_tab_unavailable"),
            ({"ok": True, "target_tab_verified": True, "active_tab_verified": True, "page_changed": True, "steps": []}, None),
        ):
            self.command_patcher.stop()
            with mock.patch.object(browser_task, "_command", return_value=json.dumps(output)):
                result = self._run(keep_session=True)
            if expected:
                self.assertEqual(expected, result["reason"])
            self.assertNotIn("continuation", result)
        with mock.patch.object(browser_task, "_command", side_effect=subprocess.TimeoutExpired("node", 1)):
            cancelled = self._run(keep_session=True)
        self.assertEqual("task_result_unknown", cancelled["reason"])
        self.assertNotIn("continuation", cancelled)

    def test_inspect_view_stores_only_digests_and_truncated_view_is_not_reused(self):
        inspect_action = {"op": "inspect", "selector": "main", "limit": 20}
        base_items = [{"role": "button", "name": f"Row {i} " + "x" * 300} for i in range(20)]
        base_items[0]["value"] = "PRIVATE"
        payload = {"ok": True, "target_tab_verified": True, "active_tab_verified": True, "page_changed": False,
                   "steps": [{"op": "inspect", "items": base_items, "truncated": False}]}
        with mock.patch.object(browser_task, "_command", return_value=json.dumps(payload)):
            first = self._run(keep_session=True, actions=[inspect_action])
        lease = self._owner()["lease"]
        self.assertNotIn("PRIVATE", json.dumps(lease))
        self.assertEqual(64, len(lease["view"]["rows"][0]))
        self.assertEqual(lease["view"]["id"], first["steps"][-1]["view_id"])

        changed_items = [dict(row) for row in base_items]
        changed_items[0] = {"role": "button", "name": "Changed " + "y" * 300}
        changed = {**payload, "steps": [{"op": "inspect", "items": changed_items, "truncated": False}]}
        with mock.patch.object(browser_task, "_command", return_value=json.dumps(changed)):
            delta = self._run(keep_session=True, continuation=first["continuation"], delta_base=lease["view"]["id"], actions=[inspect_action])
        self.assertIn("delta_base", delta["steps"][-1])
        self.assertNotIn("items", delta["steps"][-1])

        truncated = {**payload, "steps": [{"op": "inspect", "items": [{"name": "partial"}], "truncated": True}]}
        with mock.patch.object(browser_task, "_command", return_value=json.dumps(truncated)):
            partial = self._run(keep_session=True, continuation=delta["continuation"], actions=[inspect_action])
        self.assertNotIn("view_id", partial["steps"][-1])
        self.assertIsNone(self._owner()["lease"]["view"])


if __name__ == "__main__":
    unittest.main()
