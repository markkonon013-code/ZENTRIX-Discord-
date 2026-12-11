import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from vk_bot.subscriptions import SubscriptionManager


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLSubscriptionTests(unittest.TestCase):
    def test_callback_processing_is_persistent_and_idempotent(self):
        user_id = 10**12 + (uuid.uuid4().int % 10**9)
        event_id = f"postgres-subscription-{uuid.uuid4()}"
        payload = {
            "type": "donut_subscription_create",
            "event_id": event_id,
            "object": {
                "user_id": user_id,
                "level_id": "101",
                "next_payment_date": time.time() + 3600,
            },
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]}
        ):
            manager = SubscriptionManager(
                Path(directory) / "unused.sqlite3",
                {"vip": "101", "prime": "202", "ultimate": "303"},
            )
            first = manager.apply_event(payload)
            second = manager.apply_event(payload)

            self.assertTrue(first["handled"])
            self.assertEqual(first["tier"], 1)
            self.assertTrue(second["duplicate"])
            self.assertTrue(manager.has_tier(user_id, 1))
            self.assertEqual(manager.get(user_id)["status"], "active")


if __name__ == "__main__":
    unittest.main()
