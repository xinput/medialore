"""Persistent user messages shown as toasts."""

from django.conf import settings
from django.db import models

from app.models.choices import UserMessageLevel


class UserMessage(models.Model):
    """Persistent user notification shown in the toast UI."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    level = models.CharField(
        max_length=20,
        choices=UserMessageLevel,
        default=UserMessageLevel.INFO,
    )
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    shown_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options for the model."""

        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["user", "shown_at"],
                name="app_umsg_user_shown_idx",
            ),
        ]

    def __str__(self):
        """Return the message text."""
        return self.message

    @property
    def tags(self):
        """Return a Django-messages-compatible level tag."""
        return self.level
