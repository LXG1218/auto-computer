from __future__ import annotations
import sys
from pathlib import Path
import unittest
import numpy as np
MCP_DIR = Path(__file__).resolve().parents[1] / "mcp"
sys.path.insert(0, str(MCP_DIR))
import pointer_visual

class PointerVisualTests(unittest.TestCase):
    def test_paper_plane_has_scaled_size_and_hotspot(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(32)
        m = pointer_visual.pointer_metrics(32)
        self.assertEqual((m["body_w"], m["body_h"]), (20, 24))
        self.assertGreater(int(frame[hotspot[1], hotspot[0], 3]), 100)
        self.assertEqual(frame.dtype, np.uint8)
        self.assertEqual(pointer_visual.pointer_metrics(48)["body_h"], 36)
        self.assertIs(pointer_visual.render_pointer_bgra(32)[0], frame)
        visible_y, visible_x = np.where(frame[..., 3] > 0)
        self.assertEqual((visible_x.max() - visible_x.min() + 1,
                          visible_y.max() - visible_y.min() + 1), (20, 24))
        self.assertGreater(int(((frame[..., 3] > 0) & (frame[..., 3] < 255)).sum()), 50)

    def test_click_is_only_short_blue_disk(self):
        m = pointer_visual.pointer_metrics(32)
        frame, hotspot = pointer_visual.render_pointer_bgra(32, show_cursor=False, click_elapsed=0)
        self.assertEqual(m["frame_side"], 46)
        self.assertGreater(int(frame[hotspot[1], hotspot[0], 3]), 150)
        self.assertLessEqual(int(frame[..., 3].max()), round(255 * .65))
        self.assertGreater(int(frame[..., 3].max()), round(255 * .65) - 3)
        combined, _ = pointer_visual.render_pointer_bgra(32, click_elapsed=0)
        self.assertGreater(int(combined[..., 3].max()), int(frame[..., 3].max()))
        semi_edges = (frame[..., 3] > 0) & (frame[..., 3] < round(255 * .65))
        self.assertGreater(int(semi_edges.sum()), 100)
        ended, _ = pointer_visual.render_pointer_bgra(32, show_cursor=False, click_elapsed=pointer_visual.CLICK_EFFECT_SECONDS)
        self.assertEqual(int(ended[..., 3].max()), 0)

    def test_motion_and_hidden_body_do_not_create_visual_effect(self):
        steady, _ = pointer_visual.render_pointer_bgra(32)
        moving, _ = pointer_visual.render_pointer_bgra(32, elapsed=.02, velocity=(8, 0))
        hidden, _ = pointer_visual.render_pointer_bgra(32, show_body=False)
        self.assertIs(steady, moving)
        self.assertEqual(int(hidden[..., 3].max()), 0)
        body_only, _ = pointer_visual.render_pointer_bgra(32, body_only=True)
        self.assertIs(body_only, steady)

    def test_pointer_state_normalization(self):
        state = pointer_visual.pointer_json_state({"active": [10.4, -20], "click_id": 2})
        self.assertEqual(state["active"], (10, -20))
        self.assertEqual(state["click_id"], 2)
        self.assertEqual(state["click_events"], [])

if __name__ == "__main__": unittest.main()
