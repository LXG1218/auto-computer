"""Small, off-screen-renderable visuals for foreground pointer feedback."""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter


CLICK_EFFECT_SECONDS = 0.45
MOVEMENT_EFFECT_SECONDS = 0.34
AURORA_CURSOR_GRADIENT = ((64, 213, 251), (52, 133, 244), (125, 111, 250))


def pointer_metrics(cursor_height: int) -> dict[str, int]:
    """Return physical-pixel sizes derived from the nominal system cursor height."""
    nominal = max(8, int(cursor_height))
    # At the fixed 32px reference, a 38px silhouette plus its outline is 40px tall.
    body_h = max(10, round(nominal * 38 / 32))
    body_visible_h = body_h + max(1, round(nominal / 16))
    body_w = round(body_h * 0.83)
    halo_d = round(nominal * 2.0)
    click_reference_h = max(10, round(nominal * 1.4))
    frame_side = max(6, round(click_reference_h * 0.525))
    burst_d = max(8, round(frame_side * math.sqrt(7.5 / math.pi)))
    pad = max(nominal, round(body_h * 0.8))
    return {"nominal": nominal, "body_h": body_h, "body_w": body_w, "body_visible_h": body_visible_h,
            "halo_d": halo_d, "frame_side": frame_side, "burst_d": burst_d,
            "pad": pad, "width": body_w + 2 * pad, "height": body_h + 2 * pad}


