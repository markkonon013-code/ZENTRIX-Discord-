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

    def test_support_priority_is_persisted_and_orders_queue(self):
        normal_id = self.ticket("Обычное обращение")
        high_id = self.ticket("Высокий приоритет")
        urgent_id = self.ticket("Критическое обращение")
        low_id = self.ticket("Низкий приоритет")

        self.assertTrue(self.store.set_support_ticket_priority(high_id, "high"))
        self.assertTrue(self.store.set_support_ticket_priority(urgent_id, "urgent"))
        self.assertTrue(self.store.set_support_ticket_priority(low_id, "low"))

        rows = self.store.support_inbox()
        self.assertEqual([row["id"] for row in rows], [urgent_id, high_id, normal_id, low_id])
        self.assertEqual(rows[0]["support_priority"], "urgent")
        self.assertFalse(self.store.set_support_ticket_priority(urgent_id, "invalid"))

    async def test_support_manager_can_change_ticket_priority_and_audit_it(self):
        self.assign_role(self.user_id, "support_lead")
        ticket_id = self.ticket()
        result = await self.features.handle_message(
            object(), self.user_id, self.user_id,
            f"/support priority {ticket_id} urgent", {},
        )
        self.assertIn("критический", result)
        self.assertEqual(self.store.ticket_by_id(ticket_id)["support_priority"], "urgent")
        audit = self.store.recent_audit(self.user_id, limit=5)
        self.assertTrue(any(
            row["action"] == "support_ticket_priority_changed"
            and row["target_id"] == ticket_id
            and "priority=urgent" in row["details"]
            for row in audit
        ))

    async def test_support_agent_cannot_change_ticket_priority(self):
        self.assign_role(self.user_id, "support_agent")
        ticket_id = self.ticket()
        result = await self.features.handle_message(
            object(), self.user_id, self.user_id,
            f"/support priority {ticket_id} high", {},
        )
        self.assertIn("Недостаточно прав", result)
        self.assertEqual(self.store.ticket_by_id(ticket_id)["support_priority"], "normal")

    def test_support_sla_detects_overdue_first_response_by_priority(self):
        normal_id = self.ticket("Обычное обращение")
        urgent_id = self.ticket("Критическое обращение")
        now = 1_800_000_000.0
        with self.store._connect() as db:
            db.execute("UPDATE tickets SET created_at=?,support_priority='normal' WHERE id=?", (now - 25 * 3600, normal_id))
            db.execute("UPDATE tickets SET created_at=?,support_priority='urgent' WHERE id=?", (now - 2 * 3600, urgent_id))
        report = self.store.support_sla_overview(now=now)
        self.assertEqual(report["overdue"], 2)
        self.assertEqual({row["id"] for row in report["overdue_tickets"]}, {normal_id, urgent_id})

    def test_support_sla_auto_escalation_is_atomic_and_only_marks_unanswered_overdue_tickets(self):
        overdue_normal = self.ticket("Просрочено обычное")
        overdue_urgent = self.ticket("Просрочено критическое")
        answered = self.ticket("Уже получил ответ")
        waiting = self.ticket("Ещё в пределах SLA")
        manually_escalated = self.ticket("Уже эскалировано вручную")
        closed = self.ticket("Закрытое обращение")
        now = 1_800_000_000.0
        with self.store._connect() as db:
            db.execute(
                "UPDATE tickets SET created_at=?,support_priority='normal' WHERE id=?",
                (now - 26 * 3600, overdue_normal),
            )
            db.execute(
                "UPDATE tickets SET created_at=?,support_priority='urgent' WHERE id=?",
                (now - 2 * 3600, overdue_urgent),
            )
            db.execute(
                "UPDATE tickets SET created_at=? WHERE id=?",
                (now - 30 * 3600, answered),
            )
            db.execute(
                "UPDATE tickets SET created_at=? WHERE id=?",
                (now - 2 * 3600, waiting),
            )
            db.execute(
                "UPDATE tickets SET created_at=? WHERE id=?",
                (now - 30 * 3600, manually_escalated),
            )
            db.execute(
                "UPDATE tickets SET created_at=? WHERE id=?",
                (now - 30 * 3600, closed),
            )
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (answered, self.user_id, self.other_id, 1, "Ответ оператора", now - 29 * 3600),
            )
        self.assertTrue(
            self.store.escalate_support_ticket(manually_escalated, self.other_id, "Передано руководителю")
        )
        self.assertTrue(self.store.close_ticket_by_id(closed, self.other_id))

        escalated = self.store.auto_escalate_overdue_support_tickets(now=now)

        self.assertEqual({row["id"] for row in escalated}, {overdue_normal, overdue_urgent})
        self.assertTrue(all(row["escalation_reason"].startswith("Автоматическая эскалация") for row in escalated))
        for ticket_id in (overdue_normal, overdue_urgent):
            ticket = self.store.ticket_by_id(ticket_id)
            self.assertEqual(ticket["escalated_by"], 0)
            self.assertEqual(ticket["escalation_reason"], "Автоматическая эскалация: нарушен SLA первого ответа.")
        self.assertEqual(self.store.auto_escalate_overdue_support_tickets(now=now), [])

    async def test_support_sla_uses_first_staff_reply_and_distinguishes_late_response(self):
        on_time_id = self.ticket("Ответили вовремя")
        late_id = self.ticket("Ответили с опозданием")
        now = 1_800_000_000.0
        with self.store._connect() as db:
            db.execute("UPDATE tickets SET created_at=?,support_priority='normal' WHERE id=?", (now - 30 * 3600, on_time_id))
            db.execute("UPDATE tickets SET created_at=?,support_priority='normal' WHERE id=?", (now - 40 * 3600, late_id))
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) VALUES(?,?,?,?,?,?)",
                (on_time_id, self.user_id, self.user_id, 1, "Ответ", now - 29 * 3600),
            )
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) VALUES(?,?,?,?,?,?)",
                (late_id, self.user_id, self.user_id, 1, "Поздний ответ", now - 10 * 3600),
            )
        report = self.store.support_sla_overview(now=now)
        self.assertEqual(report["answered_on_time"], 1)
        self.assertEqual(report["answered_late"], 1)
        self.assertEqual(report["overdue"], 0)

    async def test_support_sla_command_requires_support_view_and_reports_overdue(self):
        ticket_id = self.ticket("Проверка SLA")
        now = __import__("time").time()
        with self.store._connect() as db:
            db.execute("UPDATE tickets SET created_at=? WHERE id=?", (now - 26 * 3600, ticket_id))
        self.assign_role(self.user_id, "support_agent")
        result = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support sla", {}
        )
        self.assertIn("SLA-КОНТРОЛЬ", result)
        self.assertIn(f"#{ticket_id}", result)

    def test_support_analytics_calculates_period_sla_operator_and_rating_metrics(self):
        on_time = self.ticket("Первый ответ вовремя")
        late = self.ticket("Первый ответ поздно")
        closed = self.ticket("Закрытый тикет")
        overdue = self.ticket("Просрочено без ответа")
        old = self.ticket("За пределами периода")
        now = 1_800_000_000.0
        with self.store._connect() as db:
            db.execute("UPDATE tickets SET created_at=?,support_priority='normal' WHERE id=?", (now - 2 * 3600, on_time))
            db.execute("UPDATE tickets SET created_at=?,support_priority='urgent' WHERE id=?", (now - 3 * 3600, late))
            db.execute("UPDATE tickets SET created_at=? WHERE id=?", (now - 4 * 3600, closed))
            db.execute("UPDATE tickets SET created_at=? WHERE id=?", (now - 26 * 3600, overdue))
            db.execute("UPDATE tickets SET created_at=? WHERE id=?", (now - 100 * 86400, old))
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) VALUES(?,?,?,?,?,?)",
                (on_time, self.user_id, self.other_id, 1, "Ответ вовремя", now - 3600),
            )
            db.execute(
                "INSERT INTO ticket_messages(ticket_id,peer_id,author_id,is_staff,message,created_at) VALUES(?,?,?,?,?,?)",
                (late, self.user_id, self.user_id, 1, "Ответ поздно", now - 3600),
            )
            db.execute(
                "UPDATE tickets SET status='closed',closed_by=?,closed_at=? WHERE id=?",
                (self.other_id, now - 1800, closed),
            )
            db.execute(
                "INSERT INTO ticket_ratings(ticket_id,peer_id,user_id,rating,created_at) VALUES(?,?,?,?,?)",
                (closed, self.user_id, self.user_id, 5, now - 900),
            )
        report = self.store.support_analytics(days=7, now=now)
        self.assertEqual(report["created"], 4)
        self.assertEqual(report["closed"], 1)
        self.assertEqual(report["first_responses"], 2)
        self.assertEqual(report["answered_on_time"], 1)
        self.assertEqual(report["answered_late"], 1)
        self.assertEqual(report["overdue_open"], 1)
        self.assertAlmostEqual(report["sla_on_time_percent"], 100 / 3)
        self.assertEqual(report["ratings"], 1)
        self.assertEqual(report["average_rating"], 5.0)
        operators = {row["user_id"]: row for row in report["operators"]}
        self.assertEqual(operators[self.other_id]["first_responses"], 1)
        self.assertEqual(operators[self.other_id]["closed"], 1)
        self.assertEqual(operators[self.other_id]["average_rating"], 5.0)
        self.assertEqual(operators[self.user_id]["late"], 1)
        self.assertEqual(report["open_now"], 5)

    def test_support_analytics_rejects_unsupported_period(self):
        with self.assertRaises(ValueError):
            self.store.support_analytics(days=14)

    async def test_support_analytics_command_requires_analytics_permission(self):
        denied = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support analytics 7", {},
        )
        self.assertIn("Недостаточно прав", denied)
        self.assign_role(self.user_id, "analyst")
        allowed = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support analytics 7", {},
        )
        self.assertIn("АНАЛИТИКА ПОДДЕРЖКИ", allowed)
        self.assertIn("7 ДНЕЙ", allowed)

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


    async def test_support_inbox_is_paginated_and_mine_is_scoped_to_agent(self):
        self.assign_role(self.user_id, "support_agent")
        ticket_ids = [self.ticket(f"Обращение {index}") for index in range(12)]
        for ticket_id in ticket_ids[:2]:
            self.assertTrue(self.store.claim_support_ticket(ticket_id, self.user_id))

        first_page = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support inbox 1", {}
        )
        second_page = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support inbox 2", {}
        )
        mine = await self.features.handle_message(
            object(), self.user_id, self.user_id, "/support mine", {}
        )

        self.assertIn("Страница 1/2", first_page)
        self.assertIn("Следующая: /support inbox 2", first_page)
        self.assertIn("Страница 2/2", second_page)
        self.assertIn(f"#{ticket_ids[0]}", mine)
        self.assertIn(f"#{ticket_ids[1]}", mine)
        self.assertNotIn(f"#{ticket_ids[2]}", mine)

    async def test_support_view_returns_ticket_details_and_conversation(self):
        self.assign_role(self.user_id, "support_agent")
        ticket_id = self.ticket("Не работает команда")
        self.store.add_ticket_message(self.user_id, ticket_id, self.other_id, "Уточняю детали", False)

        result = await self.features.handle_message(
            object(), self.user_id, self.user_id, f"/support view {ticket_id}", {}
        )

        self.assertIn(f"ОБРАЩЕНИЕ #{ticket_id}", result)
        self.assertIn("Не работает команда", result)
        self.assertIn("Уточняю детали", result)

    async def test_support_manager_can_assign_ticket_to_active_agent(self):
        self.assign_role(self.user_id, "support_lead")
        self.assign_role(self.other_id, "support_agent")
        ticket_id = self.ticket()

        result = await self.features.handle_message(
            object(), self.user_id, self.user_id,
            f"/support assign {ticket_id} {self.other_id}", {},
        )

        self.assertIn("назначено оператору", result)
        self.assertEqual(self.store.ticket_by_id(ticket_id)["assigned_to"], self.other_id)

    async def test_agent_cannot_reply_to_ticket_assigned_to_another_agent(self):
        self.assign_role(self.user_id, "support_agent")
        self.assign_role(self.other_id, "support_agent")
        ticket_id = self.ticket()
        self.assertTrue(self.store.claim_support_ticket(ticket_id, self.other_id))

        class NonAdminBot:
            async def is_chat_admin(self, peer_id, user_id):
                return False

        result = await self.features.handle_message(
            NonAdminBot(), self.user_id, self.user_id,
            f"/ticketreply {ticket_id} Ответ оператора", {},
        )

        self.assertIn("закреплено за другим оператором", result)
        self.assertEqual(len(self.store.ticket_by_id(ticket_id)["messages"]), 0)

    def test_support_queue_summary_counts_open_and_closed_tickets(self):
        first = self.ticket("Открыто без назначения")
        second = self.ticket("Открыто в работе")
        third = self.ticket("Будет закрыто")
        self.assertTrue(self.store.claim_support_ticket(second, self.other_id))
        self.assertTrue(self.store.close_ticket_by_id(third, self.other_id))

        summary = self.store.support_queue_summary()

        self.assertEqual(summary["open"], 2)
        self.assertEqual(summary["unassigned"], 1)
        self.assertEqual(summary["assigned"], 1)
        self.assertEqual(summary["escalated"], 0)
        self.assertGreaterEqual(summary["closed_24h"], 1)


if __name__ == "__main__":
    unittest.main()
