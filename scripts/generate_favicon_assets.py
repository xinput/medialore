"""Generate all favicon/PWA icon assets from the Almanac logo mark.

Regenerates every raster file listed in the redesign spec
(.planning/superpowers/specs/2026-08-17-teal-charcoal-redesign-design.md) from
the bookshelf mark geometry - the same shapes as the evenodd path in
src/templates/app/icons/logo.svg, hand-drawn at each target resolution
since no SVG rasterizer is installed.

Run from the repo root:
    uv run python scripts/generate_favicon_assets.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parent.parent
FAVICON_DIR = REPO_ROOT / "src" / "static" / "favicon"

MARK_COLOR = (31, 132, 120)  # #1f8478, --color-accent-strong
CANVAS_COLOR = (10, 16, 18)  # #0a1012, matches site.webmanifest theme_color

# iOS launch images: (width, height, css width, css height, pixel ratio),
# portrait. iOS shows a white screen while an installed web app starts
# unless an apple-touch-startup-image matches the device exactly.
SPLASH_SIZES: list[tuple[int, int, int, int, int]] = [
    (1320, 2868, 440, 956, 3),
    (1206, 2622, 402, 874, 3),
    (1290, 2796, 430, 932, 3),
    (1179, 2556, 393, 852, 3),
    (1284, 2778, 428, 926, 3),
    (1170, 2532, 390, 844, 3),
    (1080, 2340, 360, 780, 3),
    (1125, 2436, 375, 812, 3),
    (1242, 2688, 414, 896, 3),
    (828, 1792, 414, 896, 2),
    (750, 1334, 375, 667, 2),
]
SPLASH_MARK_RATIO = 0.3  # logo size relative to the screen width

VIEWBOX = 100
CENTER = (50.0, 50.0)

# Same coordinates as the evenodd path in src/templates/app/icons/logo.svg.
# Boxes are (x0, y0, x1, y1); FRAME_*_R are corner radii for those two boxes.
FRAME_OUTER: tuple[float, float, float, float] = (14.0, 12.0, 86.0, 62.0)
FRAME_OUTER_R = 10.0
FRAME_INNER: tuple[float, float, float, float] = (22.0, 20.0, 78.0, 54.0)
FRAME_INNER_R = 6.0

SPINES: list[tuple[float, float, float, float]] = [
    (30.0, 34.0, 38.0, 54.0),
    (44.0, 24.0, 52.0, 54.0),
    (60.0, 38.0, 68.0, 54.0),
]

BASELINE_BARS: list[tuple[float, float, float, float]] = [
    (18.0, 68.0, 82.0, 71.0),
    (18.0, 75.0, 82.0, 78.0),
]

RIBBON_TAIL: list[tuple[float, float]] = [
    (44.0, 78.0),
    (56.0, 78.0),
    (56.0, 94.0),
    (50.0, 87.0),
    (44.0, 94.0),
]

# Bounding corners of the whole mark (frame + ribbon tail), used to derive
# the safe-zone scale factor - same approach as the previous mark.
_BOUNDS = [(14.0, 12.0), (86.0, 12.0), (86.0, 94.0), (14.0, 94.0)]
SAFE_RADIUS = 40.0  # 80% of half the 100-unit viewBox

_max_bounds_dist = max(math.hypot(x - CENTER[0], y - CENTER[1]) for x, y in _BOUNDS)
_SAFE_SCALE = SAFE_RADIUS / _max_bounds_dist


def _scale_box(
    box: tuple[float, float, float, float], factor: float
) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = box
    cx, cy = CENTER
    return (
        cx + (x0 - cx) * factor,
        cy + (y0 - cy) * factor,
        cx + (x1 - cx) * factor,
        cy + (y1 - cy) * factor,
    )


def _scale_points(
    points: list[tuple[float, float]], factor: float
) -> list[tuple[float, float]]:
    cx, cy = CENTER
    return [(cx + (x - cx) * factor, cy + (y - cy) * factor) for x, y in points]


def render_mark(
    size: int,
    *,
    safe_zone: bool,
    canvas: tuple[int, int, int] | None,
) -> Image.Image:
    """Render the mark at `size`x`size`.

    `canvas=None` produces a transparent RGBA image. Otherwise the mark is
    composited onto an opaque RGB square of that color (required for
    apple-touch-icon/android-chrome - iOS renders transparency as black).
    `safe_zone=True` scales the whole mark down to fit Android's 80%
    maskable safe-zone circle.
    """
    mode = "RGB" if canvas is not None else "RGBA"
    bg = canvas if canvas is not None else (0, 0, 0, 0)
    img = Image.new(mode, (size, size), bg)
    draw = ImageDraw.Draw(img)

    factor = _SAFE_SCALE if safe_zone else 1.0
    px_scale = size / VIEWBOX

    def px_box(
        box: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = _scale_box(box, factor)
        return (x0 * px_scale, y0 * px_scale, x1 * px_scale, y1 * px_scale)

    def px_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(x * px_scale, y * px_scale) for x, y in _scale_points(points, factor)]

    draw.rounded_rectangle(
        px_box(FRAME_OUTER), radius=FRAME_OUTER_R * factor * px_scale, fill=MARK_COLOR
    )
    draw.rounded_rectangle(
        px_box(FRAME_INNER), radius=FRAME_INNER_R * factor * px_scale, fill=bg
    )

    for spine in SPINES:
        draw.rectangle(px_box(spine), fill=MARK_COLOR)

    for bar in BASELINE_BARS:
        draw.rectangle(px_box(bar), fill=MARK_COLOR)

    draw.polygon(px_points(RIBBON_TAIL), fill=MARK_COLOR)

    return img


def generate(output_dir: Path = FAVICON_DIR) -> None:
    """Generate all favicon and PWA asset files to the output directory."""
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


def render_splash(width: int, height: int) -> Image.Image:
    """Render an opaque launch image with the mark centred on the canvas."""
    img = Image.new("RGB", (width, height), CANVAS_COLOR)
    mark_size = round(width * SPLASH_MARK_RATIO)
    mark = render_mark(mark_size, safe_zone=False, canvas=None)
    img.paste(mark, ((width - mark_size) // 2, (height - mark_size) // 2), mark)
    return img


def generate_splash(output_dir: Path = FAVICON_DIR) -> None:
    """Generate the iOS launch images to the output directory."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for width, height, *_ in SPLASH_SIZES:
        render_splash(width, height).save(
            output_dir / f"splash-{width}x{height}.png",
            optimize=True,
        )


if __name__ == "__main__":
    generate()
    generate_splash()
    print(f"Wrote favicon assets to {FAVICON_DIR}")  # noqa: T201