def _rgba_to_premul_bgra(img: Image.Image) -> np.ndarray:
    rgba = np.asarray(img.convert("RGBA"), dtype=np.uint16)
    a = rgba[..., 3]
    out = np.empty((*a.shape, 4), dtype=np.uint8)
    out[..., 0] = ((rgba[..., 2] * a + 127) // 255).astype(np.uint8)
    out[..., 1] = ((rgba[..., 1] * a + 127) // 255).astype(np.uint8)
    out[..., 2] = ((rgba[..., 0] * a + 127) // 255).astype(np.uint8)
    out[..., 3] = a.astype(np.uint8)
    return out


def _premul_bgra_to_rgba_image(frame: np.ndarray) -> Image.Image:
    src = frame.astype(np.uint16)
    alpha = src[..., 3]
    rgba = np.zeros((*alpha.shape, 4), dtype=np.uint8)
    for dst, channel in ((0, 2), (1, 1), (2, 0)):
        channel_f = np.divide(src[..., channel].astype(np.float32) * 255.0, alpha,
                              out=np.zeros_like(alpha, dtype=np.float32), where=alpha > 0)
        rgba[..., dst] = np.clip(channel_f, 0, 255).astype(np.uint8)
    rgba[..., 3] = alpha.astype(np.uint8)
    return Image.fromarray(rgba, "RGBA")


def render_pointer_bgra(
    cursor_height: int,
    *,
    body_only: bool = False,
    show_cursor: bool = True,
    show_body: bool | None = None,
    elapsed: float = 0.0,
    click_elapsed: float | None = None,
    velocity: tuple[float, float] = (0.0, 0.0),
    trail_points: tuple[tuple[int, int], ...] = (),
) -> tuple[np.ndarray, tuple[int, int]]:
    """Render one compact pointer layer and return (premultiplied BGRA, tip offset).

    ``show_body=False`` keeps the halo and movement effects while omitting the
    arrow body, for overlays used alongside a native pointer. ``None`` preserves
    the historical ``show_cursor`` behavior.
    """
    body_visible = show_cursor if show_body is None else bool(show_body)
    if body_only:
        cached = _render_static_pointer_bgra(int(cursor_height), True, body_only=True)
        return cached[0], cached[1]
    if not show_cursor and click_elapsed is not None:
        bucket = min(round(CLICK_EFFECT_SECONDS * 60.0),
                     max(0, round(max(0.0, click_elapsed) * 60.0)))
        return _render_click_bucket(int(cursor_height), bucket)
    if show_cursor and click_elapsed is None:
        points = _normalize_trail_points(trail_points, cursor_height)
        if elapsed < MOVEMENT_EFFECT_SECONDS and (math.hypot(*velocity) > 1.2 or points):
            angle = math.atan2(velocity[1], velocity[0])
            direction = round(angle * 16.0 / (2.0 * math.pi)) % 16
            quantized_angle = direction * (2.0 * math.pi / 16.0)
            unit_velocity = (round(math.cos(quantized_angle), 4), round(math.sin(quantized_angle), 4))
            return _render_movement_bgra(int(cursor_height), unit_velocity, points,
                                         min(round(MOVEMENT_EFFECT_SECONDS * 60.0),
                                             max(0, round(elapsed * 60.0))), body_visible)
        if math.hypot(*velocity) > 1.2 or points:
            return _render_static_pointer_bgra(int(cursor_height), body_visible)
    static = show_cursor and click_elapsed is None and velocity == (0.0, 0.0)
    if static:
        cached = _render_static_pointer_bgra(int(cursor_height), body_visible)
        return cached[0], cached[1]
    return _render_pointer_frame(cursor_height, show_cursor=show_cursor, show_body=body_visible,
                                 elapsed=elapsed, click_elapsed=click_elapsed, velocity=velocity)


@lru_cache(maxsize=16)
def _render_static_pointer_bgra(
    cursor_height: int, show_body: bool = True, *, body_only: bool = False
) -> tuple[np.ndarray, tuple[int, int]]:
    return _render_pointer_frame(cursor_height, show_body=show_body, body_only=body_only)


@lru_cache(maxsize=32)
def _render_click_bucket(cursor_height: int, bucket: int) -> tuple[np.ndarray, tuple[int, int]]:
    """Rasterize one of the 60 Hz click frames at final resolution, then reuse it."""
    m = pointer_metrics(cursor_height)
    w, h, pad = m["width"], m["height"], m["pad"]
    ss = 3
    image = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    if bucket >= round(CLICK_EFFECT_SECONDS * 60.0):
        return _rgba_to_premul_bgra(image), (pad, pad)
    t = bucket / 60.0
    life = _click_life(t)
    side = m["frame_side"]
    radius = side * 0.5
    cx, cy = pad * ss, pad * ss
    l, r = round(cx-radius*ss), round(cx+radius*ss)
    top, bot = round(cy-radius*ss), round(cy+radius*ss)
    arm = max(2 * ss, round(side * 0.28 * ss))
    d = ImageDraw.Draw(image, "RGBA")
    color = (68, 227, 255, round(245 * life))
    for x1, y1, x2, y2 in ((l, top, l+arm, top), (l, top, l, top+arm),
                            (r, top, r-arm, top), (r, top, r, top+arm),
                            (l, bot, l+arm, bot), (l, bot, l, bot-arm),
                            (r, bot, r-arm, bot), (r, bot, r, bot-arm)):
        d.line((x1, y1, x2, y2), fill=color, width=ss)
    burst_r = side * math.sqrt(1.875 / math.pi) * min(1.0, t / 0.075) * ss
    spark_life = _click_life(t)
    if burst_r > 0 and spark_life > 0:
        for i in range(112):
            angle = (i * 2.3999632297) % (2 * math.pi)
            radial = burst_r * (((i * 29) % 112) / 111) ** .72
            size = .18 + ((i * 17) % 112) / 111 * .34
            highlight = i % 13 == 0
            if highlight:
                size = .70 + (i % 3) * .07
            pr = max(1, round(size * ss))
            px, py = round(cx + math.cos(angle) * radial), round(cy + math.sin(angle) * radial)
            colors = ((167, 250, 255), (99, 211, 255), (171, 163, 255))
            alpha = round((180 if highlight else 112) * spark_life)
            d.ellipse((px-pr, py-pr, px+pr, py+pr), fill=(*colors[i % 3], alpha))
        d.ellipse((cx-ss, cy-ss, cx+ss, cy+ss), fill=(183, 252, 255, round(148 * spark_life)))
    image = image.resize((w, h), Image.Resampling.LANCZOS)
    return _rgba_to_premul_bgra(image), (pad, pad)


def _click_life(elapsed: float) -> float:
    """Hold a bright click mark briefly, then decay smoothly over 450 ms."""
    if elapsed < 0.12:
        return 1.0
    return max(0.0, (1.0 - (elapsed - 0.12) / (CLICK_EFFECT_SECONDS - 0.12)) ** 0.45)


@lru_cache(maxsize=24)
def _render_movement_bgra(
    cursor_height: int, velocity: tuple[float, float], trail_points: tuple[tuple[int, int], ...],
    age_bucket: int, show_body: bool = True
) -> tuple[np.ndarray, tuple[int, int]]:
    """Render a bounded, cached star ribbon in a frame sized for its real trail."""
    m = pointer_metrics(cursor_height)
    base, _ = _render_static_pointer_bgra(cursor_height, show_body)
    vx, vy = velocity
    speed = math.hypot(vx, vy)
    ux, uy = (vx / speed, vy / speed) if speed > 1e-6 else (1.0, 0.0)
    life = max(0.0, 1.0 - age_bucket / 60.0 / MOVEMENT_EFFECT_SECONDS)
    body_h = float(m["body_h"])
    start = np.array([m["body_w"] * .52, body_h * .73], dtype=np.float64)

    # Downward motion would send actual history back through the arrow. Give it
    # a clear rear-side exit first, then follow a shallow, long arc to the right.
    if uy > .60 or not trail_points:
        if uy > .60:
            end = start + np.array([body_h * 3.8, body_h * .12])
            c1 = start + np.array([body_h * .48, 0.0])
            c2 = end + np.array([-body_h * .72, -body_h * .16])
        else:
            back = np.array([-ux, -uy], dtype=np.float64)
            lateral = np.array([-back[1], back[0]], dtype=np.float64)
            desired = body_h * 3.8
            raw_end = start + back * desired
            if raw_end[1] < body_h * .12:
                # Use the clear horizontal rear side once the trail reaches the
                # hotspot ceiling, preserving length without crossing the cursor.
                vertical = max(0.0, start[1] - body_h * .12)
                side_amount = math.sqrt(max(0.0, desired * desired - vertical * vertical))
                sign = -1.0 if ux > .05 else 1.0
                end = np.array([start[0] + sign * side_amount, body_h * .12])
                c1 = start + np.array([sign * body_h * .55, 0.0])
                c2 = end - np.array([sign * body_h * .75, 0.0])
            else:
                end = raw_end + lateral * body_h * .24
                c1 = start + lateral * body_h * .50
                c2 = end - back * body_h * .55
        ctrl = (start, c1, c2, end)
        def bezier(t: float) -> np.ndarray:
            a, b, c, d = ctrl
            q = 1.0 - t
            return q*q*q*a + 3*q*q*t*b + 3*q*t*t*c + t*t*t*d
        path = [bezier(i / 96) for i in range(97)]
    else:
        # Translate the newest observed position onto the tail notch, retaining
        # the measured curvature and spacing of all older samples.
        first = np.asarray(trail_points[0], dtype=np.float64)
        path = [start + (np.asarray(point, dtype=np.float64) - first)
                for point in trail_points]
        if len(path) == 1:
            path.append(path[0] + np.array([-ux, -uy]) * body_h)
        lengths = [float(np.linalg.norm(b-a)) for a, b in zip(path, path[1:])]
        total = sum(lengths)
        if total < body_h * 3.5:
            direction = path[-1] - path[-2]
            norm = float(np.linalg.norm(direction))
            direction = direction / norm if norm > 1e-6 else np.array([-ux, -uy])
            path.append(path[-1] + direction * (body_h * 3.8 - total))
        # Keep work and the returned frame within a few cursor heights.
        clipped = [path[0]]
        walked = 0.0
        for point in path[1:]:
            delta = point - clipped[-1]
            length = float(np.linalg.norm(delta))
            remaining = body_h * 4.2 - walked
            if remaining <= 0:
                break
            if length > remaining:
                clipped.append(clipped[-1] + delta * (remaining / max(length, 1e-6)))
                break
            clipped.append(point)
            walked += length
        path = clipped

    # Resample by arc length so width and particles remain even on curved history.
    cumulative = [0.0]
    for a, b in zip(path, path[1:]):
        cumulative.append(cumulative[-1] + float(np.linalg.norm(b-a)))
    total = max(cumulative[-1], 1e-6)
    sample_count = min(120, max(48, round(total * .55)))
    sampled = []
    segment = 0
    for i in range(sample_count + 1):
        distance = total * i / sample_count
        while segment + 1 < len(cumulative)-1 and cumulative[segment+1] < distance:
            segment += 1
        span = max(1e-6, cumulative[segment+1] - cumulative[segment])
        f = (distance - cumulative[segment]) / span
        sampled.append(path[segment] * (1.0-f) + path[segment+1] * f)

    # Build only the pixels touched by the pointer and ribbon, with a modest 2x
    # sampling grid. The hotspot offset is returned for precise overlay placement.
    pad = max(5, round(m["nominal"] * .18))
    coords = np.asarray(sampled)
    min_x = min(-m["pad"], float(coords[:, 0].min()) - m["nominal"] * .72)
    min_y = min(-m["pad"], float(coords[:, 1].min()) - m["nominal"] * .72)
    max_x = max(m["width"] - m["pad"], float(coords[:, 0].max()) + m["nominal"] * .72)
    max_y = max(m["height"] - m["pad"], float(coords[:, 1].max()) + m["nominal"] * .72)
    left, top = math.floor(min_x - pad), math.floor(min_y - pad)
    width, height = math.ceil(max_x + pad - left), math.ceil(max_y + pad - top)
    hotspot = (-left, -top)
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    image.alpha_composite(_premul_bgra_to_rgba_image(base),
                          (hotspot[0] - m["pad"], hotspot[1] - m["pad"]))
    ss = 2
    trail = Image.new("RGBA", (width*ss, height*ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(trail, "RGBA")
    points = [(round((hotspot[0] + p[0]) * ss), round((hotspot[1] + p[1]) * ss))
              for p in sampled]
    glow = Image.new("L", trail.size, 0)
    gd = ImageDraw.Draw(glow)
    plume = Image.new("RGBA", trail.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(plume, "RGBA")
    core = Image.new("RGBA", trail.size, (0, 0, 0, 0))
    cd = ImageDraw.Draw(core, "RGBA")
    for j, (p0, p1) in enumerate(zip(points, points[1:])):
        t = (j + .5) / (len(points) - 1)
        taper = (1.0 - t) ** .72
        glow_w = max(1, round(m["nominal"] * ss * (.60 * taper + .035)))
        plume_w = max(1, round(m["nominal"] * ss * (.32 * taper + .025)))
        core_w = max(1, round(m["nominal"] * ss * (.14 * taper + .015)))
        distance_fade = (1.0 - t) ** .72
        gd.line((p0, p1), fill=round(235 * distance_fade), width=glow_w)
        if t < .52:
            f = t / .52
            c0, c1 = (112, 242, 255), (67, 144, 255)
        else:
            f = (t - .52) / .48
            c0, c1 = (67, 144, 255), (151, 120, 255)
        color = tuple(round(c0[k]*(1-f) + c1[k]*f) for k in range(3))
        alpha = life * distance_fade
        pd.line((p0, p1), fill=(*color, round(200 * alpha)), width=plume_w)
        cd.line((p0, p1), fill=(*color, round((250 if t < .10 else 214) * alpha)), width=core_w)
    glow = glow.filter(ImageFilter.GaussianBlur(max(1.0, ss * 1.5)))
    glow_layer = Image.new("RGBA", trail.size, (57, 115, 255, 0))
    glow_layer.putalpha(glow.point(lambda a: round(a * life * .42)))
    trail.alpha_composite(glow_layer)
    trail.alpha_composite(plume)
    trail.alpha_composite(core)

    # Individually fine stars carry the same cyan-blue-iris-violet progression.
    star_count = round(190 * life)
    for i in range(star_count):
        t = ((i * 73 + 19) % 997) / 996.0
        index = min(len(sampled)-2, round(t * (len(sampled)-1)))
        p = sampled[index].copy()
        tangent = sampled[index+1] - sampled[index]
        norm = max(1e-6, float(np.linalg.norm(tangent)))
        normal = np.array([-tangent[1], tangent[0]]) / norm
        p += normal * ((((i * 47 + 11) % 101) / 100.0 - .5) * m["nominal"] * .48)
        radius = .22 + ((i * 29) % 101) / 100.0 * .34
        alpha = round((170 if i % 19 == 0 else 116) * (1-t)**.72 * life)
        color = ((161, 251, 255), (112, 211, 255), (175, 164, 255))[i % 3]
        px, py = round((hotspot[0] + p[0]) * ss), round((hotspot[1] + p[1]) * ss)
        pr = max(1, round(radius * ss))
        draw.ellipse((px-pr, py-pr, px+pr, py+pr), fill=(*color, alpha))

    # Leave a pinprick at the notch, while removing any ribbon that crosses the
    # arrow body. Downward movement exits along its unobstructed rear side.
    allowed = Image.new("L", trail.size, 255)
    ad = ImageDraw.Draw(allowed)
    bw, bh = m["body_w"], m["body_h"]
    polygon = ((0.0, 0.0), (bw*.20, bh), (bw*.52, bh*.73), (bw, bh*.70))
    ad.polygon([(round((hotspot[0]+x)*ss), round((hotspot[1]+y)*ss)) for x,y in polygon], fill=0)
    nx, ny = round((hotspot[0]+start[0])*ss), round((hotspot[1]+start[1])*ss)
    nr = max(1, round(m["nominal"] * .055 * ss))
    ad.ellipse((nx-nr, ny-nr, nx+nr, ny+nr), fill=255)
    trail.putalpha(ImageChops.multiply(trail.getchannel("A"), allowed))
    image.alpha_composite(trail.resize(image.size, Image.Resampling.LANCZOS))
    return _rgba_to_premul_bgra(image), hotspot


def _normalize_trail_points(points: Any, cursor_height: int) -> tuple[tuple[int, int], ...]:
    """Accept at most twelve finite, bounded newest-to-oldest cursor offsets."""
    if not isinstance(points, (tuple, list)):
        return ()
    limit = pointer_metrics(cursor_height)["body_h"] * 4.2
    normalized = []
    for point in points[:12]:
        if not isinstance(point, (tuple, list)) or len(point) != 2:
            continue
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not math.isfinite(float(v)) for v in point):
            continue
        x, y = map(float, point)
        if x == 0.0 and y == 0.0:
            continue
        distance = math.hypot(x, y)
        if distance > limit:
            x, y = x * limit / distance, y * limit / distance
        normalized.append((round(x), round(y)))
    return tuple(normalized)


def _render_pointer_frame(
    cursor_height: int,
    *,
    body_only: bool = False,
    show_cursor: bool = True,
    show_body: bool = True,
    elapsed: float = 0.0,
    click_elapsed: float | None = None,
    velocity: tuple[float, float] = (0.0, 0.0),
) -> tuple[np.ndarray, tuple[int, int]]:
    m = pointer_metrics(cursor_height)
    ss = 3
    w, h, pad = m["width"], m["height"], m["pad"]
    img = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    sx = lambda x: int(round(x * ss))
    ox, oy = pad, pad

    if body_only:
        _draw_pointer_body(img, m, sx, ox, oy)
    elif show_cursor:
        vx, vy = velocity
        speed = math.hypot(vx, vy)
        use_cached_body = speed > 1.2 and elapsed < MOVEMENT_EFFECT_SECONDS
        if use_cached_body:
            cached, _ = _render_static_pointer_bgra(cursor_height, show_body)
            img = _premul_bgra_to_rgba_image(cached).resize((w * ss, h * ss), Image.Resampling.LANCZOS)
            d = ImageDraw.Draw(img, "RGBA")
        else:
            # Soft, localized blue-violet halo (diameter is 2x nominal cursor height).
            halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
            hd = ImageDraw.Draw(halo, "RGBA")
            radius = m["halo_d"] * ss / 2
            cx, cy = sx(ox + m["body_w"] * 0.37), sx(oy + m["body_h"] * 0.40)
            hd.ellipse((round(cx-radius), round(cy-radius), round(cx+radius), round(cy+radius)), fill=(45, 132, 255, 54))
            halo = halo.filter(ImageFilter.GaussianBlur(max(1.5, m["nominal"] * ss * 0.20)))
            img.alpha_composite(halo)
            d = ImageDraw.Draw(img, "RGBA")

        # Movement dust trails behind the true movement vector; fixed seed per frame.
        trail_age = max(0.0, min(1.0, elapsed / MOVEMENT_EFFECT_SECONDS))
        if speed > 1.2 and elapsed < MOVEMENT_EFFECT_SECONDS:
            trail = Image.new("RGBA", img.size, (0, 0, 0, 0))
            trail_draw = ImageDraw.Draw(trail, "RGBA")
            ux, uy = vx / speed, vy / speed
            back_x, back_y = -ux, -uy
            count = max(0, round(24 * (1.0 - trail_age)))
            seed = int((ox * 31 + oy * 17 + elapsed * 10000) % 65521)
            rng = np.random.default_rng(seed)
            for i in range(count):
                distance = m["body_h"] * (0.18 + float(rng.random()) * 0.95)
                spread = (float(rng.random()) - 0.5) * m["body_h"] * 0.38
                px = sx(ox + m["body_w"] * 0.14 + back_x * distance - uy * spread)
                py = sx(oy + m["body_h"] * 0.12 + back_y * distance + ux * spread)
                pr = max(1, sx(m["nominal"] * (0.018 + float(rng.random()) * 0.035)))
                alpha = round(150 * max(0.0, 1.0 - trail_age))
                trail_draw.ellipse((px-pr, py-pr, px+pr, py+pr), fill=(90, 205, 255, alpha))
            img.alpha_composite(trail)

        # The trail is already clipped against the body and forward zone.
        if show_body and not use_cached_body:
            _draw_pointer_body(img, m, sx, ox, oy)

    if click_elapsed is not None and 0 <= click_elapsed < CLICK_EFFECT_SECONDS:
        t = click_elapsed
        life = _click_life(t)
        side = m["frame_side"]
        radius = side * 0.5
        cx, cy = sx(ox), sx(oy)
        l, r = cx - sx(radius), cx + sx(radius)
        top, bot = cy - sx(radius), cy + sx(radius)
        arm = max(ss * 2, sx(side * 0.28))
        alpha = round(245 * life)
        color = (68, 227, 255, alpha)
        width = max(1, ss)
        for x1, y1, x2, y2 in ((l, top, l+arm, top), (l, top, l, top+arm),
                                (r, top, r-arm, top), (r, top, r, top+arm),
                                (l, bot, l+arm, bot), (l, bot, l, bot-arm),
                                (r, bot, r-arm, bot), (r, bot, r, bot-arm)):
            d.line((x1, y1, x2, y2), fill=color, width=width)
        # A short particle burst expands from the exact tip, peaking near 60 ms.
        burst_r = sx(side * math.sqrt(1.875 / math.pi) * min(1.0, t / 0.075))
        spark_life = _click_life(t)
        if burst_r > 0 and spark_life > 0:
            for i in range(112):
                angle = (i * 2.3999632297) % (2 * math.pi)
                radial = burst_r * (((i * 29) % 112) / 111) ** .72
                size = .18 + ((i * 17) % 112) / 111 * .34
                highlight = i % 13 == 0
                if highlight:
                    size = .70 + (i % 3) * .07
                pr = max(1, round(size * ss))
                px, py = round(cx + math.cos(angle) * radial), round(cy + math.sin(angle) * radial)
                colors = ((167, 250, 255), (99, 211, 255), (171, 163, 255))
                alpha = round((180 if highlight else 112) * spark_life)
                d.ellipse((px-pr, py-pr, px+pr, py+pr), fill=(*colors[i % 3], alpha))
            d.ellipse((cx-ss, cy-ss, cx+ss, cy+ss), fill=(183, 252, 255, round(148 * spark_life)))

    # Supersample once; all runtime surfaces are only a few cursor widths across.
    img = img.resize((w, h), Image.Resampling.LANCZOS)
    return _rgba_to_premul_bgra(img), (pad, pad)


def _draw_pointer_body(img: Image.Image, m: dict[str, int], sx: Any, ox: float, oy: float) -> None:
    # Upper-left Windows arrow profile with a cyan-to-blue-to-iris finish.
    ss = 3
    d = ImageDraw.Draw(img, "RGBA")
    bw, bh = m["body_w"], m["body_h"]
    p = [(ox, oy), (ox + bw * .20, oy + bh), (ox + bw * .52, oy + bh * .73),
         (ox + bw, oy + bh * .70)]
    pp = [(sx(x), sx(y)) for x, y in p]
    body_mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(body_mask).polygon(pp, fill=255)
    hh, ww = img.height, img.width
    gy, gx = np.mgrid[0:hh, 0:ww].astype(np.float32)
    x_fraction = (gx - sx(ox)) / (bw * ss)
    y_fraction = (gy - sx(oy)) / (bh * ss)
    blend = np.clip(x_fraction * .70 + y_fraction * .43, 0.0, 1.0)
    colors = np.asarray(AURORA_CURSOR_GRADIENT, dtype=np.float32)
    segment = np.minimum((blend * 2).astype(np.int32), 1)
    fraction = blend * 2 - segment
    rgb = colors[segment] * (1.0 - fraction[..., None]) + colors[segment + 1] * fraction[..., None]
    grad = np.empty((hh, ww, 4), dtype=np.uint8)
    grad[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    grad[..., 3] = 244
    body = Image.fromarray(grad, "RGBA")
    body.putalpha(body_mask)
    img.alpha_composite(body)
    d = ImageDraw.Draw(img, "RGBA")
    outline = [(63, 213, 255), (48, 133, 246), (106, 125, 255), (137, 119, 255)]
    width = max(2, sx(m["nominal"] * .09))
    for i in range(4):
        start, end = pp[i], pp[(i + 1) % 4]
        c0, c1 = outline[i], outline[(i + 1) % 4]
        steps = max(1, int(math.hypot(end[0]-start[0], end[1]-start[1]) / (2*ss)))
        for j in range(steps):
            t0, t1 = j / steps, (j + 1) / steps
            a = tuple(round(c0[k] * (1-t0) + c1[k] * t0) for k in range(3))
            d.line((round(start[0]*(1-t0)+end[0]*t0), round(start[1]*(1-t0)+end[1]*t0),
                    round(start[0]*(1-t1)+end[0]*t1), round(start[1]*(1-t1)+end[1]*t1)), fill=(*a,255), width=width)
    facet = [(sx(ox + bw*.07), sx(oy + bh*.08)), (sx(ox + bw*.22), sx(oy + bh*.86)),
             (sx(ox + bw*.46), sx(oy + bh*.65))]
    glass = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glass, "RGBA")
    gd.polygon(facet, fill=(166, 225, 255, 92))
    gd.line((facet[0], facet[1], facet[2]), fill=(195, 238, 255, 155), width=max(1, ss))
    img.alpha_composite(glass)


def pointer_json_state(payload: Any) -> dict[str, Any]:
    """Normalize bounded producer state; malformed entries are ignored."""
    if not isinstance(payload, dict):
        return {"active": None, "click": None, "click_id": 0,
                "click_events": [], "finished": False, "human": None}

    def point(value: Any) -> tuple[int, int] | None:
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value):
            return None
        if not all(math.isfinite(float(v)) and abs(float(v)) < 100_000_000 for v in value):
            return None
        return round(value[0]), round(value[1])

    click_id = payload.get("click_id", 0)
    if isinstance(click_id, bool) or not isinstance(click_id, int):
        click_id = 0
    raw_human = payload.get("human")
    human = None
    if isinstance(raw_human, dict):
        human_point = point(raw_human.get("point"))
        human_kind = raw_human.get("kind")
        if human_point is not None and isinstance(human_kind, str):
            human = {"kind": human_kind[:32], "point": human_point}
    click_events = []
    raw_click_events = payload.get("click_events", [])
    if isinstance(raw_click_events, list):
        for event in raw_click_events[-50:]:
            if not isinstance(event, (list, tuple)) or len(event) != 4:
                continue
            event_id, x, y, timestamp = event
            event_point = point((x, y))
            if (isinstance(event_id, bool) or not isinstance(event_id, int) or event_id < 0
                    or event_point is None or isinstance(timestamp, bool)
                    or not isinstance(timestamp, (int, float))
                    or not math.isfinite(float(timestamp)) or abs(float(timestamp)) >= 100_000_000):
                continue
            click_events.append((event_id, event_point, float(timestamp)))
    return {"active": point(payload.get("active")),
            "click": point(payload.get("click")), "click_id": max(0, click_id),
            "click_events": click_events,
            "finished": payload.get("finished") is True, "human": human}
