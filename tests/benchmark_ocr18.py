"""Standalone Windows OCR benchmark using an in-memory synthetic image only."""
from __future__ import annotations

import json
from pathlib import Path
import statistics
import sys
import time
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skill" / "auto-computer" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import win_uia_worker
import window_ocr


WIDTH, HEIGHT = 1000, 560
REGION = [245, 180, 510, 150]
KEYWORDS = ["TARGET"]
EXPECTED_LABEL = "TARGET CODE 7319"
TRIALS = 3


def build_image():
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)
    fonts = Path(r"C:\Windows\Fonts")
    font_path = next((fonts / name for name in ("segoeui.ttf", "arial.ttf", "calibri.ttf") if (fonts / name).is_file()), None)
    if font_path is None:
        raise RuntimeError("No local Windows font file was found")
    font = ImageFont.truetype(str(font_path), 46)
    small = ImageFont.truetype(str(font_path), 31)
    draw.text((38, 42), "HEADER SAMPLE 2026", fill="black", font=font)
    draw.text((300, 214), EXPECTED_LABEL, fill="black", font=font)
    draw.text((45, 440), "FOOTER REFERENCE 1842", fill="black", font=small)
    draw.text((610, 86), "SECONDARY CONTENT", fill="black", font=small)
    return image


def measure(image, region=None):
    # Only window acquisition is simulated. Each image-to-text operation calls
    # the real installed Windows OCR engine through window_ocr.ocr_pil_image.
    def capture(_hwnd, prefer_bitblt=True):
        return {"left": 0, "top": 0, "width": WIDTH, "height": HEIGHT,
                "method": "synthetic-memory-image", "image": image}
    def region_ocr(cropped, *, scale=2.0, enhance=True):
        return window_ocr.ocr_pil_image(cropped, scale=scale, enhance=enhance, language_tag="en-US")

    started = time.perf_counter()
    with mock.patch.object(win_uia_worker, "_capture_window_image", side_effect=capture), \
         mock.patch.object(win_uia_worker, "_set_dpi_aware"), \
         mock.patch.object(win_uia_worker, "_ocr_image", side_effect=region_ocr):
        result = win_uia_worker._fg_ocr(0x1234, region, KEYWORDS, 10) if region else win_uia_worker._fg_ocr(0x1234)
    elapsed_ms = (time.perf_counter() - started) * 1000
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return result, elapsed_ms, len(encoded)


def main():
    image = build_image()
    full = [measure(image) for _ in range(TRIALS)]
    cropped = [measure(image, REGION) for _ in range(TRIALS)]
    full_ms = statistics.median(item[1] for item in full)
    crop_ms = statistics.median(item[1] for item in cropped)
    full_sizes = [item[2] for item in full]
    crop_sizes = [item[2] for item in cropped]
    full_lines = full[0][0].get("lines", [])
    crop_lines = cropped[0][0].get("lines", [])
    hits = [line for line in crop_lines if "TARGET" in line.get("label", "").upper()]
    if not hits:
        raise RuntimeError(f"Actual Windows OCR did not recognize target text. Full sample={full_lines!r}; region sample={crop_lines!r}")
    hit = hits[0]
    x, y = hit["x"], hit["y"]
    if not (REGION[0] <= x < REGION[0] + REGION[2] and REGION[1] <= y < REGION[1] + REGION[3]):
        raise RuntimeError(f"OCR physical coordinate was not restored to window coordinates: {hit!r}")
    summary = {
        "ocr_engine": "Windows OCR via WinRT",
        "language": "en-US",
        "image": {"width": WIDTH, "height": HEIGHT, "font": "local system font", "trials": TRIALS},
        "full_image": {"median_ms": round(full_ms, 1), "median_utf8_json_bytes": int(statistics.median(full_sizes)),
                       "line_count": len(full_lines)},
        "region_keywords": {"region_physical_pixels": REGION, "keywords": KEYWORDS, "limit": 10,
                            "median_ms": round(crop_ms, 1), "median_utf8_json_bytes": int(statistics.median(crop_sizes)),
                            "line_count": len(crop_lines), "target_hit": hit},
        "json_bytes_reduction_percent": round((1 - statistics.median(crop_sizes) / statistics.median(full_sizes)) * 100, 1),
        "elapsed_change_percent": round((crop_ms / full_ms - 1) * 100, 1) if full_ms else None,
        "note": "Window acquisition was mocked. OCR was performed by the installed Windows OCR engine on the same in-memory synthetic image.",
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
