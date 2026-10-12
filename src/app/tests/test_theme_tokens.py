"""Checks for the Medialore colour tokens in input.css.

Values come from docs/superpowers/specs/2026-10-12-medialore-rebrand-design.md
section B. Dark is the Tunelore palette; light is derived from it.
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC = REPO_ROOT / "src"
INPUT_CSS = SRC / "static" / "css" / "input.css"

DARK_SELECTOR = "@theme static"
LIGHT_SELECTOR = ':root[data-theme="light"]'
SYSTEM_LIGHT_SELECTOR = ":root:not([data-theme])"

MIN_TEXT_CONTRAST = 4.5

DARK = {
    "--color-canvas": "#0B0F14",
    "--color-surface": "#0F141A",
    "--color-surface-raised": "#1A1F26",
    "--color-surface-input": "#161B22",
    "--color-surface-hover": "#232A33",
    "--color-border": "#262D36",
    "--color-primary": "#E5E7EB",
    "--color-secondary": "#C9CDD3",
    "--color-muted": "#9CA3AF",
    "--color-faint": "#848C99",
    "--color-accent": "#00E5AB",
    "--color-accent-strong": "#00C896",
    "--color-accent-soft": "#0A2926",
    "--color-accent-2": "#3B82F6",
    "--color-accent-2-soft": "#13213A",
    "--color-star": "#E7A63E",
    "--color-on-accent": "#0B0F14",
}

LIGHT = {
    "--color-canvas": "#F5F7FA",
    "--color-surface": "#FFFFFF",
    "--color-surface-raised": "#FFFFFF",
    "--color-surface-input": "#EEF1F5",
    "--color-surface-hover": "#E6EAF0",
    "--color-border": "#D8DDE5",
    "--color-primary": "#0B0F14",
    "--color-secondary": "#3A414C",
    "--color-muted": "#4B5563",
    "--color-faint": "#6B7280",
    "--color-accent": "#007A5E",
    "--color-accent-strong": "#006650",
    "--color-accent-soft": "#DDF3EC",
    "--color-accent-2": "#2563EB",
    "--color-accent-2-soft": "#E3ECFD",
    "--color-star": "#A86D17",
    "--color-on-accent": "#FFFFFF",
}


def parse_token_block(css: str, selector: str) -> dict[str, str]:
    """Return the custom properties declared in the first block for selector."""
    start = css.index(selector)
    body_start = css.index("{", start) + 1
    body_end = css.index("}", body_start)
    body = re.sub(r"/\*.*?\*/", "", css[body_start:body_end], flags=re.DOTALL)
    return {
        name.strip(): value.strip().upper()
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body)
    }


def _luminance(hex_colour: str) -> float:
    channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4  # noqa: PLR2004
        for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    """Return the WCAG 2.1 contrast ratio of two #RRGGBB colours."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _blocks():
    css = INPUT_CSS.read_text()
    return {
        "dark": parse_token_block(css, DARK_SELECTOR),
        "light": parse_token_block(css, LIGHT_SELECTOR),
        "system-light": parse_token_block(css, SYSTEM_LIGHT_SELECTOR),
    }


@pytest.mark.parametrize(("token", "value"), DARK.items())
def test_dark_tokens_match_spec(token, value):
    """Test each dark token has the spec value."""
    assert _blocks()["dark"][token] == value  # noqa: S101


@pytest.mark.parametrize(("token", "value"), LIGHT.items())
def test_light_tokens_match_spec(token, value):
    """Test each light token has the spec value."""
    assert _blocks()["light"][token] == value  # noqa: S101


def test_light_blocks_identical():
    """Test the explicit and the system light blocks agree."""
    blocks = _blocks()
    assert blocks["light"] == blocks["system-light"]  # noqa: S101


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_accent_text_contrast(theme):
    """Test accent text stays readable on the page and on cards."""
    tokens = _blocks()[theme]
    for ground in ("--color-canvas", "--color-surface-raised"):
        ratio = contrast(tokens["--color-accent"], tokens[ground])
        assert ratio >= MIN_TEXT_CONTRAST  # noqa: S101
    ratio = contrast(tokens["--color-accent-2"], tokens["--color-canvas"])
    assert ratio >= MIN_TEXT_CONTRAST  # noqa: S101


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_on_accent_contrast(theme):
    """Test button text is readable on both ends of the gradient."""
    tokens = _blocks()[theme]
    for end in ("--color-accent", "--color-accent-2"):
        ratio = contrast(tokens["--color-on-accent"], tokens[end])
        assert ratio >= MIN_TEXT_CONTRAST  # noqa: S101


def test_wordmark_gradient_vars_per_theme():
    """Test the wordmark E switches to the deeper gradient in light themes."""
    css = INPUT_CSS.read_text()
    dark = parse_token_block(css, ":root {")
    assert dark["--wordmark-e-from"] == "#00E5AB"  # noqa: S101
    assert dark["--wordmark-e-to"] == "#3B82F6"  # noqa: S101
    for theme in ("light", "system-light"):
        tokens = _blocks()[theme]
        assert tokens["--wordmark-e-from"] == "#007A5E"  # noqa: S101
        assert tokens["--wordmark-e-to"] == "#2563EB"  # noqa: S101


@pytest.mark.parametrize(
    "path",
    [
        "static/css/input.css",
        "templates/base.html",
        "templates/offline.html",
        "static/js/themeSwitcher.js",
        "static/favicon/site.webmanifest",
    ],
)
def test_no_old_canvas_hex_left(path):
    """Test the old Almanac teal-charcoal hexes are gone."""
    text = (SRC / path).read_text().lower()
    for old in ("#0a1012", "#2ec4a9", "#1f8478"):
        assert old not in text  # noqa: S101
