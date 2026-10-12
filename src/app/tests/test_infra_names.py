"""Package, release pipeline and compose files carry the Medialore names.

Data paths and database names stay "almanac" on purpose, so existing
volumes and databases keep working after the upgrade.
"""

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
COMPOSE_FILES = ["docker-compose.yml", "docker-compose.postgres.yml"]


def test_pyproject_name_and_version():
    """Test the package is medialore 2.0.0."""
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]
    assert project["name"] == "medialore"  # noqa: S101
    assert project["version"] == "2.0.0"  # noqa: S101


def test_uv_lock_names_medialore():
    """Test uv.lock pins the renamed package at 2.0.0."""
    lock = (REPO_ROOT / "uv.lock").read_text()
    assert re.search(r'name = "medialore"\nversion = "2\.0\.0"', lock)  # noqa: S101


def test_release_workflow_matches_package_name():
    """Test the release bump finds the package in uv.lock and runs on the repo."""
    release = (WORKFLOWS / "release.yml").read_text()
    assert '/^name = "medialore"$/' in release  # noqa: S101
    assert "'xinput/medialore'" in release  # noqa: S101
    assert "almanac" not in release  # noqa: S101


def test_cleanup_workflows_target_medialore():
    """Test image cleanup prunes the new package."""
    for name in ("image-cleanup.yml", "dry-image-cleanup.yml"):
        assert "package: medialore" in (WORKFLOWS / name).read_text()  # noqa: S101


def test_compose_keeps_data_paths():
    """Test compose pulls the new image but keeps volumes and DB names."""
    for name in COMPOSE_FILES:
        text = (REPO_ROOT / name).read_text()
        assert re.search(r"image: ghcr\.io/xinput/medialore:", text)  # noqa: S101
        assert "container_name: medialore" in text  # noqa: S101
        assert re.search(r":/almanac/db", text)  # noqa: S101
    postgres = (REPO_ROOT / "docker-compose.postgres.yml").read_text()
    assert "POSTGRES_DB=almanac" in postgres  # noqa: S101
    assert "DB_NAME=almanac" in postgres  # noqa: S101
