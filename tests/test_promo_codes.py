import tempfile
import unittest
from pathlib import Path

from vk_bot.promo_codes import PromoManager
from vk_bot.subscriptions import SubscriptionManager


class PromoManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "promos.sqlite3"
        self.subscriptions = SubscriptionManager(self.path, level_ids={})
        self.manager = PromoManager(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_manual_grant_creates_expiring_subscription(self):
        result = self.manager.grant(101, 2, 30, 900)
        state = self.subscriptions.get(101)
        self.assertEqual(state["tier"], 2)
        self.assertEqual(state["status"], "active")
        self.assertGreater(result["expires_at"], state["updated_at"] if "updated_at" in state else 0)

    def test_promo_redemption_is_single_use_per_user(self):
        self.manager.create("WELCOME_7", 1, 7, 2, 900)
        first = self.manager.redeem(101, "welcome_7")
        second = self.manager.redeem(101, "WELCOME_7")
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertIn("уже активировали", second["message"])

    def test_promo_activation_limit_is_enforced(self):
        self.manager.create("LIMIT1", 3, 14, 1, 900)
        self.assertTrue(self.manager.redeem(101, "LIMIT1")["ok"])
        denied = self.manager.redeem(202, "LIMIT1")
        self.assertFalse(denied["ok"])
        self.assertIn("Лимит", denied["message"])

    def test_duplicate_codes_and_invalid_tiers_are_rejected(self):
        self.manager.create("DUPLICATE", 1, 5, 10, 900)
        with self.assertRaises(ValueError):
            self.manager.create("duplicate", 1, 5, 10, 900)
        with self.assertRaises(ValueError):
            self.manager.create("BADTIER", 4, 5, 10, 900)

    def test_redeemed_code_is_case_insensitive(self):
        self.manager.create("CASE123", 1, 3, 5, 900)
        self.assertTrue(self.manager.redeem(101, "case123")["ok"])


if __name__ == "__main__":
    unittest.main()