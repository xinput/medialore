"""Rendered-template checks for the Medialore brand lockup."""

import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

UserModel = get_user_model()

# sidebar + phone header both render the emblem on every base page
EMBLEMS_PER_PAGE = 2


class BrandTemplateTest(TestCase):
    """The emblem and wordmark render correctly in page chrome."""

    def test_base_page_emblem_ids_are_unique(self):
        """Test two emblems on one page never share SVG ids."""
        user = UserModel.objects.create_user(username="brand", password="pw-12345")  # noqa: S106
        self.client.force_login(user)
        html = self.client.get("/").content.decode()
        ids = re.findall(r'id="(ml-[^"]+)"', html)
        assert len(ids) == len(set(ids))  # noqa: S101
        assert len([i for i in ids if i.startswith("ml-sphere-")]) >= EMBLEMS_PER_PAGE  # noqa: S101

    def test_login_page_shows_lockup_and_tagline(self):
        """Test the login page shows the lockup and the tagline."""
        html = self.client.get(reverse("account_login")).content.decode()
        assert 'aria-label="Medialore"' in html  # noqa: S101
        assert "Your media. Your history. All in one place." in html  # noqa: S101
        assert ">almanac<" not in html.lower()  # noqa: S101

    def test_lockup_renders_no_template_comment_text(self):
        """Test the SVG includes leave no comment text in the page.

        Django's {# #} comments are single-line only; a multi-line one is
        rendered as text and widens the phone header past the screen.
        """
        html = self.client.get(reverse("account_login")).content.decode()
        assert "{#" not in html  # noqa: S101
        assert "#}" not in html  # noqa: S101
