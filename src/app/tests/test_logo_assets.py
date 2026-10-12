"""Regression tests for the Medialore brand SVG assets.

These are plain file-content checks (not Django template rendering) -
the SVGs are static files included verbatim via {% include %}, so the
file contents *are* the behavior.
"""

import re
from pathlib import Path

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
