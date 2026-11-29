"""World-space particles emitted by pointer motion.

Particles are born along the pointer's observed path and keep their own desktop
coordinates.  This module deliberately does not draw a synthetic path between
the pointer and an older point; the visible wake consists of discrete sparks
and a restrained diffuse glow around those sparks.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

try:  # package import in the app, flat import in installed helpers and tests
    from .pointer_visual import AURORA_CURSOR_GRADIENT, pointer_metrics
except ImportError:  # pragma: no cover - import style depends on the launcher
    from pointer_visual import AURORA_CURSOR_GRADIENT, pointer_metrics


TRAIL_WIDTH_RATIO = 0.60
PARTICLE_LIFETIME_SECONDS = 0.42
_MAX_PARTICLES = 640
_MAX_EMIT_PER_FRAME = 72
_EMIT_SPACING_PX = 0.52
_HISTORY_LIMIT_H = 4.15
_JUMP_LIMIT_H = 2.4


@dataclass(slots=True)
class _Particle:
    x: float
    y: float
    vx: float
    vy: float
    born: float
    radius: float
    alpha: float
    color: tuple[int, int, int]


def _premul_bgra(rgba: Image.Image) -> np.ndarray:
    src = np.asarray(rgba.convert("RGBA"), dtype=np.uint16)
    alpha = src[..., 3]
    out = np.empty((*alpha.shape, 4), dtype=np.uint8)
    out[..., 0] = ((src[..., 2] * alpha + 127) // 255).astype(np.uint8)
    out[..., 1] = ((src[..., 1] * alpha + 127) // 255).astype(np.uint8)
    out[..., 2] = ((src[..., 0] * alpha + 127) // 255).astype(np.uint8)
    out[..., 3] = alpha.astype(np.uint8)
    return out


def _gradient(position: float) -> tuple[int, int, int]:
    """Aurora gradient from the newest cyan sparks through blue to iris."""
    stops = AURORA_CURSOR_GRADIENT
    t = min(1.0, max(0.0, position)) * 2.0
    i = min(1, int(t))
    f = t - i
    return tuple(round(stops[i][c] * (1.0 - f) + stops[i + 1][c] * f)
                 for c in range(3))


def _inside_polygon(x: float, y: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    j = len(polygon) - 1
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            crossing = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < crossing:
                inside = not inside
        j = i
    return inside


class ParticleTrail:
    """Bounded particle wake driven by absolute desktop pointer samples.

    Call ``advance`` once per pointer frame, then ``render`` with the current
    tip.  The render result is premultiplied BGRA plus its absolute desktop
    top-left origin.  The returned transparent canvas has a fixed size for this
    cursor height, so an overlay can reuse its native window between frames.
    """

    def __init__(self, cursor_height: int = 32):
        self.cursor_height = max(8, int(cursor_height))
        metrics = pointer_metrics(self.cursor_height)
        self._body_h = float(metrics["body_h"])
        self._body_w = float(metrics["body_w"])
        # The cursor's visible outline can be taller than its geometric body.
        self._visible_h = float(metrics.get("body_visible_h", metrics["body_h"]))
        self._sigma = self._visible_h * TRAIL_WIDTH_RATIO / 4.6
        self._half = math.ceil(self._body_h * (_HISTORY_LIMIT_H + 0.55))
        self._size = self._half * 2 + 1
        self._particles: list[_Particle] = []
        self._last_tip: tuple[int, int] | None = None
        self._last_time: float | None = None
        self._rng = random.Random(0x5A17D057 + self.cursor_height)

    @property
    def has_particles(self) -> bool:
        """Whether any particles remain before the next time-based prune."""
        return bool(self._particles)

    def clear(self) -> None:
        self._particles.clear()
        self._last_tip = None
        self._last_time = None

    def advance(self, tip: tuple[int, int] | None, now: float) -> None:
        """Sample an absolute desktop tip and emit only along observed motion."""
        if tip is None:
            self.clear()
            return
        point = (int(tip[0]), int(tip[1]))
        timestamp = float(now)
        if not math.isfinite(timestamp):
            return

        self._prune(timestamp, point)
        previous, previous_time = self._last_tip, self._last_time
        self._last_tip, self._last_time = point, timestamp
        if previous is None or previous_time is None:
            return
        dt = timestamp - previous_time
        dx, dy = point[0] - previous[0], point[1] - previous[1]
        distance = math.hypot(dx, dy)
        if dt <= 0.0:
            if dt < 0.0:
                self._particles.clear()
            return
        if dt > 0.35:
            self._particles.clear()
            return
        if distance > self._body_h * _JUMP_LIMIT_H:
            # A teleport, monitor transition, or dropped sample must not bridge
            # unrelated desktop locations with an invented wake.
            self._particles.clear()
            return
        if distance < 0.75:
            return

        # Geometry supplies the real rear notch, while the motion segment itself
        # remains the only source of particle positions.
        notch = (self._body_w * 0.52, self._body_h * 0.73)
        count = min(_MAX_EMIT_PER_FRAME, max(1, math.ceil(distance / _EMIT_SPACING_PX)))
        ux, uy = dx / distance, dy / distance
        nx, ny = -uy, ux
        for i in range(count):
            f = (i + self._rng.random()) / count
            lateral = self._rng.gauss(0.0, self._sigma * 0.92)
            x = previous[0] + notch[0] + dx * f + nx * lateral
            y = previous[1] + notch[1] + dy * f + ny * lateral
            drift = self._rng.uniform(5.0, 23.0)
            jitter = self._rng.uniform(-8.0, 8.0)
            vx = -ux * drift + nx * jitter
            vy = -uy * drift + ny * jitter
            accent = self._rng.random() < 0.065
            color_position = 1.0 - f
            self._particles.append(_Particle(
                x=x, y=y, vx=vx, vy=vy, born=timestamp,
                radius=self._rng.uniform(1.20, 1.58) if accent else self._rng.uniform(0.32, 0.87),
                alpha=self._rng.uniform(0.72, 1.0) if accent else self._rng.uniform(0.48, 0.94),
                color=_gradient(color_position),
            ))
        if len(self._particles) > _MAX_PARTICLES:
            del self._particles[:-_MAX_PARTICLES]

    def render(self, tip: tuple[int, int], now: float) -> tuple[np.ndarray, tuple[int, int]] | None:
        """Rasterize live sparks into a fixed crop and return (BGRA, origin)."""
        point = (int(tip[0]), int(tip[1]))
        timestamp = float(now)
        if not math.isfinite(timestamp):
            return None
        self._prune(timestamp, point)
        if not self._particles:
            return None

        left, top = point[0] - self._half, point[1] - self._half
        glow = Image.new("L", (self._size, self._size), 0)
        core = Image.new("RGBA", (self._size, self._size), (0, 0, 0, 0))
        gd, cd = ImageDraw.Draw(glow), ImageDraw.Draw(core, "RGBA")
        elapsed_cap = PARTICLE_LIFETIME_SECONDS
        nozzle = (point[0] + self._body_w * 0.52, point[1] + self._body_h * 0.73)
        body = ((point[0], point[1]),
                (point[0] + self._body_w * 0.20, point[1] + self._body_h),
                nozzle,
                (point[0] + self._body_w, point[1] + self._body_h * 0.70))
        for p in self._particles:
            age = max(0.0, timestamp - p.born)
            life = max(0.0, 1.0 - age / elapsed_cap)
            # A gentle power curve avoids an abrupt disappearance at the end.
            fade = life * (0.66 + 0.34 * life) * p.alpha
            x = p.x + p.vx * age - left
            y = p.y + p.vy * age - top
            if x < -5 or y < -5 or x > self._size + 5 or y > self._size + 5:
                continue
            world_x, world_y = x + left, y + top
            if (_inside_polygon(world_x, world_y, body)
                    and math.hypot(world_x - nozzle[0], world_y - nozzle[1]) > self._body_h * 0.13):
                continue
            color = p.color
            r = p.radius
            radius = max(0, round(r))
            px, py = round(x), round(y)
            if radius == 0:
                cd.point((px, py), fill=(*color, round(240 * fade)))
            else:
                cd.ellipse((px-radius, py-radius, px+radius, py+radius),
                           fill=(*color, round(235 * fade)))
            haze_r = max(1, round(self._sigma * 0.72))
            gd.ellipse((px-haze_r, py-haze_r, px+haze_r, py+haze_r),
                       fill=round(104 * fade))

        # Soft spots around the sparks produce a diffuse band without drawing a
        # solid stroke or pasted ribbon between the current cursor and the past.
        glow = glow.filter(ImageFilter.GaussianBlur(max(1.0, self._sigma * 0.56)))
        haze = Image.new("RGBA", (self._size, self._size), (58, 143, 250, 0))
        haze.putalpha(glow.point(lambda value: round(value * 0.42)))
        haze.alpha_composite(core)
        # Keep the live arrow silhouette clear while allowing the nozzle itself
        # to glow where the real particles emerge from its rear notch.
        body_mask = Image.new("L", (self._size, self._size), 0)
        mask_draw = ImageDraw.Draw(body_mask)
        polygon = [(round(x - left), round(y - top)) for x, y in body]
        mask_draw.polygon(polygon, fill=255)
        nozzle_x, nozzle_y = nozzle[0] - left, nozzle[1] - top
        keep = max(2, round(self._body_h * 0.13))
        mask_draw.ellipse((round(nozzle_x - keep), round(nozzle_y - keep),
                           round(nozzle_x + keep), round(nozzle_y + keep)), fill=0)
        alpha = haze.getchannel("A")
        alpha.paste(0, mask=body_mask)
        haze.putalpha(alpha)
        return _premul_bgra(haze), (left, top)

    def _prune(self, now: float, tip: tuple[int, int]) -> None:
        limit = self._body_h * _HISTORY_LIMIT_H
        max_age = PARTICLE_LIFETIME_SECONDS
        kept = []
        for p in self._particles:
            age = now - p.born
            if age < 0 or age >= max_age - 1e-9:
                continue
            x = p.x + p.vx * age
            y = p.y + p.vy * age
            if math.hypot(x - tip[0], y - tip[1]) <= limit:
                kept.append(p)
        self._particles = kept
