"""Regression tests for the static logo SVG assets.

These are plain file-content checks (not Django template rendering) —
the SVGs are static files included verbatim via {% include %}, so the
file contents *are* the behavior.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]

LOGO_SVG = REPO_ROOT / "src" / "templates" / "app" / "icons" / "logo.svg"
SAFARI_PINNED_TAB_SVG = (
    REPO_ROOT / "src" / "static" / "favicon" / "safari-pinned-tab.svg"
)

EXPECTED_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" '
    'class="{{ classes }}">\n'
    '  <path fill="#1f8478" fill-rule="evenodd"\n'
    '        d="M24 12 H76 A10 10 0 0 1 86 22 V52 A10 10 0 0 1 76 62 H24'
    " A10 10 0 0 1 14 52 V22 A10 10 0 0 1 24 12 Z\n"
    "           M28 20 H72 A6 6 0 0 1 78 26 V48 A6 6 0 0 1 72 54 H28"
    " A6 6 0 0 1 22 48 V26 A6 6 0 0 1 28 20 Z\n"
    "           M30 34 H38 V54 H30 Z\n"
    "           M44 24 H52 V54 H44 Z\n"
    "           M60 38 H68 V54 H60 Z\n"
    "           M18 68 H82 V71 H18 Z\n"
    "           M18 75 H82 V78 H18 Z\n"
    '           M44 78 H56 V94 L50 87 L44 94 Z" />\n'
    "</svg>\n"
)

EXPECTED_SAFARI_PINNED_TAB_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">\n'
    '  <path fill="#000000" fill-rule="evenodd"\n'
    '        d="M24 12 H76 A10 10 0 0 1 86 22 V52 A10 10 0 0 1 76 62 H24'
    " A10 10 0 0 1 14 52 V22 A10 10 0 0 1 24 12 Z\n"
    "           M28 20 H72 A6 6 0 0 1 78 26 V48 A6 6 0 0 1 72 54 H28"
    ' A6 6 0 0 1 22 48 V26 A6 6 0 0 1 28 20 Z" />\n'
    "</svg>\n"
)


def test_logo_svg_is_the_bookshelf_mark():
    """Test the home-screen icon SVG matches the bookshelf mark exactly."""
    assert LOGO_SVG.read_text() == EXPECTED_LOGO_SVG  # noqa: S101


def test_safari_pinned_tab_svg_is_monochrome_outer_ribbon_only():
    """Test the Safari pinned-tab SVG matches the monochrome ribbon exactly."""
    assert SAFARI_PINNED_TAB_SVG.read_text() == EXPECTED_SAFARI_PINNED_TAB_SVG  # noqa: S101
