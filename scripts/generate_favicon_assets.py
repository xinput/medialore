"""Generate all favicon/PWA icon assets from the Almanac logo mark.

Regenerates every raster file listed in the logo redesign spec
(docs/superpowers/specs/2026-07-09-logo-redesign-design.md) from the
bookmark/play-fusion mark geometry — the same two polygons as
src/templates/app/icons/logo.svg, hand-drawn at each target resolution
since no SVG rasterizer is installed.

Run from the repo root:
    ./.venv/Scripts/python.exe scripts/generate_favicon_assets.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
FAVICON_DIR = REPO_ROOT / "src" / "static" / "favicon"

MARK_COLOR = (74, 158, 255)  # #4a9eff
CANVAS_COLOR = (20, 19, 28)  # #14131c, matches site.webmanifest theme_color

VIEWBOX = 100
CENTER = (50.0, 50.0)

# Same coordinates as the evenodd path in src/templates/app/icons/logo.svg:
# M24 10 H76 V90 L50 68 L24 90 Z M50 68 L36 55 L36 81 Z
OUTER_FULL = [(24.0, 10.0), (76.0, 10.0), (76.0, 90.0), (50.0, 68.0), (24.0, 90.0)]
INNER_FULL = [(50.0, 68.0), (36.0, 55.0), (36.0, 81.0)]

SAFE_RADIUS = 40.0  # 80% of half the 100-unit viewBox


def _scaled(points: list[tuple[float, float]], factor: float) -> list[tuple[float, float]]:
    cx, cy = CENTER
    return [(cx + (x - cx) * factor, cy + (y - cy) * factor) for x, y in points]


_max_outer_dist = max(math.hypot(x - CENTER[0], y - CENTER[1]) for x, y in OUTER_FULL)
_SAFE_SCALE = SAFE_RADIUS / _max_outer_dist

OUTER_SAFE = _scaled(OUTER_FULL, _SAFE_SCALE)
INNER_SAFE = _scaled(INNER_FULL, _SAFE_SCALE)


def render_mark(
    size: int,
    *,
    safe_zone: bool,
    canvas: tuple[int, int, int] | None,
) -> Image.Image:
    """Render the mark at `size`x`size`.

    `canvas=None` produces a transparent RGBA image. Otherwise the mark is
    composited onto an opaque RGB square of that color (required for
    apple-touch-icon/android-chrome — iOS renders transparency as black).
    `safe_zone=True` scales the mark down to fit Android's 80% maskable
    safe-zone circle.
    """
    mode = "RGB" if canvas is not None else "RGBA"
    bg = canvas if canvas is not None else (0, 0, 0, 0)
    img = Image.new(mode, (size, size), bg)
    draw = ImageDraw.Draw(img)

    outer = OUTER_SAFE if safe_zone else OUTER_FULL
    inner = INNER_SAFE if safe_zone else INNER_FULL
    scale = size / VIEWBOX

    outer_px = [(x * scale, y * scale) for x, y in outer]
    inner_px = [(x * scale, y * scale) for x, y in inner]

    draw.polygon(outer_px, fill=MARK_COLOR)
    draw.polygon(inner_px, fill=bg)

    return img


def generate(output_dir: Path = FAVICON_DIR) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    render_mark(16, safe_zone=False, canvas=None).save(output_dir / "favicon-16x16.png")
    render_mark(32, safe_zone=False, canvas=None).save(output_dir / "favicon-32x32.png")

    render_mark(48, safe_zone=False, canvas=None).save(
        output_dir / "favicon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48)],
    )

    render_mark(180, safe_zone=False, canvas=CANVAS_COLOR).save(
        output_dir / "apple-touch-icon.png"
    )
    render_mark(192, safe_zone=False, canvas=CANVAS_COLOR).save(
        output_dir / "android-chrome-192x192.png"
    )
    render_mark(512, safe_zone=False, canvas=CANVAS_COLOR).save(
        output_dir / "android-chrome-512x512.png"
    )
    render_mark(192, safe_zone=True, canvas=CANVAS_COLOR).save(
        output_dir / "android-chrome-192x192-maskable.png"
    )
    render_mark(512, safe_zone=True, canvas=CANVAS_COLOR).save(
        output_dir / "android-chrome-512x512-maskable.png"
    )


if __name__ == "__main__":
    generate()
    print(f"Wrote favicon assets to {FAVICON_DIR}")
