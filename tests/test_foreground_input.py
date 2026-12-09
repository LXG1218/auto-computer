from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import tempfile
import sys
import threading
import unittest
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import desktop_mcp
import foreground_input


class _Monitor:
    def __init__(self):
        self.taken_over = threading.Event()
        self.external_left_down = False
        self.last_human_event = None
        self.cancel_file = None

    def check(self):
        if self.cancel_file is not None and self.cancel_file.is_file():
            raise foreground_input.InputCancelled("Escape aborted foreground input")
        if self.taken_over.is_set():
            raise foreground_input.InputCancelled("human input took over")


class ForegroundCoordinateInputTests(unittest.TestCase):
    def setUp(self):
        self.bounds = [0, 0, 140, 100]
        self.before = {"pid": 11, "bounds": list(self.bounds), "foregroundHwnd": 99, "visible": True, "minimized": False}
        self.image = Image.new("RGB", (140, 100), (100, 100, 100))
        self.monitor = _Monitor()
        self.clicks = []

        @contextmanager
        def input_lease():
            yield self.monitor

        @contextmanager
        def guard(_enabled, pointer_state=None):
            yield None

        def click(x, y, monitor, button="left"):
            monitor.check()
            self.clicks.append((x, y, button))

        self.stack = mock.patch.multiple(
            desktop_mcp,
            _foreground_guard=guard,
            _capture_target_image=mock.DEFAULT,
            _check_point_not_covered=mock.DEFAULT,
            _window_state=mock.DEFAULT,
        )
        self.stack.start()
        self.addCleanup(self.stack.stop)
        desktop_mcp._capture_target_image.return_value = self.image.copy()
        desktop_mcp._check_point_not_covered.return_value = None
        desktop_mcp._window_state.return_value = dict(self.before)
        self.lease_patch = mock.patch.object(desktop_mcp.foreground_input, "input_lease", input_lease)
        self.click_patch = mock.patch.object(desktop_mcp.foreground_input, "click", click)
        self.lease_patch.start()
        self.click_patch.start()
        self.addCleanup(self.lease_patch.stop)
        self.addCleanup(self.click_patch.stop)

    def observation(self):
        return (self.image.copy(), tuple(self.bounds), 11, 99, 9999999999.0)

    def run_batch(self, points, interval_ms=0):
        return desktop_mcp._foreground_coordinate_input(
            99, 11, dict(self.before), points, "click_batch", {},
            observation=self.observation(), interval_ms=interval_ms,
        )

    def test_batch_sends_points_sequentially(self):
        result = self.run_batch([(20, 20), (70, 20), (120, 20)])
        self.assertTrue(result["ok"], result)
        self.assertEqual([(20, 20, "left"), (70, 20, "left"), (120, 20, "left")], self.clicks)
        self.assertEqual([[20, 20], [70, 20], [120, 20]], result["clicked"])

    def test_click_events_record_only_committed_clicks_at_each_point(self):
        published = []
        real_write = desktop_mcp._write_pointer_state

        def capture(path, state):
            published.append(dict(state))
            real_write(path, state)

        with mock.patch.object(desktop_mcp, "_write_pointer_state", side_effect=capture):
            result = self.run_batch([(20, 20), (70, 20), (120, 20)])
        self.assertTrue(result["ok"], result)
        # Each snapshot contains history, so verify the final bounded event list.
        events = published[-1]["click_events"]
        self.assertEqual([(20, 20), (70, 20), (120, 20)], [(event[1], event[2]) for event in events])
        self.assertEqual(sorted(event[0] for event in events), [event[0] for event in events])
        self.assertTrue(all(isinstance(event[3], float) for event in events))

    def test_full_supported_batch_history_is_preserved_for_post_run_render(self):
        published = []
        real_write = desktop_mcp._write_pointer_state

        def capture(path, state):
            published.append(dict(state))
            real_write(path, state)

        with mock.patch.object(desktop_mcp, "_write_pointer_state", side_effect=capture):
            result = self.run_batch([(20, 20)] * 35)
        self.assertTrue(result["ok"], result)
        events = published[-1]["click_events"]
        self.assertEqual(35, len(events))
        self.assertEqual(35, len({event[0] for event in events}))
        self.assertEqual([(20, 20)] * 35, [(event[1], event[2]) for event in events])

    def test_escape_during_inter_click_gap_returns_partial_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            abort_file = Path(directory) / "abort"

            @contextmanager
            def guard(_enabled, pointer_state=None):
                yield abort_file

            def escape_after_first_click(x, y, monitor, button="left"):
                monitor.check()
                self.clicks.append((x, y, button))
                abort_file.touch()

            with mock.patch.object(desktop_mcp, "_foreground_guard", guard), \
                 mock.patch.object(desktop_mcp.foreground_input, "click", escape_after_first_click):
                result = self.run_batch([(20, 20), (70, 20)], interval_ms=100)
        self.assertFalse(result["ok"])
        self.assertEqual([[20, 20]], result["clicked"])
        self.assertEqual(1, result["failedIndex"])
        self.assertEqual("Escape aborted foreground input", result["reason"])

    def test_failed_click_does_not_publish_an_uncommitted_event(self):
        published = []
        real_write = desktop_mcp._write_pointer_state

        def capture(path, state):
            published.append(dict(state))
            real_write(path, state)

        def click(x, y, monitor, button="left"):
            monitor.check()
            if (x, y) == (70, 20):
                raise OSError("injected click failed")
            self.clicks.append((x, y, button))

        with mock.patch.object(desktop_mcp, "_write_pointer_state", side_effect=capture), \
             mock.patch.object(desktop_mcp.foreground_input, "click", side_effect=click):
            result = self.run_batch([(20, 20), (70, 20), (120, 20)])
        self.assertFalse(result["ok"])
        self.assertEqual([[20, 20]], result["clicked"])
        self.assertEqual([(20, 20)], [(event[1], event[2]) for event in published[-1]["click_events"]])

    def test_human_takeover_stops_remaining_batch_and_returns_partial_progress(self):
        def takeover(x, y, monitor, button="left"):
            monitor.check()
            self.clicks.append((x, y, button))
            if len(self.clicks) == 1:
                monitor.taken_over.set()
                monitor.last_human_event = ("click", 130, 90)

        with mock.patch.object(desktop_mcp.foreground_input, "click", takeover):
            result = self.run_batch([(20, 20), (70, 20), (120, 20)])
        self.assertFalse(result["ok"])
        self.assertEqual([[20, 20]], result["clicked"])
        self.assertEqual("human input took over", result["reason"])

    def test_takeover_reason_includes_compact_last_event_diagnostic(self):
        monitor = foreground_input.InputMonitor()
        monitor.taken_over.set()
        monitor.last_event_summary = "mouse msg=0x0201 injected=0 tag_match=0"
        with self.assertRaisesRegex(
            foreground_input.InputCancelled,
            r"human input took over \(last event: mouse msg=0x0201 injected=0 tag_match=0\)",
        ):
            monitor.check()

    def test_own_input_requires_injected_flag_and_uses_low_32_bit_tag(self):
        self.assertGreater(foreground_input.OWN_TAG, 0)
        self.assertLessEqual(foreground_input.OWN_TAG, 0xFFFFFFFF)
        self.assertTrue(foreground_input._is_own_injected_input(
            foreground_input.LLMHF_INJECTED, foreground_input.OWN_TAG | (0x1234 << 32), foreground_input.LLMHF_INJECTED
        ))
        self.assertFalse(foreground_input._is_own_injected_input(
            0, foreground_input.OWN_TAG, foreground_input.LLMHF_INJECTED
        ))
        self.assertFalse(foreground_input._is_own_injected_input(
            foreground_input.LLMHF_INJECTED, foreground_input.OWN_TAG ^ 1, foreground_input.LLMHF_INJECTED
        ))

    def test_changed_target_patch_stops_before_click(self):
        changed = self.image.copy()
        changed.paste((255, 0, 0), (40, 0, 80, 40))
        desktop_mcp._capture_target_image.return_value = changed
        result = self.run_batch([(60, 20)])
        self.assertFalse(result["ok"])
        self.assertIn("visuals changed", result["reason"])
        self.assertEqual([], self.clicks)

    def test_drag_takeover_does_not_move_cursor_or_release_user_held_left_button(self):
        monitor = _Monitor()
        sent = []

        def send(events):
            sent.append(events)

        def human_input(_duration):
            monitor.external_left_down = True
            monitor.taken_over.set()

        with mock.patch.object(foreground_input, "_send", send), mock.patch.object(foreground_input.time, "sleep", human_input):
            with self.assertRaises(foreground_input.InputCancelled):
                foreground_input.drag(10, 10, 90, 90, monitor, duration_ms=100)
        self.assertEqual(2, len(sent))  # press, then one drag move; no synthetic release over a human hold
        self.assertEqual([(0x0001, 10, 10, 0), (0x0002, 10, 10, 0)], sent[0])

    def test_drag_takeover_releases_our_button_without_moving_cursor(self):
        monitor = _Monitor()
        sent = []

        def human_input(_duration):
            monitor.taken_over.set()

        with mock.patch.object(foreground_input, "_send", side_effect=lambda events: sent.append(events)), mock.patch.object(foreground_input.time, "sleep", human_input):
            with self.assertRaises(foreground_input.InputCancelled):
                foreground_input.drag(10, 10, 90, 90, monitor, duration_ms=100)
        self.assertEqual((0x0004, 0, 0, 0), sent[-1][0])

    def test_renderer_state_write_failure_does_not_raise(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "pointer.json"
            with mock.patch.object(desktop_mcp.os, "replace", side_effect=OSError("renderer unavailable")):
                desktop_mcp._write_pointer_state(path, {"finished": True})

    def test_batch_requires_matching_fresh_screenshot_and_consumes_it_once(self):
        image = self.image.copy()
        screenshot_id = "one-shot-test"
        desktop_mcp._FOREGROUND_OBSERVATIONS[screenshot_id] = (image, tuple(self.bounds), 11, 99, 9999999999.0)
        args = {
            "hwnd": 99, "action": "click_batch", "foreground": True,
            "expected_pid": 11, "expected_bounds": list(self.bounds),
            "expected_foreground": 99, "points": [[20, 20]], "screenshot_id": screenshot_id,
        }
        with mock.patch.object(desktop_mcp, "_foreground_coordinate_input", return_value={"ok": True}) as run:
            result = desktop_mcp._foreground_desktop(args)
        self.assertTrue(result["ok"])
        self.assertEqual(1, run.call_count)
        with self.assertRaisesRegex(desktop_mcp.BridgeError, "recent screenshotId"):
            desktop_mcp._foreground_desktop(args)

    def test_batch_rejects_stale_geometry_and_out_of_bounds_targets(self):
        desktop_mcp._FOREGROUND_OBSERVATIONS["geometry-test"] = (self.image.copy(), (1, 0, 141, 100), 11, 99, 9999999999.0)
        args = {
            "hwnd": 99, "action": "click_batch", "foreground": True,
            "expected_pid": 11, "expected_bounds": list(self.bounds),
            "expected_foreground": 99, "points": [[20, 20]], "screenshot_id": "geometry-test",
        }
        with self.assertRaisesRegex(desktop_mcp.BridgeError, "different HWND, PID, or geometry"):
            desktop_mcp._foreground_desktop(args)
        args["screenshot_id"] = "geometry-test"
        args["points"] = [[140, 20]]
        with self.assertRaisesRegex(desktop_mcp.BridgeError, "outside target bounds"):
            desktop_mcp._foreground_desktop(args)
        desktop_mcp._FOREGROUND_OBSERVATIONS.pop("geometry-test", None)

    def test_virtual_screen_normalization_uses_origins_and_pixel_centers(self):
        class FakeUser32:
            def __init__(self):
                self.metrics = {76: -100, 77: -50, 78: 200, 79: 100}
                self.sent = None
                self.GetSystemMetrics = mock.MagicMock(side_effect=lambda n: self.metrics[n])
                self.SendInput = mock.MagicMock(side_effect=self.send)
            def send(self, n, arr, size):
                self.sent = [(arr[i].u.mi.dx, arr[i].u.mi.dy, arr[i].u.mi.flags) for i in range(n)]
                return n

        fake = FakeUser32()
        with mock.patch.object(foreground_input.os, "name", "nt"), mock.patch.object(foreground_input.ctypes, "WinDLL", return_value=fake):
            foreground_input._send([(0x0001, -100, -50, 0), (0x0004, 0, 0, 0)])
        self.assertEqual((int(0.5 * 65536 / 200), int(0.5 * 65536 / 100)), fake.sent[0][:2])
        self.assertTrue(fake.sent[0][2] & 0x8000)
        self.assertFalse(fake.sent[1][2] & 0x8000)

    def test_screenshot_crop_uses_window_relative_physical_pixels_and_keeps_full_guard_image(self):
        from PIL import ImageDraw, ImageGrab

        bounds = [-20, 10, 20, 30]
        state = dict(self.before, bounds=bounds, foregroundHwnd=99)
        full = Image.new("RGB", (40, 20), "white")
        ImageDraw.Draw(full).rectangle((5, 4, 10, 9), fill="black")
        args = {"hwnd": 99, "action": "screenshot", "foreground": True,
                "expected_pid": 11, "expected_bounds": bounds, "region": [4, 3, 10, 8]}
        with mock.patch.object(desktop_mcp, "_window_state", return_value=dict(state)), \
             mock.patch.object(ImageGrab, "grab", return_value=full.copy()):
            result = desktop_mcp._foreground_desktop(args)
        self.assertEqual([-20, 10, 20, 30], result["screenBounds"])
        self.assertEqual([4, 3], result["cropOffset"])
        self.assertEqual((10, 8), (result["width"], result["height"]))
        observation = desktop_mcp._FOREGROUND_OBSERVATIONS.pop(result["screenshotId"])
        self.assertEqual((40, 20), observation[0].size)
        from io import BytesIO
        sent_image = Image.open(BytesIO(result["png"]))
        self.assertEqual((10, 8), sent_image.size)

    def test_screenshot_rejects_empty_out_of_bounds_and_uniform_regions(self):
        with self.assertRaisesRegex(desktop_mcp.BridgeError, "non-empty and fully inside"):
            desktop_mcp._crop_screenshot(self.image, [0, 0, 0, 1])
        with self.assertRaisesRegex(desktop_mcp.BridgeError, "fully inside"):
            desktop_mcp._crop_screenshot(self.image, [139, 99, 2, 1])
        from PIL import ImageGrab
        state = dict(self.before)
        state["foregroundHwnd"] = 99
        args = {"hwnd": 99, "action": "screenshot", "foreground": True,
                "expected_pid": 11, "expected_bounds": list(self.bounds)}
        with mock.patch.object(desktop_mcp, "_window_state", return_value=dict(state)), \
             mock.patch.object(ImageGrab, "grab", return_value=Image.new("RGB", (140, 100), "white")):
            with self.assertRaisesRegex(desktop_mcp.BridgeError, "appears blank"):
                desktop_mcp._foreground_desktop(args)


class WindowLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.minimized = {"pid": 11, "bounds": [-32000, -32000, -31900, -31900],
                          "foregroundHwnd": 88, "visible": True, "minimized": True}
        self.restored = {"pid": 11, "bounds": [10, 20, 410, 320],
                         "foregroundHwnd": 88, "visible": True, "minimized": False}

    def run_restore_finish(self, input_ticks):
        minimized_after = dict(self.restored, minimized=True)
        states = [dict(self.minimized), dict(self.restored), dict(self.restored), minimized_after]
        with mock.patch.object(desktop_mcp.os, "name", "nt"), \
             mock.patch.object(desktop_mcp.adapter_registry, "window_owner", return_value=(11, "Sample")), \
             mock.patch.object(desktop_mcp, "_window_state", side_effect=states), \
             mock.patch.object(desktop_mcp, "_last_input_tick", side_effect=input_ticks), \
             mock.patch.object(desktop_mcp, "_run_window_helper", return_value={"ok": True}) as helper:
            restored = desktop_mcp._window_lifecycle({"action": "restore", "hwnd": "0x63", "pid": 11,
                                                        "bounds": self.minimized["bounds"]})
            finished = desktop_mcp._window_lifecycle({"action": "finish", "lease_id": restored["lease_id"]})
        return restored, finished, helper

    def test_minimized_window_restores_without_activation_and_restores_original_state(self):
        restored, finished, helper = self.run_restore_finish([123, 123])
        self.assertTrue(restored["ok"])
        self.assertFalse(restored["activated"])
        self.assertNotEqual(self.minimized["bounds"], restored["targetAfter"]["bounds"])
        self.assertTrue(finished["minimized"])
        self.assertEqual(["show-noactivate", "minimize-noactivate"], [call.args[0] for call in helper.call_args_list])

    def test_user_input_during_lifecycle_prevents_auto_minimize(self):
        restored, finished, helper = self.run_restore_finish([123, 124])
        self.assertTrue(restored["ok"])
        self.assertFalse(finished["minimized"])
        self.assertIn("preserving user state", finished["reason"])
        helper.assert_called_once_with("show-noactivate", 99, 11)


if __name__ == "__main__":
    unittest.main()
