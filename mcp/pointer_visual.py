"""Small, off-screen-renderable foreground pointer graphics."""
from __future__ import annotations
import math
from functools import lru_cache
from typing import Any
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

CLICK_EFFECT_SECONDS = 0.20
_SUPERSAMPLE = 6
_CLICK = (138, 180, 248)


def pointer_metrics(cursor_height: int) -> dict[str, int]:
    nominal = max(8, int(cursor_height))
    scale = nominal / 32.0
    body_w, body_h = max(8, round(20 * scale)), max(10, round(24 * scale))
    click_d = max(12, round(46 * scale))
    pad = click_d // 2 + 2
    return {"nominal": nominal, "body_h": body_h, "body_w": body_w,
            "body_visible_h": body_h, "halo_d": 0, "frame_side": click_d,
            "burst_d": click_d, "pad": pad, "width": max(body_w, click_d) + 2 * pad,
            "height": max(body_h, click_d) + 2 * pad}


def _to_bgra(image: Image.Image) -> np.ndarray:
    rgba = np.asarray(image.convert("RGBA"), dtype=np.uint16)
    alpha = rgba[..., 3]
    out = np.empty((*alpha.shape, 4), dtype=np.uint8)
    out[..., 0] = ((rgba[..., 2] * alpha + 127) // 255).astype(np.uint8)
    out[..., 1] = ((rgba[..., 1] * alpha + 127) // 255).astype(np.uint8)
    out[..., 2] = ((rgba[..., 0] * alpha + 127) // 255).astype(np.uint8)
    out[..., 3] = alpha.astype(np.uint8)
    return out


@lru_cache(maxsize=8)
def _body(cursor_height: int) -> Image.Image:
    # Render the supplied transparent pointer artwork directly. Ignore the
    # transparent margin and the faint outer shadow when sizing the body.
    m = pointer_metrics(cursor_height)
    with Image.open(Path(__file__).with_name("pointer-plane.png")) as source:
        bounds = source.getchannel("A").point(lambda a: 255 if a >= 80 else 0).getbbox()
        art = source.crop(bounds).resize((m["body_w"], m["body_h"]), Image.Resampling.LANCZOS)
    image = Image.new("RGBA", (m["width"], m["height"]))
    image.paste(art, (m["pad"], m["pad"]))
    return image


@lru_cache(maxsize=8)
def _static(cursor_height: int) -> tuple[np.ndarray, tuple[int, int]]:
    pad = pointer_metrics(cursor_height)["pad"]
    return _to_bgra(_body(cursor_height)), (pad, pad)


@lru_cache(maxsize=8)
def _disk(cursor_height: int) -> Image.Image:
    m = pointer_metrics(cursor_height)
    ss = _SUPERSAMPLE
    image = Image.new("L", (m["width"]*ss, m["height"]*ss))
    radius = m["frame_side"] * ss / 2
    c = m["pad"] * ss
    ImageDraw.Draw(image).ellipse((c-radius, c-radius, c+radius-1, c+radius-1), fill=255)
    return image.resize((m["width"], m["height"]), Image.Resampling.LANCZOS)


def render_pointer_bgra(cursor_height: int, *, body_only: bool = False,
                         show_cursor: bool = True, show_body: bool | None = None,
                         elapsed: float = 0.0, click_elapsed: float | None = None,
                         velocity: tuple[float, float] = (0.0, 0.0),
                         trail_points: tuple[tuple[int, int], ...] = ()) -> tuple[np.ndarray, tuple[int, int]]:
    m = pointer_metrics(cursor_height)
    include_body = show_cursor if show_body is None else bool(show_body)
    if body_only:
        return _static(int(cursor_height))
    if click_elapsed is None and include_body:
        return _static(int(cursor_height))
    canvas = Image.new("RGBA", (m["width"], m["height"]))
    if click_elapsed is not None and 0 <= click_elapsed < CLICK_EFFECT_SECONDS:
        opacity = .65 * (1.0 - click_elapsed / CLICK_EFFECT_SECONDS)
        canvas = Image.new("RGBA", canvas.size, _CLICK)
        canvas.putalpha(_disk(cursor_height).point(lambda a: round(a * opacity)))
    if include_body:
        canvas.alpha_composite(_body(cursor_height))
    return _to_bgra(canvas), (m["pad"], m["pad"])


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
