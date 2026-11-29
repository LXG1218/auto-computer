from __future__ import annotations

import sys
from pathlib import Path
import unittest

import numpy as np

MCP_DIR = Path(__file__).resolve().parents[1] / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import pointer_visual


def _align_layer(frame, hotspot, shape, target_hotspot):
    out = np.zeros(shape, dtype=np.uint8)
    x, y = target_hotspot[0] - hotspot[0], target_hotspot[1] - hotspot[1]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(shape[1], x + frame.shape[1]), min(shape[0], y + frame.shape[0])
    out[y0:y1, x0:x1] = frame[y0-y:y1-y, x0-x:x1-x]
    return out


class PointerVisualTests(unittest.TestCase):
    def test_metrics_match_cursor_scale_and_local_bounds(self):
        m = pointer_visual.pointer_metrics(45)
        self.assertEqual(m["body_h"], round(45 * 38 / 32))
        self.assertEqual(m["halo_d"], 90)
        self.assertEqual(m["frame_side"], 33)
        body, _ = pointer_visual.render_pointer_bgra(32)
        ink_rows = np.where(body[..., 3] >= 128)[0]
        self.assertEqual(40, int(ink_rows.max() - ink_rows.min() + 1))
        self.assertLess(m["width"], 160)
        self.assertLess(m["height"], 180)

    def test_pointer_tip_is_exact_hotspot_and_frame_is_local(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(32)
        cached_again, _ = pointer_visual.render_pointer_bgra(32)
        self.assertEqual(frame.dtype, np.uint8)
        self.assertIs(cached_again, frame)
        self.assertEqual(frame.shape, (pointer_visual.pointer_metrics(32)["height"], pointer_visual.pointer_metrics(32)["width"], 4))
        self.assertEqual(hotspot, (pointer_visual.pointer_metrics(32)["pad"],) * 2)
        # Upper-left tip is rendered at the returned physical hotspot.
        self.assertGreater(int(frame[hotspot[1], hotspot[0], 3]), 150)
        self.assertLess(int(frame[0, 0, 3]), 10)

    def test_active_cursor_keeps_its_body_and_click_burst_fades(self):
        cursor, _ = pointer_visual.render_pointer_bgra(32)
        self.assertGreater(int(cursor[..., 3].max()), 180)
        m = pointer_visual.pointer_metrics(32)
        solid_body_pixel = cursor[m["pad"] + round(m["body_h"] * .55),
                                  m["pad"] + round(m["body_w"] * .25)]
        self.assertGreater(int(solid_body_pixel[3]), 220)
        bottom_body_pixel = cursor[m["pad"] + round(m["body_h"] * .90),
                                    m["pad"] + round(m["body_w"] * .18)]
        self.assertGreater(int(bottom_body_pixel[3]), 180)
        moving, _ = pointer_visual.render_pointer_bgra(32, elapsed=.02, velocity=(8, 0))
        self.assertFalse(np.array_equal(cursor, moving))

    def test_click_effect_has_fixed_larger_frame_and_450ms_hold_decay(self):
        m = pointer_visual.pointer_metrics(32)
        self.assertEqual(pointer_visual.CLICK_EFFECT_SECONDS, .45)
        self.assertEqual(m["frame_side"], 24)
        self.assertEqual(pointer_visual.MOVEMENT_EFFECT_SECONDS, .34)
        self.assertAlmostEqual(np.pi * (m["burst_d"] / 2) ** 2 / m["frame_side"] ** 2,
                               1.875, delta=.05)
        peak = []
        for age in (0.0, 0.06, 0.12, 0.24, 0.36, 0.42, 0.45):
            frame, _ = pointer_visual.render_pointer_bgra(32, show_cursor=False, click_elapsed=age)
            peak.append(int(frame[..., 3].max()))
        self.assertGreater(peak[0], 100)
        self.assertGreater(peak[1], 100)
        self.assertGreater(peak[2], 100)
        self.assertGreater(peak[2], peak[3])
        self.assertGreater(peak[3], peak[4])
        self.assertGreater(peak[5], 20)
        self.assertEqual(peak[6], 0)
        last_live, _ = pointer_visual.render_pointer_bgra(
            32, show_cursor=False, click_elapsed=26 / 60)
        self.assertGreater(int(last_live[..., 3].max()), 0)
        self.assertGreater(int(last_live[..., 3].sum()), 100)

    def test_click_stars_expand_from_a_filled_center(self):
        early, hotspot = pointer_visual.render_pointer_bgra(
            45, show_cursor=False, click_elapsed=.017)
        expanded, _ = pointer_visual.render_pointer_bgra(
            45, show_cursor=False, click_elapsed=.075)
        yy, xx = np.indices(early.shape[:2])
        distance = np.hypot(xx - hotspot[0], yy - hotspot[1])
        self.assertGreater(int(early[hotspot[1], hotspot[0], 3]), 100)
        early_ring = int((early[..., 3][(distance >= 6) & (distance <= 10)] > 10).sum())
        expanded_ring = int((expanded[..., 3][(distance >= 6) & (distance <= 10)] > 10).sum())
        self.assertGreater(expanded_ring, early_ring * 2)
        self.assertGreater(int(expanded[hotspot[1], hotspot[0], 3]), 100)

    def test_movement_dust_tracks_vector_and_fades_through_340ms(self):
        right, _ = pointer_visual.render_pointer_bgra(32, elapsed=0.02, velocity=(8, 0))
        left, _ = pointer_visual.render_pointer_bgra(32, elapsed=0.02, velocity=(-8, 0))
        self.assertFalse(np.array_equal(right, left))
        middle, _ = pointer_visual.render_pointer_bgra(32, elapsed=0.20, velocity=(8, 0))
        last_live, _ = pointer_visual.render_pointer_bgra(32, elapsed=0.233, velocity=(8, 0))
        self.assertFalse(np.array_equal(middle, right))
        self.assertLess(int(last_live[..., 3].sum()), int(middle[..., 3].sum()))
        quiet, _ = pointer_visual.render_pointer_bgra(32, elapsed=.34, velocity=(8, 0))
        steady, _ = pointer_visual.render_pointer_bgra(32)
        self.assertTrue(np.array_equal(quiet, steady))

    def test_movement_band_is_long_dense_cached_and_starts_near_tail_notch(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(
            32, elapsed=0.02, velocity=(8, 0), show_body=False)
        cached, _ = pointer_visual.render_pointer_bgra(
            32, elapsed=0.02, velocity=(8, 0), show_body=False)
        self.assertIs(frame, cached)
        # Subtract the same cached halo without motion to isolate the cyan dust.
        halo, halo_hotspot = pointer_visual.render_pointer_bgra(32, show_body=False)
        halo = _align_layer(halo, halo_hotspot, frame.shape, hotspot)
        delta = frame.astype(np.int16) - halo.astype(np.int16)
        dust = (delta[..., 1] > 3) & (delta[..., 2] > 3) & (frame[..., 3] > 20)
        ys, xs = np.where(dust)
        m = pointer_visual.pointer_metrics(32)
        self.assertGreater(int(dust.sum()), 80)
        notch = (hotspot[0] + round(m["body_w"] * .52),
                 hotspot[1] + round(m["body_h"] * .73))
        max_distance = np.hypot(xs - notch[0], ys - notch[1]).max()
        self.assertGreaterEqual(max_distance, m["body_h"] * 3.5)
        self.assertLessEqual(max_distance, m["body_h"] * 4.3)
        self.assertLess(np.hypot(xs - notch[0], ys - notch[1]).min(), m["body_h"] * 0.25)
        near_notch = np.hypot(np.indices(dust.shape)[1] - notch[0],
                              np.indices(dust.shape)[0] - notch[1]) <= m["body_h"] * .12
        self.assertGreater(int(frame[..., 3][near_notch].max()), 120)

    def test_downward_movement_does_not_leave_dust_above_hotspot(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(
            32, elapsed=0.02, velocity=(0, 8), show_body=False)
        halo, halo_hotspot = pointer_visual.render_pointer_bgra(32, show_body=False)
        halo = _align_layer(halo, halo_hotspot, frame.shape, hotspot)
        delta = frame.astype(np.int16) - halo.astype(np.int16)
        dust = (delta[..., 1] > 3) & (delta[..., 2] > 3) & (frame[..., 3] > 20)
        ys, _ = np.where(dust)
        self.assertGreater(int(dust.sum()), 40)
        self.assertGreaterEqual(int(ys.min()), hotspot[1])

    def test_down_right_motion_uses_rear_side_arc_with_full_length(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(
            32, elapsed=0.02, velocity=(8, 8), show_body=False)
        halo, halo_hotspot = pointer_visual.render_pointer_bgra(32, show_body=False)
        halo = _align_layer(halo, halo_hotspot, frame.shape, hotspot)
        delta = frame.astype(np.int16) - halo.astype(np.int16)
        dust = (delta[..., 1] > 3) & (delta[..., 2] > 3) & (frame[..., 3] > 20)
        ys, xs = np.where(dust)
        self.assertGreater(int(dust.sum()), 100)
        m = pointer_visual.pointer_metrics(32)
        notch = (hotspot[0] + round(m["body_w"] * .52),
                 hotspot[1] + round(m["body_h"] * .73))
        max_distance = np.hypot(xs - notch[0], ys - notch[1]).max()
        self.assertGreaterEqual(max_distance, m["body_h"] * 3.5)
        self.assertLessEqual(max_distance, m["body_h"] * 4.3)
        self.assertGreaterEqual(int(ys.min()), hotspot[1])

    def test_show_body_false_keeps_halo_and_hides_arrow_geometry(self):
        with_body, hotspot = pointer_visual.render_pointer_bgra(32)
        without_body, same_hotspot = pointer_visual.render_pointer_bgra(32, show_body=False)
        self.assertEqual(same_hotspot, hotspot)
        self.assertGreater(int(without_body[..., 3].max()), 0)
        self.assertLess(int(without_body[hotspot[1], hotspot[0], 3]),
                        int(with_body[hotspot[1], hotspot[0], 3]))

    def test_pointer_state_uses_absolute_integer_points(self):
        state = pointer_visual.pointer_json_state({
            "active": [100.4, -200], "click": [None, 0], "click_id": 5, "finished": True,
        })
        self.assertEqual(state["active"], (100, -200))
        self.assertIsNone(state["click"])
        self.assertEqual(state["click_id"], 5)
        self.assertTrue(state["finished"])

    def test_human_takeover_state_carries_one_physical_point(self):
        state = pointer_visual.pointer_json_state({"human": {"kind": "click", "point": [-50, 80]}})
        self.assertEqual(state["human"], {"kind": "click", "point": (-50, 80)})

    def test_click_events_are_normalized_and_bounded(self):
        events = [[i, i + .4, -i - .4, i / 10] for i in range(30)]
        events += [[True, 1, 2, 3], [31, 1, 2, float("nan")], [32, 1, 2]]
        state = pointer_visual.pointer_json_state({"click_events": events})
        self.assertEqual(len(state["click_events"]), 30)
        self.assertEqual(state["click_events"][0], (0, (0, 0), 0.0))
        self.assertEqual(state["click_events"][-1], (29, (29, -29), 2.9))
        oversized = pointer_visual.pointer_json_state({
            "click_events": [[i, i, -i, i / 10] for i in range(80)]
        })
        self.assertEqual(len(oversized["click_events"]), 50)
        self.assertEqual(oversized["click_events"][0][0], 30)
        self.assertEqual(oversized["click_events"][-1][0], 79)
        self.assertEqual(pointer_visual.pointer_json_state(None)["click_events"], [])

    def test_movement_frame_cache_keeps_render_work_off_the_hot_path(self):
        pointer_visual._render_movement_bgra.cache_clear()
        first, _ = pointer_visual.render_pointer_bgra(
            45, elapsed=.02, velocity=(8, 0), show_body=False)
        before = pointer_visual._render_movement_bgra.cache_info()
        second, _ = pointer_visual.render_pointer_bgra(
            45, elapsed=.02, velocity=(8, 0), show_body=False)
        after = pointer_visual._render_movement_bgra.cache_info()
        self.assertIs(first, second)
        self.assertGreater(after.hits, before.hits)

    def test_history_curve_uses_long_frame_and_preserves_cursor_gradient(self):
        history = ((-10, 0), (-28, 8), (-48, 15), (-70, 19),
                   (-96, 15), (-122, 6), (-148, -4))
        frame, hotspot = pointer_visual.render_pointer_bgra(
            45, elapsed=.02, velocity=(8, 0), trail_points=history)
        self.assertGreater(frame.shape[1], pointer_visual.pointer_metrics(45)["width"] * 2)
        self.assertGreater(frame.shape[0], pointer_visual.pointer_metrics(45)["height"])
        self.assertGreater(hotspot[0], pointer_visual.pointer_metrics(45)["pad"])
        self.assertLess(hotspot[0], frame.shape[1])
        # Static cursor colors remain the cyan/blue/iris gradient, not a green
        # tint from the reference image.
        m = pointer_visual.pointer_metrics(45)
        body = frame[hotspot[1]+round(m["body_h"]*.3), hotspot[0]+round(m["body_w"]*.4)]
        self.assertGreater(int(body[0]), int(body[1]) * .75)
        self.assertGreater(int(body[2]), 0)

    def test_history_inputs_are_finite_and_bounded(self):
        points = pointer_visual._normalize_trail_points(
            ((0, 0), (-1, 2), (float("nan"), 0), (1e9, 0), (True, 2)), 45)
        limit = pointer_visual.pointer_metrics(45)["body_h"] * 4.2
        self.assertEqual(len(points), 2)
        self.assertEqual(points[0], (-1, 2))
        self.assertLessEqual(np.hypot(*points[1]), limit + 1)

    def test_h45_movement_ribbon_has_broad_soft_footprint_with_fine_stars(self):
        frame, hotspot = pointer_visual.render_pointer_bgra(
            45, elapsed=.02, velocity=(8, 0), show_body=False)
        halo, halo_hotspot = pointer_visual.render_pointer_bgra(45, show_body=False)
        halo = _align_layer(halo, halo_hotspot, frame.shape, hotspot)
        delta = frame.astype(np.int16) - halo.astype(np.int16)
        # A section just behind the notch includes the connected ribbon and
        # fine particles. It should read broad and soft at H45 without forming
        # a dense opaque bar.
        x = hotspot[0] - 25
        footprint = delta[:, x, 3]
        self.assertGreaterEqual(int((footprint > 20).sum()), 24)
        self.assertLessEqual(int((footprint > 8).sum()), 33)
        self.assertLess(int(footprint.max()), 220)


if __name__ == "__main__":
    unittest.main()
