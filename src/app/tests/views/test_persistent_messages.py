from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import UserMessage, UserMessageLevel


class PersistentMessageDoubleRender(TestCase):
    """Reproduces duplicate completion toasts across rapid page loads.

    persistent_messages are marked shown by a client-side follow-up AJAX
    call (hx-trigger="load" on a hidden form), fired *after* the page
    with the toast has rendered. If the user navigates again quickly
    (exactly what happens when rewatching episodes back-to-back through
    the Track Episode modal, which does a full-page redirect per watch),
    the browser cancels that in-flight request before it reaches the
    server, so shown_at never gets set - and the same toast renders again
    on every subsequent page load.
    """

    def setUp(self):
        """Create a logged-in user with one unshown persistent message."""
        self.user = get_user_model().objects.create_user(
            username="test",
            password="12345",  # noqa: S106
        )
        self.client.login(username="test", password="12345")  # noqa: S106
        UserMessage.objects.create(
            user=self.user,
            message="Made in Abyss S1 was marked as completed automatically.",
            level=UserMessageLevel.SUCCESS,
        )

    def test_toast_does_not_reappear_on_next_page_load_without_dismissal(self):
        """Test a toast renders once and doesn't reappear on the next load."""
        first_response = self.client.get(reverse("home"))
        self.assertContains(
            first_response,
            "Made in Abyss S1 was marked as completed automatically.",
        )

        # Simulate the mark-shown AJAX call getting cancelled by navigation -
        # i.e. it never happens before the next page load.
        second_response = self.client.get(reverse("home"))
        self.assertNotContains(
            second_response,
            "Made in Abyss S1 was marked as completed automatically.",
        )
