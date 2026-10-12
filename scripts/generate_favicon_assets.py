"""Generate all favicon/PWA icon assets from the Medialore SVG masters.

Renders assets/emblem-reel-planet.svg (app icons, splash screens),
assets/emblem-favicon.svg (16/32/48 px cut without reel holes) and
assets/wordmark.svg (splash screens) with Playwright Chromium, because the
emblem uses masks and gradients that Pillow cannot draw. Pillow only writes
favicon.ico from the rendered PNGs.

Run from the repo root (needs `uv run playwright install chromium` once):
    uv run python scripts/generate_favicon_assets.py
"""

from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
FAVICON_DIR = REPO_ROOT / "src" / "static" / "favicon"
ASSETS_DIR = REPO_ROOT / "assets"
EMBLEM_SVG = ASSETS_DIR / "emblem-reel-planet.svg"
FAVICON_SVG = ASSETS_DIR / "emblem-favicon.svg"
WORDMARK_SVG = ASSETS_DIR / "wordmark.svg"

CANVAS_HEX = "#0B0F14"  # --color-canvas, matches site.webmanifest theme_color
CANVAS_COLOR = (11, 15, 20)

# Maskable icons: launchers crop to a circle of 80% of the icon.
MASKABLE_SAFE_FRACTION = 0.8
# Emblem share of a full-bleed (non-maskable) icon and of a maskable one.
ICON_EMBLEM_FRACTION = 0.84
MASKABLE_EMBLEM_FRACTION = 0.56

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
SPLASH_EMBLEM_RATIO = 0.3  # emblem size relative to the shorter side
SPLASH_WORDMARK_RATIO = 0.5  # wordmark width relative to the screen width
SPLASH_GAP_RATIO = 0.04  # gap between emblem and wordmark, of the height
WORDMARK_ASPECT = 710 / 100  # wordmark.svg viewBox


def _inner(svg: str) -> tuple[str, str]:
    """Return (viewBox, body) of a standalone SVG document."""
    view_box = re.search(r'viewBox="([^"]+)"', svg).group(1)
    body = svg[svg.index(">", svg.index("<svg")) + 1 : svg.rindex("</svg>")]
    return view_box, body


def _nest(svg: str, x: float, y: float, w: float, h: float) -> str:
    view_box, body = _inner(svg)
    return (
        f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="{view_box}">'
        f"{body}</svg>"
    )


def compose(size: tuple[int, int], parts: list[str]) -> str:
    """Return one SVG of the given pixel size holding the nested parts."""
    w, h = size
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">{"".join(parts)}</svg>'
    )


def centred_emblem_svg(
    size: int, fraction: float, source: Path = EMBLEM_SVG
) -> str:
    """Return a square SVG with the emblem centred at fraction of its size."""
    side = size * fraction
    offset = (size - side) / 2
    emblem = _nest(source.read_text(), offset, offset, side, side)
    return compose((size, size), [emblem])


def maskable_svg(size: int = 192) -> str:
    """Return the maskable icon: emblem inside the 80% safe circle."""
    return centred_emblem_svg(size, MASKABLE_EMBLEM_FRACTION)


def splash_svg(width: int, height: int) -> str:
    """Return a splash screen: emblem above the wordmark, centred."""
    emblem = min(width, height) * SPLASH_EMBLEM_RATIO
    mark_w = width * SPLASH_WORDMARK_RATIO
    mark_h = mark_w / WORDMARK_ASPECT
    gap = height * SPLASH_GAP_RATIO
    top = (height - (emblem + gap + mark_h)) / 2
    return compose(
        (width, height),
        [
            _nest(
                EMBLEM_SVG.read_text(), (width - emblem) / 2, top, emblem, emblem
            ),
            _nest(
                WORDMARK_SVG.read_text(),
                (width - mark_w) / 2,
                top + emblem + gap,
                mark_w,
                mark_h,
            ),
        ],
    )


def render_svg(
    svg: str, size: tuple[int, int], background: str | None
) -> Image.Image:
    """Rasterize svg at exactly size pixels with Chromium.

    background None gives an RGBA image with a transparent background;
    a hex colour gives an opaque RGB image filled with it.
    """
    w, h = size
    fill = background or "transparent"
    html = (
        "<!doctype html><html><head><style>"
        f"html,body{{margin:0;padding:0;background:{fill};}}"
        "svg{display:block;width:100%;height:100%;}"
        f"</style></head><body>{svg}</body></html>"
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(
            viewport={"width": w, "height": h}, device_scale_factor=1
        )
        page.set_content(html)
        png = page.screenshot(omit_background=background is None, full_page=False)
        browser.close()
    img = Image.open(io.BytesIO(png))
    return img.convert("RGBA") if background is None else img.convert("RGB")


def generate(output_dir: Path = FAVICON_DIR) -> None:
    """Generate all favicon and PWA icon files to the output directory."""
    output_dir.mkdir(parents=True, exist_ok=True)
    small = {
        px: render_svg(centred_emblem_svg(px, 1.0, FAVICON_SVG), (px, px), None)
        for px in (16, 32, 48)
    }
    small[16].save(output_dir / "favicon-16x16.png")
    small[32].save(output_dir / "favicon-32x32.png")
    small[48].save(
        output_dir / "favicon.ico",
        sizes=[(16, 16), (32, 32), (48, 48)],
        append_images=[small[16], small[32]],
    )
    for px, name in (
        (180, "apple-touch-icon.png"),
        (192, "android-chrome-192x192.png"),
        (512, "android-chrome-512x512.png"),
    ):
        svg = centred_emblem_svg(px, ICON_EMBLEM_FRACTION)
        render_svg(svg, (px, px), CANVAS_HEX).save(output_dir / name)
    for px in (192, 512):
        render_svg(maskable_svg(px), (px, px), CANVAS_HEX).save(
            output_dir / f"android-chrome-{px}x{px}-maskable.png"
        )


def generate_splash(output_dir: Path = FAVICON_DIR) -> None:
    """Generate one iOS launch image per SPLASH_SIZES entry."""
    for width, height, *_ in SPLASH_SIZES:
        render_svg(splash_svg(width, height), (width, height), CANVAS_HEX).save(
            output_dir / f"splash-{width}x{height}.png", optimize=True
        )


def main() -> None:
    """Write every icon and splash image."""
    generate()
    generate_splash()
    print(f"Wrote favicon assets to {FAVICON_DIR}")  # noqa: T201


if __name__ == "__main__":
    main()
