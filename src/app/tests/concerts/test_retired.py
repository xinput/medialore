"""Concert tracking is hidden in Medialore once it moved to Tunelore."""

import datetime as dt
import importlib
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django_celery_beat.models import IntervalSchedule, PeriodicTask

from app.models import Concert, Status
from app.tests.concerts.test_sync import make_event
from users import views as user_views


class RetiredConcerts(TestCase):
    """Concert entry points are gone; data and detail pages stay."""

    def setUp(self):
        """Log in a user with an upcoming and a past concert."""
        self.user = get_user_model().objects.create_user(username="a", password="x")  # noqa: S106
        self.client.force_login(self.user)
        today = timezone.localdate()
        upcoming = make_event(media_id="1", date=today + dt.timedelta(days=5))
        past = make_event(media_id="2", date=today - dt.timedelta(days=5))
        Concert.objects.create(
            item=upcoming.item, user=self.user, status=Status.PLANNING.value
        )
        self.past = Concert.objects.create(
            item=past.item, user=self.user, status=Status.PLANNING.value
        )

    def test_concert_not_in_enabled_types(self):
        """Concerts are not an enabled media type."""
        self.assertNotIn("concert", self.user.get_enabled_media_types())

    def test_home_has_no_concert_rail_or_prompt(self):
        """Home shows neither the rail nor the Did you go? card."""
        response = self.client.get(reverse("home"))
        keys = [s["key"] for s in response.context["home_sections"]]
        self.assertNotIn("upcoming_concerts", keys)
        self.assertFalse(response.context["concerts_to_confirm"])
        self.assertEqual(response.context["planned_concerts"], 0)

    def test_home_renders_with_saved_concert_section(self):
        """A saved order that names the concert rail still renders."""
        self.user.home_section_order = ["upcoming_concerts", "Planning"]
        self.user.save()
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)

    def preferences(self):
        """GET the preferences page without calling TMDB."""
        with patch.object(user_views.tmdb, "watch_provider_regions", return_value=[]):
            return self.client.get(reverse("preferences"))

    def test_home_order_choices_have_no_concerts(self):
        """Preferences cannot place the concert rail."""
        response = self.preferences()
        choices = response.context["home_section_choices_json"]
        self.assertNotIn("upcoming_concerts", choices)

    def test_statistics_has_no_concert_section(self):
        """Statistics has no concert section."""
        self.past.status = Status.COMPLETED.value
        self.past.save()
        response = self.client.get(reverse("statistics"))
        self.assertFalse(response.context["concert_stats"])

    def test_import_page_has_no_setlistfm_card(self):
        """The setlist.fm import card is hidden."""
        response = self.client.get(reverse("import_data"))
        self.assertNotContains(response, reverse("import_setlistfm"))

    def test_preferences_has_no_concert_area(self):
        """Preferences has no concert search area."""
        response = self.preferences()
        self.assertNotContains(response, "Concert search area")

    def test_beat_has_no_concert_tasks(self):
        """The concert beat tasks are off."""
        concert_tasks = {
            "refresh_eventim_concerts",
            "sync_concert_setlists",
            "find_concert_posters",
        }
        self.assertFalse(concert_tasks & set(settings.CELERY_BEAT_SCHEDULE))

    def test_search_does_not_preset_concerts(self):
        """A last search for concerts falls back to a searchable type."""
        self.user.last_search_type = "concert"
        self.user.save()
        response = self.client.get(reverse("search"))
        self.assertNotEqual(response.context["media_type"], "concert")
        self.assertNotContains(response, "value: 'concert'")

    def test_search_with_concert_type_does_not_search_concerts(self):
        """An explicit concert search runs as another type, not on Eventim."""
        with patch("app.views.media_lists._concert_search") as concert_search:
            self.client.get(reverse("search"), {"media_type": "concert", "q": ""})
            response = self.client.get(reverse("search"), {"media_type": "concert"})
        concert_search.assert_not_called()
        self.assertNotEqual(response.context["media_type"], "concert")

    def test_manual_add_has_no_concert(self):
        """Manual add does not offer concerts."""
        response = self.client.get(reverse("create_entry"))
        self.assertNotIn("concert", response.context["media_types"])

    def test_detail_page_still_reachable(self):
        """Concert detail pages still open by direct link."""
        item = self.past.item
        response = self.client.get(
            reverse(
                "media_details",
                args=[item.source, item.media_type, item.media_id, "x"],
            ),
        )
        self.assertEqual(response.status_code, 200)


class DisableSetlistfmImports(TestCase):
    """The data migration turns off scheduled setlist.fm imports."""

    def test_migration_disables_setlistfm_periodic_tasks(self):
        """Only setlist.fm import tasks are disabled; reverse enables them."""
        every = IntervalSchedule.objects.create(every=1, period=IntervalSchedule.DAYS)
        setlistfm = PeriodicTask.objects.create(
            name="setlist.fm", task="Import from setlist.fm", interval=every
        )
        other = PeriodicTask.objects.create(
            name="trakt", task="Import from Trakt", interval=every
        )
        migration = importlib.import_module(
            "users.migrations.0064_disable_setlistfm_imports"
        )

        migration.disable(apps, None)
        setlistfm.refresh_from_db()
        other.refresh_from_db()
        self.assertFalse(setlistfm.enabled)
        self.assertTrue(other.enabled)

        migration.enable(apps, None)
        setlistfm.refresh_from_db()
        self.assertTrue(setlistfm.enabled)
