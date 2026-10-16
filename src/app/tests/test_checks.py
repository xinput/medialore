"""Tests for the Medialore system checks."""

from django.test import SimpleTestCase, override_settings

from app.checks import check_secret_key


@override_settings(DEBUG=False, TESTING=False)
class SecretKeyCheckTests(SimpleTestCase):
    """check_secret_key refuses public keys outside of DEBUG and tests."""

    def test_builtin_default_is_an_error(self):
        """The old built-in default fails."""
        with self.settings(SECRET_KEY="ifx7bdUWo5EwC2NQNihjRjOrW00Cdv5Y"):  # noqa: S106
            errors = check_secret_key(None)
        self.assertEqual([e.id for e in errors], ["medialore.E001"])

    def test_compose_example_is_an_error(self):
        """The compose example value fails."""
        with self.settings(SECRET_KEY="longstring"):  # noqa: S106
            self.assertEqual(len(check_secret_key(None)), 1)

    def test_random_key_passes(self):
        """A real key passes."""
        with self.settings(SECRET_KEY="9f2c" * 16):
            self.assertEqual(check_secret_key(None), [])

    @override_settings(DEBUG=True)
    def test_debug_skips_the_check(self):
        """Local development keeps the default."""
        with self.settings(SECRET_KEY="longstring"):  # noqa: S106
            self.assertEqual(check_secret_key(None), [])
