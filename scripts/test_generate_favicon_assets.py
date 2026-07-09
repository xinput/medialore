"""Tests for scripts/generate_favicon_assets.py."""

import math

from generate_favicon_assets import (
    CANVAS_COLOR,
    MARK_COLOR,
    SAFE_RADIUS,
    VIEWBOX,
    generate,
    render_mark,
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


def test_transparent_mark_has_alpha_channel_and_correct_size():
    img = render_mark(32, safe_zone=False, canvas=None)
    assert img.size == (32, 32)
    assert img.mode == "RGBA"
    assert img.getpixel((0, 0)) == (0, 0, 0, 0)


def test_opaque_mark_has_no_alpha_and_fills_canvas_color():
    img = render_mark(180, safe_zone=False, canvas=CANVAS_COLOR)
    assert img.size == (180, 180)
    assert img.mode == "RGB"
    assert img.getpixel((0, 0)) == CANVAS_COLOR


def test_maskable_mark_stays_within_safe_zone():
    """Every non-canvas-colored pixel must sit within the 80% safe-zone
    circle, with a small tolerance for polygon-fill edge rounding."""
    size = 512
    img = render_mark(size, safe_zone=True, canvas=CANVAS_COLOR)
    pixels = img.load()
    center = (size / 2, size / 2)
    safe_radius_px = SAFE_RADIUS / VIEWBOX * size
    tolerance_px = 2

    for y in range(size):
        for x in range(size):
            if pixels[x, y] == CANVAS_COLOR:
                continue
            dist = math.hypot(x - center[0], y - center[1])
            assert dist <= safe_radius_px + tolerance_px, (
                f"mark pixel at ({x},{y}) is {dist:.1f}px from center, "
                f"outside the {safe_radius_px:.1f}px safe zone"
            )


def test_generate_writes_every_expected_file(tmp_path):
    generate(output_dir=tmp_path)

    for name in EXPECTED_FILES:
        assert (tmp_path / name).exists(), f"missing {name}"


def test_generated_ico_contains_three_sizes(tmp_path):
    from PIL import Image

    generate(output_dir=tmp_path)
    img = Image.open(tmp_path / "favicon.ico")

    assert img.ico.sizes() == {(16, 16), (32, 32), (48, 48)}


def test_mark_polygon_is_drawn_at_interior_point_full():
    """Verifies that the mark outer polygon is actually drawn with safe_zone=False.

    Regression test: mutation testing showed that commenting out both
    draw.polygon() calls in render_mark() still passed all existing tests.
    This test samples a pixel known to be inside the outer ribbon but
    outside the inner triangle cutout: (60, 30) in the 100-unit viewBox.
    """
    size = 32
    img = render_mark(size, safe_zone=False, canvas=None)

    # Scale (60, 30) from viewBox units to pixel coordinates
    px_x = int(round(60 * size / VIEWBOX))
    px_y = int(round(30 * size / VIEWBOX))

    pixel = img.getpixel((px_x, px_y))
    # Should be MARK_COLOR with full alpha (not transparent background)
    assert pixel[:3] == MARK_COLOR, f"Expected mark color {MARK_COLOR}, got {pixel[:3]}"
    assert pixel[3] == 255, f"Expected full alpha, got {pixel[3]}"


def test_mark_polygon_is_drawn_at_interior_point_safe_zone():
    """Verifies that the mark outer polygon is actually drawn with safe_zone=True.

    The safe zone is a uniform scale of the full geometry toward CENTER,
    so an interior point in the full geometry should remain interior when scaled.
    Tests with an opaque canvas to verify mark is drawn on top of background color.
    """
    size = 180
    img = render_mark(size, safe_zone=True, canvas=CANVAS_COLOR)

    # Scale (60, 30) from viewBox units to pixel coordinates
    px_x = int(round(60 * size / VIEWBOX))
    px_y = int(round(30 * size / VIEWBOX))

    pixel = img.getpixel((px_x, px_y))
    # Should be MARK_COLOR, not canvas color
    assert pixel == MARK_COLOR, f"Expected mark color {MARK_COLOR}, got {pixel}"
