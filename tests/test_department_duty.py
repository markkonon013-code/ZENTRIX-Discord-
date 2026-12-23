import tempfile
import unittest
from pathlib import Path

from vk_bot.features import CommunityStore, VKCommunityFeatures


class DepartmentDutyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = CommunityStore(str(Path(self.temp_dir.name) / "duty.sqlite3"))
        self.features = VKCommunityFeatures(self.store)
        self.peer_id = 2000000001

    async def asyncTearDown(self):
        self.temp_dir.cleanup()

    def assign_role(self, user_id: int, role_key: str) -> None:
        with self.features.system_roles._connect() as db:
            db.execute(
                "INSERT INTO system_role_assignments(user_id,role_key,granted_by,granted_at) VALUES(?,?,?,?)",
                (user_id, role_key, 999, 1000.0),
            )

    async def test_member_can_start_check_and_stop_shift(self):
        self.assign_role(123, "backend_developer")
        started = await self.features.handle_message(object(), self.peer_id, 123, "/duty start плановая смена", {})
        self.assertIn("Смена начата", started)
        self.assertIn("Технический отдел", started)
        status = await self.features.handle_message(object(), self.peer_id, 123, "/duty status", {})
        self.assertIn("АКТИВНАЯ СМЕНА", status)
        stopped = await self.features.handle_message(object(), self.peer_id, 123, "/duty stop", {})
        self.assertIn("Смена завершена", stopped)
        self.assertIsNone(self.store.active_duty(123))

    async def test_non_member_cannot_start_shift(self):
        reply = await self.features.handle_message(object(), self.peer_id, 123, "/duty start", {})
        self.assertIn("только сотрудники", reply)
        self.assertIsNone(self.store.active_duty(123))

    async def test_duplicate_active_shift_is_rejected(self):
        self.assign_role(123, "backend_developer")
        first = await self.features.handle_message(object(), self.peer_id, 123, "/duty start", {})
        second = await self.features.handle_message(object(), self.peer_id, 123, "/duty start", {})
        self.assertIn("Смена начата", first)
        self.assertIn("уже есть активная смена", second)

    async def test_active_shift_list_requires_analytics_permission(self):
        self.assign_role(123, "backend_developer")
        await self.features.handle_message(object(), self.peer_id, 123, "/duty start", {})
        denied = await self.features.handle_message(object(), self.peer_id, 456, "/duty list", {})
        self.assertIn("доступен сотрудникам", denied)
        self.assign_role(456, "analyst")
        allowed = await self.features.handle_message(object(), self.peer_id, 456, "/duty list", {})
        self.assertIn("АКТИВНЫЕ СМЕНЫ", allowed)
        self.assertIn("VK ID 123", allowed)

    async def test_member_cannot_view_another_users_shift(self):
        self.assign_role(123, "backend_developer")
        self.assign_role(456, "qa_engineer")
        await self.features.handle_message(object(), self.peer_id, 123, "/duty start", {})
        reply = await self.features.handle_message(object(), self.peer_id, 456, "/duty status 123", {})
        self.assertIn("только сотрудники с правом аналитики", reply)

    async def test_shift_storage_persists_and_duration_is_bounded(self):
        shift = self.store.start_duty(123, "Технический отдел", now=200)
        self.assertIsNotNone(shift)
        self.assertEqual(shift["started_at"], 200)
        closed = self.store.stop_duty(123, now=150)
        self.assertEqual(closed["ended_at"], 200)
        self.assertIsNone(self.store.active_duty(123))


if __name__ == "__main__":
    unittest.main()
