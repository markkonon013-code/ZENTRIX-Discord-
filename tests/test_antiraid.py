import tempfile
import unittest
from pathlib import Path

from vk_bot.antiraid import AntiRaidGuard


class AntiRaidGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.guard = AntiRaidGuard(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_disabled_by_default_and_does_not_trigger(self):
        result = self.guard.record_join(2000000001, 101, now=100)
        self.assertFalse(result["enabled"])
        self.assertFalse(result["triggered"])

    def test_detects_join_spike_only_after_threshold(self):
        self.guard.configure(2000000001, enabled=True, threshold=3, window_seconds=30)
        self.assertFalse(self.guard.record_join(2000000001, 1, now=100)["triggered"])
        self.assertFalse(self.guard.record_join(2000000001, 2, now=110)["triggered"])
        self.assertTrue(self.guard.record_join(2000000001, 3, now=120)["triggered"])

    def test_alert_has_cooldown(self):
        self.guard.configure(2000000001, enabled=True, threshold=3, window_seconds=30)
        for uid, stamp in ((1, 100), (2, 101)):
            self.guard.record_join(2000000001, uid, now=stamp)
        self.assertTrue(self.guard.record_join(2000000001, 3, now=102)["triggered"])
        self.assertFalse(self.guard.record_join(2000000001, 4, now=103)["triggered"])

    def test_window_excludes_old_joins(self):
        self.guard.configure(2000000001, enabled=True, threshold=3, window_seconds=30)
        self.guard.record_join(2000000001, 1, now=100)
        self.guard.record_join(2000000001, 2, now=120)
        result = self.guard.record_join(2000000001, 3, now=131)
        self.assertFalse(result["triggered"])
        self.assertEqual(result["count"], 2)

    def test_status_counts_unique_users_like_detection(self):
        self.guard.configure(2000000001, enabled=True, threshold=10, window_seconds=300)
        self.guard.record_join(2000000001, 101, now=100)
        self.guard.record_join(2000000001, 101, now=161)
        self.guard.record_join(2000000001, 202, now=162)

        state = self.guard.status(2000000001, now=163)
        self.assertEqual(state["count"], 2)

    def test_duplicate_join_event_for_same_user_is_counted_once(self):
        self.guard.configure(2000000001, enabled=True, threshold=3, window_seconds=30)
        self.guard.record_join(2000000001, 101, now=100)
        duplicate = self.guard.record_join(2000000001, 101, now=110)
        self.assertEqual(duplicate["count"], 1)
        self.assertFalse(duplicate["triggered"])

    def test_join_retention_prunes_expired_rows_across_inactive_chats(self):
        self.guard.record_join(2000000001, 101, now=100)
        self.guard.record_join(2000000002, 202, now=100)
        self.guard.record_join(2000000003, 303, now=450)

        with self.guard._connect() as db:
            rows = db.execute(
                "SELECT peer_id,user_id,joined_at FROM antiraid_joins ORDER BY peer_id"
            ).fetchall()

        self.assertEqual([(row["peer_id"], row["user_id"]) for row in rows], [(2000000003, 303)])

    def test_settings_are_scoped_to_conversation(self):
        self.guard.configure(2000000001, enabled=True, threshold=4)
        self.assertTrue(self.guard.status(2000000001)["enabled"])
        self.assertFalse(self.guard.status(2000000002)["enabled"])

    def test_threshold_and_window_are_validated(self):
        with self.assertRaises(ValueError):
            self.guard.configure(2000000001, threshold=2)
        with self.assertRaises(ValueError):
            self.guard.configure(2000000001, window_seconds=5)


if __name__ == "__main__":
    unittest.main()
