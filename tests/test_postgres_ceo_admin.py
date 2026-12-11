import os
import unittest
import uuid
from unittest.mock import patch

from vk_bot.ceo_admin import CEOAdminStore


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "PostgreSQL CI service is not configured")
class PostgreSQLCEOAdminTests(unittest.TestCase):
    def setUp(self):
        self.user_id = 1_300_000_000 + (uuid.uuid4().int % 600_000_000)
        self.chat_id = 2_000_000_001 + (uuid.uuid4().int % 700_000_000)
        self.environment = patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]})
        self.environment.start()
        self.store = CEOAdminStore("unused-local-path.sqlite3")

    def tearDown(self):
        with self.store._connect() as db:
            db.execute("DELETE FROM department_curators WHERE user_id=?", (self.user_id,))
            db.execute("DELETE FROM global_blacklist WHERE target_id IN (?,?)", (self.user_id, self.chat_id))
            db.execute("DELETE FROM project_settings WHERE setting_key=?", ("pg-test-" + str(self.user_id),))
        self.environment.stop()

    def test_curators_blacklist_and_maintenance_persist(self):
        self.store.set_curator(self.user_id, "Поддержка", 777)
        self.assertTrue(self.store.is_curator(self.user_id, "support"))
        self.assertTrue(any(row["user_id"] == self.user_id for row in self.store.list_curators()))

        self.store.set_blacklist("chat", self.chat_id, 777, "integration test")
        self.assertEqual(self.store.is_blacklisted("chat", self.chat_id)["reason"], "integration test")
        self.assertTrue(self.store.remove_blacklist("chat", self.chat_id))
        self.assertIsNone(self.store.is_blacklisted("chat", self.chat_id))

        self.store.set_maintenance(True, 777)
        self.assertTrue(self.store.maintenance_enabled())
        self.store.set_maintenance(False, 777)
        self.assertFalse(self.store.maintenance_enabled())


if __name__ == "__main__":
    unittest.main()