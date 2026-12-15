from __future__ import annotations

import sys
from pathlib import Path
import unittest
from unittest import mock
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skill" / "auto-computer" / "scripts"))
sys.path.insert(0, str(ROOT / "mcp"))
import win_uia_worker
import desktop_mcp


class _Array:
    def __init__(self, items):
        self.items = items
        self.Length = len(items)

    def GetElement(self, index):
        return self.items[index]


class _Root:
    def __init__(self, items):
        self.items = items

    def FindAll(self, *_args):
        return _Array(self.items)


class Uia18Tests(unittest.TestCase):
    def test_delayed_and_unconfirmed_toggles_never_replay(self):
        for states in ([0,0,0,0,1], [0]*8, [0,2,1]):
            pattern = mock.Mock()
            type(pattern).CurrentToggleState = mock.PropertyMock(side_effect=states)
            with mock.patch.object(win_uia_worker.time,"sleep"):
                if states[-1]:
                    win_uia_worker._toggle_to(pattern, 1)
                else:
                    with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                        win_uia_worker._toggle_to(pattern, 1)
            self.assertEqual(2 if 2 in states else 1, pattern.Toggle.call_count)

    def test_mcp_accepts_and_forwards_valid_ocr_options_but_rejects_bad_region(self):
        action = {"op": "read", "automationId": "__fg_ocr__", "region": [2, 3, 40, 50], "keywords": ["Submit"], "limit": 7}
        self.assertEqual(action, desktop_mcp._validate_actions([action])[0])
        with self.assertRaises(desktop_mcp.BridgeError):
            desktop_mcp._validate_actions([{**action, "region": [2, -1, 40, 50]}])

    def test_run_actions_mcp_route_forwards_ocr_options(self):
        action = {"op": "read", "automationId": "__fg_ocr__", "region": [2, 3, 40, 50], "keywords": ["Submit"], "limit": 7}
        with mock.patch.object(desktop_mcp, "_run_uia", return_value={"ok": True, "results": [{"index": 0, "op": "read"}]}) as run:
            result = desktop_mcp._call("run_actions", {"hwnd": "0x1234", "actions": [action]})
        self.assertTrue(result["ok"])
        self.assertEqual(action, run.call_args.args[0]["actions"][0])

    def test_text_pattern_does_not_read_password_controls(self):
        element = mock.Mock()
        element.CurrentIsPassword = True
        result = win_uia_worker._read_optional_pattern(element, "text")
        self.assertFalse(result["available"])
        element.GetCurrentPattern.assert_not_called()
        self.assertNotIn("text", result)
        self.assertNotIn("content", result)

    def test_explicit_non_password_read_survives_mcp_cleaning(self):
        element = mock.Mock(CurrentIsPassword=False)
        pattern = element.GetCurrentPattern.return_value.QueryInterface.return_value
        pattern.DocumentRange.GetText.return_value = "a" * 4097
        result = desktop_mcp._clean_sensitive(win_uia_worker._read_optional_pattern(element, "text"))
        self.assertEqual("a" * 4096, result["content"])
        self.assertTrue(result["truncated"])
        pattern.CurrentRowCount, pattern.CurrentColumnCount = 1, 2
        pattern.GetItem.side_effect = [mock.Mock(CurrentIsPassword=True), OSError()]
        grid = desktop_mcp._clean_sensitive(win_uia_worker._read_optional_pattern(element, "grid"))
        self.assertEqual([["<redacted>", None]], grid["cells"])
        self.assertTrue(grid["incomplete"])

    def test_mutation_requires_unique_match_by_default(self):
        a, b = object(), object()
        raw = mock.Mock()
        raw.CreateTrueCondition.return_value = object()
        root = _Root([a, b])
        with mock.patch.object(win_uia_worker, "_match_selector", return_value=True):
            el, count = win_uia_worker._find_element(raw, mock.Mock(), root, {"op": "invoke"})
        self.assertIsNone(el)
        self.assertEqual(2, count)

    def test_explicit_index_allows_disambiguation(self):
        a, b = object(), object()
        raw = mock.Mock()
        raw.CreateTrueCondition.return_value = object()
        with mock.patch.object(win_uia_worker, "_match_selector", return_value=True):
            el, count = win_uia_worker._find_element(raw, mock.Mock(), _Root([a, b]), {"op": "invoke", "index": 1})
        self.assertIs(b, el)
        self.assertEqual(2, count)

    def test_read_keeps_first_match_default(self):
        a, b = object(), object()
        raw = mock.Mock()
        raw.CreateTrueCondition.return_value = object()
        with mock.patch.object(win_uia_worker, "_match_selector", return_value=True):
            el, count = win_uia_worker._find_element(raw, mock.Mock(), _Root([a, b]), {"op": "read"})
        self.assertIs(a, el)
        self.assertEqual(1, count)

    def test_fg_ocr_region_filters_terms_caps_results_and_restores_coordinates(self):
        captured = {"method": "fake", "left": 40, "top": 50, "width": 200, "height": 100,
                    "image": Image.new("RGB", (200, 100)),
                    "lines": [{"label": "Keep this", "x": 3, "y": 4, "width": 20, "height": 8, "cx": 13, "cy": 8},
                              {"label": "Drop this", "x": 1, "y": 1, "width": 4, "height": 3, "cx": 3, "cy": 2}]}
        with mock.patch.object(win_uia_worker, "_set_dpi_aware"), \
             mock.patch.object(win_uia_worker, "_capture_window_image", return_value=captured), \
             mock.patch.object(win_uia_worker, "_ocr_image", return_value=captured["lines"]) as recognize:
            result = win_uia_worker._fg_ocr(123, [10, 20, 80, 50], ["keep"], 1)
        self.assertEqual(1, recognize.call_count)
        self.assertEqual((80,50), recognize.call_args.args[0].size)
        self.assertEqual(1, len(result["lines"]))
        self.assertFalse(result["truncated"])
        self.assertEqual((13, 24, 23), (result["lines"][0]["x"], result["lines"][0]["y"], result["lines"][0]["cx"]))

    def test_findall_uses_one_cached_query_when_supported(self):
        raw = mock.Mock()
        root = mock.Mock()
        result = _Array([])
        root.FindAllBuildCache.return_value = result
        arr, cached = win_uia_worker._find_all_cached(raw, root, object())
        self.assertIs(result, arr)
        self.assertTrue(cached)
        self.assertEqual(1, root.FindAllBuildCache.call_count)
        self.assertEqual(win_uia_worker.uia.TreeScope_Element, raw.CreateCacheRequest.return_value.TreeScope)
        self.assertEqual(0, root.FindAll.call_count)


if __name__ == "__main__":
    unittest.main()
