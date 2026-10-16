"""Django system checks.

``manage.py migrate`` runs them in the entrypoint, so an error here stops the
container before gunicorn starts.
"""

from django.conf import settings
from django.core.checks import Error, register


@register()
def check_secret_key(app_configs, **kwargs):  # noqa: ARG001
    """Refuse a publicly known SECRET_KEY outside of DEBUG and tests.

    With a known key anyone can forge session cookies and decrypt the stored
    import tokens, which are encrypted with a key derived from SECRET_KEY.
    """
    if settings.DEBUG or settings.TESTING:
        return []
    if not settings.SECRET_KEY or settings.SECRET_KEY in settings.INSECURE_SECRET_KEYS:
        return [
            Error(
                "SECRET is unset or set to a public example value.",
                hint=(
                    "Set SECRET (or SECRET_FILE) to a long random value, e.g. "
                    "the output of `openssl rand -hex 32`. Changing it logs "
                    "everyone out and Trakt has to be connected again."
                ),
                id="medialore.E001",
            ),
        ]
    return []
