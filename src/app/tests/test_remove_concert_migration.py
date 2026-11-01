"""Migrations that remove concert data, tables and preferences."""

# ruff: noqa: S101, PLR2004

from unittest.mock import patch

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from app.models import MediaTypes

BEFORE = [
    ("app", "0070_setlistfm_headliners"),
    ("users", "0064_disable_setlistfm_imports"),
]


def _migrate(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return MigrationExecutor(connection)


def _latest():
    executor = MigrationExecutor(connection)
    return _migrate(_leaves(executor))


def _leaves(executor):
    return [
        node
        for node in executor.loader.graph.leaf_nodes()
        if node[0] in {"app", "users"}
    ]


def _latest_apps():
    executor = _latest()
    return executor.loader.project_state(_leaves(executor)).apps


@pytest.fixture
def old_state():
    """Migrate to the state before the concert removal, back to latest after."""
    executor = _migrate(BEFORE)
    yield executor.loader.project_state(BEFORE).apps
    _latest()


@pytest.mark.django_db(transaction=True)
def test_concert_rows_are_deleted(old_state):
    """Concert items go with their events; other items stay."""
    item_model = old_state.get_model("app", "Item")
    event_model = old_state.get_model("app", "ConcertEvent")
    concert_model = old_state.get_model("app", "Concert")
    movie_model = old_state.get_model("app", "Movie")
    user_model = old_state.get_model("users", "User")
    user = user_model.objects.create(username="u")
    concert = item_model.objects.create(
        media_id="1",
        source="eventim",
        media_type="concert",
        title="Band",
        image="x",
    )
    event_model.objects.create(
        item=concert,
        date="2026-01-01",
        venue_name="V",
        city="C",
    )
    concert_model.objects.create(item=concert, user=user, status="Planning")
    movie = item_model.objects.create(
        media_id="2",
        source="tmdb",
        media_type="movie",
        title="Movie",
        image="x",
    )
    movie_model.objects.create(item=movie, user=user, status="Planning")

    new_apps = _latest_apps()
    item_model = new_apps.get_model("app", "Item")
    assert not item_model.objects.filter(media_type="concert").exists()
    assert item_model.objects.filter(media_type="movie").count() == 1
    assert new_apps.get_model("app", "Movie").objects.count() == 1
    with pytest.raises(LookupError):
        new_apps.get_model("app", "ConcertEvent")


@pytest.mark.django_db(transaction=True)
def test_items_with_concert_source_are_deleted(old_state):
    """An item of another type but a concert source would break the new constraint."""
    item_model = old_state.get_model("app", "Item")
    item_model.objects.create(
        media_id="3",
        source="setlistfm",
        media_type="movie",
        title="Odd",
        image="x",
    )

    new_apps = _latest_apps()
    assert new_apps.get_model("app", "Item").objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_home_order_drops_upcoming_concerts(old_state):
    """Stored home orders lose the concert section; a concert search type resets."""
    user_model = old_state.get_model("users", "User")
    user_model.objects.create(
        username="a",
        home_section_order=["movie", "upcoming_concerts", "tv"],
        last_search_type="concert",
    )
    user_model.objects.create(username="b", home_section_order=["tv"])

    new_apps = _latest_apps()
    user_model = new_apps.get_model("users", "User")
    first = user_model.objects.get(username="a")
    assert first.home_section_order == ["movie", "tv"]
    assert first.last_search_type == "tv"
    assert user_model.objects.get(username="b").home_section_order == ["tv"]


@pytest.mark.django_db(transaction=True)
def test_setlistfm_schedules_are_deleted(old_state):
    """Leftover concert schedules go; other schedules stay."""
    del old_state
    state = MigrationExecutor(connection).loader.project_state(BEFORE).apps
    periodic_task = state.get_model("django_celery_beat", "PeriodicTask")
    interval = state.get_model("django_celery_beat", "IntervalSchedule")
    schedule = interval.objects.create(every=1, period="days")
    periodic_task.objects.create(
        name="setlist.fm import",
        task="Import from setlist.fm",
        interval=schedule,
        enabled=False,
    )
    periodic_task.objects.create(
        name="trakt import",
        task="Import from Trakt",
        interval=schedule,
    )

    new_apps = _latest_apps()
    periodic_task = new_apps.get_model("django_celery_beat", "PeriodicTask")
    assert not periodic_task.objects.filter(task="Import from setlist.fm").exists()
    assert periodic_task.objects.filter(task="Import from Trakt").count() == 1


@pytest.mark.django_db
def test_preferences_save_after_migration(client, django_user_model):
    """Saving preferences works with the concert fields gone."""
    user = django_user_model.objects.create_user(username="p", password="x")  # noqa: S106
    client.force_login(user)
    with patch("users.views.tmdb.watch_provider_regions", return_value=[]):
        response = client.post(reverse("preferences"), {"movie_layout": "grid"})
    assert response.status_code == 302


def test_concert_media_type_gone():
    """The enum has no concert member."""
    assert "concert" not in MediaTypes.values
