"""Tests for scripts/migrate_theme_tokens.py."""

from migrate_theme_tokens import migrate, migrate_text


def test_maps_hex_background_and_its_hover_variant():
    """Legacy hex classes are matched as substrings, so hover:/focus:/
    group-hover: prefixed variants are rewritten automatically without a
    separate mapping entry for each prefix."""
    before = '<div class="p-4 bg-[#2a2f35] hover:bg-[#2a2f35] rounded-md">'
    after = migrate_text(before)
    assert after == '<div class="p-4 bg-surface-raised hover:bg-surface-raised rounded-md">'


def test_maps_gray_scale_text_and_border_tokens():
    before = 'class="text-gray-400 text-gray-100 border-gray-700"'
    after = migrate_text(before)
    assert after == 'class="text-muted text-primary border-border"'


def test_maps_accent_indigo_text_including_group_hover():
    before = 'class="text-indigo-400 group-hover:text-indigo-400 hover:text-indigo-500"'
    after = migrate_text(before)
    assert after == 'class="text-accent group-hover:text-accent hover:text-accent"'


def test_leaves_out_of_scope_classes_untouched():
    """Interactive-control-chrome and decorative fixed-palette classes are
    an intentional carve-out (toggle switches, status spinners, heatmap
    cells, avatar badges) — see the migration script's module docstring."""
    before = (
        'class="bg-gray-600 border-gray-300 bg-indigo-600 '
        'border-indigo-400 bg-[#2f353e] bg-[#4f46e5] bg-[#4b5563] '
        'text-indigo-600 focus:ring-indigo-500"'
    )
    assert migrate_text(before) == before


def test_migrate_only_rewrites_files_that_actually_changed(tmp_path):
    changed_file = tmp_path / "changed.html"
    changed_file.write_text('<div class="bg-[#2a2f35]">', encoding="utf-8")
    unchanged_file = tmp_path / "unchanged.html"
    unchanged_file.write_text('<div class="bg-indigo-600">', encoding="utf-8")

    changed = migrate([changed_file, unchanged_file])

    assert changed == [changed_file]
    assert changed_file.read_text(encoding="utf-8") == '<div class="bg-surface-raised">'
    assert unchanged_file.read_text(encoding="utf-8") == '<div class="bg-indigo-600">'
