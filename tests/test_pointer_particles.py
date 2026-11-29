from __future__ import annotations

import sys
from pathlib import Path
import unittest

import numpy as np
from PIL import Image, ImageDraw

MCP_DIR = Path(__file__).resolve().parents[1] / "mcp"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import pointer_particles
import pointer_visual


class PointerParticleTests(unittest.TestCase):
    def test_particle_positions_are_absolute_and_stationary_frames_do_not_emit(self):
        trail = pointer_particles.ParticleTrail(32)
        trail.advance((500, 400), 1.0)
        trail.advance((540, 400), 1.016)
        self.assertGreater(len(trail._particles), 0)
        before = tuple((p.x, p.y, p.born) for p in trail._particles)
        trail.advance((540, 400), 1.032)
        after = tuple((p.x, p.y, p.born) for p in trail._particles)
        self.assertEqual(after, before)
        # Emission starts at the actual geometric rear notch along the observed
        # 40-pixel segment, with only small perpendicular scatter.
        m = pointer_visual.pointer_metrics(32)
        notch_x = 500 + m["body_w"] * 0.52
        xs = [p.x for p in trail._particles]
        self.assertGreaterEqual(min(xs), notch_x - 5)
        self.assertLessEqual(max(xs), notch_x + 40 + 1)
        self.assertEqual(trail.render((540, 400), 1.032)[1][0], 540 - trail._half)

    def test_no_stationary_or_teleport_ribbon_and_takeover_clears(self):
        trail = pointer_particles.ParticleTrail(32)
        trail.advance((-300, 100), 2.0)
        for i in range(12):
            trail.advance((-300, 100), 2.016 + i / 60)
        self.assertIsNone(trail.render((-300, 100), 2.25))
        trail.advance((-290, 100), 2.28)
        self.assertGreater(len(trail._particles), 0)
        trail.advance((9000, 100), 2.296)
        self.assertEqual(trail._particles, [])
        trail.advance((9010, 100), 2.312)
        self.assertGreater(len(trail._particles), 0)
        trail.advance(None, 2.328)
        self.assertIsNone(trail.render((9010, 100), 2.328))

    def test_fade_finishes_within_420ms_of_last_emission(self):
        trail = pointer_particles.ParticleTrail(32)
        trail.advance((100, 100), 5.0)
        trail.advance((110, 100), 5.016)
        initial, _ = trail.render((110, 100), 5.016)
        mid, _ = trail.render((110, 100), 5.22)
        self.assertGreater(int(initial[..., 3].sum()), int(mid[..., 3].sum()))
        self.assertIsNone(trail.render((110, 100), 5.016 + pointer_particles.PARTICLE_LIFETIME_SECONDS))
        self.assertEqual(pointer_particles.PARTICLE_LIFETIME_SECONDS, 0.42)

    def test_visible_cross_section_tracks_sixty_percent_of_arrow_height(self):
        trail = pointer_particles.ParticleTrail(32)
        trail.advance((100, 160), 8.0)
        trail.advance((160, 160), 8.016)
        frame, origin = trail.render((160, 160), 8.016)
        alpha = frame[..., 3]
        m = pointer_visual.pointer_metrics(32)
        # Measure the vertical luminous band at a dense mid-trail slice.
        x = round(130 + m["body_w"] * 0.52) - origin[0]
        # The concentrated luminous band excludes the very faint diffuse haze.
        ys = np.flatnonzero(alpha[:, x] >= 16)
        visible_h = m["body_visible_h"]
        width = int(ys[-1] - ys[0] + 1)
        self.assertAlmostEqual(pointer_particles.TRAIL_WIDTH_RATIO, 0.60)
        self.assertGreaterEqual(width, visible_h * 0.40)
        self.assertLessEqual(width, visible_h * 0.80)
        self.assertLess(int(alpha.max()), 250)
        body_mask = Image.new("L", (frame.shape[1], frame.shape[0]), 0)
        d = ImageDraw.Draw(body_mask)
        tip = (160, 160)
        polygon = ((tip[0], tip[1]),
                   (tip[0] + m["body_w"] * .20, tip[1] + m["body_h"]),
                   (tip[0] + m["body_w"] * .52, tip[1] + m["body_h"] * .73),
                   (tip[0] + m["body_w"], tip[1] + m["body_h"] * .70))
        d.polygon([(round(px - origin[0]), round(py - origin[1])) for px, py in polygon], fill=255)
        nozzle = (tip[0] + m["body_w"] * .52, tip[1] + m["body_h"] * .73)
        keep = round(m["body_h"] * .13)
        d.ellipse((round(nozzle[0] - keep - origin[0]), round(nozzle[1] - keep - origin[1]),
                   round(nozzle[0] + keep - origin[0]), round(nozzle[1] + keep - origin[1])), fill=0)
        self.assertEqual(int(alpha[np.asarray(body_mask) == 255].max()), 0)

    def test_long_motion_keeps_particle_extent_bounded_and_frame_fixed_size(self):
        trail = pointer_particles.ParticleTrail(32)
        height = pointer_visual.pointer_metrics(32)["body_h"]
        trail.advance((0, 0), 10.0)
        tip = (0, 0)
        for i in range(1, 45):
            tip = (tip[0] + 8, tip[1] + (i % 2))
            trail.advance(tip, 10.0 + i / 60)
        self.assertLessEqual(len(trail._particles), 640)
        frame, origin = trail.render(tip, 10.75)
        self.assertEqual(frame.shape, (trail._size, trail._size, 4))
        self.assertEqual(origin, (tip[0] - trail._half, tip[1] - trail._half))
        for p in trail._particles:
            age = 10.75 - p.born
            x, y = p.x + p.vx * age, p.y + p.vy * age
            self.assertLessEqual(np.hypot(x - tip[0], y - tip[1]), height * 4.15 + 1e-6)

    def test_high_load_is_capped_without_expanding_the_reused_crop(self):
        trail = pointer_particles.ParticleTrail(32)
        points = ((0, 0), (60, 0), (60, 60), (0, 60))
        trail.advance(points[0], 20.0)
        for i in range(30):
            trail.advance(points[(i + 1) % len(points)], 20.016 + i / 60)
        self.assertEqual(len(trail._particles), 640)
        before = trail._size
        frame, _ = trail.render(points[2], 20.516)
        self.assertEqual(trail._size, before)
        self.assertEqual(frame.shape, (before, before, 4))


if __name__ == "__main__":
    unittest.main()
