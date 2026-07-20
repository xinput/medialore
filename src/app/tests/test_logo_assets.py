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
    '  <path fill="#4a9eff" fill-rule="evenodd"\n'
    '        d="M24 10 H76 V90 L50 68 L24 90 Z M50 68 L36 55 L36 81 Z" />\n'
    '</svg>\n'
)

EXPECTED_SAFARI_PINNED_TAB_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">\n'
    '  <path fill="#000000" d="M24 10 H76 V90 L50 68 L24 90 Z" />\n'
    '</svg>\n'
)


def test_logo_svg_is_the_bookmark_play_fusion_mark():
    """Test the home-screen icon SVG matches the bookmark/play mark exactly."""
    assert LOGO_SVG.read_text() == EXPECTED_LOGO_SVG  # noqa: S101


def test_safari_pinned_tab_svg_is_monochrome_outer_ribbon_only():
    """Test the Safari pinned-tab SVG matches the monochrome ribbon exactly."""
    assert SAFARI_PINNED_TAB_SVG.read_text() == EXPECTED_SAFARI_PINNED_TAB_SVG  # noqa: S101
