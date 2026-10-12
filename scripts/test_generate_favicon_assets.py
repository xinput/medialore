"""Tests for scripts/generate_favicon_assets.py."""

# ruff: noqa: INP001, D103, S101, PLR2004
import math

from generate_favicon_assets import (
    CANVAS_COLOR,
    EMBLEM_SVG,
    MASKABLE_SAFE_FRACTION,
    generate,
    maskable_svg,
    render_svg,
)

EXPECTED_FILES = [
    "favicon-16x16.png",
    "favicon-32x32.png",
    "favicon.ico",
    "apple-touch-icon.png",
    "android-chrome-192x192.png",
    "android-chrome-512x512.png",
    "android-chrome-192x192-maskable.png",
    "android-chrome-512x512-maskable.png",
]


def test_render_svg_returns_requested_size_with_alpha():
    img = render_svg(EMBLEM_SVG.read_text(), (32, 32), background=None)
    assert img.size == (32, 32)
    assert img.mode == "RGBA"
    assert img.getpixel((0, 0))[3] == 0


def test_render_svg_with_background_is_opaque():
    img = render_svg(EMBLEM_SVG.read_text(), (180, 180), background="#0B0F14")
    assert img.size == (180, 180)
    assert img.mode == "RGB"
    assert img.getpixel((0, 0)) == CANVAS_COLOR


def test_maskable_emblem_stays_within_safe_zone():
    """Every non-canvas pixel sits inside the 80% safe-zone circle."""
    size = 192
    img = render_svg(maskable_svg(), (size, size), background="#0B0F14")
    pixels = img.load()
    radius = MASKABLE_SAFE_FRACTION * size / 2
    for y in range(size):
        for x in range(size):
            r, g, b = pixels[x, y]
            if max(abs(r - 11), abs(g - 15), abs(b - 20)) <= 6:
                continue
            assert math.hypot(x - size / 2, y - size / 2) <= radius + 2


def test_generate_writes_every_icon(tmp_path):
    generate(tmp_path)
    for name in EXPECTED_FILES:
        assert (tmp_path / name).is_file(), name
