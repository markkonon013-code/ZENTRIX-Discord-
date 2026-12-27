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
        self.assertIn("Backend-разработчик", profile)

        roster = await self.command("/staff department 4")
        self.assertIn("СОСТАВ · ТЕХНИЧЕСКИЙ ОТДЕЛ", roster)
        self.assertIn("VK ID 123", roster)

    async def test_staff_profile_hides_other_employee_from_unauthorized_user(self):
        denied = await self.features.handle_message(
            object(), self.peer_id, 456, "/staff profile 123", {}
        )
        self.assertIn("доступна аналитикам", denied)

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


if __name__ == "__main__":
    unittest.main()
