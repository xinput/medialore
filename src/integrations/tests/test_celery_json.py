"""Tests that Celery task messages are JSON.

Pickle lets anyone who can write to Redis run code in the worker, so task
arguments have to be plain data.
"""

import json
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from integrations import tasks

CSV_BYTES = "title,ÿ\nAmélie,1\n".encode()

UPLOAD_IMPORTS = [
    # (url name, form field, task name, importer module attribute)
    ("import_yamtrack", "yamtrack_csv", "import_yamtrack", "yamtrack"),
    ("import_hltb", "hltb_csv", "import_hltb", "hltb"),
    ("import_imdb", "imdb_csv", "import_imdb", "imdb"),
    ("import_goodreads", "goodreads_csv", "import_goodreads", "goodreads"),
]


class CelerySerializerSettingsTests(TestCase):
    """Celery is configured for JSON only."""

    def test_tasks_are_serialized_as_json(self):
        """Tasks are sent as JSON."""
        self.assertEqual(settings.CELERY_TASK_SERIALIZER, "json")

    def test_pickle_messages_are_not_accepted(self):
        """The worker rejects pickled messages."""
        self.assertEqual(settings.CELERY_ACCEPT_CONTENT, ["application/json"])


class UploadImportTaskArgsTests(TestCase):
    """CSV import views send the file as plain data."""

    def setUp(self):
        """Log a user in."""
        self.credentials = {"username": "test", "password": "12345"}
        self.user = get_user_model().objects.create_user(**self.credentials)
        self.client.force_login(self.user)

    def test_upload_views_enqueue_json_args_that_round_trip_the_file(self):
        """The importer reads back the exact uploaded bytes."""
        for url_name, field, task_name, module in UPLOAD_IMPORTS:
            with self.subTest(url_name):
                task = getattr(tasks, task_name)
                upload = SimpleUploadedFile("export.csv", CSV_BYTES)
                with patch.object(task, "delay") as mock_delay:
                    self.client.post(
                        reverse(url_name),
                        {field: upload, "mode": "new"},
                    )

                mock_delay.assert_called_once()
                kwargs = mock_delay.call_args.kwargs
                # What the broker would carry.
                kwargs = json.loads(json.dumps(kwargs))

                with patch(
                    f"integrations.tasks.{module}.importer",
                    return_value=({}, []),
                ) as mock_importer:
                    task(**kwargs)

                file = mock_importer.call_args.args[0]
                self.assertEqual(file.read(), CSV_BYTES)
