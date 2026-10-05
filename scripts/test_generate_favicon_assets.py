"""Tests for scripts/generate_favicon_assets.py."""

# ruff: noqa: INP001, D103, S101, RUF046, PLC0415, PLR2004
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
    """Every non-canvas-colored pixel must sit within the 80% safe-zone circle.

    A small tolerance is allowed for polygon-fill edge rounding.
    """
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


def test_spine_is_drawn_at_interior_point_full():
    """Verify the mark is actually drawn with safe_zone=False.

    Regression test pattern from the previous mark's test suite (mutation
    testing there showed omitted draw calls still passed every other
    test). Samples (48, 45): the middle of the tallest spine bar
    (x 44-52, y 24-54 in the 100-unit viewBox), which is drawn last and
    solidly mark-colored regardless of the frame/hollow-cut ordering.
    """
    size = 32
    img = render_mark(size, safe_zone=False, canvas=None)

    px_x = int(round(48 * size / VIEWBOX))
    px_y = int(round(45 * size / VIEWBOX))

    pixel = img.getpixel((px_x, px_y))
    assert pixel[:3] == MARK_COLOR, f"Expected mark color {MARK_COLOR}, got {pixel[:3]}"
    assert pixel[3] == 255, f"Expected full alpha, got {pixel[3]}"


def test_spine_is_drawn_at_interior_point_safe_zone():
    """Same as above with safe_zone=True.

    The safe zone is a uniform scale toward CENTER, so an interior point in
    the full geometry stays interior after scaling. Opaque canvas verifies
    the mark draws on top of the background, not just leaving it untouched.
    """
    size = 180
    img = render_mark(size, safe_zone=True, canvas=CANVAS_COLOR)

    px_x = int(round(48 * size / VIEWBOX))
    px_y = int(round(45 * size / VIEWBOX))

    pixel = img.getpixel((px_x, px_y))
    assert pixel == MARK_COLOR, f"Expected mark color {MARK_COLOR}, got {pixel}"


def test_splash_is_opaque_and_exact_size():
    from generate_favicon_assets import CANVAS_COLOR, render_splash

    img = render_splash(750, 1334)

    assert img.mode == "RGB"
    assert img.size == (750, 1334)
    assert img.getpixel((0, 0)) == CANVAS_COLOR


def test_generate_splash_writes_every_size(tmp_path):
    from generate_favicon_assets import SPLASH_SIZES, generate_splash

    generate_splash(tmp_path)

    for width, height, *_ in SPLASH_SIZES:
        assert (tmp_path / f"splash-{width}x{height}.png").exists()


def test_base_template_links_every_splash_image():
    from generate_favicon_assets import REPO_ROOT, SPLASH_SIZES

    base = (REPO_ROOT / "src" / "templates" / "base.html").read_text()

    for width, height, *_ in SPLASH_SIZES:
        assert f"favicon/splash-{width}x{height}.png" in base
