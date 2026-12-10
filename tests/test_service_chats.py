import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vk_bot.service_chats import ROLE_RANKS, ServiceChatRegistry, is_ceo
from vk_bot.system_roles import ROLE_DEFINITIONS


class ServiceChatRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "test.sqlite3"
        with __import__("sqlite3").connect(self.path) as db:
            db.executescript("""
                CREATE TABLE users(vk_id INTEGER PRIMARY KEY, global_role TEXT NOT NULL DEFAULT 'user', updated_at REAL DEFAULT 0);
                CREATE TABLE system_role_assignments(user_id INTEGER NOT NULL, role_key TEXT NOT NULL);
                CREATE TABLE staff_stats(vk_id INTEGER PRIMARY KEY, warns INTEGER DEFAULT 0, tickets_closed INTEGER DEFAULT 0, chats_checked INTEGER DEFAULT 0, rating_sum INTEGER DEFAULT 0, rating_count INTEGER DEFAULT 0, hired_at REAL);
            """)
        self.registry = ServiceChatRegistry(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_register_list_and_remove_service_chat(self):
        self.registry.register(2000000001, "Кураторы", 3, 1001)
        self.assertEqual(self.registry.get(2000000001)["min_role_level"], 3)
        self.assertEqual(len(self.registry.list_all()), 1)
        self.assertTrue(self.registry.remove(2000000001))
        self.assertFalse(self.registry.list_all())

    def test_each_service_chat_can_have_an_independent_access_level(self):
        self.registry.register(2000000001, "Кураторы", 2, 1001)
        self.registry.register(2000000002, "Руководство", 4, 1001)

        self.assertTrue(self.registry.set_min_role_level(2000000001, 3, 1002))
        self.assertEqual(self.registry.get(2000000001)["min_role_level"], 3)
        self.assertEqual(self.registry.get(2000000002)["min_role_level"], 4)
        self.assertFalse(self.registry.set_min_role_level(2000000003, 1, 1002))

    def test_set_service_chat_level_rejects_invalid_level(self):
        with self.assertRaises(ValueError):
            self.registry.set_min_role_level(2000000001, 5, 1002)

    def test_staff_access_uses_global_role_and_system_roles(self):
        with __import__("sqlite3").connect(self.path) as db:
            db.execute("INSERT INTO users(vk_id,global_role) VALUES(1,'user')")
            db.execute("INSERT INTO system_role_assignments(user_id,role_key) VALUES(1,'support_agent')")
        self.assertEqual(self.registry.staff_access(1)["rank"], 2)
        self.assertFalse(self.registry.staff_access(2)["active"])

    def test_demoteall_archives_staff_and_removes_roles(self):
        with __import__("sqlite3").connect(self.path) as db:
            db.execute("INSERT INTO users(vk_id,global_role) VALUES(1,'support_agent')")
            db.execute("INSERT INTO system_role_assignments(user_id,role_key) VALUES(1,'support_agent')")
            db.execute("INSERT INTO staff_stats(vk_id,hired_at) VALUES(1,123)")
        count = self.registry.demote_staff(1, 99, "reason")
        self.assertEqual(count, 1)
        self.assertEqual(self.registry.staff_access(1)["rank"], 0)
        with __import__("sqlite3").connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM staff_stats WHERE vk_id=1").fetchone()[0], "dismissed")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM staff_history WHERE vk_id=1").fetchone()[0], 1)

    def test_registry_creates_staff_stats_when_missing(self):
        with __import__("sqlite3").connect(self.path) as db:
            columns = {
                row[1] for row in db.execute("PRAGMA table_info(staff_stats)").fetchall()
            }
        self.assertTrue({"vk_id", "status", "dismissed_at", "dismissed_by", "dismissal_reason"} <= columns)

    def test_all_staff_roles_have_a_rank(self):
        non_staff_statuses = {
            "vip_user", "premium_user", "verified_user",
            "beta_tester", "trusted_user", "observer",
        }
        self.assertEqual(
            set(ROLE_RANKS),
            set(ROLE_DEFINITIONS) - non_staff_statuses,
        )
        self.assertTrue(all(1 <= rank <= 4 for rank in ROLE_RANKS.values()))

    def test_owner_list_is_external_to_database(self):
        with patch.dict(os.environ, {"OWNER_IDS": "100,200"}, clear=True):
            self.assertTrue(is_ceo(100))
            self.assertFalse(is_ceo(300))

    def test_legacy_and_zentrix_owner_variables_are_combined(self):
        with patch.dict(
            os.environ,
            {"OWNER_IDS": "100,200", "ZENTRIX_OWNER_IDS": "300;400"},
            clear=True,
        ):
            self.assertEqual({100, 200, 300, 400}, set(__import__(
                "vk_bot.service_chats", fromlist=["owner_ids"]
            ).owner_ids()))

    def test_malformed_owner_configuration_fails_closed(self):
        with patch.dict(
            os.environ,
            {"OWNER_IDS": "100,not-a-vk-id", "ZENTRIX_OWNER_IDS": "200"},
            clear=True,
        ):
            self.assertFalse(is_ceo(100))
            self.assertFalse(is_ceo(200))


if __name__ == "__main__":
    unittest.main()
