"""The URL modules must import cleanly in a fresh process."""

import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

SRC = Path(__file__).resolve().parents[2]


class UrlImportOrderTests(SimpleTestCase):
    """Django's startup checks load app.urls before any view imports a provider."""

    def test_app_urls_import_in_a_fresh_process(self):
        """Regression: dashboard used providers.services before it was imported."""
        code = (
            "import django; django.setup(); "
            "import importlib; importlib.import_module('app.urls')"
        )
        result = subprocess.run(  # noqa: S603
            [sys.executable, "-c", code],
            cwd=SRC,
            # Production settings: the test settings happen to import the
            # provider modules earlier and hide the problem.
            env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"},
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
