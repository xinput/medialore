from django.test import SimpleTestCase

from app.concerts.text import (
    is_addon_product,
    is_seating_product,
    is_tribute,
    norm_name,
)


class NormName(SimpleTestCase):
    """Norm name tests."""

    def test_norm_name(self):
        """Norm name."""
        self.assertEqual(norm_name("ABÉLARD"), "abelard")
        self.assertEqual(norm_name("Simon & Garfunkel"), "simon and garfunkel")
        self.assertEqual(norm_name("  Die   Ärzte "), "die arzte")


class ProductChecks(SimpleTestCase):
    """Product checks tests."""

    def test_addon_products(self):
        """Addon products."""
        self.assertTrue(
            is_addon_product(
                "GENERAL CAMPING + PARKING - Rock am Ring 2027", ["Rock am Ring"]
            )
        )
        self.assertTrue(
            is_addon_product("CAR & TENT CAMPING - Rock am Ring 2027", ["Rock am Ring"])
        )
        self.assertTrue(
            is_addon_product(
                "CAR / CARAVAN POWER PLAKETTE - Zone B - Rock am Ring 2027",
                ["Rock am Ring"],
            )
        )
        self.assertTrue(
            is_addon_product("VIP UPGRADE - Weekend - Rock am Ring 2027", [])
        )

    def test_band_names_are_not_addons(self):
        """Band names are not addons."""
        self.assertFalse(is_addon_product("Tokio Hotel - Live 2026", ["Tokio Hotel"]))
        self.assertFalse(
            is_addon_product("FESTIVAL TICKET - Rock am Ring 2027", ["Rock am Ring"])
        )

    def test_seating(self):
        """Seating."""
        self.assertTrue(
            is_seating_product(
                "Loge / Premiumbereich - koRn - EURO TOUR 2026", ["koRn"]
            )
        )
        self.assertFalse(is_seating_product("koRn - EURO TOUR 2026", ["koRn"]))

    def test_tribute(self):
        """Tribute."""
        self.assertTrue(is_tribute("KoRn SK - A Tribute to KoRn"))
        self.assertTrue(is_tribute("Die Toten Hosen Coverband"))
        self.assertFalse(is_tribute("koRn - EURO TOUR 2026"))
