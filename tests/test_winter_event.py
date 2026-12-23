from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from vk_bot.features import CommunityStore
from vk_bot.winter_event import EVENT_START, EVENT_END, WinterEventManager


class WinterEventTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp.name) / "winter.sqlite3"))
        self.event = WinterEventManager(self.store)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_calendar_starts_on_december_23_and_has_fourteen_days(self) -> None:
        now = datetime(2026, 12, 23, 12)
        calendar = self.event.calendar(101, now)
        self.assertEqual(calendar["status"], "active")
        self.assertEqual(calendar["day"], 1)
        self.assertEqual(len(calendar["days"]), 14)
        self.assertTrue(calendar["days"][0]["unlocked"])
        self.assertFalse(calendar["days"][1]["unlocked"])

    def test_advent_claim_is_idempotent_and_old_unlocked_days_can_be_claimed(self) -> None:
        now = datetime(2026, 12, 25, 12)
        first = self.event.claim_day(101, 1, now)
        self.assertTrue(first["ok"])
        self.assertEqual(first["reward"], 10)
        duplicate = self.event.claim_day(101, 1, now)
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["reason"], "already_claimed")
        self.assertTrue(self.event.claim_day(101, 3, now)["ok"])
        self.assertEqual(self.event.calendar(101, now)["points"], 25)

    def test_future_day_is_locked(self) -> None:
        result = self.event.claim_day(101, 2, datetime(2026, 12, 23, 12))
        self.assertEqual(result["reason"], "day_locked")

    def test_quest_rewards_once_per_day(self) -> None:
        now = datetime(2026, 12, 23, 12)
        self.assertTrue(self.event.answer_quest(101, "ZENTRIX", now)["ok"])
        duplicate = self.event.answer_quest(101, "zentrix", now)
        self.assertEqual(duplicate["reason"], "already_completed")
        self.assertEqual(self.event.calendar(101, now)["points"], 20)

    def test_wrong_quest_answer_does_not_reward(self) -> None:
        result = self.event.answer_quest(101, "wrong", datetime(2026, 12, 23, 12))
        self.assertEqual(result["reason"], "incorrect_answer")
        self.assertEqual(self.event.calendar(101, datetime(2026, 12, 23, 12))["points"], 0)

    def test_event_closes_after_january_5(self) -> None:
        self.assertEqual(self.event.event_state(datetime(2027, 1, 5, 12))["status"], "active")
        self.assertEqual(self.event.event_state(datetime(2027, 1, 6, 12))["status"], "finished")
        self.assertEqual(EVENT_START.isoformat(), "2026-12-23")
        self.assertEqual(EVENT_END.isoformat(), "2027-01-05")


if __name__ == "__main__":
    unittest.main()
