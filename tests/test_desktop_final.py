from __future__ import annotations

import sys
import unittest
from unittest import mock

REPO_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "mcp"))
sys.path.insert(0, str(REPO_ROOT / "skill" / "auto-computer" / "scripts"))

import desktop_mcp
import win_uia_worker


class DesktopFinalTests(unittest.TestCase):
    class _Element:
        def __init__(self, name):
            self.name = name

    class _Array:
        def __init__(self, elements):
            self.elements = elements
            self.Length = len(elements)

        def GetElement(self, index):
            value = self.elements[index]
            if isinstance(value, Exception):
                raise value
            return value

    def _inspect_with_findall(self, findall, fallback_names):
        raw = mock.Mock()
        raw.ElementFromHandle.return_value = mock.Mock()
        raw.ControlViewWalker = object()
        root = raw.ElementFromHandle.return_value
        root.FindAll.side_effect = findall

        def walk(_walker, _root, _depth, callback):
            scanned = 1
            stopped = False
            for index, name in enumerate(fallback_names, 1):
                scanned += 1
                if callback(self._Element(name), index, scanned) is False:
                    stopped = True
                    break
            return scanned, stopped

        with (
            mock.patch.object(win_uia_worker, "_validate_hwnd", return_value=123),
            mock.patch.object(win_uia_worker.user32, "IsWindow", return_value=True),
            mock.patch.object(win_uia_worker.user32, "GetWindowThreadProcessId", side_effect=lambda _hwnd, ptr: setattr(ptr._obj, "value", 44) or 1),
            mock.patch.object(win_uia_worker.user32, "IsWindowVisible", return_value=True),
            mock.patch.object(win_uia_worker.user32, "IsIconic", return_value=False),
            mock.patch.object(win_uia_worker, "_proc_name", return_value="fixture"),
            mock.patch.object(win_uia_worker, "_win_class", return_value="FixtureWindow"),
            mock.patch.object(win_uia_worker, "_build_condition", return_value=object()),
            mock.patch.object(win_uia_worker, "_el_record", side_effect=lambda el, **kwargs: {"name": el.name, "automationId": "", "controlType": "Text"}),
            mock.patch.object(win_uia_worker, "_walk_controls", side_effect=walk) as walker,
            mock.patch.object(win_uia_worker.mb, "_same_pid_child_hwnds", side_effect=AssertionError("diagnostics should not run")),
        ):
            result = win_uia_worker.mode_inspect({"hwnd": "123", "name": "needle", "limit": 10}, raw)
        return result, root.FindAll, walker

    def test_inspect_findall_empty_falls_back_to_bounded_walker(self):
        result, findall, walker = self._inspect_with_findall(lambda *_: self._Array([]), ["needle one", "other"])
        self.assertEqual(["needle one"], [item["name"] for item in result["controls"]])
        self.assertFalse(result["deepQueryUsed"])
        findall.assert_called_once()
        walker.assert_called_once()

    def test_inspect_partial_findall_error_discards_partial_results_before_fallback(self):
        native_first = self._Element("needle native partial")
        native = self._Array([native_first, RuntimeError("provider failed")])
        result, findall, walker = self._inspect_with_findall(lambda *_: native, ["needle fallback", "other"])
        self.assertEqual(["needle fallback"], [item["name"] for item in result["controls"]])
        self.assertFalse(result["deepQueryUsed"])
        self.assertNotIn("childHwndsError", result)
        findall.assert_called_once()
        walker.assert_called_once()

    def test_inspect_successful_filtered_findall_does_not_walk_twice(self):
        arr = self._Array([self._Element("needle one"), self._Element("other")])
        result, findall, walker = self._inspect_with_findall(lambda *_: arr, ["must not walk"])
        self.assertEqual(["needle one"], [item["name"] for item in result["controls"]])
        self.assertTrue(result["deepQueryUsed"])
        findall.assert_called_once()
        walker.assert_not_called()

    def test_run_actions_timeout_after_write_returns_unknown_effect_and_readback(self):
        timeout = desktop_mcp.UiaOperationTimeout(30, needs_readback=True)
        with mock.patch.object(desktop_mcp, "_run_uia", side_effect=timeout):
            result = desktop_mcp._call("run_actions", {
                "hwnd": "1234", "actions": [{"op": "invoke", "automationId": "save"}],
            })
        self.assertFalse(result["ok"])
        self.assertTrue(result["needs_readback"])
        self.assertTrue(result["actionsMayHaveTakenEffect"])

    def test_timeout_before_any_write_keeps_existing_error_behavior(self):
        timeout = desktop_mcp.UiaOperationTimeout(30, needs_readback=False)
        with mock.patch.object(desktop_mcp, "_run_uia", side_effect=timeout):
            with self.assertRaises(desktop_mcp.UiaOperationTimeout):
                desktop_mcp._call("run_actions", {
                    "hwnd": "1234", "actions": [{"op": "read", "automationId": "status"}],
                })

    def test_delta_baseline_rejects_pid_change_and_never_reuses_truncated_snapshot(self):
        desktop_mcp._TREE_CACHE.clear()
        baseline = desktop_mcp._apply_inspect_budget(
            {"ok": True, "controls": [{"name": "A", "controlType": "Text", "depth": 1}]},
            "0x1234", view=(101, 5, 50, None, None, None),
        )
        changed_pid = desktop_mcp._apply_inspect_budget(
            {"ok": True, "controls": [{"name": "A", "controlType": "Text", "depth": 1}]},
            "0x1234", delta_base=baseline["tree_id"], view=(202, 5, 50, None, None, None),
        )
        self.assertEqual("view_mismatch", changed_pid["delta_fallback"])
        partial = desktop_mcp._apply_inspect_budget(
            {"ok": True, "controls": [{"name": "A", "controlType": "Text", "depth": 1}], "truncated": True},
            "0x1234", delta_base=baseline["tree_id"], view=(101, 5, 50, None, None, None),
        )
        next_from_partial = desktop_mcp._apply_inspect_budget(
            {"ok": True, "controls": [{"name": "A", "controlType": "Text", "depth": 1}]},
            "0x1234", delta_base=partial["tree_id"], view=(101, 5, 50, None, None, None),
        )
        self.assertEqual("baseline_not_found", next_from_partial["delta_fallback"])


if __name__ == "__main__":
    unittest.main()
