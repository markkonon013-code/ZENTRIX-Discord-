import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class DepartmentWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "workspaces.sqlite3"))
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

    async def command(self, text, user_id=None):
        return await self.features.handle_message(
            object(), self.peer_id, user_id or self.actor_id, text, {}
        )

    async def test_support_workspace_create_assign_and_close(self):
        created = await self.command("/supportdesk new case | Не приходит ответ | Проверить обращение")
        self.assertIn("создана", created)
        item_id = int(created.split("#", 1)[1].split()[0])

        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (901, "support_agent", self.actor_id, 1000.0),
            )
        assigned = await self.command(f"/supportdesk assign {item_id} 901")
        self.assertIn("назначена", assigned)
        status = await self.command(f"/supportdesk status {item_id} in_progress", user_id=901)
        self.assertIn("in_progress", status)
        closed = await self.command(f"/supportdesk close {item_id}", user_id=901)
        self.assertIn("done", closed)

        item = self.features.system_roles.get_work_item(item_id)
        self.assertEqual(item["area"], "support")
        self.assertEqual(item["assigned_to"], 901)
        self.assertEqual(item["status"], "done")

    async def test_workspace_access_is_permission_gated(self):
        result = await self.command("/techdesk list", user_id=456)
        self.assertIn("Доступ закрыт", result)

    async def test_workspace_assignment_requires_department_role(self):
        created = await self.command("/techdesk new incident | API недоступен | Проверить диагностику")
        item_id = int(created.split("#", 1)[1].split()[0])
        result = await self.command(f"/techdesk assign {item_id} 901")
        self.assertIn("нет роли этого направления", result)

    async def test_workspace_status_validation(self):
        created = await self.command("/communitydesk new event | Встреча | Планирование")
        item_id = int(created.split("#", 1)[1].split()[0])
        result = await self.command(f"/communitydesk status {item_id} unknown")
        self.assertIn("Допустимые статусы", result)


if __name__ == "__main__":
    unittest.main()
