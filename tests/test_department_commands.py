import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class DepartmentCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "departments.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.peer_id = 2000000001

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    def assign_role(self, user_id: int, role_key: str) -> None:
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) "
                "VALUES(?,?,?,?)",
                (user_id, role_key, 999, 1000.0),
            )

    async def test_department_list_and_info(self):
        listing = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept", {}
        )
        info = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept info 4", {}
        )
        self.assertIn("ПОДРАЗДЕЛЕНИЯ ZENTRIX", listing)
        self.assertIn("Технический отдел", listing)
        self.assertIn("ТЕХНИЧЕСКИЙ ОТДЕЛ", info)
        self.assertIn("Backend-разработчик", info)

    async def test_department_roster_is_visible_to_its_own_staff(self):
        self.assign_role(123, "backend_developer")
        self.assign_role(456, "qa_engineer")
        reply = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept members 4", {}
        )
        self.assertIn("СОСТАВ · ТЕХНИЧЕСКИЙ ОТДЕЛ", reply)
        self.assertIn("VK ID 123", reply)
        self.assertIn("VK ID 456", reply)

    async def test_department_roster_is_restricted_for_outsiders(self):
        reply = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept members 4", {}
        )
        self.assertIn("доступен его сотрудникам", reply)
        self.assertNotIn("VK ID", reply)

    async def test_department_statistics_requires_analytics_permission(self):
        denied = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept stats", {}
        )
        self.assign_role(123, "analyst")
        allowed = await self.features.handle_message(
            object(), self.peer_id, 123, "/dept stats", {}
        )
        self.assertIn("доступна сотрудникам", denied)
        self.assertIn("СТАТИСТИКА ПОДРАЗДЕЛЕНИЙ", allowed)
        self.assertIn("Технический отдел", allowed)


if __name__ == "__main__":
    unittest.main()
