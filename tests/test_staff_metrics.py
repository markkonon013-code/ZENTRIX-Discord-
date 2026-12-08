import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from vk_bot.ceo_admin import CEOAdminStore
from vk_bot.features import CommunityStore
from vk_bot.service_chats import ServiceChatRegistry


class StaffActivityMetricsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "staff.sqlite3"
        self.community = CommunityStore(str(self.path))
        ServiceChatRegistry(self.path)
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS system_role_assignments "
                "(user_id INTEGER NOT NULL, role_key TEXT NOT NULL, granted_by INTEGER, granted_at REAL)"
            )
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(501,'support_agent',900,?)",
                (time.time(),),
            )
        self.ceo = CEOAdminStore(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_real_warning_ticket_and_rating_events_are_reported(self):
        self.community.add_warning(2_000_000_001, 700, 501, "spam")
        self.community.add_warning(2_000_000_002, 701, 501, "flood")

        ticket_id = self.community.create_ticket(2_000_000_001, 702, "Need help")
        self.assertTrue(self.community.close_ticket(2_000_000_001, ticket_id, 501))
        self.assertFalse(self.community.close_ticket(2_000_000_001, ticket_id, 501))

        self.assertEqual(
            self.community.rate_ticket(2_000_000_001, ticket_id, 702, 5),
            (True, "Спасибо! Оценка ответа сохранена."),
        )
        # A revised rating replaces the previous score instead of counting twice.
        self.assertTrue(self.community.rate_ticket(2_000_000_001, ticket_id, 702, 4)[0])

        report = self.ceo.staff_report(7)
        row = next(item for item in report if item["user_id"] == 501)
        self.assertEqual(row["warns"], 2)
        self.assertEqual(row["tickets_closed"], 1)
        self.assertEqual(row["chats_checked"], 2)
        self.assertEqual(row["rating_sum"], 4)
        self.assertEqual(row["rating_count"], 1)
        self.assertEqual(row["rating"], 4.0)
        self.assertEqual(row["actions_7d"], 4)

    def test_activity_older_than_report_window_is_excluded(self):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "INSERT INTO staff_activity(vk_id,peer_id,action,reference_id,value,created_at) "
                "VALUES(501,2000000001,'warning_issued',999,1,?)",
                (time.time() - 8 * 86400,),
            )
        report = self.ceo.staff_report(7)
        row = next(item for item in report if item["user_id"] == 501)
        self.assertEqual(row["warns"], 0)
        self.assertEqual(row["actions_7d"], 0)
        self.assertEqual(row["chats_checked"], 0)

    def test_staff_report_handles_legacy_database_without_activity_table(self):
        legacy_path = Path(self.temp.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as db:
            db.execute(
                "CREATE TABLE system_role_assignments "
                "(user_id INTEGER NOT NULL, role_key TEXT NOT NULL)"
            )
            db.execute("INSERT INTO system_role_assignments VALUES(501,'support_agent')")
            db.execute(
                "CREATE TABLE admin_logs(actor_id INTEGER,action TEXT,target_id INTEGER,details TEXT,created_at REAL)"
            )
            db.execute(
                "CREATE TABLE department_curators(user_id INTEGER,department TEXT)"
            )
        legacy = CEOAdminStore(legacy_path).staff_report(7)
        self.assertEqual(len(legacy), 1)
        self.assertEqual(legacy[0]["user_id"], 501)
        self.assertEqual(legacy[0]["warns"], 0)


if __name__ == "__main__":
    unittest.main()
