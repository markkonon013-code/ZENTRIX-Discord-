import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class SupportWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "support.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.user_id = 101
        self.other_id = 202

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    def assign_role(self, user_id: int, role_key: str) -> None:
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(?,?,?,?)",
                (user_id, role_key, 999, 1000.0),
            )

    def ticket(self, message: str = "Нужна помощь", priority: bool = False) -> int:
        return self.store.create_ticket(self.user_id, self.user_id, message, priority)

    def test_ticket_claim_is_exclusive(self):
        ticket_id = self.ticket()
        self.assertTrue(self.store.claim_support_ticket(ticket_id, self.user_id))
        self.assertFalse(self.store.claim_support_ticket(ticket_id, self.other_id))
        ticket = self.store.ticket_by_id(ticket_id)
        self.assertEqual(ticket["assigned_to"], self.user_id)

    def test_agent_can_release_only_own_assignment(self):
        ticket_id = self.ticket()
        self.assertTrue(self.store.claim_support_ticket(ticket_id, self.user_id))
        self.assertFalse(self.store.release_support_ticket(ticket_id, self.other_id))
        self.assertTrue(self.store.release_support_ticket(ticket_id, self.user_id))
        self.assertIsNone(self.store.ticket_by_id(ticket_id)["assigned_to"])

    def test_escalation_is_persisted_and_prioritized_in_inbox(self):
        ordinary_id = self.ticket("Обычное обращение")
        escalated_id = self.ticket("Сложная проблема")
        self.assertTrue(
            self.store.escalate_support_ticket(escalated_id, self.user_id, "Требуется инженер")
        )
        rows = self.store.support_inbox()
        self.assertEqual(rows[0]["id"], escalated_id)
        self.assertEqual(rows[0]["escalated_by"], self.user_id)
        self.assertEqual(rows[0]["escalation_reason"], "Требуется инженер")
        self.assertEqual(rows[1]["id"], ordinary_id)

    def test_quality_summary_uses_saved_customer_ratings(self):
        with self.store._connect() as db:
            db.execute(
                "INSERT INTO ticket_ratings(ticket_id,peer_id,user_id,rating,created_at) "
                "VALUES(1,101,101,5,1000)"
            )
            db.execute(
                "INSERT INTO ticket_ratings(ticket_id,peer_id,user_id,rating,created_at) "
                "VALUES(2,101,101,2,1001)"
            )
        stats = self.store.support_quality()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["average"], 3.5)
        self.assertEqual(stats["positive"], 1)
        self.assertEqual(stats["negative"], 1)

    async def test_support_agent_can_open_and_claim_queue_item(self):
        self.assign_role(self.user_id, "support_agent")
        ticket_id = self.ticket()
        inbox = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support inbox", {}
        )
        taken = await self.features.handle_message(
            object(), self.user_id, self.user_id, f"/support take {ticket_id}", {}
        )
        self.assertIn(f"#{ticket_id}", inbox)
        self.assertIn("закреплено за вами", taken)
        self.assertEqual(self.store.ticket_by_id(ticket_id)["assigned_to"], self.user_id)

    async def test_user_without_support_role_cannot_open_staff_queue(self):
        ticket_id = self.ticket()
        denied = await self.features.handle_message(
            object(), self.other_id, self.other_id, "/support inbox", {}
        )
        self.assertIn("Недостаточно прав", denied)
        self.assertIsNone(self.store.ticket_by_id(ticket_id)["assigned_to"])


if __name__ == "__main__":
    unittest.main()
