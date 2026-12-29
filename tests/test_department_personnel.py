import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class DepartmentPersonnelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "personnel.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.peer_id = 2000000001
        self.actor_id = 900
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (self.actor_id, "developer", self.actor_id, 1000.0),
            )

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    async def command(self, command):
        return await self.features.handle_message(object(), self.peer_id, self.actor_id, command, {})

    def role_keys(self, user_id):
        return {item["key"] for item in self.features.system_roles.user_roles(user_id)}

    async def test_appointment_promotion_transfer_and_dismissal(self):
        result = await self.command("/dept appoint 123 junior_moderator")
        self.assertIn("Назначение оформлено", result)
        self.assertIn("junior_moderator", self.role_keys(123))

        result = await self.command("/dept promote 123 senior_moderator")
        self.assertIn("Повышение оформлено", result)
        self.assertEqual(self.role_keys(123), {"senior_moderator"})

        result = await self.command("/dept transfer 123 support_agent")
        self.assertIn("Перевод оформлен", result)
        self.assertEqual(self.role_keys(123), {"support_agent"})

        result = await self.command("/dept dismiss 123 завершение сотрудничества")
        self.assertIn("снят с должности", result)
        self.assertEqual(self.role_keys(123), set())

        history = self.features.system_roles.personnel_history(123)
        self.assertEqual([row["action"] for row in history], ["dismiss", "transfer", "promote", "appoint"])
        self.assertEqual(history[0]["reason"], "завершение сотрудничества")

    async def test_promotion_requires_current_department_membership(self):
        result = await self.command("/dept promote 123 senior_moderator")
        self.assertIn("уже должен состоять", result)
        self.assertEqual(self.role_keys(123), set())

    async def test_transfer_replaces_old_department_position(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
        result = await self.command("/dept transfer 123 support_agent")
        self.assertIn("Перевод оформлен", result)
        self.assertEqual(self.role_keys(123), {"support_agent"})

    async def test_staff_alias_exposes_roster_and_employee_profile(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "backend_developer", self.actor_id, 1000.0),
            )
        listing = await self.command("/staff")
        self.assertIn("ПОДРАЗДЕЛЕНИЯ ZENTRIX", listing)

        profile = await self.command("/staff profile 123")
        self.assertIn("КАРТОЧКА СОТРУДНИКА", profile)
        self.assertIn("Главный разработчик", profile)

        roster = await self.command("/staff department 4")
        self.assertIn("СОСТАВ · ТЕХНИЧЕСКИЙ ОТДЕЛ", roster)
        self.assertIn("VK ID 123", roster)

    async def test_staff_profile_shows_status_join_date_department_and_full_history(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "appoint", "[]", "junior_moderator", "Первичное назначение", 1000.0),
            )
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "promote", '["junior_moderator"]', "senior_moderator", "Результаты работы", 2000.0),
            )
            db.execute(
                "DELETE FROM system_role_assignments WHERE user_id=? AND role_key=?",
                (123, "junior_moderator"),
            )
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "senior_moderator", self.actor_id, 2000.0),
            )
        profile = await self.command("/staff profile 123")
        self.assertIn("Статус: Активен", profile)
        self.assertIn("В команде с: ", profile)
        self.assertIn("Модерация", profile)
        self.assertIn("Заместитель главного модератора", profile)
        self.assertIn("КАДРОВАЯ ИСТОРИЯ · ПОСЛЕДНИЕ 50 ЗАПИСЕЙ", profile)
        self.assertIn("Первичное назначение", profile)
        self.assertIn("Результаты работы", profile)
        self.assertIn("Назначение", profile)
        self.assertIn("Повышение", profile)

    async def test_staff_profile_marks_former_employee_after_dismissal(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "dismiss", '["junior_moderator"]', "", "Завершение сотрудничества", 1000.0),
            )
        profile = await self.command("/staff profile 123")
        self.assertIn("Статус: Бывший сотрудник", profile)
        self.assertIn("Завершение сотрудничества", profile)

    async def test_staff_registry_search_and_status_filters(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (456, self.actor_id, "dismiss", '["support_agent"]', "", "Уход из команды", 2000.0),
            )
        registry = await self.command("/staff registry")
        self.assertIn("РЕЕСТР ПЕРСОНАЛА", registry)
        self.assertIn("VK ID 123", registry)
        self.assertIn("VK ID 456", registry)

        search = await self.command("/staff search 123")
        self.assertIn("VK ID 123", search)
        self.assertNotIn("VK ID 456", search)

        active = await self.command("/staff status active")
        self.assertIn("VK ID 123", active)
        self.assertNotIn("VK ID 456", active)

        former = await self.command("/staff status former")
        self.assertIn("VK ID 456", former)
        self.assertNotIn("VK ID 123", former)

        department = await self.command("/staff registry 2")
        self.assertIn("VK ID 123", department)
        self.assertNotIn("VK ID 456", department)

    async def test_department_leadership_assignment_and_scoped_personnel_management(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (124, "moderator_trainee", self.actor_id, 1000.0),
            )
        set_head = await self.command("/staff leadership set 2 head 123")
        self.assertIn("Начальник назначен", set_head)
        self.assertEqual(
            self.features.system_roles.managed_department(123),
            "Модерация",
            "Назначенный начальник должен быть связан с подразделением",
        )
        set_deputy = await self.command("/staff leadership set 2 deputy 124")
        self.assertIn("Заместитель назначен", set_deputy)

        leaders = await self.command("/staff leadership")
        self.assertIn("Начальник: 123", leaders)
        self.assertIn("Заместитель: 124", leaders)

        # A department head may appoint only inside their own department.
        appoint = await self.features.handle_message(
            object(), self.peer_id, 123, "/staff appoint 125 moderator", {}
        )
        self.assertIn("Назначение оформлено", appoint)
        self.assertIn("moderator", self.role_keys(125))

        outside = await self.features.handle_message(
            object(), self.peer_id, 123, "/staff appoint 126 support_agent", {}
        )
        self.assertIn("только в своём подразделении", outside)
        transfer = await self.features.handle_message(
            object(), self.peer_id, 123, "/staff transfer 125 support_agent", {}
        )
        self.assertIn("не может переводить", transfer)

    async def test_department_head_can_only_dismiss_roles_in_own_department(self):
        with self.features.system_roles._connect() as db:
            for key in ("junior_moderator", "support_agent"):
                db.execute(
                    "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                    (123, key, self.actor_id, 1000.0),
                )
        await self.command("/staff leadership set 2 head 123")
        result = await self.features.handle_message(
            object(), self.peer_id, 123, "/staff dismiss 123 завершение работы в отделе", {}
        )
        self.assertIn("снят с должности", result)
        self.assertEqual(self.role_keys(123), {"support_agent"})
        self.assertIsNone(self.features.system_roles.managed_department(123))

    async def test_department_leader_cannot_manage_another_department_or_appoint_leadership(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
        await self.command("/staff leadership set 2 head 123")
        denied = await self.features.handle_message(
            object(), self.peer_id, 123, "/staff leadership set 3 head 456", {}
        )
        self.assertIn("только системная администрация", denied)

    async def test_department_leadership_requires_existing_department_membership(self):
        result = await self.command("/staff leadership set 2 head 777")
        self.assertIn("Сначала назначьте пользователя", result)

    async def test_department_leadership_cannot_assign_one_person_to_both_positions(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
        self.assertIn("Начальник назначен", await self.command("/staff leadership set 2 head 123"))
        result = await self.command("/staff leadership set 2 deputy 123")
        self.assertIn("не может одновременно", result)

    async def test_department_leadership_can_be_cleared(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
        await self.command("/staff leadership set 2 head 123")
        result = await self.command("/staff leadership clear 2 head")
        self.assertIn("освобождена", result)
        self.assertIsNone(self.features.system_roles.managed_department(123))

    async def test_staff_registry_requires_analytics_or_management_permission(self):
        denied = await self.features.handle_message(
            object(), self.peer_id, 456, "/staff registry", {}
        )
        self.assertIn("только аналитикам и руководителям", denied)

    async def test_staff_profile_hides_other_employee_from_unauthorized_user(self):
        denied = await self.features.handle_message(
            object(), self.peer_id, 456, "/staff profile 123", {}
        )
        self.assertIn("доступна аналитикам", denied)

    async def test_personnel_notification_stays_pending_when_vk_delivery_fails(self):
        class FailingBot:
            async def _send_message(self, peer_id, message):
                raise RuntimeError("VK delivery unavailable")

        result = await self.features.handle_message(
            FailingBot(), self.peer_id, self.actor_id,
            "/staff appoint 123 junior_moderator", {},
        )
        self.assertIn("Назначение оформлено", result)
        pending = self.features.notifications.pending(user_id=123)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["kind"], "personnel")
        self.assertIn("Модератор", pending[0]["body"])
        self.assertIn("Исполнитель: VK ID 900", pending[0]["body"])

    async def test_personnel_notification_is_marked_delivered_after_vk_accepts(self):
        class AcceptingBot:
            def __init__(self):
                self.sent = []

            async def _send_message(self, peer_id, message):
                self.sent.append((peer_id, message))

        bot = AcceptingBot()
        result = await self.features.handle_message(
            bot, self.peer_id, self.actor_id,
            "/staff appoint 123 junior_moderator", {},
        )
        self.assertIn("Назначение оформлено", result)
        self.assertEqual(len(bot.sent), 1)
        self.assertEqual(bot.sent[0][0], 123)
        self.assertIn("Кадровое решение ZENTRIX", bot.sent[0][1])
        self.assertEqual(self.features.notifications.pending(user_id=123), [])

    async def test_each_personnel_action_notifies_employee_with_role_context(self):
        class AcceptingBot:
            async def _send_message(self, peer_id, message):
                return None

        bot = AcceptingBot()
        commands = [
            ("/staff appoint 123 junior_moderator", "Назначение", "Модератор"),
            ("/staff promote 123 senior_moderator", "Повышение", "Заместитель главного модератора"),
            ("/staff transfer 123 support_agent", "Перевод", "Старший специалист поддержки"),
            ("/staff dismiss 123 завершение сотрудничества", "Снятие должности", "Старший специалист поддержки"),
        ]
        for command, action_label, role_label in commands:
            response = await self.features.handle_message(
                bot, self.peer_id, self.actor_id, command, {},
            )
            self.assertIsNotNone(response)
            notice = self.features.notifications.pending(user_id=123)
            self.assertEqual(len(notice), 0)

        with self.features.store._connect() as db:
            rows = db.execute(
                "SELECT title,body,kind,delivered_at FROM notification_center "
                "WHERE user_id=? ORDER BY id ASC",
                (123,),
            ).fetchall()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row["kind"] == "personnel" for row in rows))
        self.assertTrue(all(row["delivered_at"] is not None for row in rows))
        bodies = [row["body"] for row in rows]
        for _command, action_label, _role_label in commands:
            self.assertTrue(any(f"Решение: {action_label}." in body for body in bodies))
        self.assertIn("Модератор", bodies[0])
        self.assertIn("Заместитель главного модератора", bodies[1])
        self.assertIn("Старший специалист поддержки", bodies[2])
        self.assertIn("Старший специалист поддержки", bodies[3])
        self.assertIn("завершение сотрудничества", bodies[3])

    async def test_other_employee_history_requires_analytics(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "appoint", "[]", "support_agent", "", 1000.0),
            )
        result = await self.features.handle_message(object(), self.peer_id, 456, "/dept history 123", {})
        self.assertIn("только аналитикам", result)
        own = await self.features.handle_message(object(), self.peer_id, 123, "/dept history 123", {})
        self.assertIn("КАДРОВАЯ ИСТОРИЯ", own)


    async def test_access_user_card_includes_grant_metadata_and_personnel_history(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "appoint", "[]", "junior_moderator", "Проверка доступа", 1000.0),
            )

        card = await self.command("/access user 123")
        self.assertIn("Статус: Активен", card)
        self.assertIn("Модератор [MOD-04]", card)
        self.assertIn("Назначена:", card)
        self.assertIn("Кем: VK ID 900", card)
        self.assertIn("КАДРОВАЯ ИСТОРИЯ", card)
        self.assertIn("Проверка доступа", card)

    async def test_access_user_card_shows_former_employee_history(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)",
                (123, self.actor_id, "dismiss", '["junior_moderator"]', "", "Завершение сотрудничества", 1000.0),
            )

        card = await self.command("/access user 123")
        self.assertIn("Статус: Бывший сотрудник", card)
        self.assertIn("Нет действующих должностей.", card)
        self.assertIn("Завершение сотрудничества", card)


    async def test_access_delegation_shows_only_roles_within_target_permissions(self):
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (123, "junior_moderator", self.actor_id, 1000.0),
            )

        report = await self.command("/access delegation 123 2")
        self.assertIn("МОЖЕТ НАЗНАЧАТЬ", report)
        self.assertIn("Модератор", report)
        self.assertIn("НЕ МОЖЕТ НАЗНАЧАТЬ", report)
        self.assertIn("Старший модератор", report)
        self.assertNotIn("Основатель", report)

    async def test_access_delegation_rejects_invalid_page(self):
        result = await self.command("/access delegation 123 99")
        self.assertIn("Страница должна быть", result)


    async def test_department_reporting_metrics_and_activity_pagination(self):
        with self.features.system_roles._connect() as db:
            db.execute("INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)", (123, "junior_moderator", self.actor_id, 1000.0))
            db.execute("INSERT INTO department_leadership(department,head_user_id,deputy_user_id,assigned_by,updated_at) VALUES(?,?,?,?,?)", ("Модерация", 123, None, self.actor_id, 1000.0))
            for index, action in enumerate(("appoint", "promote", "transfer", "dismiss", "appoint"), 1):
                old = '["junior_moderator"]' if action in {"promote", "transfer", "dismiss"} else "[]"
                new = "senior_moderator" if action == "promote" else "junior_moderator" if action == "appoint" else ""
                db.execute("INSERT INTO department_personnel_history(target_user_id,actor_user_id,action,old_role_keys,new_role_key,reason,created_at) VALUES(?,?,?,?,?,?,?)", (200 + index, self.actor_id, action, old, new, f"Причина {index}", 1_800_000_000 + index))
        report = self.features.system_roles.department_personnel_report("Модерация", 0)
        self.assertEqual(len({item["user_id"] for item in report["members"]}), 1)
        self.assertEqual(report["leaders"]["head_user_id"], 123)
        self.assertEqual(sum(report["counts"].values()), 5)
        self.assertEqual(len(report["activity"]), 5)
        self.assertEqual(report["total_activity"], 5)
        first_page = self.features.system_roles.department_personnel_report("Модерация", 0, 2, 0)
        second_page = self.features.system_roles.department_personnel_report("Модерация", 0, 2, 2)
        self.assertEqual(len(first_page["activity"]), 2)
        self.assertEqual(len(second_page["activity"]), 2)

    async def test_department_report_access_is_scoped_to_assigned_leadership(self):
        with self.features.system_roles._connect() as db:
            db.execute("INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)", (123, "junior_moderator", self.actor_id, 1000.0))
            db.execute("INSERT INTO department_leadership(department,head_user_id,deputy_user_id,assigned_by,updated_at) VALUES(?,?,?,?,?)", ("Модерация", 123, None, self.actor_id, 1000.0))
        own = await self.features.handle_message(object(), self.peer_id, 123, "/staff report 2", {})
        self.assertIn("ОТЧЁТНОСТЬ ПОДРАЗДЕЛЕНИЙ", own)
        outside = await self.features.handle_message(object(), self.peer_id, 123, "/staff report 3", {})
        self.assertIn("только своего подразделения", outside)
        all_reports = await self.features.handle_message(object(), self.peer_id, 123, "/staff report", {})
        self.assertIn("только системной администрации", all_reports)

    async def test_department_activity_command_requires_leadership_or_analytics(self):
        denied = await self.features.handle_message(object(), self.peer_id, 456, "/staff activity 2", {})
        self.assertIn("только своего подразделения", denied)


if __name__ == "__main__":
    unittest.main()
