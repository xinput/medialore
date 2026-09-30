"""One-time mechanical migration of legacy hardcoded Tailwind color classes
to the semantic theme tokens defined in src/static/css/input.css (see
.planning/superpowers/specs/2026-07-09-theme-switcher-design.md and
.planning/superpowers/plans/2026-07-09-theme-switcher.md Task 1).

Every mapping below is an exact literal string substitution — this
intentionally also rewrites hover:/focus:/group-hover: prefixed variants,
since e.g. "bg-[#2a2f35]" is a substring of "hover:bg-[#2a2f35]".

Classes deliberately NOT mapped (left unchanged) because they are
interactive-control chrome or decorative fixed-palette elements that
already have sufficient contrast on both themes:
  - bg-gray-500/600/700/900 + their hover variants: toggle-switch tracks,
    secondary/disabled buttons, floating poster-image badges.
  - border-gray-300: toggle-switch knob border, native checkbox border.
  - bg-indigo-400/500/600/700 + hover variants, peer-checked:bg-indigo-600,
    text-indigo-600: buttons, form-control accents (indigo-600 stays a
    constant brand color on both themes, same reasoning as the focus ring).
  - border-indigo-400 (used only in a 3-way status-color spinner alongside
    border-sky-400/border-violet-400 — retokenizing one of three colors in
    a fixed decorative palette would look inconsistent).
  - bg-[#2f353e] (activity heatmap "no activity" cell — the whole heatmap
    is a fixed data-viz color scale, not page chrome).
  - bg-[#4f46e5], bg-[#4b5563] (list-detail avatar badge circles — small
    self-contained-contrast badges, same treatment as toast colors).
  - focus:ring-indigo-*, ring-[#4a9eff]: focus rings, constant per spec.

Run from the repo root:
    ./.venv/Scripts/python.exe scripts/migrate_theme_tokens.py
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = REPO_ROOT / "src" / "templates"

MAPPING = {
    "bg-[#212529]": "bg-canvas",
    "bg-[#262a2f]": "bg-canvas",
    "bg-[#1a1d20]": "bg-surface",
    "bg-[#2a2f35]": "bg-surface-raised",
    "bg-[#2c3136]": "bg-surface-raised",
    "bg-[#272c31]": "bg-surface-raised",
    "bg-[#2a2e33]": "bg-surface-raised",
    "bg-[#23272b]": "bg-surface-raised",
    "bg-[#313842]": "bg-surface-raised",
    "bg-[#39404b]": "bg-surface-input",
    "bg-[#343a40]": "bg-surface-input",
    "bg-[#3e454d]": "bg-surface-input",
    "bg-[#454d5a]": "bg-surface-hover",
    "bg-[#454d59]": "bg-surface-hover",
    "border-[#2a2f35]": "border-border",
    "border-[#2c3136]": "border-border",
    "border-gray-600": "border-border",
    "border-gray-700": "border-border",
    "text-gray-100": "text-primary",
    "text-gray-200": "text-secondary",
    "text-gray-300": "text-secondary",
    "text-gray-400": "text-muted",
    "text-gray-500": "text-faint",
    "text-gray-600": "text-faint",
    "text-indigo-300": "text-accent",
    "text-indigo-400": "text-accent",
    "text-indigo-500": "text-accent",
}


def migrate_text(content: str) -> str:
    for old, new in MAPPING.items():
        content = content.replace(old, new)
    return content


def migrate(paths: list[Path]) -> list[Path]:
    """Rewrite each file in `paths` in place if it contains a mapped
    class. Returns the subset that was actually changed."""
    changed = []
    for path in paths:
        original = path.read_text(encoding="utf-8")
        updated = migrate_text(original)
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            changed.append(path)
    return changed


if __name__ == "__main__":
    all_templates = sorted(TEMPLATES_DIR.rglob("*.html"))
    changed = migrate(all_templates)
    print(f"Rewrote {len(changed)} of {len(all_templates)} template(s):")
    for path in changed:
        print(f"  {path.relative_to(REPO_ROOT)}")
