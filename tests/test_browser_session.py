import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skill" / "auto-computer" / "scripts"))
import browser_session as session


class BrowserSessionProfileTests(unittest.TestCase):
    def _data(self, item):
        return {"browsers": [item]}

    def test_default_named_session_is_scoped_to_encoded_profile(self):
        name = session._default_session("chrome", "Default")
        item = {"name": name, "browserType": "chrome", "status": "open", "attached": True, "compatible": True}
        self.assertIs(item, session._find_session(self._data(item), name, "chrome", "Default"))

    def test_custom_session_without_profile_metadata_is_not_reused(self):
        item = {"name": "my-session", "browserType": "chrome", "status": "open", "attached": True, "compatible": True}
        found = session._find_session(self._data(item), "my-session", "chrome", "Default")
        self.assertTrue(found["conflict"])
        self.assertEqual("profile_mismatch_or_unverified", found["conflict_reason"])

    def test_wrong_browser_or_explicit_profile_is_not_reused(self):
        name = session._default_session("chrome", "Default")
        wrong_browser = {"name": name, "browserType": "msedge", "status": "open"}
        wrong_profile = {"name": name, "browserType": "chrome", "status": "open", "profileDirName": "Profile 2"}
        self.assertEqual("browser_mismatch", session._find_session(self._data(wrong_browser), name, "chrome", "Default")["conflict_reason"])
        self.assertEqual("profile_mismatch_or_unverified", session._find_session(self._data(wrong_profile), name, "chrome", "Default")["conflict_reason"])

    def test_profile_metadata_accepts_exact_custom_session_and_path(self):
        item = {"name": "custom", "browserType": "msedge", "status": "open", "profile": r"C:\Users\a\User Data\Profile 2"}
        self.assertIs(item, session._find_session(self._data(item), "custom", "edge", "Profile 2"))

    def test_open_browser_sessions_surfaces_custom_authorized_sessions(self):
        data = {
            "browsers": [
                {"name": "auto-computer-edge-qa-v4", "browserType": "msedge", "status": "open", "attached": True, "compatible": True},
                {"name": "chrome-tab", "browserType": "chrome", "status": "open", "attached": True, "compatible": True},
                {"name": "closed-edge", "browserType": "msedge", "status": "closed", "attached": False, "compatible": False},
            ]
        }
        edge_sessions = session._open_browser_sessions(data, "edge")
        self.assertEqual(1, len(edge_sessions))
        self.assertEqual("auto-computer-edge-qa-v4", edge_sessions[0]["name"])
        self.assertTrue(edge_sessions[0]["attached"])

    def test_sideloaded_extension_detected_from_secure_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_dir = root / "Default"
            ext_dir = root / "sideloaded-ext"
            ext_dir.mkdir(parents=True)
            profile_dir.mkdir(parents=True)
            (ext_dir / "manifest.json").write_text(
                json.dumps({"name": "Playwright Extension", "version": "0.6.0"}), encoding="utf-8"
            )
            (profile_dir / "Secure Preferences").write_text(
                json.dumps({"extensions": {"settings": {session.EXTENSION_ID: {"path": str(ext_dir), "disable_reasons": []}}}}),
                encoding="utf-8",
            )
            with mock.patch.object(session, "_profile_root", return_value=profile_dir):
                self.assertEqual("0.6.0", session._extension_version("edge", "Default"))

    def test_status_supports_both_edge_and_older_chrome_versions(self):
        for browser, ver in (("edge", (157, 0, 4341, 42)), ("chrome", (150, 0, 0, 1))):
            with (
                mock.patch.object(session, "_browser_exe", return_value="dummy.exe"),
                mock.patch.object(session, "_cli_list", return_value={"browsers": []}),
                mock.patch.object(session, "_browser_version", return_value=ver),
                mock.patch.object(session, "_is_running", return_value=True),
                mock.patch.object(session, "_token_source", return_value=("A" * 43, "dpapi_file")),
                mock.patch.object(session, "_extension_version", return_value="0.6.0"),
            ):
                res = session._status(browser, "Default", session._default_session(browser, "Default"))
                self.assertTrue(res["can_reconnect_in_background"], msg=res)
                self.assertEqual([], res["blockers"])
                self.assertFalse(res["supports_native_background_flag"])

    def test_reconnect_retries_one_failed_attach_only_when_session_is_absent(self):
        browser = "edge"
        profile = "Default"
        name = session._default_session(browser, profile)
        status = {"session_reusable": False, "can_reconnect_in_background": True}
        open_data = {"browsers": [{"name": name, "browserType": "msedge", "status": "open", "attached": True, "compatible": True}]}
        with (
            mock.patch.object(session, "_token_source", return_value=("A" * 43, "dpapi_file")),
            mock.patch.object(session, "_browser_exe", return_value="msedge.exe"),
            mock.patch.object(session, "_window_snapshot", return_value=None),
            mock.patch.object(session, "_cli_list", side_effect=[{"browsers": []}, open_data]),
            mock.patch.object(session.subprocess, "run", side_effect=[
                mock.Mock(returncode=1, stderr="temporary attach error", stdout=""),
                mock.Mock(returncode=0, stderr="", stdout=""),
            ]) as run,
        ):
            result = session._reconnect(browser, profile, name, status=status)
        self.assertTrue(result["ok"], result)
        self.assertEqual(2, result["attach_attempts"])
        self.assertEqual(2, run.call_count)

    def test_cli_env_injects_ipv4first(self):
        with mock.patch.dict(os.environ, {"NODE_OPTIONS": "--max-old-space-size=512"}, clear=False):
            env = session._cli_env()
            self.assertIn("--dns-result-order=ipv4first", env["NODE_OPTIONS"])
            self.assertIn("--max-old-space-size=512", env["NODE_OPTIONS"])

    def test_detach_verifies_session_removal_and_is_idempotent(self):
        open_data = {"browsers": [{"name": "auto-computer-chrome-default", "browserType": "chrome", "status": "open", "attached": True, "compatible": True}]}
        empty_data = {"browsers": []}
        with (
            mock.patch.object(session, "_cli_list", side_effect=[open_data, empty_data]),
            mock.patch.object(session.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")),
        ):
            res = session._detach("chrome", "Default", "auto-computer-chrome-default")
            self.assertTrue(res["ok"])
            self.assertEqual(["auto-computer-chrome-default"], res["detached"])
            self.assertEqual([], res["remaining"])

        with mock.patch.object(session, "_cli_list", return_value=empty_data):
            res2 = session._detach("chrome", "Default", "auto-computer-chrome-default")
            self.assertTrue(res2["ok"])
            self.assertTrue(res2["already_detached"])

    def test_detach_does_not_close_unowned_blank_tabs(self):
        open_data = {"browsers": [{"name": "auto-computer-edge-default", "browserType": "msedge", "status": "open", "attached": True, "compatible": True}]}
        empty_data = {"browsers": []}
        run_results = [mock.Mock(returncode=0, stdout="", stderr="")]
        with (
            mock.patch.object(session, "_cli_list", side_effect=[open_data, empty_data]),
            mock.patch.object(session.subprocess, "run", side_effect=run_results) as run_mock,
        ):
            res = session._detach("edge", "Default", "auto-computer-edge-default")
            self.assertTrue(res["ok"], msg=res)
            self.assertEqual(0, res["closed_blank_tabs"])
            self.assertEqual(["auto-computer-edge-default"], res["detached"])
            self.assertEqual(1, run_mock.call_count)

        custom_open = {"browsers": [{"name": "my-custom-edge", "browserType": "msedge", "status": "open", "attached": True, "compatible": True}]}
        with (
            mock.patch.object(session, "_cli_list", side_effect=[custom_open, empty_data]),
            mock.patch.object(session.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as run_mock,
        ):
            res_custom = session._detach("edge", "Default", "my-custom-edge")
            self.assertTrue(res_custom["ok"], msg=res_custom)
            self.assertEqual(0, res_custom["closed_blank_tabs"])
            self.assertEqual(1, run_mock.call_count)

    def test_foreground_result_allows_edge_sleeping_tab_wake_caption_changes(self):
        cases = [
            (
                "全部商品页 - 睡眠 - Microsoft Edge",
                "全部商品页 - Microsoft Edge",
            ),
            (
                "全部商品页 - 睡眠 - 个人 - Microsoft\u200b Edge",
                "全部商品页 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "全部商品页 和另外 3 个页面 - 睡眠 - 个人 - Microsoft\u200b Edge",
                "全部商品页 和另外 3 个页面 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "全部商品页 - 睡眠 和另外 3 个页面 - 个人 - Microsoft\u200b Edge",
                "全部商品页 和另外 3 个页面 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "All Products - Sleeping - Microsoft Edge",
                "All Products - Microsoft Edge",
            ),
            (
                "All Products - Sleeping and 2 more pages - Work - Microsoft Edge",
                "All Products and 2 more pages - Work - Microsoft Edge",
            ),
            (
                "睡眠研究 - 睡眠 - 睡眠 - Microsoft Edge",
                "睡眠研究 - 睡眠 - Microsoft Edge",
            ),
            (
                "Order Dashboard - 个人 - Microsoft\u200b Edge",
                "Order Dashboard 和另外 1 个页面 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "Order Dashboard 和另外 3 个页面 - 个人 - Microsoft\u200b Edge",
                "Order Dashboard 和另外 4 个页面 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "全部商品页 - 睡眠 和另外 3 个页面 - 个人 - Microsoft\u200b Edge",
                "全部商品页 和另外 4 个页面 - 个人 - Microsoft\u200b Edge",
            ),
            (
                "全部商品页 - 睡眠 - Microsoft Edge",
                "全部商品页 和另外 1 个页面 - Microsoft Edge",
            ),
            (
                "全部商品页 - 已丢弃 - Microsoft Edge",
                "全部商品页 和另外 1 个页面 - Microsoft Edge",
            ),
            (
                "All Products - Discarded - Microsoft Edge",
                "All Products and 1 more page - Microsoft Edge",
            ),
            (
                "All Products and 2 more pages - Work - Microsoft Edge",
                "All Products and 3 more pages - Work - Microsoft Edge",
            ),
        ]
        for before_caption, after_caption in cases:
            with self.subTest(before_caption=before_caption, after_caption=after_caption):
                fg, cap = session._foreground_result(
                    {"foreground_hwnd": 100, "target_caption": before_caption},
                    {"foreground_hwnd": 100, "target_caption": after_caption},
                )
                self.assertEqual(("preserved", True), (fg, cap))

    def test_foreground_result_rejects_real_caption_switch_and_foreground_change(self):
        rejected_cases = [
            (
                "全部商品页 - 睡眠 - Microsoft Edge",
                "Playwright Extension - Microsoft Edge",
            ),
            (
                "全部商品页 - Microsoft Edge",
                "登录 - Microsoft Edge",
            ),
            (
                "睡眠 - Microsoft Edge",
                "Microsoft Edge",
            ),
            (
                "Order Dashboard 和另外 3 个页面 - 个人 - Microsoft Edge",
                "Playwright Extension 和另外 4 个页面 - 个人 - Microsoft Edge",
            ),
            (
                "Order Dashboard 和另外 3 个页面 - 个人 - Microsoft Edge",
                "Order Dashboard 和另外 4 个页面 - 工作 - Microsoft Edge",
            ),
        ]
        for before_caption, after_caption in rejected_cases:
            with self.subTest(before_caption=before_caption, after_caption=after_caption):
                fg, cap = session._foreground_result(
                    {"foreground_hwnd": 100, "target_caption": before_caption},
                    {"foreground_hwnd": 100, "target_caption": after_caption},
                )
                self.assertEqual(("preserved", False), (fg, cap))

        fg_changed, cap_ok = session._foreground_result(
            {"foreground_hwnd": 100, "target_caption": "全部商品页 - 睡眠 - Microsoft Edge"},
            {"foreground_hwnd": 200, "target_caption": "全部商品页 - Microsoft Edge"},
        )
        self.assertEqual(("changed", True), (fg_changed, cap_ok))

    def test_foreground_result_allows_other_apps_to_take_focus_but_rejects_browser_focus_theft(self):
        before = {
            "foreground_hwnd": 100,
            "foreground_is_browser": True,
            "target_caption": "Orders - Microsoft Edge",
        }
        app_took_focus = {
            "foreground_hwnd": 200,
            "foreground_is_browser": False,
            "target_caption": "Orders - Microsoft Edge",
        }
        self.assertEqual(("preserved", None), session._foreground_result(before, app_took_focus))

        browser_took_focus = {
            "foreground_hwnd": 200,
            "foreground_is_browser": True,
            "target_caption": "Orders - Microsoft Edge",
        }
        self.assertEqual(("changed", None), session._foreground_result(
            {"foreground_hwnd": 100, "foreground_is_browser": False, "target_caption": None},
            browser_took_focus,
        ))

        minimized_caption_changed = {
            "foreground_hwnd": 200,
            "foreground_is_browser": False,
            "target_caption": "A changed tab caption - Microsoft Edge",
        }
        self.assertEqual(("preserved", None), session._foreground_result(before, minimized_caption_changed))

    def test_strict_reconnect_accepts_app_focus_change_and_rejects_browser_focus_theft(self):
        browser = "edge"
        profile = "Default"
        name = session._default_session(browser, profile)
        status = {"session_reusable": False, "can_reconnect_in_background": True}
        open_data = {"browsers": [{
            "name": name, "browserType": "msedge", "status": "open",
            "attached": True, "compatible": True,
        }]}

        def reconnect(before, after):
            with (
                mock.patch.object(session, "_token_source", return_value=("A" * 43, "dpapi_file")),
                mock.patch.object(session, "_browser_exe", return_value="msedge.exe"),
                mock.patch.object(session, "_window_snapshot", side_effect=[before, after]),
                mock.patch.object(session, "_cli_list", return_value=open_data),
                mock.patch.object(session.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="", stdout="")),
            ):
                return session._reconnect(browser, profile, name, strict_foreground=True, status=status)

        browser_before = {"foreground_hwnd": 100, "foreground_is_browser": True, "target_caption": "Orders - Microsoft Edge"}
        app_after = {"foreground_hwnd": 200, "foreground_is_browser": False, "target_caption": "Orders - Microsoft Edge"}
        self.assertTrue(reconnect(browser_before, app_after)["ok"])

        app_before = {"foreground_hwnd": 200, "foreground_is_browser": False, "target_caption": None}
        browser_after = {"foreground_hwnd": 100, "foreground_is_browser": True, "target_caption": "Orders - Microsoft Edge"}
        result = reconnect(app_before, browser_after)
        self.assertFalse(result["ok"])
        self.assertIn("Foreground window changed", result["error"])

    @unittest.skipUnless(os.name == "nt", "cross-process profile mutex uses Windows named mutexes")
    def test_independent_helpers_serialize_profile_and_stale_cleanup_skips(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ready_a, release_a, ready_b, entered_b = (root / name for name in ("ready-a", "release-a", "ready-b", "entered-b"))
            env = {**os.environ, "AUTO_COMPUTER_HOME": temp}
            scripts_dir = str(Path(session.__file__).parent)
            prefix = f"import sys; sys.path.insert(0, {scripts_dir!r}); import browser_session as s; from pathlib import Path; import time;"
            hold_a = prefix + f"\nwith s._session_scope_lock('edge','Profile 2',5000) as ok:\n assert ok; Path({str(ready_a)!r}).write_text('ready')\n while not Path({str(release_a)!r}).exists(): time.sleep(.01)"
            wait_b = prefix + f"\nPath({str(ready_b)!r}).write_text('waiting')\nwith s._session_scope_lock('edge','Profile 2',250) as ok:\n assert not ok; Path({str(root / 'blocked-b')!r}).write_text('blocked')\nwith s._session_scope_lock('edge','Profile 2',5000) as ok:\n assert ok; Path({str(entered_b)!r}).write_text('entered')"
            proc_a = subprocess.Popen([sys.executable, "-c", hold_a], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            proc_b = None
            try:
                deadline = time.monotonic() + 5
                while not ready_a.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(ready_a.exists(), "first helper did not acquire profile lock")
                proc_b = subprocess.Popen([sys.executable, "-c", wait_b], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                deadline = time.monotonic() + 5
                while not ready_b.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                blocked_b = root / "blocked-b"
                deadline = time.monotonic() + 5
                while not blocked_b.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertTrue(blocked_b.exists(), "second helper did not block on the profile mutex")
                self.assertFalse(entered_b.exists(), "second helper entered while first still owned the profile")
                release_a.write_text("release")
                self.assertEqual(0, proc_a.wait(timeout=5), proc_a.stderr.read())
                self.assertEqual(0, proc_b.wait(timeout=5), proc_b.stderr.read())
                self.assertTrue(entered_b.exists())
            finally:
                release_a.touch(exist_ok=True)
                if proc_a.poll() is None:
                    proc_a.kill()
                    proc_a.wait(timeout=5)
                if proc_b is not None and proc_b.poll() is None:
                    proc_b.kill()
                    proc_b.wait(timeout=5)

        with (
            mock.patch.object(session, "_owner_record", return_value={"request_id": "new-owner", "session": "auto-computer-edge-default", "detachable": True}),
            mock.patch.object(session, "_cli_list") as list_sessions,
        ):
            result = session._detach("edge", "Default", "auto-computer-edge-default", owner_request_id="late-owner")
        self.assertEqual("session_owner_changed", result["skip_reason"])
        list_sessions.assert_not_called()


if __name__ == "__main__":
    unittest.main()
