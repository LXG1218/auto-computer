from __future__ import annotations

from pathlib import Path
import sys
import ctypes
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
import foreground_guard
import native_cursor_preview
from pointer_visual import render_pointer_bgra


class ForegroundGuardTrailIntegrationTests(unittest.TestCase):
    def test_world_render_origin_is_presented_as_a_separate_layer(self):
        frame = render_pointer_bgra(32)[0]

        class Trail:
            def __init__(self):
                self.calls = []

            def advance(self, tip, now):
                self.calls.append(("advance", tip, now))

            def render(self, tip, now):
                self.calls.append(("render", tip, now))
                return frame, (174, -36)

        trail = Trail()
        put = mock.Mock()
        drop = mock.Mock()
        self.assertTrue(foreground_guard._present_pointer_trail(trail, (220, 48), 1.25, put, drop))
        self.assertEqual(
            [("advance", (220, 48), 1.25), ("render", (220, 48), 1.25)],
            trail.calls,
        )
        put.assert_called_once_with("trail", (174, -36), frame, hotspot=(0, 0))
        drop.assert_not_called()

    def test_active_loss_clears_trail_layer_without_rendering(self):
        class Trail:
            def __init__(self):
                self.calls = []

            def advance(self, tip, now):
                self.calls.append(("advance", tip, now))

            def render(self, tip, now):
                self.calls.append(("render", tip, now))
                return None

        trail = Trail()
        put = mock.Mock()
        drop = mock.Mock()
        self.assertFalse(foreground_guard._present_pointer_trail(trail, None, 2.0, put, drop))
        self.assertEqual([("advance", None, 2.0)], trail.calls)
        put.assert_not_called()
        drop.assert_called_once_with("trail")


class NativeCursorPreviewPreparationTests(unittest.TestCase):
    def test_cursor_bitmap_keeps_hotspot_and_crops_halo_canvas(self):
        frame, hotspot = render_pointer_bgra(32, body_only=True)
        cropped, cropped_hotspot = native_cursor_preview._tight_cursor_body(frame, hotspot)
        self.assertLess(cropped.shape[0], frame.shape[0] * 0.6)
        self.assertLess(cropped.shape[1], frame.shape[1] * 0.6)
        self.assertGreater(cropped[cropped_hotspot[1], cropped_hotspot[0], 3], 0)

    def test_gdi_cursor_creation_uses_adjusted_tip_hotspot_without_installing_it(self):
        frame, hotspot = render_pointer_bgra(32, body_only=True)
        frame, hotspot = native_cursor_preview._tight_cursor_body(frame, hotspot)
        dib_storage = ctypes.create_string_buffer(frame.nbytes)
        released = []
        captured = {}

        def create_dib(_dc, _info, _usage, bits_out, _section, _offset):
            ctypes.cast(bits_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(dib_storage)
            return 101

        def create_cursor(info_ptr):
            info = ctypes.cast(info_ptr, ctypes.POINTER(native_cursor_preview._ICONINFO)).contents
            captured["hotspot"] = (info.xHotspot, info.yHotspot)
            captured["bitmaps"] = (info.hbmMask, info.hbmColor)
            return 303

        user32 = SimpleNamespace(
            GetDC=mock.Mock(return_value=55), ReleaseDC=mock.Mock(), CreateIconIndirect=mock.Mock(side_effect=create_cursor),
        )
        gdi32 = SimpleNamespace(
            CreateDIBSection=mock.Mock(side_effect=create_dib), CreateBitmap=mock.Mock(return_value=202),
            DeleteObject=mock.Mock(side_effect=lambda handle: released.append(handle)),
        )
        with mock.patch.object(native_cursor_preview.ctypes, "WinDLL", side_effect=[user32, gdi32]):
            result = native_cursor_preview._create_cursor(frame, hotspot)
        self.assertEqual(303, result)
        self.assertEqual(hotspot, captured["hotspot"])
        self.assertEqual((202, 101), captured["bitmaps"])
        self.assertEqual([202, 101], released)
        self.assertEqual(frame.tobytes(), dib_storage.raw)
        self.assertTrue(user32.CreateIconIndirect.called)


if __name__ == "__main__":
    unittest.main()
