import tempfile
import time
import unittest
from pathlib import Path

from vk_bot.subscriptions import SubscriptionManager


class SubscriptionManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = SubscriptionManager(
            Path(self.temp.name) / "test.sqlite3",
            {"vip": "101", "prime": "202", "ultimate": "303"},
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_create_and_prolonged_events_map_level_ids(self):
        for event, level_id, expected in (
            ("donut_subscription_create", "101", 1),
            ("donut_subscription_prolonged", "202", 2),
            ("donut_subscription_prolonged", "303", 3),
        ):
            result = self.manager.apply_event({
                "type": event,
                "object": {"user_id": 42, "level_id": level_id, "next_payment_date": time.time() + 3600},
            })
            self.assertTrue(result["handled"])
            self.assertEqual(result["tier"], expected)
            self.assertTrue(self.manager.has_tier(42, expected))

    def test_duplicate_callback_event_is_idempotent(self):
        payload = {
            "type": "donut_subscription_create",
            "event_id": "vk-donut-event-001",
            "object": {
                "user_id": 42,
                "level_id": "202",
                "next_payment_date": time.time() + 3600,
            },
        }
        first = self.manager.apply_event(payload)
        second = self.manager.apply_event(payload)

        self.assertTrue(first["handled"])
        self.assertEqual(first["tier"], 2)
        self.assertTrue(second["handled"])
        self.assertTrue(second["duplicate"])
        self.assertTrue(self.manager.has_tier(42, 2))

    def test_unknown_level_is_not_granted(self):
        result = self.manager.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 42, "level_id": "unknown"},
        })
        self.assertFalse(result["handled"])
        self.assertFalse(self.manager.has_tier(42, 1))

    def test_expired_event_resets_tier_without_deleting_record(self):
        self.manager.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 42, "level_id": "303"},
        })
        result = self.manager.apply_event({
            "type": "donut_subscription_expired",
            "object": {"user_id": 42},
        })
        self.assertEqual(result["tier"], 0)
        self.assertEqual(self.manager.get(42)["status"], "expired")
        self.assertFalse(self.manager.has_tier(42, 1))

    def test_stale_expiry_does_not_revoke_a_renewed_subscription(self):
        self.manager.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 42, "level_id": "101", "next_payment_date": time.time() + 3600},
        })
        result = self.manager.apply_event({
            "type": "donut_subscription_expired",
            "object": {"user_id": 42},
        })
        self.assertEqual(result["reason"], "stale_expiry_event")
        self.assertTrue(self.manager.has_tier(42, 1))

    def test_expiry_is_enforced_when_callback_is_delayed(self):
        self.manager.apply_event({
            "type": "donut_subscription_create",
            "object": {"user_id": 42, "level_id": "101", "next_payment_date": time.time() - 5},
        })
        self.assertEqual(self.manager.get(42)["tier"], 0)


if __name__ == "__main__":
    unittest.main()
