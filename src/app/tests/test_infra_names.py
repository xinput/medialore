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


def _project():
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]


def test_pyproject_name_and_version():
    """Test the package is medialore 2.x (Release bumps the patch version)."""
    project = _project()
    assert project["name"] == "medialore"  # noqa: S101
    assert re.fullmatch(r"2\.\d+\.\d+", project["version"])  # noqa: S101


def test_uv_lock_names_medialore():
    """Test uv.lock pins the renamed package at the pyproject version."""
    lock = (REPO_ROOT / "uv.lock").read_text()
    version = re.escape(_project()["version"])
    assert re.search(rf'name = "medialore"\nversion = "{version}"', lock)  # noqa: S101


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
    sqlite = (REPO_ROOT / "docker-compose.yml").read_text()
    assert re.search(r":/almanac/db", sqlite)  # noqa: S101
    postgres = (REPO_ROOT / "docker-compose.postgres.yml").read_text()
    assert "POSTGRES_DB=almanac" in postgres  # noqa: S101
    assert "DB_NAME=almanac" in postgres  # noqa: S101


def test_setup_docs_explain_upgrade_from_almanac():
    """Test upgraders are told to remove the orphaned 1.x container.

    The compose service key changed from almanac to medialore, so a plain
    `docker compose up -d` leaves the old container holding port 8000.
    """
    setup = (REPO_ROOT / "docs" / "setup.md").read_text()
    assert "docker compose up -d --remove-orphans" in setup  # noqa: S101
