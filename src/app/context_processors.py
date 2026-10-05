# https://docs.djangoproject.com/en/stable/ref/templates/api/#writing-your-own-context-processors

from django.conf import settings
from django.utils import timezone

from app.models import MediaTypes, Sources, Status, UserMessage


def export_vars(request):  # noqa: ARG001
    """Export variables to templates."""
    return {
        "REGISTRATION": settings.REGISTRATION,
        "REDIRECT_LOGIN_TO_SSO": settings.REDIRECT_LOGIN_TO_SSO,
        "IMG_NONE": settings.IMG_NONE,
        "TRACK_TIME": settings.TRACK_TIME,
        "APP_VERSION": settings.VERSION,
    }


def media_enums(request):  # noqa: ARG001
    """Export media enums to templates."""
    return {
        "MediaTypes": MediaTypes,
        "Sources": Sources,
        "Status": Status,
    }


def persistent_messages(request):
    """Return persistent user notifications that have not been shown yet.

    Marks them shown immediately, in this same request, rather than relying
    on a follow-up client call - a page that renders these toasts and is
    then quickly navigated away from (e.g. rewatching episodes back-to-back)
    would cancel that follow-up request, leaving shown_at unset and the same
    toast reappearing on every later page load.
    """
    if not request.user.is_authenticated:
        return {"persistent_messages": []}

    pending_messages = list(
        UserMessage.objects.filter(
            user=request.user,
            shown_at__isnull=True,
        ),
    )
    if pending_messages:
        UserMessage.objects.filter(
            id__in=[message.id for message in pending_messages],
        ).update(shown_at=timezone.now())

    return {"persistent_messages": pending_messages}
