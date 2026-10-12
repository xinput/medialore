"""Regression tests for the Medialore brand SVG assets.

These are plain file-content checks (not Django template rendering) -
the SVGs are static files included verbatim via {% include %}, so the
file contents *are* the behavior.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ASSETS = REPO_ROOT / "assets"
ICONS = REPO_ROOT / "src" / "templates" / "app" / "icons"

EMBLEM_MASTER = ASSETS / "emblem-reel-planet.svg"
WORDMARK_MASTER = ASSETS / "wordmark.svg"
FAVICON_CUT = ASSETS / "emblem-favicon.svg"
LOGO_SVG = ICONS / "logo.svg"
WORDMARK_SVG = ICONS / "wordmark.svg"

PURPLE = ("#8B5CF6", "#7C3AED", "#9F6BFF", "#6D5CF6")


def test_emblem_master_uses_tunelore_gradient():
    """Test the emblem master carries the teal-to-blue stops and no purple."""
    svg = EMBLEM_MASTER.read_text().upper()
    for colour in ("#5CF0CB", "#00E5AB", "#3B82F6", "#00CC99", "#1EAAD0"):
        assert colour in svg  # noqa: S101
    for colour in PURPLE:
        assert colour not in svg  # noqa: S101


def test_wordmark_master_e_gradient():
    """Test the wordmark master's E goes from Tunelore teal to blue."""
    stops = re.findall(r'stop-color="(#[0-9A-Fa-f]{6})"', WORDMARK_MASTER.read_text())
    assert [s.upper() for s in stops] == ["#00E5AB", "#3B82F6"]  # noqa: S101


def test_emblem_include_ids_take_suffix():
    """Test every id in the emblem include is suffixed and every ref resolves."""
    svg = LOGO_SVG.read_text()
    ids = re.findall(r'id="([^"]+)"', svg)
    assert ids  # noqa: S101
    for element_id in ids:
        assert re.fullmatch(r"ml-[a-z]+-\{\{ id_suffix \}\}", element_id)  # noqa: S101
    for ref in re.findall(r"url\(#([^)]+)\)", svg):
        assert ref in ids  # noqa: S101


def test_wordmark_letters_use_current_color():
    """Test the wordmark letters follow the text colour and the E uses vars."""
    svg = WORDMARK_SVG.read_text()
    assert "#E5E7EB" not in svg.upper()  # noqa: S101
    assert 'fill="currentColor"' in svg  # noqa: S101
    assert 'stroke="currentColor"' in svg  # noqa: S101
    assert "var(--wordmark-e-from)" in svg  # noqa: S101
    assert "var(--wordmark-e-to)" in svg  # noqa: S101


def test_favicon_cut_has_no_reel_holes():
    """Test the 16/32 px cut drops the reel holes (r=16 mask circles)."""
    svg = FAVICON_CUT.read_text()
    assert 'r="16"' not in svg  # noqa: S101
    assert "<circle" in svg  # noqa: S101


# --- Raster icons (scripts/generate_favicon_assets.py output) ---

FAVICON_DIR = REPO_ROOT / "src" / "static" / "favicon"
CANVAS_RGBA = (11, 15, 20, 255)
TEAL = (0, 229, 171)
TEAL_TOLERANCE = 40
SPLASH_FILES = sorted(FAVICON_DIR.glob("splash-*.png"))
ICON_SIZES = {
    "favicon-16x16.png": (16, 16),
    "favicon-32x32.png": (32, 32),
    "apple-touch-icon.png": (180, 180),
    "android-chrome-192x192.png": (192, 192),
    "android-chrome-512x512.png": (512, 512),
    "android-chrome-192x192-maskable.png": (192, 192),
    "android-chrome-512x512-maskable.png": (512, 512),
}
OPAQUE_FILES = [
    "apple-touch-icon.png",
    "android-chrome-192x192-maskable.png",
    "android-chrome-512x512-maskable.png",
]


def _open(name):
    from PIL import Image  # noqa: PLC0415

    return Image.open(FAVICON_DIR / name)


@pytest.mark.parametrize(("name", "size"), ICON_SIZES.items())
def test_icon_sizes(name, size):
    """Test each icon has its pixel size."""
    assert _open(name).size == size  # noqa: S101


def test_splash_sizes():
    """Test every splash image is named after its real pixel size."""
    assert SPLASH_FILES  # noqa: S101
    for path in SPLASH_FILES:
        w, h = (int(n) for n in path.stem.removeprefix("splash-").split("x"))
        assert _open(path.name).size == (w, h)  # noqa: S101


@pytest.mark.parametrize(
    "name", OPAQUE_FILES + [p.name for p in SPLASH_FILES]
)
def test_opaque_icons_have_dark_corner(name):
    """Test iOS-facing images are opaque #0B0F14 at the corner."""
    assert _open(name).convert("RGBA").getpixel((0, 0)) == CANVAS_RGBA  # noqa: S101


def test_icons_contain_teal():
    """Test the 512 icon shows the teal emblem, not the old mark."""
    img = _open("android-chrome-512x512.png").convert("RGB").crop((128, 128, 384, 384))
    assert any(  # noqa: S101
        all(abs(c - t) <= TEAL_TOLERANCE for c, t in zip(px, TEAL, strict=True))
        for px in img.get_flattened_data()
    )


def test_safari_pinned_tab_is_monochrome():
    """Test the pinned-tab SVG uses only black fills and no gradients."""
    svg = (FAVICON_DIR / "safari-pinned-tab.svg").read_text()
    assert "<linearGradient" not in svg  # noqa: S101
    fills = set(re.findall(r'fill="(#[0-9A-Fa-f]{6})"', svg))
    assert fills == {"#000000"}  # noqa: S101


def test_favicon_ico_sizes():
    """Test favicon.ico carries 16, 32 and 48 px images."""
    assert _open("favicon.ico").info["sizes"] == {(16, 16), (32, 32), (48, 48)}  # noqa: S101
