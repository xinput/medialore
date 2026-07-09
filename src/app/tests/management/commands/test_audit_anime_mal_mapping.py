from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from app.models import Anime, Item, MediaTypes, Sources, Status


class AuditAnimeMalMappingTests(TestCase):
    """Test the audit_anime_mal_mapping management command."""

    def setUp(self):
        """Create a user and three Anime rows in different mapping categories."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )

        mapped_item = Item.objects.create(
            media_id="269",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Bleach",
        )
        ambiguous_item = Item.objects.create(
            media_id="53998",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Bleach: Thousand-Year Blood War - The Separation",
        )
        not_found_item = Item.objects.create(
            media_id="1",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Some Untracked Anime",
        )

        # Anime.save() cascades into process_progress(), which calls the real
        # get_media_metadata() (a network call) to clamp progress against
        # max_progress. Mock it here so fixture creation is deterministic and
        # network-free, matching the established pattern elsewhere in this
        # codebase (e.g. test_statistics.py) for this exact hazard.
        with patch(
            "app.models.providers.services.get_media_metadata",
        ) as mock_get_metadata:
            mock_get_metadata.return_value = {"max_progress": 9999}

            Anime.objects.create(
                item=mapped_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                progress=9,
            )
            Anime.objects.create(
                item=ambiguous_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                progress=999,
            )
            Anime.objects.create(
                item=not_found_item,
                user=self.user,
                status=Status.IN_PROGRESS.value,
                progress=1,
            )

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_audit_classifies_rows_into_three_categories(self, mock_fetch):
        """Test the command tallies mapped/ambiguous/not-found correctly."""
        mock_fetch.return_value = {
            "tvdb_show:74796:s1": {"mal:269": {}},
            "tvdb_show:74796:s17": {"mal:53998": {"14-26": "1-13"}},
        }

        out = StringIO()
        call_command("audit_anime_mal_mapping", stdout=out)
        output = out.getvalue()

        self.assertIn("Maps cleanly: 1", output)
        self.assertIn("Ambiguous/out of range: 1", output)
        self.assertIn("Not found: 1", output)
        self.assertIn("Some Untracked Anime", output)
        self.assertIn("Bleach: Thousand-Year Blood War - The Separation", output)
        self.assertNotIn("Bleach\n", output)  # the cleanly-mapped title isn't listed

    @patch("app.providers.anime_mappings.fetch_mapping_data")
    def test_audit_writes_nothing_to_the_database(self, mock_fetch):
        """Test the command performs zero database writes."""
        mock_fetch.return_value = {"tvdb_show:74796:s1": {"mal:269": {}}}
        before = list(Anime.objects.values_list("id", "progress", "status"))

        call_command("audit_anime_mal_mapping", stdout=StringIO())

        after = list(Anime.objects.values_list("id", "progress", "status"))
        self.assertEqual(before, after)
