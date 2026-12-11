import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from vk_bot.promo_codes import PromoManager
from vk_bot.subscriptions import SubscriptionManager


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLPromoManagerTests(unittest.TestCase):
    def setUp(self):
        self.user_ids = [1_100_000_000_000 + (uuid.uuid4().int % 1_000_000_000) for _ in range(3)]
        self.code = "PG" + uuid.uuid4().hex[:12].upper()
        self.environment = patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]})
        self.environment.start()
        self.subscriptions = SubscriptionManager(Path("unused-subscriptions.sqlite3"), level_ids={})
        self.manager = PromoManager(Path("unused-promos.sqlite3"))

    def tearDown(self):
        with self.manager._connect() as db:
            db.execute("DELETE FROM promo_redemptions WHERE code=?", (self.code,))
            db.execute("DELETE FROM promocodes WHERE code=?", (self.code,))
            db.execute("DELETE FROM subscriptions WHERE user_id IN (?,?,?)", tuple(self.user_ids))
        self.environment.stop()

    def test_promo_redemption_and_activation_limit_are_transactional(self):
        self.manager.create(self.code, 2, 14, 1, 777)
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda uid: self.manager.redeem(uid, self.code), self.user_ids[:2]))
        self.assertEqual(sum(1 for result in results if result["ok"]), 1)
        denied = next(result for result in results if not result["ok"])
        self.assertIn("Лимит", denied["message"])

    def test_manual_grant_updates_subscription(self):
        result = self.manager.grant(self.user_ids[2], 3, 5, 777)
        state = self.subscriptions.get(self.user_ids[2])
        self.assertEqual(result["tier"], 3)
        self.assertEqual(state["tier"], 3)
        self.assertEqual(state["status"], "active")


if __name__ == "__main__":
    unittest.main()