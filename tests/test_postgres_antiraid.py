import os
import unittest
import uuid
from unittest.mock import patch

from vk_bot.antiraid import AntiRaidGuard


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLAntiRaidTests(unittest.TestCase):
    def setUp(self):
        self.peer_id = 2_000_000_001 + (uuid.uuid4().int % 700_000_000)
        self.environment = patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]})
        self.environment.start()
        self.guard = AntiRaidGuard("unused-local-path.sqlite3")

    def tearDown(self):
        with self.guard._connect() as db:
            db.execute("DELETE FROM antiraid_joins WHERE peer_id=?", (self.peer_id,))
            db.execute("DELETE FROM antiraid_settings WHERE peer_id=?", (self.peer_id,))
        self.environment.stop()

    def test_settings_and_join_detection_persist_in_postgresql(self):
        self.guard.configure(self.peer_id, enabled=True, threshold=3, window_seconds=30)
        self.assertFalse(self.guard.record_join(self.peer_id, 101, now=100)["triggered"])
        self.assertFalse(self.guard.record_join(self.peer_id, 102, now=110)["triggered"])
        result = self.guard.record_join(self.peer_id, 103, now=120)
        self.assertTrue(result["triggered"])
        self.assertEqual(self.guard.status(self.peer_id, now=120)["count"], 3)


if __name__ == "__main__":
    unittest.main()
