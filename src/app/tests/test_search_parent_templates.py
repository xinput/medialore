"""Titles in the parent search results must not break out of the JS string."""

from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import SimpleTestCase

TITLE = "Grey's Anatomy');alert(1);('"


def result(**item):
    """Return a fake tracked media row."""
    return SimpleNamespace(id=7, item=SimpleNamespace(**item))


def onclick_of(html):
    """Return the onclick attribute of the first result button."""
    return html.split('onclick="', 1)[1].split('">', 1)[0]


class SearchParentTemplateTests(SimpleTestCase):
    """The onclick handlers escape titles with escapejs."""

    def test_tv_title_is_escaped(self):
        """No raw quote from the title ends up in the onclick handler."""
        html = render_to_string(
            "app/components/search_parent_tv.html",
            {"results": [result(title=TITLE)]},
        )
        onclick = onclick_of(html)
        self.assertIn("Grey\\u0027s Anatomy\\u0027)", onclick)
        self.assertNotIn("&#x27;", onclick)

    def test_season_title_is_escaped(self):
        """The season variant escapes the title as well."""
        html = render_to_string(
            "app/components/search_parent_season.html",
            {"results": [result(title=TITLE, season_number=2)]},
        )
        onclick = onclick_of(html)
        self.assertIn("of Grey\\u0027s Anatomy\\u0027)", onclick)
        self.assertNotIn("&#x27;", onclick)
