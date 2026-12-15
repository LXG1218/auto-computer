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

class ForegroundGuardPointerTests(unittest.TestCase):
    def test_cursor_size_scales_with_system_dpi(self):
        self.assertEqual(foreground_guard._pointer_cursor_height_for_dpi(96), 32)
        self.assertEqual(foreground_guard._pointer_cursor_height_for_dpi(144), 48)

    def test_pointer_layer_origin_aligns_tip_hotspot(self):
        tip = (411, 277)
        hotspot = (25, 25)
        origin = foreground_guard._pointer_layer_origin(tip, hotspot)
        self.assertEqual((origin[0] + hotspot[0], origin[1] + hotspot[1]), tip)

    def test_native_cursor_crop_preserves_tip_hotspot(self):
        frame, hotspot = render_pointer_bgra(32, body_only=True)
        cropped, cropped_hotspot = native_cursor_preview._tight_cursor_body(frame, hotspot)
        self.assertLess(cropped.shape[0], frame.shape[0])
        self.assertLess(cropped.shape[1], frame.shape[1])
        self.assertGreater(cropped[cropped_hotspot[1], cropped_hotspot[0], 3], 0)

    def test_native_cursor_creation_uses_adjusted_hotspot_without_installing(self):
        frame, hotspot = render_pointer_bgra(32, body_only=True)
        frame, hotspot = native_cursor_preview._tight_cursor_body(frame, hotspot)
        storage = ctypes.create_string_buffer(frame.nbytes)
        captured = {}
        def create_dib(_dc, _info, _usage, bits_out, _section, _offset):
            ctypes.cast(bits_out, ctypes.POINTER(ctypes.c_void_p)).contents.value = ctypes.addressof(storage)
            return 101
        def create_cursor(info_ptr):
            info = ctypes.cast(info_ptr, ctypes.POINTER(native_cursor_preview._ICONINFO)).contents
            captured["hotspot"] = (info.xHotspot, info.yHotspot)
            return 303
        user32 = SimpleNamespace(GetDC=mock.Mock(return_value=55), ReleaseDC=mock.Mock(),
                                 CreateIconIndirect=mock.Mock(side_effect=create_cursor))
        gdi32 = SimpleNamespace(CreateDIBSection=mock.Mock(side_effect=create_dib),
                                CreateBitmap=mock.Mock(return_value=202), DeleteObject=mock.Mock())
        with mock.patch.object(native_cursor_preview.ctypes, "WinDLL", side_effect=[user32, gdi32]):
            result = native_cursor_preview._create_cursor(frame, hotspot)
        self.assertEqual(result, 303)
        self.assertEqual(captured["hotspot"], hotspot)
        self.assertEqual(frame.tobytes(), storage.raw)
        user32.CreateIconIndirect.assert_called_once()

if __name__ == "__main__": unittest.main()
